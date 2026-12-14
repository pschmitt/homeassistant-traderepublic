"""Config flow for Trade Republic."""

from __future__ import annotations

import logging
from typing import Any

import voluptuous as vol
from homeassistant.config_entries import ConfigEntry, ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.const import CONF_NAME, CONF_SCAN_INTERVAL
from homeassistant.core import HomeAssistant, callback
from homeassistant.data_entry_flow import section
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.selector import (
    BooleanSelector,
    ConfigEntrySelector,
    ConfigEntrySelectorConfig,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .api import TradeRepublicApiClient
from .const import (
    CONF_AUTO_LOGIN,
    CONF_COOKIES_FILE,
    CONF_DEVICE_APPROVAL,
    CONF_DEVICE_SSH,
    CONF_DEVICE_SSH_HOST,
    CONF_DEVICE_SSH_KEY,
    CONF_INCLUDE_WATCHLIST,
    CONF_LOCALE,
    CONF_PHONE_NUMBER,
    CONF_PIN,
    CONF_RBW_DEVICE_PIN_FIELD,
    CONF_RBW_DEVICE_PIN_ITEM,
    CONF_RBW_ENTRY_ID,
    CONF_RBW_PIN_FIELD,
    CONF_RBW_PIN_ITEM,
    CONF_WAF_TOKEN,
    DEFAULT_DEVICE_SSH_KEY,
    DEFAULT_LOCALE,
    DEFAULT_RBW_FIELD,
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


# Options of the automatic login: where the PINs come from and the device
# that approves the login. Saved in the entry's options.
AUTOMATION_KEYS = (
    CONF_AUTO_LOGIN,
    CONF_RBW_ENTRY_ID,
    CONF_RBW_PIN_ITEM,
    CONF_RBW_PIN_FIELD,
    CONF_DEVICE_APPROVAL,
    CONF_DEVICE_SSH_HOST,
    CONF_DEVICE_SSH,
    CONF_DEVICE_SSH_KEY,
    CONF_RBW_DEVICE_PIN_ITEM,
    CONF_RBW_DEVICE_PIN_FIELD,
)
_BOOLEAN_KEYS = (CONF_AUTO_LOGIN, CONF_DEVICE_APPROVAL)
# Collapsed section with the device's own SSH settings, used when no SSH Host
# device is selected. Stored flat in the options.
SECTION_DEVICE_SSH_MANUAL = "device_ssh_manual"


def _flatten(user_input: dict[str, Any]) -> dict[str, Any]:
    """Merge the manual device SSH section into the top level."""
    data = {k: v for k, v in user_input.items() if k != SECTION_DEVICE_SSH_MANUAL}
    data.update(user_input.get(SECTION_DEVICE_SSH_MANUAL) or {})
    return data


async def _rbw_item_options(hass: HomeAssistant, saved: dict[str, Any]) -> list[SelectOptionDict]:
    """The rbw items this integration may read, plus the saved ones.

    rbw lists nothing until it allows this integration; an item id can be typed.
    """
    labels: dict[str, str] = {}
    try:
        from custom_components.rbw import async_list_items
    except ImportError:
        async_list_items = None
    if async_list_items is not None:
        # One after the other: rbw recognises its caller by the call stack.
        for entry in hass.config_entries.async_entries("rbw"):
            try:
                items = await async_list_items(hass, entry.entry_id)
            except HomeAssistantError:
                continue
            for item in items:
                labels[item["id"]] = item.get("name") or item["id"]
    for key in (CONF_RBW_PIN_ITEM, CONF_RBW_DEVICE_PIN_ITEM):
        if item := saved.get(key):
            labels.setdefault(item, item)
    return [
        SelectOptionDict(value=value, label=label)
        for value, label in sorted(labels.items(), key=lambda pair: pair[1].casefold())
    ]


def _automation_fields(
    defaults: dict[str, Any], items: list[SelectOptionDict]
) -> dict[vol.Marker, Any]:
    def suggested(key: str) -> dict[str, Any]:
        return {"description": {"suggested_value": defaults.get(key) or None}}

    item_selector = SelectSelector(
        SelectSelectorConfig(options=items, custom_value=True, mode=SelectSelectorMode.DROPDOWN)
    )
    return {
        vol.Required(CONF_AUTO_LOGIN, default=defaults.get(CONF_AUTO_LOGIN, False)): (
            BooleanSelector()
        ),
        vol.Optional(CONF_RBW_ENTRY_ID, **suggested(CONF_RBW_ENTRY_ID)): ConfigEntrySelector(
            ConfigEntrySelectorConfig(integration="rbw")
        ),
        vol.Optional(CONF_RBW_PIN_ITEM, **suggested(CONF_RBW_PIN_ITEM)): item_selector,
        vol.Optional(
            CONF_RBW_PIN_FIELD, default=defaults.get(CONF_RBW_PIN_FIELD) or DEFAULT_RBW_FIELD
        ): TextSelector(),
        vol.Required(CONF_DEVICE_APPROVAL, default=defaults.get(CONF_DEVICE_APPROVAL, False)): (
            BooleanSelector()
        ),
        vol.Optional(CONF_DEVICE_SSH_HOST, **suggested(CONF_DEVICE_SSH_HOST)): (
            ConfigEntrySelector(ConfigEntrySelectorConfig(integration="ssh_host"))
        ),
        vol.Required(SECTION_DEVICE_SSH_MANUAL): section(
            vol.Schema(
                {
                    vol.Optional(CONF_DEVICE_SSH, **suggested(CONF_DEVICE_SSH)): TextSelector(),
                    vol.Optional(
                        CONF_DEVICE_SSH_KEY,
                        default=defaults.get(CONF_DEVICE_SSH_KEY) or DEFAULT_DEVICE_SSH_KEY,
                    ): TextSelector(),
                }
            ),
            {"collapsed": True},
        ),
        vol.Optional(CONF_RBW_DEVICE_PIN_ITEM, **suggested(CONF_RBW_DEVICE_PIN_ITEM)): (
            item_selector
        ),
        vol.Optional(
            CONF_RBW_DEVICE_PIN_FIELD,
            default=defaults.get(CONF_RBW_DEVICE_PIN_FIELD) or DEFAULT_RBW_FIELD,
        ): TextSelector(),
    }


def _automation_errors(user_input: dict[str, Any]) -> dict[str, str]:
    errors: dict[str, str] = {}
    rbw_entry = bool(user_input.get(CONF_RBW_ENTRY_ID))
    if rbw_entry != bool(user_input.get(CONF_RBW_PIN_ITEM)):
        errors["base"] = "rbw_incomplete"
    if user_input.get(CONF_RBW_DEVICE_PIN_ITEM) and not rbw_entry:
        errors["base"] = "rbw_incomplete"
    if user_input.get(CONF_DEVICE_APPROVAL) and not (
        user_input.get(CONF_DEVICE_SSH_HOST) or user_input.get(CONF_DEVICE_SSH)
    ):
        errors["base"] = "device_ssh_required"
    return errors


def _automation_options(user_input: dict[str, Any]) -> dict[str, Any]:
    return {
        key: user_input.get(key, False if key in _BOOLEAN_KEYS else "") for key in AUTOMATION_KEYS
    }


def _schema(
    defaults: dict[str, Any],
    *,
    show_name: bool = True,
    pin_required: bool = True,
    extra: dict[vol.Marker, Any] | None = None,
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
    fields.update(extra or {})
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
            user_input = _flatten(user_input)
            data = {
                CONF_PHONE_NUMBER: user_input[CONF_PHONE_NUMBER].strip(),
                CONF_PIN: user_input.get(CONF_PIN) or entry.data[CONF_PIN],
                CONF_COOKIES_FILE: user_input.get(CONF_COOKIES_FILE) or "",
                CONF_LOCALE: user_input.get(CONF_LOCALE, DEFAULT_LOCALE),
                CONF_WAF_TOKEN: user_input.get(CONF_WAF_TOKEN, DEFAULT_WAF_TOKEN),
                CONF_INCLUDE_WATCHLIST: user_input.get(CONF_INCLUDE_WATCHLIST, False),
            }
            errors = _automation_errors(user_input)
            try:
                if not errors:
                    await _validate(self.hass, data)
            except TradeRepublicAuthError:
                errors["base"] = "invalid_auth"
            except Exception:
                _LOGGER.exception("Unexpected error during Trade Republic reconfiguration")
                errors["base"] = "unknown"
            if not errors:
                return self.async_update_reload_and_abort(
                    entry,
                    title=user_input.get(CONF_NAME) or entry.title,
                    data=data,
                    options={**entry.options, **_automation_options(user_input)},
                )

        defaults = {**entry.options, **(user_input or {})}
        return self.async_show_form(
            step_id="reconfigure",
            data_schema=_schema(
                {**entry.data, CONF_PIN: "", CONF_NAME: entry.title},
                pin_required=False,
                extra=_automation_fields(defaults, await _rbw_item_options(self.hass, defaults)),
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
        errors: dict[str, str] = {}
        if user_input is not None:
            user_input = _flatten(user_input)
            errors = _automation_errors(user_input)
            if not errors:
                return self.async_create_entry(
                    title="", data={**user_input, **_automation_options(user_input)}
                )

        defaults = {**self._config_entry.options, **(user_input or {})}
        items = await _rbw_item_options(self.hass, defaults)
        return self.async_show_form(
            step_id="init",
            errors=errors,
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
                    **_automation_fields(defaults, items),
                }
            ),
        )
