"""Repair flows for Trade Republic."""

from __future__ import annotations

import voluptuous as vol

from homeassistant.components.repairs import RepairsFlow
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResult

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
)
from .exceptions import TradeRepublicAuthError, TradeRepublicConnectionError, TradeRepublicLoginRequired

FIELD_CODE = "verification_code"
FIELD_REQUEST_SMS = "request_sms"
FIELD_RESTART_LOGIN = "restart_login"


class TradeRepublicLoginRepairFlow(RepairsFlow):
    """Fix flow that completes a required Trade Republic web login."""

    def __init__(self, hass: HomeAssistant, entry_id: str | None) -> None:
        self._hass = hass
        self._entry_id = entry_id
        self._client: TradeRepublicApiClient | None = None
        self._countdown: int | None = None

    async def async_step_init(self, user_input: dict | None = None) -> FlowResult:
        """Start the repair flow."""
        return await self.async_step_start(user_input)

    async def async_step_start(self, user_input: dict | None = None) -> FlowResult:
        """Start a web login so Trade Republic sends a push notification."""
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                self._client = self._make_client()
                self._countdown = await self._hass.async_add_executor_job(
                    self._client.start_login
                )
            except TradeRepublicAuthError:
                errors["base"] = "invalid_auth"
            except TradeRepublicConnectionError:
                errors["base"] = "cannot_connect"
            else:
                return await self.async_step_code()

        return self.async_show_form(
            step_id="start",
            data_schema=vol.Schema({}),
            errors=errors,
        )

    async def async_step_code(self, user_input: dict | None = None) -> FlowResult:
        """Wait for push-notification approval or accept an SMS code."""
        errors: dict[str, str] = {}
        if user_input is not None:
            if user_input.get(FIELD_RESTART_LOGIN):
                return await self.async_step_start({})

            # SMS resend requested — send and redisplay the form.
            if user_input.get(FIELD_REQUEST_SMS):
                try:
                    await self._hass.async_add_executor_job(self._require_client().resend_login)
                except TradeRepublicAuthError:
                    errors["base"] = "invalid_auth"
                except TradeRepublicConnectionError:
                    errors["base"] = "cannot_connect"
                return self._show_code_form(errors)

            code = (user_input.get(FIELD_CODE) or "").strip()
            if code:
                # SMS code path: submit code to TR.
                try:
                    await self._hass.async_add_executor_job(
                        self._require_client().complete_login,
                        code,
                    )
                except TradeRepublicAuthError:
                    errors["base"] = "invalid_code"
                except TradeRepublicConnectionError:
                    errors["base"] = "cannot_connect"
                else:
                    await self._reload_entry()
                    return self.async_create_entry(title="", data={})
            else:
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

        return self._show_code_form(errors)

    def _show_code_form(self, errors: dict[str, str] | None = None) -> FlowResult:
        return self.async_show_form(
            step_id="code",
            data_schema=vol.Schema(
                {
                    vol.Optional(FIELD_CODE): str,
                    vol.Optional(FIELD_REQUEST_SMS, default=False): bool,
                    vol.Optional(FIELD_RESTART_LOGIN, default=False): bool,
                }
            ),
            errors=errors or {},
            description_placeholders={"countdown": str(self._countdown or "")},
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
