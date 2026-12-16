<p align="center">
  <img src="logo.png" width="128" alt="Trade Republic integration logo">
</p>

<p align="center">
  <a href="https://my.home-assistant.io/redirect/marketplace_repository/?owner=pschmitt&amp;repository=homeassistant-traderepublic&amp;category=integration"><img src="https://my.home-assistant.io/badges/marketplace_repository.svg" alt="Open this integration in Home Assistant Marketplace"></a>
</p>

<h1 align="center">Trade Republic for Home Assistant</h1>

<p align="center">Show portfolio value, cash and position balances from Trade Republic using pytr.</p>

## Features

- **Portfolio totals:** Expose total value, invested cost, gain/loss and percentage as sensors.
- **Positions:** Create one monetary sensor for each portfolio position.
- **Authentication repairs:** Start a web login and approve its push notification in the Trade Republic app, or let a configured device approve it, when the session has expired or is about to.
- **Automatic login:** Optionally start that login on its own and fire events, so an automation can approve it on a device you control.

## Install

Use the Marketplace badge above on Home Assistant 2026.11 or later to add this
repository as a custom integration. On older versions, add it as a HACS
custom repository of type **Integration**. Install and restart Home Assistant.
The badge does not imply a public catalog listing.

## Quick start

1. Add **Trade Republic** under **Settings → Devices & services → Add integration**.
2. Enter your phone number in international format and your app PIN. No pytr
   credentials file is required.
3. Complete any verification request in Home Assistant's repair flow and
   inspect the total, cash and position sensors.

Home Assistant stores the phone number and PIN in its config entry. Reusable
pytr web-session cookies are stored under `/config/.pytr` by default. Protect
Home Assistant backups and that directory.

## Automatic login

Enable **Start web logins automatically** in the integration options, or call
`traderepublic.start_login`. The integration then fires:

- `traderepublic_login_pending` (`config_entry_id`, `account_name`, `reason`,
  `countdown`, `expires_at`) once Trade Republic has sent the push
  notification;
- `traderepublic_login_finished` (`result`: `approved`, `failed` or
  `timeout`) when the login ends. An approved login reloads the entry.

Approve only while a `traderepublic_login_pending` login is open: approving
every push notification would let anyone who knows your phone number and PIN
log in.

### PINs from rbw

With the [rbw integration](https://github.com/pschmitt/rbw) installed, choose
it and the vault item holding the Trade Republic PIN in the options (or when
reconfiguring). The PIN is then read from rbw for every login and the one
saved with the entry is only the fallback. rbw asks, through a repair, to
allow this integration to read the item.

### Approval on an Android device

**Approve on a device** (off by default) has an Android device with the
Trade Republic app approve the logins this integration starts. While a login
is pending, Home Assistant runs a command on the device over SSH
(`user@host:port`, key at `/config/.ssh/id_ed25519` by default) and writes
the Trade Republic PIN and, optionally, the device's lock-screen PIN (both
read from rbw) to its stdin. The command unlocks the device, taps the login's
push notification (or opens the app), taps **Approve** on the "New web login
attempt" sheet and enters the PIN on the app's keypad. Its output is logged at
debug level. `traderepublic_device_approval` (`result`: `submitted` or
`failed`, `message`) reports what the device did; whether Trade Republic
accepted it is `traderepublic_login_finished`. A failed approval also raises a
repair with the device's log of the attempt, which the next approval clears.

The repair for an expired or expiring session uses the device too. With the
option on, the repair form offers **Approve on <device>** (ticked by default;
the name is the SSH Host's title, else the host of the SSH target). Submitting
starts the login through the same path as automatic logins (events, approval
poll and reload included), shows progress while the device works and closes
itself once Trade Republic confirms the login. If the device fails, the form
shows its log; approve in the app yourself and click **Submit**, or enable
**Start new web login** to retry on the device. Unticked, the repair works as
before: approve in the app, then click **Submit**.

Failed automatic logins back off: each one doubles the wait before the next
(15 minutes up to 6 hours), and after three in a row a repair asks you to look.
The next approved login resets both.

The command is not part of this integration. Restrict the key to it in the
device's `authorized_keys`:

```text
command="/path/to/tr-approve-login",restrict ssh-ed25519 AAAA...
```

A reference implementation (root, `input` and `uiautomator`) is
[`tr-approve-login.sh`](https://github.com/pschmitt/nixos-config/blob/main/hosts/mp4/scripts/tr-approve-login.sh).
The app needs permission to post notifications, or it does not learn of a
login while it is closed.

## Nix

The flake packages the integration for NixOS. Add it to
`services.home-assistant.customComponents`:

```nix
{
  inputs.traderepublic.url = "github:pschmitt/homeassistant-traderepublic";

  # in a NixOS module
  services.home-assistant.customComponents = [
    inputs.traderepublic.packages.${pkgs.stdenv.hostPlatform.system}.traderepublic
  ];
}
```

Or apply `inputs.traderepublic.overlays.default` and use
`pkgs.home-assistant-custom-components.traderepublic`.

## License

[GPL-3.0-or-later](LICENSE). Trade Republic's name and brand assets belong to
[Trade Republic Bank GmbH](https://traderepublic.com), outside this license.
Vendored patches of [pytr](https://github.com/pytr-org/pytr) 0.4.9 and its
awswaf helper retain their MIT license headers.
