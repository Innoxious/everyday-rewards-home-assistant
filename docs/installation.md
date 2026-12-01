# Installation

## Requirements

- Home Assistant `2026.10.0` or newer. The HA-side test suite is pinned to
  Home Assistant 2026.10.1.
- An Everyday Rewards account registered in **New Zealand**. The integration
  rejects other regions (`unsupported_region`, `exchange_region_changed`) —
  the AU/EW variant is unverified.
- A web browser, on any device, for the one-time sign-in. The login flow is a
  paste-the-callback-URL flow: Home Assistant shows an authorize URL, you sign
  in on the provider's page, and you paste the final address back.

## Marketplace installation (Home Assistant 2026.11 or newer)

1. Open **Settings → Marketplace → Add from link**.
2. Connect GitHub if prompted, then enter
   `https://github.com/Innoxious/everyday-rewards-home-assistant`.
3. Open **Everyday Rewards**, select **Install**, and restart Home Assistant if
   prompted.
4. Follow the setup steps below if this is your first installation.

To move a manual installation to Marketplace, follow the same steps and keep
your existing Everyday Rewards entry. Marketplace installs the release in place,
and Home Assistant reuses the entry and locally stored session.

## HACS installation (Home Assistant 2026.10)

1. HACS → three-dot menu → **Custom repositories**.
2. Add `https://github.com/Innoxious/everyday-rewards-home-assistant` with
   category **Integration**.
3. Download **Everyday Rewards**, then restart Home Assistant.
4. Follow the setup steps below.

## Manual installation

1. Download the source archive from the [GitHub releases page](https://github.com/Innoxious/everyday-rewards-home-assistant/releases).
2. Copy the integration directory into your Home Assistant configuration:

   ```text
   <archive or checkout>/custom_components/everyday_rewards
       ->  /config/custom_components/everyday_rewards
   ```

3. Check the configuration and restart Home Assistant
   (Settings → System → Restart, or `ha core restart`). The standard
   "custom integration which has not been tested by Home Assistant" notice in
   the log is expected.
4. Follow the setup steps below.

## Set up the integration

1. Open **Settings → Devices & Services → Add Integration → Everyday Rewards**.
2. Complete the sign-in:

   1. The form shows an **authorize URL** (valid for 600 seconds). Open it in a
      browser and sign in with your Everyday Rewards account.
   2. The browser ends on the callback page. Copy the **complete URL** from the
      address bar.
   3. Paste it into the **Callback URL** field and submit. The entry is created
      as `Everyday Rewards (<account-hash prefix>)`.

   The pasted URL is checked once and discarded; it is never stored or logged.
   If you leave the form open for more than 10 minutes, start again for a fresh
   authorize URL.

## Updating

- Marketplace: install the update in Home Assistant and restart when prompted.
- Manual: replace `custom_components/everyday_rewards` with the new release and
  restart Home Assistant. The stored session under
  `.storage/everyday_rewards/` is preserved; you normally do not need to log in
  again.
- HACS: update through HACS, then restart.

If an update changes the bundled auth-client contract digest, the stored
session is invalidated on purpose and the integration asks you to
reauthenticate (`auth_client_changed`). That is the header-digest tripwire
described in [Limitations](limitations.md); complete the login again once.
