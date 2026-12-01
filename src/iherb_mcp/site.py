"""The single network boundary for iHerb.

Every HTTP request to iHerb goes through ``Transport`` in this module (enforced statically by
``tests/test_safety.py``):
- Host allowlist: ``www.iherb.com`` and 2-letter regional subdomains only.
- Path allowlist: read-only catalog paths (``/search``, ``/pr/``, ``/c/``, ``/Catalog/TopSellers/``).
- Redirects are followed manually one hop at a time and refused if they leave the allowlist.
- Pacing (1 request at a time, ~1 req/s), per-account + shared UTC daily budgets, and pushback pause breaker.
- Serving code never solves Cloudflare or anti-bot challenges; a challenge pauses and returns ``blocked``.
"""

from __future__ import annotations

import logging
import re
import threading
import time
import urllib.parse
from collections.abc import Callable
from typing import Any

import httpx

from .config import COUNTRY_SUBDOMAINS
from .errors import IherbError
from .links import is_iherb_host
from .parser import is_challenge_page
from .session import DEFAULT_UA, LocalSession, preference_cookies
from .state import StateStore

log = logging.getLogger("iherb.site")

HOSTS: frozenset[str] = frozenset(f"{sub}.iherb.com" for sub in COUNTRY_SUBDOMAINS.values()) | {"www.iherb.com"}

# Read-only catalog & public review path prefixes. No checkout, payment, order, address, or profile writes exist.
ALLOWED_PATH_PREFIXES: tuple[str, ...] = (
    "/search",
    "/pr/",
    "/c/",
    "/Catalog/TopSellers/",
    "/ugc/api/review",
    "/ugc/api/product/",
)

SORT_PARAMS: dict[str, str] = {
    "relevance": "",
    "best-selling": "11",
    "rating": "6",
    "price-asc": "2",
    "price-desc": "3",
    "newest": "10",
}

_MIN_INTERVAL_S = 1.0
_MAX_REDIRECTS = 4
_TIMEOUT_S = 25.0
MAX_BODY = 8 * 1024 * 1024
_CATEGORY_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,79}$")
_PRODUCT_ID_RE = re.compile(r"^[0-9]{1,12}$")


