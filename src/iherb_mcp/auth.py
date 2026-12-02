"""Bearer authentication for streamable HTTP transport (delegates to ``mcp-account-kit``)."""

from __future__ import annotations

from mcp_account_kit.auth import (
    BEARER_CLIENT,
    AuthConfigError,
    bearer_tokens,
    require_bearer,
    static_verifier,
)

MIN_BEARER_LENGTH = 32

__all__ = [
    "BEARER_CLIENT",
    "MIN_BEARER_LENGTH",
    "AuthConfigError",
    "bearer_tokens",
    "require_bearer",
    "static_verifier",
]
