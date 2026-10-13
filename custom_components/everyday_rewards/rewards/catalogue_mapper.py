"""Evidence-bound native read mapping and a separate read-only audit.

Installed query variables and the required capability are documented in
docs/investigation.md. Cross-query consistency is useful evidence, but cannot
prove universal feature coverage, server eligibility, or opaque bulk membership.
"""
import time
from urllib.parse import parse_qs, urlsplit

from .catalogue_audit import OFFER_SECTIONS, audit_feed
from .model import require, wire_group
from .native import graphql_data


class ReadOnlyCatalogueMapper:
    verified = False
    activation_ids_verified = False

    def __init__(self, *, shop_installed, clock=time.time, max_requests=64):
        require(type(shop_installed) is bool, 'unknown_shop_installation')
        require(type(max_requests) is int and 3 <= max_requests <= 64, 'invalid_audit_limit')
        self.variables = {'isShopAppInstalled': shop_installed,
                          'isEverydayExtraHomeTabEnabled': True,
                          'isAutoBoostFeatureEnabled': True}
        self.clock, self.max_requests = clock, max_requests

    def collect(self, api, expected):
        # Attaching this mapper must not turn a successful read into permission.
        require(False, 'native_catalogue_unverified')

    def audit(self, api):
        summary, _ = self._capture(api, api.identity())
        return {**summary, 'complete': False, 'coverage_verified': False,
                'eligibility_verified': False, 'activation_permitted': False,
                'unresolved': ['all_feature_catalogue_coverage', 'server_current_eligibility',
                               'bulk_group_membership', 'activation_reconciliation_live_validation']}

    def _capture(self, api, expected, *, purpose='admission'):
        require(purpose in ('admission', 'reconciliation'), 'invalid_catalogue_purpose')
        require(api.identity() == expected, 'identity_changed')
        started = self.clock()
        requests = 0
        context = None

        def guard():
            nonlocal context
            require(api.identity() == expected, 'identity_changed')
            require(0 <= self.clock() - started <= 60, 'stale_catalogue_audit')
            session = api.sessions.current()
            require(isinstance(session, dict) and isinstance(session.get('headers'), dict),
                    'unverified_request_context')
            headers = session['headers']
            capabilities = headers.get('x-edr-supported-capabilities', '')
            require(isinstance(capabilities, str), 'incomplete_catalogue_context')
            capabilities = frozenset(part.strip() for part in capabilities.split(','))
            require('tigerNew' in capabilities, 'incomplete_catalogue_context')
            require(headers.get('x-metis-federation') == 'true'
                    and headers.get('x-apigee-location') == 'apigeeX', 'unverified_request_context')
            if context is None:
                context = capabilities
            require(context == capabilities, 'catalogue_context_changed')

        def read(operation, variables):
            nonlocal requests
            guard()
            require(requests < self.max_requests, 'catalogue_audit_limit')
            requests += 1
            result = graphql_data(api.operation(operation, variables), operation)
            guard()
            return result

        def feed():
            value = read('HomeOfferFeed', self.variables)
            audit = audit_feed({'data': {'rewardsOfferFeed': value}}, purpose=purpose)
            return value, audit

        first, summary = feed()
        rows = _rows(first['sections'])
        known_pages = {parse_qs(urlsplit(section['sectionCta']['url']).query)['pageName'][0]
                       for section in first['sections']
                       if section['__typename'] in OFFER_SECTIONS
                       and section.get('sectionCta') is not None
                       and urlsplit(section['sectionCta']['url']).hostname == 'offerlistpage'}
        page_reads = 0
        for section in first['sections']:
            if section['__typename'] not in OFFER_SECTIONS:
                continue
            link = (section.get('sectionCta') or {}).get('url')
            if link is None or urlsplit(link).hostname != 'offerlistpage':
                continue
            page = parse_qs(urlsplit(link).query)['pageName'][0]
            # Opaque server navigation value: no timestamp or offer-ID inference.
            wire_group(page)
            result = read('OfferListPage', {'pageName': page})
            page_reads += 1
            sections = [] if result['__typename'] == 'RewardsEmptyPage' else result['sections']
            # Reuse strict section/offer/union validation without inventing groups.
            audit_feed({'data': {'rewardsOfferFeed': {'__typename': 'OfferFeed', 'errorMessage': None,
                        'sections': sections, 'boostAllInfo': first['boostAllInfo']}}}, purpose=purpose)
            require(_rows(sections) == _rows([section]), 'inconsistent_section_page')
            _validate_page_navigation(sections, result.get('footer'), known_pages)

        pending = [row for row in rows.values() if row[2] == 'NOT_ACTIVATED']
        for oid, title, status in pending:
            details = read('OfferDetailsScreen', {'offerId': oid,
                           'isShopAppInstalled': self.variables['isShopAppInstalled'], 'offerType': None})
            require((details.get('offerId'), details.get('title'), details.get('offerStatus'))
                    == (oid, title, status), 'inconsistent_offer_details')

        boost = first['boostAllInfo']
        require(isinstance(boost.get('id'), str) and bool(boost['id']), 'invalid_boost_info')
        wire_group(boost['id'])
        for group in boost['boostingGroups']:
            wire_group(group)
        current = read('BoostAllInfo', {'id': boost['id']})
        require(_boost(current) == _boost(boost), 'inconsistent_bulk_scope')
        final, final_summary = feed()
        # A catalogue can change while details/pages are read. Retry a later
        # audit; never accept a mixed snapshot or classify that as an empty feed.
        require(_signature(first) == _signature(final)
                and summary == final_summary, 'catalogue_changed_during_audit')
        guard()
        summary = {**summary, 'read_succeeded': True, 'collected_at': self.clock(),
                'query_count': requests, 'page_reads': page_reads,
                'pending_detail_reads': len(pending), 'navigation_consistent': True,
                'pending_details_consistent': True, 'bulk_scope_consistent': True}
        # Raw bodies, expiry display labels, terms and analytics never escape
        # this capture. Only selected observed rows and wire groups stay in memory.
        capture = {'rows': tuple(rows.values()), 'groups': tuple(boost['boostingGroups']),
                   'show_button': boost['showButton']}
        return summary, capture


