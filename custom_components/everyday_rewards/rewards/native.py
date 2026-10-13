"""Installed native operations, bounded transport and explicit action gating."""
import json
from pathlib import Path
import re
import ssl
import uuid
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, HTTPSHandler, Request, build_opener

from .model import Blocked, identifier, require, wire_group

ENDPOINT = 'https://prod.mobile-api.woolworths.com.au/zeus/metis/v1/rewards/graphql'
DOCUMENTS = Path(__file__).resolve().parent.parent / 'graphql'
ROOTS = {'HomeOfferFeed': 'rewardsOfferFeed', 'OfferListPage': 'rewardsOffersListPage',
         'OfferDetailsScreen': 'rewardsOfferDetails', 'BoostAllInfo': 'boostAllInfo',
         'PersonalisedOffers': 'personalisedOffers', 'ActivateOffers': 'activateOffers'}


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result, 'duplicate_response_field')
        result[key] = value
    return result


def invalid_constant(_):
    raise Blocked('invalid_json')


def transport(url, payload, headers, timeout=25, opener=None):
    opener = opener or build_opener(NoRedirect(), HTTPSHandler(context=ssl.create_default_context()))
    req = Request(url, data=json.dumps(payload, allow_nan=False).encode(),
                  headers={'Content-Type': 'application/json', **headers}, method='POST')
    try:
        with opener.open(req, timeout=timeout) as response:
            require(response.status == 200, 'http_failure')
            body = response.read(8 * 1024 * 1024 + 1)
            require(len(body) <= 8 * 1024 * 1024, 'response_too_large')
            return json.loads(body, object_pairs_hook=unique_object, parse_constant=invalid_constant)
    except HTTPError:
        raise Blocked('http_failure') from None
    except (URLError, OSError, TimeoutError):
        raise Blocked('transport_uncertain') from None
    except (ValueError, UnicodeError):
        raise Blocked('invalid_json') from None


def graphql_data(raw, operation):
    require(isinstance(raw, dict) and not raw.get('errors')
            and raw.get('errors', []) in ([], None), 'graphql_failure')
    data = raw.get('data')
    require(isinstance(data, dict) and isinstance(data.get(ROOTS[operation]), dict), 'missing_graphql_data')
    value = data[ROOTS[operation]]
    typename = value.get('__typename')
    if operation == 'HomeOfferFeed':
        require(typename == 'OfferFeed' and 'errorMessage' in value
                and value['errorMessage'] is None and isinstance(value.get('sections'), list), 'invalid_offer_feed')
    elif operation == 'OfferListPage':
        require(typename in ('RewardsOffersSection', 'RewardsEmptyPage'), 'unknown_offer_page')
        if typename == 'RewardsOffersSection':
            require(isinstance(value.get('sections'), list), 'invalid_offer_page')
    elif operation == 'OfferDetailsScreen':
        require(typename == 'RewardsOffer', 'unknown_offer_details')
    elif operation == 'PersonalisedOffers':
        require(typename in ('AvailablePersonalisedOffers', 'BoostedPersonalisedOffers', 'EndedPersonalisedOffers')
                and isinstance(value.get('offers'), list), 'unknown_personalised_offers')
    elif operation == 'BoostAllInfo':
        require(typename == 'BoostAllInfo' and isinstance(value.get('id'), str)
                and type(value.get('showButton')) is bool and isinstance(value.get('boostingGroups'), list)
                and all(isinstance(group, str) for group in value['boostingGroups']), 'invalid_boost_info')
    return value


class NativeAPI:
    def __init__(self, sessions, mapper=None, sender=transport, activation_approved=False):
        self.sessions, self.mapper, self.sender = sessions, mapper, sender
        self.activation_approved = activation_approved

    def identity(self):
        from .model import Identity
        return Identity(**self.sessions.current()['identity'])

    def owner_identity(self):
        """Pure heartbeat identity, separate from valid API access admission."""
        if hasattr(self.sessions, 'owner_identity'):
            return self.sessions.owner_identity()
        return self.identity()

    def prepare(self):
        if hasattr(self.sessions, 'prepare_locked'):
            # Called only by the API owner already holding both generation gates.
            self.sessions.prepare_locked()

    def operation(self, name, variables, mutation=False):
        require(name in ROOTS, 'unknown_operation')
        require(mutation == (name == 'ActivateOffers'), 'wrong_operation_kind')
        if mutation:
            require(self.activation_approved and self.mapper is not None
                    and self.mapper.verified is True, 'live_activation_disabled')
        self.prepare()
        session = self.sessions.current()
        query = (DOCUMENTS / (name + '.graphql')).read_text()
        document = re.sub(r'#[^\n]*', '', query).lstrip()
        require(document.startswith('mutation ' if mutation else 'query '), 'wrong_document_kind')
        headers = {**session['headers'], 'Authorization': 'Bearer ' + session['access_token'],
                   'X-Correlation-Id': str(uuid.uuid4()), 'wx-user-timezone': 'Pacific/Auckland'}
        return self.sender(ENDPOINT, {'operationName': name, 'query': query, 'variables': variables}, headers)

    def collect(self):
        # A concrete adapter names its observed read scope. Mapper verification
        # establishes mapping/serialization, never mutation approval or global
        # feature/backend eligibility guarantees.
        require(self.mapper is not None and self.mapper.verified is True, 'native_catalogue_unverified')
        expected = self.identity()
        result = self.mapper.collect(self, expected)
        require(self.identity() == expected, 'identity_changed')
        return result

    def collect_reconciliation(self):
        # A status-only read for an existing durable intent. It cannot admit an
        # activation; Engine separately validates it for reconciliation purpose.
        require(self.mapper is not None and self.mapper.verified is True
                and hasattr(self.mapper, 'collect_reconciliation'), 'native_catalogue_unverified')
        expected = self.identity()
        result = self.mapper.collect_reconciliation(self, expected)
        require(self.identity() == expected, 'identity_changed')
        return result

    def activate(self, groups):
        require(self.mapper is not None and self.mapper.verified is True, 'native_catalogue_unverified')
        require(isinstance(groups, (list, tuple)) and groups, 'invalid_boost_groups')
        groups = [wire_group(group) for group in groups]
        require(len(groups) == len(set(groups)), 'duplicate_group')
        variables = {'input': {'offerGroup': list(groups)}}
        raw = self.operation('ActivateOffers', variables, mutation=True)
        data = graphql_data(raw, 'ActivateOffers')
        require(data.get('__typename') == 'OfferActivation', 'unknown_activation_response')
        ids, details = data.get('activatedOfferIds'), data.get('activationDetails')
        require(isinstance(ids, list) and all(isinstance(i, str) for i in ids)
                and len(ids) == len(set(ids)), 'invalid_activation_ids')
        for oid in ids:
            identifier(oid)
        # Installed OfferActivationFields.c is a nullable ActivationDetails
        # object, not a list. Only its error variant is statically established.
        require(details is None or isinstance(details, dict) and
                details.get('__typename') == 'ActivationDetailsError' and
                isinstance(details.get('errorMessage'), str), 'unknown_activation_details')
        # Never persist raw errors, feed, analytics or unrelated account fields.
        return {'activated_ids': ids, 'has_errors': bool(details),
                'ids_semantics_verified': self.mapper.activation_ids_verified is True}
