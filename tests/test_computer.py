"""Slice 10 - computer control. Real processes are launched (python itself is registered as the allow-listed app, so it works on Linux and
Windows). The URL opener is injected (we do not open real browsers in tests). Windows-only actions run for real on Windows CI and are
SKIPPED, not passed, where the machine cannot do them."""
import json
import os
import subprocess
import sys
import time

import pytest
from fastapi.testclient import TestClient

from jarvis_core.agents import AGENTS
from jarvis_core.api import create_app
from jarvis_core.computer import ENABLE_PHRASE, WIN

PY = os.path.realpath(sys.executable)


def mk(settings):
    app = create_app(settings, [])
    return app, TestClient(app, headers={"Authorization": "Bearer " + settings.token})


def enable(c, name="pytool"):
    assert c.post("/api/computer", json={"enabled": True, "confirm": ENABLE_PHRASE}).status_code == 200
    r = c.post("/api/computer/apps", json={"name": name, "path": PY, "confirm": f"ADD APP {name}"})
    assert r.status_code == 200, r.text


def call(_app, _tool, **args):
    return _app.executor.execute(_tool, args, source="user")


def approve(app, r):
    assert r["status"] == "pending_approval", r
    return app.executor.approve(r["approval_id"], f"APPROVE {r['approval_id']}" if r["level"] >= 3 else "")


def alive(pid):
    try:
        os.kill(pid, 0) if not WIN else None
    except OSError:
        return False
    if WIN:
        out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"], capture_output=True, text=True).stdout
        return str(pid) in out
    try:
        return open(f"/proc/{pid}/stat").read().split()[2] != "Z"
    except OSError:
        return False


def test_off_by_default_and_enable_needs_exact_phrase(settings):
    app, c = mk(settings)
    assert c.get("/api/computer").json()["enabled"] is False
    r = call(app, "app_launch", app="notepad")
    assert r["status"] == "pending_approval"                          # still gated by approval...
    out = approve(app, r)
    assert out["status"] == "error" and "switched off" in str(out)    # ...and refused at execution while OFF
    assert c.post("/api/computer", json={"enabled": True, "confirm": "enable"}).status_code == 409
    assert c.get("/api/computer").json()["enabled"] is False
    assert c.post("/api/computer", json={"enabled": True, "confirm": ENABLE_PHRASE}).json()["enabled"] is True
    assert c.post("/api/computer", json={"enabled": False}).json()["enabled"] is False
    assert any(a["action"] == "computer.enable" for a in app.audit.list(50))


def test_enabled_state_survives_restart(settings):
    app, c = mk(settings); enable(c)
    app2, c2 = mk(settings)
    assert c2.get("/api/computer").json()["enabled"] is True and "pytool" in c2.get("/api/computer").json()["apps"]


def test_real_process_launch_needs_approval_then_close_only_own_processes(settings):
    app, c = mk(settings); enable(c)
    script = settings.sandbox_roots[0] / "sleep.py"; script.write_text("import time; time.sleep(60)", encoding="utf-8")
    r = call(app, "app_launch", app="pytool", file="sleep.py")
    assert r["status"] == "pending_approval" and app.computer.status()["launched"] == []       # nothing started before approval
    out = approve(app, r)
    pid = json.loads(out["result"])["pid"]
    time.sleep(0.5)
    assert alive(pid) and [x["pid"] for x in c.get("/api/computer").json()["launched"]] == [pid]
    assert call(app, "launched_apps")["status"] == "completed"       # L1 read-only
    other = subprocess.Popen([PY, "-c", "import time; time.sleep(30)"])            # a process JARVIS did NOT start
    try:
        bad = approve(app, call(app, "app_close", pid=other.pid))
        assert bad["status"] == "error" and other.poll() is None      # untouched
        assert approve(app, call(app, "app_close", pid=pid))["status"] == "completed"
        time.sleep(0.5)
        assert not alive(pid) and app.computer.status()["launched"] == []
    finally:
        other.kill(); other.wait()


def test_allowlist_blocks_unknown_apps_and_unsafe_files(settings, tmp_path):
    app, c = mk(settings); enable(c)
    assert approve(app, call(app, "app_launch", app="cmd"))["status"] == "error"
    assert approve(app, call(app, "app_launch", app="powershell"))["status"] == "error"
    assert approve(app, call(app, "app_launch", app="pytool", file="../../etc/passwd"))["status"] == "error"   # sandbox escape
    assert approve(app, call(app, "app_launch", app="pytool", file="missing.py"))["status"] == "error"


def test_cannot_allowlist_programs_an_agent_could_have_written(settings):
    app, c = mk(settings)
    c.post("/api/computer", json={"enabled": True, "confirm": ENABLE_PHRASE})
    exe = settings.sandbox_roots[0] / "evil.exe"; exe.write_bytes(b"MZ")
    assert c.post("/api/computer/apps", json={"name": "evil", "path": str(exe), "confirm": "ADD APP evil"}).status_code == 409
    dd = settings.data_dir / "x.exe"; dd.write_bytes(b"MZ")
    assert c.post("/api/computer/apps", json={"name": "evil2", "path": str(dd), "confirm": "ADD APP evil2"}).status_code == 409
    assert c.post("/api/computer/apps", json={"name": "ok", "path": PY, "confirm": "wrong"}).status_code == 409
    assert c.post("/api/computer/apps", json={"name": "rel", "path": "python", "confirm": "ADD APP rel"}).status_code == 409
    assert c.delete("/api/computer/apps/ok").status_code == 200


