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
- **Authentication repairs:** Request SMS and submit a verification code when Trade Republic requires a new login.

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

## License

[GPL-3.0-or-later](LICENSE). Trade Republic's name and brand assets belong to
[Trade Republic Bank GmbH](https://traderepublic.com), outside this license.
Vendored patches of [pytr](https://github.com/pytr-org/pytr) 0.4.9 and its
awswaf helper retain their MIT license headers.
