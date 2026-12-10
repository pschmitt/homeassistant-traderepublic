"""The Trade Republic integration."""

from __future__ import annotations

import voluptuous as vol
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.device_registry import DeviceEntry
from homeassistant.helpers.typing import ConfigType

from .api import TradeRepublicApiClient
from .const import (
    ATTR_CONFIG_ENTRY_ID,
    CONF_COOKIES_FILE,
    CONF_INCLUDE_WATCHLIST,
    CONF_LOCALE,
    CONF_PHONE_NUMBER,
    CONF_PIN,
    CONF_WAF_TOKEN,
    DEFAULT_LOCALE,
    DEFAULT_WAF_TOKEN,
    DOMAIN,
    PLATFORMS,
    SERVICE_START_LOGIN,
    storage_dir,
)
from .coordinator import TradeRepublicCoordinator

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

START_LOGIN_SCHEMA = vol.Schema({vol.Optional(ATTR_CONFIG_ENTRY_ID): cv.string})


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register the integration's services."""
    del config

    async def _start_login(call: ServiceCall) -> None:
        entries = hass.data.get(DOMAIN, {})
        entry_id = call.data.get(ATTR_CONFIG_ENTRY_ID)
        if entry_id is not None:
            if entry_id not in entries:
                raise ServiceValidationError(
                    f"No loaded Trade Republic config entry with id {entry_id}"
                )
            entries = {entry_id: entries[entry_id]}
        if not entries:
            raise ServiceValidationError("No Trade Republic account is loaded")
        for runtime in entries.values():
            coordinator: TradeRepublicCoordinator = runtime["coordinator"]
            await coordinator.async_start_login("service")

    hass.services.async_register(
        DOMAIN, SERVICE_START_LOGIN, _start_login, schema=START_LOGIN_SCHEMA
    )
    return True


async def async_setup_entry(hass: HomeAssistant, config_entry: ConfigEntry) -> bool:
    """Set up Trade Republic from a config entry."""
    client = TradeRepublicApiClient(
        phone_number=config_entry.data[CONF_PHONE_NUMBER],
        pin=config_entry.data[CONF_PIN],
        cookies_file=config_entry.data.get(CONF_COOKIES_FILE),
        storage_dir=storage_dir(hass),
        locale=config_entry.data.get(CONF_LOCALE, DEFAULT_LOCALE),
        waf_token=config_entry.data.get(CONF_WAF_TOKEN, DEFAULT_WAF_TOKEN),
        include_watchlist=config_entry.options.get(
            CONF_INCLUDE_WATCHLIST,
            config_entry.data.get(CONF_INCLUDE_WATCHLIST, False),
        ),
    )
    coordinator = TradeRepublicCoordinator(hass, client, config_entry)

    hass.data.setdefault(DOMAIN, {})[config_entry.entry_id] = {
        "client": client,
        "coordinator": coordinator,
    }

    if coordinator.data is None:
        coordinator.last_update_success = False
    await hass.config_entries.async_forward_entry_setups(config_entry, PLATFORMS)
    config_entry.async_on_unload(config_entry.add_update_listener(async_update_listener))
    config_entry.async_create_background_task(
        hass, coordinator.async_refresh(), "traderepublic_first_refresh"
    )
    return True


async def async_unload_entry(hass: HomeAssistant, config_entry: ConfigEntry) -> bool:
    """Unload a Trade Republic config entry."""
    unload_ok = await hass.config_entries.async_unload_platforms(config_entry, PLATFORMS)
    if unload_ok:
        hass.data[DOMAIN].pop(config_entry.entry_id)
    return unload_ok


async def async_update_listener(hass: HomeAssistant, config_entry: ConfigEntry) -> None:
    """Reload when options change."""
    await hass.config_entries.async_reload(config_entry.entry_id)


async def async_remove_config_entry_device(
    hass: HomeAssistant,
    config_entry: ConfigEntry,
    device_entry: DeviceEntry,
) -> bool:
    """Allow removing stale devices created by older integration versions."""
    del hass, config_entry
    return any(identifier[0] == DOMAIN for identifier in device_entry.identifiers)
