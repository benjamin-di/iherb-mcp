"""Installed application artifact identity (delegates to ``mcp-account-kit``)."""

from __future__ import annotations

from pathlib import Path

from mcp_account_kit.build_identity import (
    BuildIdentity,
    load_build_identity,
)
from mcp_account_kit.build_identity import (
    log_context as _log_context,
)

from . import __version__


def load(path: Path | None = None) -> BuildIdentity:
    return load_build_identity("iherb-mcp", __version__, __file__, path=path)


BUILD = load()


def log_context() -> dict[str, str]:
    return _log_context(BUILD)


__all__ = ["BUILD", "BuildIdentity", "load", "log_context"]
