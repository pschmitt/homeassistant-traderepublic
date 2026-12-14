"""Constants for the Trade Republic integration."""

from __future__ import annotations

from pathlib import Path

from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import STORAGE_DIR

DOMAIN = "traderepublic"
PLATFORMS: list[Platform] = [Platform.EVENT, Platform.SENSOR]


def storage_dir(hass: HomeAssistant) -> Path:
    """Return the integration's storage directory (``.storage/traderepublic``)."""
    return Path(hass.config.path(STORAGE_DIR, DOMAIN))


def safe_phone(phone_number: str) -> str:
    """Return a filesystem-safe token derived from a phone number."""
    return phone_number.replace("+", "").replace(" ", "")


CONF_AUTO_LOGIN = "auto_login"
CONF_COOKIES_FILE = "cookies_file"
CONF_INCLUDE_WATCHLIST = "include_watchlist"
CONF_LOCALE = "locale"
CONF_PHONE_NUMBER = "phone_number"
CONF_PIN = "pin"
CONF_WAF_TOKEN = "waf_token"

DEFAULT_LOCALE = "de"
# tr_refresh (the long-lived auth cookie) has a ~2 h absolute expiry set by
# TR's server.  The session-heartbeat call may extend this server-side, but
# that is unconfirmed.  Polling hourly gives the best chance of keeping the
# session alive while staying within a reasonable API footprint.
DEFAULT_SCAN_INTERVAL = 3600
DEFAULT_WAF_TOKEN = "awswaf"
MAX_TRANSACTIONS = 500
MIN_SCAN_INTERVAL = 3600

# How many seconds before tr_refresh expires to raise the early-warning issue.
SESSION_EXPIRY_WARN_SECS = 90 * 60  # 90 minutes

# Web login started by the integration itself (auto_login option or the
# start_login service). The pending event tells automations that a push
# notification from *this* login is on its way, so a device may approve it.
EVENT_LOGIN_PENDING = f"{DOMAIN}_login_pending"
EVENT_LOGIN_FINISHED = f"{DOMAIN}_login_finished"
SERVICE_START_LOGIN = "start_login"
ATTR_CONFIG_ENTRY_ID = "config_entry_id"
# Seconds between approval polls while a web login is pending.
LOGIN_POLL_INTERVAL = 5
# PINs from the rbw integration and approval on an Android device (options).
CONF_RBW_ENTRY_ID = "rbw_entry_id"
CONF_RBW_PIN_ITEM = "rbw_pin_item_id"
CONF_RBW_PIN_FIELD = "rbw_pin_field"
CONF_DEVICE_APPROVAL = "device_approval"
CONF_DEVICE_SSH = "device_ssh"
CONF_DEVICE_SSH_KEY = "device_ssh_key"
# Config entry id of an SSH Host (ssh_host integration); replaces device_ssh and its key.
CONF_DEVICE_SSH_HOST = "device_ssh_host"
CONF_RBW_DEVICE_PIN_ITEM = "rbw_device_pin_item_id"
CONF_RBW_DEVICE_PIN_FIELD = "rbw_device_pin_field"
DEFAULT_RBW_FIELD = "password"
DEFAULT_DEVICE_SSH_KEY = "/config/.ssh/id_ed25519"
DEVICE_APPROVAL_TIMEOUT = 150
EVENT_DEVICE_APPROVAL = f"{DOMAIN}_device_approval"

# How long a started web login waits for approval. TR's login response only
# carries an SMS-resend countdown (often 0); the approval window is ~2 min.
LOGIN_APPROVAL_TIMEOUT = 180
# Minimum seconds between two automatic login attempts of one account.
AUTO_LOGIN_COOLDOWN = 15 * 60
# Each failed automatic login doubles the wait, up to this many seconds.
AUTO_LOGIN_MAX_COOLDOWN = 6 * 3600
# Failed automatic logins in a row before a repair asks the user to look.
AUTO_LOGIN_FAILURES_REPAIR = 3

REPAIR_AUTH_FAILED = "auth_failed"
REPAIR_LOGIN_REQUIRED = "login_required"
REPAIR_SESSION_EXPIRING = "session_expiring"
REPAIR_AUTO_LOGIN_FAILING = "auto_login_failing"
REPAIR_DEVICE_APPROVAL_FAILED = "device_approval_failed"
# Lines of the device's log shown in the device_approval_failed repair.
DEVICE_APPROVAL_LOG_LINES = 30
