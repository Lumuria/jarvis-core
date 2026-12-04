import json
import time

import pytest
from fastapi.testclient import TestClient

from jarvis_core.api import create_app

KEY = "sk-" + "z" * 40


def mk(settings):
    app = create_app(settings, [])
    return app, TestClient(app, headers={"Authorization": "Bearer " + settings.token})


def test_backup_roundtrip_restore_restores_memory_and_reminders(settings):
    app, c = mk(settings)
    c.post("/api/memory", json={"content": "client prefers email", "category": "general"})
    app.scheduler.add("keep me", time.time() + 9999)
    b = c.post("/api/backups").json()
    assert c.post(f"/api/backups/{b['name']}/verify").json()["ok"] is True and b["memories"] == 1
    c.post("/api/memory", json={"content": "added after backup", "category": "general"})
    app.scheduler.delete(app.scheduler.list()[0]["id"])
    assert app.memory.stats()["total"] == 2 and app.scheduler.list() == []
    r = c.post(f"/api/backups/{b['name']}/restore", json={"confirm": f"RESTORE {b['name']}"})
    assert r.status_code == 200 and "pre-restore" in r.json()["safety_backup"]
    assert app.memory.stats()["total"] == 1 and [x["title"] for x in app.scheduler.list()] == ["keep me"]
    assert any(a["action"] == "backup.restore" for a in app.audit.list(50))
    assert app.audit.verify()["ok"]                                    # hash chain still valid after restore
    names = [x["name"] for x in c.get("/api/backups").json()]
    assert r.json()["safety_backup"] in names                          # can undo the restore
    c.post("/api/memory", json={"content": "works after restore", "category": "general"})   # live DB still writable


def test_restore_needs_exact_phrase(settings):
    app, c = mk(settings)
    c.post("/api/memory", json={"content": "one", "category": "general"})
    b = c.post("/api/backups").json()["name"]
    c.post("/api/memory", json={"content": "two two", "category": "general"})
    assert c.post(f"/api/backups/{b}/restore", json={}).status_code == 409
    assert c.post(f"/api/backups/{b}/restore", json={"confirm": "yes"}).status_code == 409
    assert app.memory.stats()["total"] == 2


def test_tampered_backup_is_detected_and_refused(settings):
    app, c = mk(settings)
    c.post("/api/memory", json={"content": "important", "category": "general"})
    b = c.post("/api/backups").json()["name"]
    p = app.backups.dir / b
    data = bytearray(p.read_bytes()); data[len(data) // 2] ^= 0xFF; p.write_bytes(bytes(data))
    v = c.post(f"/api/backups/{b}/verify").json()
    assert v["ok"] is False and v["hash_ok"] is False
    c.post("/api/memory", json={"content": "live data", "category": "general"})
    r = c.post(f"/api/backups/{b}/restore", json={"confirm": f"RESTORE {b}"})
    assert r.status_code == 409 and "damaged" in r.json()["detail"]
    assert app.memory.stats()["total"] == 2                            # live data untouched


@pytest.mark.parametrize("name", ["..%2f..%2fdata%2fadmin.token", "evil.db", "jarvis-1.db", "jarvis-20260101-000000.db"])
def test_bad_names_rejected(settings, name):
    app, c = mk(settings)
    assert c.post(f"/api/backups/{name}/verify").status_code in (404, 405)   # traversal never reaches the handler
    assert c.post(f"/api/backups/{name}/restore", json={"confirm": f"RESTORE {name}"}).status_code in (404, 405, 409)


def test_backups_contain_no_secrets(settings):
    settings.openai_key = KEY; settings.save_provider("openai", KEY, [("m", 2)], True)
    app, c = mk(settings)
    c.post("/api/backups")
    for f in app.backups.dir.iterdir():
        assert KEY.encode() not in f.read_bytes(), f.name
    man = json.loads(next(app.backups.dir.glob("*.json")).read_text(encoding="utf-8"))
    assert man["config"]["keys_included"] is False and "openai" in man["config"]["free_providers"]


def test_auto_backup_once_per_day_and_prune(settings):
    app, c = mk(settings)
    assert app.backups.auto_if_due() is not None and app.backups.auto_if_due() is None
    for i in range(20):
        app.backups.create("auto")
    app.backups.prune(keep=5)
    assert len([b for b in app.backups.list() if b["label"] == "auto"]) == 5


def test_memory_export(settings):
    app, c = mk(settings)
    c.post("/api/memory", json={"content": "alpha beta", "category": "general"})
    e = c.get("/api/memory/export").json()
    assert e["count"] == 1 and e["items"][0]["content"] == "alpha beta"


def test_backup_endpoints_need_auth(settings):
    app, _ = mk(settings)
    t = TestClient(app)
    assert t.get("/api/backups").status_code in (401, 403) and t.post("/api/backups").status_code in (401, 403)


def test_background_backup_thread_runs(settings):
    app, c = mk(settings)
    app.backups.start(check_every_s=3600)
    for _ in range(50):
        if app.backups.latest():
            break
        time.sleep(0.1)
    app.backups.stop()
    assert app.backups.latest()["label"] == "auto"
