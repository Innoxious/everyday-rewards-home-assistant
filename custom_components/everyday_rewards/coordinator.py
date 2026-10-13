"""Coordinator and HA-native scheduling for Everyday Rewards (STEP-4/5).

This replaces the container owner loop. The coordinator performs the same
one-shot check the CLI owner performs (the source library's `__main__.py` owner
mode): `IndependentAuth` over the auth/exchange directories, `NativeAuthProtocol`
built from the bundled (or override) client settings, `OwnedSessions`,
`NativeAPI` with the verified `NativeServerBulkMapper(shop_installed=False)`,
and `Engine.check(slot)`. The `allow_activation` option is read fresh on every
refresh and passed to both `NativeAPI(activation_approved=...)` and
`Engine(activation_enabled=...)`, mirroring the container's
`LIVE_ACTIVATION_APPROVED` wiring; the mapper gate in `rewards/native.py:104-105`
still applies on top.

A scheduler arms HA-native `async_track_point_in_time` triggers at each
configured time plus the per-entry seeded jitter (D3) and calls the
coordinator with the nominal local slot id. The check-now button and service
call `async_check(None)`: the same collect/reconcile/activate flow with no
slot checkpointing, so a manual check may activate offers exactly when the
operator enabled `allow_activation`, while identity fencing and dedupe still
apply.

Confirmed activations are delivered HA-natively (D4): each refresh emits
`everyday_rewards_confirmed` on the HA event bus carrying the engine's
validated completion event, at most once per event id, and — only while the
`allow_notifications` option is on — creates one `persistent_notification`
from the same event. The engine's `events` table primary key remains the
deduplication authority; a refresh only ever reports the events created by
that check. Log lines still carry only fixed reason codes and counts: never
offer titles, tokens, wire errors or exception text
(`rewards/engine.py:37-42`).
"""
from __future__ import annotations

import asyncio
from collections import deque
from collections.abc import Callable
from datetime import datetime
from functools import partial
import json
import logging
from pathlib import Path
import sqlite3
import time as time_module
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.event import async_track_point_in_time
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .client_defaults import load_client_settings
from .const import (
    AUTH_DIR,
    AUTH_REAUTH_REASONS,
    EVENT_CONFIRMED,
    EXCHANGE_DIR,
    OPTION_ALLOW_ACTIVATION,
    OPTION_ALLOW_NOTIFICATIONS,
    OPTION_CHECK_TIMES,
    OPTION_TIMEZONE,
    PERSISTENT_NOTIFICATION_CREATE,
    PERSISTENT_NOTIFICATION_DOMAIN,
    STATE_DIR,
)
from .rewards.catalogue_mapper import NativeServerBulkMapper
from .rewards.engine import Engine
from .rewards.model import Blocked
from .rewards.native import NativeAPI
from .rewards.native_auth import NativeAuthProtocol, OwnedSessions
from .rewards.notifier import message, validate_event
from .rewards.schedule import Schedule
from .rewards.storage import read_json
from .scheduling import (
    DEFAULT_CHECK_TIMES,
    normalize_check_times,
    resolve_timezone,
    upcoming_triggers,
)

_LOGGER = logging.getLogger(__name__)

# Fixed fallback reason for failures that are not library `Blocked` states
# (`rewards/engine.py:122-127` uses the same code for its catch-all).
OWNER_FAILURE = "owner_failure"

# Scheduled triggers and manual refreshes may overlap. The owner discipline is
# single-holder (the library locks are non-blocking), so serialize every
# blocking check in this process. Module-level per the STEP-4 specification.
_REFRESH_LOCK = asyncio.Lock()


def build_owner_api(
    auth_dir: Path, exchange_dir: Path, activation_enabled: bool = False
) -> NativeAPI:
    """Build the owner API stack exactly as the CLI owner mode does (blocking).

    `live_approved=True` mirrors the supervised login: an entry can only exist
    after an operator completed the browser flow (STEP-2). `activation_enabled`
    mirrors `LIVE_ACTIVATION_APPROVED`: when true, `NativeAPI` admits the
    bulk-activation mutation (subject to the mapper gate in
    `rewards/native.py:104-105`); when false, the mutation is blocked inside
    the library.
    """
    protocol = NativeAuthProtocol(load_client_settings(auth_dir), live_approved=True)
    sessions = OwnedSessions(auth_dir, exchange_dir, protocol, time_module.time)
    mapper = NativeServerBulkMapper(shop_installed=False)
    return NativeAPI(
        sessions, mapper=mapper, activation_approved=activation_enabled
    )


