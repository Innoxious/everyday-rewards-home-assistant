"""Config flow for the Everyday Rewards integration.

Runs the library PKCE login (rewards/auth.py, `login` mode) without a TTY:
step one starts the transaction and shows the authorize URL, step two takes the
pasted callback URL from the user's browser and finishes the login. The
library persists the intent (state/verifier) and the session in its own private
files under /config/.storage/everyday_rewards/auth/; the flow never carries
credential material in the config entry or in logs.
"""
from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Any

import probatio

from homeassistant.config_entries import (
    SOURCE_REAUTH,
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
)
from homeassistant.core import callback

from .client_defaults import load_client_settings
from .const import (
    AUTH_DIR,
    DOMAIN,
    EXCHANGE_DIR,
    LOGIN_INTENT_FILE,
    LOGIN_INTENT_TIMEOUT,
    SESSION_ARCHIVE_FILE,
    SESSION_FILE,
)
from .options_flow import EverydayRewardsOptionsFlow
from .rewards.auth import IndependentAuth, authorization_url
from .rewards.model import Blocked
from .rewards.native_auth import NativeAuthProtocol
from .rewards.storage import read_json, sync_dir

_LOGGER = logging.getLogger(__name__)

CALLBACK = "callback"

# Blocked reasons from callback validation (rewards/auth.py). These are
# user-fixable paste errors: show the fixed reason code once as a form error,
# never the URL contents.
CALLBACK_ERROR_REASONS = frozenset(
    {
        "invalid_callback",
        "wrong_callback",
        "duplicate_callback_parameter",
        "login_state_mismatch",
        "login_issuer_mismatch",
        "login_refused",
        "missing_authorization_code",
        "invalid_credential",
    }
)

# The login transaction can no longer be completed; the user must restart.
RESTART_REASONS = frozenset({"login_expired", "login_outcome_uncertain"})


class EverydayRewardsConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for Everyday Rewards."""

    VERSION = 1

    def __init__(self) -> None:
        """Initialize the flow."""
        self._authorize_url: str | None = None

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> EverydayRewardsOptionsFlow:
        """Return the options flow handler."""
        return EverydayRewardsOptionsFlow()

    # ---------------------------------------------------------- library wiring

    def _build_auth(self) -> IndependentAuth:
        """Build the library owner (blocking; run in the executor).

        The static client payload is the out-of-tree override
        auth/client.json when present, else the component's bundled defaults
        (client_defaults.py). Starting the flow is the operator's live
        approval, matching the CLI's --live-auth-approved flag. begin_login
        makes no network request; finish_login (step two) performs the
        supervised exchange.
        """
        directory = Path(self.hass.config.path(AUTH_DIR))
        raw = load_client_settings(directory)
        protocol = NativeAuthProtocol(raw, live_approved=True)
        return IndependentAuth(
            directory,
            Path(self.hass.config.path(EXCHANGE_DIR)),
            protocol.config,
            protocol,
        )

    async def _async_build_auth(self) -> IndependentAuth:
        """Build the library owner in the executor."""
        return await self.hass.async_add_executor_job(self._build_auth)

    def _show_login_form(self, errors: dict[str, str] | None = None) -> ConfigFlowResult:
        """Show the callback form with the authorize URL for this transaction."""
        return self.async_show_form(
            step_id="user",
            data_schema=probatio.Schema({probatio.Required(CALLBACK): str}),
            errors=errors or {},
            description_placeholders={"authorize_url": self._authorize_url or ""},
        )

    # ------------------------------------------------------------------ steps

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Start the login transaction, then finish it with the callback URL."""
        if user_input is None:
            if self.source != SOURCE_REAUTH and self._async_current_entries():
                # One service-owned session per instance (D6): a second entry
                # would share and overwrite the same session files.
                return self.async_abort(reason="already_configured")
            return await self._async_start_login()
        return await self._async_finish_login(user_input)

    async def async_step_reauth(self, entry_data: dict[str, Any]) -> ConfigFlowResult:
        """Replace the stored session after a stranded or expired login."""
        await self.hass.async_add_executor_job(self._archive_session)
        return await self.async_step_user()

    async def async_step_replace(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Confirm replacing a leftover session before logging in again."""
        if user_input is None:
            return self.async_show_form(
                step_id="replace", data_schema=probatio.Schema({})
            )
        await self.hass.async_add_executor_job(self._archive_session)
        return await self.async_step_user()

    # ------------------------------------------------------------------ login

    async def _async_start_login(self) -> ConfigFlowResult:
        """Start the transaction and show the authorize URL."""
        try:
            auth = await self._async_build_auth()
        except FileNotFoundError:
            return self.async_abort(reason="auth_client_missing")
        except Blocked as error:
            _LOGGER.warning(
                "Everyday Rewards auth client rejected by fixed reason: %s", error
            )
            return self.async_abort(reason="auth_client_invalid")
        except (OSError, ValueError):
            return self.async_abort(reason="auth_client_unavailable")
        try:
            self._authorize_url = await self.hass.async_add_executor_job(
                auth.begin_login
            )
        except Blocked as error:
            return await self._async_handle_start_reason(str(error), auth)
        return self._show_login_form()

    async def _async_handle_start_reason(
        self, reason: str, auth: IndependentAuth
    ) -> ConfigFlowResult:
        """Map begin_login failures to flow results."""
        if reason == "owned_session_already_exists":
            # Managed by the user, never replaced silently.
            return await self.async_step_replace()
        if reason == "login_already_admitted":
            # A previous flow left a transaction younger than 600s; reuse it
            # instead of invalidating a sign-in the user may already have done.
            resumed = await self.hass.async_add_executor_job(
                self._read_waiting_intent_url, auth
            )
            if resumed is not None:
                self._authorize_url = resumed
                return self._show_login_form()
            # The stored intent belongs to an older auth client contract and
            # can never complete; drop it and open a fresh transaction.
            await self.hass.async_add_executor_job(self._archive_intent)
            try:
                self._authorize_url = await self.hass.async_add_executor_job(
                    auth.begin_login
                )
            except Blocked as error:
                return self._async_abort_for_reason(str(error))
            return self._show_login_form()
        return self._async_abort_for_reason(reason)

    async def _async_finish_login(self, user_input: dict[str, Any]) -> ConfigFlowResult:
        """Finish the transaction with the pasted callback URL."""
        callback = user_input.get(CALLBACK)
        if not isinstance(callback, str):
            return self._show_login_form(errors={"base": "invalid_callback"})
        try:
            auth = await self._async_build_auth()
        except FileNotFoundError:
            return self.async_abort(reason="auth_client_missing")
        except Blocked as error:
            _LOGGER.warning(
                "Everyday Rewards auth client rejected by fixed reason: %s", error
            )
            return self.async_abort(reason="auth_client_invalid")
        except (OSError, ValueError):
            return self.async_abort(reason="auth_client_unavailable")
        try:
            access = await self.hass.async_add_executor_job(
                auth.finish_login, callback
            )
        except Blocked as error:
            reason = str(error)
            if reason in CALLBACK_ERROR_REASONS:
                # Fixed reason code only; never echo the URL the user pasted.
                return self._show_login_form(errors={"base": reason})
            if reason == "owned_session_already_exists":
                return await self.async_step_replace()
            return self._async_abort_for_reason(reason)
        except Exception as error:  # noqa: BLE001
            # Input/transport exceptions may embed private fields: log the
            # exception type only, never the message.
            _LOGGER.error(
                "Everyday Rewards login failed unexpectedly (%s)",
                type(error).__name__,
            )
            return self.async_abort(reason="unknown")
        return await self._async_finish_entry(access)

    async def _async_finish_entry(self, access: dict[str, Any]) -> ConfigFlowResult:
        """Create or update the config entry from the returned identity."""
        identity = access.get("identity")
        account = identity.get("account") if isinstance(identity, dict) else None
        if not isinstance(account, str) or not account:
            _LOGGER.error("Everyday Rewards login returned no account binding")
            return self.async_abort(reason="unknown")
        data = {
            "account": account,
            "region": identity.get("region", "NZ"),
            "contract": identity.get("contract"),
        }
        title = f"Everyday Rewards ({account[:8]})"
        if self.source == SOURCE_REAUTH:
            entry = self._get_reauth_entry()
            for other in self.hass.config_entries.async_entries(DOMAIN):
                if other.entry_id != entry.entry_id and other.unique_id == account:
                    return self.async_abort(reason="already_configured")
            return self.async_update_reload_and_abort(
                entry, unique_id=account, title=title, data=data
            )
        await self.async_set_unique_id(account)
        self._abort_if_unique_id_configured()
        return self.async_create_entry(title=title, data=data)

    # ------------------------------------------------------- session helpers

    def _archive_session(self) -> None:
        """Move the stored session aside (blocking; executor). Never silent."""
        directory = Path(self.hass.config.path(AUTH_DIR))
        session = directory / SESSION_FILE
        if session.exists():
            os.replace(session, directory / SESSION_ARCHIVE_FILE)
            sync_dir(directory)

    def _archive_intent(self) -> None:
        """Drop an unusable stale login intent (blocking; executor)."""
        intent = Path(self.hass.config.path(AUTH_DIR)) / LOGIN_INTENT_FILE
        if intent.exists():
            intent.unlink()
            sync_dir(intent.parent)

    def _read_waiting_intent_url(self, auth: IndependentAuth) -> str | None:
        """Rebuild the authorize URL of a live intent (blocking; executor).

        begin_login raised login_already_admitted, so the intent exists, is
        `waiting` and is at most 600s old; it is reused only when it was
        created with the current auth client contract.
        """
        try:
            intent = read_json(Path(self.hass.config.path(AUTH_DIR)) / LOGIN_INTENT_FILE)
        except (OSError, ValueError):
            return None
        if (
            not isinstance(intent, dict)
            or intent.get("phase") != "waiting"
            or intent.get("config") != auth.config
            or not isinstance(intent.get("started"), (int, float))
            or auth.clock() - intent["started"] > LOGIN_INTENT_TIMEOUT
        ):
            return None
        try:
            return authorization_url(
                intent["config"], intent["state"], intent["verifier"]
            )
        except (KeyError, Blocked):
            return None

    def _async_abort_for_reason(self, reason: str) -> ConfigFlowResult:
        """Abort with a fixed reason; anything unknown stays generic."""
        if reason in RESTART_REASONS or reason == "auth_client_changed":
            return self.async_abort(reason=reason)
        _LOGGER.warning("Everyday Rewards login blocked by fixed reason: %s", reason)
        return self.async_abort(reason="unknown")
