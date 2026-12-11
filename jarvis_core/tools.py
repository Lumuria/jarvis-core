"""Secure tool execution.
- Every tool declares a permission level (1 autonomous, 2 approval, 3 strict approval) matching spec section 18.
- Level 2/3 calls NEVER run directly: they create an approval bound to a hash of the exact arguments.
- Filesystem tools are confined to sandbox roots (realpath check defeats ../ and symlink escapes).
- Destructive ops back up / move to trash. A global halt switch blocks all execution.
- Every request/decision/execution is audited. Results are size-capped."""
from __future__ import annotations
import ast
import hashlib
import json
import operator
import os
import secrets
import shutil
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from .monitoring import system_snapshot

MAX_OUT = 20000


class ToolError(Exception):
    pass


@dataclass
class Tool:
    name: str
    description: str
    level: int
    schema: dict  # arg -> {"type": "string|integer|boolean", "required": bool}
    handler: Callable
    quiet: tuple = ()          # argument names that must never be written to the audit log (only their length)
    risk: Callable | None = None   # optional risk-based classifier: risk(args) -> Risk. Overrides the static level for THAT call


@dataclass
class Risk:
    """Result of classifying ONE concrete call. level 1 auto, 2 approval, 3 strict approval; 0 = refuse outright."""
    level: int
    category: str = ""          # action category, used to scope session approvals (e.g. "desktop.input")
    target: str = ""            # application / file / window the action touches ("" = none)
    expected: str = ""          # human-readable expected effect shown in the approval card
    deny: str = ""              # non-empty -> the call is refused with this message (never approvable)


MAX_SESSION_MIN = 60
MAX_SESSION_USES = 100
NO_SESSION_CATEGORIES = ("admin", "email.send", "files.delete", "security", "finance", "software")   # prefixes that can never be pre-approved


# ---------------------------------------------------------------- sandbox
class Sandbox:
    def __init__(self, roots: list[Path]):
        self.roots = [Path(os.path.realpath(r)) for r in roots]

    def add_root(self, r: Path):
        r = Path(os.path.realpath(r))
        if r not in self.roots:
            self.roots.append(r)

    def remove_root(self, r: Path, keep=()):
        r = Path(os.path.realpath(r))
        protected = {Path(os.path.realpath(k)) for k in keep}
        if r not in protected:
            self.roots = [x for x in self.roots if x != r] or self.roots

    def resolve(self, p: str) -> Path:
        if "\x00" in p:
            raise ToolError("invalid path")
        cand = Path(p)
        if not cand.is_absolute():
            cand = self.roots[0] / cand
        real = Path(os.path.realpath(cand))
        if not any(real == r or r in real.parents for r in self.roots):
            raise ToolError("path is outside the allowed sandbox")
        return real


_OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv,
        ast.Pow: operator.pow, ast.Mod: operator.mod, ast.FloorDiv: operator.floordiv, ast.USub: operator.neg, ast.UAdd: operator.pos}


MAX_CALC_BITS = 4096          # results above ~1200 digits are refused: nested powers/products could otherwise hang the app for minutes


def _bounded(v):
    if isinstance(v, int) and not isinstance(v, bool) and v.bit_length() > MAX_CALC_BITS:
        raise ToolError("number too large")
    if isinstance(v, float) and v != v:
        raise ToolError("not a number")
    return v


def _safe_eval(node):
    if isinstance(node, ast.Expression):
        return _safe_eval(node.body)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        return node.value
    if isinstance(node, ast.BinOp) and type(node.op) in _OPS:
        l, r = _safe_eval(node.left), _safe_eval(node.right)
        if isinstance(node.op, ast.Pow):
            if abs(r) > 100:
                raise ToolError("exponent too large")
            if isinstance(l, int) and isinstance(r, int) and r > 0 and l.bit_length() * r > MAX_CALC_BITS:
                raise ToolError("number too large")
        try:
            return _bounded(_OPS[type(node.op)](l, r))
        except OverflowError:
            raise ToolError("number too large")
    if isinstance(node, ast.UnaryOp) and type(node.op) in _OPS:
        return _bounded(_OPS[type(node.op)](_safe_eval(node.operand)))
    raise ToolError("unsupported expression")


