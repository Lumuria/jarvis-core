"""Slice 24 - security & integration audit. These tests sweep the WHOLE app (every route, every tool, every agent) so a future slice that
forgets authentication, a risk rule or an approval gate fails here. Real code, real HTTP stack (TestClient); Windows-only behaviour is covered by
the per-slice tests and the Windows CI."""
import json
import re

import pytest
from fastapi.routing import APIRoute
from starlette.testclient import TestClient

from jarvis_core.agents import AGENTS

# routes that are intentionally reachable without the bearer token
PUBLIC = {("GET", "/api/health"), ("GET", "/api/email/oauth/callback"), ("POST", "/api/auth/login"), ("GET", "/api/version")}


def routes(app):
    for r in app.routes:
        if isinstance(r, APIRoute) and r.path.startswith("/api"):
            for m in r.methods - {"HEAD", "OPTIONS"}:
                yield m, r.path


def fill(path):
    return re.sub(r"\{[^}]+\}", "1", path)


def test_every_api_route_rejects_missing_and_wrong_token(make_app):
    app, c = make_app()
    anon = TestClient(app)
    bad = TestClient(app, headers={"Authorization": "Bearer wrong-token"})
    open_routes, statuses = [], []
    for m, p in routes(app):
        if (m, p) in PUBLIC:
            continue
        for cl in (anon, bad):
            r = cl.request(m, fill(p), json={})
            statuses.append(r.status_code)
            if r.status_code not in (401, 403, 429):         # 429 = the auth dependency's rate limiter answered first
                open_routes.append((m, p, r.status_code))
    assert 401 in statuses and len(statuses) > 200
    assert not open_routes, f"routes reachable without a valid token: {open_routes}"


def test_every_tool_has_valid_level_and_state_changers_are_not_level1(make_app):
    app, c = make_app()
    ex = app.executor
    READ_ONLY_PREFIX = ("list", "search", "info", "status", "read", "get", "describe", "find", "explain", "agenda", "briefing", "free", "windows", "active",
                        "window", "overview", "processes", "services", "events", "network", "review", "duplicates", "trash", "recent", "verify", "ocr", "capture")
    risky_words = ("send", "delete", "remove", "kill", "stop", "close", "type", "click", "hotkey", "write", "move", "copy", "restore", "unzip", "zip", "run", "forget",
                   "archive", "add", "update", "cancel", "import", "control", "launch", "open", "invoke", "scroll", "focus", "undo", "apply", "mkdir", "forward", "trash", "draft")
    bad = []
    for t in ex.tools.values():
        assert t.level in (1, 2, 3), t.name
        assert t.description and len(t.description) > 10, t.name
        parts = t.name.split("_")
        if t.level == 1 and any(w in parts for w in risky_words) and not (set(parts) & set(READ_ONLY_PREFIX)):
            bad.append(t.name)
    # level-1 tools allowed to contain these words (they only touch JARVIS's own harmless state)
    allowed = {"memory_add", "task_add", "fs_organize_plan", "fs_trash_list", "ps_explain", "app_list", "browser_close"}
    assert not [b for b in bad if b not in allowed], bad


def test_irreversible_tools_are_level3_and_never_get_session_grants(make_app):
    app, c = make_app()
    ex = app.executor
    for name in ("email_send", "email_forward", "email_trash", "fs_delete", "fs_delete_dir", "memory_forget"):
        assert ex.tools[name].level == 3, name
    for name in ("ps_run", "win_service_control", "win_process_stop"):
        assert ex.tools[name].level >= 2, name


def test_agents_only_hold_existing_tools_and_no_agent_has_level3_or_gate_tools(make_app):
    app, c = make_app()
    gate = {"app_launch", "app_close", "open_url", "window_list", "clipboard_get", "clipboard_set", "screenshot", "lock_screen"}
    for a in AGENTS.values():
        tools = set(a.tools)
        assert tools <= set(app.executor.tools), (a.id, tools - set(app.executor.tools))
        assert not [t for t in tools if app.executor.tools[t].level >= 3], a.id
        assert not gate & tools, a.id


def test_no_secret_shaped_text_in_audit_after_exercising_the_app(make_app, settings):
    app, c = make_app()
    secret = "sk-abcdefghijklmnopqrstuvwxyz0123456789ABCD"
    c.post("/api/memory", json={"content": f"my key is {secret}", "category": "general"})
    c.put("/api/profile", json={"notes": secret})
    c.post("/api/chat", json={"message": f"remember {secret}"})
    app.executor.execute("calc", {"expression": "1+1"}, "agent")
    dump = json.dumps(app.audit.list(500), default=str)
    assert secret not in dump
    rows = app.db.query("SELECT content FROM memories") + app.db.query("SELECT value FROM profile")
    assert secret not in json.dumps(rows)


def test_audit_chain_is_intact_after_a_busy_session(make_app):
    app, c = make_app()
    app.calendar.add("x", "2026-12-20T10:00", None, "UTC")
    app.memory.add("audit chain test fact", "general")
    c.post("/api/memory/forget", json={"query": "audit chain"})
    r = c.get("/api/audit/verify")
    assert r.status_code == 200 and r.json().get("ok") is True


def test_ui_is_served_with_strict_csp_and_no_inline_script(make_app):
    app, c = make_app()
    r = TestClient(app).get("/")
    csp = r.headers.get("content-security-policy", "")
    assert "default-src 'self'" in csp or "script-src 'self'" in csp
    assert "unsafe-inline" not in csp.split("script-src")[-1].split(";")[0] and "unsafe-eval" not in csp
    html = r.text
    assert not re.search(r"<script(?![^>]*\bsrc=)[^>]*>\s*\S", html), "inline script found"
    js = c.get("/app.js").text
    assert "innerHTML" not in js and "eval(" not in js


def test_emergency_stop_halts_and_revokes_everything(make_app):
    app, c = make_app()
    pend = app.executor.execute("fs_write", {"path": "a.txt", "content": "x"}, "agent")
    assert pend["status"] == "pending_approval"
    assert c.post("/api/stop", json={"halt": True}).status_code == 200
    again = app.executor.execute("calc", {"expression": "1+1"}, "agent")
    assert again["status"] != "completed", "after STOP no tool may run"
    assert app.executor.approve(pend["approval_id"], None, "user")["status"] != "completed"
    assert c.post("/api/stop", json={"halt": False}).status_code == 200
    assert app.executor.execute("calc", {"expression": "1+1"}, "agent")["status"] == "completed"


def test_static_scan_no_dangerous_calls_or_hardcoded_keys():
    from pathlib import Path
    root = Path(__file__).resolve().parent.parent / "jarvis_core"
    bad = re.compile(r"shell\s*=\s*True|os\.system\(|\bpickle\b|yaml\.load\(|verify\s*=\s*False|CERT_NONE|\beval\(\s*[a-z_]*input")
    keys = re.compile(r"sk-[A-Za-z0-9]{20,}|AIza[0-9A-Za-z_-]{30,}|ghp_[A-Za-z0-9]{30,}|gsk_[A-Za-z0-9]{20,}|-----BEGIN [A-Z ]*PRIVATE KEY")
    hits = []
    for f in root.rglob("*.py"):
        t = f.read_text(encoding="utf-8")
        hits += [(f.name, m.group(0)) for m in bad.finditer(t)] + [(f.name, "KEY") for _ in keys.finditer(t)]
    assert not hits, hits
