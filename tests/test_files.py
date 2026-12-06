"""Slice 16 - advanced file/folder management: real files in a real temp sandbox."""
import io
import json
import os
import zipfile
from pathlib import Path

import pytest

from jarvis_core.api import create_app


@pytest.fixture
def env(settings):
    app = create_app(settings, [])
    return app.executor, settings.sandbox_roots[0], settings


def run(ex, tool, args, level_ok=(2, 3)):
    r = ex.execute(tool, args)
    if r.get("status") == "pending_approval":
        r = ex.approve(r["approval_id"], confirm_text=f"APPROVE {r['approval_id']}" if r["level"] >= 3 else "")
    return r


def res(r):
    assert r["status"] == "completed", r
    return json.loads(r["result"])


def rd(r):
    assert r["status"] == "completed", r
    return json.loads(r["result"])


def test_search_by_name_and_text_and_no_escape(env):
    ex, root, _ = env
    (root / "a").mkdir(); (root / "a" / "report.txt").write_text("quarterly Budget figures", encoding="utf-8"); (root / "b.md").write_text("nothing", encoding="utf-8")
    r = rd(ex.execute("fs_search", {"path": ".", "name": "*.txt"}))
    assert [x["path"] for x in r["results"]] == [os.path.join("a", "report.txt")]
    r = rd(ex.execute("fs_search", {"text": "budget"}))
    assert len(r["results"]) == 1 and "Budget" in r["results"][0]["match"]
    e = ex.execute("fs_search", {"path": "../..", "name": "*"})
    assert e["status"] == "error" and "outside" in e["error"]


def test_copy_move_never_overwrite_and_verify(env):
    ex, root, _ = env
    (root / "x.txt").write_text("1", encoding="utf-8"); (root / "y.txt").write_text("2", encoding="utf-8")
    assert ex.execute("fs_copy", {"src": "x.txt", "dst": "z.txt"})["status"] == "pending_approval"
    assert res(run(ex, "fs_copy", {"src": "x.txt", "dst": "z.txt"}))["verified"]
    r = run(ex, "fs_copy", {"src": "x.txt", "dst": "y.txt"})
    assert r["status"] != "completed" and (root / "y.txt").read_text() == "2"
    assert res(run(ex, "fs_move", {"src": "x.txt", "dst": "sub/x2.txt"}))["verified"]
    assert not (root / "x.txt").exists() and (root / "sub" / "x2.txt").exists()
    r = run(ex, "fs_move", {"src": "z.txt", "dst": "y.txt"})
    assert r["status"] != "completed" and (root / "z.txt").exists()


def test_folder_into_itself_and_root_refused(env):
    ex, root, _ = env
    (root / "d").mkdir(); (root / "d" / "f").write_text("x")
    assert run(ex, "fs_copy", {"src": "d", "dst": "d/inner"})["status"] != "completed"
    assert run(ex, "fs_move", {"src": ".", "dst": "elsewhere"})["status"] != "completed"


def test_organize_plan_is_read_only_apply_and_undo(env):
    ex, root, _ = env
    for n in ("a.jpg", "b.pdf", "c.csv", "d.xyz"):
        (root / n).write_text(n)
    plan = rd(ex.execute("fs_organize_plan", {"path": ".", "by": "type"}))
    assert plan["moves"] == 4 and plan["changes_made"] is False and (root / "a.jpg").exists()
    ap = ex.execute("fs_organize_apply", {"path": ".", "by": "type"})
    assert ap["status"] == "pending_approval"
    out = res(run(ex, "fs_organize_apply", {"path": ".", "by": "type"}))
    assert out["moved"] == 4 and out["verified"]
    assert (root / "images" / "a.jpg").exists() and (root / "documents" / "b.pdf").exists() and (root / "other" / "d.xyz").exists()
    u = res(run(ex, "fs_undo", {"id": out["undo_id"]}))
    assert u["restored"] == 4 and (root / "a.jpg").exists() and not (root / "images").exists()


