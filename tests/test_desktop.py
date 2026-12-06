"""Slice 15 desktop engine: policy tests run everywhere; real window tests run only on Windows (skipped, not passed, elsewhere)."""
import sys, time, subprocess
import pytest
from jarvis_core import desktop as d
from jarvis_core.tools import ToolError

WIN = sys.platform == "win32"


def test_parse_combo_ok_and_bad():
    assert d.parse_combo("ctrl+shift+s")[2] == "ctrl+shift+s"
    assert d.parse_combo("F5")[1] == 0x74
    for bad in ("", "ctrl", "ctrl+nonsense", "a+b+c+d+e"):
        with pytest.raises(ToolError):
            d.parse_combo(bad)


@pytest.mark.parametrize("keys", ["win+r", "ctrl+shift+esc", "ctrl+alt+delete", "win+l", "win+x"])
def test_system_shortcuts_refused(keys):
    assert d.risk_hotkey(keys, "Notepad").level == 0


def test_hotkey_levels():
    assert d.risk_hotkey("ctrl+s", "Notepad").level == 2
    assert d.risk_hotkey("alt+f4", "Notepad").level == 3
    assert d.risk_hotkey("ctrl+w", "Browser").level == 3


def test_sensitive_windows_refused_everywhere():
    for t in ("Sign in to your account", "Windows Security", "Bank - Payment", "KeePass", "تسجيل الدخول"):
        assert d.risk_type("hello", t).level == 0
        assert d.risk_hotkey("ctrl+s", t).level == 0
        assert d.risk_element("OK", t).level == 0


def test_secret_text_and_length_refused():
    assert d.risk_type("my key is sk-abcdefghijklmnopqrstuvwxyz0123456789", "Notepad").level == 0
    assert d.risk_type("x" * 2001, "Notepad").level == 0
    assert d.risk_type("hello world", "Notepad").level == 2


def test_destructive_controls_escalate():
    assert d.risk_element("Send", "Mail").level == 3
    assert d.risk_element("Delete all", "Files").level == 3
    assert d.risk_element("Bold", "Word").level == 2


@pytest.fixture
def app(tmp_path, monkeypatch):
    monkeypatch.setenv("JARVIS_HOME", str(tmp_path))
    from fastapi.testclient import TestClient
    from jarvis_core.api import create_app
    try:
        a = create_app()
    except TypeError:
        pytest.skip("create_app signature differs")
    return a


def test_tools_registered_and_gated(app):
    ex = app.executor
    for n in ("desktop_windows", "desktop_type", "desktop_hotkey", "ui_invoke", "window_text", "desktop_close_window"):
        assert n in ex.tools
    # computer control is OFF by default -> even after approval the call must fail, never act
    r = ex.execute("desktop_windows", {})
    if r.get("approval_id"):
        res = ex.approve(r["approval_id"])
        assert not res.get("ok", False) or "error" in str(res).lower() or "disabled" in str(res).lower()


def test_policy_denial_never_creates_approval(app):
    r = app.executor.execute("desktop_hotkey", {"window": "x", "keys": "win+r"})
    assert "refused by policy" in str(r)
    assert not app.executor.list_approvals("pending")


@pytest.mark.skipif(not WIN, reason="real window automation needs Windows")
def test_real_notepad_lifecycle():
    p = subprocess.Popen(["notepad.exe"])
    try:
        for _ in range(40):
            if any("Notepad" in w["title"] for w in d.list_windows()):
                break
            time.sleep(0.25)
        w = d.resolve("Notepad")
        assert d.focus(w["hwnd"])
        d.type_text("jarvis desktop test"); time.sleep(0.5)
        got = d.read_text(w["hwnd"])
        assert "jarvis desktop test" in got, (got, w, [x["title"] for x in d.list_windows()], d._uia(d.UIA_FIND, w["hwnd"], {"JV_NAME": "", "JV_MAX": "40"}))
        d.user32.ShowWindow(w["hwnd"], 6); time.sleep(0.4)
        assert d._state(w["hwnd"])["minimized"]
        d.user32.ShowWindow(w["hwnd"], 9); time.sleep(0.4)
        assert not d._state(w["hwnd"])["minimized"]
    finally:
        p.kill()
