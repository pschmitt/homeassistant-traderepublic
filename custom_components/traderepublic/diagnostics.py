"""Diagnostics support for Trade Republic."""

from __future__ import annotations

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from .const import CONF_COOKIES_FILE, CONF_PHONE_NUMBER, CONF_PIN, CONF_WAF_TOKEN, DOMAIN

TO_REDACT = {CONF_PHONE_NUMBER, CONF_PIN, CONF_COOKIES_FILE, CONF_WAF_TOKEN, "account_id"}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant,
    config_entry: ConfigEntry,
) -> dict:
    """Return diagnostics for a Trade Republic config entry."""
    coordinator = hass.data[DOMAIN][config_entry.entry_id]["coordinator"]
    data = coordinator.data
    return {
        "entry": async_redact_data(dict(config_entry.data), TO_REDACT),
        "options": dict(config_entry.options),
        "portfolio": {
            "positions": len(data.positions) if data else 0,
            "cash_currency": data.cash_currency if data else None,
            "has_data": data is not None,
        },
    }
