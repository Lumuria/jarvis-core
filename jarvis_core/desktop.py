"""Desktop automation engine (Slice 15): see and operate real Windows applications.

Everything here sits BEHIND the existing safety layers:
  * computer control must be switched on (exact phrase) - same gate as Slice 10;
  * every call is classified per call by `risk_*` functions (pure, unit-tested on any OS) and goes through the central approval system
    (L2 approval / L3 exact phrase / outright refusal); STOP blocks everything and withdraws session pre-approvals;
  * input is refused for credential/payment/security windows and for text that looks like a secret;
  * no process is ever force-killed: closing a window sends WM_CLOSE, so an application holding unsaved work can show its own
    "save changes?" dialog and the result is reported as NOT closed instead of destroying data;
  * every action reports what it could verify afterwards (`verified: true/false` + the evidence), never just "sent".
Windows only (ctypes + UI Automation through a fixed PowerShell template). Other OSes: tools exist but report "Windows only"."""
from __future__ import annotations

import ctypes
import json
import re
import subprocess
import sys
import time

from .redact import contains_secret
from .tools import Risk, Tool, ToolError

WIN = sys.platform == "win32"
MAX_TYPE = 2000
MAX_ELEMENTS = 60

# ------------------------------------------------------------------ pure policy (testable everywhere)
SENSITIVE_WINDOW = re.compile(
    r"(?i)(password|passcode|passphrase|sign[ -]?in|log[ -]?in|credential|authenticat|verification code|one[- ]time|2fa|"
    r"bank|payment|checkout|credit card|card number|cvv|wallet|paypal|keepass|bitwarden|1password|lastpass|"
    r"windows security|user account control|bitlocker|windows defender|firewall|كلمة\s*(ال)?سر|تسجيل الدخول|دفع|بطاقة)")
DANGEROUS_ELEMENT = re.compile(r"(?i)(delete|remove|erase|format|uninstall|reset|wipe|empty|send|submit|publish|pay|purchase|buy|order|transfer|confirm|"
                               r"disable|turn off|حذف|إزالة|مسح|إرسال|دفع|شراء|تأكيد|إلغاء التثبيت)")

MODS = {"ctrl": 0x11, "control": 0x11, "alt": 0x12, "shift": 0x10, "win": 0x5B, "windows": 0x5B}
KEYS = {"enter": 0x0D, "return": 0x0D, "esc": 0x1B, "escape": 0x1B, "tab": 0x09, "space": 0x20, "backspace": 0x08, "delete": 0x2E, "del": 0x2E,
        "home": 0x24, "end": 0x23, "pageup": 0x21, "pagedown": 0x22, "left": 0x25, "up": 0x26, "right": 0x27, "down": 0x28, "insert": 0x2D}
EXTENDED = {0x2E, 0x24, 0x23, 0x21, 0x22, 0x25, 0x26, 0x27, 0x28, 0x2D, 0x5B}
for _i in range(26):
    KEYS[chr(ord("a") + _i)] = 0x41 + _i
for _i in range(10):
    KEYS[str(_i)] = 0x30 + _i
for _i in range(1, 13):
    KEYS[f"f{_i}"] = 0x6F + _i
BLOCKED_COMBOS = {"win+r", "win+x", "win+s", "win+i", "win+pause", "ctrl+shift+esc", "ctrl+alt+delete", "ctrl+alt+del", "win+l", "alt+f2"}
HIGH_RISK_COMBOS = {"alt+f4", "ctrl+w", "ctrl+shift+w", "delete", "del", "shift+delete", "ctrl+shift+delete", "ctrl+f4", "ctrl+q", "ctrl+shift+t"}


