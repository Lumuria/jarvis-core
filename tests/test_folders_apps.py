import json
from pathlib import Path
import pytest
from jarvis_core import folders


@pytest.fixture(autouse=True)
def _tmp_may_live_in_appdata(request, monkeypatch):
    """On Windows pytest's temp dir is under AppData, which production correctly refuses; only the refusal test keeps the real rule."""
    if "system_dirs" not in request.node.name:
        monkeypatch.setattr(folders, "_BLOCKED_PARTS", folders._BLOCKED_PARTS - {"appdata"})


def test_add_folder_needs_phrase_and_extends_sandbox(make_app, tmp_path):
    app, c = make_app()
    d = tmp_path / "Users" / "me" / "Desktop"; d.mkdir(parents=True)
    r = c.post("/api/settings/folders", json={"path": str(d), "confirm": "yes"})
    assert r.status_code == 409
    with pytest.raises(Exception):
        app.executor.sandbox.resolve(str(d / "x.txt"))
    r = c.post("/api/settings/folders", json={"path": str(d), "confirm": "ALLOW FOLDER"})
    assert r.status_code == 200 and str(d.resolve()) in r.json()["extra"]
    assert app.executor.sandbox.resolve(str(d / "x.txt"))
    # persists across restart
    from jarvis_core.api import create_app
    app2 = create_app(app.settings if hasattr(app, "settings") else None, [])
    assert app2.executor.sandbox.resolve(str(d / "y.txt"))
    # revoke
    r = c.post("/api/settings/folders/remove", json={"path": str(d)})
    assert str(d.resolve()) not in r.json()["extra"]
    with pytest.raises(Exception):
        app.executor.sandbox.resolve(str(d / "x.txt"))


@pytest.mark.parametrize("bad", ["relative/path", "/", "/tmp", "/usr", "C:\\"])
def test_dangerous_folders_refused(make_app, bad):
    app, c = make_app()
    r = c.post("/api/settings/folders", json={"path": bad, "confirm": "ALLOW FOLDER"})
    assert r.status_code == 409


def test_data_dir_and_system_dirs_refused(make_app, settings, tmp_path):
    app, c = make_app()
    assert c.post("/api/settings/folders", json={"path": str(settings.data_dir), "confirm": "ALLOW FOLDER"}).status_code == 409
    sysd = tmp_path / "a" / "b" / "AppData" / "x"  # noqa; sysd.mkdir(parents=True)
    assert c.post("/api/settings/folders", json={"path": str(sysd), "confirm": "ALLOW FOLDER"}).status_code == 409


def test_folders_requires_auth(make_app):
    from fastapi.testclient import TestClient
    app, _ = make_app()
    assert TestClient(app).get("/api/settings/folders").status_code in (401, 403)


def _chat(app, c, msg):
    return c.post("/api/chat", json={"message": msg}).json()


def test_chat_desktop_folder_explains_when_not_allowed(make_app, monkeypatch, tmp_path):
    d = tmp_path / "home" / "Desktop"; d.mkdir(parents=True)
    monkeypatch.setattr(folders, "desktop_path", lambda: d)
    app, c = make_app()
    out = json.dumps(_chat(app, c, "create folder Test on desktop"))
    assert "Allowed folders" in out and not (d / "Test").exists()


def test_chat_desktop_folder_after_allowed_goes_through_approval(make_app, monkeypatch, tmp_path):
    d = tmp_path / "home" / "Desktop"; d.mkdir(parents=True)
    monkeypatch.setattr(folders, "desktop_path", lambda: d)
    app, c = make_app()
    assert c.post("/api/settings/folders", json={"path": str(d), "confirm": "ALLOW FOLDER"}).status_code == 200
    out = json.dumps(_chat(app, c, "create folder Test on desktop"))
    assert "approval" in out.lower() and not (d / "Test").exists()
    ap = c.get("/api/approvals").json()
    aid = [a for a in ap if a.get("status") == "pending"][0]["id"]
    assert c.post(f"/api/approvals/{aid}/approve", json={}).status_code == 200
    assert (d / "Test").is_dir()


def test_chat_arabic_desktop_folder(make_app, monkeypatch, tmp_path):
    d = tmp_path / "home" / "Desktop"; d.mkdir(parents=True)
    monkeypatch.setattr(folders, "desktop_path", lambda: d)
    app, c = make_app()
    out = json.dumps(_chat(app, c, "أنشئ مجلد تجربة على سطح المكتب"), ensure_ascii=False)
    assert "المجلدات المسموحة" in out


def test_chat_open_app_explains_when_control_is_off(make_app):
    app, c = make_app()
    out = json.dumps(_chat(app, c, "open notepad"))
    assert "Computer control is OFF" in out
    out = json.dumps(_chat(app, c, "افتح المفكرة"), ensure_ascii=False)
    assert "التحكم بالجهاز مطفي" in out
    assert c.get("/api/approvals").json() == [] or not [a for a in c.get("/api/approvals").json() if a.get("status") == "pending"]


def test_chat_open_app_when_enabled_asks_approval_or_explains_availability(make_app):
    app, c = make_app()
    assert c.post("/api/computer", json={"enabled": True, "confirm": "ENABLE COMPUTER CONTROL"}).status_code == 200
    out = json.dumps(_chat(app, c, "open notepad"))
    # Windows: approval card; Linux CI: notepad is not installed, so it must say so instead of failing silently
    assert "approval" in out or "not available on this computer" in out


def test_unknown_open_phrase_is_not_hijacked(make_app):
    app, c = make_app()
    out = json.dumps(_chat(app, c, "open sesame"))
    assert "Computer control" not in out
