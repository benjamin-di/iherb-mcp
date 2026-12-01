"""Hosted sign-in service built on ``signin-window`` (``Windows`` + ``build_app``).

Runs beside ``iherb-mcp`` on the private network behind ``IHERB_LOGIN_TOKEN``. Each slot opens iHerb in a locked-down,
throwaway Chromium profile on its own virtual display (Xvfb + x11vnc + noVNC) until the person completes sign-in, then
hands the captured session back once via ``POST /logins/{id}/result``.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Any

from signin_window.browser import policy_installed as _policy_installed
from signin_window.service import Window, Windows, build_app

from iherb_mcp.config import Settings
from iherb_mcp.logs import diagnostic, setup

from .window import sign_in

log = logging.getLogger("iherb-login")
CHROME_POLICY_DIR = Path("/etc/opt/chrome/policies/managed")


def policy_installed() -> bool:
    """True when Google Chrome's managed policy directory carries the lock-down policy."""
    return _policy_installed(dirs=(CHROME_POLICY_DIR,))


class PolicyMissing(Exception):
    """Managed Chrome policy is not installed (``python -m signin_window.browser install-policy``)."""


async def run_browser(window: Window) -> dict[str, Any]:
    """Open iHerb in a throwaway, locked-down browser on the window's virtual display."""
    if not policy_installed():
        log.error("no sign-in window: the managed Google Chrome policy is not installed")
        raise PolicyMissing()
    base_url = Settings.from_env().base_url
    return await sign_in(
        profile=window.temp_profile("iherb-login-"),
        base_url=base_url,
        layout=window.layout,
        env=window.env(),
        channel="chrome",
        extra_args=("--window-position=0,0", "--enable-unsafe-swiftshader"),
        on_page=window.waiting,
        on_saving=window.saving,
        locked=True,
    )


def main() -> None:
    setup()
    try:
        serve()
    except (ValueError, OSError, OverflowError) as error:
        diagnostic(
            "Check IHERB_LOGIN_SLOTS, IHERB_LOGIN_MINUTES, PORT and browser service configuration "
            f"({type(error).__name__})"
        )
        raise SystemExit(1) from None


def serve() -> None:
    import uvicorn

    token = (os.environ.get("IHERB_LOGIN_TOKEN") or "").strip()
    if len(token) < 32:
        diagnostic("IHERB_LOGIN_TOKEN (at least 32 characters) is required")
        raise SystemExit(1)
    if not policy_installed():
        log.error("the managed Chromium policy is not installed: sign-in windows stay closed")
    windows = Windows(
        run_browser,
        slots=int(os.environ.get("IHERB_LOGIN_SLOTS") or 2),
        minutes=int(os.environ.get("IHERB_LOGIN_MINUTES") or 15),
        xvfb=os.environ.get("IHERB_LOGIN_XVFB") or "Xvfb",
        x11vnc=os.environ.get("IHERB_LOGIN_X11VNC") or "x11vnc",
    )
    novnc = Path(os.environ.get("IHERB_LOGIN_NOVNC") or "/usr/share/novnc")
    app = build_app(windows, token=token, novnc_dir=novnc, direct_view=False)
    uvicorn.run(app, host="0.0.0.0", port=int(os.environ.get("PORT") or 8080), log_level="warning", log_config=None)  # noqa: S104
