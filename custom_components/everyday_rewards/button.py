"""On-demand buttons for Everyday Rewards (STEP-5/6).

`Check now` runs the coordinator's normal check path with `slot=None`, exactly
like the scheduled triggers. It honors the `allow_activation` option on every
press: with the option off the check collects and reports but cannot activate
offers; with it on the same flow may activate, honoring identity fencing,
dedupe and reconciliation (`rewards/engine.py:47-124`).

`Renew` exercises only the library's renewal path: `NativeAPI.prepare()` →
`OwnedSessions.prepare_locked()`, no catalogue read and no offer mutation, run
by the coordinator under the same in-process lock as checks (`async_renew`). A
fresh session returns without network, so the button is harmless when
credentials are current; the behavior is identical with `allow_activation` off
or on.
"""
from __future__ import annotations

import logging

from homeassistant.components.button import ButtonEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .coordinator import (
    EverydayRewardsConfigEntry,
    EverydayRewardsCoordinator,
)
from .entity import build_device_info
from .rewards.model import Blocked

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: EverydayRewardsConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Add the check-now and renew buttons for this account entry."""
    coordinator = entry.runtime_data
    async_add_entities(
        [
            EverydayRewardsCheckNowButton(coordinator, entry),
            EverydayRewardsRenewButton(coordinator, entry),
        ]
    )


class EverydayRewardsCheckNowButton(ButtonEntity):
    """Run one check now; read-only while live activation is disabled.

    The press calls the same coordinator path as a scheduled trigger
    (`async_check(None)`), so the entity never mutates the account unless the
    `allow_activation` option is on at press time.
    """

    _attr_has_entity_name = True
    _attr_name = "Check now"

    def __init__(
        self,
        coordinator: EverydayRewardsCoordinator,
        entry: EverydayRewardsConfigEntry,
    ) -> None:
        """Store the coordinator; derive the identity from the entry."""
        self._coordinator = coordinator
        self._attr_unique_id = f"{entry.entry_id}_check_now"
        self._attr_device_info = build_device_info(entry)

    async def async_press(self) -> None:
        """Run one check now (no slot checkpoint; never replays a slot)."""
        await self._coordinator.async_check(None)


class EverydayRewardsRenewButton(ButtonEntity):
    """Renew the stored session; no catalogue read and no offer mutation.

    Logs only fixed reason codes. With activation in any state the renewal
    path never reaches the activation mutation.
    """

    _attr_has_entity_name = True
    _attr_translation_key = "renew"

    def __init__(
        self,
        coordinator: EverydayRewardsCoordinator,
        entry: EverydayRewardsConfigEntry,
    ) -> None:
        """Store the coordinator; derive the identity from the entry."""
        self._coordinator = coordinator
        self._attr_unique_id = f"{entry.entry_id}_renew"
        self._attr_device_info = build_device_info(entry)

    async def async_press(self) -> None:
        """Run the library renewal path through the coordinator."""
        try:
            await self._coordinator.async_renew()
        except Blocked as error:
            # Blocked carries only fixed internal reason codes.
            _LOGGER.warning("Everyday Rewards session renewal blocked: %s", error)
        except Exception:
            # Transport text may embed credentials; log the fixed code only.
            _LOGGER.warning("Everyday Rewards session renewal failed")
