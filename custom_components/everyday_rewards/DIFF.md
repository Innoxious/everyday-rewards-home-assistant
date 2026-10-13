# Diff against the container library

Baseline for STEP-1 (`hass-plan/STEP-1.md`, D1 develop-in-place). The container
image's source of truth remains `everyday-rewards/rewards/` and
`everyday-rewards/graphql/`; the component copy is synced manually until the
container stack is retired (D7).

Source commit of the copied library: `487cf54f5f6a35ee96401391b516c46989b40c50`
("Deploy the Everyday Rewards checker").

## rewards/

Copy of `everyday-rewards/rewards/` (`__pycache__` excluded). Byte-identical
through STEP-6. STEP-7 introduces the first deviations (see
"rewards/ deviations (STEP-7)" below); every other file pair remains
byte-identical.

## graphql/

Relocated copy of `everyday-rewards/graphql/` into the component root as
`custom_components/everyday_rewards/graphql/`, a sibling of `rewards/`, because
`rewards/native.py:13` resolves `Path(__file__).resolve().parent.parent / 'graphql'`.
This is a location change only: file contents are identical to the source
verified by `diff -r --exclude=__pycache__`. The container keeps its own copy at
the repository root.

Deviations: none beyond the relocation.

## HA-side layout (STEP-3)

Runtime storage lives under `/config/.storage/everyday_rewards/` with the
library's `private_dir` layout. `async_setup_entry` creates `auth/`, `state/`
and `exchange/` (all 0700, idempotent); files written there are 0600 by
construction. A `notifier/` directory is deliberately **not** created: D4
retires the delivery ledger in STEP-7, so no HA-side ledger state exists.
This layout change is outside `rewards/` and does not alter the library copy.

## HA-side coordinator and scheduling (STEP-4)

New files outside `rewards/`: `coordinator.py` (coordinator + HA-native trigger
scheduler), `scheduling.py` (pure slot/jitter/next-occurrence math). Changed:
`__init__.py` (coordinator wiring, per-entry jitter seed from
`STATE_DIR/schedule.json`), `options_flow.py` (`check_times`, `timezone`),
`const.py` (option names), `strings.json`/`translations/en.json`.

Deliberate HA-side behavior that the library copy cannot express:

- Read-only slot recording: with activation disabled, `Engine.check` never
  writes a `slots` row, so `run_check` records the completed slot itself using
  `Engine.key(api.identity())` after a normal return. The `slots` payload stays
  identical to the library's own `INSERT OR IGNORE INTO slots VALUES (?,?)`;
  when STEP-5 enables activation the engine's own inserts continue to work.
- Slot identity: `YYYY-MM-DD:HH` (library form) for on-the-hour times, and
  `YYYY-MM-DD:HH:MM` for times carrying minutes, which the hour-only form
  cannot distinguish.
- Jitter: the coordinator reuses `Schedule.load` (seed file) and
  `Schedule._offset` (HMAC) unchanged; triggers are armed at
  `nominal + offset` per occurrence, with no admission window and no catch-up.

No deviations inside `rewards/`; the copy remains byte-identical.

## HA-side activation wiring and check now (STEP-5)

New file outside `rewards/`: `button.py` (one `Check now` button per entry,
unique id `{entry_id}_check_now`). Changed: `coordinator.py`
(`allow_activation` is read fresh on every refresh and passed to both
`NativeAPI(activation_approved=...)` and `Engine(activation_enabled=...)`, the
container's `LIVE_ACTIVATION_APPROVED` wiring; the mapper gate in
`rewards/native.py:104-105` still applies), `__init__.py` (`button` platform
forwarded; `async_setup` registers the `everyday_rewards.check_now` service,
whose handler resolves loaded entries at call time), `const.py`
(`SERVICE_CHECK_NOW`), `services.yaml` (new).

Deliberate HA-side behavior that the library copy cannot express:

- Read-only slot recording now applies only while activation is disabled.
  With `allow_activation` on, `Engine.check` records its own `slots` rows
  (empty and activation paths) and a reconciliation-only check does not
  consume the current slot, exactly as the container owner behaves.
- The check-now service and button call `async_check(None)`: a pending
  operation is reconciled first, slot checkpointing is skipped, and the
  normal collect/activate flow runs under the current option value.

