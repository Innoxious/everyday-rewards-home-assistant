# Troubleshooting

The integration fails with **fixed reason codes**. This page is the key to them.

## Where to see the code

| Surface | What you get |
| --- | --- |
| `sensor.everyday_rewards_last_outcome` | Most recent outcome or failure code. |
| Home Assistant log (`custom_components.everyday_rewards`) | One line per check: `Everyday Rewards check finished: slot=… reason=… confirmed=… unresolved=…`, plus fixed-code warnings for login, reauth and renewal. The log never contains offers, tokens or wire errors. |
| `.storage/everyday_rewards/state/health.json` | `{schema, ready, reason, updated_at, pending_operations, activation_enabled}`. |
| Diagnostics download | the same health document plus aggregate counts. |
| Config-flow form / HA's Reauthenticate prompt | login, option and reauth codes. |

## 1. Login form errors (fixable by pasting again)

These appear on the config/reauth form; only the code is shown, never the URL
you pasted.

| Code | Meaning | Recovery |
| --- | --- | --- |
| `invalid_callback` | The pasted value is not a usable callback URL. | Copy the **complete** final URL from the browser address bar. |
| `wrong_callback` | Callback address mismatch (not this sign-in). | Sign in again from the URL in the form, paste the final address. |
| `duplicate_callback_parameter` | A parameter appears twice. | Paste the URL exactly once, unmodified. |
| `login_state_mismatch` | The URL belongs to a different login attempt. | Start the flow again and use the URL from the new form. |
| `login_issuer_mismatch` | URL issued by an unexpected sign-in service. | Start the flow again. If it persists, the provider changed its page; report it. |
| `login_refused` | The provider refused the sign-in. | Retry the sign-in; check the account is active. |
| `missing_authorization_code` | The sign-in did not finish before you copied the URL. | Complete the sign-in, then paste the final URL. |
| `invalid_credential` | Malformed authorization code. | Paste the complete final URL unmodified; do not decode or edit it. |

## 2. Login aborts

| Code | Meaning | Recovery |
| --- | --- | --- |
| `login_expired` | More than 600 s passed between showing the URL and submitting. | Start the flow again for a fresh URL. |
| `login_outcome_uncertain` | The transaction cannot be resumed. | Start the flow again. |
| `auth_client_changed` | The stored session was created with a different auth-client contract (bundled constants changed, or an override differs). | Complete the login again; the new session binds to the current contract. |
| `auth_client_missing` | The optional `auth/client.json` override is present but cannot be found/read. | Remove the broken override file (bundled defaults are then used) or restore it. A stock install never needs `client.json`. |
| `auth_client_invalid` | The optional `auth/client.json` override fails validation. | Remove the override or fix its fields (`client_id`, `redirect_uri`, `contract`, `headers`). |
| `auth_client_unavailable` | The auth-client configuration could not be read. | Check file permissions (0600) under `.storage/everyday_rewards/auth/` and start the flow again. |
| `unknown` | Unmapped login failure; the fixed underlying code is in the log. | Read the `fixed reason` log line, then start the flow again. |
| `already_configured` | A second config entry was attempted, or the account is already in another entry. | One account per instance (see Configuration); delete the old entry first. |
| `reauth_successful` | Not an error: shown briefly after a successful reauth. | None. |

Two related library states never reach you as aborts, because the flow handles
them: `owned_session_already_exists` shows the explicit **replace** step, and
`login_already_admitted` reuses a still-live (< 600 s) login transaction
instead of invalidating a sign-in you may already have completed.

## 2b. Options form errors

| Code | Meaning | Recovery |
| --- | --- | --- |
| `invalid_check_times` | A check time is not `HH:MM` 24-hour form. | Enter one or more `HH:MM` times (for example `08:00`, `14:00`). |
| `invalid_timezone` | The timezone selection is not a known IANA zone. | Pick a zone from the dropdown. |

## 3. Reauthentication codes (Reauthenticate prompt)

These seven codes raise `ConfigEntryAuthFailed`, so Home Assistant shows
**Reauthenticate** on the integration card. Complete the same browser login as
the first setup; the previous session file is archived to
`owned-session.json.replaced`.

