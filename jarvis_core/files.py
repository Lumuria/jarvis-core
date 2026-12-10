"""Advanced file/folder management (Slice 16). Everything stays inside the sandbox roots (symlink-safe via Sandbox.resolve).

Rules: never overwrite silently (collisions are refused or get a numbered name), deletion = move to the trash folder (recoverable),
organizing is a plan first and an apply second (apply recomputes the plan and writes an undo manifest), archives are extracted with
zip-slip / zip-bomb limits, every mutating tool is approval-gated with a per-call Risk (reason, target, expected effect)."""
from __future__ import annotations

import fnmatch
import hashlib
import json
import os
import shutil
import time
import zipfile
from collections import defaultdict
from pathlib import Path

from .tools import Risk, Tool, ToolError

MAX_RESULTS = 200
MAX_TREE_FILES = 5000
MAX_COPY_BYTES = 500 * 1024 * 1024
MAX_UNZIP_BYTES = 500 * 1024 * 1024
MAX_UNZIP_FILES = 5000
MAX_RATIO = 200
HASH_MAX = 200 * 1024 * 1024
TYPES = {
    "images": {".jpg", ".jpeg", ".png", ".gif", ".bmp", ".webp", ".svg", ".heic"},
    "documents": {".pdf", ".doc", ".docx", ".txt", ".md", ".rtf", ".odt", ".pptx", ".ppt"},
    "spreadsheets": {".xls", ".xlsx", ".csv", ".ods"},
    "audio": {".mp3", ".wav", ".flac", ".m4a", ".ogg"},
    "video": {".mp4", ".mkv", ".avi", ".mov", ".webm"},
    "archives": {".zip", ".7z", ".rar", ".tar", ".gz"},
    "code": {".py", ".js", ".ts", ".html", ".css", ".json", ".java", ".c", ".cpp", ".cs", ".go", ".rs", ".sh", ".bat", ".ps1"},
}


def category_of(name: str) -> str:
    ext = Path(name).suffix.lower()
    return next((k for k, v in TYPES.items() if ext in v), "other")


def free_name(dest: Path) -> Path:
    if not dest.exists():
        return dest
    for i in range(1, 1000):
        c = dest.with_name(f"{dest.stem} ({i}){dest.suffix}")
        if not c.exists():
            return c
    raise ToolError("could not find a free file name")