No deviations inside `rewards/`; the copy remains byte-identical.

## HA-side entities, diagnostics and renewal (STEP-6)

New files outside `rewards/`: `entity.py` (shared device descriptor and
coordinator entity base; every unique id is `{entry_id}_{translation_key}`, so
it never derives from the account hash), `sensor.py` (four read-only sensors:
`pending_operations`, `unconfirmed`, `last_check`, `last_outcome`),
`diagnostics.py` (config-entry diagnostics + the fail-closed redaction
blocklist). Changed: `button.py` (`Renew` button and the shared device helper),
`coordinator.py` (result payload gains `pending_operations`, `updated_at` and
the last event's per-offer rows; `_status_snapshot`/`_read_last_event`
helpers; `run_renewal`), `__init__.py` (`sensor` platform forwarded),
`strings.json`/`translations/en.json` (entity names).

Deliberate HA-side behavior that the library copy cannot express:

- Payload redaction: `_read_last_event` opens `state/activation.sqlite`
  read-only (`mode=ro`) and keeps only verified titles, the
  `reported_by_mutation` flag and the event's fixed counts/outcome/timestamp
  from the most recent event row (`rewards/engine.py:262-275`). Offer IDs are
  dropped at this boundary; the data is never logged. This is the only
  HA-side read of the engine database, and it is a `SELECT` on a read-only
  connection.
- Availability: `_CoordinatorDataSensor.available` and the last-check sensor
  mirror `coordinator.last_update_success`; the outcome sensor keeps exposing
  `coordinator.last_reason`, the most recent fixed code (success or failure) so
  a failed refresh cannot hide the reason `owner_failure` or a reauth code.
- Renewal: `run_renewal` mirrors `Engine.check`'s first step
  (`rewards/engine.py:96-100`): hold both generation gates and call
  `NativeAPI.prepare()` (`OwnedSessions.prepare_locked`). No catalogue read,
  no offer mutation, no slot recording; a fresh session returns without
  network.
- Diagnostics live in `diagnostics.py`, not `__init__.py`: Home Assistant's
  diagnostics integration discovers the `diagnostics` platform module for the
  domain, so `__init__.py` could not serve the UI download. The payload is the
  allowlisted health document plus aggregate counts; identity groups are keyed
  by a sha256 prefix, never by the persisted identity key.
- `assert_redacted` (used in production and by the offline test) rejects
  forbidden keys recursively, non-fixed-code string shapes, UUIDs and long hex
  strings; its messages contain paths only.

The last-check sensor attributes carry verified offer titles, which are
documented as sensitive (shopping behavior) for STEP-10; the titles are never
logged.

No deviations inside `rewards/` through STEP-6; the copy was byte-identical
until the STEP-7 deviations below.

## HA-side event emission and notification (STEP-7)

No new files outside `rewards/`. Changed: `coordinator.py` (event emission and
the optional persistent notification), `const.py` (event and service names,
delivery comments), `diagnostics.py` (`counts.emitted_total`). No new option:
`allow_notifications` already existed.

Where at-most-once is enforced:

- `run_check` snapshots the engine's event ids before `engine.check(slot)` and
  reports exactly the events created after that snapshot; the snapshot is what
  attributes an event to the check that just ran. Payloads are re-validated
  with `rewards/notifier.py:validate_event` in the executor before they can
  leave it.
- The coordinator keeps an in-memory `_emitted_event_ids` set (plus
  `emitted_count`) per entry lifetime — never persisted, never a ledger — and
  an id in the set is never emitted again.
- A restart starts with an empty set but a fresh snapshot that already
  contains every pre-existing event, so a startup check over an old database
  re-announces nothing. No persisted watermark was needed; there is no
  delivery ledger and no notifier state directory.
- `everyday_rewards_confirmed` carries the validated event dict (the same
  document the engine stores in `events`). With `allow_notifications` true
  (read fresh at emission time, default false) one
  `persistent_notification.create` uses `message()`'s title/body and appends
  the validated click URL as the trailing body line; a failing service call is
  logged with a fixed message and never replaces the refresh result.
- `counts.emitted_total` in diagnostics is the in-memory emission count: a
  number, resets on entry reload/restart, carries no event data.