| Code | Meaning |
| --- | --- |
| `owned_session_missing` | The session file is gone (deleted or restored from an old backup without it). |
| `identity_mismatch` | The stored session no longer belongs to the account bound to the config entry. |
| `identity_changed` | The session's identity changed during an operation (account/session/contract mismatch). |
| `auth0_admitted` | A previous login transaction was admitted but never completed; the session is stranded. |
| `exchange_admitted` | A previous token exchange was admitted but never completed; the session is stranded. |
| `renewal_outcome_uncertain` | A token renewal ended without a definitive result; the session cannot be trusted. |
| `auth_client_changed` | The stored session was created under a different auth-client contract. |

If the browser sign-in itself fails, it re-uses the form errors above.

## 4. Expected check outcomes

| Code | Meaning | Recovery |
| --- | --- | --- |
| `live_activation_disabled` | Normal while "Allow live activation" is off: read-only check completed, nothing was touched. | None; this is the safe default. |
| `empty` | No eligible (not-yet-activated, unexpired) offers at check time. | None; the next scheduled check tries again. Common when another device already activated the day's offers. |
| `slot_already_checked` | A duplicate trigger for a slot already checked; the check was skipped without reading again. | None. |
| `reconciled` | A pending activation operation was completed by this check. | None. |
| `activation_requires_review` | The operation finished but part of the result is unconfirmed (`unresolved > 0` or an uncertain mutation acknowledgement). The mutation is **never replayed**; the next check performs a reconciliation-only read. | Watch `pending_operations` and `unconfirmed`; they should settle on a later check. |
| `owner_failure` | An unexpected internal error. No credentials or wire text are logged. | Retry with **Check now**; if it persists, download diagnostics and open an issue (link in `manifest.json`). |
| `deadline_elapsed` | An offer's verified activation deadline passed between the read and admission; nothing was sent. | None; the next check re-reads. |
| `activated_offer_regressed` | An offer already confirmed as activated reappeared as eligible; the safety fence stopped the check before any mutation. | Report it; the catalogue is inconsistent with the stored confirmations. |

While activation is on, an interrupted mutation is recorded as
`mutation_uncertain` in the operations table. It is visible in diagnostics as
`operations_by_status.uncertain` and in `pending_operations`; the next check
reconciles it and never re-sends the activation.

## 5. Transient read/transport codes

A check that hits these performs **no mutation**; the next scheduled check
retries.

| Codes | Meaning | Recovery |
| --- | --- | --- |
| `transport_uncertain`, `http_failure`, `auth_transport_uncertain`, `auth_http_failure` | Network failure, timeout, or a non-200 response. | Wait for the next check; verify the HA host has internet access. |
| `invalid_json`, `invalid_auth_json`, `graphql_failure`, `missing_graphql_data` | The server answered with an unexpected/malformed payload. | Retry; if it persists, the API changed — update the integration or report it. |
| `response_too_large`, `auth_response_too_large` | The response exceeded the library's bounded read size. | Retry; report if it persists. |
| `invalid_auth_request`, `unreviewed_auth_endpoint`, `invalid_userinfo`, `unknown_auth_component` | An Auth0/Rewards exchange response or endpoint did not match the verified mapping. | Retry; update the integration when a fix is released. |
| `invalid_offer_feed`, `unknown_offer_page`, `invalid_offer_page`, `unknown_offer_details`, `unknown_personalised_offers`, `invalid_boost_info` | A catalogue document changed shape. | Update the integration or report it. |

## 6. Catalogue rejected (safety fences)

These mean the read was not trustworthy enough to act on. **Nothing was
mutated.** Retry next schedule; persistent occurrences indicate an app/server
mapping change.

`stale_catalogue`, `incomplete_catalogue`, `pre_action_catalogue`,
`native_catalogue_unverified`, `incomplete_observed_scope`,
`unverified_candidate_semantics`, `unobserved_server_bulk_candidates`,
`unavailable_server_bulk`, `unsafe_bulk_scope`,
`inconsistent_native_candidate`, `mixed_eligibility_policy`,
`mixed_native_scope_policy`, `mixed_native_offer_contract`,
`mixed_native_scope_contract`, `unknown_catalogue_scope`,
`unverified_coverage`, `unverified_eligibility`, `unverified_expiry`,
`wrong_deadline_kind`, `missing_activation_deadline`,
`ambiguous_activation_deadline`, `invalid_activation_deadline`