def parse_combo(spec: str) -> tuple[list[int], int, str]:
    """'ctrl+shift+s' -> ([0x11, 0x10], 0x53, 'ctrl+shift+s'); raises ToolError on anything unknown."""
    parts = [p.strip().lower() for p in (spec or "").split("+") if p.strip()]
    if not parts or len(parts) > 4:
        raise ToolError("hotkey must look like 'ctrl+s' (max 4 keys)")
    *mods, key = parts
    if key in MODS and not mods:
        raise ToolError("a hotkey needs a non-modifier key")
    if any(m not in MODS for m in mods) or key not in KEYS:
        raise ToolError(f"unknown key in '{spec}' (letters, digits, F1-F12, enter, esc, tab, space, arrows, home/end, pageup/pagedown, delete)")
    norm = "+".join(("win" if m == "windows" else "ctrl" if m == "control" else m) for m in mods) + ("+" if mods else "") + ("del" if key == "delete" else key)
    return [MODS[m] for m in mods], KEYS[key], norm.replace("del", "delete") if norm.endswith("del") else norm


def risk_hotkey(spec: str, target: str) -> Risk:
    try:
        _m, _k, norm = parse_combo(spec)
    except ToolError as e:
        return Risk(0, deny=str(e))
    low = norm.lower()
    if low in BLOCKED_COMBOS or (low.startswith("win+") and low not in ("win+d", "win+up", "win+down", "win+left", "win+right")):
        return Risk(0, deny=f"the shortcut '{norm}' opens system surfaces (Run, security, settings) and is never allowed")
    if SENSITIVE_WINDOW.search(target or ""):
        return Risk(0, deny=f"'{target}' looks like a credential/payment/security window; JARVIS never operates those")
    if low in HIGH_RISK_COMBOS or low.replace("delete", "del") in HIGH_RISK_COMBOS:
        return Risk(3, "desktop.close", target, f"sends {norm} to '{target}' (can close tabs/windows or delete data)")
    return Risk(2, "desktop.input", target, f"sends {norm} to '{target}'")


def risk_type(text: str, target: str) -> Risk:
    if len(text) > MAX_TYPE:
        return Risk(0, deny=f"text is longer than {MAX_TYPE} characters")
    if SENSITIVE_WINDOW.search(target or ""):
        return Risk(0, deny=f"'{target}' looks like a credential/payment/security window; JARVIS never types into those")
    if contains_secret(text):
        return Risk(0, deny="the text looks like a password, token or API key; JARVIS never types secrets")
    return Risk(2, "desktop.input", target, f"types {len(text)} characters into '{target}'")


def risk_element(name: str, window_title: str) -> Risk:
    if SENSITIVE_WINDOW.search(window_title or ""):
        return Risk(0, deny=f"'{window_title}' looks like a credential/payment/security window; JARVIS never operates those")
    if DANGEROUS_ELEMENT.search(name or ""):
        return Risk(3, "desktop.ui", window_title, f"activates the control '{name}' in '{window_title}' (its name suggests a destructive or externally visible action)")
    return Risk(2, "desktop.ui", window_title, f"activates the control '{name}' in '{window_title}'")


# ------------------------------------------------------------------ Win32 layer
if WIN:
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.SetForegroundWindow.argtypes = [wintypes.HWND]
    user32.BringWindowToTop.argtypes = [wintypes.HWND]
    user32.AttachThreadInput.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.BOOL]
    user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    kernel32.GetCurrentThreadId.restype = wintypes.DWORD
    user32.IsWindow.argtypes = [wintypes.HWND]
    user32.IsIconic.argtypes = [wintypes.HWND]
    user32.IsZoomed.argtypes = [wintypes.HWND]
    user32.EnumChildWindows.argtypes = [wintypes.HWND, ctypes.c_void_p, wintypes.LPARAM]
    user32.SendMessageTimeoutW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM, wintypes.UINT, wintypes.UINT, ctypes.POINTER(ctypes.c_size_t)]
    user32.IsWindowVisible.argtypes = [wintypes.HWND]
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.c_void_p]
    user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    try:
        ctypes.windll.dwmapi.DwmGetWindowAttribute.argtypes = [wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]
    except Exception:  # pragma: no cover
        pass

    class _KI(ctypes.Structure):
        _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]

    class _MI(ctypes.Structure):
        _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD), ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]

    class _U(ctypes.Union):
        _fields_ = [("ki", _KI), ("mi", _MI)]

    class _INPUT(ctypes.Structure):
        _fields_ = [("type", wintypes.DWORD), ("u", _U)]

    user32.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(_INPUT), ctypes.c_int]


