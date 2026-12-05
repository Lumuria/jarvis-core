"""Database backup / restore with integrity checks.
- Backups use SQLite's online backup API (consistent even while JARVIS runs), are verified (PRAGMA integrity_check) and
  hashed (SHA-256 in a manifest). Config backups contain NO secrets (no API keys, no admin token).
- Restore always makes a pre-restore backup first and needs an explicit confirmation phrase (enforced by the API).
HONEST LIMIT: backups live in the data folder on the same disk. Copy them elsewhere for real disaster protection."""
from __future__ import annotations
import hashlib
import json
import os
import re
import shutil
import sqlite3
import tempfile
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
        self.ext_file = settings.data_dir / "backup_external.json"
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
        man["external"] = self.push_external(name)      # never raises: a failing NAS must not lose the local backup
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

    # ------------------------------------------------------------------ external destination (folder / drive / NAS / UNC)
    def ext_config(self) -> dict:
        try:
            d = json.loads(self.ext_file.read_text(encoding="utf-8"))
            return d if isinstance(d, dict) else {}
        except (OSError, ValueError):
            return {}

    def _ext_save(self, cfg: dict):
        tmp = self.ext_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(cfg), encoding="utf-8")
        os.replace(tmp, self.ext_file)

    def _ext_dir(self) -> Path | None:
        c = self.ext_config()
        return Path(c["path"]) if c.get("path") and c.get("enabled", True) else None

    def validate_destination(self, path: str) -> Path:
        if not path or not path.strip() or "\x00" in path or len(path) > 500:
            raise BackupError("enter the full path of a folder, e.g. D:\\JarvisBackups or \\\\nas\\share\\jarvis")
        p = Path(path.strip())
        if not p.is_absolute():
            raise BackupError("the destination must be a full (absolute) path")
        try:
            if not p.exists():
                if not p.parent.is_dir():
                    raise BackupError("the parent folder does not exist or is not reachable")
                p.mkdir()
            r = p.resolve()
        except OSError as e:
            raise BackupError(f"cannot reach that location ({type(e).__name__})")
        if not r.is_dir():
            raise BackupError("that path is a file, not a folder")
        if len(r.parts) <= 1:
            raise BackupError("choose a folder, not the root of a drive")
        for guarded in (self.settings.data_dir.resolve(), self.dir.resolve()):
            if r == guarded or guarded in r.parents or r in guarded.parents:
                raise BackupError("the destination may not be (or contain, or sit inside) JARVIS's own data/backup folder")
        probe = r / f".jarvis-probe-{os.getpid()}"
        try:
            probe.write_text("probe", encoding="utf-8")
            ok = probe.read_text(encoding="utf-8") == "probe"
            probe.unlink()
        except OSError as e:
            raise BackupError(f"the folder is not writable ({type(e).__name__})")
        if not ok:
            raise BackupError("the folder did not return what was written to it")
        return r

    def set_external(self, path: str, enabled: bool = True, keep: int = 30) -> dict:
        r = self.validate_destination(path)
        cfg = self.ext_config()
        cfg.update({"path": str(r), "enabled": bool(enabled), "keep": max(1, min(int(keep), 365))})
        self._ext_save(cfg)
        self.audit.log("user", "backup.external.set", {"enabled": cfg["enabled"], "keep": cfg["keep"]})
        return self.ext_status()

    def clear_external(self) -> dict:
        try:
            self.ext_file.unlink()
        except FileNotFoundError:
            pass
        self.audit.log("user", "backup.external.clear", {})
        return self.ext_status()

    def ext_status(self) -> dict:
        c = self.ext_config()
        if not c.get("path"):
            return {"configured": False}
        d = Path(c["path"])
        try:
            reachable = d.is_dir()
        except OSError:
            reachable = False
        return {"configured": True, "path": c["path"], "enabled": c.get("enabled", True), "keep": c.get("keep", 30), "reachable": reachable,
                "last": c.get("last"), "count": len(self.list_external()) if reachable else None}

    def _integrity_remote(self, p: Path) -> bool:
        """SQLite must not be opened in place on a network share (WAL/locking is unsafe there): check a local temp copy."""
        with tempfile.TemporaryDirectory(prefix="jarvis-verify-") as t:
            tmp = Path(t) / "check.db"
            shutil.copyfile(p, tmp)
            return _integrity(tmp)

    def _copy_atomic(self, src: Path, dst: Path):
        part = dst.with_name(dst.name + ".part")
        try:
            shutil.copyfile(src, part)
            os.replace(part, dst)
        finally:
            try:
                part.unlink()
            except OSError:
                pass

    def push_external(self, name: str) -> dict:
        d = self._ext_dir()
        if d is None:
            return {"status": "not_configured"}
        cfg = self.ext_config()
        try:
            m = self._manifest(name)
            if not d.is_dir():
                raise BackupError("the destination is not reachable (drive removed, NAS offline or share unavailable)")
            self._copy_atomic(self.dir / name, d / name)
            self._copy_atomic(self.dir / (name + ".json"), d / (name + ".json"))
            if _sha(d / name) != m["sha256"] or not self._integrity_remote(d / name):
                for f in (d / name, d / (name + ".json")):
                    f.unlink(missing_ok=True)
                raise BackupError("the copy failed verification and was removed")
            res = {"status": "ok", "name": name, "at": time.time()}
        except (OSError, BackupError) as e:
            res = {"status": "failed", "name": name, "at": time.time(), "error": str(e)[:200]}
        cfg["last"] = res
        try:
            self._ext_save(cfg)
        except OSError:
            pass
        self.audit.log("system", "backup.external.push", {"name": name, "status": res["status"]}, ok=res["status"] == "ok")
        if res["status"] == "ok":
            self.prune_external(cfg.get("keep", 30))
        return res

    def _ext_manifest(self, name: str) -> dict:
        d = self._ext_dir()
        if d is None:
            raise BackupError("no external destination configured")
        if not NAME_RE.match(name):
            raise BackupError("invalid backup name")
        try:
            if not (d / name).is_file() or not (d / (name + ".json")).is_file():
                raise BackupError("no such backup at the external destination")
            return json.loads((d / (name + ".json")).read_text(encoding="utf-8"))
        except OSError as e:
            raise BackupError(f"destination not reachable ({type(e).__name__})")
        except ValueError:
            raise BackupError("the external manifest is damaged")

    def list_external(self) -> list[dict]:
        d = self._ext_dir()
        out = []
        try:
            files = sorted(d.glob("jarvis-*.db"), reverse=True) if d else []
        except OSError:
            return []
        for p in files:
            try:
                m = self._ext_manifest(p.name)
                out.append({k: m.get(k) for k in ("name", "created", "size", "memories", "label", "app_version")})
            except BackupError:
                continue
        return out

    def verify_external(self, name: str) -> dict:
        m = self._ext_manifest(name)
        p = self._ext_dir() / name
        h = _sha(p) == m["sha256"]
        i = self._integrity_remote(p) if h else False
        return {"name": name, "ok": h and i, "hash_ok": h, "integrity_ok": i, "where": "external"}

    def fetch_external(self, name: str) -> str:
        """Copy an external backup into the local backup folder (verified) so the normal restore can use it."""
        m = self._ext_manifest(name)
        v = self.verify_external(name)
        if not v["ok"]:
            raise BackupError(f"the external copy is damaged (hash_ok={v['hash_ok']}, integrity_ok={v['integrity_ok']}); nothing was changed")
        d = self._ext_dir()
        if (self.dir / name).exists():
            if _sha(self.dir / name) != m["sha256"]:
                raise BackupError("a different local backup with the same name exists; refusing to overwrite it")
        else:
            self._copy_atomic(d / name, self.dir / name)
        self._copy_atomic(d / (name + ".json"), self.dir / (name + ".json"))
        if _sha(self.dir / name) != m["sha256"]:
            (self.dir / name).unlink(missing_ok=True); (self.dir / (name + ".json")).unlink(missing_ok=True)
            raise BackupError("the fetched copy failed verification and was removed")
        return name

    def restore_external(self, name: str, actor: str = "user") -> dict:
        self.fetch_external(name)
        r = self.restore(name, actor)
        r["from"] = "external"
        return r

    def sync_external(self) -> dict:
        have = {b["name"] for b in self.list_external()}
        pushed = failed = 0
        for b in self.list():
            if b["name"] in have:
                continue
            if self.push_external(b["name"])["status"] == "ok":
                pushed += 1
            else:
                failed += 1
        return {"pushed": pushed, "failed": failed}

    def prune_external(self, keep: int = 30) -> int:
        n = 0
        d = self._ext_dir()
        for b in [x for x in self.list_external() if x["label"] == "auto"][keep:]:
            for f in (d / b["name"], d / (b["name"] + ".json")):
                try:
                    f.unlink()
                except OSError:
                    pass
            n += 1
        return n

    # ------------------------------------------------------------------ settings-only restore
    def restore_config(self, name: str, actor: str = "user") -> dict:
        """Restore NON-SECRET provider settings (model lists, 'free' declarations) from a backup's manifest.
        Never touches API keys, billing mode, allow_paid or the budget: restoring a file can never turn paid usage on."""
        from .config import PROVIDERS
        m = self._manifest(name)
        cfg = m.get("config") or {}
        changed = []
        for n, models in (cfg.get("models") or {}).items():
            if n not in PROVIDERS or not isinstance(models, list):
                continue
            clean = [(str(x[0])[:100], int(x[1])) for x in models if isinstance(x, (list, tuple)) and len(x) == 2 and isinstance(x[0], str) and str(x[1]).isdigit() and 1 <= int(x[1]) <= 3]
            if clean:
                self.settings.save_provider(n, None, clean)
                changed.append(n)
        for n in cfg.get("free_providers") or []:
            if n in PROVIDERS:
                self.settings.save_provider(n, None, None, True)
        self.audit.log(actor, "backup.restore_config", {"from": name, "providers": changed})
        return {"restored_from": name, "providers": changed, "untouched": ["api_keys", "billing_mode", "allow_paid", "monthly_budget"]}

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
