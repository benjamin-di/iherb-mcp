"""Tests for ``iherb_login.app`` wired on ``signin-window`` (no real browser or Xvfb)."""

from __future__ import annotations

import asyncio
import time
from pathlib import Path

import pytest
from signin_window.service import Window, Windows, build_app
from starlette.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from iherb_login import app as login_app
from iherb_mcp.config import ConfigError, Settings

TOKEN = "x" * 40
AUTH = {"Authorization": f"Bearer {TOKEN}"}
SESSION = {"user_agent": "Mozilla/5.0 Test", "cookies": []}


def _client(release: dict[str, bool]) -> TestClient:
    async def browser(win: Window) -> dict:
        win.waiting("www.iherb.com")
        while not release.get(win.id):
            await asyncio.sleep(0.01)
        return SESSION

    windows = Windows(browser, slots=1)
    windows.start_display = lambda win: None  # type: ignore[method-assign]
    windows.stop_display = lambda win: win.procs.clear()  # type: ignore[method-assign]
    return TestClient(build_app(windows, token=TOKEN, novnc_dir=Path("/nonexistent"), direct_view=False))


def _poll(http: TestClient, window_id: str, until: str) -> None:
    for _ in range(300):
        if http.get(f"/logins/{window_id}", headers=AUTH).json().get("state") == until:
            return
        time.sleep(0.01)
    raise AssertionError(f"window never reached {until}")


def test_every_route_but_health_needs_bearer_and_no_direct_view() -> None:
    with _client({}) as http:
        assert http.get("/health").status_code == 200
        assert http.post("/logins", json={}).status_code == 401
        started = http.post("/logins", json={"layout": "phone"}, headers=AUTH).json()
        _poll(http, started["id"], "waiting")
        assert http.get(f"/view/{started['id']}?t={started['view_token']}").status_code == 401
        with (
            pytest.raises(WebSocketDisconnect),
            http.websocket_connect(f"/logins/{started['id']}/vnc?t={started['view_token']}"),
        ):
            pass


def test_one_slot_single_result_handoff() -> None:
    release: dict[str, bool] = {}
    with _client(release) as http:
        window_id = http.post("/logins", json={}, headers=AUTH).json()["id"]
        assert http.post("/logins", json={}, headers=AUTH).status_code == 503
        assert http.post(f"/logins/{window_id}/result", headers=AUTH).status_code == 409
        release[window_id] = True
        _poll(http, window_id, "signed_in")
        res = http.post(f"/logins/{window_id}/result", headers=AUTH)
        assert res.status_code == 200 and res.json()["user_agent"] == "Mozilla/5.0 Test"
        assert http.post(f"/logins/{window_id}/result", headers=AUTH).status_code == 409
        assert http.post("/logins", json={}, headers=AUTH).status_code == 201


def test_run_browser_locks_window_and_requires_managed_policy(monkeypatch) -> None:
    seen: dict = {}

    async def fake_sign_in(**kwargs):
        seen.update(kwargs)
        kwargs["on_page"]("www.iherb.com")
        return SESSION

    monkeypatch.setattr(login_app, "sign_in", fake_sign_in)
    monkeypatch.setattr(login_app, "policy_installed", lambda: True)
    win = Window("w" * 24, "phone", 1, 0.0, 60.0)
    assert asyncio.run(login_app.run_browser(win)) == SESSION
    assert seen["env"]["DISPLAY"] == ":91"
    assert seen["layout"] == "phone"
    assert seen["channel"] == "chrome"
    assert seen["locked"] is True
    assert seen["on_saving"] == win.saving
    assert win.state == "waiting" and win.host == "www.iherb.com"

    monkeypatch.setattr(login_app, "policy_installed", lambda: False)
    with pytest.raises(login_app.PolicyMissing):
        asyncio.run(login_app.run_browser(Window("w" * 24, "desktop", 1, 0.0, 60.0)))


def test_dockerfile_login_installs_signin_window_policy() -> None:
    dockerfile = (Path(__file__).resolve().parents[1] / "Dockerfile.login").read_text(encoding="utf-8")
    assert "FROM ghcr.io/benjamin-di/mcp-login-base:" in dockerfile
    assert "@sha256:" in dockerfile
    assert "python -m signin_window.browser install-policy" in dockerfile
    assert "USER 1000:1000" in dockerfile


def test_login_url_validation() -> None:
    for bad in ("https://evil.example", "http://iherb-mcp-login:8080/x", "http://user@host:80", "file:///x"):
        with pytest.raises(ConfigError):
            Settings.from_env({"IHERB_LOGIN_URL": bad, "IHERB_LOGIN_TOKEN": "x" * 32})
