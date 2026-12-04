"""Reminder scheduler: persistence across restarts, missed handling, duplicates, recurrence, snooze, Windows start-up.
Time is controlled with an injected clock (that is a test device, not a mock of the feature). The Windows registry test
uses the REAL registry and only runs on Windows (it runs in the GitHub Actions windows-latest job)."""
import os
import time

import pytest
from fastapi.testclient import TestClient

from jarvis_core.api import create_app
from jarvis_core.config import Settings
from jarvis_core.scheduler import MISSED_AFTER_S, Scheduler, next_due, parse_when
from jarvis_core.startup import StartupManager, command

T0 = 1_800_000_000.0   # fixed "now"


class Clock:
    def __init__(self, t=T0): self.t = t
    def __call__(self): return self.t


class FakeNotifier:
    def __init__(self, ok=True): self.sent, self.ok = [], ok
    def available(self): return True
    def notify(self, title, body):
        self.sent.append((title, body)); return self.ok, "x"


def new_app(settings, clock=None, notifier=None):
    app = create_app(settings, [])
    if clock:
        app.scheduler.clock = clock
    if notifier:
        app.scheduler.notifier = notifier
    return app, TestClient(app, headers={"Authorization": "Bearer " + settings.token})


def test_fires_once_when_due_not_before(settings):
    clk, n = Clock(), FakeNotifier()
    app, c = new_app(settings, clk, n)
    r = c.post("/api/reminders", json={"title": "stretch", "in_minutes": 10}).json()
    clk.t = T0 + 599; assert app.scheduler.tick() == [] and n.sent == []
    clk.t = T0 + 601; f = app.scheduler.tick()
    assert len(f) == 1 and f[0]["id"] == r["id"] and not f[0]["missed"] and len(n.sent) == 1
    assert app.scheduler.tick() == [] and len(n.sent) == 1          # ticking again never re-fires
    assert app.scheduler.get(r["id"])["status"] == "fired"
    note = c.get("/api/notifications").json()
    assert len(note) == 1 and note[0]["title"] == "stretch" and note[0]["kind"] == "reminder"


def test_survives_restart_future_reminder_still_fires(settings):
    clk = Clock(); app, c = new_app(settings, clk)
    rid = c.post("/api/reminders", json={"title": "call Sam", "in_minutes": 30}).json()["id"]
    app.scheduler.stop()
    clk2 = Clock(T0 + 600)              # "restart" 10 minutes later: brand new app, same data folder
    app2, c2 = new_app(settings, clk2)
    assert [r["id"] for r in c2.get("/api/reminders").json()] == [rid]
    assert app2.scheduler.tick() == []
    clk2.t = T0 + 1801; assert [f["id"] for f in app2.scheduler.tick()] == [rid]


def test_restart_after_due_time_reports_missed_exactly_once(settings):
    clk = Clock(); app, c = new_app(settings, clk)
    rid = c.post("/api/reminders", json={"title": "pay rent", "in_minutes": 5}).json()["id"]
    clk2 = Clock(T0 + 3 * 3600)         # app was closed for 3 hours
    app2, c2 = new_app(settings, clk2)
    f = app2.scheduler.tick()
    assert len(f) == 1 and f[0]["missed"] is True
    n = c2.get("/api/notifications").json()
    assert n[0]["kind"] == "reminder_missed" and "MISSED" in n[0]["body"]
    app3, c3 = new_app(settings, Clock(T0 + 4 * 3600))      # another restart: must not fire again
    assert app3.scheduler.tick() == [] and len(c3.get("/api/notifications", params={"all": True}).json()) == 1


def test_duplicate_occurrence_is_blocked_by_database(settings):
    clk = Clock(); app, c = new_app(settings, clk)
    rid = c.post("/api/reminders", json={"title": "x", "in_minutes": 1}).json()["id"]
    clk.t = T0 + 61; assert len(app.scheduler.tick()) == 1
    app.db.execute("UPDATE reminders SET status='pending', due_ts=? WHERE id=?", (T0 + 60, rid))   # simulate a crash/replay of the same occurrence
    assert app.scheduler.tick() == []
    assert len(app.db.query("SELECT * FROM reminder_fires WHERE reminder_id=?", (rid,))) == 1
    assert len(c.get("/api/notifications", params={"all": True}).json()) == 1


