"""Tests for persistent UTC budget, pushback pause escalation, and AES-GCM sealed sessions."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from iherb_mcp.errors import IherbError
from iherb_mcp.session import LocalSession, SessionError
from iherb_mcp.state import BLOCK_PAUSE, FIRST_PAUSE, StateStore


def test_budget_exhaustion_and_utc_day_reset(tmp_path: Path) -> None:
    now = [1_700_000_000.0]
    store = StateStore(tmp_path, budget=2, clock=lambda: now[0])
    store.take()
    store.take()
    with pytest.raises(IherbError) as exc_info:
        store.take()
    assert exc_info.value.code == "budget_exhausted"

    # Advance 24 hours -> budget resets
    now[0] += 86_400.0
    store.take()
    assert store.snapshot()["budget"]["used"] == 1


def test_pushback_pause_escalates_on_repeat(tmp_path: Path) -> None:
    now = [1_700_000_000.0]
    store = StateStore(tmp_path, budget=100, clock=lambda: now[0])
    store.pause("cloudflare_challenge")
    with pytest.raises(IherbError) as exc_info:
        store.check_pause()
    assert exc_info.value.code == "blocked"

    # First pause expires after FIRST_PAUSE
    now[0] += FIRST_PAUSE + 1
    store.check_pause()

    # Second pushback within 2 hours escalates to BLOCK_PAUSE
    store.pause("cloudflare_challenge")
    now[0] += FIRST_PAUSE + 10
    with pytest.raises(IherbError) as exc_info:
        store.check_pause()
    assert exc_info.value.code == "blocked"

    now[0] += BLOCK_PAUSE
    store.check_pause()


def test_sealed_session_and_cross_person_aad_isolation(tmp_path: Path) -> None:
    key = os.urandom(32)
    alice_path = tmp_path / "alice" / "session.bin"
    alice = LocalSession(alice_path, person_id="alice", session_key=key)
    gen = alice.write(
        user_agent="Mozilla/5.0 Test",
        cookies=[
            {"name": "ih-preference", "value": "country=HK", "domain": ".iherb.com"},
            {"name": "evil", "value": "x", "domain": ".evil.example"},
        ],
    )
    assert gen == 1
    loaded = alice.load()
    assert loaded is not None
    assert loaded.generation == 1
    assert [c["name"] for c in loaded.cookies] == ["ih-preference"]

    # Raw file on disk must not contain plaintext cookie values
    raw = alice_path.read_bytes()
    assert b"country=HK" not in raw

    # Copying Alice's sealed session file to Bob's identity must fail decryption (AAD mismatch)
    bob = LocalSession(alice_path, person_id="bob", session_key=key)
    with pytest.raises(SessionError):
        bob.load()