No event titles are ever logged.

## rewards/ deviations (STEP-7): ntfy transport retired

First deviations from the library copy. Exactly two files differ; the rest of
`rewards/` is still byte-identical (`diff -r` output matches this section).

### `rewards/notifier.py`

Removed symbols (reason: D4/STEP-7 retires the ntfy transport; HA event bus +
optional persistent notification replace it):

- `Ntfy` — the POST client with URL pinning (its default single-label host or
  bare https), acknowledgement parsing and the URL-pinning / acknowledgement
  guard codes. Replaced by the HA event bus and `persistent_notification`.
- `Worker` — the poll loop over the exchange outbox, the `delivery.sqlite`
  `attempts` retry ledger, `notification-owner.lock`, the `active.json`
  owner/readiness fence and the notifier `health.json`. The coordinator
  replaces it in-process; the engine's `events` primary key remains the
  dedupe authority and no HA-side ledger exists.
- Imports that existed only for those classes (`hashlib`, `json`,
  `pathlib.Path`, `socket`, `time`, `HTTPError`/`URLError`, `urlsplit`,
  `Request`/`build_opener`, `model.Blocked`, `native.NoRedirect`,
  `storage.database`/`lock`/`private_dir`/`read_json`/`save_json`).

Changed:

- `message()` returns only `{'title', 'message'}`; the `topic` (whose literal
  was the transport topic), `click` and `tags` payload fields are gone. The
  `click` URL now travels as the trailing text line of the optional persistent
  notification, built HA-side from the validated `event['click']`, so the
  `unsafe_event_link` check in `validate_event` still applies unchanged.
- The size-bound comment no longer names the retired transport.

Kept: `CLICK`, `validate_event` (including `unsafe_event_link`), `message()`
as the wording engine, and the transport-agnostic `DefiniteRejection` /
`AmbiguousSend` exception types. Those two exceptions are unused in the
component after the class removal; they are left for STEP-8's
"all of `notifier.py` except `validate_event`/`message()`" cleanup and because
the library tests import them (STEP-9 owns the test port).

### `rewards/__main__.py`

Removed: the `notifier` CLI mode (`--mode notifier`), the
`from .notifier import Ntfy, Worker` import, and the worker loop that read
`LIVE_NOTIFICATIONS_APPROVED` and its target-URL environment variable.
Reason: that mode is the transport driver; removing it is what makes "no
transport host, URL variable or topic anywhere in the component tree" true,
and keeps the copy importable after the class removal. Every other CLI mode is
byte-identical to the library; STEP-8 deletes the file in full.

### `rewards/native_auth.py` (unchanged, noted)

`OwnedSessions` (the access boundary that guaranteed a separate, credential-free
notifier process) is retained unchanged. With the worker gone it is now
in-process only: it still isolates the API-owner stack behind
`prepare_locked`/`current`/`owner_identity`, but no second process consumes it.
Kept deliberately — harmless, documents intent, and STEP-8 keeps the class.

## HA-side single-process cleanup (STEP-8)

No new files outside `rewards/`. Changed: `coordinator.py` (removed the last
exchange flock use from `run_renewal`; added
`EverydayRewardsCoordinator.async_renew`, which runs the renewal path under the
same module-level `_REFRESH_LOCK` as checks; stale engine line references
updated), `button.py` (the Renew button calls `coordinator.async_renew`; now
unused `partial`/`AUTH_DIR`/`EXCHANGE_DIR` imports dropped),
`sensor.py`/`diagnostics.py` (engine line references updated).

Deliberate HA-side behavior that the library copy cannot express:

- In-process fencing replaces the exchange flocks: checks are serialized by
  `_REFRESH_LOCK` (since STEP-4); the manual renewal path now goes through
  `async_renew` under the same lock, so a renewal can never overlap a check in
  the single HA process. `auth.py` keeps its own flock gates and
  `active.json` fence (`fence_publication`) for login/renewal admission
  atomicity — see the deviations section below.
- The config flow's `begin_login`/`finish_login` keep the auth-owned flocks
  (unchanged `auth.py`): they serialize the interactive login steps and the
  renewal admission markers, not the check path.

## rewards/ deviations (STEP-8): container-only machinery retired

