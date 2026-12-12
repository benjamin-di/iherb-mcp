"""End-to-end ASGI HTTP wire tests: bearer auth, BrowserRoutes, subject_mode, disconnect barrier, and PacingGate."""

from __future__ import annotations

import json
import os
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from starlette.testclient import TestClient

from iherb_mcp.auth import require_bearer
from iherb_mcp.config import Settings
from iherb_mcp.connections import ConnectionControl, Connections
from iherb_mcp.errors import IherbError
from iherb_mcp.server import build_accounts, build_http_app
from iherb_mcp.site import MAX_BODY, Transport

BEARER = "b" * 32
MCP_HEADERS = {
    "Authorization": f"Bearer {BEARER}",
    "Accept": "application/json, text/event-stream",
    "Content-Type": "application/json",
}


def _mcp_call(http: TestClient, tool: str, args: dict[str, Any], *, extra_headers: dict[str, str] | None = None):
    headers = {**MCP_HEADERS, **(extra_headers or {})}
    body = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {"name": tool, "arguments": args},
    }
    return http.post("/mcp", headers=headers, json=body)


def test_http_bearer_and_subject_mode_routing_and_browser_routes(tmp_path: Path) -> None:
    key = os.urandom(32)
    settings = Settings(
        state_dir=tmp_path,
        trusted_issuer_header="x-fleet-issuer",
        trusted_subject_header="x-fleet-subject",
        trusted_issuers=("https://id.example.test",),
        session_key=key,
        public_url="https://iherb.example.test",
        login_url="http://iherb-mcp-login:8080",
        login_token="t" * 32,
    )
    accounts = build_accounts(settings)

    class FakeAuth:
        config = SimpleNamespace(issuer="https://id.example.test", public_url=settings.public_url)

        def entry(self, _req: Any) -> Any:
            from starlette.responses import RedirectResponse

            return RedirectResponse("/connections/login?automatic=1", status_code=303)

        def identity(self, _req: Any) -> Any:
            return None

        def origin_ok(self, _req: Any) -> bool:
            return False

        def routes(self, _prefix: str = "/connections") -> list[Any]:
            return []

    class FakeClient:
        pass

    conns = Connections(accounts, auth=FakeAuth(), client=FakeClient())  # type: ignore[arg-type]
    verifier = require_bearer({"MCP_BEARER_TOKEN": BEARER})
    app = build_http_app(settings, accounts=accounts, auth=verifier, connections=conns)

    with TestClient(app) as http:
        # /health is open without bearer
        assert http.get("/health").status_code == 200

        # /mcp requires bearer
        assert http.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"}).status_code == 401

        # / bypasses MCP bearer and redirects unauthenticated browser to OIDC login; /connections/ -> /
        r_root = http.get("/", follow_redirects=False)
        assert r_root.status_code == 303
        assert r_root.headers["location"] == "/connections/login?automatic=1"
        r_conn = http.get("/connections/", follow_redirects=False)
        assert r_conn.status_code == 308
        assert r_conn.headers["location"] == "/"

        # Missing subject headers fail closed with not_connected
        r_missing = _mcp_call(http, "iherb_status", {"check": False})
        assert r_missing.status_code == 200
        err_missing = json.loads(r_missing.json()["result"]["content"][0]["text"])
        assert err_missing["error"]["code"] == "not_connected"

        # Untrusted issuer fails closed with not_connected
        r_bad_iss = _mcp_call(
            http,
            "iherb_status",
            {"check": False},
            extra_headers={"x-fleet-issuer": "https://evil.example", "x-fleet-subject": "alice"},
        )
        err_bad = json.loads(r_bad_iss.json()["result"]["content"][0]["text"])
        assert err_bad["error"]["code"] == "not_connected"

        # Valid (issuer, subject) succeeds and resolves to isolated state
        r_ok = _mcp_call(
            http,
            "iherb_status",
            {"check": False},
            extra_headers={"x-fleet-issuer": "https://id.example.test", "x-fleet-subject": "alice"},
        )
        assert r_ok.status_code == 200
        assert r_ok.json()["result"]["structuredContent"]["signed_in"] is False


def test_disconnect_barrier_blocks_restored_session_and_status_handles_corrupt_session(tmp_path: Path) -> None:
    key = os.urandom(32)
    settings = Settings(state_dir=tmp_path, trusted_person_header="x-fleet-person", session_key=key)
    accounts = build_accounts(settings)
    alice = accounts.for_person("alice")

    alice.session.write(
        user_agent="Mozilla/5.0 Test",
        cookies=[{"name": "ih-session", "value": "secret", "domain": ".iherb.com"}],
    )
    assert alice.session.load() is not None
    assert alice.status()["signed_in"] is True

    # Disconnect sets durable barrier: even if session.bin still exists (e.g., restored backup), load() returns None
    ConnectionControl(accounts.person_dir("alice")).disconnect()
    assert alice.session.load() is None
    assert alice.session.cookie_dict() == {}
    st = alice.status()
    assert st["signed_in"] is False
    assert st["disconnected"] is True

    # Corrupt session file: status() still answers cleanly instead of crashing, while _run_tool maps SessionError
    bob = accounts.for_person("bob")
    bob.session.path.parent.mkdir(parents=True, exist_ok=True)
    bob.session.path.write_bytes(b"corrupt-bytes")
    st_bob = bob.status()
    assert st_bob["signed_in"] is False
    assert st_bob["session_error"] == "session_expired"


def test_shared_pacing_gate_and_max_body_cap(tmp_path: Path) -> None:
    key = os.urandom(32)
    settings = Settings(state_dir=tmp_path, trusted_person_header="x-fleet-person", session_key=key)
    accounts = build_accounts(settings)

    t_alice = accounts.for_person("alice").site.transport
    t_bob = accounts.for_person("bob").site.transport
    assert t_alice._gate is t_bob._gate
    assert t_alice._pacing is t_bob._pacing

    # Oversized response is refused by MAX_BODY
    def huge_handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"x" * (MAX_BODY + 1))

    t_huge = Transport(
        shared_state=accounts.shared_state,
        account_state=accounts.for_person("alice").state,
        session=accounts.for_person("alice").session,
        min_interval=0.0,
        http_client=httpx.Client(transport=httpx.MockTransport(huge_handler)),
    )
    with pytest.raises(IherbError) as exc_info:
        t_huge.get_html("https://www.iherb.com/search?kw=vitamin")
    assert exc_info.value.code == "upstream_error"
