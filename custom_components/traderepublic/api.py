"""pytr-backed Trade Republic client."""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from typing import Any

import requests

from .const import DEFAULT_LOCALE, DEFAULT_WAF_TOKEN
from .exceptions import (
    TradeRepublicAuthError,
    TradeRepublicConnectionError,
    TradeRepublicIntegrationError,
    TradeRepublicLoginRequired,
)

_LOGGER = logging.getLogger(__name__)

DEFAULT_TIMEOUT = 12


@dataclass(slots=True)
class TradeRepublicPosition:
    """One Trade Republic portfolio position."""

    isin: str
    name: str
    quantity: Decimal
    price: Decimal
    average_buy_in: Decimal
    net_value: Decimal
    buy_cost: Decimal
    gain_loss: Decimal
    gain_loss_percent: Decimal | None
    currency: str = "EUR"


@dataclass(slots=True)
class TradeRepublicPortfolioData:
    """Trade Republic portfolio snapshot."""

    account_id: str
    cash: Decimal
    cash_currency: str
    total_net_value: Decimal
    total_buy_cost: Decimal
    total_value: Decimal
    gain_loss: Decimal
    gain_loss_percent: Decimal | None
    positions: dict[str, TradeRepublicPosition] = field(default_factory=dict)


class TradeRepublicApiClient:
    """Small synchronous wrapper around pytr for Home Assistant executors."""

    def __init__(
        self,
        *,
        credentials_file: str,
        cookies_file: str | None = None,
        locale: str = DEFAULT_LOCALE,
        waf_token: str = DEFAULT_WAF_TOKEN,
        include_watchlist: bool = False,
    ) -> None:
        self.credentials_file = credentials_file
        self.cookies_file = cookies_file or None
        self.locale = locale
        self.waf_token = waf_token
        self.include_watchlist = include_watchlist

    def account_id(self) -> str:
        """Return a stable account id derived from the configured phone number."""
        phone, _pin = self._read_credentials()
        return phone

    def _read_credentials(self) -> tuple[str, str]:
        path = Path(self.credentials_file).expanduser()
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except OSError as exc:
            raise TradeRepublicAuthError(f"Cannot read credentials file {path}: {exc}") from exc

        if len(lines) < 2 or not lines[0].strip() or not lines[1].strip():
            raise TradeRepublicAuthError(
                f"Credentials file {path} must contain phone number and PIN on separate lines"
            )
        return lines[0].strip(), lines[1].strip()

    def _new_tr(self):
        from pytr.api import TradeRepublicApi

        phone_no, pin = self._read_credentials()
        cookies_file = (
            Path(self.cookies_file).expanduser()
            if self.cookies_file
            else Path(self.credentials_file).expanduser().parent / f"cookies.{phone_no}.txt"
        )
        return TradeRepublicApi(
            phone_no=phone_no,
            pin=pin,
            locale=self.locale,
            save_cookies=True,
            credentials_file=str(Path(self.credentials_file).expanduser()),
            cookies_file=str(cookies_file),
            waf_token=self.waf_token,
        )

    def validate(self) -> str:
        """Validate local credentials enough to create a config entry."""
        return self.account_id()

    def fetch_data(self) -> TradeRepublicPortfolioData:
        """Fetch a complete portfolio snapshot."""
        tr = self._new_tr()
        try:
            if not tr.resume_websession():
                raise TradeRepublicLoginRequired("Trade Republic web login is required")
            return asyncio.run(self._fetch_data_async(tr))
        except TradeRepublicLoginRequired:
            raise
        except requests.exceptions.HTTPError as exc:
            status = exc.response.status_code if exc.response is not None else None
            if status in (401, 403):
                raise TradeRepublicLoginRequired("Trade Republic web session expired") from exc
            raise TradeRepublicConnectionError(str(exc)) from exc
        except requests.exceptions.RequestException as exc:
            raise TradeRepublicConnectionError(str(exc)) from exc
        except TradeRepublicIntegrationError:
            raise
        except Exception as exc:
            raise TradeRepublicConnectionError(str(exc)) from exc

    async def _fetch_data_async(self, tr) -> TradeRepublicPortfolioData:
        try:
            compact_id = await tr.compact_portfolio()
            cash_id = await tr.cash()
            pending = {compact_id: "compactPortfolio", cash_id: "cash"}
            raw_positions: list[dict[str, Any]] = []
            raw_cash: list[dict[str, Any]] = []

            while pending:
                subscription_id, subscription, response = await asyncio.wait_for(
                    tr.recv(), DEFAULT_TIMEOUT
                )
                pending.pop(subscription_id, None)
                await tr.unsubscribe(subscription_id)
                if subscription["type"] == "compactPortfolio":
                    raw_positions = response.get("positions", [])
                elif subscription["type"] == "cash":
                    raw_cash = response

            if self.include_watchlist:
                watchlist_id = await tr.watchlist()
                subscription_id, subscription, response = await asyncio.wait_for(
                    tr.recv(), DEFAULT_TIMEOUT
                )
                if subscription_id == watchlist_id:
                    await tr.unsubscribe(subscription_id)
                    raw_positions.extend(
                        position
                        for position in response
                        if "netSize" in position and Decimal(str(position.get("netSize", "0"))) > 0
                    )

            positions = await self._build_positions(tr, raw_positions)
            cash_amount = _decimal(raw_cash[0].get("amount")) if raw_cash else Decimal("0")
            cash_currency = raw_cash[0].get("currencyId", "EUR") if raw_cash else "EUR"
            total_net_value = sum((p.net_value for p in positions.values()), Decimal("0"))
            total_buy_cost = sum((p.buy_cost for p in positions.values()), Decimal("0"))
            gain_loss = total_net_value - total_buy_cost
            gain_loss_percent = (
                ((total_net_value / total_buy_cost) - Decimal("1")) * Decimal("100")
                if total_buy_cost
                else None
            )

            return TradeRepublicPortfolioData(
                account_id=self.account_id(),
                cash=cash_amount.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP),
                cash_currency=cash_currency,
                total_net_value=total_net_value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP),
                total_buy_cost=total_buy_cost.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP),
                total_value=(total_net_value + cash_amount).quantize(
                    Decimal("0.01"), rounding=ROUND_HALF_UP
                ),
                gain_loss=gain_loss.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP),
                gain_loss_percent=gain_loss_percent,
                positions=positions,
            )
        finally:
            await tr.close()

    async def _build_positions(
        self,
        tr,
        raw_positions: list[dict[str, Any]],
    ) -> dict[str, TradeRepublicPosition]:
        positions_by_isin: dict[str, dict[str, Any]] = {}
        for position in raw_positions:
            isin = position.get("instrumentId")
            if not isin or "netSize" not in position:
                continue
            if _decimal(position.get("netSize")) <= 0:
                continue
            positions_by_isin[isin] = position

        detail_subs: dict[str, dict[str, Any]] = {}
        for position in positions_by_isin.values():
            detail_subs[await tr.instrument_details(position["instrumentId"])] = position

        while detail_subs:
            subscription_id, subscription, response = await asyncio.wait_for(
                tr.recv(), DEFAULT_TIMEOUT
            )
            position = detail_subs.pop(subscription_id, None)
            await tr.unsubscribe(subscription_id)
            if position is None or subscription["type"] != "instrument":
                continue
            position["name"] = response.get("shortName") or position["instrumentId"]
            position["exchangeIds"] = response.get("exchangeIds") or []

        ticker_subs: dict[str, dict[str, Any]] = {}
        for position in positions_by_isin.values():
            exchanges = position.get("exchangeIds") or []
            if not exchanges:
                continue
            ticker_subs[await tr.ticker(position["instrumentId"], exchange=exchanges[0])] = position

        while ticker_subs:
            try:
                subscription_id, subscription, response = await asyncio.wait_for(
                    tr.recv(), DEFAULT_TIMEOUT
                )
            except asyncio.TimeoutError:
                _LOGGER.warning("Timed out waiting for %d Trade Republic tickers", len(ticker_subs))
                break
            position = ticker_subs.pop(subscription_id, None)
            await tr.unsubscribe(subscription_id)
            if position is None or subscription["type"] != "ticker":
                continue
            position["price"] = response.get("last", {}).get("price")

        result: dict[str, TradeRepublicPosition] = {}
        for isin, position in positions_by_isin.items():
            if position.get("price") is None:
                _LOGGER.debug("Skipping %s because no ticker price was returned", isin)
                continue
            quantity = _decimal(position.get("netSize"))
            price = _decimal(position.get("price"))
            average_buy_in = _decimal(position.get("averageBuyIn"))
            net_value = (price * quantity).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            buy_cost = (average_buy_in * quantity).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            gain_loss = net_value - buy_cost
            gain_loss_percent = (
                ((net_value / buy_cost) - Decimal("1")) * Decimal("100") if buy_cost else None
            )
            result[isin] = TradeRepublicPosition(
                isin=isin,
                name=position.get("name") or isin,
                quantity=quantity,
                price=price,
                average_buy_in=average_buy_in,
                net_value=net_value,
                buy_cost=buy_cost,
                gain_loss=gain_loss,
                gain_loss_percent=gain_loss_percent,
            )
        return result

    def start_login(self) -> int:
        """Start a Trade Republic web login and return the countdown in seconds."""
        tr = self._new_tr()
        try:
            countdown = tr.initiate_weblogin()
        except requests.exceptions.HTTPError as exc:
            status = exc.response.status_code if exc.response is not None else None
            if status in (401, 403):
                raise TradeRepublicAuthError(str(exc)) from exc
            raise TradeRepublicConnectionError(str(exc)) from exc
        except requests.exceptions.RequestException as exc:
            raise TradeRepublicConnectionError(str(exc)) from exc
        except ValueError as exc:
            raise TradeRepublicAuthError(str(exc)) from exc
        except Exception as exc:
            raise TradeRepublicConnectionError(str(exc)) from exc
        self._pending_login = tr
        return countdown

    def resend_login(self) -> None:
        """Request a new/SMS verification code for the active web login."""
        tr = getattr(self, "_pending_login", None)
        if tr is None:
            raise TradeRepublicLoginRequired("Start web login first")
        try:
            tr.resend_weblogin()
        except requests.exceptions.HTTPError as exc:
            raise TradeRepublicAuthError(str(exc)) from exc
        except requests.exceptions.RequestException as exc:
            raise TradeRepublicConnectionError(str(exc)) from exc

    def complete_login(self, code: str) -> None:
        """Complete the active web login with a verification code."""
        tr = getattr(self, "_pending_login", None)
        if tr is None:
            raise TradeRepublicLoginRequired("Start web login first")
        try:
            tr.complete_weblogin(code.strip())
        except requests.exceptions.HTTPError as exc:
            raise TradeRepublicAuthError(str(exc)) from exc
        except requests.exceptions.RequestException as exc:
            raise TradeRepublicConnectionError(str(exc)) from exc
        self._pending_login = None


def _decimal(value: Any) -> Decimal:
    if value is None or value == "":
        return Decimal("0")
    return Decimal(str(value))
