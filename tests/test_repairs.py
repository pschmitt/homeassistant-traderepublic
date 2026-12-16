"""Tests for the login repair flow and its device approval."""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import HomeAssistantError
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.traderepublic.const import (
    CONF_DEVICE_APPROVAL,
    CONF_DEVICE_SSH,
    CONF_DEVICE_SSH_HOST,
    DOMAIN,
)
from custom_components.traderepublic.device_approval import (
    DEVICE_NAME_FALLBACK,
    DeviceApprovalError,
    device_name,
)
from custom_components.traderepublic.repairs import (
    FIELD_APPROVE_ON_DEVICE,
    FIELD_RESTART_LOGIN,
    TradeRepublicLoginRepairFlow,
)


class FakeCoordinator:
    """Stands in for TradeRepublicCoordinator: scripted login and device outcome."""

    def __init__(self, *, device_error=None, login_result="approved", login_delay=0.05):
        self.device_error = device_error
        self.login_result = login_result
        self.login_delay = login_delay
        self.login_task = None
        self.device_approval_task = None
        self.device_approval_error = None
        self.last_login_result = None
        self.starts: list[tuple[str, bool | None]] = []
        self.start_error: Exception | None = None

    @property
    def login_pending(self):
        return self.login_task is not None and not self.login_task.done()

    async def async_start_login(self, reason, device_approval=None):
        if self.start_error:
            raise self.start_error
        self.starts.append((reason, device_approval))
        self.last_login_result = None
        self.device_approval_error = None

        async def device():
            await asyncio.sleep(0)
            self.device_approval_error = self.device_error

        async def login():
            await asyncio.sleep(self.login_delay)
            self.last_login_result = self.login_result

        self.device_approval_task = asyncio.create_task(device())
        self.login_task = asyncio.create_task(login())

    async def async_cancel_login(self):
        if self.login_task and not self.login_task.done():
            self.login_task.cancel()
            await asyncio.wait({self.login_task})


def _entry(hass, **options):
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Trade Republic",
        data={"phone_number": "+490000000", "pin": "0000"},
        options=options,
    )
    entry.add_to_hass(hass)
    return entry


def _flow(hass, entry, coordinator=None):
    if coordinator is not None:
        hass.data.setdefault(DOMAIN, {})[entry.entry_id] = {"coordinator": coordinator}
    flow = TradeRepublicLoginRepairFlow(hass, entry.entry_id)
    flow.hass = hass
    return flow


async def _drive_progress(flow, result):
    """Wait for the progress task like the flow manager would, then continue."""
    assert result["type"] is FlowResultType.SHOW_PROGRESS
    await result["progress_task"]
    return await flow.async_step_device()


async def test_start_form_offers_device_when_configured(hass):
    entry = _entry(hass, **{CONF_DEVICE_APPROVAL: True, CONF_DEVICE_SSH: "root@px5.lan:8022"})
    result = await _flow(hass, entry).async_step_init()
    assert result["type"] is FlowResultType.FORM
    assert FIELD_APPROVE_ON_DEVICE in {str(k) for k in result["data_schema"].schema}
    assert result["description_placeholders"]["device"] == "px5"
    default = next(k for k in result["data_schema"].schema if k == FIELD_APPROVE_ON_DEVICE)
    assert default.default() is True


async def test_start_form_has_no_device_field_when_not_configured(hass):
    entry = _entry(hass)
    result = await _flow(hass, entry).async_step_init()
    assert not result["data_schema"].schema


