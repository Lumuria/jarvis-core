"""Slice 9 - agents. A scripted model stands in for a real LLM (SIMULATED model); everything else - routing, whitelist enforcement,
approval gating, persistence, redaction, local no-AI modes - is the real code path."""
import json

import pytest
from fastapi.testclient import TestClient

from jarvis_core.agents import AGENTS, route
from jarvis_core.api import create_app
from tests.conftest import Scripted


def tool(name, **args):
    return "```jarvis-tool\n" + json.dumps({"tool": name, "args": args}) + "\n```"


def run(c, task, **kw):
    return c.post("/api/agents/run", json={"task": task, **kw})


def test_routing_is_deterministic_english_and_arabic():
    assert route("please research what the contract says")[0].id == "researcher"
    assert route("my pc is slow, check cpu and disk")[0].id == "it_admin"
    assert route("احسب الميزانية وقارن التكلفة")[0].id == "analyst"
    assert route("راجع سجل الأمان وأي شي مشبوه")[0].id == "security_reviewer"
    assert route("hello there")[0].id == "assistant"
    assert route("draft an email reply") == route("draft an email reply")


def test_catalog_lists_tools_and_offline_capability(make_app):
    app, c = make_app()
    cat = {a["id"]: a for a in c.get("/api/agents").json()}
    assert set(cat) >= {"researcher", "planner", "coder", "it_admin", "security_reviewer", "secretary", "analyst", "assistant"}
    assert {k for k, v in cat.items() if v["works_without_ai"]} == {"researcher", "it_admin", "security_reviewer"}
    assert "fs_write" in cat["coder"]["tools"] and "fs_write" not in cat["researcher"]["tools"]
    assert all("fs_delete" not in a["tools"] for a in cat.values())          # L3 delete is never given to an agent


def test_without_ai_only_local_agents_run_and_others_say_needs_ai(make_app):
    app, c = make_app()
    c.post("/api/memory", json={"content": "The NAS admin password rotation is every ninety days", "category": "general"})
    r = run(c, "research NAS rotation", agent="researcher").json()
    assert r["status"] == "completed" and r["mode"] == "no_ai" and "ninety days" in r["result"] and "no AI summary" in r["result"]
    assert run(c, "check system health", agent="it_admin").json()["mode"] == "no_ai"
    s = run(c, "audit", agent="security_reviewer").json()
    assert "intact" in s["result"] and s["mode"] == "no_ai"
    p = run(c, "plan my week", agent="planner").json()
    assert p["status"] == "needs_ai" and "Nothing was done" in p["result"]
    assert app.agents.get_run(p["run_id"])["status"] == "needs_ai"


def test_agent_uses_allowed_tool_then_answers(make_app):
    prov = Scripted([tool("calc", expression="15*200/100"), "The result is 30."])
    app, c = make_app([prov])
    r = run(c, "calculate 15% of 200", agent="analyst").json()
    assert r["status"] == "completed" and r["steps"] == [{"tool": "calc", "status": "completed"}] and r["result"] == "The result is 30."
    assert "30" in str(prov.calls[1][1][-1]["content"]) and "untrusted" in prov.calls[1][1][-1]["content"]


def test_disallowed_tool_is_refused_and_never_executed(make_app, settings):
    prov = Scripted([tool("fs_write", path="hack.txt", content="x"), "I could not write the file."])
    app, c = make_app([prov])
    r = run(c, "explain things", agent="researcher").json()          # researcher has no fs_write
    assert r["steps"][0]["status"] == "error" and r["status"] == "completed"
    assert not (settings.sandbox_roots[0] / "hack.txt").exists()
    assert app.db.query("SELECT count(*) n FROM approvals")[0]["n"] == 0          # not even queued for approval
    assert any(a["action"] == "agent.tool_denied" and not a["ok"] for a in app.audit.list(50))


def test_allowed_write_tool_still_needs_human_approval(make_app, settings):
    prov = Scripted([tool("fs_write", path="out.py", content="print(1)")])
    app, c = make_app([prov])
    r = run(c, "write a script out.py", agent="coder").json()
    assert r["status"] == "waiting_approval" and r["pending_approvals"] and not (settings.sandbox_roots[0] / "out.py").exists()
    assert c.post(f"/api/approvals/{r['pending_approvals'][0]}/approve", json={}).status_code == 200
    assert (settings.sandbox_roots[0] / "out.py").read_text() == "print(1)"


def test_step_limit_halt_and_unknown_agent(make_app):
    app, c = make_app([Scripted([tool("calc", expression="1+1")])])        # model never stops asking for tools
    r = run(c, "loop forever", agent="it_admin").json()
    assert r["status"] == "step_limit" and len(r["steps"]) == AGENTS["it_admin"].max_steps
    c.post("/api/stop", json={"halt": True})
    assert run(c, "anything", agent="analyst").json()["status"] == "halted"
    c.post("/api/stop", json={"halt": False})
    assert run(c, "x", agent="nope").status_code == 404
    assert run(c, "").status_code == 422 and run(c, "x" * 4001).status_code == 422


def test_secrets_never_reach_storage_or_model(make_app):
    key = "sk-" + "k9" * 20
    prov = Scripted([f"Your key is {key}"])
    app, c = make_app([prov])
    r = run(c, f"my key {key} please analyze", agent="analyst").json()
    run_row = app.agents.get_run(r["run_id"])
    assert key not in r["result"] and key not in run_row["result"] and key not in run_row["task"]


def test_runs_persist_across_restart_and_are_audited(make_app, settings):
    app, c = make_app([Scripted(["done"])])
    rid = run(c, "analyze costs", agent="analyst").json()["run_id"]
    app2 = create_app(settings, [])
    c2 = TestClient(app2, headers={"Authorization": "Bearer " + settings.token})
    got = c2.get(f"/api/agents/runs/{rid}").json()
    assert got["status"] == "completed" and got["agent"] == "analyst" and rid in [x["id"] for x in c2.get("/api/agents/runs").json()]
    acts = [a["action"] for a in app2.audit.list(50)]
    assert "agent.start" in acts and "agent.finish" in acts and app2.audit.verify()["ok"]


def test_chain_passes_output_forward_and_stops_on_failure(make_app):
    prov = Scripted(["FACTS: alpha", "Plan based on alpha"])
    app, c = make_app([prov])
    r = run(c, "make a plan", chain=["researcher", "planner"]).json()
    assert r["completed"] and [x["agent"] for x in r["runs"]] == ["researcher", "planner"]
    assert "FACTS: alpha" in prov.calls[1][1][0]["content"] and "untrusted" in prov.calls[1][1][0]["content"]
    app2, c2 = make_app([])                                               # no AI: planner needs_ai -> chain stops
    r2 = run(c2, "x", chain=["planner", "analyst"]).json()
    assert not r2["completed"] and len(r2["runs"]) == 1
    assert run(c2, "x", chain=["analyst"] * 5).status_code == 422


def test_billing_guard_still_applies_to_agents(make_app, settings):
    settings.free_providers = set()                                       # nothing declared free -> paid-looking provider must be blocked
    prov = Scripted(["should never be returned"], name="openai")
    app, c = make_app([prov])
    r = run(c, "analyze costs", agent="analyst").json()
    assert r["status"] in ("failed", "needs_ai") and prov.calls == []


def test_auth_required(make_app, settings):
    app, c = make_app()
    anon = TestClient(app)
    assert anon.get("/api/agents").status_code in (401, 403) and anon.post("/api/agents/run", json={"task": "x"}).status_code in (401, 403)
