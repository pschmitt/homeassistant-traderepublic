"""Constants for the Trade Republic integration."""

from __future__ import annotations

from pathlib import Path

from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import STORAGE_DIR

DOMAIN = "traderepublic"
PLATFORMS: list[Platform] = [Platform.SENSOR]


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
# Poll hourly so each refresh renews the ~2 h tr_refresh token before it
# expires, keeping the persisted session alive across restarts indefinitely.
DEFAULT_SCAN_INTERVAL = 3600
DEFAULT_WAF_TOKEN = "awswaf"
MAX_TRANSACTIONS = 500
MIN_SCAN_INTERVAL = 3600

REPAIR_AUTH_FAILED = "auth_failed"
REPAIR_LOGIN_REQUIRED = "login_required"
