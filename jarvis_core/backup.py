"""Database backup / restore with integrity checks.
- Backups use SQLite's online backup API (consistent even while JARVIS runs), are verified (PRAGMA integrity_check) and
  hashed (SHA-256 in a manifest). Config backups contain NO secrets (no API keys, no admin token).
- Restore always makes a pre-restore backup first and needs an explicit confirmation phrase (enforced by the API).
HONEST LIMIT: backups live in the data folder on the same disk. Copy them elsewhere for real disaster protection."""
from __future__ import annotations
import hashlib
import json
import re
import sqlite3
import threading
import time
from pathlib import Path

NAME_RE = re.compile(r"^jarvis-\d{8}-\d{6}(?:-[a-z0-9-]{1,24})?\.db$")


class BackupError(Exception):
    pass


def _sha(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _integrity(path: Path) -> bool:
    try:
        c = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)
        try:
            return c.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        finally:
            c.close()
    except sqlite3.Error:
        return False


class BackupManager:
    def __init__(self, settings, db, audit, version: str = "dev"):
        self.settings, self.db, self.audit, self.version = settings, db, audit, version
        self.dir = settings.data_dir / "backups"
        self.dir.mkdir(parents=True, exist_ok=True)
        self._stop = threading.Event()
        self._thread = None
        self._lock = threading.Lock()

    def _config_snapshot(self) -> dict:
        s = self.settings
        return {"mode": s.mode, "billing_mode": s.billing_mode, "monthly_budget_usd": s.monthly_budget_usd,
                "free_providers": sorted(s.free_providers), "disabled_providers": sorted(s.disabled_providers),
                "models": {n: [list(m) for m in getattr(s, f"{n}_models", [])] for n in __import__("jarvis_core.config", fromlist=["PROVIDERS"]).PROVIDERS},
                "keys_included": False}

    def create(self, label: str = "manual", actor: str = "user") -> dict:
        label = re.sub(r"[^a-z-]", "", label.lower())[:20] or "manual"
        with self._lock:
            stamp = time.strftime("%Y%m%d-%H%M%S")
            name = f"jarvis-{stamp}-{label}.db"
            i = 1
            while (self.dir / name).exists():
                i += 1
                name = f"jarvis-{stamp}-{label}.db" if i == 1 else f"jarvis-{stamp}-{label}-{i}.db"
            dest = self.dir / name
            with self.db.lock:
                dst = sqlite3.connect(str(dest))
                try:
                    self.db.conn.backup(dst)
                finally:
                    dst.close()
            if not _integrity(dest):
                dest.unlink(missing_ok=True)
                raise BackupError("backup failed its integrity check and was discarded")
            mem = None
            try:
                c = sqlite3.connect(f"file:{dest.as_posix()}?mode=ro", uri=True)
                mem = c.execute("SELECT count(*) FROM memories").fetchone()[0]; c.close()
            except sqlite3.Error:
                pass
            man = {"name": name, "created": time.time(), "sha256": _sha(dest), "size": dest.stat().st_size, "app_version": self.version,
                   "label": label, "memories": mem, "config": self._config_snapshot()}
            (self.dir / (name + ".json")).write_text(json.dumps(man, indent=1), encoding="utf-8")
        self.audit.log(actor, "backup.create", {"name": name, "size": man["size"]})
        return man

    def _manifest(self, name: str) -> dict:
        if not NAME_RE.match(name):
            raise BackupError("invalid backup name")
        mp = self.dir / (name + ".json")
        if not (self.dir / name).is_file() or not mp.is_file():
            raise BackupError("no such backup")
        return json.loads(mp.read_text(encoding="utf-8"))

    def list(self) -> list[dict]:
        out = []
        for p in sorted(self.dir.glob("jarvis-*.db"), reverse=True):
            try:
                m = self._manifest(p.name)
                out.append({k: m[k] for k in ("name", "created", "size", "memories", "label", "app_version")})
            except (BackupError, ValueError, KeyError):
                continue
        return out

    def verify(self, name: str) -> dict:
        m = self._manifest(name)
        p = self.dir / name
        hash_ok = _sha(p) == m["sha256"]
        integ = _integrity(p)
        return {"name": name, "ok": hash_ok and integ, "hash_ok": hash_ok, "integrity_ok": integ}

    def restore(self, name: str, actor: str = "user") -> dict:
        v = self.verify(name)
        if not v["ok"]:
            raise BackupError(f"backup is damaged (hash_ok={v['hash_ok']}, integrity_ok={v['integrity_ok']}); live data left untouched")
        pre = self.create("pre-restore", actor="system")
        with self.db.lock:
            src = sqlite3.connect(f"file:{(self.dir / name).as_posix()}?mode=ro", uri=True)
            try:
                src.backup(self.db.conn)
            finally:
                src.close()
        self.audit.log(actor, "backup.restore", {"restored": name, "safety_backup": pre["name"]})
        return {"restored": name, "safety_backup": pre["name"]}

    def prune(self, keep: int = 14) -> int:
        auto = [b for b in self.list() if b["label"] == "auto"]
        n = 0
        for b in auto[keep:]:
            (self.dir / b["name"]).unlink(missing_ok=True); (self.dir / (b["name"] + ".json")).unlink(missing_ok=True); n += 1
        return n

    def latest(self) -> dict | None:
        l = self.list()
        return l[0] if l else None

    def auto_if_due(self, max_age_s: float = 24 * 3600) -> dict | None:
        autos = [b for b in self.list() if b["label"] == "auto"]
        if autos and time.time() - autos[0]["created"] < max_age_s:
            return None
        m = self.create("auto", actor="system")
        self.prune()
        return m

    def start(self, check_every_s: float = 3600):
        if self._thread and self._thread.is_alive():
            return
        def loop():
            while True:
                try:
                    self.auto_if_due()
                except Exception as e:
                    self.audit.log("system", "backup.error", {"error": type(e).__name__}, ok=False)
                if self._stop.wait(check_every_s):
                    return
        self._thread = threading.Thread(target=loop, name="jarvis-backup", daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()
