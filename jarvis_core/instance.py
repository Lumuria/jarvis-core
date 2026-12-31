"""Single-instance guard: only one JARVIS per data folder.
Two copies running on the same data would both try to alert and would fight over the same port/files (this caused confusing
'Authentication failed' errors earlier). The OS releases the lock automatically if the process crashes or is killed, so a stale
lock can never block a restart."""
from __future__ import annotations
import json
import os
import time
from pathlib import Path


class AlreadyRunning(Exception):
    def __init__(self, info: dict):
        super().__init__("JARVIS is already running for this data folder")
        self.info = info


class InstanceLock:
    def __init__(self, data_dir: Path):
        self.path = Path(data_dir) / "jarvis.lock"
        self._fh = None

    def _try_lock(self, fh) -> bool:
        try:
            if os.name == "nt":
                import msvcrt
                fh.seek(0)
                msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except OSError:
            return False

    def acquire(self, url: str = "", ui: str = "") -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fh = open(self.path, "a+b")
        if not self._try_lock(fh):
            fh.close()
            try:
                info = json.loads(self.path.read_text(encoding="utf-8") or "{}")
            except (OSError, ValueError):
                info = {}
            raise AlreadyRunning(info)
        fh.seek(0); fh.truncate()
        fh.write(json.dumps({"pid": os.getpid(), "url": url, "ui": ui, "started": time.time()}).encode("utf-8")); fh.flush()
        self._fh = fh          # keep the handle open for the life of the process: that IS the lock

    def release(self) -> None:
        if self._fh:
            try:
                self._fh.close()
            finally:
                self._fh = None
