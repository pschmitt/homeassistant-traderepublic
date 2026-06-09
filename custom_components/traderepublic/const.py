"""Constants for the Trade Republic integration."""

from __future__ import annotations

from homeassistant.const import Platform

DOMAIN = "traderepublic"
PLATFORMS: list[Platform] = [Platform.SENSOR]

CONF_CREDENTIALS_FILE = "credentials_file"
CONF_COOKIES_FILE = "cookies_file"
CONF_INCLUDE_WATCHLIST = "include_watchlist"
CONF_LOCALE = "locale"
CONF_WAF_TOKEN = "waf_token"

DEFAULT_CREDENTIALS_FILE = "/home/pschmitt/.pytr/credentials"
DEFAULT_LOCALE = "de"
DEFAULT_SCAN_INTERVAL = 3600
DEFAULT_WAF_TOKEN = "playwright"
MIN_SCAN_INTERVAL = 300

REPAIR_AUTH_FAILED = "auth_failed"
REPAIR_LOGIN_REQUIRED = "login_required"
