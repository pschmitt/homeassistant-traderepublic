"""Event platform for Trade Republic — one entity for cash + one per portfolio position."""

from __future__ import annotations

import logging
from typing import Any

from homeassistant.components.event import EventEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .api import TradeRepublicPortfolioData
from .const import DOMAIN
from .coordinator import TradeRepublicCoordinator
from .entity import TradeRepublicEntity

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Trade Republic event entities from a config entry."""
    coordinator: TradeRepublicCoordinator = hass.data[DOMAIN][config_entry.entry_id][
        "coordinator"
    ]
    known_isins: set[str] = set()

    cash_entity = TradeRepublicCashTransactionEvent(coordinator)
    async_add_entities([cash_entity])

    @callback
    def _add_missing() -> None:
        new: list[TradeRepublicPositionTransactionEvent] = []
        for isin, position in (
            coordinator.data.positions if coordinator.data else {}
        ).items():
            if isin in known_isins:
                continue
            known_isins.add(isin)
            new.append(TradeRepublicPositionTransactionEvent(coordinator, isin, position.name))
        if new:
            async_add_entities(new)

    _add_missing()
    config_entry.async_on_unload(coordinator.async_add_listener(_add_missing))


class TradeRepublicCashTransactionEvent(TradeRepublicEntity, EventEntity):
    """Event entity that fires on new cash-account transactions (no ISIN)."""

    _attr_event_types = ["transaction"]
    _attr_name = "Cash Last transaction"
    _attr_icon = "mdi:cash"

    def __init__(self, coordinator: TradeRepublicCoordinator) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.config_entry.entry_id}:cash:last_transaction"
        self._last_tx_id: str | None = None

    @callback
    def _handle_coordinator_update(self) -> None:
        data = self.coordinator.data
        if data is None:
            super()._handle_coordinator_update()
            return

        latest = _latest_cash_transaction(data)
        if latest is None:
            super()._handle_coordinator_update()
            return

        tx_id = latest.get("id")
        if self._last_tx_id is None:
            self._last_tx_id = tx_id
        elif tx_id is not None and tx_id != self._last_tx_id:
            self._last_tx_id = tx_id
            self._trigger_event("transaction", _tx_attrs(latest))
            return

        super()._handle_coordinator_update()


class TradeRepublicPositionTransactionEvent(TradeRepublicEntity, EventEntity):
    """Event entity that fires on new buy/sell transactions for one portfolio position."""

    _attr_event_types = ["transaction"]
    _attr_icon = "mdi:chart-line"

    def __init__(
        self,
        coordinator: TradeRepublicCoordinator,
        isin: str,
        position_name: str,
    ) -> None:
        super().__init__(coordinator)
        self._isin = isin
        self._attr_unique_id = f"{coordinator.config_entry.entry_id}:{isin}:last_transaction"
        self._attr_name = f"{position_name} Last transaction"
        self._last_tx_id: str | None = None

    @callback
    def _handle_coordinator_update(self) -> None:
        data = self.coordinator.data
        if data is None:
            super()._handle_coordinator_update()
            return

        position = data.positions.get(self._isin)
        if position is None:
            super()._handle_coordinator_update()
            return

        latest = _latest_by_id(position.transactions)
        if latest is None:
            super()._handle_coordinator_update()
            return

        tx_id = latest.get("id")
        if self._last_tx_id is None:
            self._last_tx_id = tx_id
        elif tx_id is not None and tx_id != self._last_tx_id:
            self._last_tx_id = tx_id
            self._trigger_event("transaction", _tx_attrs(latest))
            return

        super()._handle_coordinator_update()


def _latest_cash_transaction(data: TradeRepublicPortfolioData) -> dict | None:
    """Return the latest transaction with no ISIN (cash account movements)."""
    return _latest_by_id([tx for tx in (data.transactions or []) if not tx.get("isin")])


def _latest_by_id(transactions: list[dict]) -> dict | None:
    """Return the transaction with the lexicographically largest id."""
    best: dict | None = None
    best_id = ""
    for tx in transactions:
        tx_id = tx.get("id") or ""
        if tx_id > best_id:
            best_id = tx_id
            best = tx
    return best


def _tx_attrs(tx: dict) -> dict[str, Any]:
    return {
        "transaction_id": tx.get("id"),
        "title": tx.get("title"),
        "subtitle": tx.get("subtitle"),
        "event_type": tx.get("event_type"),
        "amount": tx.get("amount"),
        "currency": tx.get("currency"),
        "isin": tx.get("isin"),
        "timestamp": tx.get("timestamp"),
    }
