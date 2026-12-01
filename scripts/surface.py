"""Snapshot the public ``iherb-mcp`` CLI, MCP tool/resource, and web surface (schema 1).

Uses the actual public parser builder and FastMCP server declarations, never configured
secrets or live network calls. Check mode never rewrites files.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import tempfile
from pathlib import Path

from fastmcp import Client

from iherb_mcp.cli import build_parser
from iherb_mcp.config import Settings
from iherb_mcp.server import INSTRUCTIONS, build_accounts, build_mcp

ROOT = Path(__file__).resolve().parents[1]
SURFACE_PATH = ROOT / "surface.json"
SECTIONS = (
    "tools",
    "prompts",
    "resources",
    "resource_templates",
    "instructions",
    "cli",
    "environment",
    "configuration",
    "profiles",
    "web",
)


def _normalize_default(action: argparse.Action) -> object:
    value = action.default
    if isinstance(value, Path):
        return value.as_posix()
    return value


def parser_surface(command: argparse.ArgumentParser, name: str) -> list[dict]:
    properties: dict[str, dict] = {}
    required: list[str] = []
    children: list[dict] = []
    position = 0
    selection_required = False
    for action in command._actions:
        if isinstance(action, argparse._SubParsersAction):
            selection_required = bool(action.required)
            for child_name, child in action.choices.items():
                children.extend(parser_surface(child, f"{name} {child_name}"))
            continue
        key = action.option_strings[0] if action.option_strings else action.dest
        kind = {int: "integer", float: "number", bool: "boolean"}.get(action.type, "string")
        if isinstance(action, (argparse._StoreTrueAction, argparse._StoreFalseAction)):
            kind = "boolean"
        item: dict[str, object] = {
            "type": kind,
            "nargs": action.nargs,
            "action": type(action).__name__,
            "aliases": list(action.option_strings),
        }
        if action.default != argparse.SUPPRESS:
            item["default"] = _normalize_default(action)
        if action.help is not None:
            item["description"] = action.help
        if action.choices is not None:
            item["enum"] = list(action.choices)
        if not action.option_strings:
            item["position"] = position
            position += 1
        properties[key] = item
        if action.required or (not action.option_strings and action.nargs not in ("?", "*")):
            required.append(key)
    return [
        {
            "name": name,
            "schema": {
                "type": "object",
                "properties": properties,
                "required": sorted(required),
            },
            "subcommand_required": selection_required,
        },
        *children,
    ]


def _extract_mcp() -> tuple[list[dict], list[dict]]:
    async def _list() -> tuple[list[dict], list[dict]]:
        with tempfile.TemporaryDirectory() as tmp:
            settings = Settings(state_dir=Path(tmp), country="HK", currency="HKD")
            accounts = build_accounts(settings)
            mcp = build_mcp(settings, accounts=accounts)
            async with Client(mcp) as client:
                raw_tools = [
                    t.model_dump(mode="json", by_alias=True, exclude_none=True) for t in await client.list_tools()
                ]
                raw_resources = [
                    r.model_dump(mode="json", by_alias=True, exclude_none=True) for r in await client.list_resources()
                ]
        tools = sorted(
            [{k: v for k, v in entry.items() if k != "_meta"} for entry in raw_tools],
            key=lambda item: item["name"],
        )
        resources = sorted(
            [
                {
                    "name": str(entry["uri"]),
                    "mimeType": entry.get("mimeType"),
                    "ui": (entry.get("_meta") or {}).get("ui"),
                }
                for entry in raw_resources
            ],
            key=lambda item: item["name"],
        )
        return tools, resources

    return asyncio.run(_list())


def _extract_web() -> list[dict]:
    return [
        {"name": "GET /", "kind": "connections_home"},
        {"name": "GET /health", "kind": "health"},
        {"name": "POST /mcp", "kind": "streamable_http_mcp"},
        {"name": "POST /connections/start", "kind": "connections_action"},
        {"name": "POST /connections/disconnect", "kind": "connections_action"},
        {"name": "GET /connect/{id}", "kind": "signin_window_relay"},
    ]


def extract() -> dict:
    tools, resources = _extract_mcp()
    cli = parser_surface(build_parser(), "iherb-mcp")
    web = _extract_web()
    instructions = [{"name": "server_instructions", "text": INSTRUCTIONS}]
    data: dict[str, object] = {
        "schema": 1,
        "coverage": {
            "tools": "complete",
            "prompts": "not-applicable",
            "resources": "complete",
            "resource_templates": "not-applicable",
            "instructions": "complete",
            "cli": "complete",
            "environment": "unsupported",
            "configuration": "unsupported",
            "profiles": "not-applicable",
            "web": "complete",
        },
        "tools": tools,
        "prompts": [],
        "resources": resources,
        "resource_templates": [],
        "instructions": instructions,
        "cli": cli,
        "environment": [],
        "configuration": [],
        "profiles": [],
        "web": web,
    }
    return data


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    mode = args[0] if args else "check"
    live = extract()
    rendered = json.dumps(live, indent=2, sort_keys=True) + "\n"
    if mode == "update":
        SURFACE_PATH.write_text(rendered, encoding="utf-8")
        print(f"Updated {SURFACE_PATH}")
        return 0
    if not SURFACE_PATH.exists():
        print(f"Missing {SURFACE_PATH}; run `uv run python scripts/surface.py update`", file=sys.stderr)
        return 1
    committed = json.loads(SURFACE_PATH.read_text(encoding="utf-8"))
    if committed != live:
        print("surface.json drifted; run `uv run python scripts/surface.py update`", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
