"""Daily briefings + heads-up alerts (morning / evening).

Offline and free: it only reads JARVIS's own data (calendar, reminders, tasks, approvals, monitors, memory hygiene) - it never reads your mailbox
(email reads need approval, so they cannot run unattended) and never sends or changes anything.
A brief is stored, shown in Notifications, and forwarded through the existing integration hook (WhatsApp/n8n) when those are enabled.
"""
from __future__ import annotations

import json
import os
import re
import time
from datetime import datetime

from .scheduler import get_tz
from .tools import Tool

SCHEMA = """
CREATE TABLE IF NOT EXISTS briefs(id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL, day TEXT NOT NULL, kind TEXT NOT NULL,
  importance INTEGER NOT NULL DEFAULT 0, text TEXT NOT NULL, data TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS ix_briefs_day ON briefs(day, kind);
CREATE TABLE IF NOT EXISTS heads_up(key TEXT PRIMARY KEY, ts REAL NOT NULL);
"""
DEFAULTS = {"enabled": False, "morning": "08:00", "evening": "18:00", "tz": None, "push": True, "lang": "auto"}
CATCH_UP_S = 6 * 3600           # a brief later than this after its time is skipped, not delivered as if it were fresh
_HHMM = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


class BriefError(ValueError):
    pass


class Briefings:
    def __init__(self, settings, db, audit, calendar, scheduler, executor, monitor, memory, profile=None, clock=time.time):
        self.settings, self.db, self.audit = settings, db, audit
        self.calendar, self.scheduler, self.executor, self.monitor, self.memory, self.profile = calendar, scheduler, executor, monitor, memory, profile
        self.clock = clock
        self.file = settings.data_dir / "briefing.json"
        with db.lock:
            db.conn.executescript(SCHEMA)
        self._register()

    # ---------------------------------------------------------------- config
    def config(self) -> dict:
        try:
            d = json.loads(self.file.read_text(encoding="utf-8"))
            return {**DEFAULTS, **({k: v for k, v in d.items() if k in DEFAULTS} if isinstance(d, dict) else {})}
        except (OSError, ValueError):
            return dict(DEFAULTS)

    def set_config(self, **kw) -> dict:
        c = self.config()
        for k, v in kw.items():
            if v is None or k not in DEFAULTS:
                continue
            if k in ("morning", "evening") and not (isinstance(v, str) and _HHMM.match(v)):
                raise BriefError(f"{k} must be HH:MM (24h), e.g. 08:00")
            if k in ("enabled", "push") and not isinstance(v, bool):
                raise BriefError(f"{k} must be true or false")
            if k == "lang" and v not in ("auto", "ar", "en"):
                raise BriefError("lang must be auto, ar or en")
            if k == "tz":
                try:
                    get_tz(v or None)
                except Exception:
                    raise BriefError("unknown time zone")
                v = v or None
            c[k] = v
        tmp = self.file.with_suffix(".tmp")
        tmp.write_text(json.dumps(c), encoding="utf-8")
        os.replace(tmp, self.file)
        self.audit.log("user", "briefing.config", {k: c[k] for k in ("enabled", "morning", "evening", "push")})
        return c

    def _lang(self, cfg) -> str:
        if cfg["lang"] != "auto":
            return cfg["lang"]
        try:
            l = self.profile.get()["language"] if self.profile else "auto"
        except Exception:
            l = "auto"
        return l if l in ("ar", "en") else "en"

    # ---------------------------------------------------------------- gather
    def gather(self, now: float | None = None) -> dict:
        now = self.clock() if now is None else now
        cfg = self.config()
        tz = cfg["tz"]
        s, e = self.calendar.day_bounds(datetime.fromtimestamp(now, get_tz(tz)).strftime("%Y-%m-%d"), tz)
        day = self.calendar.briefing(datetime.fromtimestamp(now, get_tz(tz)).strftime("%Y-%m-%d"), tz)
        upcoming = [x for x in self.calendar.between(now, now + 2 * 3600)]
        approvals = [a for a in self.executor.list_approvals("pending")]
        missed = self.db.query("SELECT title FROM notifications WHERE kind='reminder_missed' AND ts>? ORDER BY ts DESC LIMIT 10", (now - 86400,))
        down = []
        try:
            down = [str(c.get("name") or c.get("target") or c["id"]) for c in self.monitor.list_checks() if c.get("state") == "down"]
        except Exception:
            pass
        try:
            rv = self.memory.review()
            hygiene = len(rv["duplicate_groups"]) + len(rv["stale"])
        except Exception:
            hygiene = 0
        return {"day": day["day"], "events": day["events"], "tasks_due": day["tasks_due"], "reminders": day["reminders"], "upcoming": upcoming,
                "approvals": [{"id": a["id"], "tool": a["tool"], "age_min": int((now - a["requested"]) / 60)} for a in approvals],
                "missed": [m["title"] for m in missed], "monitors_down": down, "memory_hygiene": hygiene}

    @staticmethod
    def importance(d: dict) -> int:
        """0 = nothing special, 1 = worth a look, 2 = needs you (pushed even if briefs are muted)."""
        if d["monitors_down"] or d["missed"] or any(a["age_min"] >= 15 for a in d["approvals"]):
            return 2
        if d["approvals"] or d["tasks_due"] or d["events"] or d["reminders"] or d["upcoming"]:
            return 1
        return 0

    def render(self, kind: str, d: dict, lang: str) -> str:
        ar = lang == "ar"
        T = (lambda en, a: a if ar else en)
        head = {"morning": T("Good morning. Here is your day", "صباح الخير. هذا يومك"), "evening": T("Evening summary", "ملخص المساء"),
                "now": T("Status now", "الوضع الحالي")}[kind]
        out = [f"{head} ({d['day']})"]
        if d["events"]:
            out.append(T("Calendar:", "التقويم:"))
            out += [f"  {x['start'][11:]}-{x['end'][11:]} {x['title']}" for x in d["events"][:10]]
        else:
            out.append(T("Calendar: nothing scheduled.", "التقويم: ما في شي مجدول."))
        if d["reminders"]:
            out.append(T("Reminders:", "التذكيرات:") + " " + "; ".join(f"{r['title']} ({r['at'][11:]})" for r in d["reminders"][:8]))
        if d["tasks_due"]:
            out.append(T("Tasks due/overdue:", "مهام مستحقة/متأخرة:") + " " + "; ".join(t["title"] for t in d["tasks_due"][:8]))
        if d["approvals"]:
            out.append(T(f"Waiting for your approval: {len(d['approvals'])} (open Approvals).", f"بانتظار موافقتك: {len(d['approvals'])} (افتح الموافقات)."))
        if d["missed"]:
            out.append(T("Missed reminders: ", "تذكيرات فاتتك: ") + "; ".join(d["missed"][:5]))
        if d["monitors_down"]:
            out.append(T("Monitors DOWN: ", "مراقبة متوقفة: ") + ", ".join(map(str, d["monitors_down"][:5])))
        if d["memory_hygiene"] and kind == "evening":
            out.append(T(f"Memory cleanup suggestions: {d['memory_hygiene']} (Memory > Review).", f"اقتراحات تنظيف الذاكرة: {d['memory_hygiene']} (الذاكرة ← مراجعة)."))
        if d["importance"] == 0:
            out.append(T("Nothing needs you.", "ما في شي يحتاجك."))
        return "\n".join(out)

    # ---------------------------------------------------------------- produce
    def make(self, kind: str = "now", now: float | None = None, store=True, push=False) -> dict:
        if kind not in ("morning", "evening", "now"):
            raise BriefError("kind must be morning, evening or now")
        now = self.clock() if now is None else now
        cfg = self.config()
        d = self.gather(now)
        d["importance"] = self.importance(d)
        text = self.render(kind, d, self._lang(cfg))
        out = {"kind": kind, "day": d["day"], "importance": d["importance"], "text": text, "data": d}
        if store:
            cur = self.db.execute("INSERT INTO briefs(ts,day,kind,importance,text,data) VALUES(?,?,?,?,?,?)",
                                  (now, d["day"], kind, d["importance"], text, json.dumps(d, ensure_ascii=False)))
            out["id"] = cur.lastrowid
            self.db.execute("INSERT INTO notifications(ts,kind,title,body,reminder_id,delivery) VALUES(?,?,?,?,NULL,?)",
                            (now, "brief", {"morning": "Morning brief", "evening": "Evening brief", "now": "Brief"}[kind], text, "in-app"))
            self.audit.log("system", "briefing.made", {"kind": kind, "importance": d["importance"]})
        if push and cfg["push"] and self.scheduler.hook:
            try:
                self.scheduler.hook("brief", "JARVIS brief", text[:1500])
            except Exception as ex:
                self.audit.log("system", "briefing.push_failed", {"error": type(ex).__name__}, ok=False)
        return out

    def latest(self, limit=10) -> list[dict]:
        return self.db.query("SELECT id,ts,day,kind,importance,text FROM briefs ORDER BY id DESC LIMIT ?", (max(1, min(int(limit), 50)),))

    # ---------------------------------------------------------------- schedule
    def tick(self, now: float | None = None) -> list[str]:
        """Called every few seconds by the scheduler loop. Cheap when nothing is due."""
        now = self.clock() if now is None else now
        cfg = self.config()
        made = []
        if cfg["enabled"]:
            loc = datetime.fromtimestamp(now, get_tz(cfg["tz"]))
            day = loc.strftime("%Y-%m-%d")
            for kind in ("morning", "evening"):
                hh, mm = map(int, cfg[kind].split(":"))
                due = loc.replace(hour=hh, minute=mm, second=0, microsecond=0).timestamp()
                if now < due or now - due > CATCH_UP_S:
                    continue
                if self.db.one("SELECT 1 FROM briefs WHERE day=? AND kind=?", (day, kind)):
                    continue
                self.make(kind, now, push=True)
                made.append(kind)
        made += self.heads_up(now, cfg)
        return made

    def heads_up(self, now: float, cfg: dict) -> list[str]:
        """One-time pushes for things that need you soon: an event in <=30 min, an approval waiting >=15 min. Works even if daily briefs are off."""
        if not cfg["push"]:
            return []
        sent = []
        lang = self._lang(cfg)
        ar = lang == "ar"
        items = []
        for ev in self.calendar.between(now, now + 30 * 60):
            items.append((f"event:{ev['id']}:{ev['start']}", ("Starting soon: " if not ar else "قريباً: ") + f"{ev['title']} {ev['start'][11:]}"))
        for a in self.executor.list_approvals("pending"):
            if now - a["requested"] >= 15 * 60:
                items.append((f"approval:{a['id']}", (f"Waiting for your approval: {a['tool']}" if not ar else f"بانتظار موافقتك: {a['tool']}")))
        for key, msg in items:
            if self.db.one("SELECT 1 FROM heads_up WHERE key=?", (key,)):
                continue
            self.db.execute("INSERT OR IGNORE INTO heads_up(key,ts) VALUES(?,?)", (key, now))
            self.db.execute("INSERT INTO notifications(ts,kind,title,body,reminder_id,delivery) VALUES(?,?,?,?,NULL,?)", (now, "headsup", "Heads-up", msg, "in-app"))
            if self.scheduler.hook:
                try:
                    self.scheduler.hook("headsup", "Heads-up", msg)
                except Exception as ex:
                    self.audit.log("system", "briefing.push_failed", {"error": type(ex).__name__}, ok=False)
            sent.append(key)
        self.db.execute("DELETE FROM heads_up WHERE ts<?", (now - 30 * 86400,))
        return sent

    # ---------------------------------------------------------------- tool
    def _register(self):
        self.executor.register(Tool("briefing_now", "Summarize today (calendar, reminders, tasks, approvals, alerts). Read-only; does not read email.", 1, {}, 
                                    lambda a: {"text": self.make("now", store=False)["text"]}))