def _need_win():
    if not WIN:
        raise ToolError("desktop automation is only supported on Windows")


def _exe_of(pid: int) -> str:
    h = kernel32.OpenProcess(0x1000, False, pid)             # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(520); n = wintypes.DWORD(520)
        return buf.value.rsplit("\\", 1)[-1].lower() if kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(n)) else ""
    finally:
        kernel32.CloseHandle(h)


def _title(hwnd) -> str:
    buf = ctypes.create_unicode_buffer(512); user32.GetWindowTextW(hwnd, buf, 512)
    return buf.value


def list_windows() -> list[dict]:
    _need_win()
    out = []
    fg = user32.GetForegroundWindow()
    cb = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def each(hwnd, _):
        try:
            if not user32.IsWindowVisible(hwnd):
                return True
            title = _title(hwnd)
            if not title.strip():
                return True
            if user32.GetWindowLongW(hwnd, -20) & 0x80:                         # WS_EX_TOOLWINDOW
                return True
            cloaked = wintypes.DWORD(0)
            try:
                ctypes.windll.dwmapi.DwmGetWindowAttribute(hwnd, 14, ctypes.byref(cloaked), 4)
            except Exception:
                pass
            if cloaked.value:
                return True
            pid = wintypes.DWORD(0); user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            r = wintypes.RECT(); user32.GetWindowRect(hwnd, ctypes.byref(r))
            out.append({"hwnd": int(hwnd), "title": title[:200], "pid": int(pid.value), "exe": _exe_of(pid.value), "minimized": bool(user32.IsIconic(hwnd)),
                        "maximized": bool(user32.IsZoomed(hwnd)), "foreground": int(hwnd) == int(fg or 0),
                        "rect": [r.left, r.top, r.right, r.bottom]})
        except Exception:
            pass
        return True
    user32.EnumWindows(cb(each), 0)
    return out


def resolve(selector: str) -> dict:
    """'hwnd:123' | 'pid:456' | title substring (case-insensitive) -> exactly one window, else a precise error."""
    sel = (selector or "").strip()
    if not sel:
        raise ToolError("a window selector is required (title text, 'hwnd:N' or 'pid:N')")
    ws = list_windows()
    m = re.fullmatch(r"(hwnd|pid):(\d+)", sel, re.I)
    if m:
        k, v = m.group(1).lower(), int(m.group(2))
        hits = [w for w in ws if (w["hwnd"] if k == "hwnd" else w["pid"]) == v]
    else:
        hits = [w for w in ws if sel.lower() in w["title"].lower()]
    if not hits:
        raise ToolError(f"no visible window matches '{sel[:60]}'")
    if len(hits) > 1:
        raise ToolError("several windows match '%s': %s - use 'hwnd:N'" % (sel[:60], "; ".join(f"hwnd:{w['hwnd']} {w['title'][:40]}" for w in hits[:6])))
    return hits[0]


def _state(hwnd) -> dict:
    return {"exists": bool(user32.IsWindow(hwnd)), "minimized": bool(user32.IsIconic(hwnd)), "maximized": bool(user32.IsZoomed(hwnd)),
            "foreground": int(user32.GetForegroundWindow() or 0) == int(hwnd)}


