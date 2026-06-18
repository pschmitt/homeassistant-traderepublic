"""pytr-backed Trade Republic client."""

from __future__ import annotations

import asyncio
import datetime
import logging
import re
from dataclasses import dataclass, field
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from typing import Any

import requests

from .const import DEFAULT_LOCALE, DEFAULT_WAF_TOKEN, safe_phone
from .exceptions import (
    TradeRepublicAuthError,
    TradeRepublicConnectionError,
    TradeRepublicIntegrationError,
    TradeRepublicLoginRequired,
)

_LOGGER = logging.getLogger(__name__)

DEFAULT_TIMEOUT = 12
ISIN_RE = re.compile(r"\b[A-Z]{2}[A-Z0-9]{9}[0-9]\b")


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
    transactions: list[dict[str, Any]] = field(default_factory=list)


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
    cash_iban: str | None = None
    cash_account_number: str | None = None
    positions: dict[str, TradeRepublicPosition] = field(default_factory=dict)
    transactions: list[dict[str, Any]] = field(default_factory=list)


class TradeRepublicApiClient:
    """Small synchronous wrapper around pytr for Home Assistant executors."""

    def __init__(
        self,
        *,
        phone_number: str,
        pin: str,
        cookies_file: str | None = None,
        storage_dir: Path | None = None,
        locale: str = DEFAULT_LOCALE,
        waf_token: str = DEFAULT_WAF_TOKEN,
        include_watchlist: bool = False,
    ) -> None:
        self.phone_number = phone_number
        self.pin = pin
        self.cookies_file = cookies_file or None
        self.storage_dir = storage_dir
        self.locale = locale
        self.waf_token = waf_token
        self.include_watchlist = include_watchlist
        self._pending_login = None

    def account_id(self) -> str:
        """Return a stable account id derived from the configured phone number."""
        return self.phone_number

    def _new_tr(self):
        from .vendor.pytr.api import TradeRepublicApi

        if self.cookies_file:
            cookies_file = Path(self.cookies_file).expanduser()
        else:
            base = self.storage_dir or Path.cwd()
            cookies_file = base / f"cookies.{safe_phone(self.phone_number)}.txt"
        cookies_file.parent.mkdir(parents=True, exist_ok=True)
        return TradeRepublicApi(
            phone_no=self.phone_number,
            pin=self.pin,
            locale=self.locale,
            save_cookies=True,
            cookies_file=str(cookies_file),
            waf_token=self.waf_token,
        )

    def validate(self) -> str:
        """Validate credentials enough to create a config entry."""
        if not self.phone_number.startswith("+"):
            raise TradeRepublicAuthError("Phone number must use international format")
        if not self.pin:
            raise TradeRepublicAuthError("PIN must not be empty")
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
                elif subscription["type"] == "compactPortfolioByType":
                    # Response is {"categories": [{"categoryType": "...", "positions": [...]}]}
                    # Each position uses "isin" instead of "instrumentId"; normalize here.
                    for cat in response.get("categories", []):
                        for pos in cat.get("positions", []):
                            if "instrumentId" not in pos and "isin" in pos:
                                pos["instrumentId"] = pos["isin"]
                            raw_positions.append(pos)
                elif subscription["type"] == "cash":
                    raw_cash = response

            if self.include_watchlist:
                watchlist_id = await tr.watchlist()
                while True:
                    subscription_id, subscription, response = await asyncio.wait_for(
                        tr.recv(), DEFAULT_TIMEOUT
                    )
                    await tr.unsubscribe(subscription_id)
                    if subscription_id == watchlist_id:
                        raw_positions.extend(
                            position
                            for position in response
                            if "netSize" in position
                            and Decimal(str(position.get("netSize", "0"))) > 0
                        )
                        break

            transactions = await self._fetch_transactions(tr)
            positions = await self._build_positions(tr, raw_positions, transactions)
            cash_amount = _decimal(raw_cash[0].get("amount")) if raw_cash else Decimal("0")
            cash_currency = raw_cash[0].get("currencyId", "EUR") if raw_cash else "EUR"
            _raw_account_number = raw_cash[0].get("accountNumber") if raw_cash else None
            cash_iban = _compute_iban(_raw_account_number)
            cash_account_number = _raw_account_number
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
                cash_iban=cash_iban,
                cash_account_number=cash_account_number,
                total_net_value=total_net_value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP),
                total_buy_cost=total_buy_cost.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP),
                total_value=(total_net_value + cash_amount).quantize(
                    Decimal("0.01"), rounding=ROUND_HALF_UP
                ),
                gain_loss=gain_loss.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP),
                gain_loss_percent=gain_loss_percent,
                positions=positions,
                transactions=transactions,
            )
        finally:
            # Persist the session refreshed during this fetch. resume_websession()
            # rotates the short-lived tr_refresh token (~2 h) in memory but pytr
            # only writes cookies to disk at login time, so without this the saved
            # session always expires ~2 h after the last 2FA — and a restart past
            # that window forces re-authentication. Saving here keeps the on-disk
            # refresh token fresh on every poll.
            try:
                tr.save_websession()
            except Exception:  # noqa: BLE001
                _LOGGER.debug(
                    "Failed to persist refreshed Trade Republic session", exc_info=True
                )
            await tr.close()

    async def _fetch_transactions(self, tr) -> list[dict[str, Any]]:
        from .const import MAX_TRANSACTIONS

        all_items: list[dict[str, Any]] = []
        after = None

        try:
            while len(all_items) < MAX_TRANSACTIONS:
                subscription_id = await tr.timeline_transactions(after=after)
                _subscription_id, subscription, response = await asyncio.wait_for(
                    tr.recv(), DEFAULT_TIMEOUT
                )
                await tr.unsubscribe(subscription_id)

                if subscription.get("type") != "timelineTransactions":
                    _LOGGER.debug("Unexpected transaction subscription response: %s", subscription)
                    break

                items = response.get("items", [])
                all_items.extend(items)

                after = response.get("cursors", {}).get("after")
                if not after or not items:
                    break
        except Exception as exc:
            _LOGGER.warning(
                "Failed to fetch Trade Republic transactions: %s", exc, exc_info=True
            )

        return [_serialize_transaction(item) for item in all_items[:MAX_TRANSACTIONS]]

    async def _build_positions(
        self,
        tr,
        raw_positions: list[dict[str, Any]],
        transactions: list[dict[str, Any]],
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
                transactions=[
                    transaction
                    for transaction in transactions
                    if transaction.get("isin") == isin
                ],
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

    def verify_login(self) -> bool:
        """Return True when a pending push-notification login has been approved.

        Polls GET /api/v2/auth/web/login/processes/{processId} — the same
        endpoint TR's web app polls after sending the push notification.  When
        the user taps Approve the response succeeds and authentication cookies
        are set by the server.  Returns False when still pending so the UI can
        ask the user to retry.
        """
        tr = self._pending_login
        if tr is None:
            raise TradeRepublicLoginRequired("Start web login first")
        try:
            approved = tr.poll_weblogin()
        except ValueError as exc:
            _LOGGER.debug("verify_login: process invalid — %s", exc)
            self._pending_login = None
            raise TradeRepublicAuthError(str(exc)) from exc
        except requests.exceptions.HTTPError as exc:
            status = exc.response.status_code if exc.response is not None else None
            _LOGGER.debug("verify_login: HTTPError %s", status)
            raise TradeRepublicConnectionError(str(exc)) from exc
        except requests.exceptions.RequestException as exc:
            raise TradeRepublicConnectionError(str(exc)) from exc
        if approved:
            _LOGGER.info("verify_login: push approval confirmed, session saved")
            self._pending_login = None
        return approved


_TR_BANK_BLZ = "10012345"


def _compute_iban(account_number: str | None) -> str | None:
    """Derive a German IBAN from a Trade Republic cash account number (ISO 7064 MOD 97-10)."""
    if not account_number:
        return None
    bban = _TR_BANK_BLZ + account_number.zfill(10)
    check = 98 - (int(bban + "131400") % 97)
    return f"DE{check:02d}{bban}"


def _decimal(value: Any) -> Decimal:
    if value is None or value == "":
        return Decimal("0")
    return Decimal(str(value))


def _serialize_transaction(item: dict[str, Any]) -> dict[str, Any]:
    amount = item.get("amount") or {}
    return {
        "id": item.get("id"),
        "timestamp": _ts_to_ms(item.get("timestamp")),
        "title": item.get("title"),
        "subtitle": item.get("subtitle"),
        "event_type": item.get("eventType"),
        "amount": amount.get("value"),
        "currency": amount.get("currency"),
        "isin": _find_isin(item),
    }


def _ts_to_ms(value: Any) -> int | None:
    """Convert a TR timestamp to Unix milliseconds.

    TR returns ISO-8601 strings (e.g. "2026-06-09T13:48:38.262+0000").
    The dashboard templates expect a numeric Unix-ms value so that the
    ``t.timestamp > 1e10`` guard works correctly.
    """
    if value is None:
        return None
    if isinstance(value, (int, float)):
        # Already numeric — assume ms if > 1e10, else s→ms.
        return int(value) if value > 1e10 else int(value * 1000)
    try:
        ts = value.replace("Z", "+00:00")
        return int(datetime.datetime.fromisoformat(ts).timestamp() * 1000)
    except Exception:
        return None


def _find_isin(value: Any) -> str | None:
    if isinstance(value, str):
        match = ISIN_RE.search(value)
        return match.group(0) if match else None
    if isinstance(value, dict):
        for item in value.values():
            if found := _find_isin(item):
                return found
    if isinstance(value, list):
        for item in value:
            if found := _find_isin(item):
                return found
    return None
