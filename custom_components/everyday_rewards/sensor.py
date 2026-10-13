"""Read-only sensors built from the engine's already-redacted status (STEP-6).

Nothing here collects new data. Every value comes from the coordinator result
payload, which is the engine's own health document plus the most recent
persisted completion event (`rewards/engine.py:37-42`, `201-212`):

- four sensors: pending operations, last check's unresolved count, last check
  timestamp and the last fixed outcome/reason code;
- the last-check sensor carries per-offer rows (verified offer titles from the
  most recent event) as attributes. Titles reveal shopping behavior and are
  documented as sensitive in STEP-10; offer IDs are deliberately dropped, and
  the titles are never logged.

Availability follows the coordinator: pending/unconfirmed/last-check are
unavailable when the last refresh failed (`last_update_success` false). The
outcome sensor keeps exposing the last known fixed reason so failures stay
visible on a dashboard.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .coordinator import EverydayRewardsConfigEntry, EverydayRewardsCoordinator
from .entity import EverydayRewardsEntity

ATTR_OFFERS = "offers"
ATTR_OUTCOME = "outcome"
ATTR_CONFIRMED_COUNT = "confirmed_count"
ATTR_UNRESOLVED_COUNT = "unresolved_count"
ATTR_REQUESTED_COUNT = "requested_count"
ATTR_EVENT_CREATED_AT = "event_created_at"


async def async_setup_entry(
    hass: HomeAssistant,
    entry: EverydayRewardsConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Add the four read-only status sensors for this account entry."""
    coordinator = entry.runtime_data
    async_add_entities(
        [
            EverydayRewardsPendingOperationsSensor(coordinator, entry),
            EverydayRewardsUnconfirmedSensor(coordinator, entry),
            EverydayRewardsLastCheckSensor(coordinator, entry),
            EverydayRewardsLastOutcomeSensor(coordinator, entry),
        ]
    )


class _CoordinatorDataSensor(EverydayRewardsEntity, SensorEntity):
    """Base for sensors that mirror one integer field of the last refresh."""

    _attr_state_class = SensorStateClass.MEASUREMENT
    _data_key: str

    @property
    def available(self) -> bool:
        """Mirror the coordinator: no fresh result, no sensor."""
        return super().available and self.coordinator.data is not None

    @property
    def native_value(self) -> int | None:
        """Expose the last refresh's count, if it is a count."""
        value = (self.coordinator.data or {}).get(self._data_key)
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            return None
        return value


class EverydayRewardsPendingOperationsSensor(_CoordinatorDataSensor):
    """Unfinished durable operations from the engine health document."""

    _attr_translation_key = "pending_operations"
    _data_key = "pending_operations"


class EverydayRewardsUnconfirmedSensor(_CoordinatorDataSensor):
    """Offers left unresolved by the most recent check."""

    _attr_translation_key = "unconfirmed"
    _data_key = "unresolved"


class EverydayRewardsLastCheckSensor(EverydayRewardsEntity, SensorEntity):
    """Timestamp of the engine's last health write (`health.updated_at`)."""

    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _attr_translation_key = "last_check"

    @property
    def available(self) -> bool:
        """Mirror the coordinator: no fresh result, no timestamp."""
        return super().available and self.coordinator.data is not None

    @property
    def native_value(self) -> datetime | None:
        """Render the epoch timestamp as a UTC-aware datetime."""
        updated = (self.coordinator.data or {}).get("updated_at")
        if isinstance(updated, bool) or not isinstance(updated, (int, float)):
            return None
        return datetime.fromtimestamp(updated, tz=timezone.utc)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Most recent event's per-offer rows and fixed counts.

        Rows carry verified titles and the mutation attribution flag only;
        offer IDs never reach the HA payload. Values are never logged.
        """
        event = (self.coordinator.data or {}).get("last_event")
        if not isinstance(event, dict):
            return None
        attributes: dict[str, Any] = {ATTR_OFFERS: event.get("offers")}
        for attribute, key in (
            (ATTR_OUTCOME, "outcome"),
            (ATTR_CONFIRMED_COUNT, "confirmed_count"),
            (ATTR_UNRESOLVED_COUNT, "unresolved_count"),
            (ATTR_REQUESTED_COUNT, "requested_count"),
            (ATTR_EVENT_CREATED_AT, "created_at"),
        ):
            if key in event:
                attributes[attribute] = event[key]
        return attributes


class EverydayRewardsLastOutcomeSensor(EverydayRewardsEntity, SensorEntity):
    """Last fixed reason code, success or failure.

    Stays available when the coordinator reports a failed refresh so the
    failure reason remains visible; the other sensors go unavailable instead.
    """

    _attr_translation_key = "last_outcome"

    @property
    def available(self) -> bool:
        """Keep failures visible as long as a fixed reason is known."""
        return self.coordinator.last_reason is not None

    @property
    def native_value(self) -> str | None:
        """Expose the most recent fixed reason code."""
        reason = self.coordinator.last_reason
        return reason if isinstance(reason, str) and reason else None