Cumulative deviations from the library copy: two edited files and three
deleted files (on top of STEP-7's `notifier.py`/`__main__.py` edits);
everything else is still byte-identical (`diff -r` output matches this
section).

### Deleted files

- `rewards/__main__.py` — the CLI. Every mode has an HA equivalent (login →
  config flow, owner → coordinator, health → diagnostics; probe/import-access
  dropped; its `notifier` mode was already removed in STEP-7). Nothing in the
  component imports it.
- `rewards/session.py` — the legacy access-only `Sessions` investigation mode;
  `native_auth.py:OwnedSessions` owns the live path (its tests are kept).
- `rewards/validate_live.py` — the one-shot live probe/window; no probe
  service was exposed in STEP-6 and nothing imports it.

### `rewards/engine.py` (280 → 216 lines)

Removed symbols (reason: a single-process HA integration needs no
cross-process liveness/fence and no file outbox):

- `active()` — published `active.json` (owner/readiness fence).
- `stop_publication()` — generation-gate-locked `active.json` shutdown.
- `idle()` — heartbeat loop under `api-owner.lock`/`generation-gate.lock`.
- `export_events()` — copied event rows to `exchange/events/*.json` (the
  notifier outbox); the engine's `events` table remains the durable dedupe
  authority and the coordinator reads it in-process.
- The `api-owner.lock`/`generation-gate.lock` `with` wrapper and every
  `active.json` write inside `check()`. The remaining statement sequence of
  `check()` is identical to the source apart from the removed publication
  calls and the two now-unneeded `if identity is not None:` guards in the
  exception arms (verified by a normalized diff and the STEP-8 harness).
- Imports used only by removed methods: `Identity`, `lock`, `read_json`.

Changed:

- Constructor: `exchange` is accepted for call-signature compatibility but is
  unused; the exchange directory and `exchange/events/` are no longer created
  (`private_dir(exchange)` gone). This keeps every library call site
  (`Engine(api, state, exchange, clock, ...)`, including the coordinator and
  the source tests now running against the copy) unchanged; STEP-9 may
  simplify the signature when it ports the tests.

Kept behavior-identical: the check/reconcile core (intent → one bulk request →
fresh reconciliation → `confirmed`/`events` SQLite rows), identity fencing,
slot records, `health.json` status, `fence()`, `key()`, `catalogue_json()`,
`validate_response()`, `operation_complete()`, `reconcile()`.

### `rewards/notifier.py` (205 → 76 lines; STEP-7 removed 205→84)

Removed in STEP-8: `DefiniteRejection` and `AmbiguousSend` — the transport
exception types, unused after the STEP-7 `Ntfy`/`Worker` removal and now
removed per the STEP-8 deletion table. The module contains only `CLICK`,
`validate_event` and `message()`.

### Kept, unchanged, deliberately

- `auth.py` (byte-identical): its `api-owner.lock`/`generation-gate.lock`
  uses are the `OwnedSessions` login/renewal admission atomicity (two-stage
  renewal, crash atomicity), not engine cross-process fencing; the admission
  markers (`renewal-admission.json`, `login-intent.json`,
  `ownership-handoff.json`) stay. `fence_publication()` still writes
  `active.json` when a renewal is admitted; a read-only check on a current
  session touches none of it.
- `native_auth.py` (byte-identical, "minus nothing"), `storage.py` (`lock`
  still serves `auth.py`; the private-dir/atomic-JSON/SQLite helpers serve
  `.storage`), `schedule.py` (`schedule.lock` is the jitter-seed atomicity),
  `model.py`, `native.py`, `catalogue_audit.py`, `catalogue_mapper.py`,
  `__init__.py` (package docstring retained verbatim).
- Build-context guards: `IndependentAuth`'s `credentials_inside_build_context`
  and `NativeAuthProtocol`'s `diagnostics_inside_build_context` stay (the
  client override-file feature stays).

## Test port (STEP-9): dev-only files, no runtime change

No executable component file changed in STEP-9. The suite moved into the
component tree as `tests/` (offline, `unittest`) and `tests/ha/` (HA-side,
`pytest` + Home Assistant test harness). `tests/__init__.py` puts the component
root on `sys.path` so `import rewards` resolves to the shipped copy without
importing the Home Assistant-dependent component `__init__.py`. Inventory and
runner: `tests/README.md`; post-port counts: 136 offline + 89 HA-side (the
library suite remains 201 and covers `scripts/` tooling).

