"""Human-only iHerb browser sign-in window, hardened with ``signin-window``.

Used both by the hosted login service (``iherb_login.app``, shown through noVNC via ``signin-window``) and by
``iherb-mcp login`` on a local machine. Nothing here clicks, types, or fills any input (pinned statically by
``tests/test_login_safety.py``). Only ``iherb.com`` document hosts may be navigated at top level.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable, Mapping
from typing import Any
from urllib.parse import urlsplit

from signin_window.browser import LAUNCH_ARGS, browser_environment, harden
from signin_window.hosts import top_level

log = logging.getLogger(__name__)

ORIGIN = "https://www.iherb.com"
DOCUMENT_HOSTS = ("iherb.com",)
LAYOUTS: dict[str, dict[str, Any]] = {
    "desktop": {"size": (1280, 860), "user_agent": None},
    "phone": {"size": (500, 900), "user_agent": None},
}
WATCH_EVERY = 1.5


class WindowClosed(Exception):
    """The browser window was closed before a session was saved."""


def allowed_document(url: str) -> bool:
    if url.startswith(("about:", "data:", "blob:")):
        return True
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    return parts.scheme == "https" and any(host == h or host.endswith("." + h) for h in DOCUMENT_HOSTS)


def session_cookies(cookies: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for c in cookies:
        domain = str(c.get("domain", "")).lower()
        if not (domain.lstrip(".") == "iherb.com" or domain.endswith(".iherb.com")):
            continue
        expires = c.get("expires")
        out.append(
            {
                "name": c["name"],
                "value": c["value"],
                "domain": domain,
                "path": c.get("path") or "/",
                "secure": bool(c.get("secure", True)),
                "expires": int(expires) if isinstance(expires, int | float) and expires > 0 else None,
            }
        )
    return out


async def sign_in(
    *,
    profile: str,
    base_url: str = ORIGIN,
    layout: str = "desktop",
    env: Mapping[str, str] | None = None,
    channel: str | None = None,
    extra_args: tuple[str, ...] = (),
    on_page: Callable[[str], None] | None = None,
    on_saving: Callable[[], None] | None = None,
    locked: bool = False,
) -> dict[str, Any]:
    """Open iHerb in a browser window and save cookies once the person has navigated past any sign-in/check.

    ``locked=True`` (used by the hosted login service) applies ``signin_window.browser.LAUNCH_ARGS`` and
    ``harden(ctx)`` (kiosk mode, no address bar, Ctrl+T/Ctrl+N closed).
    """
    from patchright.async_api import async_playwright

    width, height = LAYOUTS[layout]["size"]
    async with async_playwright() as p:
        ctx = await p.chromium.launch_persistent_context(
            profile,
            channel=channel,
            headless=False,
            no_viewport=True,
            user_agent=LAYOUTS[layout]["user_agent"],
            env=browser_environment(env),
            ignore_default_args=(
                None if "--enable-unsafe-swiftshader" in extra_args else ["--enable-unsafe-swiftshader"]
            ),
            args=[
                f"--window-size={width},{height}",
                *extra_args,
                "--no-first-run",
                "--disable-features=Translate",
                *(LAUNCH_ARGS if locked else ()),
            ],
        )
        try:
            if locked:
                await harden(ctx)

            async def guard(route: Any) -> None:
                req = route.request
                if top_level(req) and not allowed_document(req.url):
                    await route.abort()
                    return
                await route.continue_()

            await ctx.route("**/*", guard)
            page = ctx.pages[0] if ctx.pages else await ctx.new_page()
            await page.goto(base_url, wait_until="domcontentloaded", timeout=60_000)

            while True:
                open_pages = [pg for pg in ctx.pages if not pg.is_closed()]
                if not open_pages:
                    raise WindowClosed()
                if on_page is not None:
                    on_page(urlsplit(open_pages[0].url).hostname or "")
                cookies = session_cookies(await ctx.cookies())
                names = {c["name"] for c in cookies}
                if "ih-preference" in names and ("iher-pref1" in names or "cf_clearance" in names):
                    title = await open_pages[0].title()
                    if "just a moment" not in title.lower():
                        if on_saving is not None:
                            on_saving()
                        ua = await open_pages[0].evaluate("() => navigator.userAgent")
                        return {"user_agent": ua, "cookies": cookies}
                await asyncio.sleep(WATCH_EVERY)
        finally:
            await ctx.close()
