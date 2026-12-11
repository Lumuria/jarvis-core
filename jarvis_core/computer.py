"""Safe Windows computer control.

Design: OFF by default; turning it on needs an exact confirmation phrase. Every action is a tool with an approval level (L2 = a human
approves each call). What exists: launch an allow-listed app, open an http(s) URL, list windows, close an app JARVIS itself launched,
read/write the text clipboard, screenshot into the sandbox, lock the screen. What deliberately does NOT exist: running arbitrary
commands/PowerShell, synthetic keyboard/mouse input, killing arbitrary processes, touching files outside the sandbox. No agent has
any of these tools. Sensitive payloads (clipboard text) are not written to the audit log - only their length."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

from .redact import redact_text
from .tools import Tool, ToolError

WIN = sys.platform == "win32"
ENABLE_PHRASE = "ENABLE COMPUTER CONTROL"
MAX_CLIP = 10000


def _default_apps() -> dict[str, str]:
    cand = {"notepad": "notepad.exe", "calculator": "calc.exe", "paint": "mspaint.exe", "explorer": "explorer.exe", "edge": "msedge.exe", "chrome": "chrome.exe"}
    out = {}
    if WIN:
        for k, exe in cand.items():
            p = shutil.which(exe)
            if p:
                out[k] = p
    return out


class ComputerControl:
    LAUNCH_CHECK_S = 0.8
    def __init__(self, settings, audit, executor):
        self.settings, self.audit, self.executor = settings, audit, executor
        self.file = settings.data_dir / "computer_control.json"
        self.procs: dict[int, dict] = {}                 # pid -> {app, started, popen}
        executor.computer = self                          # lets the offline assistant explain a closed gate before asking for approval
        self.url_opener = self._open_url_os               # injectable in tests
        self._register()

    # ------------------------------------------------------------------ config
    def _cfg(self) -> dict:
        try:
            d = json.loads(self.file.read_text(encoding="utf-8"))
            return d if isinstance(d, dict) else {}
        except (OSError, ValueError):
            return {}

    def _save(self, cfg: dict):
        tmp = self.file.with_suffix(".tmp")
        tmp.write_text(json.dumps(cfg), encoding="utf-8")
        os.replace(tmp, self.file)

    @property
    def enabled(self) -> bool:
        return bool(self._cfg().get("enabled"))

    def apps(self) -> dict[str, str]:
        return {**_default_apps(), **{k: v for k, v in self._cfg().get("extra_apps", {}).items() if Path(v).is_file()}}

    def status(self) -> dict:
        self._reap()
        return {"enabled": self.enabled, "os": sys.platform, "windows": WIN, "apps": sorted(self.apps()),
                "launched": [{"pid": p, "app": i["app"], "started": i["started"]} for p, i in self.procs.items()],
                "not_implemented_by_design": ["run arbitrary commands/PowerShell", "keyboard/mouse input injection", "kill arbitrary processes", "access files outside the sandbox"]}

    def set_enabled(self, on: bool, confirm: str = "", actor: str = "user") -> dict:
        if on and confirm != ENABLE_PHRASE:
            raise ToolError(f'type the exact phrase "{ENABLE_PHRASE}" to enable; nothing was changed')
        cfg = self._cfg(); cfg["enabled"] = bool(on); self._save(cfg)
        self.audit.log(actor, "computer.enable" if on else "computer.disable", {})
        return self.status()

    def add_app(self, name: str, path: str, confirm: str = "", actor: str = "user") -> dict:
        name = (name or "").strip().lower()
        if not name.replace("-", "").replace("_", "").isalnum() or len(name) > 30:
            raise ToolError("app name: letters/digits/-/_ only, max 30")
        if confirm != f"ADD APP {name}":
            raise ToolError(f'type the exact phrase "ADD APP {name}" to confirm; nothing was changed')
        p = Path(path)
        if not p.is_absolute() or not p.is_file():
            raise ToolError("the path must be the full path of an existing program file")
        real = Path(os.path.realpath(p))
        writable = [*self.executor.sandbox.roots, Path(os.path.realpath(self.settings.data_dir))]
        if any(real == w or w in real.parents for w in writable):
            raise ToolError("programs inside the sandbox or JARVIS data folder cannot be allow-listed (an agent could have written them)")
        cfg = self._cfg(); cfg.setdefault("extra_apps", {})[name] = str(real); self._save(cfg)
        self.audit.log(actor, "computer.app_add", {"name": name, "path": str(real)})
        return self.status()

    def remove_app(self, name: str, actor: str = "user") -> dict:
        cfg = self._cfg()
        if cfg.get("extra_apps", {}).pop(name, None) is not None:
            self._save(cfg)
            self.audit.log(actor, "computer.app_remove", {"name": name})
        return self.status()

    # ------------------------------------------------------------------ tool plumbing
    def _gate(self):
        if not self.enabled:
            raise ToolError("computer control is switched off (Settings > Computer control)")

    @staticmethod
    def _win_only():
        if not WIN:
            raise ToolError("this action is only supported on Windows")

    def _reap(self):
        for pid in [p for p, i in self.procs.items() if i["popen"].poll() is not None]:
            self.procs.pop(pid, None)

    def _register(self):
        S = lambda req=True: {"type": "string", "required": req}
        r = self.executor.register
        r(Tool("app_launch", "Launch an allow-listed app (optionally with a sandbox file).", 2, {"app": S(), "file": S(False)}, self._launch))
        r(Tool("app_close", "Close an app that JARVIS launched (by pid).", 2, {"pid": {"type": "integer", "required": True}}, self._close))
        r(Tool("launched_apps", "List apps JARVIS launched that are still running.", 1, {}, lambda a: self.status()["launched"]))
        r(Tool("open_url", "Open an http(s) URL in the default browser.", 2, {"url": S()}, self._url))
        r(Tool("window_list", "List titles of open windows (may reveal private info).", 2, {}, self._windows))
        r(Tool("clipboard_get", "Read the text clipboard.", 2, {}, self._clip_get))
        r(Tool("clipboard_set", "Replace the text clipboard.", 2, {"text": S()}, self._clip_set, quiet=("text",)))
        r(Tool("screenshot", "Save a screenshot of the screen as PNG inside the sandbox.", 2, {"path": S()}, self._shot))
        r(Tool("lock_screen", "Lock the Windows session.", 2, {}, self._lock))

    # ------------------------------------------------------------------ actions
    def _launch(self, a):
        self._gate()
        apps = self.apps()
        exe = apps.get(a["app"].lower())
        if not exe:
            raise ToolError(f"'{a['app']}' is not on the allow-list (allowed: {sorted(apps)})")
        argv = [exe]
        if a.get("file"):
            f = self.executor.sandbox.resolve(a["file"])
            if not f.is_file():
                raise ToolError("that file does not exist in the sandbox")
            argv.append(str(f))
        p = subprocess.Popen(argv, shell=False, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        time.sleep(self.LAUNCH_CHECK_S)
        rc = p.poll()
        if rc not in (None, 0):
            raise ToolError(f"{a['app'].lower()} started but exited immediately with code {rc}; nothing was opened")
        self.procs[p.pid] = {"app": a["app"].lower(), "started": time.time(), "popen": p}
        note = "running" if rc is None else "handed over to Windows (the process hands its window to another process, e.g. Calculator); look at your taskbar"
        return {"launched": a["app"].lower(), "pid": p.pid, "state": note}

    def _close(self, a):
        self._gate(); self._reap()
        i = self.procs.get(a["pid"])
        if not i:
            raise ToolError("that pid was not launched by JARVIS (or has already exited); arbitrary processes are never touched")
        p = i["popen"]
        p.terminate()
        try:
            p.wait(3)
        except subprocess.TimeoutExpired:
            p.kill(); p.wait(3)
        self.procs.pop(a["pid"], None)
        return {"closed": a["pid"]}

    @staticmethod
    def _open_url_os(url: str):
        if WIN:
            os.startfile(url)                              # noqa: S606 - scheme already validated as http(s)
        else:
            import webbrowser
            webbrowser.open(url)

    def _url(self, a):
        self._gate()
        from urllib.parse import urlsplit
        u = a["url"].strip()
        sp = urlsplit(u)
        if sp.scheme not in ("http", "https") or not sp.hostname or sp.username or sp.password or len(u) > 2000 or any(c in u for c in "\r\n\x00 "):
            raise ToolError("only plain http(s) URLs without credentials or spaces are allowed")
        self.url_opener(u)
        return {"opened": sp.scheme + "://" + sp.hostname + (sp.path[:60] or "")}

    def _ps(self, script: str, env: dict | None = None, timeout=20) -> str:
        self._win_only()
        r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", "[Console]::OutputEncoding=[Text.Encoding]::UTF8;" + script],
                           capture_output=True, text=True, encoding="utf-8", timeout=timeout, env={**os.environ, **(env or {})})
        if r.returncode != 0:
            raise ToolError("PowerShell step failed: " + (r.stderr or r.stdout).strip()[:200])
        return r.stdout

    def _windows(self, a):
        self._gate(); self._win_only()
        import ctypes
        from ctypes import wintypes
        u = ctypes.windll.user32
        out = []
        cb = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

        def each(hwnd, _):
            if u.IsWindowVisible(hwnd):
                n = u.GetWindowTextLengthW(hwnd)
                if n:
                    buf = ctypes.create_unicode_buffer(n + 1); u.GetWindowTextW(hwnd, buf, n + 1)
                    out.append(redact_text(buf.value)[:120])
            return True
        u.EnumWindows(cb(each), 0)
        return out[:100]

    def _clip_get(self, a):
        self._gate()
        t = self._ps("Get-Clipboard -Raw")
        return {"text": redact_text(t.rstrip("\r\n"))[:MAX_CLIP], "chars": len(t)}

    def _clip_set(self, a):
        self._gate()
        if len(a["text"]) > MAX_CLIP:
            raise ToolError(f"text longer than {MAX_CLIP} characters")
        self._ps("Set-Clipboard -Value $env:JV_TEXT", {"JV_TEXT": a["text"]})
        return {"set_chars": len(a["text"])}

    def _shot(self, a):
        self._gate(); self._win_only()
        p = self.executor.sandbox.resolve(a["path"])
        if p.suffix.lower() != ".png" or p.exists():
            raise ToolError("path must end in .png and must not already exist")
        p.parent.mkdir(parents=True, exist_ok=True)
        self._ps("Add-Type -AssemblyName System.Windows.Forms,System.Drawing;$b=[System.Windows.Forms.SystemInformation]::VirtualScreen;"
                 "$bm=New-Object System.Drawing.Bitmap $b.Width,$b.Height;$g=[System.Drawing.Graphics]::FromImage($bm);"
                 "$g.CopyFromScreen($b.Left,$b.Top,0,0,$bm.Size);$bm.Save($env:JV_OUT,[System.Drawing.Imaging.ImageFormat]::Png)", {"JV_OUT": str(p)})
        if not p.is_file() or p.stat().st_size < 100:
            raise ToolError("screenshot was not produced (no interactive desktop session?)")
        return {"saved": p.name, "bytes": p.stat().st_size}

    def _lock(self, a):
        self._gate(); self._win_only()
        import ctypes
        if not ctypes.windll.user32.LockWorkStation():
            raise ToolError("Windows refused to lock the session")
        return {"locked": True}
