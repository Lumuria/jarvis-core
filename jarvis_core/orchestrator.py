"""Central orchestrator (Slice 21): the ONLY component that starts agents and sequences them into a workflow.

Timeline of every workflow:  Understanding (goal) -> Planning (steps) -> Approval (human decisions) -> Execution (agent runs) ->
Verification (independent Verifier agent) -> Completion.  A workflow is `completed` ONLY when the Verifier answered 'VERIFIED: yes';
if it could not verify (no AI, no evidence, 'VERIFIED: no') it ends `executed_unverified` or `unverified`, never `completed`.

Safety properties (each covered by tests):
  * agents cannot start agents; only this class dispatches, and only roles from the fixed catalog (never 'assistant' for actions);
  * every tool call of every step still goes through ToolExecutor.execute: whitelist -> risk classification -> human approval;
    the orchestrator never approves anything itself and a step that needs approval PAUSES the workflow (`waiting_approval`);
  * a rejected / expired approval ends the workflow (`rejected`); STOP ends it (`halted`); `cancel` ends it (`cancelled`);
  * output of one step reaches the next only as untrusted data; a plan produced by an AI is validated (known roles, <=6 steps);
  * bounded: <=6 planned steps + 1 verifier, one run at a time per workflow."""
from __future__ import annotations

import json
import re
import threading
import time
import uuid

from .agents import AGENTS
from .redact import redact_text

MAX_STEPS = 6
ROLES = [k for k in AGENTS if k not in ("assistant", "verifier")]
VERDICT = re.compile(r"VERIFIED:\s*(yes|no)\b", re.I)
TERMINAL = {"completed", "unverified", "executed_unverified", "failed", "rejected", "halted", "cancelled", "needs_ai"}


class WorkflowError(ValueError):
    pass


def validate_steps(steps) -> list[dict]:
    if not isinstance(steps, list) or not steps:
        raise WorkflowError("a workflow needs at least one step")
    out = []
    for s in steps:
        if not isinstance(s, dict) or not isinstance(s.get("agent"), str) or not isinstance(s.get("task"), str):
            raise WorkflowError("each step must be {agent, task}")
        a, t = s["agent"].strip(), s["task"].strip()
        if a == "verifier":
            continue                                                  # the orchestrator appends the verifier itself
        if a not in ROLES:
            raise WorkflowError(f"unknown agent '{a[:30]}'")
        if not t or len(t) > 2000:
            raise WorkflowError("each step task must be 1-2000 characters")
        out.append({"agent": a, "task": t})
    if not out:
        raise WorkflowError("a workflow needs at least one working step")
    if len(out) > MAX_STEPS:
        raise WorkflowError(f"at most {MAX_STEPS} steps")
    return out


