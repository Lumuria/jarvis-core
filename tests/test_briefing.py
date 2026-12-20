import json
import time
from datetime import datetime
import pytest


def _setup(make_app, tz="UTC"):
    app, c = make_app()
    app.briefing.set_config(enabled=True, tz=tz, morning="08:00", evening="18:00")
    sent = []
    app.scheduler.hook = lambda kind, title, body: sent.append((kind, title, body))
    return app, c, sent


def _ts(app, hhmm, day="2026-12-21"):
    return datetime.fromisoformat(f"{day}T{hhmm}:00+00:00").timestamp()


def test_morning_brief_is_made_once_per_day_and_pushed(make_app):
    app, c, sent = _setup(make_app)
    app.calendar.add("Standup", _ts(app, "10:00"), _ts(app, "10:30"), "UTC")
    assert app.briefing.tick(_ts(app, "07:59")) == []                    # before the time: nothing
    assert app.briefing.tick(_ts(app, "08:00:00"[:5])) == ["morning"]
    assert app.briefing.tick(_ts(app, "08:05")) == []                    # never twice the same day
    kinds = [s[0] for s in sent]
    assert kinds == ["brief"] and "Standup" in sent[0][2]
    assert len(app.db.query("SELECT * FROM briefs")) == 1
    assert app.db.query("SELECT kind FROM notifications WHERE kind='brief'")


def test_evening_and_next_day_are_independent(make_app):
    app, c, sent = _setup(make_app)
    assert app.briefing.tick(_ts(app, "18:01")) == ["evening"]
    assert app.briefing.tick(_ts(app, "08:01", "2026-12-22")) == ["morning"]


def test_a_brief_hours_late_is_skipped_not_delivered_as_fresh(make_app):
    app, c, sent = _setup(make_app)
    assert app.briefing.tick(_ts(app, "15:00")) == []                    # PC was off at 08:00; 7 h later it is no longer a morning brief
    assert sent == []


def test_disabled_makes_no_brief_but_still_warns(make_app):
    app, c, sent = _setup(make_app)
    app.briefing.set_config(enabled=False)
    app.calendar.add("Doctor", _ts(app, "09:20"), _ts(app, "10:00"), "UTC")
    made = app.briefing.tick(_ts(app, "09:00"))
    assert made and made[0].startswith("event:") and sent[0][0] == "headsup"


def test_heads_up_for_old_approval_only_once(make_app):
    app, c, sent = _setup(make_app)
    app.briefing.set_config(enabled=False)
    r = app.executor.execute("fs_write", {"path": "z.txt", "content": "x"}, source="user")
    assert r["status"] == "pending_approval"
    now = time.time()
    assert app.briefing.tick(now + 60) == []
    assert len(app.briefing.tick(now + 20 * 60)) == 1
    assert app.briefing.tick(now + 21 * 60) == []
    assert "Waiting for your approval" in sent[-1][2]


def test_push_off_means_no_forwarding(make_app):
    app, c, sent = _setup(make_app)
    app.briefing.set_config(push=False)
    app.briefing.tick(_ts(app, "08:00"))
    assert sent == []
    assert app.db.query("SELECT * FROM briefs")                          # still stored and visible in-app


def test_importance_levels(make_app):
    app, c, sent = _setup(make_app)
    quiet = app.briefing.make("now", _ts(app, "12:00"), store=False)
    assert quiet["importance"] == 0 and "Nothing needs you" in quiet["text"]
    app.calendar.add("Lunch", _ts(app, "13:00"), _ts(app, "14:00"), "UTC")
    assert app.briefing.make("now", _ts(app, "12:00"), store=False)["importance"] == 1


def test_config_validation_and_api(make_app):
    app, c, sent = _setup(make_app)
    assert c.put("/api/briefing/config", json={"morning": "8am"}).status_code == 422
    assert c.put("/api/briefing/config", json={"tz": "Mars/Base"}).status_code == 422
    assert c.put("/api/briefing/config", json={"morning": "07:30", "enabled": True}).json()["morning"] == "07:30"
    r = c.post("/api/briefing/run", json={"kind": "morning"}).json()
    assert r["id"] and r["text"]
    assert c.post("/api/briefing/run", json={"kind": "bogus"}).status_code == 422
    assert c.get("/api/briefing").json()["latest"][0]["kind"] == "morning"


def test_briefing_requires_auth(make_app):
    from fastapi.testclient import TestClient
    app, _ = make_app()
    assert TestClient(app).get("/api/briefing").status_code in (401, 403)


def test_chat_brief_english_and_arabic_and_read_only(make_app):
    app, c, sent = _setup(make_app)
    for msg in ("morning brief", "brief me", "ملخص اليوم"):
        out = json.dumps(c.post("/api/chat", json={"message": msg}).json(), ensure_ascii=False)
        assert ("Calendar" in out) or ("التقويم" in out), (msg, out)
    assert app.db.query("SELECT * FROM approvals") == []                 # read-only: no approval, nothing changed


def test_brief_never_reads_mail(make_app):
    app, c, sent = _setup(make_app)
    t = app.briefing.make("evening", _ts(app, "18:00"), store=False)["text"]
    assert "email_list" not in t
    assert not [a for a in app.db.query("SELECT tool FROM approvals") if a["tool"].startswith("email")]
    # the briefing module itself must not call any email tool
    assert "email_" not in open("jarvis_core/briefing.py", encoding="utf-8").read().replace("does not read email", "")


def test_failing_hook_does_not_break_tick(make_app):
    app, c, sent = _setup(make_app)
    app.scheduler.hook = lambda *a: (_ for _ in ()).throw(RuntimeError("down"))
    assert app.briefing.tick(_ts(app, "08:00")) == ["morning"]
    assert app.db.query("SELECT * FROM briefs")


def test_periodic_failure_is_isolated(make_app):
    app, c, sent = _setup(make_app)
    calls = []
    app.scheduler.periodic.append(lambda: (_ for _ in ()).throw(RuntimeError("x")))
    app.scheduler.periodic.append(lambda: calls.append(1))
    app.scheduler.interval_s = 0.05
    app.scheduler.start()
    time.sleep(0.4)
    app.scheduler.stop()
    assert calls
