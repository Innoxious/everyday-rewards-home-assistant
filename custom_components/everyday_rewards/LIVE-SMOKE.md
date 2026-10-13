# Live smoke checklist (manual, supervised)

One full cycle on the household instance: **login → read-only check →
supervised activation → reauth → reload**. Each stage lists the exact UI /
service steps and the fixed reason codes that should appear. Nothing here is
automated and nothing mutates the account until stage 3, which is a **single
supervised check** and is currently the open milestone (see the bottom).

This checklist is written for a Home Assistant OS instance reachable as
`root@<your-ha-host>` (the `core_ssh` add-on started for the session), with
`/config` as the configuration directory. The component stores its state at
`/config/.storage/everyday_rewards/`; the default options are
`{allow_activation:false, allow_notifications:false,
check_times:["08:00","14:00","20:00"], timezone:<local>}`. Read `true`, `false`
and the reason codes below as the expected values for a correctly installed
instance.

## Stage 0 — preconditions

1. Component deployed (tar pipe) and `ha core check` clean; entry is `loaded`
   with `supports_options: true`.
2. Options are OFF: Settings → Devices & Services → **Everyday Rewards** →
   **Configure**; `allow_activation` and `allow_notifications` unchecked.
3. Read-only baseline (SSH; never prints secrets):

   ```sh
   ssh root@<your-ha-host> \
     'sqlite3 /config/.storage/everyday_rewards/state/activation.sqlite \
      "select (select count(*) from operations), (select count(*) from confirmed), (select count(*) from events), (select count(*) from slots);"'
   ```

Expected: `0|0|0|<n>` (no operations/confirmations/events; slot rows from
read-only checks are fine).

## Stage 1 — login

1. Settings → Devices & Services → **Add Integration** → **Everyday Rewards**.
2. Open the shown authorize URL in a browser, sign in, copy the complete
   callback URL from the address bar.
3. Paste it into **Callback URL** and submit.
4. Verify: entry created as `Everyday Rewards (<account-hash prefix>)`,
   `loaded`; `sha256` of
   `/config/.storage/everyday_rewards/auth/owned-session.json` unchanged when
   re-running this stage on an already logged-in instance (no re-login prompt).

Expected codes: none on success. On failure the form/abort shows one fixed code
only — callback problems (`wrong_callback`, `login_state_mismatch`,
`login_issuer_mismatch`, `login_refused`, `missing_authorization_code`,
`duplicate_callback_parameter`, `invalid_callback`, `invalid_credential`) stay
on the form; `login_expired`, `login_outcome_uncertain`, `auth_client_changed`
abort and require restarting the flow; a leftover session shows the explicit
**replace** step. The pasted URL is never echoed into the log.

## Stage 2 — read-only check

1. Developer Tools → Actions → `everyday_rewards.check_now` → **Perform
   action** (equivalently: press `button.everyday_rewards_check_now`).
2. Expected log line (fixed codes/counts only):

   ```text
   Everyday Rewards check finished: slot=manual reason=live_activation_disabled confirmed=0 unresolved=0
   ```

3. Expected sensors: `pending_operations = 0`, `unconfirmed = 0`,
   `last_outcome = live_activation_disabled`, `last_check` advances.
4. Re-run the Stage-0 query: `operations`, `confirmed`, `events` stay `0`.
5. Scheduled/duplicate checks for an already-completed slot log
   `reason=slot_already_checked` instead of reading again.

Other codes seen here: `owner_failure` (unexpected error, check HA logs for the
domain's fixed line), `stale_catalogue` / `incomplete_catalogue` (a read was not
trustworthy — no mutation, retry next schedule).

## Stage 3 — supervised activation (OPEN MILESTONE)

Only run this stage when a **fresh `NOT_ACTIVATED` offer is known** (for example
the morning an offer drop is expected). The container family may already have
taken the day's offers; if the check reports `empty`, record it and stop — do
not retry. `allow_activation` stays OFF at all other times.

1. Confirm fresh candidates exist (read-only): run Stage 2 first; if the
   outcome is `empty`, stop.
2. Settings → Devices & Services → **Everyday Rewards** → **Configure**, tick
   `allow_activation`, submit. Verify `allow_activation:true` in
   `/config/.storage/core.config_entries`.
3. Invoke `everyday_rewards.check_now` **once**. Expected outcomes:
   - `reason=reconciled`, `confirmed=<n>`, `unresolved=0` — full success;
     one bulk request was sent.
   - `reason=empty`, `confirmed=0` — no eligible offers at that moment; stop,
     no retry.
   - `reason=activation_requires_review` — partial/unknown result; the
     operation is fenced and only reconciliation will run next; stop.
4. Verify: sensors reflect the counts; exactly one
   `everyday_rewards_confirmed` event for each new event id (Developer Tools →
   Events → listen to `everyday_rewards_confirmed`; firing is at-most-once per
   event and never repeats after a reload). With `allow_notifications` on, one
   persistent notification shows the validated wording plus the click URL.
5. Re-run the Stage-0 query: `operations=1` (status `complete` or
   `requires_review`), `confirmed=<n>+2·0`, `events=1`, no mutation replay on
   any later check.
6. **Immediately untick `allow_activation`** in Configure and verify it is
   `false` in `core.config_entries`.

## Stage 4 — reauth

1. SSH: `mv /config/.storage/everyday_rewards/auth/owned-session.json
   /config/.storage/everyday_rewards/auth/owned-session.json.forced`
   (never delete it; reauth archives anyway).
2. Reload the entry (Developer Tools → YAML → reload, or
   `POST /api/config/config_entries/entry/{id}/reload`). Expected: the entry
   goes `setup_error`/reauth is offered with the fixed reason
   `owned_session_missing`; the UI shows **Reauthenticate**.
3. Complete the same browser login as Stage 1 through the reauth flow.
4. Verify: entry back to `loaded`, `unique_id` and title unchanged (same
   account), a new `owned-session.json` exists (0600), and
   `status`/`setup_error` reason cleared.

Reauth reason codes that must route to **Reauthenticate** instead of crashing:
`identity_mismatch`, `identity_changed`, `auth0_admitted`,
`exchange_admitted`, `renewal_outcome_uncertain`, `owned_session_missing`,
`auth_client_changed`.

## Stage 5 — reload / restart persistence

1. Reload the entry (or `ha core restart`).
2. Verify: entry stays `loaded`; startup check logs
   `reason=live_activation_disabled`; sensors repopulate from `health.json`.
3. Re-run the Stage-0 query: counts unchanged from the end of Stage 3 (no slot
   replay: an already-completed slot logs `slot_already_checked` when armed
   again); `allow_activation` still `false`.
4. File modes: storage root and `auth/ state/ exchange/` `0700`; every file
   `0600`.
5. Diagnostics (Settings → Devices & Services → Everyday Rewards → Download
   diagnostics) contains only `health` + `counts` — no session contents,
   tokens, device id, account key, offer IDs or titles.

## Open milestone and current state

- The live mutation cycle (intent → one bulk request → `reconciled` event) has
  **not yet been observed on the live account**: the one approved supervised
  check (2026-10-13) returned `empty` because the container family had already
  taken the day's offers. It is proven offline only
  (`tests/ha/test_coordinator.py` plus the mocked-transport suite).
- Until Stage 3 is completed for real, `allow_activation` must stay **OFF**;
  every scheduled and manual check remains read-only.
