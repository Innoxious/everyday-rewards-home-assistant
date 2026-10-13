# Everyday Rewards for Home Assistant

A private, standalone Home Assistant custom integration for
[Everyday Rewards](https://www.everydayrewards.co.nz/) (Woolworths New Zealand).
It signs in to the same mobile Rewards API the phone app uses, checks your offers
on a schedule, and can optionally activate eligible offers for you.

**Status: v0.1.0, private repository.** HACS does not support private
repositories; use [manual installation](docs/installation.md) while this
repository is private. `hacs.json` and the HACS-ready layout are already in
place for the planned public flip.

> **Honest summary.** This integration is built on a private mobile API and
> static constants extracted from the Rewards app. It is **NZ-only**, it is
> **not affiliated with Woolworths**, and automating offer activation may sit in
> tension with the retailer's terms. Read
> [Limitations](docs/limitations.md) and [Legal and terms of service stance](docs/legal.md)
> before using it.

## What it does

- Scheduled checks of your Everyday Rewards offers (default 08:00, 14:00 and
  20:00 local time, each shifted by a small per-install offset).
- **Read-only by default.** Nothing is activated until you explicitly enable
  "Allow live activation" in the integration options.
- With activation enabled, eligible offers are activated with one bulk request
  per check, followed by a fresh reconciliation read; activation is
  at-most-once and never replayed after a restart.
- Sensors: pending operations, unconfirmed offers, last check, last outcome.
- Buttons: **Check now** (runs the same check immediately) and **Renew**
  (renews the stored session; no catalogue read, no activation).
- For each newly confirmed activation, an `everyday_rewards_confirmed` event is
  fired on the Home Assistant event bus. An optional persistent notification
  can be enabled; sending to a phone or ntfy is a documented user automation
  (see [Notifications](docs/notifications.md)).

## Requirements

- Home Assistant **2026.10.0 or newer** (validated on 2026.10.1, aarch64).
  The HA-side tests are pinned to the same version.
- An Everyday Rewards account in **New Zealand** (the AU/EW variant is not
  verified and is rejected).
- A browser on any device to complete the sign-in once (the callback URL is
  pasted back into the integration).

## Installation

See [docs/installation.md](docs/installation.md) for the manual installation
steps (private repository) and the future HACS procedure.

## Configuration

See [docs/configuration.md](docs/configuration.md) for the login flow, all
options, entities, the one-account-per-instance rule and the runtime storage
layout.

## Notifications

See [docs/notifications.md](docs/notifications.md) for the
`everyday_rewards_confirmed` event and automation examples, including ntfy.

## Troubleshooting

The integration deliberately fails with fixed reason codes and never logs
account data. See [docs/troubleshooting.md](docs/troubleshooting.md) for the
reason-code tables and the recovery for each.

## Screenshots

> **PLACEHOLDER — deferred to the public flip.**
> Screenshots of the login form and the dashboard card were not captured during
> packaging (v0.1.0) because no authenticated Home Assistant frontend session
> was used. HACS does not require screenshots; the public release should add
> `docs/images/login-form.png` and `docs/images/dashboard-card.png` before the
> repository visibility flips.

## Repository layout

```text
custom_components/everyday_rewards/   the integration (HACS deploys this tree)
hacs.json                             HACS metadata (minimum HA 2026.10.0)
docs/                                 installation, configuration, legal, ...
README.md
```

The development source of truth for this integration is a private home-server
repository; this repository is the distribution artifact. The test suite
(136 offline tests and 89 HA-side tests) is deliberately **not** shipped in the
component tree: HACS would deploy every file under
`custom_components/everyday_rewards/`, and the suite is dev-only. The suite
stays with the development source and will be mirrored here at the public flip.
`custom_components/everyday_rewards/DIFF.md` records the (few) deviations from
the development library copy, and `custom_components/everyday_rewards/LIVE-SMOKE.md`
is the manual smoke checklist.

## Removal

Deleting the config entry does **not** delete `.storage/everyday_rewards/`
(session, activation database, jitter seed). See
[docs/removal.md](docs/removal.md) for the full removal procedure and why the
session is retained.

## License

No license has been granted yet: this repository is private and v0.1.0 is not
licensed for redistribution. Licensing will be decided before the public flip.
See [docs/legal.md](docs/legal.md).
