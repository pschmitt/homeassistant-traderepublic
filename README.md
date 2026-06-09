# Home Assistant Trade Republic

Custom Home Assistant integration that exposes a Trade Republic portfolio using
[pytr](https://github.com/pytr-org/pytr).

Licensed under GPL-3.0-or-later.

The integration reads pytr credentials from a local credentials file and stores
web-session cookies through pytr. When Trade Republic requires 2FA again, Home
Assistant raises a repair issue. The repair flow can start a new web login,
request SMS, and submit the verification code.

## Entities

- Total value
- Portfolio value
- Cash
- Invested cost
- Gain/loss
- Gain/loss percent
- One monetary sensor per portfolio position

## Credentials

The credentials file must contain the Trade Republic phone number and PIN on
separate lines:

```text
+49123456789
1234
```

On Home Assistant OS, store it outside Git-tracked config, for example
`/config/.pytr/credentials`, with mode `0600`.
