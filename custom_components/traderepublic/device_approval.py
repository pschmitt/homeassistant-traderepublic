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

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError

from .const import (
    CONF_DEVICE_APPROVAL,
    CONF_DEVICE_SSH,
    CONF_DEVICE_SSH_HOST,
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


SSH_HOST_ATTEMPTS = 6
DEVICE_NAME_FALLBACK = "the configured device"


class DeviceApprovalError(HomeAssistantError):
    """The device could not approve the login."""

    def __init__(self, message: str, output: str = "") -> None:
        super().__init__(message)
        # The device script's log (never the PINs), for the repair issue.
        self.output = output


def rbw_pin_configured(options: Mapping[str, Any]) -> bool:
    return bool(options.get(CONF_RBW_ENTRY_ID) and options.get(CONF_RBW_PIN_ITEM))


def device_approval_enabled(options: Mapping[str, Any]) -> bool:
    return bool(
        options.get(CONF_DEVICE_APPROVAL)
        and (options.get(CONF_DEVICE_SSH_HOST) or options.get(CONF_DEVICE_SSH))
    )


def device_name(hass: HomeAssistant, options: Mapping[str, Any]) -> str:
    """Return a human name for the approving device.

    The title of the SSH Host entry, else the first label of the host in
    ``device_ssh`` (``user@px5.lan:22`` gives ``px5``), else a generic phrase.
    """
    if entry_id := options.get(CONF_DEVICE_SSH_HOST):
        entry = hass.config_entries.async_get_entry(entry_id)
        if entry is not None and entry.title:
            return entry.title
    if spec := options.get(CONF_DEVICE_SSH):
        destination, _ = _ssh_target(spec)
        host = destination.rpartition("@")[2].strip("[]")
        label = host if host.replace(".", "").isdigit() or ":" in host else host.split(".")[0]
        if label:
            return label
    return DEVICE_NAME_FALLBACK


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

    pins = f"{tr_pin}\n{device_pin}\n"
    if options.get(CONF_DEVICE_SSH_HOST):
        returncode, output = await _async_run_on_ssh_host(hass, options[CONF_DEVICE_SSH_HOST], pins)
        _check_result(returncode, output)
        return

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
            proc.communicate(pins.encode()),
            DEVICE_APPROVAL_TIMEOUT,
        )
    except TimeoutError as err:
        proc.kill()
        await proc.wait()
        raise DeviceApprovalError("The device did not finish the approval in time") from err

    _check_result(proc.returncode, output.decode(errors="replace"))


def _check_result(returncode: int | None, output: str) -> None:
    """Log the device's messages and raise when the approval failed."""
    # The device side never prints the PINs; its messages help debugging.
    lines = output.strip().splitlines()
    for line in lines:
        _LOGGER.debug("device approval: %s", line)
    if returncode != 0:
        raise DeviceApprovalError(
            f"Device approval failed (exit {returncode}): {lines[-1] if lines else 'no output'}",
            "\n".join(lines[-DEVICE_APPROVAL_LOG_LINES:]),
        )


async def _async_run_on_ssh_host(
    hass: HomeAssistant, entry_id: str, pins: str
) -> tuple[int | None, str]:
    """Run the approval command on an SSH Host device (the ssh_host integration).

    Nothing is imported from ssh_host, so this integration also works without it.
    """
    entry = hass.config_entries.async_get_entry(entry_id)
    if entry is None or entry.domain != "ssh_host":
        raise DeviceApprovalError("The selected SSH host no longer exists")
    if entry.state is not ConfigEntryState.LOADED:
        raise DeviceApprovalError(f"SSH host {entry.title} is not loaded")
    host = entry.runtime_data
    # A tablet in Wi-Fi power save misses the first ARP requests: retry while
    # the connection cannot be opened.
    for attempt in range(SSH_HOST_ATTEMPTS):
        try:
            result = await host.async_run("tr-approve", stdin=pins, timeout=DEVICE_APPROVAL_TIMEOUT)
            break
        except HomeAssistantError as err:
            if attempt == SSH_HOST_ATTEMPTS - 1 or host.is_connected:
                raise DeviceApprovalError(f"SSH host {entry.title}: {err}") from err
            await asyncio.sleep(5)
    return result.exit_status, result.stdout + result.stderr