def focus(hwnd, tries=4) -> bool:
    """Bring a window to the front. AttachThreadInput is used instead of a synthetic ALT tap: an ALT tap arms the target's menu bar and
    swallows the next typed character (found on real Windows CI: 'jarvis' arrived as 'arvis'). ALT is only a last resort."""
    for i in range(tries):
        if user32.IsIconic(hwnd):
            user32.ShowWindow(hwnd, 9)                                          # SW_RESTORE
        fg = user32.GetForegroundWindow()
        cur = kernel32.GetCurrentThreadId()
        fg_tid = user32.GetWindowThreadProcessId(fg, None) if fg else 0
        attached = bool(fg_tid and fg_tid != cur and user32.AttachThreadInput(cur, fg_tid, True))
        try:
            if i >= 2:
                user32.keybd_event(0x12, 0, 0, 0); user32.keybd_event(0x12, 0, 2, 0)
            user32.BringWindowToTop(hwnd)
            user32.SetForegroundWindow(hwnd)
        finally:
            if attached:
                user32.AttachThreadInput(cur, fg_tid, False)
        time.sleep(0.15)
        if int(user32.GetForegroundWindow() or 0) == int(hwnd):
            time.sleep(0.4)                                                    # let the app's input queue settle
            return True
    return False


def _send(inputs):
    arr = (_INPUT * len(inputs))(*inputs)
    if user32.SendInput(len(inputs), arr, ctypes.sizeof(_INPUT)) != len(inputs):
        raise ToolError("Windows refused the input (a higher-privilege window or the secure desktop is active)")


def _key(vk, up=False, scan=0, unicode=False):
    flags = (2 if up else 0) | (4 if unicode else 0) | (1 if (vk in EXTENDED and not unicode) else 0)
    i = _INPUT(); i.type = 1; i.u.ki = _KI(0 if unicode else vk, scan, flags, 0, 0); return i


def type_text(text: str):
    ins = []
    for ch in text:
        data = ch.encode("utf-16-le")
        for k in range(0, len(data), 2):
            u = int.from_bytes(data[k:k + 2], "little")
            ins += [_key(0, False, u, True), _key(0, True, u, True)]
        if len(ins) >= 200:
            _send(ins); ins = []; time.sleep(0.01)
    if ins:
        _send(ins)


def press_combo(mods: list[int], key: int):
    seq = [_key(m) for m in mods] + [_key(key), _key(key, True)] + [_key(m, True) for m in reversed(mods)]
    _send(seq)


def wheel(x: int, y: int, clicks: int):
    user32.SetCursorPos(int(x), int(y))
    i = _INPUT(); i.type = 0; i.u.mi = _MI(0, 0, ctypes.c_ulong(clicks * 120 & 0xFFFFFFFF).value, 0x0800, 0, 0)
    _send([i])


def click(x: int, y: int, button: str = "left"):
    user32.SetCursorPos(int(x), int(y))
    d, u = (0x0002, 0x0004) if button == "left" else (0x0008, 0x0010)
    a = _INPUT(); a.type = 0; a.u.mi = _MI(0, 0, 0, d, 0, 0)
    b = _INPUT(); b.type = 0; b.u.mi = _MI(0, 0, 0, u, 0, 0)
    _send([a, b])


# ------------------------------------------------------------------ UI Automation (fixed PowerShell templates; data only via environment)
UIA_HEAD = ("Add-Type -AssemblyName UIAutomationClient,UIAutomationTypes;"
            "$root=[System.Windows.Automation.AutomationElement]::FromHandle([IntPtr][int64]$env:JV_HWND);")
UIA_FIND = UIA_HEAD + (
    "$all=$root.FindAll([System.Windows.Automation.TreeScope]::Descendants,[System.Windows.Automation.Condition]::TrueCondition);"
    "$out=@();$needle=$env:JV_NAME;"
    "foreach($e in $all){$n=$e.Current.Name;"
    "if($needle -ne '' -and ($n -notlike ('*'+$needle+'*'))){continue}"
    "if($n -eq '' -and $e.Current.AutomationId -eq ''){continue}"
    "$out+=[pscustomobject]@{name=$n;type=($e.Current.ControlType.ProgrammaticName -replace 'ControlType\\.','');id=$e.Current.AutomationId;enabled=$e.Current.IsEnabled};"
    "if($out.Count -ge [int]$env:JV_MAX){break}};"
    "ConvertTo-Json -InputObject @($out) -Compress")
