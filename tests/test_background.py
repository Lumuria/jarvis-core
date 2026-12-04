"""REAL-PROCESS tests: these start the actual `python -m jarvis_core --background` program (real HTTP server, real scheduler thread,
real SQLite files), kill it hard like a crash/power loss, and start it again. They run on Linux and on the Windows CI runner.
Nothing here is mocked except that time is real (waits of a few seconds)."""
import json
import os
import socket
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest

from jarvis_core.config import Settings

ROOT = Path(__file__).resolve().parents[1]


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0)); return s.getsockname()[1]


class Proc:
    def __init__(self, data: Path, port: int | None = None):
        self.data, self.port = data, port or free_port()
        env = {**os.environ, "JARVIS_DATA_DIR": str(data), "JARVIS_PORT": str(self.port), "PYTHONUNBUFFERED": "1", "PYTHONIOENCODING": "utf-8"}
        self.p = subprocess.Popen([sys.executable, "-m", "jarvis_core", "--background"], cwd=ROOT, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        self.base = f"http://127.0.0.1:{self.port}"

    def token(self):
        return (self.data / "admin.token").read_text(encoding="utf-8").strip()

    def wait_ready(self, timeout=40):
        end = time.time() + timeout
        while time.time() < end:
            if self.p.poll() is not None:
                raise AssertionError("process exited early: " + (self.p.stdout.read() or b"").decode("utf-8", "replace")[-500:])
            try:
                if httpx.get(self.base + "/api/status", headers=self.h(), timeout=2).status_code == 200:
                    return self
            except (httpx.HTTPError, OSError):      # server or token file not there yet
                pass
            time.sleep(0.3)
        raise AssertionError("server did not become ready")

    def h(self): return {"Authorization": "Bearer " + self.token()}
    def get(self, path, **kw): return httpx.get(self.base + path, headers=self.h(), timeout=10, **kw).json()
    def post(self, path, body=None, **kw): return httpx.post(self.base + path, headers=self.h(), json=body, timeout=10, **kw)

    def kill(self):
        self.p.kill(); self.p.wait(timeout=15)
        if self.p.stdout: self.p.stdout.close()


def notes(pr, kinds=("reminder", "reminder_missed")):
    return [n for n in pr.get("/api/notifications?all=true") if n["kind"] in kinds]


def wait_for(pred, timeout=45):
    end = time.time() + timeout
    while time.time() < end:
        r = pred()
        if r:
            return r
        time.sleep(0.5)
    return None


@pytest.fixture
def data(tmp_path):
    d = tmp_path / "data"; d.mkdir(); return d


def test_real_process_fires_reminder_in_background_thread(data):
    a = Proc(data).wait_ready()
    try:
        a.post("/api/reminders", {"title": "real process reminder", "in_minutes": 0.1})
        got = wait_for(lambda: notes(a))
        assert got and got[0]["title"] == "real process reminder" and got[0]["kind"] == "reminder"
        assert "in-app" in got[0]["delivery"]
        assert (data / "jarvis.log").exists() and "starting pid=" in (data / "jarvis.log").read_text(encoding="utf-8")
    finally:
        a.kill()


def test_hard_kill_then_restart_delivers_once_and_never_twice(data):
    a = Proc(data).wait_ready()
    rid = a.post("/api/reminders", {"title": "survive crash", "in_minutes": 30}).json()["id"]
    a.kill()                                                             # crash / power loss
    s = Settings(data_dir=data, sandbox_roots=[data], token="x" * 40)
    con = sqlite3.connect(s.db_path); con.execute("UPDATE reminders SET due_ts=? WHERE id=?", (time.time() - 3600, rid)); con.commit(); con.close()   # it came due 1h ago while JARVIS was down
    b = Proc(data).wait_ready()
    try:
        got = wait_for(lambda: notes(b))
        assert got and len(got) == 1 and got[0]["kind"] == "reminder_missed" and "MISSED" in got[0]["body"]
        b.kill()
        c = Proc(data).wait_ready()
        try:
            time.sleep(7)                                                # more than one scheduler tick
            assert len(notes(c)) == 1                                    # no duplicate after another restart
        finally:
            c.kill()
    finally:
        if b.p.poll() is None: b.kill()


def test_future_reminder_survives_kill_and_still_fires(data):
    a = Proc(data).wait_ready()
    a.post("/api/reminders", {"title": "later", "in_minutes": 0.25})     # 15 s
    a.kill()
    b = Proc(data).wait_ready()
    try:
        got = wait_for(lambda: notes(b), timeout=60)
        assert got and got[0]["title"] == "later" and got[0]["kind"] == "reminder"
    finally:
        b.kill()


def test_second_instance_refused_and_lock_survives_crash(data):
    a = Proc(data).wait_ready()
    try:
        b = Proc(data)                                                   # same data folder, different port
        out = b.p.communicate(timeout=30)[0].decode("utf-8", "replace")
        assert b.p.returncode == 3 and "already running" in out
        assert a.get("/api/status")                                      # first one unaffected
    finally:
        a.kill()
    c = Proc(data).wait_ready()                                          # lock died with the killed process: no stale-lock problem
    c.kill()


def test_two_instances_on_different_data_folders_are_independent(tmp_path):
    a, b = Proc(tmp_path / "a").wait_ready(), Proc(tmp_path / "b").wait_ready()
    try:
        assert a.get("/api/status") and b.get("/api/status")
    finally:
        a.kill(); b.kill()


def test_test_notification_endpoint_reports_channels_honestly(data):
    a = Proc(data).wait_ready()
    try:
        r = a.post("/api/system/test-notification").json()
        assert r["in_app"] is True
        if os.name == "nt":
            assert r["windows_toast"] in (True, False) and r["detail"]
        else:
            assert r["windows_toast"] is None and "only exists in the Windows app" in r["detail"]    # never claims a toast off Windows
        assert any(n["kind"] == "test" for n in a.get("/api/notifications?all=true"))
    finally:
        a.kill()


@pytest.mark.skipif(os.name != "nt", reason="uses the real Windows registry and the real start-up command")
def test_registered_startup_command_really_starts_jarvis(data):
    """Register the Run entry (test-named), then execute the EXACT string Windows would run at login and check JARVIS serves."""
    from jarvis_core.startup import StartupManager
    m = StartupManager(name="JARVIS_TEST_LAUNCH")
    port = free_port()
    try:
        cmd = m.enable()["command"]
        env = {**os.environ, "JARVIS_DATA_DIR": str(data), "JARVIS_PORT": str(port)}
        p = subprocess.Popen(cmd, shell=True, cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            base = f"http://127.0.0.1:{port}"
            ok = wait_for(lambda: _status(base, data), timeout=60)
            assert ok, "the registered start-up command did not bring JARVIS up"
            assert (data / "jarvis.log").exists()
        finally:
            subprocess.run(["taskkill", "/PID", str(p.pid), "/T", "/F"], capture_output=True)
    finally:
        m.disable()
    assert m.status()["enabled"] is False


def _status(base, data):
    try:
        tok = (data / "admin.token").read_text(encoding="utf-8").strip()
        return httpx.get(base + "/api/status", headers={"Authorization": "Bearer " + tok}, timeout=2).status_code == 200
    except (httpx.HTTPError, OSError):
        return False
