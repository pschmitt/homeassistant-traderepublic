"""Data update coordinator for Trade Republic."""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import time
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from http.cookiejar import MozillaCookieJar
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_SCAN_INTERVAL
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import (
    TradeRepublicApiClient,
    TradeRepublicPortfolioData,
    TradeRepublicPosition,
)
from .const import (
    AUTO_LOGIN_COOLDOWN,
    AUTO_LOGIN_FAILURES_REPAIR,
    AUTO_LOGIN_MAX_COOLDOWN,
    CONF_AUTO_LOGIN,
    CONF_RBW_PIN_FIELD,
    CONF_RBW_PIN_ITEM,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    EVENT_DEVICE_APPROVAL,
    EVENT_LOGIN_FINISHED,
    EVENT_LOGIN_PENDING,
    LOGIN_APPROVAL_TIMEOUT,
    LOGIN_POLL_INTERVAL,
    REPAIR_AUTH_FAILED,
    REPAIR_AUTO_LOGIN_FAILING,
    REPAIR_DEVICE_APPROVAL_FAILED,
    REPAIR_LOGIN_REQUIRED,
    REPAIR_SESSION_EXPIRING,
    SESSION_EXPIRY_WARN_SECS,
    safe_phone,
    storage_dir,
)
from .device_approval import (
    async_approve_on_device,
    async_rbw_field,
    device_approval_enabled,
    rbw_pin_configured,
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
        self._login_task: asyncio.Task | None = None
        self._device_task: asyncio.Task | None = None
        # Outcome of the last login started here: None while pending, else
        # "approved", "failed" or "timeout". The repair flow reads it.
        self.last_login_result: str | None = None
        # Error of the last device approval (None when it went through).
        self.device_approval_error: Exception | None = None
        self._last_auto_login = 0.0
        self._auto_login_failures = 0
        config_entry.async_on_unload(self._clear_cache_expiry)

    # ------------------------------------------------------------------
    # Web login started by the integration (auto_login / start_login)
    # ------------------------------------------------------------------

    @property
    def login_pending(self) -> bool:
        """Return True while a web login started here awaits approval."""
        return self._login_task is not None and not self._login_task.done()

    @property
    def device_approval_task(self) -> asyncio.Task | None:
        """The device approval of the latest login; it never raises."""
        return self._device_task

    @property
    def login_task(self) -> asyncio.Task | None:
        """The background poll of the pending login."""
        return self._login_task

    async def async_cancel_login(self) -> None:
        """Stop waiting for the pending login (so a new one can be started)."""
        task = self._login_task
        if task is None or task.done():
            return
        task.cancel()
        await asyncio.wait({task})

    def _event_data(self, **extra: Any) -> dict[str, Any]:
        return {
            "config_entry_id": self.config_entry.entry_id,
            "account_name": self.config_entry.title,
            **extra,
        }

    async def async_start_login(self, reason: str, device_approval: bool | None = None) -> None:
        """Start a web login and wait in the background for its approval.

        Fires ``traderepublic_login_pending`` once Trade Republic has sent the
        push notification, then ``traderepublic_login_finished`` with
        ``result`` set to ``approved``, ``failed`` or ``timeout``. On approval
        the config entry is reloaded, which resumes polling.

        ``device_approval`` overrides whether the configured device approves
        the login (default: the entry's option); it has no effect when no
        device is configured.
        """
        if self.login_pending:
            raise HomeAssistantError(
                f"A Trade Republic login for {self.config_entry.title} is already pending"
            )
        options = self.config_entry.options
        if rbw_pin_configured(options):
            try:
                self.client.pin = await async_rbw_field(
                    self.hass, options, CONF_RBW_PIN_ITEM, CONF_RBW_PIN_FIELD
                )
            except HomeAssistantError as err:
                _LOGGER.warning(
                    "Could not read the Trade Republic PIN from rbw, using the saved one: %s",
                    err,
                )
        try:
            await self.hass.async_add_executor_job(self.client.start_login)
        except (TradeRepublicAuthError, TradeRepublicConnectionError) as err:
            self.hass.bus.async_fire(
                EVENT_LOGIN_FINISHED, self._event_data(reason=reason, result="failed")
            )
            raise HomeAssistantError(
                f"Could not start the Trade Republic login for {self.config_entry.title}: {err}"
            ) from err

        self.last_login_result = None
        self.device_approval_error = None
        self._device_task = None
        countdown = LOGIN_APPROVAL_TIMEOUT
        expires_at = datetime.now(UTC) + timedelta(seconds=countdown)
        _LOGGER.info(
            "Trade Republic web login started for %s (%s); waiting %d s for approval",
            self.config_entry.title,
            reason,
            countdown,
        )
        self.hass.bus.async_fire(
            EVENT_LOGIN_PENDING,
            self._event_data(
                reason=reason,
                countdown=countdown,
                expires_at=expires_at.isoformat(),
            ),
        )
        self._login_task = self.config_entry.async_create_background_task(
            self.hass,
            self._async_wait_for_approval(countdown, reason),
            f"traderepublic_login_{self.config_entry.entry_id}",
        )
        if device_approval_enabled(options) and device_approval is not False:
            # Not tied to the entry: the reload that follows an approval would
            # cancel it while the device is still cleaning up.
            self._device_task = self.hass.async_create_background_task(
                self._async_device_approval(reason),
                f"traderepublic_device_approval_{self.config_entry.entry_id}",
            )

    async def _async_device_approval(self, reason: str) -> None:
        """Have the configured device approve the login that is now pending."""
        _LOGGER.info("Asking the device to approve the Trade Republic login")
        try:
            await async_approve_on_device(self.hass, self.config_entry.options, self.client.pin)
        except asyncio.CancelledError:
            _LOGGER.warning("Trade Republic device approval was cancelled")
            raise
        except Exception as err:  # noqa: BLE001 - report every failure as an event
            if isinstance(err, HomeAssistantError):
                _LOGGER.warning("Trade Republic device approval failed: %s", err)
            else:
                _LOGGER.exception("Unexpected error during Trade Republic device approval")
            self.device_approval_error = err
            self._device_approval_issue(err)
            self.hass.bus.async_fire(
                EVENT_DEVICE_APPROVAL,
                self._event_data(reason=reason, result="failed", message=str(err)),
            )
            return
        ir.async_delete_issue(
            self.hass, DOMAIN, f"{REPAIR_DEVICE_APPROVAL_FAILED}_{self.config_entry.entry_id}"
        )
        # The device saw its approval go through; whether Trade Republic accepted
        # it is the login poll's call (traderepublic_login_finished).
        _LOGGER.info("The device submitted its approval of the Trade Republic login")
        self.hass.bus.async_fire(
            EVENT_DEVICE_APPROVAL, self._event_data(reason=reason, result="submitted")
        )

    async def _async_wait_for_approval(self, countdown: int, reason: str) -> None:
        deadline = time.monotonic() + countdown
        result = "timeout"
        while time.monotonic() < deadline:
            await asyncio.sleep(LOGIN_POLL_INTERVAL)
            try:
                approved = await self.hass.async_add_executor_job(self.client.verify_login)
            except TradeRepublicConnectionError as err:
                _LOGGER.debug("Trade Republic approval poll failed, retrying: %s", err)
                continue
            except (TradeRepublicAuthError, TradeRepublicLoginRequired) as err:
                _LOGGER.warning(
                    "Trade Republic login for %s was not approved: %s",
                    self.config_entry.title,
                    err,
                )
                result = "failed"
                break
            if approved:
                result = "approved"
                break

        _LOGGER.info("Trade Republic login for %s: %s", self.config_entry.title, result)
        self.last_login_result = result
        self.hass.bus.async_fire(
            EVENT_LOGIN_FINISHED, self._event_data(reason=reason, result=result)
        )
        if result == "approved":
            self._auto_login_result(approved=True)
        elif reason != "service":
            self._auto_login_result(approved=False)
        if result == "approved":
            self.hass.config_entries.async_schedule_reload(self.config_entry.entry_id)

    @callback
    def _maybe_auto_login(self, reason: str) -> None:
        """Start a login on our own when the auto_login option allows it."""
        if not self.config_entry.options.get(CONF_AUTO_LOGIN, False):
            return
        if self.login_pending or time.time() - self._last_auto_login < self._auto_login_cooldown:
            return
        self._last_auto_login = time.time()

        async def _start() -> None:
            try:
                await self.async_start_login(reason)
            except HomeAssistantError as err:
                _LOGGER.warning("Automatic Trade Republic login failed: %s", err)
                self._auto_login_result(approved=False)

        self.config_entry.async_create_background_task(
            self.hass, _start(), f"traderepublic_auto_login_{self.config_entry.entry_id}"
        )

    @property
    def _auto_login_cooldown(self) -> float:
        """Wait between automatic logins: doubled by each failure in a row, so
        a device that cannot approve does not send a push every 15 minutes."""
        return min(AUTO_LOGIN_COOLDOWN * 2**self._auto_login_failures, AUTO_LOGIN_MAX_COOLDOWN)

    @callback
    def _device_approval_issue(self, err: Exception) -> None:
        """Raise a repair with the device's own log; the next approval clears it."""
        output = getattr(err, "output", "") or "(no output from the device)"
        ir.async_create_issue(
            self.hass,
            DOMAIN,
            f"{REPAIR_DEVICE_APPROVAL_FAILED}_{self.config_entry.entry_id}",
            is_fixable=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key=REPAIR_DEVICE_APPROVAL_FAILED,
            translation_placeholders={
                "account_name": self.config_entry.title,
                "error": str(err),
                "output": output,
            },
        )

    @callback
    def _auto_login_result(self, *, approved: bool) -> None:
        issue_id = f"{REPAIR_AUTO_LOGIN_FAILING}_{self.config_entry.entry_id}"
        if approved:
            self._auto_login_failures = 0
            ir.async_delete_issue(self.hass, DOMAIN, issue_id)
            return
        self._auto_login_failures += 1
        _LOGGER.info(
            "Automatic Trade Republic login for %s failed %d time(s) in a row; next try in %d min",
            self.config_entry.title,
            self._auto_login_failures,
            self._auto_login_cooldown // 60,
        )
        if self._auto_login_failures >= AUTO_LOGIN_FAILURES_REPAIR:
            ir.async_create_issue(
                self.hass,
                DOMAIN,
                issue_id,
                is_fixable=False,
                severity=ir.IssueSeverity.WARNING,
                translation_key=REPAIR_AUTO_LOGIN_FAILING,
                translation_placeholders={
                    "account_name": self.config_entry.title,
                    "failures": str(self._auto_login_failures),
                },
            )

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
            self._maybe_auto_login("login_required")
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
            self._maybe_auto_login("session_expiring")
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
