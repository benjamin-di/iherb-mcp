"""JSON-lines stderr logging and per-tool call middleware.

Stdout is reserved for MCP stdio transport. Logs carry tool name, outcome, duration, and hashed person id — never
tool arguments, cookies, tokens, or provider response bodies.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import os
import sys
import time
from datetime import UTC, datetime
from typing import Any

from fastmcp.exceptions import ToolError
from fastmcp.server.middleware import Middleware

from .build_identity import log_context

log = logging.getLogger("iherb.tools")


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "ts": datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "component": record.name,
            "msg": record.getMessage(),
            **log_context(),
        }
        if record.exc_info:
            payload["exc"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False)


def person_tag(person_id: str) -> str:
    return hashlib.sha256(person_id.encode("utf-8")).hexdigest()[:12]


def setup(*, default_level: str = "INFO") -> None:
    level = os.environ.get("LOG_LEVEL", default_level).strip().upper()
    if level not in {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}:
        level = default_level
    root = logging.getLogger()
    if not root.handlers:
        handler = logging.StreamHandler(sys.stderr)
        handler.setFormatter(JsonFormatter())
        root.addHandler(handler)
    else:
        for h in root.handlers:
            h.setFormatter(JsonFormatter())
    root.setLevel(level)
    for quiet in ("uvicorn.access", "httpx", "httpcore"):
        logging.getLogger(quiet).setLevel(logging.WARNING)


def diagnostic(message: str) -> None:
    record = logging.LogRecord("iherb.cli", logging.ERROR, "", 0, message, (), None)
    print(JsonFormatter().format(record), file=sys.stderr)


class SafeParser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        diagnostic("Invalid command arguments; run --help for usage")
        raise SystemExit(2)


class ToolCallLog(Middleware):
    async def on_call_tool(self, context: Any, call_next: Any) -> Any:
        tool = getattr(context.message, "name", "?")
        started = time.monotonic()
        try:
            result = await call_next(context)
        except ToolError as exc:
            ms = int((time.monotonic() - started) * 1000)
            if exc.__cause__ is not None:
                log.exception("%s crashed after %d ms", tool, ms)
            else:
                log.warning("%s error %d ms", tool, ms)
            raise
        except Exception:
            ms = int((time.monotonic() - started) * 1000)
            log.exception("%s crashed after %d ms", tool, ms)
            raise
        ms = int((time.monotonic() - started) * 1000)
        failed = bool(getattr(result, "is_error", False))
        log.log(logging.WARNING if failed else logging.INFO, "%s %s %d ms", tool, "error" if failed else "ok", ms)
        return result
