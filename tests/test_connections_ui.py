"""ASGI tests for the hosted Connections UI and BrowserRoutes middleware."""

from __future__ import annotations

import asyncio
import contextlib
import os
import tomllib
from pathlib import Path

import pytest
from signin_window.oidc import BrowserAuth, OIDCConfig
from starlette.responses import PlainTextResponse
from starlette.testclient import TestClient

import iherb_mcp
from iherb_mcp.config import Settings
from iherb_mcp.connections import BrowserRoutes, Connections
from iherb_mcp.service import Accounts


def test_package_version_matches_pyproject() -> None:
    pyproject = Path(__file__).resolve().parents[1] / "pyproject.toml"
    assert iherb_mcp.__version__ == tomllib.loads(pyproject.read_text(encoding="utf-8"))["project"]["version"]


def _make_connections(tmp_path: Path) -> tuple[Connections, BrowserAuth]:
    settings = Settings(
        state_dir=tmp_path / "state",
        trusted_person_header="x-fleet-person",
        session_key=os.urandom(32),
        public_url="https://iherb.connect.dickgiesser.net",
        login_url="http://iherb-mcp-login:8080",
        login_token="t" * 32,
    )
    auth = BrowserAuth(
        OIDCConfig(
            "https://id.example.test",
            "iherb-connections",
            settings.public_url,
            settings.state_dir / "browser-sessions",
            cookie_name="__Host-iherb-connections",
            required_group="mcp-iherb",
            claim_names=("person_id",),
        ),
        home="/",
    )
    accounts = Accounts(settings)
    conn = Connections(accounts, auth=auth, claim="person_id")
    return conn, auth


@pytest.mark.skipif(os.name != "posix", reason="Hosted BrowserAuth sessions require POSIX permissions")
def test_connections_root_and_redirects_via_browser_routes(tmp_path: Path) -> None:
    conn, auth = _make_connections(tmp_path)

    async def fallback(scope, receive, send):
        resp = PlainTextResponse("mcp-backend")
        await resp(scope, receive, send)

    app = BrowserRoutes(fallback, connections=conn)
    client = TestClient(app, base_url="https://iherb.connect.dickgiesser.net", follow_redirects=False)

    # Unauthenticated GET / redirects to /connections/login (not 404 or 500)
    r_root = client.get("/")
    assert r_root.status_code == 303
    assert r_root.headers["location"] == "/connections/login?automatic=1"

    # /connections/login has BrowserAuth session middleware installed (no KeyError: 'session' / 500)
    r_login = client.get("/connections/login")
    assert r_login.status_code in (302, 303, 503)

    # /connections and /connections/ redirect to /
    assert client.get("/connections").status_code == 308
    assert client.get("/connections/").headers["location"] == "/"

    # Non-browser path passes through to MCP backend
    assert client.get("/mcp").text == "mcp-backend"

    # Signed-in GET / renders Connections UI with Connect button and creates people/ 0700
    auth.identity = lambda _req: {
        "subject": "sub-1",
        "issuer": "https://id.example.test",
        "claims": {"person_id": "ben"},
    }
    r_signed_in = client.get("/")
    assert r_signed_in.status_code == 200
    assert "Connect iHerb" in r_signed_in.text
    if os.name == "posix":
        assert (os.stat(tmp_path / "state" / "people").st_mode & 0o777) == 0o700

    # POST /connections/start refuses cross-origin and creates a real Relay link with matching Origin
    assert client.post("/connections/start", headers={"Origin": "https://evil.example"}).status_code == 403
    r_start = client.post("/connections/start", headers={"Origin": "https://iherb.connect.dickgiesser.net"})
    assert r_start.status_code == 303
    loc = r_start.headers["location"]
    assert loc.startswith("https://iherb.connect.dickgiesser.net/connect/")

    # Following the real Relay link serves the iHerb sign-in viewer page (200)
    r_view = client.get(loc.removeprefix("https://iherb.connect.dickgiesser.net"))
    assert r_view.status_code == 200
    assert "Connect your iHerb account" in r_view.text
    assert "the site" not in r_view.text

    # Relay._run_hook(on_signed_in) must return a valid PageText.outcomes key ("connected", not "failed")
    links = conn.relay.snapshot("ben").links
    assert len(links) == 1
    link = links[0]
    outcome = conn.relay._run_hook(
        conn.on_signed_in,
        link,
        {"user_agent": "TestAgent/1.0", "cookies": [{"name": "ih-auth", "value": "tok", "domain": ".iherb.com"}]},
    )
    assert outcome == "connected"
    assert "Connected" in client.get("/").text

    # Stale revision after disconnect returns "stale_change" (also a valid PageText.outcomes key)
    r_disc = client.post("/connections/disconnect", headers={"Origin": "https://iherb.connect.dickgiesser.net"})
    assert r_disc.status_code == 303
    assert r_disc.headers["location"] == "/"
    stale_outcome = conn.relay._run_hook(
        conn.on_signed_in,
        link,
        {"user_agent": "TestAgent/1.0", "cookies": [{"name": "ih-auth", "value": "tok", "domain": ".iherb.com"}]},
    )
    assert stale_outcome == "stale_change"


@pytest.mark.skipif(os.name != "posix", reason="Hosted BrowserAuth sessions require POSIX permissions")
def test_a_finished_sign_in_is_saved_after_the_page_closes_and_shutdown_waits_for_the_relay(tmp_path: Path) -> None:
    """The host's lifespan runs the relay's: without it, only the open page would notice that a sign-in finished."""
    conns, _ = _make_connections(tmp_path)
    events: list[str] = []

    @contextlib.asynccontextmanager
    async def relay_lifespan():
        events.append("relay up")
        try:
            yield
        finally:
            await asyncio.sleep(0.05)
            events.append("relay down")

    conns.relay.lifespan = relay_lifespan

    async def inner(scope, receive, send):
        assert scope["type"] == "lifespan"
        await receive()
        events.append("app up")
        await send({"type": "lifespan.startup.complete"})
        await receive()
        events.append("app down")
        await send({"type": "lifespan.shutdown.complete"})

    async def run() -> None:
        incoming = iter(["lifespan.startup", "lifespan.shutdown"])

        async def receive():
            return {"type": next(incoming)}

        async def send(message):
            events.append(message["type"])

        await BrowserRoutes(inner, connections=conns)({"type": "lifespan"}, receive, send)

    asyncio.run(run())
    assert events == [
        "relay up",
        "app up",
        "lifespan.startup.complete",
        "app down",
        "relay down",  # before the server is told it may exit
        "lifespan.shutdown.complete",
    ]


def test_the_login_service_frees_a_window_nobody_follows(monkeypatch: pytest.MonkeyPatch) -> None:
    """The service runs from mcp-account-kit; a version without this left an abandoned window in its slot."""
    import signin_window.service

    from iherb_login import app

    seen: dict[str, object] = {}

    class Stop(Exception):
        pass

    def windows(*_args: object, **options: object) -> None:
        seen.update(options)
        raise Stop

    monkeypatch.setattr(signin_window.service, "Windows", windows)
    monkeypatch.setenv("IHERB_LOGIN_TOKEN", "t" * 40)
    with pytest.raises(Stop):
        app.main()
    assert seen["abandon_after"] == 120
