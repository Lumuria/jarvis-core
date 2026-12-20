"""Persistent reminder scheduler.

- Reminders live in SQLite, so they survive restarts. A background thread checks every few seconds while JARVIS is running.
- Each (reminder, due time) can fire exactly once (UNIQUE constraint) -> no duplicates after restart or double ticks.
- Reminders that came due while JARVIS was not running are delivered on next start, labelled MISSED.
- Delivery: an in-app notification (shown by the dashboard) always; a Windows toast when running on Windows (best-effort).
HONEST LIMIT: JARVIS must be running to alert you. Use Windows startup registration (startup.py) so it starts at login.
"""
from __future__ import annotations
import calendar
import os
import re
import subprocess
import threading
import time
from datetime import datetime, timedelta, timezone

SCHEMA = """
CREATE TABLE IF NOT EXISTS reminders(
  id INTEGER PRIMARY KEY, title TEXT NOT NULL, due_ts REAL NOT NULL, recurrence TEXT NOT NULL DEFAULT 'none', tz TEXT,
  status TEXT NOT NULL DEFAULT 'pending', fired_count INTEGER NOT NULL DEFAULT 0, created REAL NOT NULL, updated REAL NOT NULL);
CREATE TABLE IF NOT EXISTS reminder_fires(
  id INTEGER PRIMARY KEY, reminder_id INTEGER NOT NULL, due_ts REAL NOT NULL, fired_ts REAL NOT NULL, missed INTEGER NOT NULL DEFAULT 0,
  UNIQUE(reminder_id, due_ts));
CREATE TABLE IF NOT EXISTS notifications(
  id INTEGER PRIMARY KEY, ts REAL NOT NULL, kind TEXT NOT NULL, title TEXT NOT NULL, body TEXT NOT NULL DEFAULT '',
  reminder_id INTEGER, acked INTEGER NOT NULL DEFAULT 0, delivery TEXT NOT NULL DEFAULT '');
"""
MISSED_AFTER_S = 120          # fired later than this after its due time => labelled missed
MIN_INTERVAL_S = 60
RECURRENCES = ("none", "daily", "weekly", "monthly")


def get_tz(name: str | None):
    """None -> this computer's current zone; '+03:00'/'UTC+03:00' fixed offsets; otherwise an IANA name."""
    if not name:
        return datetime.now().astimezone().tzinfo
    m = re.fullmatch(r"(?:UTC|GMT)?\s*([+-])(\d{1,2})(?::?(\d{2}))?", name.strip(), re.I)
    if m:
        d = timedelta(hours=int(m.group(2)), minutes=int(m.group(3) or 0))
        return timezone(d if m.group(1) == "+" else -d)
    if name.strip().upper() == "UTC":
        return timezone.utc
    from zoneinfo import ZoneInfo
    try:
        return ZoneInfo(name.strip())
    except Exception as e:   # unknown zone or tzdata missing
        raise ValueError(f"unknown time zone '{name}'") from e


def validate_recurrence(r: str) -> str:
    r = (r or "none").strip().lower()
    if r in RECURRENCES:
        return r
    m = re.fullmatch(r"every:(\d+)", r)
    if m and int(m.group(1)) >= MIN_INTERVAL_S:
        return r
    raise ValueError(f"recurrence must be one of {RECURRENCES} or every:<seconds >= {MIN_INTERVAL_S}>")


