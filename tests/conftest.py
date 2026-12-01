"""Repository-owned pytest configuration: fleet skip-reason ledger and soak xfail hook."""

from __future__ import annotations

import os

import pytest

POSIX_BROWSER_AUTH_SKIP_REASON = "Hosted BrowserAuth sessions require POSIX permissions"

# Committed allowlist of skip reasons permitted in CI. On POSIX, no skips are permitted.
ALLOWED_SKIP_REASONS: frozenset[str] = frozenset()


def allowed_skip_reasons() -> frozenset[str]:
    if os.name != "posix":
        return ALLOWED_SKIP_REASONS | {POSIX_BROWSER_AUTH_SKIP_REASON}
    return ALLOWED_SKIP_REASONS


def soak_xfail_enabled() -> bool:
    raw = os.environ.get("FLEET_SOAK_XFAIL")
    if raw is not None:
        return raw == "1"
    return os.environ.get("FLEET_JENKINS", "").lower() == "true"


def skip_ledger_enforced() -> bool:
    return (
        os.environ.get("FLEET_JENKINS", "").lower() == "true"
        or os.environ.get("GITHUB_ACTIONS", "").lower() == "true"
        or os.environ.get("ENFORCE_SKIP_LEDGER") == "1"
    )


def extract_skip_reason(report: pytest.TestReport) -> str:
    longrepr = report.longrepr
    reason = str(longrepr[2]) if isinstance(longrepr, tuple) and len(longrepr) >= 3 else str(longrepr or "")
    return reason.removeprefix("Skipped: ").strip()


class _SkipLedgerPlugin:
    def __init__(self, config: pytest.Config) -> None:
        self.config = config
        self.unlisted: list[tuple[str, str]] = []

    def pytest_runtest_logreport(self, report: pytest.TestReport) -> None:
        if hasattr(self.config, "workerinput"):
            return
        if not report.skipped or getattr(report, "wasxfail", False):
            return
        reason = extract_skip_reason(report)
        if reason not in allowed_skip_reasons():
            self.unlisted.append((report.nodeid, reason))

    def pytest_sessionfinish(self, session: pytest.Session, exitstatus: int) -> None:
        if hasattr(self.config, "workerinput"):
            return
        if skip_ledger_enforced() and self.unlisted:
            session.exitstatus = pytest.ExitCode.TESTS_FAILED

    def pytest_terminal_summary(
        self,
        terminalreporter: pytest.TerminalReporter,
        exitstatus: int,
        config: pytest.Config,
    ) -> None:
        if hasattr(self.config, "workerinput"):
            return
        if skip_ledger_enforced() and self.unlisted:
            terminalreporter.section("unlisted skips rejected (skip ledger)")
            for nodeid, reason in self.unlisted:
                terminalreporter.write_line(f"UNLISTED SKIP: {nodeid}: {reason!r}")
            terminalreporter.write_line(
                "Add a reviewed reason to ALLOWED_SKIP_REASONS in tests/conftest.py or remove the skip."
            )


def pytest_configure(config: pytest.Config) -> None:
    if not config.pluginmanager.has_plugin("fleet-skip-ledger"):
        config.pluginmanager.register(_SkipLedgerPlugin(config), name="fleet-skip-ledger")


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    if not soak_xfail_enabled():
        return
    soak_xfail = pytest.mark.xfail(
        strict=False,
        reason="soak: promoting after >=5 executed runs across 7 days with 0 xfails",
    )
    for item in items:
        if item.get_closest_marker("soak") is not None:
            item.add_marker(soak_xfail)
