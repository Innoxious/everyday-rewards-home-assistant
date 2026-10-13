"""Options flow for the Everyday Rewards integration.

Runtime approval gates live in the config entry options instead of the
container's environment variables. `allow_activation` replaces
LIVE_ACTIVATION_APPROVED (stored now, consumed in STEP-5);
`allow_notifications` is a placeholder consumed in STEP-7; `check_times` and
`timezone` feed the HA-native check schedule (STEP-4). All four values are read
live by the coordinator and scheduler, so changing them never requires a
config entry reload.
"""
from __future__ import annotations

from typing import Any
import zoneinfo

import probatio

from homeassistant.config_entries import ConfigFlowResult, OptionsFlow
from homeassistant.helpers import selector

from .const import (
    OPTION_ALLOW_ACTIVATION,
    OPTION_ALLOW_NOTIFICATIONS,
    OPTION_CHECK_TIMES,
    OPTION_TIMEZONE,
)
from .scheduling import DEFAULT_CHECK_TIMES, normalize_check_times


class EverydayRewardsOptionsFlow(OptionsFlow):
    """Persist the approval gates and the check schedule."""

    def _default_check_times(self) -> list[str]:
        options = self.config_entry.options
        try:
            return list(normalize_check_times(options.get(OPTION_CHECK_TIMES)))
        except (TypeError, ValueError):
            return list(DEFAULT_CHECK_TIMES)

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show and persist the options, merged over any existing values."""
        if user_input is not None:
            try:
                check_times = normalize_check_times(user_input.get(OPTION_CHECK_TIMES))
            except (TypeError, ValueError):
                return await self._async_show(errors={"base": "invalid_check_times"})
            timezone = user_input.get(OPTION_TIMEZONE) or self.hass.config.time_zone
            try:
                zoneinfo.ZoneInfo(timezone)
            except (KeyError, ValueError):
                return await self._async_show(errors={"base": "invalid_timezone"})
            options = {
                **self.config_entry.options,
                **user_input,
                OPTION_CHECK_TIMES: list(check_times),
                OPTION_TIMEZONE: timezone,
            }
            return self.async_create_entry(data=options)
        return await self._async_show()

    async def _async_show(
        self, errors: dict[str, str] | None = None
    ) -> ConfigFlowResult:
        """Build the form; timezone options are read in the executor."""
        options = self.config_entry.options
        timezones = sorted(
            await self.hass.async_add_executor_job(zoneinfo.available_timezones)
        )
        return self.async_show_form(
            step_id="init",
            data_schema=probatio.Schema(
                {
                    probatio.Optional(
                        OPTION_ALLOW_ACTIVATION,
                        default=options.get(OPTION_ALLOW_ACTIVATION, False),
                    ): selector.BooleanSelector(),
                    probatio.Optional(
                        OPTION_ALLOW_NOTIFICATIONS,
                        default=options.get(OPTION_ALLOW_NOTIFICATIONS, False),
                    ): selector.BooleanSelector(),
                    probatio.Optional(
                        OPTION_CHECK_TIMES,
                        default=self._default_check_times(),
                    ): selector.TextSelector(
                        selector.TextSelectorConfig(
                            multiple=True, type=selector.TextSelectorType.TIME
                        )
                    ),
                    probatio.Optional(
                        OPTION_TIMEZONE,
                        default=options.get(OPTION_TIMEZONE)
                        or self.hass.config.time_zone,
                    ): selector.SelectSelector(
                        selector.SelectSelectorConfig(
                            options=timezones,
                            mode=selector.SelectSelectorMode.DROPDOWN,
                            sort=True,
                        )
                    ),
                }
            ),
            errors=errors or {},
        )
