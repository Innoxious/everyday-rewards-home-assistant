"""Read-only native feed validation. An audit never grants action admission."""
from collections import Counter
from urllib.parse import parse_qs, urlsplit

from .model import identifier, require
from .native import graphql_data

STATUSES = {'NOT_ACTIVATED', 'ACTIVATED', 'COMPLETED', 'ENDED', 'MISSED', 'PENDING'}
OFFER_SECTIONS = {'StandardOffersSection', 'ProductOffersSection'}
OTHER_SECTIONS = {'StandardBanner', 'MandyBanner', 'NoOffersCard', 'SpinSurpriseBanner',
                  'PersonalisedOffersBanner', 'OfferFeedInlineBanner', 'RewardsCtaCard',
                  'BasicCoreBroadcastBanner'}


def audit_feed(envelope, *, purpose='admission'):
    require(purpose in ('admission', 'reconciliation'), 'invalid_catalogue_purpose')
    feed = graphql_data(envelope, 'HomeOfferFeed')
    seen, pending, section_ids, links = set(), set(), set(), []
    statuses = Counter()
    for section in feed['sections']:
        require(isinstance(section, dict), 'malformed_section')
        kind = section.get('__typename')
        require(kind in OFFER_SECTIONS | OTHER_SECTIONS, 'unknown_section')
        if kind not in OFFER_SECTIONS:
            continue
        sid = identifier(section.get('sectionId'))
        require(sid not in section_ids, 'duplicate_section')
        section_ids.add(sid)
        rows = section.get('items')
        require(isinstance(rows, list), 'malformed_offers')
        for row in rows:
            require(isinstance(row, dict) and row.get('__typename') == 'RewardsOffer', 'unknown_offer_type')
            oid = identifier(row.get('offerId'))
            require(oid not in seen, 'duplicate_offer')
            seen.add(oid)
            title, status = row.get('title'), row.get('offerStatus')
            require(isinstance(title, str) and title.strip() and len(title) <= 2000
                    and not any(ord(c) < 32 for c in title), 'invalid_title')
            require(status in STATUSES, 'unknown_status')
            statuses[status] += 1
            if status == 'NOT_ACTIVATED':
                pending.add(oid)
        cta = section.get('sectionCta')
        if cta is not None:
            require(isinstance(cta, dict) and isinstance(cta.get('url'), str), 'invalid_section_link')
            parsed = urlsplit(cta['url'])
            require(parsed.scheme == 'com.woolworths.rewards' and parsed.hostname in ('offerlistpage', 'offers'),
                    'unverified_section_navigation')
            params = parse_qs(parsed.query)
            if parsed.hostname == 'offers':
                require(params.get('sectionId') == [sid], 'unverified_section_navigation')
                links.append('existing_section')
            else:
                require(len(params.get('pageName', [])) == 1, 'unverified_section_navigation')
                links.append('page_requires_read')
    boost = feed.get('boostAllInfo')
    require(isinstance(boost, dict) and type(boost.get('showButton')) is bool, 'invalid_boost_info')
    groups = boost.get('boostingGroups')
    require(isinstance(groups, list) and all(isinstance(g, str) and g and len(g) <= 512 for g in groups)
            and len(groups) == len(set(groups)), 'invalid_boost_groups')
    if purpose == 'admission':
        require(not pending or boost['showButton'] is True and groups, 'pending_without_bulk_scope')
    filters = feed.get('filters')
    filter_proof = None
    if filters is not None:
        require(isinstance(filters, list), 'invalid_filters')
        referenced = set()
        for row in filters:
            require(isinstance(row, dict) and isinstance(row.get('offerIds'), list), 'invalid_filters')
            referenced |= {identifier(oid) for oid in row['offerIds']}
        require(referenced == seen, 'incomplete_filter_coverage')
        filter_proof = True
    # These blockers remain even if the counts and filter union match the UI.
    # Membership is not inferred from an opaque group string or a human badge.
    return {'offer_count': len(seen), 'pending_count': len(pending), 'statuses': dict(statuses),
            'group_count': len(groups), 'groups_are_offer_ids': set(groups) == pending,
            'filter_union_equals_feed': filter_proof, 'section_navigation': links,
            'activation_permitted': False,
            'unresolved': ['server_current_eligibility', 'bulk_group_membership', 'feature_variable_provenance',
                           'authoritative_session_owner_integration']}
