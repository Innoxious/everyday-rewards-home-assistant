# Notifications

Two Home Assistant-native mechanisms are available. Neither is an external
channel: forwarding to a phone, email or ntfy is a user automation.

## 1. The `everyday_rewards_confirmed` event

After every check that produced new confirmations, the integration fires
`everyday_rewards_confirmed` **once per engine completion event**. The event
carries the same validated completion event that is stored durably in the
engine database:

| Field | Meaning |
| --- | --- |
| `id` | Content-derived event id; the deduplication key. |
| `operation` | Operation id the confirmations belong to. |
| `identity` | Identity hashes (account/contract/generation), never credentials. |
| `offers` | Confirmed offers: `{id, title, reported_by_mutation}`. |
| `confirmed_count`, `operation_confirmed_count`, `requested_count`, `unresolved_count` | Fixed counts. |
| `outcome` | `confirmed` or `partial_or_unknown`. |
| `click` | The (validated) Rewards page URL. |
| `created_at`, `schema`, `scope_kind`, `outside_candidate_reported_count`, `mutation_acknowledged`, `mutation_ids_verified`, `mutation_has_errors` | Fixed completion metadata. |

Delivery semantics:

- At most once per event id, never replayed after a restart or reload.
- A check that produced no new confirmations (including every read-only check)
  fires nothing.
- Offer titles describe your shopping behaviour; consider that before sending
  them to a third-party push service.

### Example: notify a phone

```yaml
automation:
  - alias: "Everyday Rewards: activation confirmed"
    triggers:
      - trigger: event
        event_type: everyday_rewards_confirmed
    actions:
      - action: notify.mobile_app_your_phone
        data:
          title: "Everyday Rewards"
          message: >-
            {{ trigger.event.data.confirmed_count }} offer(s) activated:
            {{ trigger.event.data.offers | map(attribute='title') | join(', ') }}
```

To send only partial/uncertain outcomes differently:

```yaml
    conditions:
      - condition: template
        value_template: "{{ trigger.event.data.outcome != 'confirmed' }}"
```

### Example: ntfy

The [ntfy integration](https://www.home-assistant.io/integrations/ntfy/) (or a
self-hosted ntfy server configured as a notify entity) exposes a
`notify.send_message` target. The exact service, entity id and supported data
fields depend on your setup:

```yaml
automation:
  - alias: "Everyday Rewards: ntfy"
    triggers:
      - trigger: event
        event_type: everyday_rewards_confirmed
    actions:
      - action: notify.send_message
        target:
          entity_id: notify.ntfy_your_topic
        data:
          title: "Everyday Rewards"
          message: >-
            {{ trigger.event.data.confirmed_count }} offer(s) activated:
            {{ trigger.event.data.offers | map(attribute='title') | join(', ') }}
```

If your channel supports a link, append or pass
`{{ trigger.event.data.click }}`; not every ntfy transport exposes a click or
data field.

## 2. Optional persistent notification

Enable **Allow notifications** in the integration options and the integration
creates one `persistent_notification` per newly confirmed activation, using the
validated wording plus the click URL as the last line. This is useful on a
dashboard even without any external service, and it requires nothing else.
The option is off by default and is read at emission time.

## Watching the event

Developer Tools → Events → listen to `everyday_rewards_confirmed`, then press
**Check now** (with "Allow live activation" on and eligible offers present) or
wait for a scheduled check. Read-only checks never fire it.