class PacingGate:
    """Shared egress IP pacing lock and timestamp across all accounts on one server."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.last_request = 0.0


def check_url(url: str) -> str:
    """Validate that ``url`` targets an allowlisted iHerb host and read-only path."""
    parts = urllib.parse.urlsplit(url)
    host = (parts.hostname or "").lower()
    if parts.scheme != "https" or not is_iherb_host(host) or host not in HOSTS:
        raise IherbError("upstream_error", log_detail=f"refused non-allowlisted host {host}")
    if parts.username is not None or parts.port is not None:
        raise IherbError("upstream_error", log_detail="refused URL with userinfo or explicit port")
    path = parts.path or "/"
    if "/../" in path or "/./" in path:
        raise IherbError("upstream_error", log_detail="refused traversal path")
    if not any(path == p or path.startswith(p) for p in ALLOWED_PATH_PREFIXES):
        raise IherbError("upstream_error", log_detail=f"refused non-allowlisted path {path}")
    return url


class Transport:
    """Polite, paced, allowlisted HTTP transport for iHerb."""

    def __init__(
        self,
        *,
        shared_state: StateStore,
        account_state: StateStore,
        session: LocalSession,
        country: str = "US",
        currency: str = "USD",
        language: str = "en-US",
        min_interval: float = _MIN_INTERVAL_S,
        pacing_gate: PacingGate | None = None,
        http_client: httpx.Client | None = None,
        sleep: Callable[[float], None] = time.sleep,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self.shared_state = shared_state
        self.account_state = account_state
        self.session = session
        self.country = country
        self.currency = currency
        self.language = language
        self._min_interval = min_interval
        self._client = http_client
        self._sleep = sleep
        self._monotonic = monotonic
        self._pacing = pacing_gate if pacing_gate is not None else PacingGate()
        self._gate = self._pacing.lock

    def _get_client(self) -> httpx.Client:
        if self._client is None:
            self._client = httpx.Client(timeout=_TIMEOUT_S, follow_redirects=False, http2=False)
        return self._client

    def _headers(self, *, anonymous: bool = False, accept: str | None = None) -> dict[str, str]:
        sess = None if anonymous else self.session.load()
        ua = sess.user_agent if sess else DEFAULT_UA
        headers = {
            "User-Agent": ua,
            "Accept": accept or "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": f"{self.language},en;q=0.8",
        }
        if not anonymous:
            cookies = preference_cookies(self.country, self.currency, self.language)
            if sess is not None:
                cookies.update(self.session.cookie_dict())
            headers["Cookie"] = "; ".join(f"{k}={v}" for k, v in cookies.items())
        return headers

    def _fetch(self, url: str, *, anonymous: bool = False, accept: str | None = None) -> tuple[int, str]:
        """Fetch an allowlisted iHerb resource with pacing, budgets, breaker, and safe redirect checking."""
        target = check_url(url)
        self.shared_state.check_pause()
        self.account_state.check_pause()

        if not self._gate.acquire(timeout=30.0):
            raise IherbError("busy", log_detail="transport gate timed out")
        try:
            self.shared_state.check_pause()
            self.account_state.check_pause()
            self.shared_state.take()
            self.account_state.take()

            elapsed = self._monotonic() - self._pacing.last_request
            if self._pacing.last_request and elapsed < self._min_interval:
                self._sleep(self._min_interval - elapsed)

            headers = self._headers(anonymous=anonymous, accept=accept)
            client = self._get_client()
            current = target
            response: httpx.Response | None = None
            for _ in range(_MAX_REDIRECTS + 1):
                try:
                    response = client.get(current, headers=headers)
                except httpx.HTTPError as exc:
                    raise IherbError("upstream_error", log_detail=f"http error {type(exc).__name__}") from None
                finally:
                    self._pacing.last_request = self._monotonic()
                if response.status_code in (301, 302, 303, 307, 308):
                    location = response.headers.get("location")
                    if not location:
                        break
                    current = check_url(urllib.parse.urljoin(current, location))
                    continue
                break

            assert response is not None
            if len(response.content) > MAX_BODY:
                raise IherbError("upstream_error", log_detail=f"response exceeded {MAX_BODY} bytes")
            body = response.text
            if response.status_code == 429 or is_challenge_page(body, response.status_code):
                retry_after = _parse_retry_after(response.headers.get("retry-after"))
                reason = "rate_limited" if response.status_code == 429 else "cloudflare_challenge"
                self.shared_state.pause(reason, retry_after=retry_after)
                raise IherbError("blocked", log_detail=f"pushback {response.status_code} ({reason})")
            if response.status_code == 403:
                self.shared_state.pause("http_403")
                raise IherbError("blocked", log_detail="pushback 403")
            if response.status_code >= 500:
                raise IherbError("upstream_error", log_detail=f"upstream {response.status_code}")
            return response.status_code, body
        finally:
            self._gate.release()

    def get_html(self, url: str) -> tuple[int, str]:
        return self._fetch(url)

    def get_json(self, url: str, *, anonymous: bool = True) -> tuple[int, Any]:
        import json

        status_code, body = self._fetch(url, anonymous=anonymous, accept="application/json")
        if status_code == 404 or not body.strip():
            return status_code, None
        try:
            return status_code, json.loads(body)
        except ValueError:
            raise IherbError("schema_changed", log_detail="expected JSON from iHerb endpoint") from None


def _parse_retry_after(raw: str | None) -> int | None:
    if not raw:
        return None
    try:
        return max(0, int(raw.strip()))
    except ValueError:
        return None


class Site:
    """High-level read-only iHerb catalog URL builder over ``Transport``."""

    def __init__(self, transport: Transport, *, base_url: str) -> None:
        self.transport = transport
        self.base_url = base_url.rstrip("/")

    def search_page(
        self,
        query: str,
        *,
        sort: str = "relevance",
        category: str | None = None,
        page: int = 1,
    ) -> str:
        params: dict[str, Any] = {"kw": query}
        rank = SORT_PARAMS.get(sort, "")
        if rank:
            params["sr"] = rank
        if category:
            params["cids"] = category
        if page > 1:
            params["p"] = page
        url = f"{self.base_url}/search?{urllib.parse.urlencode(params)}"
        _, body = self.transport.get_html(url)
        return body

    def product_page(self, product_id: str) -> tuple[int, str]:
        if not _PRODUCT_ID_RE.fullmatch(product_id):
            raise IherbError("invalid_argument", f"product id {product_id!r} must be numeric")
        url = f"{self.base_url}/pr/p/{product_id}"
        return self.transport.get_html(url)

    def category_page(self, category: str, *, sort: str = "best-selling", page: int = 1) -> str:
        slug = category.strip().lower()
        if not _CATEGORY_RE.fullmatch(slug):
            raise IherbError("invalid_argument", "category must be a lowercase slug like 'vitamin-c' or 'omega-3'")
        params: dict[str, Any] = {}
        rank = SORT_PARAMS.get(sort, "")
        if rank:
            params["sr"] = rank
        if page > 1:
            params["p"] = page
        qs = f"?{urllib.parse.urlencode(params)}" if params else ""
        url = f"{self.base_url}/c/{slug}{qs}"
        _, body = self.transport.get_html(url)
        return body

    def top_sellers_page(self) -> str:
        url = f"{self.base_url}/Catalog/TopSellers/"
        _, body = self.transport.get_html(url)
        return body

    def review_summary(self, product_id: str) -> dict[str, Any] | None:
        if not _PRODUCT_ID_RE.fullmatch(product_id):
            raise IherbError("invalid_argument", f"product id {product_id!r} must be numeric")
        url = f"{self.base_url}/ugc/api/product/{product_id}/review/summary"
        _, data = self.transport.get_json(url, anonymous=True)
        return data if isinstance(data, dict) else None

    def reviews_list(
        self, product_id: str, *, limit: int = 5, rating: int | None = None, language: str = "en-US"
    ) -> dict[str, Any] | None:
        if not _PRODUCT_ID_RE.fullmatch(product_id):
            raise IherbError("invalid_argument", f"product id {product_id!r} must be numeric")
        params: dict[str, Any] = {"pid": product_id, "limit": limit, "sortId": 6, "lc": language}
        if rating is not None:
            params["rating"] = rating * 10
        url = f"{self.base_url}/ugc/api/review?{urllib.parse.urlencode(params)}"
        _, data = self.transport.get_json(url, anonymous=True)
        return data if isinstance(data, dict) else None
