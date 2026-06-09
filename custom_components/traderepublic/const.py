"""Constants for the Trade Republic integration."""

from __future__ import annotations

from homeassistant.const import Platform

DOMAIN = "traderepublic"
PLATFORMS: list[Platform] = [Platform.SENSOR]

CONF_COOKIES_FILE = "cookies_file"
CONF_INCLUDE_WATCHLIST = "include_watchlist"
CONF_LOCALE = "locale"
CONF_PHONE_NUMBER = "phone_number"
CONF_PIN = "pin"
CONF_WAF_TOKEN = "waf_token"

DEFAULT_LOCALE = "de"
DEFAULT_SCAN_INTERVAL = 21600
DEFAULT_WAF_TOKEN = "awswaf"
MAX_TRANSACTIONS = 500
MIN_SCAN_INTERVAL = 3600

REPAIR_AUTH_FAILED = "auth_failed"
REPAIR_LOGIN_REQUIRED = "login_required"
