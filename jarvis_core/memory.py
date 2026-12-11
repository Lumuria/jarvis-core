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

    def search(self, q: str = "", category=None, project=None, limit=20, _raw=False, archived=False) -> list[dict]:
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
        if not archived:
            sql += " AND m.archived=0"
        if category:
            sql += " AND m.category=?"; params.append(category)
        if project:
            sql += " AND m.project=?"; params.append(project)
        params.append(max(1, min(int(limit), 200)))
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

    # ---- Slice 23: curation (nothing here deletes or merges by itself)
    def pin(self, mid: int, on=True, actor="user") -> bool:
        if not self.get(mid):
            return False
        self.db.execute("UPDATE memories SET pinned=? WHERE id=?", (1 if on else 0, mid))
        if self.audit:
            self.audit.log(actor, "memory.pin", {"id": mid, "on": bool(on)})
        return True

    def archive(self, mid: int, on=True, actor="user") -> bool:
        """Archived memories stay stored and restorable but are never retrieved into chat."""
        if not self.get(mid):
            return False
        self.db.execute("UPDATE memories SET archived=?, pinned=CASE WHEN ? THEN 0 ELSE pinned END WHERE id=?", (1 if on else 0, 1 if on else 0, mid))
        if self.audit:
            self.audit.log(actor, "memory.archive", {"id": mid, "on": bool(on)})
        return True

    def touch(self, ids):
        now = time.time()
        for i in ids:
            self.db.execute("UPDATE memories SET use_count=use_count+1,last_used=? WHERE id=?", (now, i))

    def review(self, stale_days=90, similar=0.6, limit=50) -> dict:
        """Suggestions only: groups of near-duplicates and memories never used / not touched for stale_days (pinned are exempt)."""
        rows = self.db.query("SELECT id,category,content,pinned,updated,last_used,use_count FROM memories WHERE archived=0 ORDER BY id LIMIT 3000")
        toks = {r["id"]: _tokens(r["content"]) for r in rows}
        seen, groups = set(), []
        for i, a in enumerate(rows):
            if a["id"] in seen:
                continue
            grp = [a["id"]]
            for b in rows[i + 1:]:
                if b["id"] not in seen and a["category"] == b["category"] and _jaccard(toks[a["id"]], toks[b["id"]]) >= similar:
                    grp.append(b["id"])
            if len(grp) > 1:
                seen.update(grp)
                groups.append([{"id": r["id"], "content": r["content"][:200]} for r in rows if r["id"] in grp])
        cutoff = time.time() - stale_days * 86400
        stale = [{"id": r["id"], "content": r["content"][:200], "category": r["category"]} for r in rows
                 if not r["pinned"] and max(r["updated"], r["last_used"] or 0) < cutoff]
        return {"duplicate_groups": groups[:limit], "stale": stale[:limit], "stale_days": stale_days}

    def forget(self, query: str, confirm=False, actor="user") -> dict:
        """Delete every memory matching a topic. Without confirm=True it only previews what would go (archived ones included)."""
        if not (query or "").strip():
            raise MemoryRefused("say what to forget")
        hits = self.search(query, limit=200, archived=True)
        out = [{"id": h["id"], "content": h["content"][:200]} for h in hits]
        if confirm:
            for h in hits:
                self.delete(h["id"], actor)
        return {"matches": out, "deleted": len(out) if confirm else 0}

    def stats(self) -> dict:
        rows = self.db.query("SELECT category, COUNT(*) n FROM memories GROUP BY category")
        return {"total": sum(r["n"] for r in rows), "by_category": {r["category"]: r["n"] for r in rows}}
