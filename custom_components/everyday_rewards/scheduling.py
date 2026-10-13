"""Pure scheduling math for the HA-native check triggers (STEP-4).

Slot identities and the seeded HMAC jitter follow the container library
(D3, `rewards/schedule.py:41-52`): the nominal local check time identifies the
slot, and the per-entry seed persisted in `STATE_DIR/schedule.json` keys a
deterministic +/-15 minute offset. Unlike the container's `Schedule`, the
admission window semantics (5-minute grace, no overnight catch-up) do not
apply: this module only ever produces future occurrences, so a missed trigger
simply waits for the next one. No Home Assistant imports live here, which keeps
the math offline-testable.
"""
from __future__ import annotations

from collections.abc import Callable, Iterable
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

# Nominal local times; the coordinator jitter shifts the actual fire time by
# up to +/-15 minutes from each of these.
DEFAULT_CHECK_TIMES: tuple[str, ...] = ("08:00", "14:00", "20:00")


def parse_check_time(value: object) -> time:
    """Parse one configured check time ("HH:MM", "HH:MM:SS" or a time)."""
    if isinstance(value, time):
        return value
    if isinstance(value, str):
        for pattern in ("%H:%M", "%H:%M:%S"):
            try:
                return datetime.strptime(value, pattern).time()
            except ValueError:
                continue
    raise ValueError("invalid check time")


def normalize_check_times(values: object) -> tuple[str, ...]:
    """Return sorted, unique "HH:MM" strings; raises ValueError when invalid."""
    if isinstance(values, str):
        values = [values]
    if values is None:
        values = list(DEFAULT_CHECK_TIMES)
    if not isinstance(values, (list, tuple)):
        raise ValueError("invalid check times")
    normalized = {
        f"{parsed.hour:02d}:{parsed.minute:02d}"
        for parsed in (parse_check_time(value) for value in values)
    }
    if not normalized:
        raise ValueError("no check times")
    return tuple(sorted(normalized))


def slot_identity(nominal: datetime) -> str:
    """Nominal-time slot id: legacy `YYYY-MM-DD:HH`, plus `:MM` off the hour.

    The container records slots as `YYYY-MM-DD:HH` (`schedule.py:52`). The HA
    schedule is configurable down to the minute, which the hour-only form
    cannot distinguish, so minute-precision times append `:MM` to stay unique
    and keep each slot's jitter independent; on-the-hour defaults keep the
    exact legacy id, so the `slots` dedupe table continues to work.
    """
    if nominal.minute == 0:
        return f"{nominal:%Y-%m-%d:%H}"
    return f"{nominal:%Y-%m-%d:%H:%M}"


def resolve_timezone(name: object, fallback: str) -> ZoneInfo:
    """Return the configured timezone, else the Home Assistant local one."""
    for candidate in (name, fallback):
        if isinstance(candidate, str) and candidate:
            try:
                return ZoneInfo(candidate)
            except (KeyError, ValueError):
                continue
    return ZoneInfo("UTC")


def upcoming_triggers(
    offset_for: Callable[[str], int],
    tz: ZoneInfo,
    check_times: Iterable[str],
    now: datetime,
    skip_slot: str | None = None,
) -> list[tuple[str, datetime]]:
    """Return the next future (slot, fire time) per configured check time.

    `offset_for(slot)` is the persisted per-slot jitter in seconds (the
    library's `Schedule._offset`, D3). A planned time that is already past
    (for example after a restart) is skipped in favour of the next day's
    occurrence: a missed trigger waits for the next one, as STEP-4 specifies.
    """
    if now.tzinfo is None:
        raise ValueError("aware timestamp required")
    local_now = now.astimezone(tz)
    triggers: list[tuple[str, datetime]] = []
    for value in check_times:
        parsed = parse_check_time(value)
        # Three days so a `skip_slot` match on either of the first two days
        # still leaves a future occurrence to arm.
        for day_delta in (0, 1, 2):
            day: date = (local_now + timedelta(days=day_delta)).date()
            nominal = datetime.combine(day, parsed, tz)
            slot = slot_identity(nominal)
            if slot == skip_slot:
                continue
            planned = nominal + timedelta(seconds=offset_for(slot))
            if planned > now:
                triggers.append((slot, planned))
                break
    return triggers
