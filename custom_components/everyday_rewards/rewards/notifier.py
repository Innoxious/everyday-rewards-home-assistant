"""No credential mount or API client; only validated completion events."""
from .model import Identity, identifier, require, stamp

CLICK = 'https://www.everydayrewards.co.nz/'


def validate_event(raw):
    require(isinstance(raw, dict) and raw.get('schema') == 1, 'invalid_event')
    identifier(raw.get('id'))
    identifier(raw.get('operation'))
    identity = Identity(**raw['identity'])
    rows = raw.get('offers')
    require(isinstance(rows, list) and rows, 'empty_event')
    seen = set()
    for row in rows:
        require(isinstance(row, dict), 'invalid_event_offer')
        oid = identifier(row.get('id'))
        require(oid not in seen, 'duplicate_event_offer')
        seen.add(oid)
        title = row.get('title')
        require(isinstance(title, str) and 0 < len(title.strip()) <= 2000
                and not any(ord(c) < 32 for c in title), 'invalid_event_title')
        require(type(row.get('reported_by_mutation')) is bool, 'invalid_event_attribution')
    for key in ('confirmed_count', 'operation_confirmed_count', 'requested_count', 'unresolved_count'):
        require(type(raw.get(key)) is int and raw[key] >= 0, 'invalid_event_counts')
    require(raw['confirmed_count'] == len(rows) <= raw['operation_confirmed_count'] <= raw['requested_count']
            and raw['operation_confirmed_count'] + raw['unresolved_count'] == raw['requested_count'], 'invalid_event_counts')
    require(type(raw.get('mutation_acknowledged')) is bool, 'invalid_event_acknowledgement')
    require(raw.get('mutation_has_errors') is None or type(raw['mutation_has_errors']) is bool, 'invalid_event_acknowledgement')
    require(type(raw.get('mutation_ids_verified', True)) is bool, 'invalid_event_acknowledgement')
    scope = raw.get('scope_kind', 'exact_membership')
    extra = raw.get('outside_candidate_reported_count', 0)
    require(scope in ('exact_membership', 'native_server_bulk') and type(extra) is int and extra >= 0
            and (scope == 'native_server_bulk' or extra == 0), 'invalid_event_scope')
    uncertain = bool(raw['unresolved_count'] or extra or not raw['mutation_acknowledged']
                     or raw['mutation_has_errors'] or not raw.get('mutation_ids_verified', True))
    require(raw.get('outcome') == ('partial_or_unknown' if uncertain else 'confirmed'), 'invalid_event_outcome')
    require(raw.get('click') == CLICK, 'unsafe_event_link')
    stamp(raw.get('created_at'))
    return identity


def message(event):
    validate_event(event)
    count = event['confirmed_count']
    title = f'Everyday Rewards: {count} boost' + ('s' if count != 1 else '') + ' confirmed'
    if event['outcome'] == 'partial_or_unknown':
        title += ' (partial or unknown)'
    ending = []
    if event.get('scope_kind') == 'native_server_bulk':
        ending.append('Counts cover the verified home feed and linked pages; the server selects the bulk groups.')
    if event.get('outside_candidate_reported_count', 0):
        ending.append(f"The response reported {event['outside_candidate_reported_count']} additional offer IDs outside the pre-action candidate set; their new transitions are unconfirmed and further activation is paused.")
    if event['operation_confirmed_count'] != count:
        ending.append(f"This operation now has {event['operation_confirmed_count']} confirmed activations in total.")
    if event['unresolved_count']:
        noun = 'pre-action candidates' if event.get('scope_kind') == 'native_server_bulk' else 'requested offers'
        ending.append(f"{event['unresolved_count']} of {event['requested_count']} {noun} remain unconfirmed; automatic activation retries are paused.")
    if not event['mutation_acknowledged']:
        ending.append('The activation request acknowledgement is unknown; these status changes were confirmed by a fresh read.')
    elif event['mutation_has_errors']:
        ending.append('The activation response reported errors; only confirmed status changes are listed.')
    ending += ['Concurrent manual activation may also explain these changes.',
               'Open Everyday Rewards to review conditions.']
    prefix, suffix = 'Confirmed newly activated:\n', '\n\n' + '\n'.join(ending)
    titles, shown = [], 0
    # Notification bodies have bounded sizes; explicitly label a shortened list.
    for row in event['offers']:
        candidate = '\n'.join(titles + ['• ' + row['title']])
        if len((prefix + candidate + suffix).encode()) > 3400:
            break
        titles.append('• ' + row['title'])
        shown += 1
    if shown < count:
        titles.append(f'Titles shortened: showing {shown} of {count} confirmed offers.')
    return {'title': title, 'message': prefix + '\n'.join(titles) + suffix}
