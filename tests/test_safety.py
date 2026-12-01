"""Static safety boundary tests: what iherb-mcp can reach, import, and automate."""

from __future__ import annotations

import ast
import re
from pathlib import Path

from iherb_mcp import links, site

ROOT = Path(__file__).resolve().parents[1]
SRC_MCP = ROOT / "src" / "iherb_mcp"
SRC_LOGIN = ROOT / "src" / "iherb_login"
MCP_FILES = sorted(SRC_MCP.glob("*.py"))
LOGIN_FILES = sorted(SRC_LOGIN.glob("*.py"))

FORBIDDEN_ENDPOINTS = (
    "checkout.iherb.com",
    "/checkout/",
    "placeorder",
    "place_order",
    "paymentmethod",
    "creditcard",
    "applypromo",
    "deleteaddress",
    "saveaddress",
    "cancelorder",
    "returnorder",
)

NETWORK_MODULES = {
    "urllib.request",
    "urllib.error",
    "http.client",
    "http.cookiejar",
    "httpx",
    "requests",
    "urllib3",
    "socket",
    "aiohttp",
    "curl_cffi",
}

FORBIDDEN_LOGIN_CALLS = (
    ".click(",
    ".fill(",
    ".type(",
    ".press(",
    ".keyboard.",
    ".mouse.",
)


def test_no_forbidden_endpoints_anywhere() -> None:
    for path in MCP_FILES + LOGIN_FILES:
        text = path.read_text(encoding="utf-8").lower()
        for bad in FORBIDDEN_ENDPOINTS:
            assert bad not in text, f"Forbidden endpoint token {bad!r} found in {path.name}"


def test_allowlisted_hosts_and_paths_pinned() -> None:
    assert "www.iherb.com" in site.HOSTS
    assert "hk.iherb.com" in site.HOSTS
    assert "catalog.app.iherb.com" in site.HOSTS
    assert "checkout9.iherb.com" in site.HOSTS
    assert site.ALLOWED_PATH_PREFIXES == (
        "/search",
        "/pr/",
        "/c/",
        "/category/",
        "/Catalog/TopSellers/",
        "/ugc/api/review",
        "/ugc/api/product/",
        "/catalog/currentUser",
        "/api/Carts/v2",
        "/users/dashboard/api/GetRecentOrders",
    )
    assert links.IMAGE_HOSTS == ("cloudinary.images-iherb.com", "s3.images-iherb.com")

    allowed_urls_hosts = set(site.HOSTS) | set(links.IMAGE_HOSTS)
    for path in MCP_FILES:
        for host in re.findall(r"https://([a-z0-9.-]+)", path.read_text(encoding="utf-8")):
            assert host in allowed_urls_hosts, f"Unexpected host {host!r} in {path.name}"


def test_network_io_confined_to_site() -> None:
    for path in MCP_FILES:
        mods: set[str] = set()
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Import):
                mods |= {a.name for a in node.names}
            elif isinstance(node, ast.ImportFrom) and node.module:
                mods.add(node.module)
        if path.name == "site.py":
            assert mods & NETWORK_MODULES <= {"httpx"}
        elif path.name == "cli.py":
            assert mods & NETWORK_MODULES <= {"urllib.request"}
        else:
            assert not (mods & NETWORK_MODULES), f"{path.name} imports network modules: {mods & NETWORK_MODULES}"


def test_login_window_never_automates_user_input() -> None:
    for path in LOGIN_FILES:
        text = path.read_text(encoding="utf-8")
        for call in FORBIDDEN_LOGIN_CALLS:
            assert call not in text, f"Login module {path.name} must never automate input ({call})"


def test_check_url_refuses_non_iherb_and_non_catalog_paths() -> None:
    import pytest

    from iherb_mcp.errors import IherbError

    assert site.check_url("https://www.iherb.com/search?kw=vitamin+c").startswith("https://www.iherb.com/search")
    assert site.check_url("https://hk.iherb.com/pr/p/61864") == "https://hk.iherb.com/pr/p/61864"

    bad_urls = [
        "http://www.iherb.com/search?kw=x",
        "https://evil-iherb.com/search?kw=x",
        "https://www.iherb.com/checkout/cart",
        "https://www.iherb.com/myaccount/orders",
        "https://www.iherb.com/pr/../checkout",
        "https://user:pass@www.iherb.com/search?kw=x",
        "https://www.iherb.com:8443/search?kw=x",
    ]
    for url in bad_urls:
        with pytest.raises(IherbError):
            site.check_url(url)
