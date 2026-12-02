"""Persistent per-account and shared state (delegates to ``mcp-account-kit``)."""

from __future__ import annotations

import time
from collections.abc import Callable
from pathlib import Path

from mcp_account_kit.state import StateStore as _BaseStateStore
from mcp_account_kit.state import iso

from .errors import NEXT_STEP, SIGN_IN_CODES, IherbError

FIRST_PAUSE, BLOCK_PAUSE, PUSHBACK_MEMORY = 5 * 60, 30 * 60, 2 * 3600


class StateStore(_BaseStateStore):
    def __init__(
        self,
        state_dir: Path,
        *,
        budget: int,
        clock: Callable[[], float] = time.time,
        name: str = "state.json",
    ) -> None:
        super().__init__(
            state_dir,
            budget=budget,
            error_factory=IherbError,
            valid_codes=NEXT_STEP,
            service_name="iHerb",
            clock=clock,
            name=name,
            first_pause=FIRST_PAUSE,
            block_pause=BLOCK_PAUSE,
            pushback_memory=PUSHBACK_MEMORY,
            pause_code="blocked",
            budget_code="budget_exhausted",
        )

    def session_proven(self) -> None:
        self.clear_codes(SIGN_IN_CODES)


__all__ = ["BLOCK_PAUSE", "FIRST_PAUSE", "PUSHBACK_MEMORY", "StateStore", "iso"]
