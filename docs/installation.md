# Installation

## Requirements

- Home Assistant `2026.10.0` or newer. v0.1.0 was validated on Home Assistant
  2026.10.1 (aarch64 / Raspberry Pi 4); the HA-side test suite is pinned to
  2026.10.1.
- An Everyday Rewards account registered in **New Zealand**. The integration
  rejects other regions (`unsupported_region`, `exchange_region_changed`) —
  the AU/EW variant is unverified.
- A web browser, on any device, for the one-time sign-in. The login flow is a
  paste-the-callback-URL flow: Home Assistant shows an authorize URL, you sign
  in on the provider's page, and you paste the final address back.

## Manual installation (current, private repository)

HACS cannot install from a private repository. Until the planned public flip:

1. Download the `v0.1.0` release archive from
   `https://github.com/Innoxious/everyday-rewards-home-assistant/releases` (you
   need access to the private repository), or clone it with your GitHub
   credentials.
2. Copy the integration directory into your Home Assistant configuration:

   ```text
   <archive or checkout>/custom_components/everyday_rewards
       ->  /config/custom_components/everyday_rewards
   ```

3. Check the configuration and restart Home Assistant
   (Settings → System → Restart, or `ha core restart`). The standard
   "custom integration which has not been tested by Home Assistant" notice in
   the log is expected.
4. Add the integration: **Settings → Devices & Services → Add Integration →
   Everyday Rewards**.
5. Complete the sign-in:

   1. The form shows an **authorize URL** (valid for 600 seconds). Open it in a
      browser and sign in with your Everyday Rewards account.
   2. The browser ends on the callback page. Copy the **complete URL** from the
      address bar.
   3. Paste it into the **Callback URL** field and submit. The entry is created
      as `Everyday Rewards (<account-hash prefix>)`.

   The pasted URL is checked once and discarded; it is never stored or logged.
   If you leave the form open for more than 10 minutes, start again for a fresh
   authorize URL.

## HACS installation (planned, after the public flip)

HACS does not support private repositories. Once this repository is public:

1. HACS → three-dot menu → **Custom repositories**.
2. Add `https://github.com/Innoxious/everyday-rewards-home-assistant` with
   category **Integration**.
3. Install "Everyday Rewards", then restart Home Assistant.
4. Add the integration as in the manual steps above.

`hacs.json` pins the minimum Home Assistant version to `2026.10.0`.

## Updating

- Manual: replace `custom_components/everyday_rewards` with the new release and
  restart Home Assistant. The stored session under
  `.storage/everyday_rewards/` is preserved; you normally do not need to log in
  again.
- HACS (after the flip): update through HACS, then restart.

If an update changes the bundled auth-client contract digest, the stored
session is invalidated on purpose and the integration asks you to
reauthenticate (`auth_client_changed`). That is the header-digest tripwire
described in [Limitations](limitations.md); complete the login again once.

## Screenshots

> **PLACEHOLDER — deferred to the public flip.** No screenshots were captured
> for v0.1.0 (no authenticated Home Assistant frontend session was used during
> packaging). Planned: the login form and the dashboard card, under
> `docs/images/`.