# ---------------------------------------------------------------- executor
class ToolExecutor:
    def __init__(self, settings, db, audit, memory):
        self.settings, self.db, self.audit, self.memory = settings, db, audit, memory
        self.sandbox = Sandbox(settings.sandbox_roots)
        from .folders import AllowedFolders
        self.folders = AllowedFolders(settings, self.sandbox, audit)
        self.halted = False
        self.hook = None          # callable(kind, title, body) set by integrations
        self.tools: dict[str, Tool] = {}
        self._register_builtin()

    # -- registry
    def register(self, t: Tool):
        self.tools[t.name] = t

    def _register_builtin(self):
        S = lambda req=True: {"type": "string", "required": req}
        self.register(Tool("calc", "Evaluate an arithmetic expression.", 1, {"expression": S()}, self._calc))
        self.register(Tool("system_info", "Local host CPU load, memory, disk, uptime.", 1, {}, self._sysinfo))
        self.register(Tool("fs_list", "List a directory inside the sandbox.", 1, {"path": S(False)}, self._fs_list))
        self.register(Tool("fs_read", "Read a text file inside the sandbox (max 200KB).", 1, {"path": S()}, self._fs_read))
        self.register(Tool("memory_search", "Search persistent memory.", 1, {"query": S()}, self._mem_search))
        self.register(Tool("memory_add", "Store a fact in persistent memory.", 1,
                           {"content": S(), "category": S(False), "project": S(False)}, self._mem_add))
        self.register(Tool("memory_review", "Suggest memory clean-up: near-duplicate groups and stale entries (read only, changes nothing).", 1, {}, lambda a: self.memory.review()))
        self.register(Tool("memory_archive", "Archive a memory so it is no longer used in answers (reversible).", 2, {"id": {"type": "integer", "required": True}},
                           lambda a: {"archived": self.memory.archive(int(a["id"]), True, "tool")},
                           risk=lambda a: Risk(2, "memory.write", "memory", f"archives memory {a.get('id')} (kept, restorable, no longer used in answers)")))
        self.register(Tool("memory_forget", "Permanently delete all memories matching a topic (approval card lists them).", 3, {"query": S()},
                           lambda a: {k: v for k, v in self.memory.forget(a["query"], True, "tool").items() if k == "deleted"},
                           risk=self._risk_forget))
        self.register(Tool("docs_search", "Search the user's uploaded documents (returns passages).", 1, {"query": S()}, self._docs_search))
        self.register(Tool("audit_recent", "Recent audit-log entries (read only; secrets are already redacted).", 1, {"limit": {"type": "integer", "required": False}}, self._audit_recent))
        self.register(Tool("monitor_status", "Current IT monitoring state: checks up/down, active alerts, latest host metrics.", 1, {}, self._monitor_status))
        self.register(Tool("task_list", "List open tasks.", 1, {"project": S(False)}, self._task_list))
        self.register(Tool("task_add", "Add a task to a project.", 1, {"title": S(), "project": S(False)}, self._task_add))
        self.register(Tool("fs_write", "Create/overwrite a file in the sandbox (existing file is backed up).", 2,
                           {"path": S(), "content": S(), "overwrite": {"type": "boolean", "required": False}}, self._fs_write))
        self.register(Tool("fs_delete", "Delete a sandbox file (moved to trash, recoverable).", 3, {"path": S()}, self._fs_delete))

    def describe(self) -> list[dict]:
        return [{"name": t.name, "description": t.description, "level": t.level, "args": t.schema} for t in self.tools.values()]

    # -- validation
    @staticmethod
    def _validate(t: Tool, args: dict):
        if not isinstance(args, dict):
            raise ToolError("args must be an object")
        extra = set(args) - set(t.schema)
        if extra:
            raise ToolError(f"unknown arguments: {sorted(extra)}")
        for k, spec in t.schema.items():
            if k not in args:
                if spec.get("required"):
                    raise ToolError(f"missing argument: {k}")
                continue
            ty = {"string": str, "integer": int, "boolean": bool}[spec["type"]]
            if not isinstance(args[k], ty) or (ty is int and isinstance(args[k], bool)):
                raise ToolError(f"argument '{k}' must be {spec['type']}")

    def _audit_args(self, tool: str, args: dict) -> dict:
        t = self.tools.get(tool)
        return {k: (f"<{len(v)} chars>" if t and k in t.quiet and isinstance(v, str) else v) for k, v in args.items()} if isinstance(args, dict) else {}

    @staticmethod
    def _ahash(tool, args):
        return hashlib.sha256(json.dumps([tool, args], sort_keys=True).encode()).hexdigest()

    # -- public API
    def classify(self, t: Tool, args: dict) -> Risk:
        if t.risk is None:
            return Risk(t.level, category=t.name)
        r = t.risk(args)
        return r if isinstance(r, Risk) else Risk(t.level, category=t.name)

    def _active_grant(self, category: str, target: str):
        now = time.time()
        return self.db.one("SELECT * FROM session_grants WHERE revoked=0 AND expires>? AND uses<max_uses AND category=? AND target=? ORDER BY expires DESC LIMIT 1",
                           (now, category, target))

    def execute(self, tool: str, args: dict, source: str = "user", reason: str = "") -> dict:
        t = self.tools.get(tool)
        if not t:
            return {"status": "error", "error": f"unknown tool '{tool}'"}
        if self.halted:
            self.audit.log(source, "tool.blocked_halted", {"tool": tool}, ok=False)
            return {"status": "error", "error": "execution halted by stop switch"}
        try:
            self._validate(t, args)
            risk = self.classify(t, args)
        except ToolError as e:
            self.audit.log(source, "tool.invalid", {"tool": tool, "error": str(e)}, ok=False)
            return {"status": "error", "error": str(e)}
        if risk.deny:
            self.audit.log(source, "tool.denied_by_policy", {"tool": tool, "why": risk.deny[:200]}, ok=False)
            return {"status": "error", "error": "refused by policy: " + risk.deny}
        level = max(1, min(3, risk.level))
        if level == 1:
            return self._run(t, args, source)
        if level == 2 and risk.category:
            g = self._active_grant(risk.category, risk.target)
            if g:
                self.db.execute("UPDATE session_grants SET uses=uses+1 WHERE id=?", (g["id"],))
                self.audit.log(source, "session_grant.used", {"grant": g["id"], "tool": tool, "category": risk.category, "target": risk.target})
                return self._run(t, args, f"session:{g['id']}")
        aid = secrets.token_urlsafe(6)
        now = time.time()
        self.db.execute("INSERT INTO approvals(id,tool,args_json,args_hash,level,status,source,requested,expires,reason,category,target,expected,risk) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (aid, tool, json.dumps(args), self._ahash(tool, args), level, "pending", source, now, now + self.settings.approval_ttl_s,
                         (reason or "")[:300], risk.category, risk.target, (risk.expected or t.description)[:400], {1: "low", 2: "medium", 3: "high"}[level]))
        self.audit.log(source, "approval.requested", {"id": aid, "tool": tool, "level": level, "category": risk.category, "target": risk.target, "args": self._audit_args(tool, args)})
        if self.hook:
            self.hook("approval_pending", tool, f"approval id {aid} (level {level}) is waiting in the dashboard")
        return {"status": "pending_approval", "approval_id": aid, "level": level,
                "message": f"Level {level} action requires approval" + (f"; confirm with text 'APPROVE {aid}'" if level == 3 else "")}

    def approve(self, aid: str, confirm_text: str = "", actor="user", session_minutes: int = 0) -> dict:
        a = self.db.one("SELECT * FROM approvals WHERE id=?", (aid,))
        if not a:
            return {"status": "error", "error": "unknown approval"}
        if a["status"] != "pending":
            return {"status": "error", "error": f"approval is {a['status']}"}
        if time.time() > a["expires"]:
            self.db.execute("UPDATE approvals SET status='expired',decided=? WHERE id=?", (time.time(), aid))
            self.audit.log(actor, "approval.expired", {"id": aid}, ok=False)
            return {"status": "error", "error": "approval expired"}
        if a["level"] >= 3 and confirm_text != f"APPROVE {aid}":
            return {"status": "error", "error": f"Level 3 requires confirm_text exactly 'APPROVE {aid}'"}
        t = self.tools[a["tool"]]
        args = json.loads(a["args_json"])
        if self._ahash(a["tool"], args) != a["args_hash"]:
            self.db.execute("UPDATE approvals SET status='rejected',decided=? WHERE id=?", (time.time(), aid))
            self.audit.log(actor, "approval.tamper_detected", {"id": aid}, ok=False)
            return {"status": "error", "error": "arguments changed since request"}
        if self.halted:
            return {"status": "error", "error": "execution halted by stop switch"}
        grant = None
        if session_minutes:
            if a["level"] != 2:
                return {"status": "error", "error": "session approval is only possible for level 2 actions (never level 3)"}
            if not a.get("category") or a["category"].startswith(NO_SESSION_CATEGORIES):
                return {"status": "error", "error": "this action category can never be pre-approved for a session"}
            if not a.get("target"):
                return {"status": "error", "error": "session approval needs a specific target application/file; this action has none"}
            mins = max(1, min(int(session_minutes), MAX_SESSION_MIN))
            gid = secrets.token_urlsafe(5); now = time.time()
            self.db.execute("INSERT INTO session_grants(id,category,target,created,expires,max_uses,source_approval) VALUES(?,?,?,?,?,?,?)",
                            (gid, a["category"], a["target"], now, now + mins * 60, MAX_SESSION_USES, aid))
            grant = {"id": gid, "category": a["category"], "target": a["target"], "minutes": mins, "max_uses": MAX_SESSION_USES}
            self.audit.log(actor, "session_grant.created", grant)
        self.db.execute("UPDATE approvals SET status='approved',decided=? WHERE id=?", (time.time(), aid))
        self.audit.log(actor, "approval.approved", {"id": aid, "tool": a["tool"]})
        res = self._run(t, args, f"approved:{a['source']}")
        self.db.execute("UPDATE approvals SET result_json=? WHERE id=?", (json.dumps(res, default=str)[:MAX_OUT], aid))
        if grant:
            res = {**res, "session_grant": grant}
        return res

    def reject(self, aid: str, actor="user") -> dict:
        a = self.db.one("SELECT status FROM approvals WHERE id=?", (aid,))
        if not a or a["status"] != "pending":
            return {"status": "error", "error": "no pending approval with that id"}
        self.db.execute("UPDATE approvals SET status='rejected',decided=? WHERE id=?", (time.time(), aid))
        self.audit.log(actor, "approval.rejected", {"id": aid})
        return {"status": "rejected"}

    def list_approvals(self, status=None):
        rows = self.db.query("SELECT id,tool,args_json,level,status,source,requested,expires,decided,reason,category,target,expected,risk FROM approvals"
                             + (" WHERE status=?" if status else "") + " ORDER BY requested DESC LIMIT 100", (status,) if status else ())
        now = time.time()
        for r in rows:
            if r["status"] == "pending" and now > r["expires"]:
                r["status"] = "expired"
        return rows

    def list_grants(self):
        now = time.time()
        return [{**g, "active": not g["revoked"] and g["expires"] > now and g["uses"] < g["max_uses"]}
                for g in self.db.query("SELECT * FROM session_grants ORDER BY created DESC LIMIT 50")]

    def revoke_grant(self, gid: str, actor="user") -> dict:
        n = self.db.execute("UPDATE session_grants SET revoked=1 WHERE id=? AND revoked=0", (gid,)).rowcount
        if n:
            self.audit.log(actor, "session_grant.revoked", {"id": gid})
        return {"status": "revoked" if n else "error", **({} if n else {"error": "no such active grant"})}

    def set_halt(self, halted: bool, actor="user"):
        if halted:   # STOP also withdraws every session pre-approval
            self.db.execute("UPDATE session_grants SET revoked=1 WHERE revoked=0")
        self.halted = halted
        self.audit.log(actor, "system.halt" if halted else "system.resume", {})

    def _run(self, t: Tool, args: dict, source: str) -> dict:
        try:
            out = t.handler(args)
            s = out if isinstance(out, str) else json.dumps(out, default=str, ensure_ascii=False)
            truncated = len(s) > MAX_OUT
            self.audit.log(source, "tool.executed", {"tool": t.name, "args": self._audit_args(t.name, args), "truncated": truncated})
            return {"status": "completed", "tool": t.name, "result": s[:MAX_OUT], "truncated": truncated}
        except ToolError as e:
            self.audit.log(source, "tool.failed", {"tool": t.name, "error": str(e)}, ok=False)
            return {"status": "error", "error": str(e)}
        except Exception as e:  # never leak stack traces to callers
            self.audit.log(source, "tool.failed", {"tool": t.name, "error": type(e).__name__}, ok=False)
            return {"status": "error", "error": f"{type(e).__name__} while running tool"}

    # -- handlers
    def _calc(self, a):
        try:
            return str(_safe_eval(ast.parse(a["expression"], mode="eval")))
        except (SyntaxError, ZeroDivisionError, OverflowError) as e:
            raise ToolError(f"cannot evaluate: {type(e).__name__}")

    def _sysinfo(self, a):
        return system_snapshot([str(self.settings.data_dir)])

    def _fs_list(self, a):
        p = self.sandbox.resolve(a.get("path", "."))
        if not p.is_dir():
            raise ToolError("not a directory")
        return [{"name": c.name, "type": "dir" if c.is_dir() else "file", "size": c.stat().st_size if c.is_file() else None}
                for c in sorted(p.iterdir())[:500]]

    def _fs_read(self, a):
        p = self.sandbox.resolve(a["path"])
        if not p.is_file():
            raise ToolError("not a file")
        if p.stat().st_size > 200_000:
            raise ToolError("file too large (max 200KB)")
        try:
            return p.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            raise ToolError("not a UTF-8 text file")

    MAX_WRITE_CHARS = 5_000_000

    def _fs_write(self, a):
        if not isinstance(a.get("content"), str):
            raise ToolError("content must be text")
        if len(a["content"]) > self.MAX_WRITE_CHARS:
            raise ToolError("content too large (max 5 million characters)")
        p = self.sandbox.resolve(a["path"])
        if p.exists():
            if not a.get("overwrite"):
                raise ToolError("file exists; pass overwrite=true")
            bdir = self.settings.data_dir / "backups"
            bdir.mkdir(exist_ok=True)
            shutil.copy2(p, bdir / f"{time.time_ns()}_{p.name}")      # ns: two overwrites in one second must not replace the first backup
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_name(p.name + ".jarvis-tmp")
        tmp.write_text(a["content"], encoding="utf-8")
        os.replace(tmp, p)
        return f"wrote {len(a['content'])} chars to {p.name}"

    def _fs_delete(self, a):
        p = self.sandbox.resolve(a["path"])
        if p in self.sandbox.roots:
            raise ToolError("refusing to delete a sandbox root")
        if not p.is_file():
            raise ToolError("only single files can be deleted")
        tdir = self.settings.data_dir / "trash"
        tdir.mkdir(exist_ok=True)
        dest = tdir / f"{int(time.time())}_{p.name}"
        shutil.move(str(p), dest)
        return f"moved to trash as {dest.name}"

    def _risk_forget(self, a):
        try:
            hits = self.memory.forget(a.get("query", ""), False)["matches"]
        except ValueError as e:
            return Risk(0, deny=str(e))
        if not hits:
            return Risk(0, deny="no memory matches that topic")
        return Risk(3, "memory.delete", "memory", f"PERMANENTLY deletes {len(hits)} memories: " + " | ".join(h["content"][:60] for h in hits[:5]))

    def _mem_search(self, a):
        return [{"id": m["id"], "category": m["category"], "content": m["content"]} for m in self.memory.search(a["query"], limit=10)]

    def _docs_search(self, a):
        return [{"document": h["document"], "part": h["chunk"] + 1, "text": h["text"][:600]} for h in self.memory.docs.search(a["query"], 4)]

    def _audit_recent(self, a):
        return [{"ts": r["ts"], "actor": r["actor"], "action": r["action"], "ok": bool(r["ok"])} for r in self.audit.list(max(1, min(int(a.get("limit", 30)), 100)))]

    def _monitor_status(self, a):
        m = getattr(self, "monitor", None)
        if m is None:
            raise ToolError("monitoring is not available")
        o = m.overview()
        return {"checks": [{"name": c["name"], "state": c["state"], "last": (c["last"] or {}).get("detail")} for c in o["checks"]], "active_alerts": o["active_alerts"], "host": o["host_latest"]}

    def _task_list(self, a):
        q, p = "SELECT id,project,title,status,priority,due FROM tasks WHERE status!='done'", []
        if a.get("project"):
            q += " AND project=?"; p.append(a["project"])
        return self.db.query(q + " ORDER BY priority, id LIMIT 50", p)

    def _task_add(self, a):
        proj = (a.get("project") or "Inbox")[:80]
        if not self.db.one("SELECT 1 FROM projects WHERE name=?", (proj,)):
            self.db.execute("INSERT INTO projects(name,description,created) VALUES(?,?,?)", (proj, "", time.time()))
        now = time.time()
        cur = self.db.execute("INSERT INTO tasks(project,title,status,priority,created,updated) VALUES(?,?,?,?,?,?)", (proj, a["title"][:200], "todo", 2, now, now))
        return {"id": cur.lastrowid, "project": proj}

    def _mem_add(self, a):
        return self.memory.add(a["content"], a.get("category", "general"), a.get("project"), actor="tool")
