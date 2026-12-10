"""PINs from rbw and approval of a pending web login on an Android device.

The Trade Republic PIN (and the device's lock-screen PIN) are read from the
rbw integration when they are needed and never stored. Approval runs a
command on the device over SSH; the device side drives the Trade Republic app
(see README, "Automatic login"). The PINs go to that command on stdin, so
they appear in no command line, event, log or trace.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError

from .const import (
    CONF_DEVICE_APPROVAL,
    CONF_DEVICE_SSH,
    CONF_DEVICE_SSH_KEY,
    CONF_RBW_DEVICE_PIN_FIELD,
    CONF_RBW_DEVICE_PIN_ITEM,
    CONF_RBW_ENTRY_ID,
    CONF_RBW_PIN_ITEM,
    DEFAULT_DEVICE_SSH_KEY,
    DEFAULT_RBW_FIELD,
    DEVICE_APPROVAL_LOG_LINES,
    DEVICE_APPROVAL_TIMEOUT,
)

_LOGGER = logging.getLogger(__name__)


class DeviceApprovalError(HomeAssistantError):
    """The device could not approve the login."""

    def __init__(self, message: str, output: str = "") -> None:
        super().__init__(message)
        # The device script's log (never the PINs), for the repair issue.
        self.output = output


def rbw_pin_configured(options: Mapping[str, Any]) -> bool:
    return bool(options.get(CONF_RBW_ENTRY_ID) and options.get(CONF_RBW_PIN_ITEM))


def device_approval_enabled(options: Mapping[str, Any]) -> bool:
    return bool(options.get(CONF_DEVICE_APPROVAL) and options.get(CONF_DEVICE_SSH))


async def async_rbw_field(
    hass: HomeAssistant, options: Mapping[str, Any], item_key: str, field_key: str
) -> str:
    """Read one field from rbw. Called directly (not in a task): rbw
    identifies this integration from the call stack."""
    try:
        from custom_components.rbw import async_get_field
    except ImportError as err:
        raise HomeAssistantError("The rbw integration is not installed") from err
    result = await async_get_field(
        hass,
        options[CONF_RBW_ENTRY_ID],
        options[item_key],
        options.get(field_key) or DEFAULT_RBW_FIELD,
    )
    value = result.get("value") if isinstance(result, dict) else None
    if not isinstance(value, str) or not value:
        raise HomeAssistantError(f"rbw returned no value for {item_key}")
    return value.strip()


def _ssh_target(spec: str) -> tuple[str, str]:
    """Split ``user@host[:port]`` into the destination and the port."""
    destination, _, port = spec.strip().rpartition(":")
    if not destination or not port.isdigit():
        return spec.strip(), "22"
    return destination, port


async def async_approve_on_device(
    hass: HomeAssistant, options: Mapping[str, Any], tr_pin: str
) -> None:
    """Run the device's approval command with the PINs on stdin."""
    device_pin = ""
    if options.get(CONF_RBW_DEVICE_PIN_ITEM):
        device_pin = await async_rbw_field(
            hass, options, CONF_RBW_DEVICE_PIN_ITEM, CONF_RBW_DEVICE_PIN_FIELD
        )

    destination, port = _ssh_target(options[CONF_DEVICE_SSH])
    key = options.get(CONF_DEVICE_SSH_KEY) or DEFAULT_DEVICE_SSH_KEY
    known_hosts = Path(key).parent / "known_hosts"
    # The device's sshd forces its approval command; the one named here is a
    # fallback for a key without a forced command.
    try:
        proc = await asyncio.create_subprocess_exec(
            "ssh",
            "-i",
            key,
            "-p",
            port,
            "-o",
            "BatchMode=yes",
            "-o",
            "IdentitiesOnly=yes",
            "-o",
            "ConnectTimeout=15",
            # A tablet in Wi-Fi power save misses the first ARP requests,
            # and ssh fails at once with "Host is unreachable": retry.
            "-o",
            "ConnectionAttempts=6",
            "-o",
            "StrictHostKeyChecking=accept-new",
            "-o",
            f"UserKnownHostsFile={known_hosts}",
            destination,
            "tr-approve",
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )
    except OSError as err:
        raise DeviceApprovalError(f"Could not run ssh: {err}") from err
    try:
        output, _ = await asyncio.wait_for(
            proc.communicate(f"{tr_pin}\n{device_pin}\n".encode()),
            DEVICE_APPROVAL_TIMEOUT,
        )
    except TimeoutError as err:
        proc.kill()
        await proc.wait()
        raise DeviceApprovalError("The device did not finish the approval in time") from err

    # The device side never prints the PINs; its messages help debugging.
    lines = output.decode(errors="replace").strip().splitlines()
    for line in lines:
        _LOGGER.debug("device approval: %s", line)
    if proc.returncode != 0:
        raise DeviceApprovalError(
            f"Device approval failed (exit {proc.returncode}): "
            f"{lines[-1] if lines else 'no output'}",
            "\n".join(lines[-DEVICE_APPROVAL_LOG_LINES:]),
        )
