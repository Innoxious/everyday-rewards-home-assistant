"""Internal validated contract, NOT assumed native GraphQL wire fields."""
from dataclasses import dataclass
from datetime import datetime
import math
import re
from typing import Optional


class Blocked(RuntimeError):
    """Public exceptions contain a fixed reason code, never account values."""


def require(condition, code):
    if not condition:
        raise Blocked(code)


def identifier(value):
    require(isinstance(value, str) and re.fullmatch(r'[A-Za-z0-9_.:-]{1,128}', value),
            'invalid_identity')
    return value


def stamp(value):
    require(type(value) in (int, float) and math.isfinite(value), 'invalid_timestamp')
    return value


def wire_group(value):
    # Server group strings are opaque wire values, not necessarily offer IDs.
    # Preserve punctuation/serialization; never use them as paths or commands.
    require(isinstance(value, str) and 0 < len(value) <= 1024 and value.isascii()
            and not any(ord(c) < 32 or ord(c) == 127 for c in value), 'invalid_boost_group')
    return value


def deadline(value):
    """Only a verified activation deadline with explicit offset, exclusive cutoff."""
    require(isinstance(value, str), 'missing_activation_deadline')
    try:
        parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
        require(parsed.tzinfo is not None, 'ambiguous_activation_deadline')
        return parsed.timestamp()
    except (ValueError, OverflowError):
        raise Blocked('invalid_activation_deadline') from None


@dataclass(frozen=True)
class Identity:
    account: str  # locally keyed opaque account identifier, never CRN
    generation: str  # authoritative session lifetime, not access-token rotation
    region: str
    contract: str  # changes to verified mapping invalidate outstanding work

    def __post_init__(self):
        identifier(self.account)
        identifier(self.generation)
        identifier(self.contract)
        require(self.region == 'NZ', 'unsupported_region')

    def json(self):
        return dict(account=self.account, generation=self.generation,
                    region=self.region, contract=self.contract)


@dataclass(frozen=True)
class Offer:
    id: str
    title: str
    status: str
    eligible: bool
    activate_before: Optional[float]


@dataclass(frozen=True)
class Catalogue:
    identity: Identity
    collected_at: float
    offers: tuple
    groups: tuple
    members: dict
    expiry_semantics: str
    scope_kind: str = 'exact_membership'
    bulk_show_button: Optional[bool] = None

    def eligible(self, now):
        return {offer.id: offer for offer in self.offers
                if offer.status == 'NOT_ACTIVATED' and offer.eligible
                and (self.expiry_semantics == 'server-current-eligibility'
                     or now < offer.activate_before)}


