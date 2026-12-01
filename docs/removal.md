# Removal policy

## Deleting the config entry does not delete the stored session

When you delete the Everyday Rewards entry (integration card → three-dot menu →
**Delete**), Home Assistant unloads the integration but **leaves the runtime
storage in place**:

```text
/config/.storage/everyday_rewards/
  auth/owned-session.json     stored sign-in credentials (0600)
  auth/client.json            optional override (usually absent)
  state/activation.sqlite     activation history and dedupe state
  state/schedule.json         per-install jitter seed
  state/health.json           last health document
  exchange/                   login/renewal admission fences
```

This is deliberate (STEP-2 decision): the session is retained so that
re-adding the integration (or recovering from a failed reauth) does not
immediately require a new browser sign-in, and so that a mistaken deletion
does not silently strand account state. The cost is that deleting an entry is
**not** a full data wipe — treat that directory as a credential until you
remove it.

## Full removal (recommended when you are done)

1. Delete the config entry in Home Assistant (if still present).
2. Uninstall the integration through Marketplace or HACS if it manages the
   installation. For a manual installation, remove
   `/config/custom_components/everyday_rewards`.
3. Remove the runtime storage over SSH or the File Editor add-on:

   ```sh
   rm -rf /config/.storage/everyday_rewards
   ```

4. Restart Home Assistant.

After step 3 the stored Rewards session is gone; a reinstall starts from a
fresh browser login.

## Backups

Home Assistant backups include `.storage/`, so the session file travels with
your backups. If you share a backup, delete
`.storage/everyday_rewards/` from the archive first, or restore it only to an
instance you control.

## Replacing the session without removing anything

If you only want a different account, use the integration's reauth flow: the
existing session is archived (`owned-session.json.replaced`) and replaced by
the new sign-in. See [Configuration](configuration.md).
