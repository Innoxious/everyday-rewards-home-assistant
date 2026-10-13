"""Independent Auth0/Rewards wire adapter, based on static evidence.

One live browser login/code grant/subject read succeeded. Rewards exchange mapping,
independent device-context acceptance and renewal remain unverified. Every real
request requires separate live-auth approval.
"""
import hashlib
import json
import ssl
import uuid
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import HTTPSHandler, Request, build_opener

from .auth import ISSUER, IndependentAuth, client_config, credential, lifetime
from .model import Blocked, require
from .native import NoRedirect
from .storage import private_dir, save_json

TOKEN_URL = ISSUER + 'oauth/token'
USERINFO_URL = ISSUER + 'userinfo'
EXCHANGE_URL = 'https://prod.mobile-api.woolworths.com.au/zeus/metis/v1/rewards/token-exchange'
URLS = {('POST', TOKEN_URL), ('GET', USERINFO_URL), ('POST', EXCHANGE_URL)}
COMPONENT_TYPES = frozenset({'RewardsLinkCallbackResult', 'RewardsSignupCallbackResult',
    'RewardsLinkSuccess', 'RewardsUnlinkSuccess', 'RewardsAccessTokenSuccess',
    'RewardsMemberProfile', 'PrimaryRewardsCard', 'RewardsLoginSuccess',
    'AnalyticsData', 'RewardsRegionConfig'})


def exchange_structure(raw):
    """Fixed structural fields only; no arbitrary server strings or private values.

    Component names come from the installed account registry. Unknown type values,
    token/card contents, error text and unrelated properties are discarded.
    """
    def shape(value):
        if not isinstance(value, dict):
            return {'object': False}
        kind = value.get('type')
        return {'object': True,
                'component_type': kind if isinstance(kind, str) and kind in COMPONENT_TYPES else 'unknown',
                'type_present': 'type' in value, 'data_object': isinstance(value.get('data'), dict)}
    root = raw if isinstance(raw, dict) else {}
    data = root.get('data') if isinstance(root.get('data'), dict) else {}
    token = data.get('auth')
    card = data.get('rewardsCard')
    token_data = token.get('data') if isinstance(token, dict) and isinstance(token.get('data'), dict) else {}
    card_data = card.get('data') if isinstance(card, dict) and isinstance(card.get('data'), dict) else {}
    region = card_data.get('region')
    region = region.upper() if isinstance(region, str) and region.isascii() else None
    try:
        lifetime(token_data.get('accessTokenExpiresIn'))
        valid_lifetime = True
    except Blocked:
        valid_lifetime = False
    return {'schema': 1, 'root': shape(raw), 'token': shape(token), 'card': shape(card),
            'root_error_present': 'error' in root or 'errors' in root,
            'token_component_present': 'auth' in data, 'card_component_present': 'rewardsCard' in data,
            'access_token_present': 'accessToken' in token_data, 'valid_lifetime': valid_lifetime,
            'region': region if isinstance(region, str) and region in ('NZ', 'AU') else 'unknown'}


def unique_object(pairs):
    value = {}
    for key, item in pairs:
        require(key not in value, 'duplicate_response_field')
        value[key] = item
    return value


def auth_transport(method, url, payload, headers, timeout=25, opener=None):
    require((method, url) in URLS, 'unreviewed_auth_endpoint')
    require(method != 'GET' or payload is None, 'invalid_auth_request')
    opener = opener or build_opener(NoRedirect(), HTTPSHandler(context=ssl.create_default_context()))
    body = json.dumps(payload, allow_nan=False).encode() if payload is not None else None
    request = Request(url, data=body, headers={'Accept': 'application/json',
                      'Content-Type': 'application/json', **headers}, method=method)
    try:
        with opener.open(request, timeout=timeout) as response:
            require(response.status == 200, 'auth_http_failure')
            body = response.read(1024 * 1024 + 1)
            require(len(body) <= 1024 * 1024, 'auth_response_too_large')
            return json.loads(body, object_pairs_hook=unique_object)
    except HTTPError:
        raise Blocked('auth_http_failure') from None
    except (URLError, OSError, TimeoutError):
        raise Blocked('auth_transport_uncertain') from None
    except (ValueError, UnicodeError):
        raise Blocked('invalid_auth_json') from None


