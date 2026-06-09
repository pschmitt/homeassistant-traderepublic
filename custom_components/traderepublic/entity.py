"""Base entity for Trade Republic."""

from __future__ import annotations

from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .coordinator import TradeRepublicCoordinator


class TradeRepublicEntity(CoordinatorEntity[TradeRepublicCoordinator]):
    """Base entity for all Trade Republic sensors."""

    _attr_has_entity_name = True
