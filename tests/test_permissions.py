"""Slice 15 - risk-based classification and scoped session approvals (extends the L1/L2/L3 system; nothing is weakened)."""
import time

import pytest
from fastapi.testclient import TestClient

from jarvis_core.api import create_app
from jarvis_core.tools import Risk, Tool


def mk(settings):
    app = create_app(settings, [])
    return app, TestClient(app, headers={"Authorization": "Bearer " + settings.token})


def reg(app, log):
    def risk(a):
        if "password" in a["target"].lower():
            return Risk(0, deny="typing into credential windows is never allowed")
        if a.get("danger"):
            return Risk(3, "desktop.close", a["target"], "closes the window")
        return Risk(2, "desktop.input", a["target"], "types into " + a["target"])
    app.executor.register(Tool("t_act", "test action", 2, {"target": {"type": "string", "required": True}, "danger": {"type": "boolean", "required": False}},
                               lambda a: (log.append(a["target"]) or "done"), risk=risk))


def test_risk_classifier_overrides_static_level_per_call_and_card_has_details(settings):
    app, c = mk(settings); log = []; reg(app, log)
    r = app.executor.execute("t_act", {"target": "Notepad"}, reason="user asked to write a note")
    assert r["status"] == "pending_approval" and r["level"] == 2
    r3 = app.executor.execute("t_act", {"target": "Notepad", "danger": True})
    assert r3["level"] == 3 and "APPROVE" in r3["message"]
    row = [a for a in c.get("/api/approvals").json() if a["id"] == r["approval_id"]][0]
    assert row["reason"] == "user asked to write a note" and row["category"] == "desktop.input" and row["target"] == "Notepad"
    assert row["expected"] == "types into Notepad" and row["risk"] == "medium"
    assert [a for a in c.get("/api/approvals").json() if a["id"] == r3["approval_id"]][0]["risk"] == "high"
    assert log == []


def test_policy_denial_is_final_and_audited(settings):
    app, c = mk(settings); log = []; reg(app, log)
    r = app.executor.execute("t_act", {"target": "Sign in - Password"})
    assert r["status"] == "error" and "refused by policy" in r["error"] and not app.executor.list_approvals("pending")
    assert any(a["action"] == "tool.denied_by_policy" for a in app.audit.list(20))


def test_session_grant_is_scoped_to_category_and_target_and_expires(settings):
    app, c = mk(settings); log = []; reg(app, log)
    r = app.executor.execute("t_act", {"target": "Notepad"})
    res = app.executor.approve(r["approval_id"], session_minutes=15)
    assert res["status"] == "completed" and res["session_grant"]["target"] == "Notepad" and log == ["Notepad"]
    # same category + same target: no new approval needed
    assert app.executor.execute("t_act", {"target": "Notepad"})["status"] == "completed" and log == ["Notepad", "Notepad"]
    # different target: still needs approval
    assert app.executor.execute("t_act", {"target": "Chrome"})["status"] == "pending_approval"
    # level 3 variant of the same tool/target: never covered by the grant
    assert app.executor.execute("t_act", {"target": "Notepad", "danger": True})["status"] == "pending_approval"
    # expiry
    gid = res["session_grant"]["id"]
    app.db.execute("UPDATE session_grants SET expires=? WHERE id=?", (time.time() - 1, gid))
    assert app.executor.execute("t_act", {"target": "Notepad"})["status"] == "pending_approval"
    assert any(a["action"] == "session_grant.used" for a in app.audit.list(50))


def test_session_grant_use_limit_and_duration_cap(settings):
    app, c = mk(settings); log = []; reg(app, log)
    r = app.executor.execute("t_act", {"target": "Notepad"})
    res = app.executor.approve(r["approval_id"], session_minutes=60)
    g = app.db.one("SELECT * FROM session_grants WHERE id=?", (res["session_grant"]["id"],))
    assert g["expires"] - g["created"] <= 60 * 60 + 1 and g["max_uses"] <= 100
    app.db.execute("UPDATE session_grants SET max_uses=uses+1 WHERE id=?", (g["id"],))
    assert app.executor.execute("t_act", {"target": "Notepad"})["status"] == "completed"
    assert app.executor.execute("t_act", {"target": "Notepad"})["status"] == "pending_approval"      # uses exhausted