Activation-response validation fences: `invalid_activation_response`,
`invalid_activation_ids`, `unknown_activation_response`,
`unknown_activation_details`, `eligibility_policy_changed`,
`catalogue_scope_changed`.

## 7. Internal guard codes (mapping drift)

The library also carries fine-grained structural guards. If one of these
surfaces as a check outcome, the mobile API or app mapping moved. No mutation
happens; update once a fixed release exists, or report it with the code:

`catalogue_audit_limit`, `stale_catalogue_audit`, `catalogue_context_changed`,
`catalogue_changed_during_audit`, `incomplete_catalogue_context`,
`incomplete_filter_coverage`, `inconsistent_bulk_scope`,
`inconsistent_offer_details`, `inconsistent_section_page`,
`invalid_boost_groups`, `invalid_filters`, `malformed_offers`,
`malformed_section`, `pending_without_bulk_scope`, `unknown_offer_type`,
`unknown_section`, `unexamined_page_continuation`, `unverified_page_footer`,
`unverified_page_navigation`, `unverified_request_context`,
`unverified_section_navigation`, `invalid_section_link`, `duplicate_section`,
`duplicate_offer`, `duplicate_response_field`, `duplicate_group`,
`duplicate_group_member`, `empty_group`, `unknown_group_coverage`,
`malformed_offer`, `unknown_status`, `unknown_eligibility`, `invalid_title`,
`invalid_identity`, `invalid_timestamp`, `invalid_boost_group`,
`invalid_server_bulk`, `invalid_catalogue`, `invalid_catalogue_purpose`,
`missing_offers`, `unsupported_region`, `wrong_operation_kind`,
`unknown_operation`, `wrong_document_kind`, `invalid_owned_session`,
`invalid_revision`, `invalid_account_binding`, `invalid_device_context`,
`invalid_auth_phase`, `invalid_token_lifetime`, `missing_offline_scope`,
`owned_session_expired`, `persisted_auth0_expired`, `family_handed_off`,
`invalid_auth_settings`, `invalid_auth_headers`, `missing_catalogue_capability`,
`invalid_auth0_response`, `invalid_rewards_exchange`, `exchange_region_changed`,
`invalid_auth_client`, `unverified_callback`,
`invalid_schedule_state`, `invalid_schedule_seed`, `empty_event`,
`invalid_event`, `invalid_event_acknowledgement`, `invalid_event_attribution`,
`invalid_event_counts`, `invalid_event_offer`, `invalid_event_outcome`,
`invalid_event_scope`, `invalid_event_title`, `duplicate_event_offer`,
`unsafe_event_link`, `invalid_audit_limit`, `unknown_shop_installation`,
`credentials_inside_build_context`, `diagnostics_inside_build_context`,
`native_auth_protocol_unverified`, `live_auth_disabled`,
`auth_diagnostic_already_exists`.

A few of these are defence-in-depth and cannot normally surface in the shipped
integration (the component always passes the live-auth approval, always uses
the verified native protocol, and keeps runtime storage outside the build
context); seeing one means the installation is not behaving as designed —
report it.

## The header-digest tripwire

The auth-client contract includes a digest of the bundled request headers. If
an app update or a server change makes those headers stale, activation can stop
working until the integration ships updated constants; if the constants are
edited, existing sessions are invalidated on purpose and the integration asks
you to reauthenticate (`auth_client_changed`). This is a known limitation, not
a bug — see [Limitations](limitations.md).

## Still stuck?

Capture, from a run that failed:

1. the fixed reason code (sensor/log/diagnostics),
2. Home Assistant version and integration version (`v0.1.0`),
3. whether "Allow live activation" was on.

Open an issue at `https://github.com/Innoxious/everyday-rewards-home-assistant/issues`,
and never paste tokens, the callback URL or session files.
