"""Crash-safe atomic file writes and cross-process locks (delegates to ``mcp-account-kit``)."""

from __future__ import annotations

from mcp_account_kit.fsio import (
    BINARY,
    NOFOLLOW,
    atomic_write_bytes,
    atomic_write_json,
    file_key,
    locked,
    read_private,
)

__all__ = [
    "BINARY",
    "NOFOLLOW",
    "atomic_write_bytes",
    "atomic_write_json",
    "file_key",
    "locked",
    "read_private",
]
