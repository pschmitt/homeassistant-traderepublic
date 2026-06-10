"""The Trade Republic integration."""

from __future__ import annotations

import logging
from pathlib import Path

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceEntry

from .api import TradeRepublicApiClient
from .const import (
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
    safe_phone,
    storage_dir,
)
from .coordinator import TradeRepublicCoordinator

_LOGGER = logging.getLogger(__name__)

# pytr's CLI default, where older versions of this integration stored state.
_LEGACY_DIR = Path("/config/.pytr")


def _migrate_legacy_storage(hass: HomeAssistant, phone_number: str) -> None:
    """Move session/cache files from the legacy ``/config/.pytr`` dir into ``.storage``."""
    if not _LEGACY_DIR.is_dir():
        return
    target = storage_dir(hass)
    safe = safe_phone(phone_number)
    moves = {
        _LEGACY_DIR / f"cookies.{phone_number}.txt": target / f"cookies.{safe}.txt",
        _LEGACY_DIR / f"cache.{safe}.json": target / f"cache.{safe}.json",
    }
    for src, dst in moves.items():
        try:
            if src.exists() and not dst.exists():
                dst.parent.mkdir(parents=True, exist_ok=True)
                src.replace(dst)
                _LOGGER.info("Migrated Trade Republic state %s -> %s", src, dst)
        except OSError as exc:
            _LOGGER.warning("Failed to migrate Trade Republic state %s: %s", src, exc)


async def async_setup_entry(hass: HomeAssistant, config_entry: ConfigEntry) -> bool:
    """Set up Trade Republic from a config entry."""
    await hass.async_add_executor_job(
        _migrate_legacy_storage, hass, config_entry.data[CONF_PHONE_NUMBER]
    )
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
    await coordinator.async_config_entry_first_refresh()

    hass.data.setdefault(DOMAIN, {})[config_entry.entry_id] = {
        "client": client,
        "coordinator": coordinator,
    }

    await hass.config_entries.async_forward_entry_setups(config_entry, PLATFORMS)
    config_entry.async_on_unload(config_entry.add_update_listener(async_update_listener))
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
