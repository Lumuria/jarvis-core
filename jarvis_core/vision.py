"""Visual desktop understanding (Slice 20): UI Automation tree, window capture and OCR as separate, replaceable providers.

Principles
  * ON REQUEST ONLY. There is no background or continuous capture anywhere: one tool call = one capture, rate limited
    (min 2 s apart, 30 per hour), each audited, each approval-gated (L2, `vision.capture`).
  * Capture uses PrintWindow of the ONE window you name (not the whole screen), so other windows that overlap it are not recorded.
  * Credential/payment/security windows and password managers are refused; password-field values are never read (names only).
  * Screenshots are saved only inside the JARVIS data folder, only when asked (`vision_capture`); OCR deletes its temporary image.
  * Everything read from a screen is untrusted external content: secrets redacted, AI-directed instructions flagged, never obeyed.
  * Providers: UIA (structure, exact), Windows OCR (built in, language packs decide which scripts work), Tesseract (optional, if installed).
    Which ones are really available is reported honestly by `vision_status`; nothing pretends to see what it cannot."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

from . import desktop as dk
from .mail import sanitize_external
from .redact import redact_text
from .tools import Risk, Tool, ToolError

WIN = sys.platform == "win32"
MIN_INTERVAL = 2.0
MAX_PER_HOUR = 30
MAX_ELEMENTS = 150
SENSITIVE_EXE = re.compile(r"(?i)(keepass|bitwarden|1password|lastpass|dashlane|nordpass|authenticator|winauth)")


class VisionError(ToolError):
    pass


# ------------------------------------------------------------------ pure helpers (tested on every OS)
class CaptureLimiter:
    def __init__(self, min_interval=MIN_INTERVAL, per_hour=MAX_PER_HOUR, clock=time.time):
        self.min_interval, self.per_hour, self.clock, self.stamps = min_interval, per_hour, clock, []

    def check(self):
        now = self.clock()
        self.stamps = [t for t in self.stamps if now - t < 3600]
        if self.stamps and now - self.stamps[-1] < self.min_interval:
            raise VisionError("captures are limited to one every %.0f seconds; JARVIS never captures continuously" % self.min_interval)
        if len(self.stamps) >= self.per_hour:
            raise VisionError(f"capture limit reached ({self.per_hour} per hour)")

    def record(self):
        self.stamps.append(self.clock())


def describe_elements(els: list[dict]) -> str:
    """Turn a UIA element list into a short plain-language description (data only, no instructions)."""
    groups: dict[str, list[str]] = {}
    for e in els:
        t = e.get("type") or "Control"
        label = (e.get("name") or e.get("id") or "").strip()
        if e.get("password"):
            label = "(password field)"
        if not label:
            continue
        groups.setdefault(t, []).append(label + ("" if e.get("enabled", True) else " (disabled)"))
    order = ["Button", "Edit", "Document", "MenuItem", "TabItem", "CheckBox", "RadioButton", "ComboBox", "Hyperlink", "ListItem", "Text"]
    parts = []
    for t in order + [k for k in groups if k not in order]:
        if t in groups:
            items = list(dict.fromkeys(groups[t]))[:12]
            parts.append(f"{t} ({len(groups[t])}): " + ", ".join(items))
    return "; ".join(parts) or "no labelled controls found"


def find_words(lines: list[dict], needle: str) -> list[dict]:
    """Locate `needle` (one or several words, case-insensitive) in OCR output -> boxes [{x,y,w,h,text}] in image pixels."""
    want = [w for w in re.split(r"\s+", needle.strip().lower()) if w]
    if not want:
        return []
    hits = []
    for ln in lines:
        ws = ln.get("words") or []
        toks = [w["t"].lower().strip(".,;:!?()[]\"'") for w in ws]
        for i in range(len(ws) - len(want) + 1):
            if all(want[k] in toks[i + k] for k in range(len(want))):
                seg = ws[i:i + len(want)]
                x, y = min(w["x"] for w in seg), min(w["y"] for w in seg)
                x2, y2 = max(w["x"] + w["w"] for w in seg), max(w["y"] + w["h"] for w in seg)
                hits.append({"x": int(x), "y": int(y), "w": int(x2 - x), "h": int(y2 - y), "text": " ".join(w["t"] for w in seg), "center": [int((x + x2) / 2), int((y + y2) / 2)]})
    return hits


def parse_tesseract_tsv(tsv: str) -> list[dict]:
    lines: dict[tuple, list] = {}
    for row in tsv.splitlines()[1:]:
        c = row.split("\t")
        if len(c) < 12 or not c[11].strip() or c[0] != "5":
            continue
        lines.setdefault((c[2], c[3], c[4]), []).append({"t": c[11], "x": int(c[6]), "y": int(c[7]), "w": int(c[8]), "h": int(c[9])})
    return [{"text": " ".join(w["t"] for w in ws), "words": ws} for ws in lines.values()]


# ------------------------------------------------------------------ Windows providers
PS_DPI = ("Add-Type -TypeDefinition 'using System;using System.Runtime.InteropServices;public class JVW{[DllImport(\"user32.dll\")]public static extern bool SetProcessDPIAware();"
          "[DllImport(\"user32.dll\")]public static extern bool PrintWindow(IntPtr h,IntPtr dc,uint f);}';[void][JVW]::SetProcessDPIAware();Add-Type -AssemblyName System.Drawing;")
PS_CAPTURE = PS_DPI + (
    "$h=[IntPtr][int64]$env:JV_HWND;$w=[int]$env:JV_W;$ht=[int]$env:JV_H;$bmp=New-Object Drawing.Bitmap $w,$ht;$g=[Drawing.Graphics]::FromImage($bmp);"
    "$dc=$g.GetHdc();$ok=[JVW]::PrintWindow($h,$dc,2);$g.ReleaseHdc($dc);$g.Dispose();"
    "$seen=@{};for($i=0;$i -lt 400;$i++){$px=$bmp.GetPixel(($i*7919)%$w,($i*104729)%$ht);$seen[$px.ToArgb()]=1;if($seen.Count -gt 3){break}};"
    "$bmp.Save($env:JV_OUT,[Drawing.Imaging.ImageFormat]::Png);$bmp.Dispose();"
    "ConvertTo-Json -Compress -InputObject @{ok=[bool]$ok;blank=($seen.Count -le 1)}")
PS_OCR = (
    "Add-Type -AssemblyName System.Runtime.WindowsRuntime;"
    "$null=[Windows.Storage.StorageFile,Windows.Storage,ContentType=WindowsRuntime];$null=[Windows.Media.Ocr.OcrEngine,Windows.Foundation,ContentType=WindowsRuntime];"
    "$null=[Windows.Graphics.Imaging.BitmapDecoder,Windows.Foundation,ContentType=WindowsRuntime];"
    "$asTask=([System.WindowsRuntimeSystemExtensions].GetMethods()|Where-Object{$_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'})[0];"
    "function Aw($op,$t){$k=$asTask.MakeGenericMethod($t).Invoke($null,@($op));[void]$k.Wait(-1);$k.Result};"
    "$eng=[Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages();if($null -eq $eng){'{\"error\":\"no OCR language is installed in Windows\"}';exit 0};"
    "$f=Aw ([Windows.Storage.StorageFile]::GetFileFromPathAsync($env:JV_IMG)) ([Windows.Storage.StorageFile]);"
    "$s=Aw ($f.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream]);"
    "$d=Aw ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($s)) ([Windows.Graphics.Imaging.BitmapDecoder]);"
    "$b=Aw ($d.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap]);"
    "$r=Aw ($eng.RecognizeAsync($b)) ([Windows.Media.Ocr.OcrResult]);"
    "$ls=@($r.Lines|ForEach-Object{@{text=$_.Text;words=@($_.Words|ForEach-Object{@{t=$_.Text;x=[int]$_.BoundingRect.X;y=[int]$_.BoundingRect.Y;w=[int]$_.BoundingRect.Width;h=[int]$_.BoundingRect.Height}})}});"
    "ConvertTo-Json -Compress -Depth 6 -InputObject @{lang=$eng.RecognizerLanguage.LanguageTag;lines=$ls}")
PS_OCR_PROBE = (
    "Add-Type -AssemblyName System.Runtime.WindowsRuntime;$null=[Windows.Media.Ocr.OcrEngine,Windows.Foundation,ContentType=WindowsRuntime];"
    "$e=[Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages();"
    "ConvertTo-Json -Compress -InputObject @{ok=($null -ne $e);lang=$(if($e){$e.RecognizerLanguage.LanguageTag}else{''})}")
UIA_DESCRIBE = dk.UIA_HEAD + (
    "$all=$root.FindAll([System.Windows.Automation.TreeScope]::Descendants,[System.Windows.Automation.Condition]::TrueCondition);$out=@();"
    "foreach($e in $all){if($e.Current.IsOffscreen){continue};$n=$e.Current.Name;$i=$e.Current.AutomationId;if($n -eq '' -and $i -eq ''){continue};"
    "$r=$e.Current.BoundingRectangle;$out+=[pscustomobject]@{name=$n;type=($e.Current.ControlType.ProgrammaticName -replace 'ControlType\\.','');id=$i;enabled=$e.Current.IsEnabled;password=$e.Current.IsPassword;"
    "x=[int]$r.X;y=[int]$r.Y;w=[int]$r.Width;h=[int]$r.Height};if($out.Count -ge [int]$env:JV_MAX){break}};ConvertTo-Json -InputObject @($out) -Compress -Depth 4")


def _ps(script, env=None, timeout=40):
    if not WIN:
        raise VisionError("this action is only supported on Windows")
    r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", "[Console]::OutputEncoding=[Text.Encoding]::UTF8;" + script], capture_output=True, text=True,
                       encoding="utf-8", timeout=timeout, env={**os.environ, **(env or {})})
    if r.returncode != 0:
        raise VisionError("vision step failed: " + (r.stderr or r.stdout).strip()[:200])
    try:
        return json.loads(r.stdout.strip() or "null")
    except ValueError:
        raise VisionError("unreadable output from the vision step") from None


def png_size(path: Path) -> tuple[int, int]:
    b = path.read_bytes()[:32]
    if b[:8] != b"\x89PNG\r\n\x1a\n":
        raise VisionError("not a PNG")
    return int.from_bytes(b[16:20], "big"), int.from_bytes(b[20:24], "big")


class Vision:
    def __init__(self, computer, executor, audit, data_dir: Path, limiter=None):
        self.computer, self.ex, self.audit, self.data = computer, executor, audit, Path(data_dir)
        self.limiter = limiter or CaptureLimiter()
        self._register()

    def _gate(self):
        self.computer._gate()
        if not WIN:
            raise VisionError("visual desktop actions are only supported on Windows")

    # ---- providers
    def ocr_providers(self) -> dict:
        out = {"windows_ocr": {"available": False, "detail": "Windows only"}, "tesseract": {"available": bool(shutil.which("tesseract")), "detail": "optional external program"}}
        if WIN:
            try:
                d = _ps(PS_OCR_PROBE, timeout=30)
                out["windows_ocr"] = {"available": bool(d and d.get("ok")), "detail": (d or {}).get("lang") or "no OCR language installed (Windows Settings > Time & language > Language)"}
            except ToolError as e:
                out["windows_ocr"] = {"available": False, "detail": str(e)[:120]}
        return out

    def _register(self):
        S = lambda req=True: {"type": "string", "required": req}
        B = lambda: {"type": "boolean", "required": False}
        r = self.ex.register
        r(Tool("vision_status", "Which vision providers (UI Automation, OCR) are really available; capture limits. Captures nothing.", 1, {}, self._status))
        r(Tool("vision_describe", "Describe a window from its UI Automation tree (controls, labels, enabled state). No pixels are captured; password values are never read.", 2, {"window": S()}, self._describe,
               risk=lambda a: self._risk(a, "vision.read", "reads the labelled controls of")))
        r(Tool("vision_capture", "Save a PNG of ONE window (PrintWindow: overlapping windows are not recorded) into the JARVIS data folder.", 2, {"window": S()}, self._capture,
               risk=lambda a: self._risk(a, "vision.capture", "captures an image of")))
        r(Tool("vision_ocr", "Read the text visible in ONE window using OCR (the temporary image is deleted).", 2, {"window": S()}, self._ocr,
               risk=lambda a: self._risk(a, "vision.capture", "captures and reads by OCR the text of")))
        r(Tool("vision_find_text", "Find where text appears in a window (OCR) and return click coordinates relative to the window.", 2, {"window": S(), "text": S()}, self._find,
               risk=lambda a: self._risk(a, "vision.capture", "captures and searches by OCR the window")))
        r(Tool("vision_verify", "Check that a window now shows some text (UI Automation first, OCR as fallback). Use after an action to confirm it worked.", 2, {"window": S(), "expect": S()}, self._verify,
               risk=lambda a: self._risk(a, "vision.read", "checks the displayed text of")))

    def _status(self, a):
        return {"providers": {"ui_automation": {"available": WIN, "detail": "Windows only"}, **self.ocr_providers()}, "captures_last_hour": len(self.limiter.stamps),
                "limits": {"min_interval_s": MIN_INTERVAL, "per_hour": MAX_PER_HOUR}, "continuous_capture": False,
                "image_understanding": "JARVIS reads structure (UI Automation) and text (OCR). It does not interpret pictures/icons unless a vision-capable AI provider is added (not implemented).",
                "captures_dir": str(self.data / "screenshots")}

    def _title(self, a):
        try:
            return dk.resolve(a["window"])
        except ToolError:
            return None

    def _risk(self, a, cat, verb):
        w = self._title(a) if WIN else None
        title = (w or {}).get("title") or a.get("window", "")
        exe = (w or {}).get("exe", "")
        if dk.SENSITIVE_WINDOW.search(title) or SENSITIVE_EXE.search(exe + " " + title):
            return Risk(0, deny=f"'{title[:60]}' looks like a credential/payment/security window; JARVIS never looks inside those")
        return Risk(2, cat, exe or title[:60], f"{verb} the window '{title[:80]}' once (no continuous capture)")

    def _window(self, a) -> dict:
        self._gate()
        w = dk.resolve(a["window"])
        if dk.SENSITIVE_WINDOW.search(w["title"]) or SENSITIVE_EXE.search(w["exe"] + " " + w["title"]):
            raise VisionError("refused: credential/payment/security window")
        return w

    def _grab(self, w, out: Path) -> dict:
        if w["minimized"]:
            raise VisionError("the window is minimized; restore it first (desktop_window_state)")
        l, t, r, b = w["rect"]
        width, height = r - l, b - t
        if width < 20 or height < 20 or width > 8000 or height > 8000:
            raise VisionError("the window size is not capturable")
        self.limiter.check()
        d = _ps(PS_CAPTURE, {"JV_HWND": str(w["hwnd"]), "JV_W": str(width), "JV_H": str(height), "JV_OUT": str(out)})
        self.limiter.record()
        self.audit.log("user", "vision.capture", {"app": w["exe"], "width": width, "height": height})      # app name only, never the title or the content
        if not out.is_file():
            raise VisionError("the capture produced no image")
        if d.get("blank"):
            raise VisionError("the window rendered as a blank image (some apps do not support background capture); bring it to the front and try again")
        return {"width": width, "height": height}

    # ---- handlers
    def _describe(self, a):
        w = self._window(a)
        els = dk._uia(UIA_DESCRIBE, w["hwnd"], {"JV_MAX": str(MAX_ELEMENTS)}) or []
        for e in els:
            if e.get("password"):
                e["name"] = ""
            e["name"] = sanitize_external(e.get("name", ""), 80)["text"]
        s = sanitize_external(describe_elements(els), 2500)
        return {"untrusted_external_content": True, "window": sanitize_external(w["title"], 120)["text"], "app": w["exe"], "summary": s["text"], "injection_suspected": s["injection_suspected"],
                "elements": [{k: e[k] for k in ("name", "type", "id", "enabled", "x", "y", "w", "h")} for e in els[:80]], "count": len(els)}

    def _capture(self, a):
        w = self._window(a)
        d = self.data / "screenshots"; d.mkdir(exist_ok=True)
        out = d / f"window_{int(time.time())}.png"
        info = self._grab(w, out)
        pw, ph = png_size(out)
        return {"file": str(out), **info, "bytes": out.stat().st_size, "verified": (pw, ph) == (info["width"], info["height"]),
                "note": "saved only in the JARVIS data folder; it may contain private information"}

    def _ocr_image(self, img: Path) -> dict:
        prov = []
        if WIN:
            d = _ps(PS_OCR, {"JV_IMG": str(img)}, timeout=60)
            if d and not d.get("error"):
                return {"provider": "windows_ocr", "lang": d.get("lang"), "lines": d.get("lines") or []}
            prov.append((d or {}).get("error", "windows OCR failed"))
        t = shutil.which("tesseract")
        if t:
            r = subprocess.run([t, str(img), "stdout", "tsv"], capture_output=True, text=True, encoding="utf-8", timeout=60)
            if r.returncode == 0:
                return {"provider": "tesseract", "lang": "default", "lines": parse_tesseract_tsv(r.stdout)}
            prov.append("tesseract failed")
        raise VisionError("no OCR provider is available (" + "; ".join(prov or ["Windows OCR needs Windows; Tesseract is not installed"]) + ")")

    def _with_image(self, a):
        w = self._window(a)
        tmp = Path(self.data) / "screenshots" / f".ocr_{int(time.time() * 1000)}.png"
        tmp.parent.mkdir(exist_ok=True)
        try:
            info = self._grab(w, tmp)
            return w, info, self._ocr_image(tmp)
        finally:
            tmp.unlink(missing_ok=True)

    def _ocr(self, a):
        w, info, o = self._with_image(a)
        text = "\n".join(l["text"] for l in o["lines"])
        s = sanitize_external(text)
        return {"untrusted_external_content": True, "provider": o["provider"], "language": o["lang"], "window": sanitize_external(w["title"], 120)["text"], "text": s["text"],
                "truncated": s["truncated"], "injection_suspected": s["injection_suspected"], "lines": len(o["lines"]),
                "note": "OCR can misread characters; Windows OCR only reads the scripts of the installed Windows languages"}

    def _find(self, a):
        w, info, o = self._with_image(a)
        hits = find_words(o["lines"], a["text"])
        return {"found": bool(hits), "matches": [{**h, "click_x": h["center"][0], "click_y": h["center"][1]} for h in hits[:10]], "provider": o["provider"],
                "coordinates": "relative to the window's top-left corner; pass them to desktop_click (still needs its own approval)"}

    def _verify(self, a):
        w = self._window(a)
        want = a["expect"].strip().lower()
        if not want:
            raise VisionError("say what text to look for")
        try:
            got = dk.read_text(w["hwnd"])
        except ToolError:
            got = ""
        if want in (got + " " + w["title"]).lower():
            return {"verified": True, "evidence": "ui_automation", "window": w["title"][:80]}
        els = dk._uia(UIA_DESCRIBE, w["hwnd"], {"JV_MAX": str(MAX_ELEMENTS)}) or []
        if any(want in (e.get("name") or "").lower() for e in els if not e.get("password")):
            return {"verified": True, "evidence": "ui_automation_controls", "window": w["title"][:80]}
        return {"verified": False, "evidence": "not found in UI Automation text/controls; use vision_ocr to check what is drawn", "window": w["title"][:80]}