UIA_INVOKE = UIA_HEAD + (
    "$all=$root.FindAll([System.Windows.Automation.TreeScope]::Descendants,[System.Windows.Automation.Condition]::TrueCondition);"
    "$hit=$null;foreach($e in $all){if($e.Current.Name -eq $env:JV_NAME -and $e.Current.IsEnabled){$hit=$e;break}};"
    "if($hit -eq $null){'{\"found\":false}';exit 0};"
    "$p=$null;"
    "if($hit.TryGetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern,[ref]$p)){$p.Invoke();'{\"found\":true,\"how\":\"invoke\"}';exit 0};"
    "if($hit.TryGetCurrentPattern([System.Windows.Automation.TogglePattern]::Pattern,[ref]$p)){$p.Toggle();'{\"found\":true,\"how\":\"toggle\"}';exit 0};"
    "if($hit.TryGetCurrentPattern([System.Windows.Automation.SelectionItemPattern]::Pattern,[ref]$p)){$p.Select();'{\"found\":true,\"how\":\"select\"}';exit 0};"
    "if($hit.TryGetCurrentPattern([System.Windows.Automation.ExpandCollapsePattern]::Pattern,[ref]$p)){$p.Expand();'{\"found\":true,\"how\":\"expand\"}';exit 0};"
    "'{\"found\":true,\"how\":\"none\"}'")
UIA_TEXT = UIA_HEAD + (
    "$all=$root.FindAll([System.Windows.Automation.TreeScope]::Descendants,[System.Windows.Automation.Condition]::TrueCondition);"
    "$t='';foreach($e in $all){$p=$null;$c='';"
    "if($e.TryGetCurrentPattern([System.Windows.Automation.TextPattern]::Pattern,[ref]$p)){try{$c=$p.DocumentRange.GetText(20000)}catch{}};"
    "if($c -eq ''){$q=$null;if($e.TryGetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern,[ref]$q)){try{$c=$q.Current.Value}catch{}}};"
    "if($c -ne '' -and $c.Length -gt $t.Length){$t=$c}};"
    "ConvertTo-Json -InputObject @{text=$t} -Compress")


def _uia(script: str, hwnd: int, env: dict | None = None, timeout=30):
    _need_win()
    import os
    r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", "[Console]::OutputEncoding=[Text.Encoding]::UTF8;" + script],
                       capture_output=True, text=True, encoding="utf-8", timeout=timeout, env={**os.environ, "JV_HWND": str(hwnd), **(env or {})})
    if r.returncode != 0:
        raise ToolError("UI Automation step failed: " + (r.stderr or r.stdout).strip()[:200])
    try:
        return json.loads(r.stdout.strip() or "null")
    except ValueError:
        raise ToolError("UI Automation returned unreadable output") from None


def _win32_edit_text(hwnd: int) -> str:
    """Classic Edit/RichEdit child controls (Notepad, many dialogs): WM_GETTEXT with a timeout so a hung app cannot block JARVIS."""
    found = []
    cb = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def each(h, _):
        buf = ctypes.create_unicode_buffer(256); user32.GetClassNameW(h, buf, 256)
        if buf.value.lower().startswith(("edit", "richedit")):
            found.append(h)
        return True
    user32.EnumChildWindows(hwnd, cb(each), 0)
    best = ""
    for h in found:
        r = ctypes.c_size_t(0)
        if not user32.SendMessageTimeoutW(h, 0x000E, 0, 0, 2, 500, ctypes.byref(r)):      # WM_GETTEXTLENGTH
            continue
        ln = min(int(r.value), 20000)
        if ln <= 0:
            continue
        buf = ctypes.create_unicode_buffer(ln + 1)
        if user32.SendMessageTimeoutW(h, 0x000D, ln + 1, ctypes.addressof(buf), 2, 500, ctypes.byref(r)) and len(buf.value) > len(best):
            best = buf.value
    return best