def _read_last_event(state_dir: Path) -> dict[str, Any] | None:
    """Read the most recent engine completion event through a read-only handle.

    Returns only verified offer titles, the mutation attribution flag and the
    event's fixed outcome/counts/timestamp (`rewards/engine.py:201-212`).
    Offer IDs are dropped here and this function never logs. Together with the
    check's own `_event_ids`/`_new_events` snapshot (which uses the engine's
    open handle before it closes), this is the only HA-side read of the engine
    database.
    """
    path = state_dir / "activation.sqlite"
    if not path.exists():
        return None
    try:
        database = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    except sqlite3.Error:
        return None
    try:
        row = database.execute(
            "SELECT payload FROM events ORDER BY rowid DESC LIMIT 1"
        ).fetchone()
    except sqlite3.Error:
        return None
    finally:
        database.close()
    if row is None:
        return None
    try:
        event = json.loads(row[0])
    except (TypeError, ValueError):
        return None
    if not isinstance(event, dict):
        return None
    rows = event.get("offers")
    if not isinstance(rows, list) or not rows:
        return None
    offers = []
    for item in rows:
        if not isinstance(item, dict):
            return None
        title = item.get("title")
        if not isinstance(title, str) or not title.strip():
            return None
        reported = item.get("reported_by_mutation")
        offers.append(
            {"title": title, "reported_by_mutation": reported is True}
        )
    summary: dict[str, Any] = {"offers": offers}
    for key in (
        "outcome",
        "confirmed_count",
        "unresolved_count",
        "requested_count",
        "created_at",
    ):
        if key in event:
            summary[key] = event[key]
    return summary


def _event_ids(database: sqlite3.Connection) -> set[str]:
    """Ids of every completion event present before a check runs."""
    try:
        rows = database.execute("SELECT id FROM events")
    except sqlite3.Error:
        return set()
    return {row[0] for row in rows if isinstance(row[0], str)}


def _new_events(
    database: sqlite3.Connection, seen: set[str]
) -> list[dict[str, Any]]:
    """Validated events created since the `seen` snapshot, in creation order.

    The engine's `events` primary key is the dedupe authority and the
    before/after snapshot is what attributes an event to the check that just
    ran: a plain restart (fresh coordinator over the same database) starts
    with every existing event in `seen` and therefore re-announces nothing.
    Each payload is re-validated with the library's own `validate_event`
    before it may leave the executor; a payload that fails validation is
    skipped and never emitted. No title or token is logged.
    """
    try:
        rows = list(database.execute("SELECT id, payload FROM events ORDER BY rowid"))
    except sqlite3.Error:
        return []
    events: list[dict[str, Any]] = []
    for event_id, payload in rows:
        if not isinstance(event_id, str) or event_id in seen:
            continue
        try:
            event = json.loads(payload)
            validate_event(event)
        except Exception:
            continue
        events.append(event)
    return events


def _status_snapshot(state_dir: Path) -> dict[str, Any]:
    """Redacted status fields from `health.json` plus the last event summary.

    Used on the success path and, for its non-reason fields, by the handled
    `Blocked` path (which reports the exception's own fixed code). No value
    from this function is ever logged.
    """
    try:
        health = read_json(state_dir / "health.json")
    except (OSError, ValueError):
        health = None
    if not isinstance(health, dict):
        health = {}
    reason = health.get("reason")
    if not isinstance(reason, str) or not reason:
        reason = None
    pending = health.get("pending_operations")
    if isinstance(pending, bool) or not isinstance(pending, int) or pending < 0:
        pending = None
    updated = health.get("updated_at")
    if isinstance(updated, bool) or not isinstance(updated, (int, float)):
        updated = None
    return {
        "reason": reason,
        "ready": health.get("ready") is True,
        "pending_operations": pending,
        "updated_at": updated,
        "last_event": _read_last_event(state_dir),
    }