def sha256(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


class Files:
    def __init__(self, executor, audit):
        self.ex, self.audit, self.sb = executor, audit, executor.sandbox
        self.data = executor.settings.data_dir
        self._register()

    # ---------------------------------------------------------------- helpers
    def _p(self, p) -> Path:
        return self.sb.resolve(p)

    def _internal(self, p: Path) -> bool:
        return any(p == d or d in p.parents for d in (self.data / "trash", self.data / "undo", self.data / "backups"))

    def _walk(self, root: Path, limit=MAX_TREE_FILES):
        n = 0
        for dp, dn, fn in os.walk(root, followlinks=False):
            dn[:] = [d for d in dn if not os.path.islink(os.path.join(dp, d))]
            for f in fn:
                q = Path(dp) / f
                if q.is_symlink():
                    continue
                n += 1
                if n > limit:
                    raise ToolError(f"folder has more than {limit} files; pick a smaller folder")
                yield q

    def _tree_size(self, p: Path) -> tuple[int, int]:
        if p.is_file():
            return 1, p.stat().st_size
        c = s = 0
        for q in self._walk(p):
            c += 1; s += q.stat().st_size
        return c, s

    def _name(self, p: Path) -> str:
        for r in self.sb.roots:
            if p == r or r in p.parents:
                return str(p.relative_to(r)) or r.name
        return p.name

    def _scope(self, a, key):
        """Session-approval scope for writes = the folder that contains the path (so '10 min for this folder' covers repeats)."""
        try:
            p = self._p(a[key])
            return self._name(p.parent)
        except (ToolError, KeyError):
            return str(a.get(key, ""))[:60]

    def _sd(self, a, key):
        """Resolve for risk callbacks: never raises (a bad path becomes a normal tool error when it runs)."""
        try:
            return self._name(self._p(a[key]))
        except (ToolError, KeyError):
            return str(a.get(key, ""))[:60]

    # ---------------------------------------------------------------- registration
    def _register(self):
        S = lambda req=True: {"type": "string", "required": req}
        I = lambda req=True: {"type": "integer", "required": req}
        r = self.ex.register
        r(Tool("fs_search", "Search file names (glob) and/or text inside files under a folder in the sandbox.", 1, {"path": S(False), "name": S(False), "text": S(False)}, self._search))
        r(Tool("fs_info", "Size, modified time and SHA-256 of a file (or size/count of a folder).", 1, {"path": S()}, self._info))
        r(Tool("fs_duplicates", "Find duplicate files (same content) under a folder. Read only.", 1, {"path": S(False)}, self._dups))
        r(Tool("fs_organize_plan", "Preview how files in a folder would be sorted into subfolders by type or month. Changes nothing.", 1, {"path": S(), "by": S(False)}, self._plan))
        r(Tool("fs_trash_list", "List recoverable items in the JARVIS trash.", 1, {}, self._trash_list))
        r(Tool("fs_mkdir", "Create a folder in the sandbox.", 2, {"path": S()}, self._mkdir,
               risk=lambda a: Risk(2, "files.write", self._scope(a, "path"), f"creates the folder '{self._sd(a, 'path')}'")))
        r(Tool("fs_copy", "Copy a file or folder (never overwrites).", 2, {"src": S(), "dst": S()}, self._copy,
               risk=lambda a: Risk(2, "files.write", self._scope(a, "dst"), f"copies '{self._sd(a, 'src')}' to '{self._sd(a, 'dst')}'")))
        r(Tool("fs_move", "Move or rename a file or folder (never overwrites).", 2, {"src": S(), "dst": S()}, self._move,
               risk=lambda a: Risk(2, "files.write", self._scope(a, "dst"), f"moves '{self._sd(a, 'src')}' to '{self._sd(a, 'dst')}' (the original location will be empty)")))
        r(Tool("fs_organize_apply", "Sort files of a folder into subfolders by type or month, with an undo manifest.", 2, {"path": S(), "by": S(False)}, self._apply, risk=self._risk_apply))
        r(Tool("fs_undo", "Undo a previous organize/move batch by its id.", 2, {"id": S()}, self._undo,
               risk=lambda a: Risk(2, "files.write", "undo", f"moves the files of batch '{a.get('id')}' back to where they were")))
        r(Tool("fs_zip", "Compress a file or folder into a .zip next to it or at dst.", 2, {"src": S(), "dst": S(False)}, self._zip,
               risk=lambda a: Risk(2, "files.write", self._scope(a, "src"), f"creates a zip archive of '{self._sd(a, 'src')}'")))
        r(Tool("fs_unzip", "Extract a .zip into a new folder (path traversal and zip bombs are refused).", 2, {"src": S(), "dst": S(False)}, self._unzip,
               risk=lambda a: Risk(2, "files.write", self._scope(a, "src"), f"extracts '{self._sd(a, 'src')}' into a new folder")))
        r(Tool("fs_delete_dir", "Move a whole folder to the trash (recoverable).", 3, {"path": S()}, self._delete_dir, risk=self._risk_delete_dir))
        r(Tool("fs_restore", "Restore an item from the trash to a sandbox path (never overwrites).", 2, {"name": S(), "dst": S()}, self._restore,
               risk=lambda a: Risk(2, "files.write", self._scope(a, "dst"), f"restores '{a.get('name')}' from the trash to '{self._sd(a, 'dst')}'")))

    # ---------------------------------------------------------------- read tools
    def _search(self, a):
        root = self._p(a.get("path") or ".")
        if not root.is_dir():
            raise ToolError("not a directory")
        pat, text = (a.get("name") or "").strip(), (a.get("text") or "").strip()
        if not pat and not text:
            raise ToolError("give a name pattern (e.g. *.pdf) and/or text to look for")
        if pat and not any(c in pat for c in "*?["):
            pat = f"*{pat}*"
        out = []
        for q in self._walk(root):
            if self._internal(q):
                continue
            if pat and not fnmatch.fnmatch(q.name.lower(), pat.lower()):
                continue
            hit = None
            if text:
                try:
                    if q.stat().st_size > 2_000_000:
                        continue
                    data = q.read_text(encoding="utf-8")
                except (UnicodeDecodeError, OSError):
                    continue
                i = data.lower().find(text.lower())
                if i < 0:
                    continue
                hit = data[max(0, i - 40): i + len(text) + 40].replace("\n", " ")
            out.append({"path": self._name(q), "size": q.stat().st_size, **({"match": hit} if hit else {})})
            if len(out) >= MAX_RESULTS:
                break
        return {"results": out, "truncated": len(out) >= MAX_RESULTS}

    def _info(self, a):
        p = self._p(a["path"])
        if not p.exists():
            raise ToolError("no such path")
        st = p.stat()
        if p.is_dir():
            c, s = self._tree_size(p)
            return {"type": "dir", "files": c, "bytes": s, "modified": int(st.st_mtime)}
        return {"type": "file", "bytes": st.st_size, "modified": int(st.st_mtime), "sha256": sha256(p) if st.st_size <= HASH_MAX else None}

    def _dups(self, a):
        root = self._p(a.get("path") or ".")
        by_size = defaultdict(list)
        for q in self._walk(root):
            if not self._internal(q):
                by_size[q.stat().st_size].append(q)
        groups = []
        for size, ps in by_size.items():
            if len(ps) < 2 or size == 0 or size > HASH_MAX:
                continue
            by_hash = defaultdict(list)
            for q in ps:
                by_hash[sha256(q)].append(self._name(q))
            groups += [{"bytes": size, "files": f} for f in by_hash.values() if len(f) > 1]
        saved = sum(g["bytes"] * (len(g["files"]) - 1) for g in groups)
        return {"groups": groups[:100], "reclaimable_bytes": saved, "note": "nothing was deleted; remove copies yourself with fs_delete"}

    def _plan_items(self, root: Path, by: str):
        if by not in ("type", "month"):
            raise ToolError("by must be 'type' or 'month'")
        items = []
        for q in sorted(root.iterdir()):
            if not q.is_file() or q.is_symlink() or q.name.startswith("."):
                continue
            sub = category_of(q.name) if by == "type" else time.strftime("%Y-%m", time.localtime(q.stat().st_mtime))
            items.append((q, root / sub / q.name))
        if len(items) > 1000:
            raise ToolError("more than 1000 files in the folder; organize a smaller one")
        return items

    def _plan(self, a):
        root = self._p(a["path"])
        if not root.is_dir():
            raise ToolError("not a directory")
        items = self._plan_items(root, a.get("by") or "type")
        counts = defaultdict(int)
        for _s, d in items:
            counts[d.parent.name] += 1
        return {"folder": self._name(root), "moves": len(items), "into": dict(counts),
                "sample": [{"from": s.name, "to": f"{d.parent.name}/{d.name}"} for s, d in items[:15]], "changes_made": False}

    # ---------------------------------------------------------------- mutating tools
    def _mkdir(self, a):
        p = self._p(a["path"])
        if p.exists():
            raise ToolError("already exists")
        p.mkdir(parents=True)
        return {"created": self._name(p), "verified": p.is_dir()}

    def _copy(self, a):
        s, d = self._p(a["src"]), self._p(a["dst"])
        if not s.exists():
            raise ToolError("source does not exist")
        if d.exists():
            raise ToolError("destination already exists; nothing was overwritten")
        if s.is_dir() and (d == s or s in d.parents):
            raise ToolError("cannot copy a folder into itself")
        n, size = self._tree_size(s)
        if size > MAX_COPY_BYTES:
            raise ToolError("too large to copy (max 500 MB)")
        d.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(s, d, symlinks=False) if s.is_dir() else shutil.copy2(s, d)
        n2, size2 = self._tree_size(d)
        return {"copied": self._name(d), "files": n2, "bytes": size2, "verified": (n, size) == (n2, size2)}

    def _move(self, a):
        s, d = self._p(a["src"]), self._p(a["dst"])
        if not s.exists():
            raise ToolError("source does not exist")
        if s in self.sb.roots or self._internal(s):
            raise ToolError("refusing to move a sandbox root or a JARVIS internal folder")
        if d.exists():
            raise ToolError("destination already exists; nothing was overwritten")
        if s.is_dir() and (d == s or s in d.parents):
            raise ToolError("cannot move a folder into itself")
        d.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(s), str(d))
        return {"moved_to": self._name(d), "verified": d.exists() and not s.exists()}

    def _risk_apply(self, a):
        try:
            root = self._p(a["path"])
            n = len(self._plan_items(root, a.get("by") or "type")) if root.is_dir() else 0
        except (ToolError, KeyError, OSError):
            n = 0
        return Risk(2, "files.write", self._scope(a, "path"), f"moves {n} files of '{self._sd(a, 'path')}' into subfolders by {a.get('by') or 'type'} (an undo batch is saved)")

    def _apply(self, a):
        root = self._p(a["path"])
        if not root.is_dir():
            raise ToolError("not a directory")
        items = self._plan_items(root, a.get("by") or "type")
        done = []
        for s, d in items:
            d.parent.mkdir(exist_ok=True)
            dest = free_name(d)
            shutil.move(str(s), str(dest))
            done.append([str(dest), str(s)])
        bid = time.strftime("%Y%m%d-%H%M%S") + "-" + hashlib.sha1(str(time.time()).encode(), usedforsecurity=False).hexdigest()[:6]
        (self.data / "undo").mkdir(exist_ok=True)
        (self.data / "undo" / f"{bid}.json").write_text(json.dumps({"folder": str(root), "moves": done}), encoding="utf-8")
        ok = all(Path(x).exists() and not Path(y).exists() for x, y in done)
        return {"moved": len(done), "undo_id": bid, "verified": ok}

    def _undo(self, a):
        bid = "".join(c for c in a["id"] if c.isalnum() or c == "-")
        f = self.data / "undo" / f"{bid}.json"
        if not f.is_file():
            raise ToolError("no such undo batch")
        m = json.loads(f.read_text(encoding="utf-8"))
        back = skipped = 0
        for cur, orig in m["moves"]:
            c, o = self._p(cur), self._p(orig)
            if not c.exists() or o.exists():
                skipped += 1
                continue
            o.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(c), str(o)); back += 1
        for sub in {Path(c).parent for c, _ in m["moves"]}:
            try:
                sub.rmdir()                                      # only if now empty
            except OSError:
                pass
        f.rename(f.with_suffix(".done"))
        return {"restored": back, "skipped_because_changed": skipped, "verified": skipped == 0}

    def _zip(self, a):
        s = self._p(a["src"])
        if not s.exists():
            raise ToolError("source does not exist")
        d = self._p(a["dst"]) if a.get("dst") else s.with_name(s.name + ".zip")
        if d.exists():
            raise ToolError("destination already exists; nothing was overwritten")
        n, size = self._tree_size(s)
        if size > MAX_COPY_BYTES:
            raise ToolError("too large to zip (max 500 MB)")
        tmp = d.with_name(d.name + ".jarvis-tmp")
        with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
            if s.is_file():
                z.write(s, s.name)
            else:
                for q in self._walk(s):
                    z.write(q, str(q.relative_to(s.parent)))
        os.replace(tmp, d)
        with zipfile.ZipFile(d) as z:
            bad = z.testzip()
            count = len(z.namelist())
        return {"archive": self._name(d), "files": count, "verified": bad is None and count == n}

    def _unzip(self, a):
        s = self._p(a["src"])
        if not s.is_file() or not zipfile.is_zipfile(s):
            raise ToolError("not a valid zip file")
        d = self._p(a["dst"]) if a.get("dst") else free_name(s.with_suffix(""))
        if d.exists():
            raise ToolError("destination already exists; nothing was overwritten")
        with zipfile.ZipFile(s) as z:
            infos = z.infolist()
            if len(infos) > MAX_UNZIP_FILES:
                raise ToolError("archive has too many files")
            total = sum(i.file_size for i in infos)
            if total > MAX_UNZIP_BYTES or (s.stat().st_size and total / max(1, s.stat().st_size) > MAX_RATIO):
                raise ToolError("archive is too large or suspiciously compressed (zip bomb protection)")
            real_d = Path(os.path.realpath(d))
            for i in infos:
                t = Path(os.path.realpath(d / i.filename))
                if not (t == real_d or real_d in t.parents) or i.filename.startswith(("/", "\\")) or ":" in i.filename:
                    raise ToolError(f"unsafe path inside the archive: {i.filename[:60]}")
                if (i.external_attr >> 16) & 0o170000 == 0o120000:
                    raise ToolError("archive contains a symbolic link; refused")
            d.mkdir(parents=True)
            z.extractall(d)
        n, size = self._tree_size(d)
        return {"extracted_to": self._name(d), "files": n, "bytes": size, "verified": n == len([i for i in infos if not i.is_dir()])}

    def _risk_delete_dir(self, a):
        try:
            p = self._p(a["path"])
            if p in self.sb.roots or self._internal(p):
                return Risk(0, deny="refusing to delete a sandbox root or a JARVIS internal folder")
            c, s = self._tree_size(p) if p.is_dir() else (0, 0)
        except ToolError as e:
            return Risk(0, deny=str(e)) if "outside" in str(e) else Risk(3, "files.delete", str(a.get("path", ""))[:60], "moves a folder to the trash")
        return Risk(3, "files.delete", self._name(p), f"moves the folder '{self._name(p)}' ({c} files, {s} bytes) to the trash; recoverable with fs_restore")

    def _delete_dir(self, a):
        p = self._p(a["path"])
        if p in self.sb.roots or self._internal(p):
            raise ToolError("refusing to delete a sandbox root or a JARVIS internal folder")
        if not p.is_dir():
            raise ToolError("not a directory (use fs_delete for single files)")
        c, _ = self._tree_size(p)
        t = self.data / "trash"; t.mkdir(exist_ok=True)
        dest = t / f"{int(time.time())}_{p.name}"
        shutil.move(str(p), dest)
        return {"trashed": dest.name, "files": c, "verified": dest.is_dir() and not p.exists()}

    def _trash_list(self, a):
        t = self.data / "trash"
        return [{"name": q.name, "type": "dir" if q.is_dir() else "file"} for q in sorted(t.iterdir())[-100:]] if t.is_dir() else []

    def _restore(self, a):
        t = self.data / "trash"
        src = t / Path(a["name"]).name
        if not src.exists():
            raise ToolError("no such item in the trash")
        d = self._p(a["dst"])
        if d.exists():
            raise ToolError("destination already exists; nothing was overwritten")
        d.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(src), str(d))
        return {"restored_to": self._name(d), "verified": d.exists() and not src.exists()}