def validate_catalogue(raw, identity, now, after=None, *, purpose='admission'):
    require(purpose in ('admission', 'reconciliation'), 'invalid_catalogue_purpose')
    require(isinstance(raw, dict) and raw.get('schema') == 1, 'invalid_catalogue')
    scope = raw.get('scope_kind', 'exact_membership')
    require(scope in ('exact_membership', 'native_server_bulk'), 'unknown_catalogue_scope')
    native_bulk = scope == 'native_server_bulk'
    if native_bulk:
        # This is an observed installed-UI dataset and a server-offered action.
        # It proves neither global catalogue coverage nor per-group membership
        # nor backend eligibility of each NOT_ACTIVATED candidate.
        require(type(raw['schema']) is int, 'invalid_catalogue')
        require(set(raw) == {'schema', 'identity', 'complete', 'errors', 'collected_at',
                            'offers', 'expiry_semantics', 'scope_kind', 'read_scope',
                            'observed_complete', 'candidate_semantics', 'server_bulk'},
                'mixed_native_scope_contract')
        require(raw.get('read_scope') == 'installed_home_and_linked_pages'
                and raw.get('observed_complete') is True, 'incomplete_observed_scope')
        require(raw.get('candidate_semantics') == 'native_not_activated',
                'unverified_candidate_semantics')
    require(raw.get('identity') == identity.json(), 'identity_changed')
    require(raw.get('complete') is True and raw.get('errors') == [], 'incomplete_catalogue')
    collected = stamp(raw.get('collected_at'))
    require(0 <= now - collected <= 60, 'stale_catalogue')
    require(after is None or collected >= after, 'pre_action_catalogue')
    # Exact-membership synthetic/verified adapters retain their stronger proof.
    if not native_bulk:
        require(raw.get('coverage_verified') is True, 'unverified_coverage')
        require(raw.get('eligibility_verified') is True, 'unverified_eligibility')
    policy = raw.get('expiry_semantics')
    require(policy in ('activation-exclusive-offset', 'server-current-eligibility'), 'unverified_expiry')
    if native_bulk:
        require(policy == 'server-current-eligibility', 'mixed_native_scope_policy')
    rows = raw.get('offers')
    require(isinstance(rows, list), 'missing_offers')
    offers, seen = [], set()
    statuses = {'NOT_ACTIVATED', 'ACTIVATED', 'COMPLETED', 'ENDED', 'MISSED', 'PENDING'}
    for row in rows:
        require(isinstance(row, dict), 'malformed_offer')
        if native_bulk:
            require(set(row) == {'id', 'title', 'status', 'eligible'}, 'mixed_native_offer_contract')
        oid = identifier(row.get('id'))
        require(oid not in seen, 'duplicate_offer')
        seen.add(oid)
        title = row.get('title')
        require(isinstance(title, str) and 0 < len(title.strip()) <= 2000
                and not any(ord(c) < 32 for c in title), 'invalid_title')
        require(isinstance(row.get('status'), str) and row['status'] in statuses, 'unknown_status')
        require(type(row.get('eligible')) is bool, 'unknown_eligibility')
        if native_bulk:
            require(row['eligible'] == (row['status'] == 'NOT_ACTIVATED'),
                    'inconsistent_native_candidate')
        if policy == 'activation-exclusive-offset':
            # Shopping dates cannot substitute for verified activation cutoffs.
            require(row.get('deadline_kind') == 'activation', 'wrong_deadline_kind')
            cutoff = deadline(row.get('activate_before'))
        else:
            # Explicit server eligibility policy: never fabricate a cutoff from
            # labels or substitute infinity. Coverage/eligibility/group proof
            # and a fresh complete read remain required above and below.
            require('deadline_kind' not in row and 'activate_before' not in row,
                    'mixed_eligibility_policy')
            cutoff = None
        offers.append(Offer(oid, title, row['status'], row['eligible'], cutoff))
    if native_bulk:
        bulk = raw.get('server_bulk')
        require(isinstance(bulk, dict) and set(bulk) == {'show_button', 'groups'}
                and type(bulk.get('show_button')) is bool, 'invalid_server_bulk')
        require(isinstance(bulk.get('groups'), (list, tuple)), 'invalid_server_bulk')
        groups = tuple(wire_group(value) for value in bulk['groups'])
        require(len(groups) == len(set(groups)), 'duplicate_group')
        catalogue = Catalogue(identity, collected, tuple(offers), groups, {}, policy, scope,
                              bulk['show_button'])
        candidates = catalogue.eligible(now)
        if purpose == 'admission':
            if candidates:
                require(bulk['show_button'] and bool(groups), 'unavailable_server_bulk')
            else:
                # Live verification established that hidden buttons can retain
                # opaque groups after activation. Their presence authorizes no
                # action; a visible button with no observed candidates blocks.
                require(bulk['show_button'] is False, 'unobserved_server_bulk_candidates')
        # Reconciliation validates this complete status read without asking if
        # it is ready to admit a future action. All shape/freshness/scope/identity
        # and status guards above remain enforced. No mutation is admitted here.
        return catalogue
    groups, members = raw.get('boosting_groups'), raw.get('group_members')
    require(isinstance(groups, list) and isinstance(members, dict), 'unknown_group_coverage')
    require(len(groups) == len(set(map(str, groups))), 'duplicate_group')
    groups = tuple(wire_group(group) for group in groups)
    require(set(groups) == set(members), 'unknown_group_coverage')
    mapped = set()
    for group in groups:
        values = members[group]
        require(isinstance(values, list) and values, 'empty_group')
        require(len(values) == len(set(map(str, values))), 'duplicate_group_member')
        values = {identifier(value) for value in values}
        require(values <= seen and not mapped & values, 'unknown_group_coverage')
        mapped |= values
    catalogue = Catalogue(identity, collected, tuple(offers), groups, members, policy, scope)
    # All bulk members must be eligible/unexpired, and the pending set fully covered.
    require(mapped == set(catalogue.eligible(now)), 'unsafe_bulk_scope')
    return catalogue
