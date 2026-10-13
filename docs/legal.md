# Legal and terms-of-service stance

## Not affiliated

This project is unofficial and independent. It is not affiliated with,
endorsed by, or supported by Woolworths New Zealand Limited, Everyday Rewards,
or any of their subsidiaries. "Everyday Rewards", "Woolworths" and related
marks belong to their respective owners and are used only to describe
compatibility.

## Terms-of-service stance (owner's position)

- This integration is intended for **personal use on the user's own Rewards
  account**.
- It automates a private mobile API. Automating offer activation is **not an
  officially supported use** of the service and may sit in tension with the
  Everyday Rewards terms of use. The owner's position is therefore:
  - the integration defaults to **read-only checks** (`allow_activation` off);
  - live activation is an explicit, per-user opt-in, and the user — not the
    owner — accepts responsibility for using it;
  - no feature is added to bypass authentication, evade rate limits, falsify
    device identity beyond the constants the official app itself sends, or
    hide account activity.
- If you are not comfortable with that balance, leave activation off. The
  read-only mode still gives you the sensors, notifications and diagnostics.

## Data handling

- Account credentials (tokens) are stored only locally, under
  `/config/.storage/everyday_rewards/` on your Home Assistant instance, and are
  sent only to the Woolworths/Auth0 endpoints the mobile app uses.
- The integration has no telemetry, no third-party analytics and no server of
  its own.
- Logs deliberately contain only fixed reason codes and counts — never tokens,
  callback URLs, device ids, offer ids or titles.
- Diagnostics downloads are redacted by a fail-closed allowlist.

## The bundled app constants

The static client id, callback URI, contract name and request headers under
`custom_components/everyday_rewards/client_defaults.py` are constants extracted
from the publicly distributed mobile app. They are required for any client to
speak the mobile API and are not user secrets. This repository is private; a
decision to publish those constants as part of a public repository, and under
which license, is deferred to the planned public flip.

## License

**No license is granted for v0.1.0.** The repository is private and the source
is not licensed for redistribution or reuse. A license (or an explicit
all-rights-reserved stance) will be published before the repository visibility
flips.

## No warranty

The software is provided as-is, without warranty of any kind. The owner accepts
no liability for missed offers, activated offers you did not want, account
measures taken by the retailer, or any other consequence of use. You are
responsible for complying with the terms that apply to your account.
