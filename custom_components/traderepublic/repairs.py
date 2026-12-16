"""Repair flows for Trade Republic."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from typing import Any

import voluptuous as vol
from homeassistant.components.repairs import RepairsFlow
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResult
from homeassistant.exceptions import HomeAssistantError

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
    LOGIN_APPROVAL_TIMEOUT,
    storage_dir,
)
from .coordinator import TradeRepublicCoordinator
from .device_approval import device_approval_enabled, device_name
from .exceptions import (
    TradeRepublicAuthError,
    TradeRepublicConnectionError,
    TradeRepublicLoginRequired,
)

FIELD_RESTART_LOGIN = "restart_login"
FIELD_APPROVE_ON_DEVICE = "approve_on_device"


class _LoginPendingError(Exception):
    """A login started by the coordinator is still waiting for approval."""


async def _wait_outcome(coordinator: TradeRepublicCoordinator) -> None:
    """Return once the login is decided or the device approval failed.

    Waits on the coordinator's tasks without owning them: cancelling this
    wrapper (the dialog was closed) leaves the login and the device running.
    """
    login_task = coordinator.login_task
    device_task = coordinator.device_approval_task
    while login_task is not None and not login_task.done():
        if device_task is not None and device_task.done():
            if coordinator.device_approval_error is not None:
                return
            device_task = None
        waiting = {login_task} | ({device_task} if device_task is not None else set())
        await asyncio.wait(waiting, return_when=asyncio.FIRST_COMPLETED)


class TradeRepublicLoginRepairFlow(RepairsFlow):
    """Fix flow that completes a required Trade Republic web login.

    Without device approval it runs its own web login and the user taps
    Approve on the phone. With it, the login is started by the coordinator
    (one code path with auto login: events, pending poll, reload on approval)
    and the configured device approves it while the flow shows progress.
    """

    def __init__(self, hass: HomeAssistant, entry_id: str | None) -> None:
        self._hass = hass
        self._entry_id = entry_id
        self._client: TradeRepublicApiClient | None = None
        self._countdown: int | None = None
        self._coordinator: TradeRepublicCoordinator | None = None
        self._progress_task: asyncio.Task | None = None

    async def async_step_init(self, user_input: dict | None = None) -> FlowResult:
        """Start the repair flow."""
        return await self.async_step_start(user_input)

    async def async_step_start(self, user_input: dict | None = None) -> FlowResult:
        """Start a web login so Trade Republic sends a push notification."""
        errors: dict[str, str] = {}
        if user_input is not None:
            self._coordinator = None
            self._progress_task = None
            try:
                if self._device_configured and user_input.get(FIELD_APPROVE_ON_DEVICE):
                    await self._start_coordinator_login()
                else:
                    self._client = self._make_client()
                    self._countdown = await self._hass.async_add_executor_job(
                        self._client.start_login
                    )
            except TradeRepublicAuthError:
                errors["base"] = "invalid_auth"
            except TradeRepublicConnectionError:
                errors["base"] = "cannot_connect"
            except _LoginPendingError:
                errors["base"] = "login_pending"
            else:
                if self._coordinator is not None and self._coordinator.device_approval_task:
                    return await self.async_step_device()
                return await self.async_step_code()

        return self.async_show_form(
            step_id="start",
            data_schema=self._schema(restart=False),
            errors=errors,
            description_placeholders=self._placeholders(),
        )

    async def _start_coordinator_login(self) -> None:
        """Start the login through the coordinator, with the device approving it."""
        runtime = self._hass.data.get(DOMAIN, {}).get(self._entry_id or "")
        if runtime is None:
            raise TradeRepublicConnectionError("The Trade Republic entry is not loaded")
        coordinator: TradeRepublicCoordinator = runtime["coordinator"]
        try:
            await coordinator.async_start_login("repair", device_approval=True)
        except HomeAssistantError as err:
            if coordinator.login_pending:
                raise _LoginPendingError from err
            raise TradeRepublicConnectionError(str(err)) from err
        self._coordinator = coordinator
        self._countdown = LOGIN_APPROVAL_TIMEOUT

    async def async_step_device(self, user_input: dict | None = None) -> FlowResult:
        """Show progress until the login is confirmed or the device failed."""
        coordinator = self._coordinator
        task = coordinator.device_approval_task if coordinator else None
        if coordinator is None or task is None:
            return await self.async_step_code()
        if self._progress_task is None:
            # Closing the dialog cancels this wrapper, not the login or the device.
            self._progress_task = self._hass.async_create_task(_wait_outcome(coordinator))
        if not self._progress_task.done():
            return self.async_show_progress(
                step_id="device",
                progress_action="device_approval",
                progress_task=self._progress_task,
                description_placeholders=self._placeholders(),
            )
        return self.async_show_progress_done(next_step_id="device_done")

    async def async_step_device_done(self, user_input: dict | None = None) -> FlowResult:
        """Finish when the login was approved, else report what went wrong."""
        coordinator = self._coordinator
        if coordinator is None:
            return await self.async_step_code()
        if coordinator.last_login_result == "approved":
            # The coordinator reloads the entry, which clears the issue.
            return self.async_create_entry(title="", data={})
        error = coordinator.device_approval_error
        if error is not None:
            output = getattr(error, "output", "") or "(no output from the device)"
            return self._show_code_form(
                "code",
                {"base": "device_failed"},
                {"device_error": str(error), "device_log": output},
            )
        if coordinator.last_login_result is not None:
            return self._show_code_form("code", {"base": "invalid_auth"})
        return self._show_code_form("code", {"base": "not_approved_yet"})

    async def async_step_code(self, user_input: dict | None = None) -> FlowResult:
        """Wait for push-notification approval."""
        return await self._async_confirm("code", user_input)

    async def _async_confirm(self, step_id: str, user_input: dict | None) -> FlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            if user_input.get(FIELD_RESTART_LOGIN):
                if self._coordinator is not None:
                    await self._coordinator.async_cancel_login()
                return await self.async_step_start(
                    {FIELD_APPROVE_ON_DEVICE: user_input.get(FIELD_APPROVE_ON_DEVICE, False)}
                )
            if self._coordinator is not None:
                # The coordinator's poll decides; the flow reports its result.
                result = self._coordinator.last_login_result
                if result == "approved":
                    return self.async_create_entry(title="", data={})
                errors["base"] = "not_approved_yet" if result is None else "invalid_auth"
                return self._show_code_form(step_id, errors)

            # Push-notification approval path: poll processId status.
            try:
                approved = await self._hass.async_add_executor_job(
                    self._require_client().verify_login
                )
            except TradeRepublicLoginRequired:
                errors["base"] = "cannot_connect"
            except TradeRepublicAuthError:
                # Process expired or denied — restart login.
                errors["base"] = "invalid_auth"
            except TradeRepublicConnectionError:
                errors["base"] = "cannot_connect"
            else:
                if approved:
                    await self._reload_entry()
                    return self.async_create_entry(title="", data={})
                errors["base"] = "not_approved_yet"

        return self._show_code_form(step_id, errors)

    @property
    def _options(self) -> Mapping[str, Any]:
        entry = self._hass.config_entries.async_get_entry(self._entry_id or "")
        return entry.options if entry is not None else {}

    @property
    def _device_configured(self) -> bool:
        return device_approval_enabled(self._options)

    def _placeholders(self, **extra: str) -> dict[str, str]:
        return {
            "countdown": str(self._countdown or ""),
            "device": device_name(self._hass, self._options),
            "device_error": "",
            "device_log": "",
            **extra,
        }

    def _schema(self, *, restart: bool) -> vol.Schema:
        fields: dict[Any, Any] = {}
        if restart:
            fields[vol.Optional(FIELD_RESTART_LOGIN, default=False)] = bool
        if self._device_configured:
            fields[vol.Optional(FIELD_APPROVE_ON_DEVICE, default=True)] = bool
        return vol.Schema(fields)

    def _show_code_form(
        self,
        step_id: str,
        errors: dict[str, str] | None = None,
        placeholders: dict[str, str] | None = None,
    ) -> FlowResult:
        return self.async_show_form(
            step_id=step_id,
            data_schema=self._schema(restart=True),
            errors=errors or {},
            description_placeholders=self._placeholders(**(placeholders or {})),
        )

    def _make_client(self) -> TradeRepublicApiClient:
        if self._entry_id is None:
            raise TradeRepublicAuthError("Missing config entry id")
        entry = self._hass.config_entries.async_get_entry(self._entry_id)
        if entry is None:
            raise TradeRepublicAuthError("Config entry no longer exists")
        return TradeRepublicApiClient(
            phone_number=entry.data[CONF_PHONE_NUMBER],
            pin=entry.data[CONF_PIN],
            cookies_file=entry.data.get(CONF_COOKIES_FILE),
            storage_dir=storage_dir(self._hass),
            locale=entry.data.get(CONF_LOCALE, DEFAULT_LOCALE),
            waf_token=entry.data.get(CONF_WAF_TOKEN, DEFAULT_WAF_TOKEN),
            include_watchlist=entry.options.get(
                CONF_INCLUDE_WATCHLIST,
                entry.data.get(CONF_INCLUDE_WATCHLIST, False),
            ),
        )

    def _require_client(self) -> TradeRepublicApiClient:
        if self._client is None:
            raise TradeRepublicAuthError("Start web login first")
        return self._client

    async def _reload_entry(self) -> None:
        if self._entry_id is not None:
            await self._hass.config_entries.async_reload(self._entry_id)


async def async_create_fix_flow(
    hass: HomeAssistant,
    issue_id: str,
    data: dict | None,
) -> RepairsFlow:
    """Create a repair fix flow for a Trade Republic issue."""
    del issue_id
    entry_id = data.get("entry_id") if data else None
    return TradeRepublicLoginRepairFlow(hass, entry_id)
