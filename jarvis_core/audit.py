"""Append-only, hash-chained audit log. Tampering with any row breaks verify()."""
from __future__ import annotations
import hashlib
import json
import time
from .redact import redact


def _hash(prev, ts, actor, action, ok, detail):
    return hashlib.sha256(f"{prev}|{ts!r}|{actor}|{action}|{int(ok)}|{detail}".encode()).hexdigest()


class Audit:
    def __init__(self, db):
        self.db = db

    def log(self, actor: str, action: str, detail: dict | None = None, ok: bool = True) -> int:
        d = json.dumps(redact(detail or {}), sort_keys=True, ensure_ascii=False, default=str)
        if len(d) > 4000:
            d = d[:4000] + '..."truncated"'
        with self.db.tx():
            last = self.db.one("SELECT hash FROM audit ORDER BY seq DESC LIMIT 1")
            prev = last["hash"] if last else "GENESIS"
            ts = time.time()
            cur = self.db.execute(
                "INSERT INTO audit(ts,actor,action,ok,detail,prev_hash,hash) VALUES(?,?,?,?,?,?,?)",
                (ts, actor, action, int(ok), d, prev, _hash(prev, ts, actor, action, ok, d)))
            return cur.lastrowid

    def verify(self) -> dict:
        prev = "GENESIS"
        n = 0
        for r in self.db.query("SELECT * FROM audit ORDER BY seq"):
            n += 1
            if r["prev_hash"] != prev or r["hash"] != _hash(prev, r["ts"], r["actor"], r["action"], r["ok"], r["detail"]):
                return {"ok": False, "checked": n, "broken_at_seq": r["seq"]}
            prev = r["hash"]
        return {"ok": True, "checked": n, "broken_at_seq": None}

    def list(self, limit=100, action=None, actor=None) -> list[dict]:
        sql, p = "SELECT seq,ts,actor,action,ok,detail FROM audit WHERE 1=1", []
        if action:
            sql += " AND action LIKE ?"; p.append(action + "%")
        if actor:
            sql += " AND actor=?"; p.append(actor)
        sql += " ORDER BY seq DESC LIMIT ?"; p.append(max(1, min(int(limit), 500)))
        return self.db.query(sql, p)
