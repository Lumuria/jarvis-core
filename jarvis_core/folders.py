"""Allowed folders: lets the owner extend the tool sandbox (e.g. Desktop) from Settings instead of an environment variable.
Adding a folder needs the typed phrase, is audited, persisted in data/allowed_folders.json and refuses system / secret locations."""
from __future__ import annotations
import json
import os
from pathlib import Path

PHRASE = "ALLOW FOLDER"
_BLOCKED_PARTS = {"windows", "system32", "syswow64", "program files", "program files (x86)", "programdata", "appdata", ".ssh", ".gnupg", ".aws", "$recycle.bin"}


class FolderError(Exception):
    pass


def suggestions() -> list[dict]:
    home = Path.home()
    names = ["Desktop", "Documents", "Downloads"]
    out, seen = [], set()
    for n in names:
        for base in (home, home / "OneDrive"):
            p = base / n
            if p.is_dir() and str(p) not in seen:
                seen.add(str(p))
                out.append({"name": n, "path": str(p)})
    return out


def desktop_path() -> Path | None:
    for s in suggestions():
        if s["name"] == "Desktop":
            return Path(s["path"])
    return None


class AllowedFolders:
    def __init__(self, settings, sandbox, audit):
        self.settings, self.sandbox, self.audit = settings, sandbox, audit
        self.file = settings.data_dir / "allowed_folders.json"
        self.base = list(sandbox.roots)                      # roots from JARVIS_SANDBOX / default workspace
        for p in self._load():
            try:
                self.sandbox.add_root(Path(p))
            except OSError:
                pass

    def _load(self) -> list[str]:
        try:
            d = json.loads(self.file.read_text(encoding="utf-8"))
            return [x for x in d if isinstance(x, str)] if isinstance(d, list) else []
        except (OSError, ValueError):
            return []

    def _store(self, items: list[str]):
        tmp = self.file.with_suffix(".tmp")
        tmp.write_text(json.dumps(items), encoding="utf-8")
        os.replace(tmp, self.file)

    def list(self) -> dict:
        extra = self._load()
        return {"base": [str(r) for r in self.base], "extra": extra, "suggestions": suggestions(), "phrase": PHRASE}

    def _validate(self, path: str) -> Path:
        if not path or "\x00" in path or not os.path.isabs(path):
            raise FolderError("enter a full folder path (for example C:\\Users\\you\\Desktop)")
        p = Path(os.path.realpath(path))
        if not p.is_dir():
            raise FolderError("that folder does not exist")
        if p == Path(p.anchor) or len(p.parts) <= 2:
            raise FolderError("a whole drive or top-level folder is too broad; choose a specific folder")
        if p == Path.home().resolve():
            raise FolderError("your whole user folder is too broad; choose Desktop, Documents or a specific folder")
        low = {x.lower() for x in p.parts}
        if low & _BLOCKED_PARTS:
            raise FolderError("system, program and application-data folders cannot be allowed")
        data = Path(os.path.realpath(self.settings.data_dir))
        if p == data or data in p.parents or p in data.parents:
            raise FolderError("JARVIS's own data folder (it holds your keys) cannot be allowed")
        return p

    def add(self, path: str, confirm: str) -> dict:
        if (confirm or "").strip() != PHRASE:
            raise FolderError(f"type exactly: {PHRASE}")
        p = self._validate(path)
        items = self._load()
        if str(p) not in items:
            items.append(str(p))
            self._store(items)
        self.sandbox.add_root(p)
        self.audit.log("user", "folders.allow", {"path": str(p)})
        return self.list()

    def remove(self, path: str) -> dict:
        p = str(Path(os.path.realpath(path)))
        items = [x for x in self._load() if str(Path(os.path.realpath(x))) != p]
        self._store(items)
        self.sandbox.remove_root(Path(p), keep=self.base)
        self.audit.log("user", "folders.revoke", {"path": p})
        return self.list()
