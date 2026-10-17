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

REPAIR_AUTH_FAILED = "auth_failed"
REPAIR_LOGIN_REQUIRED = "login_required"
REPAIR_SESSION_EXPIRING = "session_expiring"