def run_check(
    auth_dir: str | Path,
    state_dir: str | Path,
    exchange_dir: str | Path,
    slot: str | None,
    *,
    activation_enabled: bool = False,
    api_factory: Callable[[], Any] | None = None,
    clock: Callable[[], float] = time_module.time,
    events_sink: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Perform one check (blocking; run via the executor).

    Mirrors the CLI owner wiring, with `activation_enabled` selecting the same
    two gates as the container's `LIVE_ACTIVATION_APPROVED`
    (source library `__main__.py:123-125`): the coordinator reads the option
    fresh on every refresh. `slot=None` (check now) reconciles a pending
    operation first and skips slot checkpointing. Returns the fixed health
    reason and counts; raises `Blocked` (a fixed reason code) for handled
    failures. `api_factory` is the offline-test seam for the mocked transport
    harness; production uses the real owner stack.

    `events_sink` (the coordinator's emitter) receives the validated
    completion events created by this check, appended on every path — a
    success, a handled `Blocked`, or an unexpected failure — so a durably
    confirmed event is never silently dropped because a later step of the
    check failed. The sink contents are engine payloads; never log them.
    """
    auth_dir = Path(auth_dir)
    state_dir = Path(state_dir)
    exchange_dir = Path(exchange_dir)
    api = (
        api_factory()
        if api_factory is not None
        else build_owner_api(auth_dir, exchange_dir, activation_enabled)
    )
    engine = Engine(
        api, state_dir, exchange_dir, clock, activation_enabled=activation_enabled
    )
    try:
        seen_events = _event_ids(engine.db)
        try:
            counts = engine.check(slot)
            if slot is not None and not activation_enabled:
                # In read-only mode `Engine.check` cannot record the slot (it
                # only writes slot rows on the activation and empty paths), so
                # the completed slot is recorded here with the engine's own
                # identity key. With activation on the engine records its own
                # rows and a reconciliation-only check does not consume the
                # slot, exactly as the container owner behaves.
                with engine.db:
                    engine.db.execute(
                        "INSERT OR IGNORE INTO slots VALUES (?,?)",
                        (Engine.key(api.identity()), slot),
                    )
            snapshot = _status_snapshot(state_dir)
            result = {
                "slot": slot,
                "reason": snapshot["reason"],
                "ready": snapshot["ready"],
                "confirmed": counts["confirmed"],
                "unresolved": counts["unresolved"],
                "pending_operations": snapshot["pending_operations"],
                "updated_at": snapshot["updated_at"],
                "last_event": snapshot["last_event"],
            }
        finally:
            if events_sink is not None:
                events_sink.extend(_new_events(engine.db, seen_events))
        return result
    finally:
        engine.close()


def run_renewal(
    auth_dir: str | Path,
    exchange_dir: str | Path,
    *,
    clock: Callable[[], float] = time_module.time,
) -> None:
    """Renew the owner session exactly as the first step of a check does.

    Mirrors `Engine.check`'s first step (`rewards/engine.py:47-50`): call
    `NativeAPI.prepare()`, which delegates to `OwnedSessions.prepare_locked()`.
    There is no catalogue read, no offer mutation and no slot recording; a
    fresh session returns without network. Raises the library's fixed `Blocked`
    reason codes. Callers serialize with checks through
    `EverydayRewardsCoordinator.async_renew` (the same in-process
    `_REFRESH_LOCK` the coordinator uses for checks).
    """
    auth_dir = Path(auth_dir)
    exchange_dir = Path(exchange_dir)
    protocol = NativeAuthProtocol(load_client_settings(auth_dir), live_approved=True)
    sessions = OwnedSessions(auth_dir, exchange_dir, protocol, clock)
    api = NativeAPI(sessions)
    api.prepare()


class EverydayRewardsCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """One owner check per refresh; time-scheduled, never polled.

    The check is read-only while `allow_activation` is off; with the option on
    (read fresh on every refresh) the same path may activate offers. Newly
    confirmed events are emitted on the HA event bus (D4); the optional
    persistent notification is behind `allow_notifications`.
    """

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        """Initialize the coordinator (no update interval; triggers drive it)."""
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=entry.title,
            update_interval=None,
        )
        self._pending_slots: deque[str] = deque()
        # Event ids already emitted by this entry's lifetime. The engine's
        # `events` primary key remains the dedupe authority and `run_check`
        # only reports events created by the check that just ran; this set is
        # the second guard against a re-emission across refreshes.
        self._emitted_event_ids: set[str] = set()
        # Diagnostics-only count of bus emissions for this entry lifetime.
        self.emitted_count = 0
        # Most recent fixed reason code from any refresh attempt, success or
        # failure. The outcome sensor keeps this visible when a refresh fails
        # and the other sensors go unavailable; it never holds account data.
        self.last_reason: str | None = None

    def async_queue_slot(self, slot: str | None) -> None:
        """Record a trigger's slot so the next refresh checks exactly it."""
        if slot is not None:
            self._pending_slots.append(slot)

    async def async_check(self, slot: str | None = None) -> None:
        """Run one check for `slot` (or a manual health refresh when None)."""
        self.async_queue_slot(slot)
        await self.async_request_refresh()

    async def async_renew(self) -> None:
        """Run the renewal path under the same in-process lock as checks.

        The exchange flocks were removed with the two-process machinery; this
        lock is what keeps a manual renewal from overlapping a scheduled or
        on-demand check in the single HA process.
        """
        async with _REFRESH_LOCK:
            await self.hass.async_add_executor_job(
                partial(
                    run_renewal,
                    Path(self.hass.config.path(AUTH_DIR)),
                    Path(self.hass.config.path(EXCHANGE_DIR)),
                )
            )

    async def _async_emit_events(self, events: list[dict[str, Any]]) -> None:
        """Announce newly confirmed events through HA-native channels.

        Each event id is emitted at most once per entry lifetime: it must not
        already be in the in-memory set, and `run_check`'s before/after
        snapshot already excludes every event that existed before the refresh
        (so a restart over the same database re-announces nothing). A
        persistent notification is created only while `allow_notifications`
        is on, from the library's validated wording; a failing service call is
        logged with a fixed message — never a title — and never replaces the
        refresh result. The click URL travels as the trailing body line.
        """
        allow_notifications = (
            self.config_entry.options.get(OPTION_ALLOW_NOTIFICATIONS, False) is True
        )
        for event in events:
            event_id = event.get("id")
            if not isinstance(event_id, str) or event_id in self._emitted_event_ids:
                continue
            self._emitted_event_ids.add(event_id)
            self.emitted_count += 1
            self.hass.bus.async_fire(EVENT_CONFIRMED, event)
            if allow_notifications:
                try:
                    await self._async_create_notification(event)
                except Exception:
                    _LOGGER.warning(
                        "Everyday Rewards persistent notification failed"
                    )

    async def _async_create_notification(self, event: dict[str, Any]) -> None:
        """Create the optional persistent notification for a validated event.

        `message()` is the library's wording engine; `validate_event` (run
        before the event was queued) already enforced `unsafe_event_link`, so
        the click URL appended here is the validated constant.
        """
        payload = message(event)
        await self.hass.services.async_call(
            PERSISTENT_NOTIFICATION_DOMAIN,
            PERSISTENT_NOTIFICATION_CREATE,
            {
                "title": payload["title"],
                "message": f"{payload['message']}\n\n{event['click']}",
            },
        )

    async def _async_update_data(self) -> dict[str, Any]:
        """Run the blocking check in the executor and map failures."""
        slot = self._pending_slots.popleft() if self._pending_slots else None
        # Options are read fresh on every refresh, so flipping allow_activation
        # takes effect on the next scheduled or on-demand check without a
        # config entry reload. The native mapper gate still applies when on.
        activation_enabled = (
            self.config_entry.options.get(OPTION_ALLOW_ACTIVATION, False) is True
        )
        state_dir = Path(self.hass.config.path(STATE_DIR))
        async with _REFRESH_LOCK:
            events: list[dict[str, Any]] = []
            try:
                result: dict[str, Any] = await self.hass.async_add_executor_job(
                    partial(
                        run_check,
                        Path(self.hass.config.path(AUTH_DIR)),
                        state_dir,
                        Path(self.hass.config.path(EXCHANGE_DIR)),
                        slot,
                        activation_enabled=activation_enabled,
                        events_sink=events,
                    )
                )
            except Blocked as error:
                # Blocked carries only fixed internal reason codes.
                reason = str(error)
                if reason in AUTH_REAUTH_REASONS:
                    self.last_reason = reason
                    _LOGGER.warning(
                        "Everyday Rewards check requires reauthentication: %s",
                        reason,
                    )
                    await self._async_emit_events(events)
                    raise ConfigEntryAuthFailed(reason) from None
                # A handled block is a health state, not a crash (source-library
                # CLI `__main__.py:130-133`); the engine already wrote health.json,
                # so the sensors keep reporting the redacted status it holds.
                # The exception's own fixed code is the outcome in every case.
                snapshot = await self.hass.async_add_executor_job(
                    _status_snapshot, state_dir
                )
                result = {
                    "slot": slot,
                    "reason": reason,
                    "ready": False,
                    "confirmed": 0,
                    "unresolved": 0,
                    "pending_operations": snapshot["pending_operations"],
                    "updated_at": snapshot["updated_at"],
                    "last_event": snapshot["last_event"],
                }
            except Exception:
                # Exception text may embed wire errors; never log or re-raise
                # it, only the fixed code.
                self.last_reason = OWNER_FAILURE
                await self._async_emit_events(events)
                raise UpdateFailed(OWNER_FAILURE) from None
            await self._async_emit_events(events)
        reason = result.get("reason")
        if isinstance(reason, str) and reason:
            self.last_reason = reason
        # One concise line per refresh, fixed reason codes and counts only. A
        # not-ready result (any Blocked state) is logged at WARNING so it is
        # visible at Home Assistant's default log level; a healthy result
        # stays at INFO.
        summary = (
            "Everyday Rewards check finished: slot=%s reason=%s "
            "confirmed=%d unresolved=%d"
        )
        log = _LOGGER.info if result["ready"] else _LOGGER.warning
        log(
            summary,
            slot or "manual",
            result["reason"],
            result["confirmed"],
            result["unresolved"],
        )
        return result


type EverydayRewardsConfigEntry = ConfigEntry[EverydayRewardsCoordinator]


class EverydayRewardsScheduler:
    """Arm HA-native triggers at the configured times plus persisted jitter."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        coordinator: EverydayRewardsCoordinator,
        jitter: Schedule,
    ) -> None:
        """Store the collaborators; call `async_start` during entry setup."""
        self.hass = hass
        self.entry = entry
        self.coordinator = coordinator
        self.jitter = jitter
        self._cancel: list[CALLBACK_TYPE] = []

    @callback
    def async_start(self) -> None:
        """Arm triggers and watch for live option changes (no reload)."""
        self.entry.async_on_unload(self.async_stop)
        self.entry.async_on_unload(
            self.entry.add_update_listener(self._async_options_changed)
        )
        self._arm()

    @callback
    def async_stop(self) -> None:
        """Cancel every armed trigger."""
        self._clear()

    @callback
    def _clear(self) -> None:
        while self._cancel:
            self._cancel.pop()()

    async def _async_options_changed(
        self, _hass: HomeAssistant, _entry: ConfigEntry
    ) -> None:
        """Re-arm from the new options; options never require a reload."""
        self._arm()

    def _configured_times(self) -> tuple[str, ...]:
        try:
            return normalize_check_times(self.entry.options.get(OPTION_CHECK_TIMES))
        except (TypeError, ValueError):
            _LOGGER.warning(
                "Everyday Rewards invalid check_times option; using defaults"
            )
            return DEFAULT_CHECK_TIMES

    def _timezone(self):
        return resolve_timezone(
            self.entry.options.get(OPTION_TIMEZONE), self.hass.config.time_zone
        )

    @callback
    def _arm(self, skip_slot: str | None = None) -> None:
        """Replace all armed triggers with the next future occurrence each.

        `skip_slot` is set when re-arming from a fired trigger, so a clock
        edge cannot immediately re-arm the slot that just ran.
        """
        self._clear()
        tz = self._timezone()
        triggers = upcoming_triggers(
            # D3: the library's seeded HMAC offset; the private method is the
            # only reusable entry point for arbitrary (configurable) times.
            self.jitter._offset,
            tz,
            self._configured_times(),
            dt_util.utcnow(),
            skip_slot=skip_slot,
        )
        for slot, when in triggers:
            self._cancel.append(
                async_track_point_in_time(
                    self.hass, partial(self._async_fire, slot), when
                )
            )
        if triggers:
            _LOGGER.info(
                "Everyday Rewards schedule armed: %s",
                ", ".join(
                    f"{slot} at {when.astimezone(tz).isoformat()}"
                    for slot, when in triggers
                ),
            )

    async def _async_fire(self, slot: str, _now: datetime) -> None:
        """Re-arm the next occurrence, then queue the fired slot's check."""
        _LOGGER.info("Everyday Rewards schedule fired: slot=%s", slot)
        self._arm(skip_slot=slot)
        await self.coordinator.async_check(slot)