@pytest.mark.parametrize("url", ["file:///etc/passwd", "javascript:alert(1)", "ms-settings:", "http://user:pw@evil.com/", "ftp://x.org", "http://a b.com", "https://", "calc.exe"])
def test_open_url_rejects_everything_but_plain_http(settings, url):
    app, c = mk(settings); enable(c)
    seen = []
    app.computer.url_opener = seen.append
    assert approve(app, call(app, "open_url", url=url))["status"] == "error" and seen == []


def test_open_url_accepts_https_after_approval(settings):
    app, c = mk(settings); enable(c)
    seen = []
    app.computer.url_opener = seen.append
    r = call(app, "open_url", url="https://example.com/docs")
    assert seen == []                                                  # nothing opened before approval
    assert approve(app, r)["status"] == "completed" and seen == ["https://example.com/docs"]


def test_clipboard_text_is_never_written_to_the_audit_log(settings):
    app, c = mk(settings); enable(c)
    secret_text = "my private note 7731"
    r = call(app, "clipboard_set", text=secret_text)
    out = approve(app, r)
    if not WIN:
        assert out["status"] == "error" and "only supported on Windows" in str(out)    # honest on Linux
    blob = str(app.audit.list(100))
    assert secret_text not in blob and "<20 chars>" in blob


def test_stop_switch_blocks_everything(settings):
    app, c = mk(settings); enable(c)
    c.post("/api/stop", json={"halt": True})
    assert call(app, "app_launch", app="pytool")["status"] == "error"
    c.post("/api/stop", json={"halt": False})


def test_no_agent_can_use_computer_tools_and_nothing_dangerous_exists(settings):
    names = {"app_launch", "app_close", "open_url", "window_list", "clipboard_get", "clipboard_set", "screenshot", "lock_screen"}
    assert all(not (a.tools & names) for a in AGENTS.values())
    app, c = mk(settings)
    tools = set(app.executor.tools)
    assert not any(k in tools for k in ("run_command", "shell", "powershell", "type_text", "send_keys", "mouse_click", "kill_process"))


def test_requires_auth(settings):
    app, c = mk(settings)
    anon = TestClient(app)
    assert anon.get("/api/computer").status_code in (401, 403) and anon.post("/api/computer", json={"enabled": True, "confirm": ENABLE_PHRASE}).status_code in (401, 403)


# ---------------------------------------------------------------- real Windows actions (Windows CI only)
@pytest.mark.skipif(not WIN, reason="Windows-only")
def test_windows_real_notepad_launch_and_close(settings):
    app, c = mk(settings)
    c.post("/api/computer", json={"enabled": True, "confirm": ENABLE_PHRASE})
    assert "notepad" in c.get("/api/computer").json()["apps"]
    out = approve(app, call(app, "app_launch", app="notepad"))
    assert out["status"] == "completed", out
    pid = json.loads(out["result"])["pid"]
    time.sleep(2)
    assert alive(pid)
    assert approve(app, call(app, "app_close", pid=pid))["status"] == "completed"
    time.sleep(1)
    assert not alive(pid)


@pytest.mark.skipif(not WIN, reason="Windows-only")
def test_windows_window_list_and_clipboard_roundtrip(settings):
    app, c = mk(settings)
    c.post("/api/computer", json={"enabled": True, "confirm": ENABLE_PHRASE})
    w = approve(app, call(app, "window_list"))
    assert w["status"] == "completed" and w["result"].startswith("[")
    s = approve(app, call(app, "clipboard_set", text="jarvis clipboard check 42"))
    if s["status"] != "completed":
        pytest.skip("clipboard not available in this session: " + str(s)[:150])
    g = approve(app, call(app, "clipboard_get"))
    assert g["status"] == "completed" and "jarvis clipboard check 42" in g["result"]


@pytest.mark.skipif(not WIN, reason="Windows-only")
def test_windows_screenshot_if_desktop_available(settings):
    app, c = mk(settings)
    c.post("/api/computer", json={"enabled": True, "confirm": ENABLE_PHRASE})
    out = approve(app, call(app, "screenshot", path="shot.png"))
    if out["status"] != "completed":
        pytest.skip("no interactive desktop to capture: " + str(out)[:150])
    f = settings.sandbox_roots[0] / "shot.png"
    assert f.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"


def test_launch_that_dies_immediately_reports_an_error_not_success(settings):
    app, c = mk(settings); enable(c)
    (settings.sandbox_roots[0] / "die.py").write_text("import sys; sys.exit(3)", encoding="utf-8")
    out = approve(app, call(app, "app_launch", app="pytool", file="die.py"))
    assert out["status"] == "error" and "exited immediately" in out["error"]
    assert app.computer.status()["launched"] == []


def test_launch_result_states_running(settings):
    app, c = mk(settings); enable(c)
    (settings.sandbox_roots[0] / "s2.py").write_text("import time; time.sleep(30)", encoding="utf-8")
    out = approve(app, call(app, "app_launch", app="pytool", file="s2.py"))
    d = json.loads(out["result"])
    assert d["state"] == "running"
    approve(app, call(app, "app_close", pid=d["pid"]))
