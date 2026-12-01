"""Tests for Connections control/fencing, sign-in proof, subject mode, and build identity."""

from __future__ import annotations

import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from iherb_login.window import LOGIN_URL, html_proves_signed_in
from iherb_mcp import __version__, build_identity
from iherb_mcp.config import ConfigError, Settings
from iherb_mcp.connections import ConnectionControl, Connections, subject_person_id
from iherb_mcp.server import build_accounts


def test_html_proves_signed_in_rejects_anonymous_and_challenges() -> None:
    assert LOGIN_URL.startswith("https://checkout9.iherb.com/account/login/")
    assert html_proves_signed_in("") is False
    assert html_proves_signed_in("<title>Just a moment...</title>") is False
    assert html_proves_signed_in('<a class="iherb-header-signed-out">Sign in</a>') is False
    assert html_proves_signed_in('<a class="iherb-header-signed-out"></a><div class="iherb-header-signed-in">') is False
    assert html_proves_signed_in('<a class="iherb-header-signed-in">My Account</a>') is True
    assert html_proves_signed_in('<script>window.IHR_DL={"userId":"USR123456"};</script>') is True


def test_connection_control_disconnect_and_revision_fencing(tmp_path: Path) -> None:
    ctrl = ConnectionControl(tmp_path)
    assert ctrl.read()["disconnected"] is False
    assert ctrl.read()["revision"] == 0

    assert ctrl.publish(expected_revision=0, generation=1) is True
    assert ctrl.read()["revision"] == 1
    assert ctrl.read()["generation"] == 1

    # Stale revision is refused
    assert ctrl.publish(expected_revision=0, generation=2) is False

    # Disconnect sets durable barrier and bumps revision
    rec = ctrl.disconnect()
    assert rec["disconnected"] is True
    assert rec["revision"] == 2
    assert ctrl.publish(expected_revision=1, generation=2) is False
    assert ctrl.publish(expected_revision=2, generation=2) is True
    assert ctrl.read()["disconnected"] is False


def test_subject_mode_config_and_person_id(tmp_path: Path) -> None:
    key = os.urandom(32)
    with pytest.raises(ConfigError):
        Settings(state_dir=tmp_path, trusted_issuer_header="x-issuer", session_key=key)
    with pytest.raises(ConfigError):
        Settings(
            state_dir=tmp_path,
            trusted_person_header="x-person",
            trusted_issuer_header="x-issuer",
            trusted_subject_header="x-sub",
            session_key=key,
        )
    s = Settings(
        state_dir=tmp_path,
        trusted_issuer_header="x-issuer",
        trusted_subject_header="x-sub",
        trusted_issuers=("https://id.example.test",),
        session_key=key,
    )
    assert s.subject_mode is True
    assert s.people_mode is True
    p1 = subject_person_id("https://id.example.test/", "alice")
    p2 = subject_person_id("https://id.example.test", "alice")
    p3 = subject_person_id("https://id.example.test", "bob")
    assert p1 == p2 and p1 != p3 and p1.startswith("sub-")


def test_connections_authorize_and_on_signed_in(tmp_path: Path) -> None:
    key = os.urandom(32)
    settings = Settings(
        state_dir=tmp_path,
        trusted_person_header="x-fleet-person",
        session_key=key,
        public_url="https://iherb.example.test",
        login_url="http://iherb-mcp-login:8080",
        login_token="t" * 32,
    )
    accounts = build_accounts(settings)

    class FakeAuth:
        config = SimpleNamespace(issuer="https://id.example.test", public_url=settings.public_url)

        def __init__(self, person: str | None) -> None:
            self._person = person

        def identity(self, _conn):
            if self._person is None:
                return None
            return {"subject": self._person, "issuer": "https://id.example.test", "claims": {"person_id": self._person}}

        def routes(self, _prefix: str = "/connections"):
            return []

    class FakeClient:
        pass

    conns = Connections(accounts, auth=FakeAuth("alice"), client=FakeClient())  # type: ignore[arg-type]
    alice_link = SimpleNamespace(context=SimpleNamespace(owner="alice", target="0"))
    bob_link = SimpleNamespace(context=SimpleNamespace(owner="bob", target="0"))

    assert conns.authorize(object(), alice_link, "view") is not None
    assert conns.authorize(object(), bob_link, "view") is None

    msg = conns.on_signed_in(
        alice_link,
        {
            "user_agent": "Mozilla/5.0 Test",
            "cookies": [{"name": "ih-session", "value": "abc", "domain": ".iherb.com"}],
        },
    )
    assert "connected" in msg.lower()
    assert accounts.for_person("alice").status()["signed_in"] is True
    assert ConnectionControl(accounts.person_dir("alice")).read()["revision"] == 1


def test_build_identity_load_and_validation(tmp_path: Path) -> None:
    rev = "a" * 40
    stamp = tmp_path / "build_identity.json"
    stamp.write_text(
        json.dumps({"service": "iherb-mcp", "version": __version__, "source_revision": rev}),
        encoding="utf-8",
    )
    ident = build_identity.load(stamp)
    assert ident.service == "iherb-mcp"
    assert ident.version == __version__
    assert ident.source_revision == rev

    stamp.write_text(json.dumps({"service": "wrong", "version": __version__, "source_revision": rev}), encoding="utf-8")
    with pytest.raises(ValueError):
        build_identity.load(stamp)
