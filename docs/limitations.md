# Limitations (read this before enabling activation)

This integration is honest about what has and has not been verified. All of the
limitations below are deliberate, documented constraints — not fine print.

## Region: New Zealand only

- The integration is only verified against **NZ** Everyday Rewards accounts.
  The AU/EW variant is **unverified**. The library rejects any region other
  than NZ (`unsupported_region`, `exchange_region_changed`), so AU accounts
  fail cleanly rather than behaving unpredictably.
- Localisation, offers and server behaviour outside NZ have not been tested.

## Private mobile API and static app constants

- The integration drives the same private mobile Rewards API the Woolworths app
  uses. It ships **static constants lifted from the app**: client id, callback
  URI, action contract and five fixed request headers (see
  `custom_components/everyday_rewards/client_defaults.py`). These are app
  constants, not your secrets.
- **Header-digest tripwire.** The contract is
  `native-auth-26.19.0-serialized-v3:<digest>`, where `<digest>` is a hash of
  the bundled headers (`rewards/native_auth.py`). Two consequences:
  - If the app is updated and the server starts rejecting the old headers,
    activation (or any API call) can stop until this integration ships updated
    constants. Watch the repository for releases.
  - If the bundled constants are edited, the contract changes and every stored
    session is deliberately invalidated with `auth_client_changed`; users must
    reauthenticate.
- No endpoint, document or mapping is auto-discovered. Every request is
  validated against the static mapping before anything is sent or stored.

## Mapping-verification caveats (verbatim from the library)

`rewards/native_auth.py` begins with the project's own statement of what is
proven:

> One live browser login/code grant/subject read succeeded. Rewards exchange
> mapping, independent device-context acceptance and renewal remain unverified.
> Every real request requires separate live-auth approval.

For this integration specifically:

- The browser login and read-only scheduled checks have been completed on a
  live NZ household account.
- The **full live activation cycle has not yet been observed on the live
  account**: the one supervised live attempt found no eligible offers for that
  moment (`empty`, zero mutations). The intent → one bulk request →
  reconciliation → confirmed-event path is proven by the offline and HA-side
  test suites with a mocked transport, not by a live activation.
- Token renewal runs live (the **Renew** button and automatic renewal) but
  "independent device-context acceptance" remains unverified in the library's
  own terms.

## Behavioural constraints

- One account per Home Assistant instance. A second config entry is refused
  because session files are shared; multi-account support is future work.
- Activation is all-or-nothing per check: one bulk request for the eligible
  offers observed at that moment, then a fresh reconciliation read. A partially
  confirmed operation is never replayed; it is reconciled by later checks.
- The integration cannot guarantee that the retailer counts an activation the
  way the app would. The library only records a confirmation when a fresh
  independent read shows the offer activated.
- Offer titles are visible in the last-check sensor attributes and in
  notification payloads by design. Treat them as shopping-behaviour data.
- Scheduled checks are jittered by up to ±15 minutes (deterministic per
  install) and do not catch up on missed occurrences.

## Version and platform limitations

- Minimum Home Assistant **2026.10.0**; validated on 2026.10.1 (aarch64 /
  Raspberry Pi 4). The HA-side test suite requires Python 3.14.2+.
- The automated test suites are intentionally **not** part of this
  distribution repository (they live with the development source; see the
  README). HACS installs only the integration tree.
- The public flip, a fresh-HACS-install rehearsal, a scratch-instance removal
  rehearsal and repository screenshots are deferred; see the development
  project's progress ledger. This repository is private while that work is
  pending.

## No warranty

This is an unofficial personal-use project. The API may change without notice;
Woolworths may change or withdraw app functionality; activation may fail
without an error the integration can classify. See
[Legal and terms of service](legal.md).
