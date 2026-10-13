"""Shared entity identity for Everyday Rewards (STEP-6).

Every entity derives its unique id from the config entry (`entry.entry_id`),
never from the account hash, and shares one device per entry so the sensors and
buttons group under "Everyday Rewards" in the UI.
"""
from __future__ import annotations

from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import EverydayRewardsConfigEntry, EverydayRewardsCoordinator

DEVICE_NAME = "Everyday Rewards"


def build_device_info(entry: EverydayRewardsConfigEntry) -> DeviceInfo:
    """Return the shared device descriptor for one config entry."""
    return DeviceInfo(identifiers={(DOMAIN, entry.entry_id)}, name=DEVICE_NAME)


class EverydayRewardsEntity(CoordinatorEntity[EverydayRewardsCoordinator]):
    """Coordinator-backed entity with entry-derived unique id and device.

    Subclasses set `_attr_translation_key`; the unique id is
    `{entry_id}_{translation_key}`, so entities never embed account data.
    """

    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator: EverydayRewardsCoordinator,
        entry: EverydayRewardsConfigEntry,
    ) -> None:
        """Bind to the coordinator and derive identity from the entry."""
        super().__init__(coordinator)
        self._attr_unique_id = f"{entry.entry_id}_{self._attr_translation_key}"
        self._attr_device_info = build_device_info(entry)
