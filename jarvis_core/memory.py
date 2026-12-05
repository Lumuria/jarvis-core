"""Persistent structured memory: FTS5 keyword retrieval, duplicate detection, versioning, deletion.
Semantic/vector retrieval is NOT implemented (Phase 8 / see ROADMAP)."""
from __future__ import annotations
import hashlib
import re
import time
from .redact import contains_secret

CATEGORIES = ["general", "user_preferences", "business", "active_projects", "completed_projects",
              "technical_environments", "development_configs", "troubleshooting", "decisions",
              "contacts", "tasks_reminders", "workflows", "documentation"]


class MemoryRefused(ValueError):
    pass


def _norm(t: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s]", " ", t.lower(), flags=re.U)).strip()


def _tokens(t: str) -> set:
    return set(_norm(t).split())


def _jaccard(a: set, b: set) -> float:
    return len(a & b) / len(a | b) if a and b else 0.0


class MemoryStore:
    def __init__(self, db, audit=None):
        self.db, self.audit = db, audit
        from .retrieval import DocumentStore
        self.docs = DocumentStore(db, audit)

    def hybrid(self, q: str, k: int = 5) -> list[dict]:
        from .retrieval import hybrid_memories
        return hybrid_memories(self, q, k)

    def _check(self, content, category):
        if not content or not content.strip():
            raise MemoryRefused("empty content")
        if category not in CATEGORIES:
            raise MemoryRefused(f"unknown category '{category}'")
        if len(content) > 20000:
            raise MemoryRefused("content too long (max 20000 chars)")
        if contains_secret(content):
            raise MemoryRefused("content looks like a credential/secret; secrets are never stored in memory")

    def add(self, content: str, category: str = "general", project: str | None = None, actor="user") -> dict:
        content = content.strip()
        self._check(content, category)
        h = hashlib.sha256(_norm(content).encode()).hexdigest()
        existing = self.db.one("SELECT id FROM memories WHERE norm_hash=?", (h,))
        if existing:
            return {"id": existing["id"], "duplicate": True, "reason": "identical"}
        toks = _tokens(content)
        for c in self.search(content, limit=5, _raw=True):
            if _jaccard(toks, _tokens(c["content"])) >= 0.85:
                return {"id": c["id"], "duplicate": True, "reason": "near-identical"}
        now = time.time()
        with self.db.tx():
            cur = self.db.execute(
                "INSERT INTO memories(category,project,content,norm_hash,version,created,updated) VALUES(?,?,?,?,1,?,?)",
                (category, project, content, h, now, now))
            self.db.execute("INSERT INTO memories_fts(rowid,content,category,project) VALUES(?,?,?,?)",
                            (cur.lastrowid, content, category, project or ""))
        if self.audit:
            self.audit.log(actor, "memory.add", {"id": cur.lastrowid, "category": category, "project": project})
        return {"id": cur.lastrowid, "duplicate": False}

    def get(self, mid: int):
        return self.db.one("SELECT * FROM memories WHERE id=?", (mid,))

    def search(self, q: str = "", category=None, project=None, limit=20, _raw=False) -> list[dict]:
        toks = re.findall(r"\w+", q or "", flags=re.U)[:24]
        params: list = []
        if toks:
            match = " OR ".join('"%s"' % t.replace('"', "") for t in toks)
            sql = ("SELECT m.*, bm25(memories_fts) AS score FROM memories_fts JOIN memories m ON m.id=memories_fts.rowid "
                   "WHERE memories_fts MATCH ?")
            params.append(match)
            order = " ORDER BY score"
        else:
            sql, order = "SELECT m.*, 0.0 AS score FROM memories m WHERE 1=1", " ORDER BY m.updated DESC"
        if category:
            sql += " AND m.category=?"; params.append(category)
        if project:
            sql += " AND m.project=?"; params.append(project)
        params.append(min(int(limit), 200))
        return self.db.query(sql + order + " LIMIT ?", params)

    def update(self, mid: int, content: str, actor="user") -> dict:
        cur = self.get(mid)
        if not cur:
            raise KeyError(mid)
        content = content.strip()
        self._check(content, cur["category"])
        h = hashlib.sha256(_norm(content).encode()).hexdigest()
        clash = self.db.one("SELECT id FROM memories WHERE norm_hash=? AND id!=?", (h, mid))
        if clash:
            raise MemoryRefused(f"identical memory already exists (id {clash['id']})")
        now = time.time()
        with self.db.tx():
            self.db.execute("INSERT INTO memory_versions(memory_id,version,content,changed) VALUES(?,?,?,?)",
                            (mid, cur["version"], cur["content"], now))
            self.db.execute("UPDATE memories SET content=?,norm_hash=?,version=version+1,updated=? WHERE id=?",
                            (content, h, now, mid))
            self.db.execute("UPDATE memories_fts SET content=? WHERE rowid=?", (content, mid))
        if self.audit:
            self.audit.log(actor, "memory.update", {"id": mid, "new_version": cur["version"] + 1})
        return self.get(mid)

    def delete(self, mid: int, actor="user") -> bool:
        if not self.get(mid):
            return False
        with self.db.tx():
            self.db.execute("DELETE FROM memories WHERE id=?", (mid,))
            self.db.execute("DELETE FROM memory_versions WHERE memory_id=?", (mid,))
            self.db.execute("DELETE FROM memories_fts WHERE rowid=?", (mid,))
        if self.audit:
            self.audit.log(actor, "memory.delete", {"id": mid})
        return True

    def versions(self, mid: int):
        return self.db.query("SELECT version,content,changed FROM memory_versions WHERE memory_id=? ORDER BY version DESC", (mid,))

    def stats(self) -> dict:
        rows = self.db.query("SELECT category, COUNT(*) n FROM memories GROUP BY category")
        return {"total": sum(r["n"] for r in rows), "by_category": {r["category"]: r["n"] for r in rows}}
