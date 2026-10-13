"""Service-created PKCE sessions and serialized two-stage renewal.

The protocol is injected. No Android session import, password grant, client
registration or default live transport exists here. A native protocol must verify
its callback, subject binding, device context and Rewards response mapping first.
"""
import base64
import hashlib
import hmac
import secrets
import time
import uuid
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit

from .model import Identity, identifier, require, stamp
from .storage import lock, private_dir, read_json, save_json, sync_dir

ISSUER = 'https://auth.woolworths.co.nz/'
AUDIENCE = 'https://www.woolworths.co.nz/auth/'
CALLBACK_PATH = '/android/com.woolworths.rewards/callback'
SCOPE = 'openid offline_access'


def credential(value):
    require(isinstance(value, str) and 0 < len(value) <= 32768 and value.isascii()
            and not any(ord(c) <= 32 or ord(c) == 127 for c in value), 'invalid_credential')
    return value


def lifetime(value):
    value = stamp(value)
    require(60 < value <= 366 * 86400, 'invalid_token_lifetime')
    return value


def client_config(raw):
    require(isinstance(raw, dict) and set(raw) == {'client_id', 'redirect_uri', 'contract'},
            'invalid_auth_client')
    credential(raw['client_id'])
    identifier(raw['contract'])
    callback = urlsplit(raw['redirect_uri'])
    require(callback.scheme in ('https', 'app') and callback.netloc == 'auth.woolworths.co.nz'
            and callback.path == CALLBACK_PATH and not callback.query and not callback.fragment,
            'unverified_callback')
    return dict(raw)


def challenge(verifier):
    return base64.urlsafe_b64encode(hashlib.sha256(verifier.encode('ascii')).digest()).rstrip(b'=').decode()


def authorization_url(config, state, verifier):
    config = client_config(config)
    return ISSUER + 'authorize?' + urlencode({
        'response_type': 'code', 'client_id': config['client_id'],
        'redirect_uri': config['redirect_uri'], 'audience': AUDIENCE,
        'scope': SCOPE, 'state': state, 'code_challenge': challenge(verifier),
        'code_challenge_method': 'S256', 'prompt': 'login'})


def callback_code(url, config, state):
    require(isinstance(url, str) and len(url) <= 16384, 'invalid_callback')
    parsed, expected = urlsplit(url), urlsplit(config['redirect_uri'])
    require((parsed.scheme, parsed.netloc, parsed.path) ==
            (expected.scheme, expected.netloc, expected.path) and not parsed.fragment,
            'wrong_callback')
    params = parse_qs(parsed.query, keep_blank_values=True, max_num_fields=16)
    require(set(params) <= {'code', 'state', 'iss', 'error', 'error_description'}, 'invalid_callback')
    require(all(len(values) == 1 for values in params.values()), 'duplicate_callback_parameter')
    require('state' in params and hmac.compare_digest(params['state'][0], state), 'login_state_mismatch')
    require('iss' not in params or params['iss'] == [ISSUER], 'login_issuer_mismatch')
    require('error' not in params, 'login_refused')
    require('code' in params, 'missing_authorization_code')
    return credential(params['code'][0])


def auth0_tokens(raw, now, previous=None):
    require(isinstance(raw, dict) and 'error' not in raw and raw.get('token_type') == 'Bearer',
            'invalid_auth0_response')
    access = credential(raw.get('access_token'))
    refresh = credential(raw.get('refresh_token') if 'refresh_token' in raw else
                         previous['refresh_token'] if previous else None)
    scopes = raw.get('scope', previous['scope'] if previous else SCOPE)
    require(isinstance(scopes, str) and {'openid', 'offline_access'} <= set(scopes.split()),
            'missing_offline_scope')
    return {'access_token': access, 'refresh_token': refresh,
            'expires_at': now + lifetime(raw.get('expires_in')), 'scope': scopes}


def rewards_tokens(raw, now):
    # This is a minimal NORMALIZED adapter result, not an assumed native body.
    require(isinstance(raw, dict) and set(raw) == {'access_token', 'expires_in', 'region'},
            'invalid_rewards_exchange')
    require(raw['region'] == 'NZ', 'exchange_region_changed')
    return {'access_token': credential(raw['access_token']),
            'expires_at_unix_ms': (now + lifetime(raw['expires_in'])) * 1000}


