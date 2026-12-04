"""Encrypted credential storage.

Windows: every secret is encrypted with DPAPI (CryptProtectData) in the CURRENT WINDOWS USER's context, with an
application-specific entropy value. Only the same Windows user on the same machine can decrypt it.
Non-Windows (development only): there is NO encryption. Secrets are stored in a file readable only by the owner (mode 0600)
and the API/UI report protection = "file-permissions-only" so it is never mistaken for DPAPI.

File: <data>/secrets.dat  {"version":1,"backend":"dpapi"|"plaintext-dev","entries":{name: base64(blob) | plaintext}}
All writes are atomic (temp file + fsync + os.replace). Unreadable entries never crash the app: they are reported as
"unreadable" and the user is asked to enter the key again.
"""
from __future__ import annotations
import base64
import json
import os
import time
from pathlib import Path

ENTROPY = b"JARVIS-core/credential-store/v1"


class SecretError(Exception):
    pass


# ------------------------------------------------------------------ backends
_WIN = None


def _win():
    """Windows API bindings, created ONCE (argtypes live on shared function objects, so the BLOB class must be shared too)."""
    global _WIN
    if _WIN is None:
        import ctypes
        from ctypes import wintypes

        class BLOB(ctypes.Structure):
            _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.c_void_p)]
        crypt32, kernel32 = ctypes.windll.crypt32, ctypes.windll.kernel32
        P = ctypes.POINTER(BLOB)
        crypt32.CryptProtectData.argtypes = [P, wintypes.LPCWSTR, P, ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, P]
        crypt32.CryptUnprotectData.argtypes = [P, ctypes.c_void_p, P, ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, P]
        crypt32.CryptProtectData.restype = crypt32.CryptUnprotectData.restype = wintypes.BOOL
        kernel32.LocalFree.argtypes = [ctypes.c_void_p]
        kernel32.LocalFree.restype = ctypes.c_void_p
        _WIN = (ctypes, BLOB, crypt32, kernel32)
    return _WIN


class DpapiBackend:
    name = "dpapi"
    protection = "windows-dpapi (current user)"
    encrypted = True

    def __init__(self, entropy: bytes = ENTROPY):
        self.entropy = entropy
        self.ct, self.BLOB, self.crypt32, self.kernel32 = _win()

    def _in(self, data: bytes):
        buf = self.ct.create_string_buffer(data, len(data))
        return self.BLOB(len(data), self.ct.cast(buf, self.ct.c_void_p)), buf

    def _run(self, fn, data: bytes, *pre):
        inb, k1 = self._in(data)
        ent, k2 = self._in(self.entropy)
        out = self.BLOB()
        ok = fn(self.ct.byref(inb), *pre, self.ct.byref(ent), None, None, 0x1, self.ct.byref(out))   # 0x1 = CRYPTPROTECT_UI_FORBIDDEN
        if not ok:
            raise SecretError(f"DPAPI call failed (Windows error {self.ct.GetLastError()})")
        try:
            return self.ct.string_at(out.pbData, out.cbData)
        finally:
            self.kernel32.LocalFree(out.pbData)

    def encrypt(self, text: str) -> str:
        return base64.b64encode(self._run(self.crypt32.CryptProtectData, text.encode("utf-8"), "JARVIS credential")).decode("ascii")

    def decrypt(self, blob: str) -> str:
        try:
            raw = base64.b64decode(blob.encode("ascii"), validate=True)
        except (ValueError, UnicodeError) as e:
            raise SecretError("stored credential is corrupted") from e
        return self._run(self.crypt32.CryptUnprotectData, raw, None).decode("utf-8")


class PlainDevBackend:
    name = "plaintext-dev"
    protection = "file-permissions-only (NOT encrypted; development fallback)"
    encrypted = False

    def encrypt(self, text: str) -> str:
        return text

    def decrypt(self, blob: str) -> str:
        return blob


def default_backend():
    return DpapiBackend() if os.name == "nt" else PlainDevBackend()


# ------------------------------------------------------------------ store
class SecretStore:
    def __init__(self, data_dir: Path, backend=None):
        self.path = Path(data_dir) / "secrets.dat"
        self.backend = backend or default_backend()
        self.problem: str | None = None      # set when the file itself is unreadable
        self._cache = self._load()

    # ---- file handling
    def _load(self) -> dict:
        try:
            raw = self.path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return {}
        except OSError as e:
            self.problem = f"cannot read secrets file ({type(e).__name__})"
            return {}
        try:
            d = json.loads(raw)
            if not isinstance(d, dict) or not isinstance(d.get("entries"), dict):
                raise ValueError("bad structure")
            if d.get("backend") not in (None, self.backend.name):
                raise ValueError("other backend")
            return {k: v for k, v in d["entries"].items() if isinstance(k, str) and isinstance(v, str)}
        except ValueError:
            # keep the damaged file for inspection instead of silently overwriting it
            bad = self.path.with_name(f"secrets.dat.corrupt-{int(time.time())}")
            try:
                os.replace(self.path, bad)
            except OSError:
                pass
            self.problem = "secrets file was unreadable or made by a different install type and has been set aside; re-enter your API keys"
            return {}

    def _write(self, entries: dict):
        tmp = self.path.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump({"version": 1, "backend": self.backend.name, "entries": entries}, f)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, self.path)
        self._cache = dict(entries)

    # ---- API
    def names(self) -> list[str]:
        return sorted(self._cache)

    def has(self, name: str) -> bool:
        return name in self._cache

    def get(self, name: str) -> tuple[str | None, str]:
        """-> (value, status) with status one of: ok | missing | unreadable"""
        blob = self._cache.get(name)
        if blob is None:
            return None, "missing"
        try:
            v = self.backend.decrypt(blob)
            return (v, "ok") if v else (None, "unreadable")
        except Exception:
            return None, "unreadable"

    def set(self, name: str, value: str):
        if not value:
            raise SecretError("empty secret")
        entries = dict(self._cache)
        entries[name] = self.backend.encrypt(value)
        self._write(entries)
        self.problem = None

    def delete(self, name: str) -> bool:
        if name not in self._cache:
            return False
        entries = dict(self._cache)
        del entries[name]
        self._write(entries)
        return True

    def info(self) -> dict:
        return {"backend": self.backend.name, "protection": self.backend.protection, "encrypted": self.backend.encrypted,
                "count": len(self._cache), "problem": self.problem}
