"""The Everyday Rewards integration."""
from __future__ import annotations

from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.helpers.typing import ConfigType

from .const import DIRECTORIES, DOMAIN, SERVICE_CHECK_NOW, STATE_DIR
from .coordinator import (
    EverydayRewardsConfigEntry,
    EverydayRewardsCoordinator,
    EverydayRewardsScheduler,
)
from .rewards.schedule import Schedule
from .rewards.storage import private_dir

PLATFORMS: list[str] = ["button", "sensor"]


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register the on-demand check service (once per Home Assistant run)."""

    async def _async_check_now(_call: ServiceCall) -> None:
        """Run one check for every loaded account entry.

        The handler resolves entries at call time, so it follows entry
        load/unload without re-registration. Each check reads the current
        `allow_activation` option and is read-only while it is off.
        """
        for entry in hass.config_entries.async_entries(DOMAIN):
            coordinator = getattr(entry, "runtime_data", None)
            if isinstance(coordinator, EverydayRewardsCoordinator):
                await coordinator.async_check(None)

    hass.services.async_register(DOMAIN, SERVICE_CHECK_NOW, _async_check_now)
    return True


def _create_private_directories(hass: HomeAssistant) -> None:
    """Create the runtime storage directories (blocking; run in the executor)."""
    for relative in DIRECTORIES:
        private_dir(hass.config.path(relative))


async def async_setup_entry(
    hass: HomeAssistant, entry: EverydayRewardsConfigEntry
) -> bool:
    """Set up Everyday Rewards from a config entry."""
    await hass.async_add_executor_job(_create_private_directories, hass)
    # Per-entry jitter seed (D3); `Schedule.load` creates STATE_DIR/schedule.json
    # once, 0600, and is stable across restarts.
    jitter = await hass.async_add_executor_job(
        Schedule.load, hass.config.path(STATE_DIR)
    )
    coordinator = EverydayRewardsCoordinator(hass, entry)
    entry.runtime_data = coordinator
    # The first refresh is the startup health check; it writes health.json
    # (ENGINE) so `python -m rewards health` still means something. A missed
    # trigger before this point waits for the next occurrence. The button
    # platform (check-now) forwards after the coordinator exists.
    await coordinator.async_config_entry_first_refresh()
    scheduler = EverydayRewardsScheduler(hass, entry, coordinator, jitter)
    scheduler.async_start()
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(
    hass: HomeAssistant, entry: EverydayRewardsConfigEntry
) -> bool:
    """Unload a config entry; coordinator and triggers shut down on unload."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
