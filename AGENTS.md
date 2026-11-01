# Agent instructions

## Project

This Home Assistant integration exposes a Trade Republic portfolio, cash, positions, and gain/loss data using `pytr`.

## Working in this repository

- Read `README.md` before changing login, session recovery, or portfolio updates; it documents the reauthentication flow and stored account state.
- Treat account and portfolio data as sensitive. Keep credentials, session cookies, and personal financial data out of source, logs, and fixtures.
- Before changing CI, check [pschmitt/ci-workflows](https://github.com/pschmitt/ci-workflows) for reusable components and preserve this repository's existing checks.

## Validation

- Run `uvx ruff check .` and `uvx ruff format --check .` for Python changes.
- CI runs Hassfest and the shared Ruff checks; it currently has no test job.
