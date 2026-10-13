"""Durable intent -> one bulk request -> fresh reconciliation -> durable outbox."""
import hashlib
import json
from pathlib import Path
import time
import uuid

from .model import Blocked, identifier, require, validate_catalogue
from .storage import database, private_dir, save_json


class Engine:
    def __init__(self, api, state, exchange, clock=time.time, activation_enabled=False):
        self.api, self.clock, self.activation_enabled = api, clock, activation_enabled
        self.state = private_dir(state)
        self.db = database(self.state / 'activation.sqlite')
        self.db.executescript('''
          CREATE TABLE IF NOT EXISTS operations (
            id TEXT PRIMARY KEY, identity TEXT NOT NULL, status TEXT NOT NULL,
            started REAL NOT NULL, pre TEXT NOT NULL, groups_json TEXT NOT NULL,
            response TEXT, reason TEXT, unresolved INTEGER NOT NULL);
          CREATE TABLE IF NOT EXISTS confirmed (
            identity TEXT NOT NULL, offer_id TEXT NOT NULL, operation TEXT NOT NULL,
            PRIMARY KEY(identity, offer_id));
          CREATE TABLE IF NOT EXISTS events (id TEXT PRIMARY KEY, payload TEXT NOT NULL);
          CREATE TABLE IF NOT EXISTS slots (identity TEXT NOT NULL, slot TEXT NOT NULL,
            PRIMARY KEY(identity, slot));
        ''')

    def close(self):
        self.db.close()

    @staticmethod
    def key(identity):
        return json.dumps(identity.json(), sort_keys=True)

    def status(self, code, ready=False):
        # Health output has counts/reason codes, no IDs/titles/credential metadata.
        pending = self.db.execute("SELECT COUNT(*) FROM operations WHERE status != 'complete'").fetchone()[0]
        save_json(self.state / 'health.json', {'schema': 1, 'ready': ready,
                  'reason': code, 'updated_at': self.clock(), 'pending_operations': pending,
                  'activation_enabled': self.activation_enabled})

    def fence(self, expected):
        require(self.api.identity() == expected, 'identity_changed')

    def check(self, slot=None):
        try:
            if hasattr(self.api, 'prepare'):
                self.api.prepare()
            identity = self.api.identity()
            key = self.key(identity)
            # Never reconcile/notify/checkpoint an old session as the current one.
            with self.db:
                self.db.execute("UPDATE operations SET status='fenced', reason='identity_changed' "
                                "WHERE identity != ? AND status != 'complete'", (key,))
            pending = self.db.execute("SELECT * FROM operations WHERE identity=? AND status != 'complete' "
                                      "ORDER BY started LIMIT 1", (key,)).fetchone()
            if pending is not None:
                result = self.reconcile(pending, identity)
                self.fence(identity)
                ready = self.operation_complete(pending['id'])
                self.status('reconciled' if ready else 'activation_requires_review', ready=ready)
                return result
            if slot is not None and self.db.execute('SELECT 1 FROM slots WHERE identity=? AND slot=?',
                                                    (key, slot)).fetchone():
                self.fence(identity)
                self.status('slot_already_checked', ready=True)
                return {'confirmed': 0, 'unresolved': 0}
            pre = validate_catalogue(self.api.collect(), identity, self.clock())
            self.fence(identity)
            recorded = {row[0] for row in self.db.execute('SELECT offer_id FROM confirmed WHERE identity=?', (key,))}
            require(not recorded & set(pre.eligible(self.clock())), 'activated_offer_regressed')
            if not self.activation_enabled:
                self.status('live_activation_disabled')
                return {'confirmed': 0, 'unresolved': len(pre.eligible(self.clock()))}
            if not pre.eligible(self.clock()):
                # Empty success has no completion event or notification.
                with self.db:
                    if slot is not None:
                        self.db.execute('INSERT OR IGNORE INTO slots VALUES (?,?)', (key, slot))
                self.fence(identity)
                self.status('empty', ready=True)
                return {'confirmed': 0, 'unresolved': 0}
            # Revalidate freshness and the selected eligibility policy
            # immediately before admission. Never trim server groups.
            validate_catalogue(self.catalogue_json(pre), identity, self.clock())
            self.fence(identity)
            op_id, started = uuid.uuid4().hex, self.clock()
            eligible = pre.eligible(started)
            require(eligible, 'deadline_elapsed')
            rows = [{'id': o.id, 'title': o.title, 'status': o.status,
                     'activate_before': o.activate_before,
                     'expiry_semantics': pre.expiry_semantics,
                     'scope_kind': pre.scope_kind} for o in eligible.values()]
            # A committed intent is considered potentially sent after any crash.
            with self.db:
                self.db.execute('INSERT INTO operations VALUES (?,?,?,?,?,?,?,?,?)',
                                (op_id, key, 'intent', started, json.dumps(rows), json.dumps(pre.groups),
                                 None, None, len(rows)))
                if slot is not None:
                    self.db.execute('INSERT OR IGNORE INTO slots VALUES (?,?)', (key, slot))
            self.fence(identity)
            try:
                response = self.api.activate(pre.groups)
                response = self.validate_response(response, set(eligible), pre.scope_kind)
                with self.db:
                    self.db.execute("UPDATE operations SET response=?, status='reconciling' WHERE id=?",
                                    (json.dumps(response), op_id))
            except Exception:
                # Error may occur after server success. No automatic retry.
                with self.db:
                    self.db.execute("UPDATE operations SET status='uncertain', reason='mutation_uncertain' WHERE id=?",
                                    (op_id,))
            self.fence(identity)
            operation = self.db.execute('SELECT * FROM operations WHERE id=?', (op_id,)).fetchone()
            result = self.reconcile(operation, identity)
            self.fence(identity)
            ready = self.operation_complete(op_id)
            self.status('reconciled' if ready else 'activation_requires_review', ready=ready)
            return result
        except Blocked as error:
            self.status(str(error))
            raise
        except Exception:
            self.status('owner_failure')
            raise Blocked('owner_failure') from None

    @staticmethod
    def catalogue_json(pre):
        from datetime import datetime, timezone
        rows = [dict(id=o.id, title=o.title, status=o.status, eligible=o.eligible) for o in pre.offers]
        if pre.expiry_semantics == 'activation-exclusive-offset':
            for row, offer in zip(rows, pre.offers):
                row.update(deadline_kind='activation', activate_before=datetime.fromtimestamp(
                    offer.activate_before, timezone.utc).isoformat())
        if pre.scope_kind == 'native_server_bulk':
            return {'schema': 1, 'identity': pre.identity.json(), 'complete': True, 'errors': [],
                    'scope_kind': pre.scope_kind, 'read_scope': 'installed_home_and_linked_pages',
                    'observed_complete': True, 'candidate_semantics': 'native_not_activated',
                    'expiry_semantics': pre.expiry_semantics, 'collected_at': pre.collected_at,
                    'server_bulk': {'show_button': pre.bulk_show_button, 'groups': list(pre.groups)},
                    'offers': rows}
        return {'schema': 1, 'identity': pre.identity.json(), 'complete': True, 'errors': [],
                'coverage_verified': True, 'eligibility_verified': True,
                'expiry_semantics': pre.expiry_semantics, 'collected_at': pre.collected_at,
                'boosting_groups': list(pre.groups), 'group_members': pre.members,
                'offers': rows}

    @staticmethod
    def validate_response(response, eligible, scope_kind='exact_membership'):
        require(isinstance(response, dict), 'invalid_activation_response')
        ids = response.get('activated_ids')
        require(isinstance(ids, list) and all(isinstance(i, str) for i in ids)
                and len(ids) == len(set(ids))
                and (scope_kind == 'native_server_bulk' or set(ids) <= eligible), 'invalid_activation_ids')
        for oid in ids:
            identifier(oid)
        require(type(response.get('has_errors')) is bool and
                type(response.get('ids_semantics_verified')) is bool, 'invalid_activation_response')
        return {name: response[name] for name in ('activated_ids', 'has_errors', 'ids_semantics_verified')}

    def operation_complete(self, operation_id):
        return self.db.execute('SELECT status FROM operations WHERE id=?',
                               (operation_id,)).fetchone()[0] == 'complete'

    def reconcile(self, operation, identity):
        # A fresh full read, independent of mutation-provided feed/cached UI.
        raw = self.api.collect_reconciliation() if hasattr(self.api, 'collect_reconciliation') else self.api.collect()
        post = validate_catalogue(raw, identity, self.clock(), after=operation['started'],
                                  purpose='reconciliation')
        self.fence(identity)
        before = {row['id']: row for row in json.loads(operation['pre'])}
        require(all(row.get('expiry_semantics', 'activation-exclusive-offset') == post.expiry_semantics
                    for row in before.values()), 'eligibility_policy_changed')
        require(all(row.get('scope_kind', 'exact_membership') == post.scope_kind
                    for row in before.values()), 'catalogue_scope_changed')
        statuses = {offer.id: offer for offer in post.offers}
        confirmed = {oid for oid in before if oid in statuses and statuses[oid].status == 'ACTIVATED'}
        # Missing/ENDED/COMPLETED/PENDING do not prove new activation. Preserve
        # confirmations already made with an earlier complete read.
        previous = {row[0] for row in self.db.execute('SELECT offer_id FROM confirmed WHERE operation=?',
                                                     (operation['id'],))}
        confirmed |= previous
        unresolved = len(set(before) - confirmed)
        response = json.loads(operation['response']) if operation['response'] else None
        attributed = set(response['activated_ids']) if response and response['ids_semantics_verified'] else set()
        extra_count = len(attributed - set(before))
        uncertain = bool(unresolved or extra_count or response is None or response['has_errors']
                         or not response['ids_semantics_verified'])
        native_uncertain = post.scope_kind == 'native_server_bulk' and uncertain
        with self.db:
            new = []
            for oid in sorted(confirmed - previous):
                if self.db.execute('INSERT OR IGNORE INTO confirmed VALUES (?,?,?)',
                                   (operation['identity'], oid, operation['id'])).rowcount:
                    # Title was validated on admission; require the current
                    # authoritative title when making a new confirmation.
                    new.append({'id': oid, 'title': statuses[oid].title,
                                'reported_by_mutation': oid in attributed})
            if new:
                event_id = hashlib.sha256(json.dumps([operation['id'], sorted(o['id'] for o in new)]).encode()).hexdigest()
                event = {'schema': 1, 'id': event_id, 'operation': operation['id'],
                         'identity': identity.json(), 'offers': new, 'confirmed_count': len(new),
                         'operation_confirmed_count': len(confirmed), 'requested_count': len(before),
                         'unresolved_count': unresolved, 'outcome': 'partial_or_unknown' if uncertain else 'confirmed',
                         'scope_kind': post.scope_kind, 'outside_candidate_reported_count': extra_count,
                         'mutation_acknowledged': response is not None,
                         'mutation_ids_verified': response['ids_semantics_verified'] if response else False,
                         'mutation_has_errors': response['has_errors'] if response else None,
                         'created_at': self.clock(), 'click': 'https://www.everydayrewards.co.nz/'}
                self.db.execute('INSERT OR IGNORE INTO events VALUES (?,?)', (event_id, json.dumps(event)))
            self.db.execute('UPDATE operations SET status=?, unresolved=? WHERE id=?',
                            ('complete' if unresolved == 0 and extra_count == 0 and not native_uncertain else 'requires_review',
                             unresolved, operation['id']))
        return {'confirmed': len(confirmed), 'unresolved': unresolved}
