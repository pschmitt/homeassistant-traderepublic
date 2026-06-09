"""Data update coordinator for Trade Republic."""

from __future__ import annotations

import logging
from datetime import timedelta

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_SCAN_INTERVAL
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import TradeRepublicApiClient, TradeRepublicPortfolioData
from .const import DEFAULT_SCAN_INTERVAL, DOMAIN, REPAIR_AUTH_FAILED, REPAIR_LOGIN_REQUIRED
from .exceptions import (
    TradeRepublicAuthError,
    TradeRepublicConnectionError,
    TradeRepublicLoginRequired,
)

_LOGGER = logging.getLogger(__name__)


class TradeRepublicCoordinator(DataUpdateCoordinator[TradeRepublicPortfolioData]):
    """Coordinate periodic portfolio refreshes."""

    def __init__(
        self,
        hass: HomeAssistant,
        client: TradeRepublicApiClient,
        config_entry: ConfigEntry,
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            name=f"{DOMAIN}_{config_entry.entry_id}",
            update_interval=timedelta(
                seconds=config_entry.options.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)
            ),
        )
        self.client = client
        self.config_entry = config_entry

    async def _async_update_data(self) -> TradeRepublicPortfolioData:
        login_issue = f"{REPAIR_LOGIN_REQUIRED}_{self.config_entry.entry_id}"
        auth_issue = f"{REPAIR_AUTH_FAILED}_{self.config_entry.entry_id}"
        name = self.config_entry.title

        try:
            data = await self.hass.async_add_executor_job(self.client.fetch_data)
        except TradeRepublicLoginRequired as err:
            ir.async_delete_issue(self.hass, DOMAIN, auth_issue)
            ir.async_create_issue(
                self.hass,
                DOMAIN,
                login_issue,
                is_fixable=True,
                severity=ir.IssueSeverity.ERROR,
                translation_key=REPAIR_LOGIN_REQUIRED,
                translation_placeholders={"account_name": name},
                data={"entry_id": self.config_entry.entry_id},
            )
            raise UpdateFailed(f"Trade Republic web login required for {name}: {err}") from err
        except TradeRepublicAuthError as err:
            ir.async_delete_issue(self.hass, DOMAIN, login_issue)
            ir.async_create_issue(
                self.hass,
                DOMAIN,
                auth_issue,
                is_fixable=False,
                severity=ir.IssueSeverity.ERROR,
                translation_key=REPAIR_AUTH_FAILED,
                translation_placeholders={"account_name": name},
            )
            raise UpdateFailed(f"Trade Republic authentication failed for {name}: {err}") from err
        except TradeRepublicConnectionError as err:
            raise UpdateFailed(f"Trade Republic connection failed for {name}: {err}") from err

        ir.async_delete_issue(self.hass, DOMAIN, login_issue)
        ir.async_delete_issue(self.hass, DOMAIN, auth_issue)
        return data
