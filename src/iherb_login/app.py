"""Hosted sign-in service built on ``mcp-account-kit`` + ``signin-window``."""

from __future__ import annotations

import logging
from typing import Any

from mcp_account_kit.login import (
    CHROME_POLICY_DIR,
    LoginServiceConfig,
    PolicyMissing,
    chrome_policy_installed,
    serve_login_app,
)
from signin_window.service import Window

from iherb_mcp.config import Settings
from iherb_mcp.logs import diagnostic, setup

from .window import sign_in

log = logging.getLogger("iherb-login")


def policy_installed() -> bool:
    """True when Google Chrome's managed policy directory carries the lock-down policy."""
    return chrome_policy_installed((CHROME_POLICY_DIR,))


async def _sign_in_with_base_url(**kwargs: Any) -> dict[str, Any]:
    return await sign_in(base_url=Settings.from_env().base_url, **kwargs)


def _config() -> LoginServiceConfig:
    return LoginServiceConfig(
        service_name="iherb",
        env_prefix="IHERB",
        sign_in_fn=_sign_in_with_base_url,
        policy_dirs=(CHROME_POLICY_DIR,),
    )


async def run_browser(window: Window) -> dict[str, Any]:
    """Open iHerb in a throwaway, locked-down browser on the window's virtual display."""
    if not policy_installed():
        log.error("no sign-in window: the managed Google Chrome policy is not installed")
        raise PolicyMissing()
    cfg = _config()
    return await cfg.sign_in_fn(
        profile=window.temp_profile(f"{cfg.service_name}-login-"),
        layout=window.layout,
        env=window.env(),
        channel=cfg.channel,
        extra_args=cfg.extra_args,
        on_page=window.waiting,
        on_saving=window.saving,
        locked=True,
    )


def serve() -> None:
    serve_login_app(_config(), diagnostic_fn=diagnostic)


def main() -> None:
    serve_login_app(_config(), log_setup_fn=setup, diagnostic_fn=diagnostic)


__all__ = ["CHROME_POLICY_DIR", "PolicyMissing", "main", "policy_installed", "run_browser", "serve"]