Tests deleted because their subject no longer ships in the component (each one
listed with its reason in `tests/README.md`):

- `test_cli.py` — the `rewards/__main__.py` CLI was deleted.
- `test_live_window.py` — `rewards/validate_live.py` was deleted.
- `test_handoff.py`, `test_owned_renewal_validation.py`,
  `test_probe_support.py` — they exercise `scripts/handoff_owned_session.py`,
  `scripts/validate_owned_renewal.py` and `scripts/probe_support.py`, which are
  repository-level operational tooling deliberately **not** shipped inside the
  component (`scripts/` is not part of the migration and must not be deployed
  to Home Assistant); the library suite keeps covering them.
- `test_session_native.py::SessionTests` — the legacy `rewards/session.py`
  investigation mode; `OwnedSessions` tests were kept (as `test_native.py`
  transport tests plus `test_native_auth.py`).
- Worker/idle/publication tests from `test_engine.py`, `test_native_engine.py`
  and `test_locks.py` — `Worker`, `idle()`, `active()`, `stop_publication()` and
  `export_events()` were deleted in STEP-8.

Adjusted (not deleted) tests:

- `helpers.events()` reads the engine's durable `events` table instead of the
  removed `exchange/events/*.json` outbox; `helpers.worker()` is gone.
- `test_engine.test_account_session_or_contract_changes...` asserts the engine
  health document (`reason == "identity_changed"`, `ready is False`) instead of
  the removed `exchange/active.json` publication fence.
- `test_native_auth.test_owner_renews_before_native_read...` asserts that no
  `exchange/events` outbox directory is created at all.
- `test_locks.py` keeps cross-process flock exclusivity with the lock names the
  component still uses (`api-owner.lock`, `generation-gate.lock`,
  `schedule.lock`).
- `test_notifier.py` was rewritten for the shipped module: only `title` and
  `message` in the payload (no transport `topic`/`tags`), fixed click link,
  invalid events never validate, long-title shortening bounded.

HA-side tests (`tests/ha/`) cover config-flow success and every STEP-2 failure
branch, options persistence, slot dedupe across an entry reload, exactly-once
event emission, and diagnostics redaction over the STEP-6 `FORBIDDEN_KEYS`
blocklist. They are dev-only and run in a disposable `python:3.14-slim`
container (`pytest-homeassistant-custom-component==0.13.372`, matching Home
Assistant 2026.10.1; HA 2026.10.1 requires Python >= 3.14.2, so the
`python:3.12-slim` suggestion cannot install the matching harness).

## Verification

- `diff -r --exclude=__pycache__ everyday-rewards/rewards <component>/rewards`
  → exactly two edited files (`engine.py`, `notifier.py`) and three
  source-only files (`__main__.py`, `session.py`, `validate_live.py`), all
  documented above; every other file pair is identical.
- `diff -r --exclude=__pycache__ everyday-rewards/graphql <component>/graphql` → empty
- Line reconciliation (`wc -l`): source 2202 lines across 14 files; the
  component copy 1578 lines across 11 files. Deviations: `engine.py` −64
  (280→216), `notifier.py` −129 cumulative (205→76; −8 this step),
  `__main__.py` deleted (−177), `session.py` deleted (−96),
  `validate_live.py` deleted (−158); every other file exactly equal (auth 292,
  catalogue_audit 80, catalogue_mapper 216, `__init__` 1, model 194,
  native_auth 194, native 156, schedule 69, storage 84). Nothing else differs.
- Component-tree grep: `api-owner.lock`, `generation-gate.lock`,
  `notification-owner.lock` and `active.json` appear only in
  `rewards/auth.py` (kept admission atomicity) plus the removed `Ntfy`/`Worker`
  mentions in this document; no executable code outside `auth.py` references
  them.
- A recursive grep over the component tree for the retired transport tokens
  (the URL environment variable, the transport URL and the transport topic
  literal, as listed in the STEP-7 evidence) → only this file matches the
  removed class names, which it must document; no executable file matches.
