"""Bundled static auth-client defaults and the override-file selection.

These are the static public client settings extracted from the native Rewards
app (client id, callback URL, action contract and the fixed request headers);
they are not user secrets, and a fresh install needs nothing outside Home
Assistant. `NativeAuthProtocol.settings` validates the dict
(rewards/native_auth.py:92-108) and folds a digest of the headers into the
contract, so any edit here changes the contract and strands stored sessions
with `auth_client_changed`.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

CLIENT_DEFAULTS: dict[str, Any] = {
    "client_id": "RskGNpWrdYaTZh3972gOAj5mT4pjb9QA",
    "redirect_uri": (
        "https://auth.woolworths.co.nz/android/com.woolworths.rewards/callback"
    ),
    "contract": "native-auth-26.19.0-serialized-v3",
    "headers": {
        "X-Api-Key": "ibZnDx44I4LSQunGSCFV4qq0FZVG92TX",
        "x-metis-federation": "true",
        "x-apigee-location": "apigeeX",
        "x-edr-supported-capabilities": "tigerNew",
        "User-Agent": "Rewards/26.19.0 (AndroidTablet; 32)",
    },
}


def load_client_settings(directory: Path) -> dict[str, Any]:
    """Return auth settings: out-of-tree override when present, else defaults.

    A present override is authoritative and validated by the library; it is
    never silently ignored, because the stored session is bound to whichever
    payload created it (`auth_client_changed` otherwise).
    """
    from .const import CLIENT_FILE
    from .rewards.storage import read_json

    override = Path(directory) / CLIENT_FILE
    if override.exists() or override.is_symlink():
        return read_json(override)
    return {**CLIENT_DEFAULTS, "headers": dict(CLIENT_DEFAULTS["headers"])}