def read_text(hwnd: int) -> str:
    t = _win32_edit_text(hwnd) if WIN else ""
    if t:
        return t
    d = _uia(UIA_TEXT, hwnd)
    t = (d or {}).get("text") or ""
    if t:
        return t
    els = _uia(UIA_FIND, hwnd, {"JV_NAME": "", "JV_MAX": "200"}) or []             # some apps expose the document text only as a control name
    texts = [e["name"] for e in els if e.get("type") in ("Pane", "Document", "Edit", "Text") and len(e.get("name", "")) > 1]
    return max(texts, key=len) if texts else ""


# ------------------------------------------------------------------ tools
class Desktop:
    def __init__(self, computer, executor, audit):
        self.computer, self.executor, self.audit = computer, executor, audit
        self._register()

    def _gate(self):
        self.computer._gate(); _need_win()

    def _win(self, sel: str) -> dict:
        self._gate()
        return resolve(sel)

    def _target(self, a) -> str:
        """Application name used to scope approvals ('notepad.exe')."""
        try:
            w = resolve(a["window"])
            return w["exe"] or w["title"]
        except ToolError:
            return a.get("window", "")[:60]

    def _title_of(self, a) -> str:
        try:
            return resolve(a["window"])["title"]
        except ToolError:
            return a.get("window", "")

    def _register(self):
        S = lambda req=True: {"type": "string", "required": req}
        I = lambda req=True: {"type": "integer", "required": req}
        r = self.executor.register
        r(Tool("desktop_windows", "List visible application windows (title, app, state). Titles may reveal private information.", 2, {}, self._list,
               risk=lambda a: Risk(2, "desktop.read", "windows", "lists the titles of all open windows")))
        r(Tool("desktop_active", "Identify the window that is currently in front.", 2, {}, self._active,
               risk=lambda a: Risk(2, "desktop.read", "windows", "reads the title of the front window")))
        r(Tool("desktop_focus", "Bring a window to the front (switch application).", 2, {"window": S()}, self._focus,
               risk=lambda a: Risk(2, "desktop.window", self._target(a), f"brings '{self._title_of(a)}' to the front")))
        r(Tool("desktop_window_state", "Minimize, maximize or restore a window.", 2, {"window": S(), "state": S()}, self._state_tool,
               risk=lambda a: Risk(2 if a.get("state") in ("minimize", "maximize", "restore") else 0, "desktop.window", self._target(a),
                                   f"{a.get('state')}s '{self._title_of(a)}'", deny="" if a.get("state") in ("minimize", "maximize", "restore") else "state must be minimize, maximize or restore")))
        r(Tool("desktop_close_window", "Ask a window to close (like clicking X). Unsaved work may block it; it is never force-killed.", 2, {"window": S()}, self._close,
               risk=self._risk_close))
        r(Tool("desktop_type", "Type text into a window (it is brought to the front first).", 2, {"window": S(), "text": S()}, self._type, quiet=("text",),
               risk=lambda a: self._with_target(risk_type(a.get("text", ""), self._title_of(a)), a)))
        r(Tool("desktop_hotkey", "Press a keyboard shortcut in a window, e.g. 'ctrl+s'.", 2, {"window": S(), "keys": S()}, self._hotkey,
               risk=lambda a: self._with_target(risk_hotkey(a.get("keys", ""), self._title_of(a)), a)))
        r(Tool("desktop_scroll", "Scroll the mouse wheel over a window (positive = up, negative = down).", 2, {"window": S(), "clicks": I()}, self._scroll,
               risk=lambda a: Risk(2, "desktop.input", self._target(a), f"scrolls '{self._title_of(a)}' by {a.get('clicks')} notches")))
        r(Tool("desktop_click", "Click at a position inside a window (x, y relative to the window's top-left corner).", 2, {"window": S(), "x": I(), "y": I(), "button": S(False)}, self._click,
               risk=lambda a: self._risk_click(a)))
        r(Tool("ui_find", "List the controls (buttons, fields, menus) of a window, optionally filtered by name.", 2, {"window": S(), "name": S(False)}, self._ui_find,
               risk=lambda a: Risk(2, "desktop.read", self._target(a), f"reads the controls of '{self._title_of(a)}'")))
        r(Tool("ui_invoke", "Activate a control (button, menu item, checkbox) by its exact name via UI Automation.", 2, {"window": S(), "name": S()}, self._ui_invoke,
               risk=lambda a: self._with_target(risk_element(a.get("name", ""), self._title_of(a)), a)))
        r(Tool("window_text", "Read the text content of a window's main text control (to verify what an application shows).", 2, {"window": S()}, self._read,
               risk=lambda a: Risk(2, "desktop.read", self._target(a), f"reads the text shown in '{self._title_of(a)}'")))

    def _with_target(self, risk: Risk, a) -> Risk:
        if risk.level and not risk.target:
            risk.target = self._target(a)
        elif risk.level:
            risk.target = self._target(a)               # approvals are scoped to the application, not the title
        return risk

    def _risk_close(self, a) -> Risk:
        try:
            w = resolve(a["window"])
        except ToolError:
            return Risk(2, "desktop.close", a.get("window", "")[:60], "closes the window")
        mine = any(i.get("popen") and i["popen"].pid == w["pid"] for i in self.computer.procs.values())
        if SENSITIVE_WINDOW.search(w["title"]):
            return Risk(3, "desktop.close", w["exe"], f"closes '{w['title']}' (security/credential window)")
        if mine:
            return Risk(2, "desktop.close", w["exe"], f"closes '{w['title']}' (an app JARVIS launched). If it has unsaved work it will ask to save and stay open.")
        return Risk(3, "desktop.close", w["exe"], f"closes '{w['title']}' which JARVIS did not open; it may contain unsaved work (the app will ask to save; nothing is force-killed)")

    def _risk_click(self, a) -> Risk:
        t = self._title_of(a)
        if SENSITIVE_WINDOW.search(t):
            return Risk(0, deny=f"'{t}' looks like a credential/payment/security window; JARVIS never clicks inside those")
        if a.get("button", "left") not in ("left", "right"):
            return Risk(0, deny="button must be left or right")
        return Risk(3 if a.get("button") == "right" else 2, "desktop.input", self._target(a), f"clicks at ({a.get('x')},{a.get('y')}) in '{t}' (a blind click: prefer ui_invoke)")

    # -- handlers (each returns evidence, never just "ok")
    def _list(self, a):
        self._gate()
        return [{k: v for k, v in w.items() if k != "rect"} for w in list_windows()]

    def _active(self, a):
        self._gate()
        w = next((x for x in list_windows() if x["foreground"]), None)
        return {"active": {k: w[k] for k in ("hwnd", "title", "exe", "pid")}} if w else {"active": None, "note": "no ordinary application window is in front"}

    def _focus(self, a):
        w = self._win(a["window"])
        ok = focus(w["hwnd"])
        return {"window": w["title"], "verified": ok, "state": _state(w["hwnd"]), **({} if ok else {"warning": "Windows did not let this window take focus"})}

    def _state_tool(self, a):
        w = self._win(a["window"])
        code = {"minimize": 6, "maximize": 3, "restore": 9}[a["state"]]
        user32.ShowWindow(w["hwnd"], code); time.sleep(0.25)
        st = _state(w["hwnd"])
        ok = {"minimize": st["minimized"], "maximize": st["maximized"] and not st["minimized"], "restore": not st["minimized"] and not st["maximized"]}[a["state"]]
        return {"window": w["title"], "requested": a["state"], "verified": ok, "state": st}

    def _close(self, a):
        w = self._win(a["window"])
        user32.PostMessageW(w["hwnd"], 0x0010, 0, 0)                           # WM_CLOSE: the app decides (it may ask to save)
        for _ in range(30):
            time.sleep(0.2)
            if not user32.IsWindow(w["hwnd"]):
                return {"window": w["title"], "closed": True, "verified": True}
        return {"window": w["title"], "closed": False, "verified": True,
                "note": "the window is still open - the application is probably asking about unsaved work. Nothing was force-closed; answer its dialog yourself."}

    def _type(self, a):
        w = self._win(a["window"])
        if not focus(w["hwnd"]):
            raise ToolError("could not bring the window to the front, so nothing was typed")
        type_text(a["text"]); time.sleep(0.3)
        return {"window": w["title"], "typed_chars": len(a["text"]), "note": "use window_text to verify what the application now shows"}

    def _hotkey(self, a):
        w = self._win(a["window"])
        mods, key, norm = parse_combo(a["keys"])
        if not focus(w["hwnd"]):
            raise ToolError("could not bring the window to the front, so nothing was sent")
        press_combo(mods, key); time.sleep(0.3)
        return {"window": w["title"], "sent": norm, "still_exists": bool(user32.IsWindow(w["hwnd"]))}

    def _scroll(self, a):
        w = self._win(a["window"])
        if not -50 <= a["clicks"] <= 50 or a["clicks"] == 0:
            raise ToolError("clicks must be between -50 and 50 (not 0)")
        if not focus(w["hwnd"]):
            raise ToolError("could not bring the window to the front, so nothing was scrolled")
        l, t, r, b = w["rect"]
        wheel((l + r) // 2, (t + b) // 2, a["clicks"]); time.sleep(0.2)
        return {"window": w["title"], "scrolled": a["clicks"]}

    def _click(self, a):
        w = self._win(a["window"])
        l, t, r, b = w["rect"]
        x, y = l + a["x"], t + a["y"]
        if not (l <= x < r and t <= y < b):
            raise ToolError("the position is outside the window")
        if not focus(w["hwnd"]):
            raise ToolError("could not bring the window to the front, so nothing was clicked")
        click(x, y, a.get("button", "left")); time.sleep(0.2)
        return {"window": w["title"], "clicked": [a["x"], a["y"]], "note": "a coordinate click cannot confirm its effect - check with window_text / ui_find"}

    def _ui_find(self, a):
        w = self._win(a["window"])
        els = _uia(UIA_FIND, w["hwnd"], {"JV_NAME": a.get("name", ""), "JV_MAX": str(MAX_ELEMENTS)}) or []
        return {"window": w["title"], "elements": els[:MAX_ELEMENTS]}

    def _ui_invoke(self, a):
        w = self._win(a["window"])
        d = _uia(UIA_INVOKE, w["hwnd"], {"JV_NAME": a["name"]}) or {}
        if not d.get("found"):
            raise ToolError(f"no enabled control named '{a['name'][:60]}' in '{w['title']}' (use ui_find to see the names)")
        if d.get("how") == "none":
            raise ToolError("the control exists but does not support being activated through UI Automation; nothing was done")
        time.sleep(0.4)
        return {"window": w["title"], "control": a["name"], "activated_via": d["how"], "window_still_exists": bool(user32.IsWindow(w["hwnd"])),
                "note": "activation reported by Windows; verify the effect with window_text / ui_find"}

    def _read(self, a):
        w = self._win(a["window"])
        t = read_text(w["hwnd"])
        return {"window": w["title"], "text": t[:5000], "chars": len(t), "truncated": len(t) > 5000}