def next_due(due: float, rec: str, tz_name: str | None, now: float) -> float | None:
    """First occurrence strictly after `now` (wall-clock aware for daily/weekly/monthly)."""
    if rec == "none":
        return None
    if rec.startswith("every:"):
        step = int(rec.split(":")[1])
        return due + step * (int((now - due) // step) + 1)
    tz = get_tz(tz_name)
    base = datetime.fromtimestamp(due, tz)
    n = 0
    while True:
        n += 1
        if rec == "daily":
            cand = base + timedelta(days=n)
        elif rec == "weekly":
            cand = base + timedelta(weeks=n)
        else:
            mi = base.month - 1 + n
            y, mo = base.year + mi // 12, mi % 12 + 1
            cand = base.replace(year=y, month=mo, day=min(base.day, calendar.monthrange(y, mo)[1]))
        if cand.timestamp() > now:
            return cand.timestamp()


AUMID = "JARVIS.Core"


def parse_toast_output(rc: int, out: str, err: str) -> tuple[bool, str]:
    """Interpret the PowerShell result. 'Enabled' is the only setting under which Windows actually displays the toast."""
    if rc != 0:
        return False, ("PowerShell/toast API failed: " + (err or out or "no output").strip())[:200]
    kv = dict(p.split("=", 1) for p in out.strip().replace("\r", "").split(";") if "=" in p)
    setting = kv.get("setting", "unknown")
    if setting == "unknown":
        return False, "toast was handed to Windows but Windows would not report its notification state (no interactive desktop session?); cannot confirm it was displayed"
    if setting != "Enabled":
        return False, f"toast handed to Windows but notifications are '{setting}' for JARVIS (check Windows Settings > System > Notifications, Focus Assist / Do Not Disturb)"
    return True, f"toast accepted by Windows (setting=Enabled, items in Action Center history={kv.get('history', 'n/a')})"


class WindowsToast:
    """Native toast through the WinRT API via PowerShell (Windows only).
    JARVIS registers its own AppUserModelID in HKCU (no admin needed) - without it Windows often drops toasts from unpackaged apps.
    Text is passed via environment variables, never interpolated into the script."""
    PS = ("$ErrorActionPreference='Stop';$step='start';"
          "try{"
          "$step='load-manager';[void][Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime];"
          "$step='load-xml';[void][Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime];"
          "[void][Windows.UI.Notifications.ToastNotification, Windows.UI.Notifications, ContentType = WindowsRuntime];"
          "$step='template';$x=[Windows.UI.Notifications.ToastNotificationManager]::GetTemplateContent([Windows.UI.Notifications.ToastTemplateType]::ToastText02);"
          "if($x -eq $null){throw 'GetTemplateContent returned null (toast templates unavailable on this Windows edition)'};"
          "$step='text';$n=$x.GetElementsByTagName('text');"
          "[void]$n.Item(0).AppendChild($x.CreateTextNode($env:JV_TITLE));[void]$n.Item(1).AppendChild($x.CreateTextNode($env:JV_BODY));"
          "$step='notifier';$no=[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($env:JV_AUMID);"
          "if($no -eq $null){throw 'CreateToastNotifier returned null'};$set='unknown';if($no.Setting -ne $null){$set=$no.Setting.ToString()};"
          "$step='show';$no.Show([Windows.UI.Notifications.ToastNotification]::new($x));"
          "$h='n/a';try{$h=@([Windows.UI.Notifications.ToastNotificationManager]::History.GetHistory($env:JV_AUMID)).Count}catch{};"
          "Write-Output ('setting='+$set+';history='+$h)"
          "}catch{[Console]::Error.WriteLine('step='+$step+': '+$_.Exception.Message);exit 1}")

    def __init__(self, runner=None, reg=None):
        self.runner, self._reg, self.registered = runner or subprocess.run, reg, False

    def available(self) -> bool:
        return os.name == "nt"

    def register_app_id(self) -> bool:
        reg = self._reg
        if reg is None:
            if os.name != "nt":
                return False
            import winreg as reg
        with reg.CreateKeyEx(reg.HKEY_CURRENT_USER, rf"Software\Classes\AppUserModelId\{AUMID}", 0, reg.KEY_SET_VALUE) as k:
            reg.SetValueEx(k, "DisplayName", 0, reg.REG_SZ, "J.A.R.V.I.S.")
            reg.SetValueEx(k, "ShowInSettings", 0, reg.REG_DWORD, 1)
        self.registered = True
        return True

    def notify(self, title: str, body: str) -> tuple[bool, str]:
        if not self.available():
            return False, "not Windows"
        try:
            if not self.registered:
                self.register_app_id()
            r = self.runner(["powershell", "-NoProfile", "-NonInteractive", "-Command", self.PS], capture_output=True, text=True, timeout=20,
                            env={**os.environ, "JV_TITLE": title[:200], "JV_BODY": body[:300], "JV_AUMID": AUMID})
            return parse_toast_output(r.returncode, r.stdout, r.stderr)
        except Exception as e:
            return False, f"{type(e).__name__}: {str(e)[:120]}"


class Scheduler:
    periodic: list = []   # extra callables run every loop (briefings); each is isolated so one failure never stops reminders
    hook = None      # optional callable(kind, title, body) for integrations; must never raise

    def __init__(self, db, audit, notifier=None, clock=time.time, interval_s: float = 5.0):
        self.db, self.audit, self.notifier, self.clock, self.interval_s = db, audit, notifier, clock, interval_s
        self.periodic = []
        with db.lock:
            db.conn.executescript(SCHEMA)
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self.last_tick: float | None = None

    # ---- CRUD
    def add(self, title: str, due_ts: float, recurrence: str = "none", tz: str | None = None) -> dict:
        title = (title or "").strip()
        if not title:
            raise ValueError("a reminder needs text")
        recurrence = validate_recurrence(recurrence)
        get_tz(tz)
        now = self.clock()
        cur = self.db.execute("INSERT INTO reminders(title,due_ts,recurrence,tz,status,created,updated) VALUES(?,?,?,?, 'pending',?,?)",
                              (title[:500], float(due_ts), recurrence, tz, now, now))
        self.audit.log("user", "reminder.add", {"id": cur.lastrowid, "due_ts": due_ts, "recurrence": recurrence})
        return self.get(cur.lastrowid)

    def get(self, rid: int) -> dict | None:
        return self.db.one("SELECT * FROM reminders WHERE id=?", (rid,))

    def list(self, include_closed: bool = False) -> list[dict]:
        q = "SELECT * FROM reminders" + ("" if include_closed else " WHERE status IN ('pending','fired')") + " ORDER BY due_ts"
        return self.db.query(q)

    def update(self, rid: int, title=None, due_ts=None, recurrence=None, tz=None) -> dict | None:
        r = self.get(rid)
        if not r:
            return None
        if recurrence is not None:
            recurrence = validate_recurrence(recurrence)
        if tz is not None:
            get_tz(tz)
        status = "pending" if due_ts is not None and r["status"] in ("fired", "done") else r["status"]
        self.db.execute("UPDATE reminders SET title=?,due_ts=?,recurrence=?,tz=?,status=?,updated=? WHERE id=?",
                        ((title or r["title"])[:500], float(due_ts) if due_ts is not None else r["due_ts"],
                         recurrence or r["recurrence"], tz if tz is not None else r["tz"], status, self.clock(), rid))
        self.audit.log("user", "reminder.update", {"id": rid})
        return self.get(rid)

    def delete(self, rid: int) -> bool:
        ok = self.db.execute("DELETE FROM reminders WHERE id=?", (rid,)).rowcount > 0
        if ok:
            self.audit.log("user", "reminder.delete", {"id": rid})
        return ok

    def snooze(self, rid: int, minutes: float = 10) -> dict | None:
        if not self.get(rid):
            return None
        minutes = max(1.0, min(float(minutes), 7 * 24 * 60))
        self.db.execute("UPDATE reminders SET due_ts=?,status='pending',updated=? WHERE id=?", (self.clock() + minutes * 60, self.clock(), rid))
        self.audit.log("user", "reminder.snooze", {"id": rid, "minutes": minutes})
        return self.get(rid)

    def done(self, rid: int) -> dict | None:
        r = self.get(rid)
        if not r:
            return None
        if r["recurrence"] != "none" and r["status"] == "pending":   # completing a recurring one just waits for the next occurrence
            pass
        else:
            self.db.execute("UPDATE reminders SET status='done',updated=? WHERE id=?", (self.clock(), rid))
        self.audit.log("user", "reminder.done", {"id": rid})
        return self.get(rid)

    # ---- notifications
    def notifications(self, unacked_only: bool = True) -> list[dict]:
        return self.db.query("SELECT * FROM notifications" + (" WHERE acked=0" if unacked_only else "") + " ORDER BY id DESC LIMIT 100")

    def ack(self, nid: int) -> bool:
        return self.db.execute("UPDATE notifications SET acked=1 WHERE id=?", (nid,)).rowcount > 0

    # ---- firing
    def tick(self, now: float | None = None) -> list[dict]:
        now = self.clock() if now is None else now
        self.last_tick = now
        fired = []
        for r in self.db.query("SELECT * FROM reminders WHERE status='pending' AND due_ts<=? ORDER BY due_ts", (now,)):
            missed = now - r["due_ts"] > MISSED_AFTER_S
            with self.db.tx():
                ins = self.db.execute("INSERT OR IGNORE INTO reminder_fires(reminder_id,due_ts,fired_ts,missed) VALUES(?,?,?,?)",
                                      (r["id"], r["due_ts"], now, int(missed)))
                nxt = next_due(r["due_ts"], r["recurrence"], r["tz"], now)
                if nxt is None:
                    self.db.execute("UPDATE reminders SET status='fired',fired_count=fired_count+1,updated=? WHERE id=?", (now, r["id"]))
                else:
                    self.db.execute("UPDATE reminders SET due_ts=?,fired_count=fired_count+1,updated=? WHERE id=?", (nxt, now, r["id"]))
            if ins.rowcount == 0:       # this exact occurrence already fired earlier -> never twice
                continue
            body = ("MISSED (was due " + datetime.fromtimestamp(r["due_ts"], get_tz(r["tz"])).strftime("%Y-%m-%d %H:%M") + ")") if missed else "Due now"
            delivery = "in-app"
            if self.notifier is not None and self.notifier.available():
                try:
                    ok, detail = self.notifier.notify("J.A.R.V.I.S. reminder", f"{r['title']} - {body}")
                except Exception as e:      # a broken toast must never lose the in-app notification or stop other reminders
                    ok, detail = False, type(e).__name__
                delivery += f"; windows-toast: {'ok' if ok else 'failed (' + detail + ')'}"
            cur = self.db.execute("INSERT INTO notifications(ts,kind,title,body,reminder_id,delivery) VALUES(?,?,?,?,?,?)",
                                  (now, "reminder_missed" if missed else "reminder", r["title"], body, r["id"], delivery))
            self.audit.log("system", "reminder.fired", {"id": r["id"], "missed": missed, "notification": cur.lastrowid})
            if self.hook:
                try:
                    self.hook("reminder_missed" if missed else "reminder", r["title"], body)
                except Exception as e:      # WhatsApp/n8n forwarding problems must not affect reminders
                    self.audit.log("system", "reminder.hook_failed", {"id": r["id"], "error": type(e).__name__}, ok=False)
            fired.append({**r, "missed": missed})
        return fired

    # ---- background loop
    def start(self):
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        try:
            self.tick()   # startup recovery: deliver anything that came due while JARVIS was closed (labelled missed)
        except Exception as e:
            self.audit.log("system", "scheduler.error", {"error": type(e).__name__, "phase": "startup"}, ok=False)
        def loop():
            while not self._stop.wait(self.interval_s):
                try:
                    self.tick()
                except Exception as e:   # never let the loop die
                    self.audit.log("system", "scheduler.error", {"error": type(e).__name__}, ok=False)
                for fn in list(self.periodic):
                    try:
                        fn()
                    except Exception as e:
                        self.audit.log("system", "scheduler.periodic_error", {"error": type(e).__name__}, ok=False)
        self._thread = threading.Thread(target=loop, name="jarvis-scheduler", daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()

    def running(self) -> bool:
        return bool(self._thread and self._thread.is_alive() and self.last_tick and time.time() - self.last_tick < self.interval_s * 4 + 5)


# ---- natural-language time parsing (English + Arabic) --------------------------------------
_UNIT = {"sec": 1, "min": 60, "hour": 3600, "hr": 3600, "day": 86400, "week": 604800,
         "ثانيه": 1, "ثواني": 1, "دقيقه": 60, "دقائق": 60, "دقايق": 60, "ساعه": 3600, "ساعات": 3600, "يوم": 86400, "ايام": 86400}
_REL_EN = re.compile(r"\bin\s+(\d+(?:\.\d+)?|an?|half an)\s*(sec|min|hour|hr|day|week)\w*", re.I)
_REL_AR = re.compile(r"بعد\s+(\d+)\s*(ثانيه|ثواني|دقيقه|دقائق|دقايق|ساعه|ساعات|يوم|ايام)")
_ABS_EN = re.compile(r"\b(?:(today|tonight|tomorrow)\s+)?at\s+(\d{1,2})(?::(\d{2}))?\s*(am|pm)?\b|\b(tomorrow)\b", re.I)
_ABS_AR = re.compile(r"(?:(بكره|غدا)\s+)?(?:ال)?ساعه\s+(\d{1,2})(?::(\d{2}))?\s*(مساء|م|صباحا|ص)?|\b(بكره|غدا)\b")


def parse_when(norm: str, now: float, tz_name: str | None = None):
    """Find a time phrase in `norm` (digits/hamza already normalised). Returns (due_ts, (start, end)) or None."""
    m = _REL_EN.search(norm)
    if m:
        q = m.group(1).lower(); n = 0.5 if q.startswith("half") else (1.0 if q in ("a", "an") else float(q))
        return now + n * _UNIT[m.group(2).lower()], m.span()
    m = _REL_AR.search(norm)
    if m:
        return now + float(m.group(1)) * _UNIT[m.group(2)], m.span()
    tz = get_tz(tz_name); today = datetime.fromtimestamp(now, tz)
    for rx, tomorrow_words, pm_words in ((_ABS_EN, ("tomorrow",), ("pm",)), (_ABS_AR, ("بكره", "غدا"), ("مساء", "م"))):
        m = rx.search(norm)
        if not m:
            continue
        g = m.groups(); day_word = (g[0] or g[4] or "").lower()
        if g[1] is None:      # only "tomorrow" / "بكره" -> 09:00
            hh, mm = 9, 0
        else:
            hh, mm = int(g[1]), int(g[2] or 0)
            ap = (g[3] or "").lower()
            if ap in pm_words and hh < 12:
                hh += 12
            elif ap in ("am", "صباحا", "ص") and hh == 12:
                hh = 0
            if hh > 23 or mm > 59:
                return None
        due = today.replace(hour=hh, minute=mm, second=0, microsecond=0)
        if day_word in tomorrow_words:
            due += timedelta(days=1)
        elif due.timestamp() <= now:
            due += timedelta(days=1)
        return due.timestamp(), m.span()
    return None
