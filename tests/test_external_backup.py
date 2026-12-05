"""Slice 6 - external backup destination.
A temp directory stands in for a NAS / USB drive / UNC share: it exercises the real file-system code paths
(atomic copy, SHA-256, integrity_check, restore) but is NOT proof of behaviour on a real NAS."""
import json
import os
import shutil
import sys

import pytest
from fastapi.testclient import TestClient

from jarvis_core import backup as bk
from jarvis_core.api import create_app


def mk(settings):
    app = create_app(settings, [])
    return app, TestClient(app, headers={"Authorization": "Bearer " + settings.token})


@pytest.fixture
def ext(tmp_path):
    d = tmp_path / "nas"
    d.mkdir()
    return d


def setext(c, d, **kw):
    return c.post("/api/backups/external", json={"path": str(d), **kw})


def test_destination_validation(settings, tmp_path, ext):
    app, c = mk(settings)
    f = tmp_path / "afile"; f.write_text("x")
    for bad in ["", "   ", "relative/dir", str(f), str(tmp_path / "no" / "parent" / "x"),
                str(settings.data_dir), str(settings.data_dir / "backups"), str(settings.data_dir / "sub")]:
        r = setext(c, bad)
        assert r.status_code == 422, bad
    assert c.get("/api/backups/external").json() == {"configured": False}
    assert setext(c, ext).status_code == 200
    assert list(ext.glob(".jarvis-probe*")) == []                       # probe file cleaned up


def test_copy_matches_hash_and_contains_no_keys(settings, ext):
    app, c = mk(settings)
    settings.save_provider("openai", "sk-" + "q" * 40, None)
    setext(c, ext)
    c.post("/api/memory", json={"content": "alpha beta", "category": "general"})
    b = c.post("/api/backups").json()
    assert b["external"]["status"] == "ok"
    man = json.loads((ext / (b["name"] + ".json")).read_text(encoding="utf-8"))
    assert bk._sha(ext / b["name"]) == man["sha256"] == bk._sha(settings.data_dir / "backups" / b["name"])
    assert c.post(f"/api/backups/external/{b['name']}/verify").json()["ok"] is True
    blob = b"".join(p.read_bytes() for p in ext.iterdir())
    assert b"sk-qqqq" not in blob and not (ext / "secrets.dat").exists()
    assert not list(ext.glob("*.part"))


def test_unreachable_destination_keeps_local_backup(settings, ext):
    app, c = mk(settings)
    setext(c, ext)
    shutil.rmtree(ext)                                                  # drive removed / NAS offline
    b = c.post("/api/backups")
    assert b.status_code == 200 and b.json()["external"]["status"] == "failed"
    assert c.post(f"/api/backups/{b.json()['name']}/verify").json()["ok"] is True      # local copy intact
    assert c.get("/api/backups/external").json()["reachable"] is False
    ext.mkdir()                                                         # back online -> sync catches up
    assert c.post("/api/backups/external/sync").json()["pushed"] >= 1
    assert len(c.get("/api/backups/external/list").json()) >= 1


def test_disaster_restore_from_external(settings, ext):
    app, c = mk(settings)
    setext(c, ext)
    c.post("/api/memory", json={"content": "precious fact", "category": "general"})
    name = c.post("/api/backups").json()["name"]
    c.post("/api/memory", json={"content": "later fact", "category": "general"})
    for p in (settings.data_dir / "backups").iterdir():                 # local disk lost
        p.unlink()
    assert c.get("/api/backups").json() == []
    assert c.post(f"/api/backups/external/{name}/restore", json={"confirm": "nope"}).status_code == 409
    r = c.post(f"/api/backups/external/{name}/restore", json={"confirm": f"RESTORE {name}"})
    assert r.status_code == 200 and r.json()["from"] == "external"
    assert app.memory.stats()["total"] == 1


