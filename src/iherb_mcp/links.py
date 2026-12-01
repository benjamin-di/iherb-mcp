"""Canonical iHerb product links and image CDN allowlist.

Links are validated against iHerb's own hosts; product photos are restricted to iHerb's official image CDNs, which
also populate the MCP Apps card view's Content Security Policy.
"""

from __future__ import annotations

import re
import urllib.parse
from typing import Any

IMAGE_HOSTS = (
    "cloudinary.images-iherb.com",
    "s3.images-iherb.com",
)
_IHERB_HOST_RE = re.compile(r"^(?:www|[a-z]{2})\.iherb\.com$")
_PRODUCT_ID_RE = re.compile(r"^[0-9]{1,12}$")
MAX_PHOTOS = 8


def is_iherb_host(host: str) -> bool:
    return bool(_IHERB_HOST_RE.fullmatch(host.lower()))


def product_url(product_id: Any, raw_url: Any = None, *, base_url: str = "https://www.iherb.com") -> str | None:
    """Return a validated canonical iHerb product URL, falling back to ``<base_url>/pr/p/<id>``."""
    pid = str(product_id).strip() if product_id is not None else ""
    if not _PRODUCT_ID_RE.fullmatch(pid):
        return None
    if isinstance(raw_url, str) and raw_url.strip():
        candidate = raw_url.strip()
        if candidate.startswith("/"):
            candidate = base_url.rstrip("/") + candidate
        try:
            parts = urllib.parse.urlsplit(candidate)
        except ValueError:
            parts = None
        if (
            parts is not None
            and parts.scheme == "https"
            and parts.username is None
            and parts.port is None
            and is_iherb_host(parts.hostname or "")
            and parts.path.startswith("/pr/")
            and "/../" not in parts.path
            and "//" not in parts.path
            and not any(c in candidate for c in "\"'<>\\ ")
        ):
            return f"https://{parts.hostname}{parts.path}"
    return f"{base_url.rstrip('/')}/pr/p/{pid}"


def image_url(link: Any) -> str | None:
    """Allow only HTTPS product images from iHerb's official image CDNs."""
    if not isinstance(link, str) or len(link) > 500:
        return None
    candidate = link.strip()
    if candidate.startswith("//"):
        candidate = "https:" + candidate
    try:
        parts = urllib.parse.urlsplit(candidate)
    except ValueError:
        return None
    host = (parts.hostname or "").lower()
    if (
        parts.scheme != "https"
        or parts.username is not None
        or parts.port is not None
        or host not in IMAGE_HOSTS
        or any(c in candidate for c in "\"'<>\\ ")
    ):
        return None
    return candidate


def photos(urls: Any, fallback: str | None = None) -> list[str]:
    """Return a bounded, deduplicated list of validated iHerb image URLs."""
    out: list[str] = []
    if isinstance(urls, list):
        for item in urls:
            u = image_url(item)
            if u and u not in out:
                out.append(u)
            if len(out) == MAX_PHOTOS:
                break
    if not out and fallback:
        u = image_url(fallback)
        if u:
            out.append(u)
    return out