def test_organize_collision_renames_instead_of_overwriting(env):
    ex, root, _ = env
    (root / "images").mkdir(); (root / "images" / "a.jpg").write_text("old")
    (root / "a.jpg").write_text("new")
    res(run(ex, "fs_organize_apply", {"path": ".", "by": "type"}))
    assert (root / "images" / "a.jpg").read_text() == "old" and (root / "images" / "a (1).jpg").read_text() == "new"


def test_duplicates_found_nothing_deleted(env):
    ex, root, _ = env
    (root / "a.txt").write_text("same"); (root / "b.txt").write_text("same"); (root / "c.txt").write_text("diff")
    r = rd(ex.execute("fs_duplicates", {"path": "."}))
    assert len(r["groups"]) == 1 and sorted(r["groups"][0]["files"]) == ["a.txt", "b.txt"] and r["reclaimable_bytes"] == 4
    assert (root / "a.txt").exists() and (root / "b.txt").exists()


def test_zip_roundtrip_and_verify(env):
    ex, root, _ = env
    (root / "pk").mkdir(); (root / "pk" / "1.txt").write_text("one"); (root / "pk" / "2.txt").write_text("two")
    z = res(run(ex, "fs_zip", {"src": "pk"}))
    assert z["verified"] and (root / "pk.zip").exists()
    u = res(run(ex, "fs_unzip", {"src": "pk.zip", "dst": "out"}))
    assert u["verified"] and (root / "out" / "pk" / "1.txt").read_text() == "one"


def test_unzip_rejects_path_traversal_and_bombs(env):
    ex, root, _ = env
    with zipfile.ZipFile(root / "evil.zip", "w") as z:
        z.writestr("../../escape.txt", "x")
    r = run(ex, "fs_unzip", {"src": "evil.zip", "dst": "o1"})
    assert r["status"] != "completed" and not (root.parent / "escape.txt").exists() and not (root / "o1").exists()
    with zipfile.ZipFile(root / "bomb.zip", "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("big.txt", "0" * 50_000_000)
    r = run(ex, "fs_unzip", {"src": "bomb.zip", "dst": "o2"})
    assert r["status"] != "completed" and not (root / "o2").exists()


def test_delete_dir_needs_strict_approval_trashes_and_restores(env):
    ex, root, settings = env
    (root / "old").mkdir(); (root / "old" / "f.txt").write_text("keep me")
    r = ex.execute("fs_delete_dir", {"path": "old"})
    assert r["level"] == 3 and "1 files" in ex.list_approvals("pending")[0]["expected"]
    assert (root / "old").exists()
    done = res(ex.approve(r["approval_id"], confirm_text=f"APPROVE {r['approval_id']}"))
    assert done["verified"] and not (root / "old").exists()
    name = rd(ex.execute("fs_trash_list", {}))[-1]["name"]
    assert res(run(ex, "fs_restore", {"name": name, "dst": "old"}))["verified"]
    assert (root / "old" / "f.txt").read_text() == "keep me"


def test_delete_dir_refuses_root_and_no_session_grant(env):
    ex, root, _ = env
    r = ex.execute("fs_delete_dir", {"path": "."})
    assert r["status"] == "error" and "refused by policy" in r["error"]
    (root / "d2").mkdir()
    r = ex.execute("fs_delete_dir", {"path": "d2"})
    out = ex.approve(r["approval_id"], confirm_text=f"APPROVE {r['approval_id']}", session_minutes=30)
    assert not out.get("session_grant")


def test_write_session_grant_allows_repeat_inside_scope(env):
    ex, root, _ = env
    r = ex.execute("fs_mkdir", {"path": "m1"})
    out = ex.approve(r["approval_id"], session_minutes=10)
    assert out["status"] == "completed" and out.get("session_grant")
    r2 = ex.execute("fs_mkdir", {"path": "m1b"})
    assert r2["status"] == "completed" and (root / "m1b").is_dir()