class NativeServerBulkMapper(ReadOnlyCatalogueMapper):
    """Map the observed native UI bulk scope; never claim exact membership.

    ``verified`` means the installed wire serializer and this explicit observed
    mapping are understood. It is not global-coverage or backend-eligibility
    proof, live mutation authorization, or a production-readiness assertion.
    NativeAPI and Engine maintain their separate action approval gates.
    """
    verified = True
    # Installed repository filters returned offers against activatedOfferIds by
    # actual offerId. This is static serializer/repository evidence, not a live
    # guarantee that all mutation IDs will belong to the observed pre-action set.
    activation_ids_verified = True

    def collect(self, api, expected):
        summary, capture = self._capture(api, expected)
        return self._normalized(summary, capture, expected)

    def collect_reconciliation(self, api, expected):
        summary, capture = self._capture(api, expected, purpose='reconciliation')
        return self._normalized(summary, capture, expected)

    @staticmethod
    def _normalized(summary, capture, expected):
        return {'schema': 1, 'identity': expected.json(), 'collected_at': summary['collected_at'],
                'complete': True, 'errors': [], 'observed_complete': True,
                'scope_kind': 'native_server_bulk',
                'read_scope': 'installed_home_and_linked_pages',
                'candidate_semantics': 'native_not_activated',
                'expiry_semantics': 'server-current-eligibility',
                'offers': [{'id': oid, 'title': title, 'status': status,
                            # This is an explicitly named native-UI candidate
                            # decision, never proof of backend eligibility.
                            'eligible': status == 'NOT_ACTIVATED'}
                           for oid, title, status in capture['rows']],
                'server_bulk': {'show_button': capture['show_button'],
                                'groups': list(capture['groups'])}}


def _rows(sections):
    return {row['offerId']: (row['offerId'], row['title'], row['offerStatus'])
            for section in sections if section['__typename'] in OFFER_SECTIONS
            for row in section['items']}


def _boost(value):
    return value['id'], value['showButton'], tuple(value['boostingGroups'])


def _validate_page_navigation(sections, footer, known_pages):
    # The observed scope is the home dataset and its directly referenced pages.
    # A new continuation must be investigated explicitly, not quietly omitted
    # from a supposedly complete observed read. Existing-section links contain
    # rows already read; home page links are all read by the surrounding loop.
    section_ids = {section.get('sectionId') for section in sections
                   if section['__typename'] in OFFER_SECTIONS}
    links = [(section.get('sectionCta') or {}).get('url') for section in sections
             if section['__typename'] in OFFER_SECTIONS]
    if footer is not None:
        require(isinstance(footer, dict), 'unverified_page_footer')
        cta = footer.get('cta')
        if cta is not None:
            require(isinstance(cta, dict) and isinstance(cta.get('url'), str), 'unverified_page_footer')
            links.append(cta['url'])
    for link in links:
        if link is None:
            continue
        parsed = urlsplit(link)
        require(parsed.scheme == 'com.woolworths.rewards'
                and parsed.hostname in ('offerlistpage', 'offers'), 'unverified_page_navigation')
        params = parse_qs(parsed.query)
        if parsed.hostname == 'offerlistpage':
            require(len(params.get('pageName', [])) == 1
                    and params['pageName'][0] in known_pages, 'unexamined_page_continuation')
        else:
            require(len(params.get('sectionId', [])) == 1
                    and params['sectionId'][0] in section_ids, 'unexamined_page_continuation')


def _signature(value):
    return (_rows(value['sections']), _boost(value['boostAllInfo']),
            [(section['__typename'], section.get('sectionId'),
              (section.get('sectionCta') or {}).get('url')) for section in value['sections']])
