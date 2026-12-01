"""Static & runtime safety boundary for ``iherb_login`` (built on ``signin-window``).

Verifies that no click, keystroke, fill, or form automation exists in ``src/iherb_login/``, that only ``iherb.com``
hosts may be navigated at top level, that local launches filter SwiftShader while hosted launches lock the window,
and that the managed Chrome policy check is enforced.
"""

from __future__ import annotations

import ast
import asyncio
import sys
import types
from pathlib import Path

from iherb_login import app as login_app
from iherb_login import window

LOGIN_DIR = Path(__file__).resolve().parents[1] / "src" / "iherb_login"
INPUT_CALLS = {
    "click",
    "dblclick",
    "tap",
    "fill",
    "type",
    "press",
    "press_sequentially",
    "check",
    "uncheck",
    "select_option",
    "set_input_files",
    "set_checked",
    "dispatch_event",
    "drag_to",
    "focus",
    "hover",
    "insert_text",
    "down",
    "up",
    "move",
    "wheel",
}


def test_login_service_never_automates_page_input() -> None:
    for path in sorted(LOGIN_DIR.glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Attribute):
                assert node.attr not in ("keyboard", "mouse", "touchscreen"), f"{node.attr} in {path.name}"
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                assert node.func.attr not in INPUT_CALLS, f".{node.func.attr}() in {path.name}"


def test_window_allows_only_iherb_documents() -> None:
    assert window.DOCUMENT_HOSTS == ("iherb.com",)
    assert window.allowed_document("https://www.iherb.com/")
    assert window.allowed_document("https://hk.iherb.com/search?kw=vitamin")
    for bad in (
        "http://www.iherb.com/",
        "https://iherb.com.evil.example/",
        "https://evil.example/",
        "https://eviliherb.com/",
        "javascript:alert(1)",
        "file:///etc/passwd",
    ):
        assert not window.allowed_document(bad), bad


def test_layouts_and_swiftshader_handling(monkeypatch, tmp_path: Path) -> None:
    assert window.LAYOUTS["phone"] == {"size": (500, 900), "user_agent": None}
    assert window.LAYOUTS["desktop"] == {"size": (1280, 860), "user_agent": None}

    calls: list[dict] = []

    class StopLaunch(RuntimeError):
        pass

    class FakeChromium:
        async def launch_persistent_context(self, profile, **kwargs):
            calls.append({"profile": profile, **kwargs})
            raise StopLaunch()

    class FakePlaywright:
        chromium = FakeChromium()

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

    fake_pkg = types.ModuleType("patchright")
    fake_async = types.ModuleType("patchright.async_api")
    fake_async.async_playwright = FakePlaywright  # type: ignore[attr-defined]
    fake_pkg.async_api = fake_async  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "patchright", fake_pkg)
    monkeypatch.setitem(sys.modules, "patchright.async_api", fake_async)

    try:
        asyncio.run(window.sign_in(profile=str(tmp_path / "local"), layout="desktop"))
    except StopLaunch:
        pass
    try:
        asyncio.run(
            window.sign_in(
                profile=str(tmp_path / "hosted"),
                layout="phone",
                channel="chrome",
                extra_args=("--window-position=0,0", "--enable-unsafe-swiftshader"),
                locked=True,
            )
        )
    except StopLaunch:
        pass

    assert len(calls) == 2
    local_call, hosted_call = calls
    assert "--enable-unsafe-swiftshader" not in local_call["args"]
    assert "--enable-unsafe-swiftshader" in (local_call["ignore_default_args"] or ())
    assert "--enable-unsafe-swiftshader" in hosted_call["args"]
    assert hosted_call["ignore_default_args"] is None
    assert hosted_call["channel"] == "chrome"


def test_chrome_policy_check_uses_signin_window(tmp_path: Path, monkeypatch) -> None:
    from signin_window.browser import install_policy

    chrome_dir = tmp_path / "chrome"
    monkeypatch.setattr(login_app, "CHROME_POLICY_DIR", chrome_dir)
    assert login_app.policy_installed() is False
    install_policy((chrome_dir,))
    assert login_app.policy_installed() is True
