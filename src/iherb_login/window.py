"""Human-only iHerb browser sign-in window.

Opens iHerb in a real browser window with a persistent profile so the person completes any sign-in or verification
themselves. Nothing here clicks, types, or fills any input (enforced statically by ``tests/test_safety.py``).
Only ``iherb.com`` document hosts are permitted for top-level navigation.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any
from urllib.parse import urlsplit

log = logging.getLogger(__name__)

DOCUMENT_HOSTS = ("iherb.com",)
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
    base_url: str = "https://www.iherb.com",
    channel: str | None = None,
) -> dict[str, Any]:
    """Open iHerb in a browser window and save cookies once the person has navigated past any sign-in/check."""
    from patchright.async_api import async_playwright

    async with async_playwright() as p:
        ctx = await p.chromium.launch_persistent_context(
            profile,
            channel=channel,
            headless=False,
            no_viewport=True,
            args=["--window-size=1280,860", "--no-first-run", "--disable-features=Translate"],
        )
        try:

            async def guard(route: Any) -> None:
                req = route.request
                if (
                    req.is_navigation_request()
                    and req.frame == req.frame.page.main_frame
                    and not allowed_document(req.url)
                ):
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
                cookies = session_cookies(await ctx.cookies())
                names = {c["name"] for c in cookies}
                if "ih-preference" in names and ("iher-pref1" in names or "cf_clearance" in names):
                    title = await open_pages[0].title()
                    if "just a moment" not in title.lower():
                        ua = await open_pages[0].evaluate("() => navigator.userAgent")
                        return {"user_agent": ua, "cookies": cookies}
                await asyncio.sleep(WATCH_EVERY)
        finally:
            await ctx.close()
