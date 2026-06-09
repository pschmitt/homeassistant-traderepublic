"""Exceptions for the Trade Republic integration."""

from __future__ import annotations


class TradeRepublicIntegrationError(Exception):
    """Base error for the Trade Republic integration."""


class TradeRepublicAuthError(TradeRepublicIntegrationError):
    """Raised when credentials or a verification code are invalid."""


class TradeRepublicConnectionError(TradeRepublicIntegrationError):
    """Raised when Trade Republic cannot be reached."""


class TradeRepublicLoginRequired(TradeRepublicIntegrationError):
    """Raised when a web login with 2FA is required."""