def test_tampered_external_is_detected_and_refused(settings, ext):
    app, c = mk(settings)
    setext(c, ext)
    c.post("/api/memory", json={"content": "x y z", "category": "general"})
    name = c.post("/api/backups").json()["name"]
    with open(ext / name, "r+b") as fh:
        fh.seek(2000); fh.write(b"TAMPERED")
    assert c.post(f"/api/backups/external/{name}/verify").json()["ok"] is False
    c.post("/api/memory", json={"content": "after", "category": "general"})
    r = c.post(f"/api/backups/external/{name}/restore", json={"confirm": f"RESTORE {name}"})
    assert r.status_code == 409 and app.memory.stats()["total"] == 2   # nothing changed


def test_failed_copy_leaves_no_final_file(settings, ext, monkeypatch):
    app, c = mk(settings)
    setext(c, ext)
    real = shutil.copyfile
    def boom(src, dst, *a, **k):
        real(src, dst); raise OSError("disk full")
    monkeypatch.setattr(bk.shutil, "copyfile", boom)
    b = c.post("/api/backups").json()
    assert b["external"]["status"] == "failed"
    assert not list(ext.glob("jarvis-*"))                               # no final, no .part


def test_part_leftovers_ignored_and_retention(settings, ext):
    app, c = mk(settings)
    setext(c, ext, keep=2)
    (ext / "jarvis-20200101-000000.db.part").write_bytes(b"junk")
    assert c.get("/api/backups/external/list").json() == []
    for i in range(4):
        app.backups.create("auto")
    assert len([b for b in c.get("/api/backups/external/list").json() if b["label"] == "auto"]) == 2


def test_restore_config_never_touches_billing_or_keys(settings, ext):
    app, c = mk(settings)
    settings.save_provider("openai", "sk-" + "w" * 40, [("gpt-x", 2)])
    name = c.post("/api/backups").json()["name"]
    settings.save_provider("openai", None, [("changed", 1)])
    before = (settings.billing_mode, settings.allow_paid, settings.monthly_budget_usd)
    assert c.post(f"/api/backups/{name}/restore-config", json={"confirm": "wrong"}).status_code == 409
    r = c.post(f"/api/backups/{name}/restore-config", json={"confirm": f"RESTORE CONFIG {name}"})
    assert r.status_code == 200 and "api_keys" in r.json()["untouched"]
    assert (settings.billing_mode, settings.allow_paid, settings.monthly_budget_usd) == before
    assert settings.secret_store.has("openai")                          # key not removed, not exposed


def test_persistence_auth_and_names(settings, ext):
    app, c = mk(settings)
    setext(c, ext)
    app2, c2 = mk(settings)                                             # "restart"
    assert c2.get("/api/backups/external").json()["path"] == str(ext.resolve())
    anon = TestClient(app2)
    for m, u in [("get", "/api/backups/external"), ("post", "/api/backups/external/sync"), ("delete", "/api/backups/external")]:
        assert getattr(anon, m)(u).status_code in (401, 403)
    assert c2.post("/api/backups/external/..%2f..%2fx/verify").status_code in (404, 405)
    assert c2.post("/api/backups/external/evil.db/verify").status_code == 404
    assert c2.delete("/api/backups/external").json() == {"configured": False}


@pytest.mark.skipif(sys.platform != "win32", reason="real UNC admin share only exists on Windows")
def test_windows_unc_admin_share(settings, tmp_path):
    base = tmp_path / "unc_target"; base.mkdir()
    drive, rest = os.path.splitdrive(str(base))
    unc = "\\\\localhost\\" + drive[0] + "$" + rest
    if not os.path.isdir(unc):
        pytest.skip("admin share not reachable on this machine")
    app, c = mk(settings)
    assert setext(c, unc).status_code == 200
    b = c.post("/api/backups").json()
    assert b["external"]["status"] == "ok", b["external"]
    assert c.post(f"/api/backups/external/{b['name']}/verify").json()["ok"]