def test_start_does_recovery_tick(settings):
    clk = Clock(); app, c = new_app(settings, clk)
    c.post("/api/reminders", json={"title": "late", "in_minutes": 1})
    clk.t = T0 + 7200
    app.scheduler.start(); app.scheduler.stop()
    assert len(c.get("/api/notifications").json()) == 1


def test_background_thread_really_fires(settings):
    app, c = new_app(settings)           # real clock, real thread
    app.scheduler.interval_s = 0.05
    app.scheduler.add("now-ish", time.time() + 0.3)
    app.scheduler.start()
    for _ in range(60):
        if c.get("/api/notifications").json():
            break
        time.sleep(0.1)
    app.scheduler.stop()
    assert c.get("/api/notifications").json()[0]["title"] == "now-ish"


def test_daily_weekly_monthly_recurrence(settings):
    clk = Clock(); app, c = new_app(settings, clk)
    rid = c.post("/api/reminders", json={"title": "standup", "in_minutes": 1, "recurrence": "daily", "tz": "UTC"}).json()["id"]
    clk.t = T0 + 61; app.scheduler.tick()
    r = app.scheduler.get(rid)
    assert r["status"] == "pending" and r["due_ts"] == T0 + 60 + 86400
    clk.t = T0 + 5 * 86400; f = app.scheduler.tick()                 # 5 days later: one (missed) alert, next due in the future
    assert len(f) == 1 and app.scheduler.get(rid)["due_ts"] > clk.t
    assert next_due(T0, "weekly", "UTC", T0 + 1) == T0 + 7 * 86400
    jan31 = 1_769_817_600.0   # 2026-01-31 00:00 UTC
    from datetime import datetime, timezone
    assert datetime.fromtimestamp(next_due(jan31, "monthly", "UTC", jan31 + 1), timezone.utc).strftime("%m-%d") == "02-28"


def test_recurrence_respects_timezone_dst(settings):
    zi = pytest.importorskip("zoneinfo"); pytest.importorskip("tzdata")
    from datetime import datetime
    tz = zi.ZoneInfo("Europe/Berlin")
    due = datetime(2026, 3, 28, 9, 0, tzinfo=tz).timestamp()          # day before DST starts
    nxt = datetime.fromtimestamp(next_due(due, "daily", "Europe/Berlin", due + 1), tz)
    assert (nxt.day, nxt.hour) == (29, 9)                              # still 09:00 local although the UTC offset changed


def test_snooze_edit_done_delete(settings):
    clk = Clock(); app, c = new_app(settings, clk)
    rid = c.post("/api/reminders", json={"title": "a", "in_minutes": 1}).json()["id"]
    clk.t = T0 + 61; app.scheduler.tick()
    s = c.post(f"/api/reminders/{rid}/snooze", params={"minutes": 15}).json()
    assert s["status"] == "pending" and s["due_ts"] == clk.t + 900
    clk.t += 901; assert len(app.scheduler.tick()) == 1                # fires again after snooze (a new occurrence)
    e = c.patch(f"/api/reminders/{rid}", json={"title": "b", "in_minutes": 60}).json()
    assert e["title"] == "b" and e["status"] == "pending"
    assert c.post(f"/api/reminders/{rid}/done").json()["status"] == "done"
    assert app.scheduler.list() == [] and len(app.scheduler.list(include_closed=True)) == 1
    assert c.delete(f"/api/reminders/{rid}").status_code == 200 and c.delete(f"/api/reminders/{rid}").status_code == 404


def test_validation(settings):
    app, c = new_app(settings)
    assert c.post("/api/reminders", json={"title": "x"}).status_code == 422                       # no time
    assert c.post("/api/reminders", json={"in_minutes": 5}).status_code == 422                    # no text
    assert c.post("/api/reminders", json={"title": "x", "in_minutes": 5, "recurrence": "every:5"}).status_code == 422
    assert c.post("/api/reminders", json={"title": "x", "in_minutes": 5, "tz": "Mars/Base"}).status_code == 422
    assert c.post("/api/reminders", json={"title": "x", "due": "garbage"}).status_code == 422
    assert c.post("/api/reminders", json={"title": "x", "due": "2026-12-05T09:00", "tz": "+03:00"}).status_code == 200