async def test_device_approval_finishes_by_itself(hass):
    entry = _entry(hass, **{CONF_DEVICE_APPROVAL: True, CONF_DEVICE_SSH: "root@px5.lan"})
    coordinator = FakeCoordinator()
    flow = _flow(hass, entry, coordinator)

    result = await flow.async_step_start({FIELD_APPROVE_ON_DEVICE: True})
    assert coordinator.starts == [("repair", True)]
    assert result["type"] is FlowResultType.SHOW_PROGRESS
    assert result["progress_action"] == "device_approval"
    assert result["description_placeholders"]["device"] == "px5"

    result = await _drive_progress(flow, result)
    assert result["type"] is FlowResultType.SHOW_PROGRESS_DONE
    assert result["step_id"] == "device_done"
    result = await flow.async_step_device_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_device_failure_shows_log_and_allows_retry(hass):
    entry = _entry(hass, **{CONF_DEVICE_APPROVAL: True, CONF_DEVICE_SSH: "root@px5.lan"})
    coordinator = FakeCoordinator(
        device_error=DeviceApprovalError("exit 1: no app", "line1\nline2"),
        login_delay=30,
    )
    flow = _flow(hass, entry, coordinator)

    result = await flow.async_step_start({FIELD_APPROVE_ON_DEVICE: True})
    result = await _drive_progress(flow, result)
    assert result["type"] is FlowResultType.SHOW_PROGRESS_DONE
    result = await flow.async_step_device_done()
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "code"
    assert result["errors"] == {"base": "device_failed"}
    assert "line2" in result["description_placeholders"]["device_log"]
    assert "no app" in result["description_placeholders"]["device_error"]

    # Manual approval not seen yet.
    result = await flow.async_step_code({})
    assert result["errors"] == {"base": "not_approved_yet"}

    # Retry on the device: the pending login is cancelled and a new one started.
    coordinator.device_error = None
    coordinator.login_delay = 0.01
    result = await flow.async_step_code({FIELD_RESTART_LOGIN: True, FIELD_APPROVE_ON_DEVICE: True})
    assert len(coordinator.starts) == 2
    result = await _drive_progress(flow, result)
    result = await flow.async_step_device_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_manual_submit_after_device_failure(hass):
    entry = _entry(hass, **{CONF_DEVICE_APPROVAL: True, CONF_DEVICE_SSH: "root@px5.lan"})
    coordinator = FakeCoordinator(device_error=DeviceApprovalError("boom"), login_delay=0.2)
    flow = _flow(hass, entry, coordinator)
    result = await flow.async_step_start({FIELD_APPROVE_ON_DEVICE: True})
    result = await _drive_progress(flow, result)
    result = await flow.async_step_device_done()
    assert result["errors"] == {"base": "device_failed"}

    await coordinator.login_task  # the user approved in the app
    result = await flow.async_step_code({})
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_login_failed_after_device_success(hass):
    entry = _entry(hass, **{CONF_DEVICE_APPROVAL: True, CONF_DEVICE_SSH: "root@px5.lan"})
    coordinator = FakeCoordinator(login_result="timeout")
    flow = _flow(hass, entry, coordinator)
    result = await flow.async_step_start({FIELD_APPROVE_ON_DEVICE: True})
    result = await _drive_progress(flow, result)
    result = await flow.async_step_device_done()
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "invalid_auth"}


async def test_login_already_pending(hass):
    entry = _entry(hass, **{CONF_DEVICE_APPROVAL: True, CONF_DEVICE_SSH: "root@px5.lan"})
    coordinator = FakeCoordinator(login_delay=30)
    flow = _flow(hass, entry, coordinator)
    await coordinator.async_start_login("auto")
    coordinator.start_error = HomeAssistantError("pending")
    result = await flow.async_step_start({FIELD_APPROVE_ON_DEVICE: True})
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "login_pending"}
    await coordinator.async_cancel_login()


async def test_unticked_keeps_manual_flow(hass):
    entry = _entry(hass, **{CONF_DEVICE_APPROVAL: True, CONF_DEVICE_SSH: "root@px5.lan"})
    coordinator = FakeCoordinator()
    flow = _flow(hass, entry, coordinator)
    client = MagicMock()
    client.start_login.return_value = 120
    client.verify_login.return_value = True
    with (
        patch(
            "custom_components.traderepublic.repairs.TradeRepublicApiClient", return_value=client
        ),
        patch.object(hass.config_entries, "async_reload", AsyncMock()) as reload,
    ):
        result = await flow.async_step_start({FIELD_APPROVE_ON_DEVICE: False})
        assert result["type"] is FlowResultType.FORM
        assert result["step_id"] == "code"
        assert coordinator.starts == []
        result = await flow.async_step_code({})
        assert result["type"] is FlowResultType.CREATE_ENTRY
        reload.assert_awaited_once()


@pytest.mark.parametrize(
    ("options", "expected"),
    [
        ({CONF_DEVICE_SSH: "root@px5.lan:8022"}, "px5"),
        ({CONF_DEVICE_SSH: "px5.lan"}, "px5"),
        ({CONF_DEVICE_SSH: "root@192.168.1.5"}, "192.168.1.5"),
        ({}, DEVICE_NAME_FALLBACK),
    ],
)
async def test_device_name_from_ssh(hass, options, expected):
    assert device_name(hass, options) == expected


async def test_device_name_from_ssh_host_entry(hass):
    host = MockConfigEntry(domain="ssh_host", title="Pixel Tablet")
    host.add_to_hass(hass)
    options = {CONF_DEVICE_SSH_HOST: host.entry_id, CONF_DEVICE_SSH: "root@px5.lan"}
    assert device_name(hass, options) == "Pixel Tablet"
    # A vanished host entry falls back to the ssh spec.
    assert device_name(hass, {CONF_DEVICE_SSH_HOST: "gone", CONF_DEVICE_SSH: "x@px5.lan"}) == "px5"
