"""The ``iherb-mcp`` CLI.

iherb-mcp               serve over stdio for local MCP clients (Claude Code, Claude Desktop, Cursor, ...)
iherb-mcp serve         serve over streamable HTTP at http://HOST:PORT/mcp (requires MCP_BEARER_TOKEN)
iherb-mcp login         open iHerb in a real browser window so you can sign in; saves the session for the server
iherb-mcp logout        delete the saved session and browser profile
iherb-mcp status        show saved session, region, and today's UTC budget (makes no network calls)
iherb-mcp health        exit 0 when the HTTP server's /health responds 200 (container health checks)
"""

from __future__ import annotations

import asyncio
import json
import shutil
import sys
import urllib.request

from . import __version__
from .config import ConfigError, Settings
from .logs import SafeParser, diagnostic, setup


def main(argv: list[str] | None = None) -> int:
    setup()
    try:
        return command(argv)
    except ConfigError as error:
        diagnostic(str(error))
        return 2
    except (OSError, ValueError, OverflowError) as error:
        diagnostic(f"Check command configuration and local state ({type(error).__name__})")
        return 1


def build_parser() -> SafeParser:
    parser = SafeParser(prog="iherb-mcp", description="MCP server for iHerb product discovery and supplement facts.")
    parser.add_argument("--version", action="version", version=f"iherb-mcp {__version__}")
    commands = parser.add_subparsers(dest="command")

    serve = commands.add_parser("serve", help="serve over streamable HTTP (requires MCP_BEARER_TOKEN)")
    serve.add_argument("--host", default="127.0.0.1", help="address to listen on (default 127.0.0.1)")
    serve.add_argument("--port", type=int, default=8000, help="port to listen on (default 8000)")

    login = commands.add_parser("login", help="sign in to iHerb in a browser window")
    login.add_argument(
        "--browser",
        choices=("chrome", "chromium"),
        default="chrome",
        help="installed Google Chrome (default) or patchright Chromium",
    )
    commands.add_parser("logout", help="delete the saved session and browser profile")
    commands.add_parser("status", help="show saved session, region, and today's UTC budget")

    health = commands.add_parser("health", help="check the HTTP server's /health")
    health.add_argument("--url", default="http://127.0.0.1:8000/health")
    return parser


def command(argv: list[str] | None = None) -> int:
    parser = build_parser()
    options = parser.parse_args(list(sys.argv[1:] if argv is None else argv))

    if options.command == "health":
        return _health(options.url)

    try:
        settings = Settings.from_env()
    except ConfigError as exc:
        diagnostic(f"iherb-mcp: {exc}")
        return 2

    if options.command == "login":
        return _login(settings, options.browser)
    if options.command == "logout":
        return _logout(settings)
    if options.command == "status":
        return _status(settings)

    from .auth import AuthConfigError
    from .server import serve_http, serve_stdio

    try:
        if options.command == "serve":
            serve_http(settings, host=options.host, port=options.port)
        else:
            serve_stdio(settings)
    except AuthConfigError as exc:
        diagnostic(f"iherb-mcp: {exc}")
        return 1
    return 0


def _health(url: str) -> int:
    try:
        with urllib.request.urlopen(url, timeout=5) as response:  # noqa: S310 - operator-supplied local health URL
            return 0 if response.status == 200 else 1
    except OSError:
        return 1


def _login(settings: Settings, browser: str) -> int:
    try:
        from iherb_login.window import WindowClosed, sign_in
    except ImportError:
        diagnostic(
            'iherb-mcp: signing in needs the login extra: run `uvx --from "iherb-mcp[login]" iherb-mcp login` '
            "(or in a checkout: `uv run --extra login iherb-mcp login`)."
        )
        return 2
    from .session import LocalSession, SessionError

    profile = settings.state_dir / "browser"
    profile.mkdir(parents=True, exist_ok=True, mode=0o700)
    print(f"Opening {settings.base_url} in a browser window. Complete sign-in yourself; close the window when done.")
    try:
        result = asyncio.run(
            sign_in(
                profile=str(profile),
                base_url=settings.base_url,
                channel="chrome" if browser == "chrome" else None,
            )
        )
    except WindowClosed:
        diagnostic("iherb-mcp: the browser window was closed before a session was captured.")
        return 1
    except Exception as exc:
        diagnostic(f"iherb-mcp: the browser could not start ({type(exc).__name__}).")
        return 1
    try:
        gen = LocalSession(settings.session_path, session_key=settings.session_key).write(
            user_agent=result["user_agent"],
            cookies=result["cookies"],
        )
    except SessionError:
        diagnostic("iherb-mcp: no usable iHerb cookies were captured; try again.")
        return 1
    print(f"Saved iHerb session to {settings.session_path} (generation {gen}).")
    return 0


def _logout(settings: Settings) -> int:
    from .session import LocalSession

    removed = LocalSession(settings.session_path, session_key=settings.session_key).clear()
    profile = settings.state_dir / "browser"
    if profile.exists():
        shutil.rmtree(profile)
        removed = True
    print("Signed out: saved session and browser profile deleted." if removed else "Nothing was saved.")
    return 0


def _status(settings: Settings) -> int:
    from .server import build_accounts

    out = build_accounts(settings).default.status(check=False)
    out["state_dir"] = str(settings.state_dir)
    print(json.dumps(out, indent=2, ensure_ascii=False))
    return 0
