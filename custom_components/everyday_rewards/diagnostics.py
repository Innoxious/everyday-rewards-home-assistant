"""Redacted diagnostics for support sessions (STEP-6).

The payload is exactly the engine's already-redacted health document plus
aggregate counts read from the engine database in read-only mode. It never
contains session file contents, tokens, the device id, the account key, offer
IDs, offer titles or exchange-directory contents.

`assert_redacted` is a fail-closed blocklist used both in production (before
the diagnostics are returned) and by the offline test, which also seeds
sentinel values from a synthetic session/event and asserts they appear nowhere.
"""
from __future__ import annotations

import hashlib
from pathlib import Path
import re
import sqlite3
from typing import Any, Iterable, Mapping

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from .const import STATE_DIR
from .rewards.storage import read_json

# Keys that must never appear anywhere in a diagnostics payload. Exact names
# (case-sensitive lower case) that would carry credentials, session contents,
# account/offer identity or exchange state. "offers"/"title" are blocked even
# though this module never emits them: a future edit fails closed.
FORBIDDEN_KEYS = frozenset(
    {
        "access_token",
        "refresh_token",
        "id_token",
        "token",
        "tokens",
        "authorization",
        "headers",
        "client",
        "client_id",
        "client_json",
        "auth0",
        "session",
        "sessions",
        "owned_session",
        "owned_session_json",
        "login_intent",
        "account",
        "account_key",
        "account_hash",
        "subject",
        "sub",
        "device_id",
        "identity",
        "generation",
        "contract",
        "config",
        "configs",
        "offer",
        "offers",
        "offer_id",
        "offer_ids",
        "id",
        "ids",
        "title",
        "titles",
        "exchange",
        "exchange_dir",
        "active_json",
        "event",
        "events",
        "payload",
        "outbox",
        "ledger",
        "delivery",
        "attempts",
    }
)

# The only string shapes diagnostics may contain: fixed engine codes and hex
# group keys. Anything with upper case, whitespace, punctuation outside the
# fixed-code set or a credential length fails closed.
SAFE_STRING = re.compile(r"^[a-z0-9_.:-]{0,128}$")
_UUID_LIKE = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$"
)
_LONG_HEX = re.compile(r"^[0-9a-f]{33,}$")

# Fields allowed out of the engine health document (`rewards/engine.py:37-42`).
HEALTH_FIELDS: tuple[tuple[str, type], ...] = (
    ("schema", int),
    ("ready", bool),
    ("reason", str),
    ("updated_at", (int, float)),
    ("pending_operations", int),
    ("activation_enabled", bool),
)


def _unsafe_string(value: str) -> bool:
    """Return True when a string could carry credentials or user content."""
    return (
        SAFE_STRING.fullmatch(value) is None
        or _UUID_LIKE.fullmatch(value) is not None
        or _LONG_HEX.fullmatch(value) is not None
    )


def redaction_violations(
    payload: Mapping[str, Any], forbidden_values: Iterable[str] = ()
) -> list[str]:
    """Return JSON paths of redaction violations; never includes values.

    Checks every mapping key against `FORBIDDEN_KEYS`, every string against the
    fixed-code shape rules, and every string against the caller's sentinel
    values (used by the offline test to seed real secret material).
    """
    markers = tuple(
        value for value in forbidden_values if isinstance(value, str) and value
    )
    violations: list[str] = []

    def walk(node: Any, path: str) -> None:
        if isinstance(node, dict):
            for key, value in node.items():
                if not isinstance(key, str):
                    violations.append(f"{path}.<non-string-key>")
                    continue
                if key in FORBIDDEN_KEYS or _unsafe_string(key):
                    violations.append(f"{path}.{key}")
                walk(value, f"{path}.{key}")
        elif isinstance(node, list):
            for index, item in enumerate(node):
                walk(item, f"{path}[{index}]")
        elif isinstance(node, str):
            if _unsafe_string(node):
                violations.append(f"{path}=<unsafe-string>")
            elif any(marker in node for marker in markers):
                violations.append(f"{path}=<forbidden-value>")
        elif node is None or isinstance(node, (bool, int, float)):
            return
        else:
            violations.append(f"{path}=<unsupported-type>")

    walk(payload, "$")
    return violations


def assert_redacted(
    payload: Mapping[str, Any], forbidden_values: Iterable[str] = ()
) -> None:
    """Fail closed when any redaction rule is violated.

    The raised message contains paths only, never offending values.
    """
    violations = redaction_violations(payload, forbidden_values)
    if violations:
        raise AssertionError(
            "diagnostics redaction violations: " + ", ".join(sorted(set(violations)))
        )


def _read_health(state_dir: Path) -> dict[str, Any]:
    """Return the allowlisted fields of the engine health document."""
    try:
        document = read_json(state_dir / "health.json")
    except (OSError, ValueError):
        return {}
    if not isinstance(document, dict):
        return {}
    health: dict[str, Any] = {}
    for field, expected in HEALTH_FIELDS:
        value = document.get(field)
        if isinstance(value, bool):
            if expected is not bool:
                continue
        elif expected is bool or not isinstance(value, expected):
            continue
        health[field] = value
    return health


def _read_counts(state_dir: Path) -> dict[str, Any]:
    """Aggregate counts from the engine database through a read-only handle."""
    counts: dict[str, Any] = {
        "operations_total": 0,
        "operations_by_status": {},
        "events_total": 0,
        "confirmed_total": 0,
        "confirmed_by_identity_hash": {},
    }
    path = state_dir / "activation.sqlite"
    if not path.exists():
        return counts
    try:
        database = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    except sqlite3.Error:
        return counts
    try:
        by_status = {
            status: count
            for status, count in database.execute(
                "SELECT status, COUNT(*) FROM operations GROUP BY status"
            )
            if isinstance(status, str) and isinstance(count, int)
        }
        counts["operations_by_status"] = by_status
        counts["operations_total"] = sum(by_status.values())
        counts["events_total"] = int(
            database.execute("SELECT COUNT(*) FROM events").fetchone()[0]
        )
        grouped: dict[str, int] = {}
        total = 0
        for identity, count in database.execute(
            "SELECT identity, COUNT(*) FROM confirmed GROUP BY identity"
        ):
            if not isinstance(identity, str) or not isinstance(count, int):
                continue
            # One opaque sha256 prefix per persisted identity key; the key
            # itself (account hash + session + contract) never leaves the DB.
            grouped[hashlib.sha256(identity.encode("utf-8")).hexdigest()[:16]] = count
            total += count
        counts["confirmed_by_identity_hash"] = grouped
        counts["confirmed_total"] = total
    except sqlite3.Error:
        return counts
    finally:
        database.close()
    return counts


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: ConfigEntry
) -> dict[str, Any]:
    """Return the redacted health document plus aggregate counts.

    Runs the blocking reads in the executor and asserts the blocklist before
    anything can reach Home Assistant's diagnostics download. `emitted_total`
    is the coordinator's in-memory count of `everyday_rewards_confirmed`
    emissions for this entry lifetime (resets on entry reload or restart); it
    is a number, never an event payload.
    """
    state_dir = Path(hass.config.path(STATE_DIR))
    payload = {
        "health": await hass.async_add_executor_job(_read_health, state_dir),
        "counts": await hass.async_add_executor_job(_read_counts, state_dir),
    }
    coordinator = getattr(entry, "runtime_data", None)
    emitted = getattr(coordinator, "emitted_count", 0)
    payload["counts"]["emitted_total"] = (
        emitted
        if isinstance(emitted, int) and not isinstance(emitted, bool) and emitted >= 0
        else 0
    )
    assert_redacted(payload)
    return payload
