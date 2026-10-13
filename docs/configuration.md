# Configuration

## One account per Home Assistant instance

The integration stores exactly one Rewards session at
`/config/.storage/everyday_rewards/` and every config entry would share it.
The config flow therefore aborts a second entry immediately
(`already_configured`). This is deliberate (decision D6): a second entry would
share and overwrite the same session files and schedule state. **Multi-account
support is future work**; use one Home Assistant instance per account. A
different account can be used by deleting the existing entry and signing in
again (or by using the reauth flow).

## Login and reauth

- First run: **Add Integration → Everyday Rewards**, sign in in a browser and
  paste the final callback URL (see [Installation](installation.md)).
- If the stored session is missing, expired, or bound to a different auth
  client, Home Assistant offers **Reauthenticate** on the integration card.
  The old session file is archived as
  `.storage/everyday_rewards/auth/owned-session.json.replaced` and replaced.
- A leftover session from an interrupted earlier attempt shows an explicit
  **replace** confirmation step instead of being overwritten silently.

## Options

**Settings → Devices & Services → Everyday Rewards → Configure.** All options
are read live: changing them never requires a reload or restart.

| Option | Default | Effect |
| --- | --- | --- |
| Allow live activation | off | When off, every check is **read-only**: offers are collected and compared, and nothing is activated. When on, one scheduled or manual check may activate the eligible offers for that moment (one bulk request, then a fresh reconciliation read). |
| Allow notifications | off | Creates one `persistent_notification` per newly confirmed activation, from the same validated wording as the event. The `everyday_rewards_confirmed` event is fired either way. |
| Check times | `08:00`, `14:00`, `20:00` | Local times (24-hour `HH:MM`) for scheduled checks. Each time is shifted by a small deterministic per-install offset (up to ±15 minutes) so installs do not check simultaneously. |
| Schedule timezone | Home Assistant local timezone | Timezone the check times are interpreted in. |

Both gates default to **off**. Enable "Allow live activation" only if you
accept the terms-of-service discussion in [Legal](legal.md).

## Entities

| Entity | Type | Description |
| --- | --- | --- |
| `sensor.everyday_rewards_pending_operations` | sensor | Unreconciled activation operations (normally 0). |
| `sensor.everyday_rewards_unconfirmed` | sensor | Offers in the last check that were not confirmed activated. |
| `sensor.everyday_rewards_last_check` | sensor | Timestamp of the last completed check. |
| `sensor.everyday_rewards_last_outcome` | sensor | Most recent fixed reason code (`live_activation_disabled`, `empty`, `reconciled`, ...). |
| `button.everyday_rewards_check_now` | button | Run one check immediately (same path as a scheduled check). |
| `button.everyday_rewards_renew` | button | Renew the stored session. No catalogue read, no activation. |

The last-check sensor exposes the most recent completion event's per-offer
titles and attribution in its attributes. Offer titles describe your shopping
behaviour, so treat that entity's data as sensitive (it is never logged).

## Service

`everyday_rewards.check_now` runs one check for every loaded entry; equivalent
to pressing **Check now**. It is read-only while "Allow live activation" is
off.

## Diagnostics

**Settings → Devices & Services → Everyday Rewards → Download diagnostics**
returns the allowlisted engine health document (fixed reason code, counts,
timestamps, activation flag) plus aggregate counts. Sessions, tokens, device
ids, account keys, offer ids and titles are excluded by a fail-closed redaction
blocklist.

## Runtime storage

Everything lives outside `custom_components/`, under

```text
/config/.storage/everyday_rewards/
  auth/       owned-session.json (0600, credentials), optional client.json
  state/      activation.sqlite, schedule.json (jitter seed), health.json
  exchange/   login/renewal admission fences
```

The directory tree is created `0700`; every file is `0600`. The session file is
a credential: include it in your Home Assistant backups only if you accept
that, and never copy it into this repository. See [Removal](removal.md).