def test_notifier_failure_is_recorded_not_hidden(settings):
    clk, n = Clock(), FakeNotifier(ok=False)
    app, c = new_app(settings, clk, n)
    app.scheduler.add("x", T0 + 1); clk.t = T0 + 5; app.scheduler.tick()
    d = c.get("/api/notifications").json()[0]["delivery"]
    assert "failed" in d and "in-app" in d


def test_requires_auth(settings):
    app, _ = new_app(settings)
    assert TestClient(app).get("/api/reminders").status_code in (401, 403)


# ---- natural language
@pytest.mark.parametrize("text,delta", [("in 10 minutes to stretch", 600), ("in an hour", 3600), ("in 2 days", 172800), ("بعد 5 دقائق اشرب", 300), ("in half an hour", 1800)])
def test_parse_relative(text, delta):
    due, _ = parse_when(text, T0); assert due == T0 + delta


def test_parse_absolute_and_tomorrow():
    from datetime import datetime
    tz = "UTC"
    d, _ = parse_when("tomorrow at 9:30 pm to x", T0, tz)
    dt = datetime.fromtimestamp(d, __import__("datetime").timezone.utc); assert (dt.hour, dt.minute) == (21, 30) and d > T0
    d2, _ = parse_when("at 5am", T0, tz); assert d2 > T0 and d2 - T0 <= 86400
    assert parse_when("at 25:00", T0, tz) is None and parse_when("no time here", T0) is None


def test_chat_sets_real_reminder(settings):
    app, c = new_app(settings)
    r = c.post("/api/chat", json={"message": "remind me in 10 minutes to drink water"}).json()
    assert "Reminder #1 set" in r["reply"] and "drink water" in r["reply"]
    rem = app.scheduler.list()
    assert len(rem) == 1 and rem[0]["title"] == "drink water" and 500 < rem[0]["due_ts"] - time.time() < 700
    r2 = c.post("/api/chat", json={"message": "ذكرني بعد 5 دقائق اشرب ماي"}).json()
    assert "ضبطت التذكير" in r2["reply"] and len(app.scheduler.list()) == 2


def test_capability_is_honest(settings):
    app, c = new_app(settings)
    from jarvis_core.capabilities import probe
    caps = {x["id"]: x for x in probe(app)}
    assert caps["reminders"]["status"] == "partial"                    # scheduler not started in this process -> not claimed operational
    app.scheduler.interval_s = 5; app.scheduler.start()
    try:
        caps = {x["id"]: x for x in probe(app)}
        assert caps["reminders"]["status"] == "operational"
    finally:
        app.scheduler.stop()


# ---- Windows start-up registration
class FakeReg:
    HKEY_CURRENT_USER, KEY_READ, KEY_SET_VALUE, REG_SZ = 1, 2, 3, 4
    def __init__(self): self.v = {}
    def OpenKey(self, *a): return self
    CreateKeyEx = OpenKey
    def __enter__(self): return self
    def __exit__(self, *a): return False
    def SetValueEx(self, k, name, _, typ, val): self.v[name] = val
    def QueryValueEx(self, k, name):
        if name not in self.v: raise OSError
        return self.v[name], 1
    def DeleteValue(self, k, name):
        if name not in self.v: raise OSError
        del self.v[name]


def test_startup_manager_logic_with_fake_registry():
    m = StartupManager(FakeReg())
    assert m.status()["enabled"] is False
    st = m.enable(); assert st["enabled"] and st["command"] == command() and "--background" in st["command"] and st["matches_this_install"]
    assert m.disable()["enabled"] is False and m.disable()["enabled"] is False


def test_startup_unsupported_off_windows():
    if os.name == "nt":
        pytest.skip("Windows")
    m = StartupManager(); assert m.status()["supported"] is False
    assert m.enable()["enabled"] is False


def test_startup_endpoint_off_windows(settings):
    if os.name == "nt":
        pytest.skip("Windows")
    app, c = new_app(settings)
    assert c.get("/api/system/startup").json()["supported"] is False
    assert c.post("/api/system/startup", params={"enable": True}).status_code == 409


@pytest.mark.skipif(os.name != "nt", reason="uses the real Windows registry")
def test_real_windows_registry_roundtrip():
    m = StartupManager(name="JARVIS_TEST_ENTRY")
    try:
        assert m.status()["enabled"] is False
        assert m.enable()["enabled"] is True and m.status()["matches_this_install"] is True
    finally:
        m.disable()
    assert m.status()["enabled"] is False
