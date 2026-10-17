"""Sensor platform for Trade Republic portfolio data."""

from __future__ import annotations

import datetime
from decimal import Decimal
from typing import Any

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity, SensorStateClass
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import PERCENTAGE, EntityCategory
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .api import _TR_BANK_BLZ, TradeRepublicPosition
from .const import DOMAIN
from .coordinator import TradeRepublicCoordinator
from .entity import TradeRepublicEntity


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Trade Republic sensors from a config entry."""
    coordinator: TradeRepublicCoordinator = hass.data[DOMAIN][config_entry.entry_id]["coordinator"]
    known_positions: set[str] = set()

    async_add_entities(
        [
            TradeRepublicSessionExpirySensor(coordinator),
            TradeRepublicPortfolioSensor(
                coordinator, "total_value", "Total value", "mdi:chart-areaspline"
            ),
            TradeRepublicPortfolioSensor(
                coordinator, "portfolio_value", "Portfolio value", "mdi:briefcase-outline"
            ),
            TradeRepublicPortfolioSensor(coordinator, "cash", "Cash", "mdi:cash"),
            TradeRepublicPortfolioSensor(
                coordinator, "buy_cost", "Invested cost", "mdi:cash-multiple"
            ),
            TradeRepublicPortfolioSensor(coordinator, "gain_loss", "Gain/loss", "mdi:trending-up"),
            TradeRepublicPortfolioSensor(
                coordinator,
                "gain_loss_percent",
                "Gain/loss percent",
                "mdi:percent-outline",
                percentage=True,
            ),
        ]
    )

    @callback
    def async_sync_positions() -> None:
        data = coordinator.data
        if data is None:
            return

        new_entities: list[SensorEntity] = []
        for isin, position in data.positions.items():
            if isin in known_positions:
                continue
            known_positions.add(isin)
            new_entities.append(TradeRepublicPositionSensor(coordinator, position))
        if new_entities:
            async_add_entities(new_entities)

        # Remove sensors for positions that have been sold (no longer in the
        # portfolio). The coordinator only swaps in fresh data on a successful
        # fetch, so a missing ISIN here means the position is genuinely gone —
        # otherwise it would linger forever as an unavailable entity.
        stale = known_positions - set(data.positions)
        if stale:
            entity_registry = er.async_get(hass)
            for isin in stale:
                known_positions.discard(isin)
                entity_id = entity_registry.async_get_entity_id(
                    "sensor", DOMAIN, f"{config_entry.entry_id}:{isin}:value"
                )
                if entity_id:
                    entity_registry.async_remove(entity_id)

    async_sync_positions()
    config_entry.async_on_unload(coordinator.async_add_listener(async_sync_positions))


class TradeRepublicPortfolioSensor(TradeRepublicEntity, SensorEntity):
    """Sensor representing an account-level portfolio metric."""

    _attr_device_class = SensorDeviceClass.MONETARY
    _attr_state_class = SensorStateClass.TOTAL
    _attr_suggested_display_precision = 2
    _unrecorded_attributes = frozenset({"transactions"})

    def __init__(
        self,
        coordinator: TradeRepublicCoordinator,
        metric: str,
        name: str,
        icon: str,
        *,
        percentage: bool = False,
    ) -> None:
        super().__init__(coordinator)
        self._metric = metric
        self._attr_unique_id = f"{coordinator.config_entry.entry_id}:{metric}"
        self._attr_name = name
        self._attr_icon = icon
        if percentage:
            self._attr_device_class = None
            self._attr_native_unit_of_measurement = PERCENTAGE

    @property
    def available(self) -> bool:
        return self.coordinator.last_update_success and self.coordinator.data is not None

    @property
    def native_unit_of_measurement(self) -> str | None:
        if self._metric == "gain_loss_percent":
            return PERCENTAGE
        data = self.coordinator.data
        return data.cash_currency if data is not None else None

    @property
    def native_value(self) -> Decimal | None:
        data = self.coordinator.data
        if data is None:
            return None
        match self._metric:
            case "total_value":
                return data.total_value
            case "portfolio_value":
                return data.total_net_value
            case "cash":
                return data.cash
            case "buy_cost":
                return data.total_buy_cost
            case "gain_loss":
                return data.gain_loss
            case "gain_loss_percent":
                return data.gain_loss_percent
        return None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        data = self.coordinator.data
        if data is None:
            return {}
        attrs: dict[str, Any] = {
            "positions": len(data.positions),
            "cash_currency": data.cash_currency,
        }
        if self._metric == "cash":
            attrs["transactions"] = data.transactions
            if data.cash_iban is not None:
                attrs["iban"] = data.cash_iban
            if data.cash_account_number is not None:
                attrs["account_number"] = data.cash_account_number
                attrs["blz"] = _TR_BANK_BLZ
        return attrs


class TradeRepublicPositionSensor(TradeRepublicEntity, SensorEntity):
    """Sensor representing the current value of one portfolio position."""

    _attr_device_class = SensorDeviceClass.MONETARY
    _attr_state_class = SensorStateClass.TOTAL
    _attr_suggested_display_precision = 2
    _attr_icon = "mdi:file-chart-outline"
    _unrecorded_attributes = frozenset({"transactions"})

    def __init__(
        self,
        coordinator: TradeRepublicCoordinator,
        position: TradeRepublicPosition,
    ) -> None:
        super().__init__(coordinator)
        self._isin = position.isin
        self._attr_unique_id = f"{coordinator.config_entry.entry_id}:{position.isin}:value"
        self._attr_name = position.name

    @property
    def _position(self) -> TradeRepublicPosition | None:
        data = self.coordinator.data
        return data.positions.get(self._isin) if data is not None else None

    @property
    def available(self) -> bool:
        return self.coordinator.last_update_success and self._position is not None

    @property
    def native_unit_of_measurement(self) -> str | None:
        position = self._position
        return position.currency if position is not None else None

    @property
    def native_value(self) -> Decimal | None:
        position = self._position
        return position.net_value if position is not None else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        position = self._position
        if position is None:
            return {}
        return {
            "isin": position.isin,
            "quantity": str(position.quantity),
            "price": str(position.price),
            "average_buy_in": str(position.average_buy_in),
            "buy_cost": str(position.buy_cost),
            "gain_loss": str(position.gain_loss),
            "gain_loss_percent": (
                str(position.gain_loss_percent) if position.gain_loss_percent is not None else None
            ),
            "transactions": position.transactions,
        }


class TradeRepublicSessionExpirySensor(TradeRepublicEntity, SensorEntity):
    """Diagnostic sensor showing when the TR session (tr_refresh JWT) expires."""

    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_icon = "mdi:clock-alert-outline"
    _attr_name = "Session expiry"

    def __init__(self, coordinator: TradeRepublicCoordinator) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.config_entry.entry_id}:session_expiry"

    @property
    def native_value(self) -> datetime.datetime | None:
        expiry = self.coordinator.session_expiry
        if expiry is None:
            return None
        return datetime.datetime.fromtimestamp(expiry, tz=datetime.UTC)
