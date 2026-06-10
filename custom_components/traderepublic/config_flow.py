"""Config flow for Trade Republic."""

from __future__ import annotations

import logging
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigEntry, ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.const import CONF_NAME, CONF_SCAN_INTERVAL
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.selector import (
    BooleanSelector,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .api import TradeRepublicApiClient
from .const import (
    CONF_COOKIES_FILE,
    CONF_INCLUDE_WATCHLIST,
    CONF_LOCALE,
    CONF_PHONE_NUMBER,
    CONF_PIN,
    CONF_WAF_TOKEN,
    DEFAULT_LOCALE,
    DEFAULT_SCAN_INTERVAL,
    DEFAULT_WAF_TOKEN,
    DOMAIN,
    MIN_SCAN_INTERVAL,
    storage_dir,
)
from .exceptions import TradeRepublicAuthError

_LOGGER = logging.getLogger(__name__)


async def _validate(hass: HomeAssistant, data: dict[str, Any]) -> str:
    client = TradeRepublicApiClient(
        phone_number=data[CONF_PHONE_NUMBER],
        pin=data[CONF_PIN],
        cookies_file=data.get(CONF_COOKIES_FILE),
        storage_dir=storage_dir(hass),
        locale=data.get(CONF_LOCALE, DEFAULT_LOCALE),
        waf_token=data.get(CONF_WAF_TOKEN, DEFAULT_WAF_TOKEN),
        include_watchlist=data.get(CONF_INCLUDE_WATCHLIST, False),
    )
    return await hass.async_add_executor_job(client.validate)


def _schema(
    defaults: dict[str, Any],
    *,
    show_name: bool = True,
    pin_required: bool = True,
) -> vol.Schema:
    fields: dict[vol.Marker, Any] = {
        vol.Required(
            CONF_PHONE_NUMBER,
            default=defaults.get(CONF_PHONE_NUMBER, ""),
        ): TextSelector(),
    }
    if pin_required:
        fields[vol.Required(CONF_PIN)] = TextSelector(
            TextSelectorConfig(type=TextSelectorType.PASSWORD)
        )
    else:
        fields[vol.Optional(CONF_PIN)] = TextSelector(
            TextSelectorConfig(type=TextSelectorType.PASSWORD)
        )
    fields.update(
        {
            vol.Optional(
                CONF_COOKIES_FILE,
                default=defaults.get(CONF_COOKIES_FILE, ""),
            ): TextSelector(),
            vol.Required(
                CONF_LOCALE,
                default=defaults.get(CONF_LOCALE, DEFAULT_LOCALE),
            ): TextSelector(),
            vol.Required(
                CONF_WAF_TOKEN,
                default=defaults.get(CONF_WAF_TOKEN, DEFAULT_WAF_TOKEN),
            ): TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD)),
            vol.Required(
                CONF_INCLUDE_WATCHLIST,
                default=defaults.get(CONF_INCLUDE_WATCHLIST, False),
            ): BooleanSelector(),
        }
    )
    if show_name:
        fields[vol.Optional(CONF_NAME, default=defaults.get(CONF_NAME, "Trade Republic"))] = (
            TextSelector()
        )
    return vol.Schema(fields)


class TradeRepublicConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for Trade Republic."""

    VERSION = 1

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> TradeRepublicOptionsFlow:
        return TradeRepublicOptionsFlow(config_entry)

    async def async_step_user(
        self,
        user_input: dict[str, Any] | None = None,
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}

        if user_input is not None:
            data = {
                CONF_PHONE_NUMBER: user_input[CONF_PHONE_NUMBER].strip(),
                CONF_PIN: user_input[CONF_PIN],
                CONF_COOKIES_FILE: user_input.get(CONF_COOKIES_FILE) or "",
                CONF_LOCALE: user_input.get(CONF_LOCALE, DEFAULT_LOCALE),
                CONF_WAF_TOKEN: user_input.get(CONF_WAF_TOKEN, DEFAULT_WAF_TOKEN),
                CONF_INCLUDE_WATCHLIST: user_input.get(CONF_INCLUDE_WATCHLIST, False),
            }
            try:
                account_id = await _validate(self.hass, data)
            except TradeRepublicAuthError:
                errors["base"] = "invalid_auth"
            except Exception:
                _LOGGER.exception("Unexpected error during Trade Republic config validation")
                errors["base"] = "unknown"
            else:
                await self.async_set_unique_id(f"traderepublic:{account_id}")
                self._abort_if_unique_id_configured()
                return self.async_create_entry(
                    title=user_input.get(CONF_NAME) or "Trade Republic",
                    data=data,
                    options={CONF_SCAN_INTERVAL: DEFAULT_SCAN_INTERVAL},
                )

        return self.async_show_form(
            step_id="user",
            data_schema=_schema(user_input or {}),
            errors=errors,
        )

    async def async_step_reconfigure(
        self,
        user_input: dict[str, Any] | None = None,
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        entry = self._get_reconfigure_entry()

        if user_input is not None:
            data = {
                CONF_PHONE_NUMBER: user_input[CONF_PHONE_NUMBER].strip(),
                CONF_PIN: user_input.get(CONF_PIN) or entry.data[CONF_PIN],
                CONF_COOKIES_FILE: user_input.get(CONF_COOKIES_FILE) or "",
                CONF_LOCALE: user_input.get(CONF_LOCALE, DEFAULT_LOCALE),
                CONF_WAF_TOKEN: user_input.get(CONF_WAF_TOKEN, DEFAULT_WAF_TOKEN),
                CONF_INCLUDE_WATCHLIST: user_input.get(CONF_INCLUDE_WATCHLIST, False),
            }
            try:
                await _validate(self.hass, data)
            except TradeRepublicAuthError:
                errors["base"] = "invalid_auth"
            except Exception:
                _LOGGER.exception("Unexpected error during Trade Republic reconfiguration")
                errors["base"] = "unknown"
            else:
                return self.async_update_reload_and_abort(
                    entry,
                    title=user_input.get(CONF_NAME) or entry.title,
                    data=data,
                )

        return self.async_show_form(
            step_id="reconfigure",
            data_schema=_schema(
                {**entry.data, CONF_PIN: "", CONF_NAME: entry.title},
                pin_required=False,
            ),
            errors=errors,
        )


class TradeRepublicOptionsFlow(OptionsFlow):
    """Handle options for Trade Republic."""

    def __init__(self, config_entry: ConfigEntry) -> None:
        self._config_entry = config_entry

    async def async_step_init(
        self,
        user_input: dict[str, Any] | None = None,
    ) -> ConfigFlowResult:
        if user_input is not None:
            return self.async_create_entry(title="", data=user_input)

        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(
                {
                    vol.Required(
                        CONF_SCAN_INTERVAL,
                        default=self._config_entry.options.get(
                            CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL
                        ),
                    ): NumberSelector(
                        NumberSelectorConfig(
                            min=MIN_SCAN_INTERVAL,
                            mode=NumberSelectorMode.BOX,
                            step=1,
                        )
                    ),
                    vol.Required(
                        CONF_INCLUDE_WATCHLIST,
                        default=self._config_entry.options.get(
                            CONF_INCLUDE_WATCHLIST,
                            self._config_entry.data.get(CONF_INCLUDE_WATCHLIST, False),
                        ),
                    ): BooleanSelector(),
                }
            ),
        )
