"""Human-only iHerb browser sign-in window, hardened with ``signin-window``.

Used both by the hosted login service (``iherb_login.app``, shown through noVNC via ``signin-window``) and by
``iherb-mcp login`` on a local machine. Nothing here clicks, types, or fills any input (pinned statically by
``tests/test_login_safety.py``). Only ``iherb.com`` document hosts may be navigated at top level.
"""

from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import Callable, Mapping
from typing import Any
from urllib.parse import urlsplit

from signin_window.browser import LAUNCH_ARGS, browser_environment, harden
from signin_window.hosts import top_level

log = logging.getLogger(__name__)

ORIGIN = "https://www.iherb.com"
LOGIN_URL = "https://checkout9.iherb.com/account/login/?referrerRedirect=true"
CURRENT_USER_URL = "https://catalog.app.iherb.com/catalog/currentUser"
DOCUMENT_HOSTS = ("iherb.com",)
LAYOUTS: dict[str, dict[str, Any]] = {
    "desktop": {"size": (1280, 860), "user_agent": None},
    "phone": {"size": (500, 900), "user_agent": None},
}
WATCH_EVERY = 1.5
SIGNED_OUT_MARKER = "iherb-header-signed-out"
SIGNED_IN_MARKERS = ("iherb-header-signed-in", "icon-header_signed-in", 'data-ga-navigation-path="/myaccount"')
_USER_ID_RE = re.compile(r'["\'](?:userId|customerId|ihrUserId)["\']\s*:\s*["\']?([A-Za-z0-9_-]{4,64})["\']?')


class WindowClosed(Exception):
    """The browser window was closed before a session was saved."""


def allowed_document(url: str) -> bool:
    if url.startswith(("about:", "data:", "blob:")):
        return True
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    return parts.scheme == "https" and any(host == h or host.endswith("." + h) for h in DOCUMENT_HOSTS)


def html_proves_signed_in(html: str) -> bool:
    """True only when a freshly fetched iHerb page shows signed-in state without the signed-out header."""
    if not html or "just a moment" in html.lower() or SIGNED_OUT_MARKER in html:
        return False
    return any(marker in html for marker in SIGNED_IN_MARKERS) or bool(_USER_ID_RE.search(html))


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
    """Open iHerb's login page in a browser window and save cookies once a fresh home-page read proves sign-in.

    ``locked=True`` (used by the hosted login service) applies ``signin_window.browser.LAUNCH_ARGS`` and
    ``harden(ctx)`` (kiosk mode, no address bar, Ctrl+T/Ctrl+N closed).
    """
    from patchright.async_api import async_playwright

    width, height = LAYOUTS[layout]["size"]
    home_url = base_url.rstrip("/") + "/"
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
            await page.goto(LOGIN_URL, wait_until="domcontentloaded", timeout=60_000)

            while True:
                open_pages = [pg for pg in ctx.pages if not pg.is_closed()]
                if not open_pages:
                    raise WindowClosed()
                current_url = open_pages[0].url
                current_host = urlsplit(current_url).hostname or ""
                if on_page is not None:
                    on_page(current_host)
                # Only probe signed-in state once the browser leaves the login form.
                if "/account/login" not in current_url and current_host.endswith("iherb.com"):
                    result = await _prove(ctx, home_url)
                    if result is not None:
                        if on_saving is not None:
                            on_saving()
                        return result
                await asyncio.sleep(WATCH_EVERY)
        finally:
            await ctx.close()


async def _prove(ctx: Any, home_url: str) -> dict[str, Any] | None:
    """Verify sign-in via ``catalog.app.iherb.com/catalog/currentUser`` using the browser context's cookies."""
    account_hint: str | None = None
    try:
        resp = await ctx.request.get(CURRENT_USER_URL, headers={"Accept": "application/json"})
        if resp.status == 200:
            data = await resp.json()
            if isinstance(data, dict) and data.get("id") and "@" in str(data.get("email") or ""):
                account_hint = str(data["email"]).strip().casefold()
    except Exception:
        account_hint = None

    if account_hint is None:
        try:
            home = await ctx.request.get(home_url)
            html = await home.text()
        except Exception:
            return None
        if not html_proves_signed_in(html):
            return None

    cookies = session_cookies(await ctx.cookies())
    if not cookies:
        return None
    ua = await ctx.pages[0].evaluate("() => navigator.userAgent") if ctx.pages else ""
    out: dict[str, Any] = {"user_agent": ua, "cookies": cookies}
    if account_hint:
        out["account_hint"] = account_hint
    return out
