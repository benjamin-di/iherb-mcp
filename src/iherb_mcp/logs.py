"""JSON-lines stderr logging and per-tool call middleware (delegates to ``mcp-account-kit``)."""

from __future__ import annotations

import logging
from typing import Any

from mcp_account_kit.logs import (
    JsonFormatter as _BaseJsonFormatter,
)
from mcp_account_kit.logs import (
    SafeParser as _BaseSafeParser,
)
from mcp_account_kit.logs import (
    ToolCallLog as _BaseToolCallLog,
)
from mcp_account_kit.logs import (
    diagnostic as _diagnostic,
)
from mcp_account_kit.logs import (
    person_tag,
)
from mcp_account_kit.logs import (
    setup as _setup,
)

from .build_identity import log_context

log = logging.getLogger("iherb.tools")


class JsonFormatter(_BaseJsonFormatter):
    def __init__(self) -> None:
        super().__init__(context_fn=log_context)


def setup(*, default_level: str = "INFO") -> None:
    _setup(context_fn=log_context, default_level=default_level)


def diagnostic(message: str) -> None:
    _diagnostic("iherb.cli", message, context_fn=log_context)


class SafeParser(_BaseSafeParser):
    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, component="iherb.cli", context_fn=log_context, **kwargs)


class ToolCallLog(_BaseToolCallLog):
    def __init__(self) -> None:
        super().__init__(logger_name="iherb.tools")


__all__ = ["JsonFormatter", "SafeParser", "ToolCallLog", "diagnostic", "log", "person_tag", "setup"]
