"""Data update coordinator for Trade Republic."""

from __future__ import annotations

import base64
import json
import logging
import time
from datetime import timedelta
from decimal import Decimal
from http.cookiejar import MozillaCookieJar
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_SCAN_INTERVAL
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import (
    TradeRepublicApiClient,
    TradeRepublicPortfolioData,
    TradeRepublicPosition,
)
from .const import (
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    REPAIR_AUTH_FAILED,
    REPAIR_LOGIN_REQUIRED,
    REPAIR_SESSION_EXPIRING,
    SESSION_EXPIRY_WARN_SECS,
    safe_phone,
    storage_dir,
)
from .exceptions import (
    TradeRepublicAuthError,
    TradeRepublicConnectionError,
    TradeRepublicLoginRequired,
)

_LOGGER = logging.getLogger(__name__)

# Serve cached data for up to 48 h before treating stale cache as unavailable.
_CACHE_MAX_AGE = 48 * 3600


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
            config_entry=config_entry,
            name=f"{DOMAIN}_{config_entry.entry_id}",
            update_interval=timedelta(
                seconds=config_entry.options.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)
            ),
        )
        self.client = client
        self._cache_file = storage_dir(hass) / f"cache.{safe_phone(client.phone_number)}.json"
        self.session_expiry: float | None = None
        self.cache_timestamp: float | None = None
        self._cancel_cache_expiry = None
        config_entry.async_on_unload(self._clear_cache_expiry)

    @callback
    def _clear_cache_expiry(self) -> None:
        if self._cancel_cache_expiry is not None:
            self._cancel_cache_expiry()
            self._cancel_cache_expiry = None

    def _schedule_cache_expiry(self) -> None:
        self._clear_cache_expiry()
        remaining = max(0, _CACHE_MAX_AGE - (time.time() - self.cache_timestamp))

        @callback
        def _expire(_now) -> None:
            self._cancel_cache_expiry = None
            self.async_set_update_error(UpdateFailed("Cached portfolio expired; sign in again"))

        self._cancel_cache_expiry = async_call_later(self.hass, remaining, _expire)

    # ------------------------------------------------------------------
    # Cache helpers (run in executor — plain file I/O)
    # ------------------------------------------------------------------

    def _get_refresh_token_expiry(self) -> float | None:
        """Return the Unix expiry timestamp of the saved tr_refresh JWT, or None."""
        cookies_file = (
            storage_dir(self.hass) / f"cookies.{safe_phone(self.client.phone_number)}.txt"
        )
        if not cookies_file.exists():
            return None
        try:
            jar = MozillaCookieJar(str(cookies_file))
            jar.load(ignore_discard=True, ignore_expires=True)
            for cookie in jar:
                if cookie.name == "tr_refresh":
                    parts = cookie.value.split(".")
                    if len(parts) >= 2:
                        payload = json.loads(base64.urlsafe_b64decode(parts[1] + "==="))
                        exp = payload.get("exp")
                        return float(exp) if exp else None
        except Exception as exc:  # noqa: BLE001
            _LOGGER.debug("Failed to read tr_refresh expiry: %s", exc)
        return None

    def _save_cache(self, data: TradeRepublicPortfolioData) -> None:
        self._cache_file.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "timestamp": time.time(),
            "data": _serialize_portfolio(data),
        }
        try:
            self._cache_file.write_text(json.dumps(payload))
        except Exception as exc:  # noqa: BLE001
            _LOGGER.warning("Failed to persist Trade Republic cache: %s", exc)

    def _load_cache(self) -> TradeRepublicPortfolioData | None:
        if not self._cache_file.exists():
            return None
        try:
            payload = json.loads(self._cache_file.read_text())
            age = time.time() - payload["timestamp"]
            if age > _CACHE_MAX_AGE:
                _LOGGER.debug("Trade Republic cache is %d h old — ignoring", int(age / 3600))
                return None
            _LOGGER.info(
                "Trade Republic: using cached portfolio data (age %.0f min)",
                age / 60,
            )
            data = _deserialize_portfolio(payload["data"])
            self.cache_timestamp = payload["timestamp"]
            return data
        except Exception as exc:  # noqa: BLE001
            _LOGGER.warning("Failed to load Trade Republic cache: %s", exc)
            return None

    # ------------------------------------------------------------------
    # Core update
    # ------------------------------------------------------------------

    async def _async_update_data(self) -> TradeRepublicPortfolioData:
        login_issue = f"{REPAIR_LOGIN_REQUIRED}_{self.config_entry.entry_id}"
        auth_issue = f"{REPAIR_AUTH_FAILED}_{self.config_entry.entry_id}"
        expiry_issue = f"{REPAIR_SESSION_EXPIRING}_{self.config_entry.entry_id}"
        name = self.config_entry.title

        try:
            data = await self.hass.async_add_executor_job(self.client.fetch_data)
        except TradeRepublicLoginRequired as err:
            # Web login / 2FA is required. Pause the periodic polling so we stop
            # hammering Trade Republic with useless session-resume requests every
            # interval. Completing the repair flow reloads the config entry, which
            # recreates this coordinator with its configured update_interval and
            # thereby resumes polling.
            if self.update_interval is not None:
                _LOGGER.info(
                    "Trade Republic login required for %s — pausing automatic "
                    "updates until re-authentication.",
                    name,
                )
                self.update_interval = None
            # Try to return cached data so sensors stay active across restarts.
            cached = await self.hass.async_add_executor_job(self._load_cache)
            if cached is not None:
                _LOGGER.info(
                    "Trade Republic session expired for %s — serving cached data "
                    "and raising repair issue.",
                    name,
                )
                ir.async_delete_issue(self.hass, DOMAIN, auth_issue)
                ir.async_delete_issue(self.hass, DOMAIN, expiry_issue)
                ir.async_create_issue(
                    self.hass,
                    DOMAIN,
                    login_issue,
                    is_fixable=True,
                    severity=ir.IssueSeverity.WARNING,
                    translation_key=REPAIR_LOGIN_REQUIRED,
                    translation_placeholders={"account_name": name},
                    data={"entry_id": self.config_entry.entry_id},
                )
                self._schedule_cache_expiry()
                return cached

            ir.async_delete_issue(self.hass, DOMAIN, auth_issue)
            ir.async_delete_issue(self.hass, DOMAIN, expiry_issue)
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
            ir.async_delete_issue(self.hass, DOMAIN, expiry_issue)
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
        self._clear_cache_expiry()
        self.cache_timestamp = None
        await self.hass.async_add_executor_job(self._save_cache, data)

        # Proactively warn the user when tr_refresh is close to expiry so they
        # can re-authorize before sensors go unavailable.  tr_refresh carries a
        # ~2 h absolute expiry set by TR's server; polling alone may not extend
        # it.  Raising a fixable WARNING while the session is still valid gives
        # the user time to approve the push notification at their convenience.
        refresh_expiry = await self.hass.async_add_executor_job(self._get_refresh_token_expiry)
        self.session_expiry = refresh_expiry
        if refresh_expiry and refresh_expiry - time.time() < SESSION_EXPIRY_WARN_SECS:
            remaining_min = int(max(0, refresh_expiry - time.time()) // 60)
            ir.async_create_issue(
                self.hass,
                DOMAIN,
                expiry_issue,
                is_fixable=True,
                severity=ir.IssueSeverity.WARNING,
                translation_key=REPAIR_SESSION_EXPIRING,
                translation_placeholders={
                    "account_name": name,
                    "minutes": str(remaining_min),
                },
                data={"entry_id": self.config_entry.entry_id},
            )
        else:
            ir.async_delete_issue(self.hass, DOMAIN, expiry_issue)

        return data


# ------------------------------------------------------------------
# JSON serialisation helpers
# ------------------------------------------------------------------


def _d(value: Any) -> str | None:
    """Decimal → string for JSON storage."""
    return str(value) if value is not None else None


def _serialize_portfolio(data: TradeRepublicPortfolioData) -> dict:
    return {
        "account_id": data.account_id,
        "cash": _d(data.cash),
        "cash_currency": data.cash_currency,
        "cash_iban": data.cash_iban,
        "cash_account_number": data.cash_account_number,
        "total_net_value": _d(data.total_net_value),
        "total_buy_cost": _d(data.total_buy_cost),
        "total_value": _d(data.total_value),
        "gain_loss": _d(data.gain_loss),
        "gain_loss_percent": _d(data.gain_loss_percent),
        "positions": {
            isin: {
                "isin": pos.isin,
                "name": pos.name,
                "quantity": _d(pos.quantity),
                "price": _d(pos.price),
                "average_buy_in": _d(pos.average_buy_in),
                "net_value": _d(pos.net_value),
                "buy_cost": _d(pos.buy_cost),
                "gain_loss": _d(pos.gain_loss),
                "gain_loss_percent": _d(pos.gain_loss_percent),
                "currency": pos.currency,
                "transactions": pos.transactions,
            }
            for isin, pos in data.positions.items()
        },
        "transactions": data.transactions,
    }


def _deserialize_portfolio(raw: dict) -> TradeRepublicPortfolioData:
    positions = {
        isin: TradeRepublicPosition(
            isin=pos["isin"],
            name=pos["name"],
            quantity=Decimal(pos["quantity"]),
            price=Decimal(pos["price"]),
            average_buy_in=Decimal(pos["average_buy_in"]),
            net_value=Decimal(pos["net_value"]),
            buy_cost=Decimal(pos["buy_cost"]),
            gain_loss=Decimal(pos["gain_loss"]),
            gain_loss_percent=(
                Decimal(pos["gain_loss_percent"]) if pos["gain_loss_percent"] is not None else None
            ),
            currency=pos.get("currency", "EUR"),
            transactions=pos.get("transactions", []),
        )
        for isin, pos in raw["positions"].items()
    }
    return TradeRepublicPortfolioData(
        account_id=raw["account_id"],
        cash=Decimal(raw["cash"]),
        cash_currency=raw["cash_currency"],
        cash_iban=raw.get("cash_iban"),
        cash_account_number=raw.get("cash_account_number"),
        total_net_value=Decimal(raw["total_net_value"]),
        total_buy_cost=Decimal(raw["total_buy_cost"]),
        total_value=Decimal(raw["total_value"]),
        gain_loss=Decimal(raw["gain_loss"]),
        gain_loss_percent=(
            Decimal(raw["gain_loss_percent"]) if raw["gain_loss_percent"] is not None else None
        ),
        positions=positions,
        transactions=raw.get("transactions", []),
    )
