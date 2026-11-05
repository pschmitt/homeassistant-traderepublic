# Home Assistant Trade Republic

[![Open this integration in Home Assistant Marketplace](https://my.home-assistant.io/badges/marketplace_repository.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=pschmitt&repository=homeassistant-traderepublic&category=integration)

Custom Home Assistant integration that exposes a Trade Republic portfolio using
[pytr](https://github.com/pytr-org/pytr).

Licensed under GPL-3.0-or-later.

The Trade Republic name, logo, and brand assets are the property of
[Trade Republic Bank GmbH](https://traderepublic.com) and are **not** covered
by this repository's GPL license. They are included solely to identify the
integration within Home Assistant.

Includes a vendored, patched subset of pytr 0.4.9 and its vendored awswaf
helper, both originally MIT licensed. The original license headers are kept in
the vendored source files.

The integration stores the Trade Republic phone number and PIN in the Home
Assistant config entry and stores reusable pytr web-session cookies under
`/config/.pytr` by default. When Trade Republic requires 2FA again, Home
Assistant raises a repair issue. The repair flow can start a new web login,
request SMS, and submit the verification code.

## Installation

Use the badge above to add this repository as a custom integration in Home
Assistant Marketplace (Home Assistant 2026.11 or later), then install Trade
Republic. On older versions, add it as a custom repository under **HACS →
Integrations → ⋮ → Custom repositories** with category **Integration**.
Restart Home Assistant, then add **Trade Republic** from **Settings → Devices &
services → Add integration**.

## Entities

- Total value
- Portfolio value
- Cash
- Invested cost
- Gain/loss
- Gain/loss percent
- One monetary sensor per portfolio position

## Credentials

Add the integration through the Home Assistant UI and enter the phone number in
international format, plus the app PIN. No pytr credentials file is required.