class Orchestrator:
    def __init__(self, db, agents, router, executor, audit):
        self.db, self.agents, self.router, self.executor, self.audit = db, agents, router, executor, audit
        self._active: set[str] = set()
        self._lock = threading.Lock()

    # ---- storage
    def _row(self, wid):
        r = self.db.query("SELECT * FROM workflows WHERE id=?", (wid,))
        return r[0] if r else None

    def _view(self, r) -> dict:
        plan, steps = json.loads(r["plan"]), json.loads(r["steps"])
        pend = json.loads(r["pending"] or "[]")
        phase = {"planning": "Planning", "waiting_approval": "Approval", "running": "Execution"}.get(r["status"], "Completion" if r["status"] == "completed" else "Verification" if r["cursor"] >= len(plan) else "Execution")
        return {"id": r["id"], "ts": r["ts"], "goal": r["goal"], "status": r["status"], "phase": phase, "plan": plan, "cursor": r["cursor"], "steps": steps,
                "pending_approvals": pend, "result": r["result"], "verified": r["status"] == "completed",
                "timeline": [{"stage": s, "state": self._stage_state(s, r, plan)} for s in ("Understanding", "Planning", "Approval", "Execution", "Verification", "Completion")]}

    @staticmethod
    def _stage_state(stage, r, plan):
        st, cur = r["status"], r["cursor"]
        if stage in ("Understanding", "Planning"):
            return "done"
        if stage == "Approval":
            return "waiting" if st == "waiting_approval" else ("rejected" if st == "rejected" else "done" if cur > 0 or st in TERMINAL else "pending")
        if stage == "Execution":
            return "done" if cur >= len(plan) - 1 and st != "running" and st != "waiting_approval" and cur >= 1 else "active" if st in ("running", "waiting_approval") else "pending"
        if stage == "Verification":
            return {"completed": "done", "unverified": "failed", "executed_unverified": "not_possible"}.get(st, "pending")
        return "done" if st == "completed" else "pending"

    def _save(self, wid, **f):
        f["updated"] = time.time()
        if not all(k.isidentifier() for k in f):
            raise ValueError("bad column name")
        sets = ",".join(f"{k}=?" for k in f)
        self.db.execute(f"UPDATE workflows SET {sets} WHERE id=?", [json.dumps(v) if k in ("plan", "steps", "pending") else v for k, v in f.items()] + [wid])

    def list(self, limit=30):
        return [{"id": r["id"], "ts": r["ts"], "goal": r["goal"][:140], "status": r["status"], "steps": len(json.loads(r["plan"]))} for r in
                self.db.query("SELECT * FROM workflows ORDER BY ts DESC LIMIT ?", (min(limit, 100),))]

    def get(self, wid):
        r = self._row(wid)
        return self._view(r) if r else None

    # ---- planning
    async def _ai_plan(self, goal: str, project):
        cat = "\n".join(f"- {k}: {AGENTS[k].description}" for k in ROLES)
        system = ("You are the planner of J.A.R.V.I.S. Split the user's goal into at most 6 small steps, each done by ONE of these roles:\n" + cat +
                  "\nRespond with ONLY a JSON array like [{\"agent\":\"file_manager\",\"task\":\"...\"}]. Each task must be self-contained. Do not include verification (it is added automatically). "
                  "Never plan steps that send email, delete data, run scripts or enter passwords: those are not available to any role.")
        c = await self.router.complete(system, [{"role": "user", "content": goal}], self.router.classify(goal), project=project)
        m = re.search(r"\[.*\]", c.text, re.S)
        if not m:
            raise WorkflowError("the planner did not return a plan")
        try:
            return validate_steps(json.loads(m.group(0)))
        except ValueError as e:
            raise WorkflowError(f"the planner returned an invalid plan: {e}") from None

    async def create(self, goal: str, steps=None, project=None, actor="user") -> dict:
        goal = (goal or "").strip()
        if not goal or len(goal) > 4000:
            raise WorkflowError("goal must be 1-4000 characters")
        if steps is not None:
            plan = validate_steps(steps)
        else:
            if not self.router.has_real_provider():
                raise WorkflowError("planning a workflow needs an AI provider; provide the steps yourself or connect a provider")
            plan = await self._ai_plan(goal, project)
        plan = plan + [{"agent": "verifier", "task": "Verify that the goal was really achieved: " + goal[:1500]}]
        wid = uuid.uuid4().hex[:10]
        self.db.execute("INSERT INTO workflows(id,ts,goal,status,plan,cursor,steps,result,project,actor,pending,updated) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                        (wid, time.time(), redact_text(goal), "running", json.dumps(plan), 0, "[]", "", project, actor, "[]", time.time()))
        self.audit.log(actor, "workflow.created", {"id": wid, "steps": [p["agent"] for p in plan], "planned_by": "user" if steps is not None else "ai"})
        return await self.run(wid)

    # ---- execution
    async def run(self, wid: str) -> dict:
        with self._lock:
            if wid in self._active:
                raise WorkflowError("this workflow is already running")
            self._active.add(wid)
        try:
            return await self._run(wid)
        finally:
            with self._lock:
                self._active.discard(wid)

    def _finish(self, wid, status, result, **f):
        self._save(wid, status=status, result=redact_text(result)[:4000], pending="[]", **f)
        self.audit.log("system", "workflow.finish", {"id": wid, "status": status}, ok=status in ("completed", "executed_unverified"))
        return self.get(wid)

    async def _run(self, wid):
        r = self._row(wid)
        if not r:
            raise KeyError(wid)
        if r["status"] in TERMINAL:
            return self._view(r)
        plan, steps, cur = json.loads(r["plan"]), json.loads(r["steps"]), r["cursor"]
        self._save(wid, status="running", pending="[]")
        while cur < len(plan):
            if self.executor.halted:
                return self._finish(wid, "halted", "Stopped: the stop switch is active.", cursor=cur, steps=steps)
            st = plan[cur]
            is_verifier = st["agent"] == "verifier"
            prev = steps[-1]["result"] if steps and not is_verifier else None
            if is_verifier:
                prev = "\n".join(f"[{s['agent']}] {s['status']}: {s['result'][:600]}" for s in steps)
                if st.get("evidence"):
                    prev += "\n[results of read-only checks you asked the user to approve]\n" + st["evidence"]
            if is_verifier and not self.router.has_real_provider():
                return self._finish(wid, "executed_unverified", "All steps ran, but verification needs an AI provider. The result was NOT independently checked: look at it yourself.", cursor=cur, steps=steps)
            res = await self.agents.run(st["task"], st["agent"], r["project"], actor=f"workflow:{wid}", previous=prev, chain_id=wid)
            rec = {"agent": st["agent"], "task": st["task"][:200], "status": res["status"], "result": redact_text(res.get("result", ""))[:1500], "run_id": res.get("run_id"), "tools": res.get("steps", [])}
            if res["status"] == "waiting_approval":
                rec["approvals"] = res.get("pending_approvals", [])
                steps.append(rec)
                self._save(wid, status="waiting_approval", cursor=cur, steps=steps, pending=rec["approvals"])
                self.audit.log("system", "workflow.waiting", {"id": wid, "step": cur, "approvals": rec["approvals"]})
                return self.get(wid)
            steps.append(rec)
            if res["status"] != "completed":
                status = {"needs_ai": "needs_ai", "halted": "halted"}.get(res["status"], "failed")
                return self._finish(wid, status, f"Step {cur + 1} ({st['agent']}) ended with '{res['status']}': {rec['result'][:300]}", cursor=cur, steps=steps)
            if is_verifier:
                m = VERDICT.search(res.get("result", ""))
                yes = bool(m and m.group(1).lower() == "yes")
                return self._finish(wid, "completed" if yes else "unverified", res.get("result", "") if yes else "The Verifier could not confirm the result: " + res.get("result", "")[:600], cursor=cur + 1, steps=steps)
            cur += 1
            self._save(wid, cursor=cur, steps=steps)
        return self._finish(wid, "failed", "plan ended without a verifier", cursor=cur, steps=steps)

    async def resume(self, wid: str) -> dict:
        r = self._row(wid)
        if not r:
            raise KeyError(wid)
        if r["status"] != "waiting_approval":
            return self._view(r)
        appr = {a["id"]: a for a in self.executor.list_approvals()}
        st = [appr.get(i, {}).get("status", "missing") for i in json.loads(r["pending"] or "[]")]
        if any(s == "pending" for s in st):
            return self._view(r)
        steps, cur = json.loads(r["steps"]), r["cursor"]
        if any(s in ("rejected", "expired", "missing") for s in st):
            return self._finish(wid, "rejected", "An approval was rejected or expired; the workflow was stopped. Nothing further was executed.", steps=steps)
        plan = json.loads(r["plan"])
        if plan[cur]["agent"] == "verifier":                    # a verifier read was approved: give the verifier the result and let it answer
            ev = []
            for i in json.loads(r["pending"] or "[]"):
                rr = self.db.query("SELECT tool,result_json FROM approvals WHERE id=?", (i,))
                if rr:
                    ev.append(f"{rr[0]['tool']}: {redact_text(rr[0]['result_json'] or '')[:800]}")
            plan[cur]["evidence"] = "\n".join(ev)
            steps.pop()
            self._save(wid, plan=plan, steps=steps, status="running", pending="[]")
            self.audit.log("system", "workflow.resumed", {"id": wid, "step": cur, "verifier": True})
            return await self.run(wid)
        steps[-1]["status"] = "completed"
        steps[-1]["result"] = (steps[-1]["result"] + " | approved by you and executed; the next steps check the real state.")[:1500]
        self._save(wid, cursor=cur + 1, steps=steps, status="running", pending="[]")
        self.audit.log("system", "workflow.resumed", {"id": wid, "step": cur + 1})
        return await self.run(wid)

    def cancel(self, wid: str) -> dict:
        r = self._row(wid)
        if not r:
            raise KeyError(wid)
        if r["status"] in TERMINAL:
            return self._view(r)
        for aid in json.loads(r["pending"] or "[]"):
            try:
                self.executor.reject(aid, actor="workflow:cancel")
            except Exception:
                pass
        self.audit.log("user", "workflow.cancelled", {"id": wid})
        return self._finish(wid, "cancelled", "Cancelled by you. Pending approvals were rejected; nothing further will run.")
