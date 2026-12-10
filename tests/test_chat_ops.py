"""Slice 23b - Slices 15-23 reachable from the offline (rule-based) chat. Every action still goes through the ToolExecutor, so approvals,
gates and audit apply exactly as from the Tools tab. No AI model involved (the local assistant is rules, not AI)."""
import json


def say(c, msg):
    return c.post("/api/chat", json={"message": msg}).json()


def test_agenda_and_free_time_in_english_and_arabic(make_app):
    app, c = make_app()
    app.calendar.add("Standup", app.calendar.day_bounds(None)[0] + 600, None, "UTC")      # always inside "today", whatever the wall clock says
    r = say(c, "agenda")
    assert r["handled_by"] == "local" and "Standup" in r["reply"]
    assert say(c, "free time")["reply"]
    assert say(c, "جدولي اليوم")["handled_by"] == "local"


def test_add_event_by_chat_needs_approval_and_nothing_happens_before(make_app):
    app, c = make_app()
    r = say(c, "add event Dentist on 2026-12-20 10:30")
    assert "approval" in r["reply"].lower() and not app.db.one("SELECT 1 FROM events")
    ap = app.executor.list_approvals("pending")[0]
    app.executor.approve(ap["id"], None, "user")
    assert app.db.one("SELECT title FROM events")["title"] == "Dentist"


def test_forget_by_chat_is_level3_and_previewed(make_app):
    app, c = make_app()
    app.memory.add("project codename Falcon is internal", "general")
    r = say(c, "forget Falcon")
    assert "approval" in r["reply"].lower() and app.memory.stats()["total"] == 1
    assert "PERMANENTLY deletes 1" in app.executor.list_approvals("pending")[0]["expected"]
    assert "موافقتك" in say(c, "انسى Falcon")["reply"]


def test_memory_review_by_chat_changes_nothing(make_app):
    app, c = make_app()
    app.memory.add("a fact", "general")
    r = say(c, "review memory")
    assert "Nothing was changed" in r["reply"] and app.memory.stats()["total"] == 1


def test_gated_tools_report_honestly_when_computer_control_is_off(make_app):
    app, c = make_app()
    r = say(c, "list windows")
    assert r["handled_by"] == "local"
    assert "approval" in r["reply"].lower() or "couldn't do that" in r["reply"].lower()     # gate off -> refused honestly, never silently run
    assert not json.dumps(r).count("Traceback")


def test_email_status_by_chat_is_honest(make_app):
    app, c = make_app()
    assert "not connected" in say(c, "email status")["reply"]


def test_find_files_by_chat(make_app, settings):
    app, c = make_app()
    (settings.sandbox_roots[0] / "report-2026.txt").write_text("x")
    r = say(c, "find file report")
    assert "report-2026" in r["reply"]


def test_unrelated_text_is_not_hijacked(make_app):
    app, c = make_app()
    r = say(c, "forgetting is natural, tell me a story")
    assert "approval" not in r["reply"].lower()