def test_session_approval_is_refused_for_level3_untargeted_and_forbidden_categories(settings):
    app, c = mk(settings); log = []; reg(app, log)
    r3 = app.executor.execute("t_act", {"target": "Notepad", "danger": True})
    assert "only possible for level 2" in app.executor.approve(r3["approval_id"], f"APPROVE {r3['approval_id']}", session_minutes=10)["error"]
    app.executor.register(Tool("t_none", "x", 2, {}, lambda a: "ok", risk=lambda a: Risk(2, "desktop.input", "")))
    r = app.executor.execute("t_none", {})
    assert "specific target" in app.executor.approve(r["approval_id"], session_minutes=10)["error"]
    app.executor.register(Tool("t_mail", "x", 2, {}, lambda a: "ok", risk=lambda a: Risk(2, "email.send", "bob@x.com")))
    r = app.executor.execute("t_mail", {})
    assert "never be pre-approved" in app.executor.approve(r["approval_id"], session_minutes=10)["error"]
    assert app.db.one("SELECT COUNT(*) n FROM session_grants")["n"] == 0


def test_stop_switch_revokes_grants_and_blocks_new_actions(settings):
    app, c = mk(settings); log = []; reg(app, log)
    r = app.executor.execute("t_act", {"target": "Notepad"})
    app.executor.approve(r["approval_id"], session_minutes=15)
    assert c.post("/api/stop", json={"halt": True}).status_code == 200
    assert app.executor.execute("t_act", {"target": "Notepad"})["status"] == "error"
    c.post("/api/stop", json={"halt": False})
    assert app.executor.execute("t_act", {"target": "Notepad"})["status"] == "pending_approval"      # grant is gone after STOP
    assert all(not g["active"] for g in c.get("/api/grants").json())


def test_grants_api_list_revoke_and_auth(settings):
    app, c = mk(settings); log = []; reg(app, log)
    r = app.executor.execute("t_act", {"target": "Notepad"})
    res = c.post(f"/api/approvals/{r['approval_id']}/approve", json={"session_minutes": 10}).json()
    gid = res["session_grant"]["id"]
    assert [g["active"] for g in c.get("/api/grants").json()] == [True]
    assert TestClient(app).get("/api/grants").status_code == 401
    assert c.delete(f"/api/grants/{gid}").json()["status"] == "revoked"
    assert app.executor.execute("t_act", {"target": "Notepad"})["status"] == "pending_approval"
    assert c.post("/api/approvals/x/approve", json={"session_minutes": 999}).status_code == 422


def test_existing_static_levels_are_unchanged(settings):
    app, c = mk(settings)
    assert app.executor.execute("calc", {"expression": "2+2"})["status"] == "completed"
    assert app.executor.execute("fs_write", {"path": "a.txt", "content": "x"})["level"] == 2
    assert app.executor.execute("fs_delete", {"path": "a.txt"})["level"] == 3
    r = app.executor.execute("fs_write", {"path": "b.txt", "content": "x"})
    assert "specific target" in app.executor.approve(r["approval_id"], session_minutes=5)["error"]      # old tools carry no scope -> no session grants


def test_old_database_is_migrated(tmp_path):
    import sqlite3
    from jarvis_core.db import Database
    p = tmp_path / "old.db"
    con = sqlite3.connect(p)
    con.execute("CREATE TABLE approvals(id TEXT PRIMARY KEY, tool TEXT NOT NULL, args_json TEXT NOT NULL, args_hash TEXT NOT NULL, level INTEGER NOT NULL, status TEXT NOT NULL, source TEXT NOT NULL, requested REAL NOT NULL, expires REAL NOT NULL, decided REAL, result_json TEXT)")
    con.execute("INSERT INTO approvals VALUES('a','calc','{}','h',2,'pending','user',1,2,NULL,NULL)"); con.commit(); con.close()
    db = Database(p)
    row = db.one("SELECT * FROM approvals WHERE id='a'")
    assert {"reason", "category", "target", "expected", "risk"} <= set(row) and row["tool"] == "calc"