def settings(raw):
    require(isinstance(raw, dict) and set(raw) == {'client_id', 'redirect_uri', 'contract', 'headers'},
            'invalid_auth_settings')
    base = client_config({k: raw[k] for k in ('client_id', 'redirect_uri', 'contract')})
    headers = raw['headers']
    allowed = {'X-Api-Key', 'x-metis-federation', 'x-apigee-location', 'x-edr-supported-capabilities', 'User-Agent'}
    require(isinstance(headers, dict) and set(headers) <= allowed and 'X-Api-Key' in headers,
            'invalid_auth_headers')
    for value in headers.values():
        require(isinstance(value, str) and 0 < len(value) <= 8192 and value.isascii()
                and not any(ord(c) < 32 or ord(c) == 127 for c in value), 'invalid_auth_headers')
    require('tigerNew' in headers.get('x-edr-supported-capabilities', '').split(','), 'missing_catalogue_capability')
    # Request-context replacements cannot silently keep the old action contract.
    digest = hashlib.sha256(json.dumps(headers, sort_keys=True).encode()).hexdigest()[:16]
    base['contract'] = base['contract'] + ':' + digest
    client_config(base)
    return base, dict(headers)


def component(raw, kind):
    require(isinstance(raw, dict) and raw.get('type') == kind and isinstance(raw.get('data'), dict),
            'unknown_auth_component')
    return raw['data']


def exchange_result(raw):
    # Installed registry: RewardsLoginSuccess -> RewardsLoginSuccessData;
    # DEX @SerializedName annotations, not Java model field names:
    # tokenData -> auth, card -> rewardsCard, card.regionData -> region.
    # Registered types are RewardsAccessTokenSuccess and PrimaryRewardsCard.
    # These are static mappings. Reject undocumented wrappers/variants.
    login = component(raw, 'RewardsLoginSuccess')
    token = component(login.get('auth'), 'RewardsAccessTokenSuccess')
    card = component(login.get('rewardsCard'), 'PrimaryRewardsCard')
    region = card.get('region')
    # Native Region.Companion uppercases, without trimming or fallback guessing.
    require(isinstance(region, str) and region.isascii() and region.upper() == 'NZ',
            'exchange_region_changed')
    return {'access_token': credential(token.get('accessToken')),
            'expires_in': lifetime(token.get('accessTokenExpiresIn')), 'region': 'NZ'}


class NativeAuthProtocol:
    static_contract_verified = True

    def __init__(self, raw_settings, sender=auth_transport, live_approved=False, diagnostic_path=None):
        self.config, self.headers = settings(raw_settings)
        self.sender, self.live_approved = sender, live_approved
        self.diagnostic_path = Path(diagnostic_path) if diagnostic_path is not None else None
        if self.diagnostic_path is not None:
            root = Path(__file__).resolve().parent.parent
            require(not self.diagnostic_path.resolve().is_relative_to(root), 'diagnostics_inside_build_context')
            private_dir(self.diagnostic_path.parent)
            require(not self.diagnostic_path.exists() and not self.diagnostic_path.is_symlink(),
                    'auth_diagnostic_already_exists')

    def request(self, method, url, payload=None, headers=None):
        require(self.live_approved is True, 'live_auth_disabled')
        return self.sender(method, url, payload, headers or {})

    def code_grant(self, config, code, verifier):
        require(config == self.config, 'auth_client_changed')
        return self.request('POST', TOKEN_URL, {'grant_type': 'authorization_code',
                'client_id': config['client_id'], 'redirect_uri': config['redirect_uri'],
                'code': credential(code), 'code_verifier': credential(verifier)})

    def refresh(self, config, token):
        require(config == self.config, 'auth_client_changed')
        return self.request('POST', TOKEN_URL, {'grant_type': 'refresh_token',
                'client_id': config['client_id'], 'refresh_token': credential(token)})

    def identify(self, access):
        raw = self.request('GET', USERINFO_URL, headers={'Authorization': 'Bearer ' + credential(access)})
        require(isinstance(raw, dict) and 'error' not in raw, 'invalid_userinfo')
        return credential(raw.get('sub'))  # discard email/name and every unrelated claim

    def exchange(self, access, device_id):
        raw = self.request('POST', EXCHANGE_URL,
                {'accessToken': credential(access), 'deviceId': credential(device_id), 'region': 'NZ'},
                {**self.headers, 'wx-user-timezone': 'Pacific/Auckland',
                 'X-Correlation-Id': str(uuid.uuid4())})
        if self.diagnostic_path is not None:
            require(not self.diagnostic_path.exists(), 'auth_diagnostic_already_exists')
            save_json(self.diagnostic_path, exchange_structure(raw))
        return exchange_result(raw)  # discard card/account fields and API refresh token


class OwnedSessions:
    """Access boundary for the API owner; notifier receives none of these fields."""
    def __init__(self, directory, exchange, protocol, clock):
        self.auth = IndependentAuth(directory, exchange, protocol.config, protocol, clock)
        self.protocol = protocol

    def prepare_locked(self):
        return self.auth.prepare_locked()

    def current(self):
        # Never renew merely to inspect identity or credentials.
        return {**self.auth.current(), 'headers': dict(self.protocol.headers)}

    def owner_identity(self):
        # No token or API request admission crosses the heartbeat boundary.
        return self.auth.owner_identity()