class IndependentAuth:
    """One service-owned session; replacement is durable before any next request.

    Protocol methods: code_grant(config, code, verifier), refresh(config, token),
    identify(access_token) -> authenticated subject, exchange(access, device_id)
    -> normalized access_token/expires_in/region. No protocol defaults to live.
    Public methods acquire the same owner/generation gates as activation/delivery.
    """
    def __init__(self, directory, exchange, config, protocol, clock=time.time):
        root = Path(__file__).resolve().parent.parent
        require(not Path(directory).resolve().is_relative_to(root), 'credentials_inside_build_context')
        self.directory, self.exchange_dir = private_dir(directory), private_dir(exchange)
        self.path, self.login_path = self.directory / 'owned-session.json', self.directory / 'login-intent.json'
        self.admission_path = self.directory / 'renewal-admission.json'
        self.handoff_path = self.directory / 'ownership-handoff.json'
        self.config, self.protocol, self.clock = client_config(config), protocol, clock

    def preflight(self):
        require(self.protocol.static_contract_verified is True, 'native_auth_protocol_unverified')
        require(self.protocol.live_approved is True, 'live_auth_disabled')

    def fence_publication(self):
        save_json(self.exchange_dir / 'active.json', {'schema': 1, 'ready': False, 'updated_at': self.clock()})

    def _admit(self, operation, generation):
        # Keep admission separate from the replacement file. An atomic replace
        # can become visible before its directory fsync fails; the replacement
        # must not erase evidence that its durability remains uncertain.
        save_json(self.admission_path, {'schema': 1, 'operation': operation,
                                       'generation': generation})

    def _complete_admission(self):
        # Called only AFTER the replacement file and directory are durable.
        self.admission_path.unlink()
        sync_dir(self.directory)

    def begin_login(self):
        with lock(self.exchange_dir / 'api-owner.lock', nonblocking=True), lock(self.exchange_dir / 'generation-gate.lock'):
            self.preflight()
            require(not self.admission_path.exists(), 'login_outcome_uncertain')
            require(not self.path.exists(), 'owned_session_already_exists')
            if self.login_path.exists():
                previous = read_json(self.login_path)
                require(previous['phase'] == 'waiting' and self.clock() - previous['started'] > 600,
                        'login_already_admitted')
            self.fence_publication()
            intent = {'phase': 'waiting', 'started': self.clock(), 'config': self.config,
                      'state': secrets.token_urlsafe(32), 'verifier': secrets.token_urlsafe(64),
                      'generation': uuid.uuid4().hex, 'device_id': str(uuid.uuid4()),
                      'account_key': secrets.token_hex(32)}
            save_json(self.login_path, intent)
            return authorization_url(self.config, intent['state'], intent['verifier'])

    def finish_login(self, callback):
        with lock(self.exchange_dir / 'api-owner.lock', nonblocking=True), lock(self.exchange_dir / 'generation-gate.lock'):
            self.preflight()
            require(not self.admission_path.exists(), 'login_outcome_uncertain')
            require(not self.path.exists(), 'owned_session_already_exists')
            intent = read_json(self.login_path)
            require(intent['config'] == self.config, 'auth_client_changed')
            require(intent['phase'] == 'waiting', 'login_outcome_uncertain')
            require(0 <= self.clock() - intent['started'] <= 600, 'login_expired')
            code = callback_code(callback, self.config, intent['state'])
            self.fence_publication()
            self._admit('code', intent['generation'])
            intent['phase'] = 'admitted'
            save_json(self.login_path, intent)  # one-use code may be consumed after this point
            started = self.clock()
            tokens = auth0_tokens(self.protocol.code_grant(self.config, code, intent['verifier']), started)
            state = {'schema': 1, 'owner': 'service', 'phase': 'auth0_ready', 'config': self.config,
                     'generation': intent['generation'], 'device_id': intent['device_id'],
                     'account_key': intent['account_key'], 'account': None, 'revision': 0,
                     'auth0': tokens, 'rewards': None}
            save_json(self.path, state)  # OAuth replacement is durable BEFORE identify/exchange
            self._complete_admission()
            return self._resume_locked(state)

    def _load(self):
        require(not self.handoff_path.exists() and not self.handoff_path.is_symlink(),
                'family_handed_off')
        require(not self.admission_path.exists(), 'renewal_outcome_uncertain')
        require(self.path.exists(), 'owned_session_missing')
        state = read_json(self.path)
        require(isinstance(state, dict) and set(state) == {'schema', 'owner', 'phase', 'config',
                'generation', 'device_id', 'account_key', 'account', 'revision', 'auth0', 'rewards'}
                and state['schema'] == 1 and state['owner'] == 'service', 'invalid_owned_session')
        require(state['config'] == self.config, 'auth_client_changed')
        identifier(state['generation'])
        require(isinstance(state['account_key'], str) and len(state['account_key']) == 64
                and all(c in '0123456789abcdef' for c in state['account_key']), 'invalid_account_binding')
        require(isinstance(state['device_id'], str) and str(uuid.UUID(state['device_id'])) == state['device_id'],
                'invalid_device_context')
        require(state['account'] is None or isinstance(state['account'], str) and len(state['account']) == 64
                and all(c in '0123456789abcdef' for c in state['account']), 'invalid_account_binding')
        require(type(state['revision']) is int and state['revision'] >= 0, 'invalid_revision')
        require(state['phase'] in {'ready', 'auth0_ready', 'auth0_admitted', 'exchange_admitted', 'identity_mismatch'},
                'invalid_auth_phase')
        tokens = state['auth0']
        require(isinstance(tokens, dict) and set(tokens) == {'access_token', 'refresh_token', 'expires_at', 'scope'},
                'invalid_owned_session')
        credential(tokens['access_token'])
        credential(tokens['refresh_token'])
        stamp(tokens['expires_at'])
        require(isinstance(tokens['scope'], str) and {'openid', 'offline_access'} <= set(tokens['scope'].split()),
                'missing_offline_scope')
        if state['rewards'] is not None:
            require(isinstance(state['rewards'], dict) and set(state['rewards']) == {'access_token', 'expires_at_unix_ms'},
                    'invalid_owned_session')
            credential(state['rewards']['access_token'])
            stamp(state['rewards']['expires_at_unix_ms'])
        require(state['phase'] != 'ready' or state['account'] is not None
                and state['rewards'] is not None and state['revision'] >= 1, 'invalid_owned_session')
        return state

    def _resume_locked(self, state):
        require(state['phase'] == 'auth0_ready', 'renewal_outcome_uncertain')
        require(state['auth0']['expires_at'] > self.clock() + 60, 'persisted_auth0_expired')
        # Safe read can be retried after failure; a renewal/exchange cannot.
        subject = credential(self.protocol.identify(state['auth0']['access_token']))
        account = hmac.new(bytes.fromhex(state['account_key']), subject.encode(), hashlib.sha256).hexdigest()
        if state['account'] is not None and state['account'] != account:
            state['phase'] = 'identity_mismatch'
            save_json(self.path, state)
            require(False, 'identity_changed')
        self._admit('exchange', state['generation'])
        state['account'], state['phase'] = account, 'exchange_admitted'
        save_json(self.path, state)
        started = self.clock()
        replacement = rewards_tokens(self.protocol.exchange(state['auth0']['access_token'], state['device_id']), started)
        state['rewards'], state['phase'] = replacement, 'ready'
        state['revision'] += 1
        save_json(self.path, state)  # API replacement is durable BEFORE returning access
        self._complete_admission()
        return self._access(state)

    def prepare(self):
        with lock(self.exchange_dir / 'api-owner.lock', nonblocking=True), lock(self.exchange_dir / 'generation-gate.lock'):
            return self.prepare_locked()

    def _refresh_locked(self, state):
        require(state['phase'] in {'ready', 'auth0_ready'}, 'renewal_outcome_uncertain')
        self._admit('refresh', state['generation'])
        state['phase'] = 'auth0_admitted'
        save_json(self.path, state)  # old refresh token may now be consumed
        started = self.clock()
        tokens = auth0_tokens(self.protocol.refresh(self.config, state['auth0']['refresh_token']),
                              started, state['auth0'])
        state['auth0'], state['phase'] = tokens, 'auth0_ready'
        save_json(self.path, state)
        self._complete_admission()

    def prepare_locked(self):
        """For an API owner ALREADY holding both gates; never call outside them."""
        state = self._load()
        require(state['phase'] in {'ready', 'auth0_ready'}, 'renewal_outcome_uncertain')
        if state['phase'] == 'ready' and state['rewards']['expires_at_unix_ms'] > (self.clock() + 60) * 1000:
            return self._access(state)
        self.preflight()
        self.fence_publication()
        if state['auth0']['expires_at'] <= self.clock() + 60:
            # An auth0_ready checkpoint still owns a known-current refresh token.
            # A safe userinfo read may have failed and outlived this access token;
            # renew it using the same guarded path as an established session.
            self._refresh_locked(state)
        elif state['phase'] == 'ready':
            state['phase'] = 'auth0_ready'
            save_json(self.path, state)
        return self._resume_locked(state)

    def current(self):
        """Pure read: never refresh/exchange merely to inspect a credential."""
        state = self._load()
        require(state['phase'] == 'ready', 'renewal_outcome_uncertain')
        return self._access(state)

    def owner_identity(self):
        """Pure authoritative-family read; never admits an API request.

        An expired access token does not change the durable service-owned family
        or invalidate already confirmed completion events. Uncertain renewal,
        incomplete exchange and identity mismatches still fence this boundary.
        """
        state = self._load()
        require(state['phase'] == 'ready', 'renewal_outcome_uncertain')
        return Identity(state['account'], state['generation'], 'NZ', self.config['contract'])

    def _access(self, state):
        require(state['rewards']['expires_at_unix_ms'] > (self.clock() + 60) * 1000, 'owned_session_expired')
        identity = Identity(state['account'], state['generation'], 'NZ', self.config['contract'])
        # No refresh token, subject, private key or device ID crosses this boundary.
        return {'identity': identity.json(), 'owner': 'service', 'revision': state['revision'],
                'access_token': state['rewards']['access_token'],
                'expires_at_unix_ms': state['rewards']['expires_at_unix_ms'], 'expiry_units_verified': True}
