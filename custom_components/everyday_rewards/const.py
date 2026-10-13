"""Constants for the Everyday Rewards integration."""

DOMAIN = "everyday_rewards"

STORAGE_DIR = DOMAIN

# HA-side runtime storage, relative to the Home Assistant configuration
# directory (on HAOS that is /config). All of it lives outside the component
# tree, so the library's credentials_inside_build_context guard still applies
# and passes (rewards/auth.py). This is the final layout (STEP-3): auth/,
# state/ and exchange/ are created 0700 by private_dir on entry setup. There
# is no notification ledger: STEP-7 retired the delivery worker (D4), so
# confirmed activations are delivered HA-natively and no worker state exists.
STORAGE_ROOT = f".storage/{DOMAIN}"
AUTH_DIR = f"{STORAGE_ROOT}/auth"  # /config/.storage/everyday_rewards/auth/
STATE_DIR = f"{STORAGE_ROOT}/state"  # activation.sqlite + schedule jitter seed
EXCHANGE_DIR = f"{STORAGE_ROOT}/exchange"  # library owner/generation gate dir
DIRECTORIES: tuple[str, ...] = (AUTH_DIR, STATE_DIR, EXCHANGE_DIR)

CLIENT_FILE = "client.json"  # optional auth client override inside AUTH_DIR
SESSION_FILE = "owned-session.json"  # rewards/auth.py session schema
SESSION_ARCHIVE_FILE = "owned-session.json.replaced"
LOGIN_INTENT_FILE = "login-intent.json"  # rewards/auth.py login intent record

LOGIN_INTENT_TIMEOUT = 600  # rewards/auth.py

# Config-entry options (options_flow.py). allow_activation replaces the
# container's LIVE_ACTIVATION_APPROVED gate; it is read fresh on every check
# (STEP-5), so toggling it never needs a reload. allow_notifications gates the
# optional persistent notification created per confirmed event (STEP-7); it is
# read at emission time, so toggling it never needs a reload either. Both
# default to false. check_times/timezone feed the HA-native trigger schedule;
# they are read live on every arm and refresh, so changing them never needs a
# reload.
OPTION_ALLOW_ACTIVATION = "allow_activation"
OPTION_ALLOW_NOTIFICATIONS = "allow_notifications"
OPTION_CHECK_TIMES = "check_times"
OPTION_TIMEZONE = "timezone"

# HA-native delivery (STEP-7, D4): after a check confirms new activations the
# coordinator fires this event once per engine event id, carrying the engine's
# validated completion event. Transport beyond the bus — for example a user's
# own notify service — is a user automation, not a built-in channel. The
# optional persistent notification is created through the core service below.
EVENT_CONFIRMED = "everyday_rewards_confirmed"
PERSISTENT_NOTIFICATION_DOMAIN = "persistent_notification"
PERSISTENT_NOTIFICATION_CREATE = "create"

# On-demand check service (services.yaml; handler in __init__.py). It runs the
# same coordinator path as a scheduled trigger; with allow_activation off the
# check is read-only.
SERVICE_CHECK_NOW = "check_now"

ATTR_ACCOUNT = "account"
ATTR_LAST_CHECK = "last_check"
ATTR_REASON = "reason"

# Session phases (rewards/auth.py `_load`) and Blocked reason codes that strand
# a stored session: no normal refresh/exchange can recover it. STEP-4's
# coordinator imports this table and raises ConfigEntryAuthFailed for every key
# so Home Assistant offers a reauth flow.
AUTH_REAUTH_REASONS: dict[str, str] = {
    "identity_mismatch": "ConfigEntryAuthFailed",
    "identity_changed": "ConfigEntryAuthFailed",
    "auth0_admitted": "ConfigEntryAuthFailed",
    "exchange_admitted": "ConfigEntryAuthFailed",
    "renewal_outcome_uncertain": "ConfigEntryAuthFailed",
    "owned_session_missing": "ConfigEntryAuthFailed",
    "auth_client_changed": "ConfigEntryAuthFailed",
}
