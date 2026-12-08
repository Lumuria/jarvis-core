"""Calendar and productivity (Slice 22): a local, private calendar that works offline and ties into reminders and tasks.

Scope, stated honestly: events live in JARVIS's own database (portable: no cloud account needed). Google/Outlook calendar sync is NOT
implemented; ICS import/export is the bridge. Features: events with time zone, recurrence (daily/weekly/monthly/every:N), conflict
detection, free-slot search, optional reminder before an event (uses the existing reminder scheduler, so it really fires), agenda and
daily briefing (events + tasks due + reminders). Imported ICS text is untrusted: control characters stripped, lengths capped, no
instruction in an event title can run anything. Creating/changing events needs approval (L2) when done by tools or agents."""
from __future__ import annotations

import time
import uuid
from datetime import datetime, timedelta

from .mail import INVISIBLE, sanitize_external
from .scheduler import get_tz, next_due, validate_recurrence
from .tools import Risk, Tool, ToolError

MAX_RANGE_DAYS = 400
MAX_OCC = 500
MAX_DURATION_H = 24 * 14
ICS_MAX = 500_000


class CalendarError(ToolError):
    pass


def parse_dt(value, tz_name=None) -> float:
    """ISO 8601 ('2026-12-08T10:00', '2026-12-08 10:00', optional offset/Z) or epoch number -> epoch seconds. Naive = in tz_name (or local)."""
    if isinstance(value, (int, float)):
        return float(value)
    v = str(value or "").strip()
    if not v:
        raise CalendarError("a date/time is required")
    try:
        d = datetime.fromisoformat(v.replace("Z", "+00:00"))
    except ValueError:
        raise CalendarError(f"cannot read the date/time '{v[:40]}' (use e.g. 2026-12-08T10:00)") from None
    if d.tzinfo is None:
        d = d.replace(tzinfo=get_tz(tz_name))
    return d.timestamp()


def fmt(ts: float, tz_name=None) -> str:
    return datetime.fromtimestamp(ts, get_tz(tz_name)).strftime("%Y-%m-%d %H:%M")


def clean(text: str, limit: int) -> str:
    return sanitize_external(text or "", limit)["text"].replace("\r", " ").replace("\n", " ").strip()


def occurrences(ev: dict, start: float, end: float, limit=MAX_OCC) -> list[dict]:
    """Expand one event (with recurrence) into the occurrences overlapping [start, end)."""
    dur = ev["end_ts"] - ev["start_ts"]
    out, s = [], ev["start_ts"]
    rec = ev.get("recurrence") or "none"
    guard = 0
    skip = {int(x) for x in (ev.get("exdates") or "").split(",") if x.strip().lstrip("-").isdigit()}
    while s < end and len(out) < limit and guard < 5000:
        guard += 1
        if s + dur > start and int(s) not in skip:
            out.append({**ev, "occ_start": s, "occ_end": s + dur})
        if rec == "none":
            break
        nxt = next_due(s, rec, ev.get("tz"), s)
        if not nxt or nxt <= s:
            break
        s = nxt
    return out


def free_slots(busy: list[tuple[float, float]], win_start: float, win_end: float, minutes: int, step_min=15) -> list[tuple[float, float]]:
    """Gaps >= minutes between busy intervals inside [win_start, win_end]."""
    need = minutes * 60
    cur, out = win_start, []
    for s, e in sorted(busy):
        if e <= cur:
            continue
        if s - cur >= need:
            out.append((cur, s))
        cur = max(cur, e)
    if win_end - cur >= need:
        out.append((cur, win_end))
    return out


# ------------------------------------------------------------------ ICS
def to_ics(events: list[dict]) -> str:
    def esc(t): return (t or "").replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")
    def utc(ts): return datetime.fromtimestamp(ts, get_tz('UTC')).strftime("%Y%m%dT%H%M%SZ")
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//JARVIS//Calendar//EN", "CALSCALE:GREGORIAN"]
    for e in events:
        lines += ["BEGIN:VEVENT", f"UID:{e.get('uid') or uuid.uuid4().hex}", f"DTSTAMP:{utc(time.time())}", f"DTSTART:{utc(e['start_ts'])}", f"DTEND:{utc(e['end_ts'])}", f"SUMMARY:{esc(e['title'])}"]
        if e.get("location"):
            lines.append(f"LOCATION:{esc(e['location'])}")
        if e.get("notes"):
            lines.append(f"DESCRIPTION:{esc(e['notes'])}")
        rr = {"daily": "FREQ=DAILY", "weekly": "FREQ=WEEKLY", "monthly": "FREQ=MONTHLY"}.get(e.get("recurrence"))
        if rr:
            lines.append("RRULE:" + rr)
        for x in [t for t in (e.get("exdates") or "").split(",") if t.strip().lstrip("-").isdigit()]:
            lines.append("EXDATE:" + utc(int(x)))
        lines.append("END:VEVENT")
    lines.append("END:VCALENDAR")
    return "\r\n".join(lines) + "\r\n"


def parse_ics(text: str) -> list[dict]:
    if len(text) > ICS_MAX:
        raise CalendarError("the calendar file is too large")
    raw = text.replace("\r\n ", "").replace("\r\n\t", "").replace("\n ", "").replace("\n\t", "").splitlines()      # unfold
    evs, cur = [], None
    for ln in raw:
        ln = ln.strip()
        if ln == "BEGIN:VEVENT":
            cur = {}
        elif ln == "END:VEVENT" and cur is not None:
            evs.append(cur); cur = None
        elif cur is not None and ":" in ln:
            k, v = ln.split(":", 1)
            name, _, params = k.partition(";")
            if name.upper() == "EXDATE":
                cur.setdefault("_EXDATE", []).append((v, params))
            cur[name.upper()] = (v, params)
        if len(evs) > 1000:
            raise CalendarError("too many events in the file (max 1000)")
    out = []
    for c in evs:
        def val(n): return c.get(n, ("", ""))[0]
        def unesc(t): return t.replace("\\n", " ").replace("\\,", ",").replace("\\;", ";").replace("\\\\", "\\")
        def conv(v, params):
            v = v.strip()
            tzid = next((p.split("=", 1)[1] for p in params.split(";") if p.upper().startswith("TZID=")), None)
            if "T" in v:
                d = datetime.strptime(v.rstrip("Z")[:15], "%Y%m%dT%H%M%S")
                if v.endswith("Z"):
                    zone = get_tz("UTC")
                else:
                    try:
                        zone = get_tz(tzid) if tzid else get_tz(None)       # unknown TZID -> local zone (documented)
                    except Exception:
                        zone = get_tz(None)
                return d.replace(tzinfo=zone).timestamp()
            return datetime.strptime(v[:8], "%Y%m%d").replace(tzinfo=get_tz(None)).timestamp()

        def ts(n):
            v, params = c.get(n, ("", ""))
            if not v:
                return None
            v = v.strip()
            try:
                if "T" in v:
                    return conv(v, params)
                d = datetime.strptime(v[:8], "%Y%m%d")                   # all-day
                return d.replace(tzinfo=get_tz(None)).timestamp()
            except ValueError:
                return None
        s, e = ts("DTSTART"), ts("DTEND")
        if s is None:
            continue
        if e is None or e <= s:
            e = s + 3600
        rr = val("RRULE").upper()
        rec = "daily" if "FREQ=DAILY" in rr else "weekly" if "FREQ=WEEKLY" in rr else "monthly" if "FREQ=MONTHLY" in rr else "none"
        ex = []
        for v, params in c.get("_EXDATE", []):
            for part in v.split(","):
                try:
                    ex.append(str(int(conv(part, params))))
                except ValueError:
                    pass
        out.append({"exdates": ",".join(ex[:200]), "title": clean(unesc(val("SUMMARY")) or "(no title)", 200), "start_ts": s, "end_ts": e, "location": clean(unesc(val("LOCATION")), 200),
                    "notes": clean(unesc(val("DESCRIPTION")), 1000), "recurrence": rec, "uid": clean(val("UID"), 120)})
    return out


# ------------------------------------------------------------------ manager
class Calendar:
    def __init__(self, db, audit, scheduler, executor=None, clock=time.time):
        self.db, self.audit, self.scheduler, self.executor, self.clock = db, audit, scheduler, executor, clock
        if executor:
            self._register()

    def _ev(self, eid):
        return self.db.one("SELECT * FROM events WHERE id=?", (eid,))

    def add(self, title, start, end=None, tz=None, location="", notes="", recurrence="none", reminder_min=0, actor="user", uid=None) -> dict:
        title = clean(title, 200)
        if not title:
            raise CalendarError("an event needs a title")
        get_tz(tz)
        s = parse_dt(start, tz)
        e = parse_dt(end, tz) if end not in (None, "") else s + 3600
        if e <= s:
            raise CalendarError("the end must be after the start")
        if e - s > MAX_DURATION_H * 3600:
            raise CalendarError("an event can last at most 14 days")
        rec = validate_recurrence(recurrence)
        rm = int(reminder_min or 0)
        if not 0 <= rm <= 10080:
            raise CalendarError("reminder must be 0-10080 minutes before")
        now = self.clock()
        cur = self.db.execute("INSERT INTO events(title,start_ts,end_ts,tz,location,notes,recurrence,reminder_min,status,uid,created,updated) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                              (title, s, e, tz, clean(location, 200), clean(notes, 1000), rec, rm, "active", uid or uuid.uuid4().hex + '@jarvis', now, now))
        eid = cur.lastrowid
        self._sync_reminder(eid)
        self.audit.log(actor, "calendar.add", {"id": eid, "start": s, "recurrence": rec})
        return self.get(eid)

    def _sync_reminder(self, eid):
        ev = self._ev(eid)
        if ev["reminder_id"]:
            self.scheduler.delete(ev["reminder_id"])
            self.db.execute("UPDATE events SET reminder_id=NULL WHERE id=?", (eid,))
        if ev["status"] != "active" or not ev["reminder_min"]:
            return
        now = self.clock()
        first = ev["start_ts"]
        if first <= now and ev["recurrence"] != "none":
            first = next_due(first, ev["recurrence"], ev["tz"], now) or first
        due = first - ev["reminder_min"] * 60
        if due <= now:
            return
        r = self.scheduler.add(f"Event in {ev['reminder_min']} min: {ev['title']}", due, "none", ev["tz"])
        self.db.execute("UPDATE events SET reminder_id=? WHERE id=?", (r["id"], eid))

    def get(self, eid):
        ev = self._ev(eid)
        return {**ev, "start": fmt(ev["start_ts"], ev["tz"]), "end": fmt(ev["end_ts"], ev["tz"])} if ev else None

    def update(self, eid, actor="user", **f) -> dict | None:
        ev = self._ev(eid)
        if not ev:
            return None
        tz = f.get("tz", ev["tz"])
        get_tz(tz)
        s = parse_dt(f["start"], tz) if f.get("start") not in (None, "") else ev["start_ts"]
        e = parse_dt(f["end"], tz) if f.get("end") not in (None, "") else (s + (ev["end_ts"] - ev["start_ts"]) if f.get("start") else ev["end_ts"])
        if e <= s:
            raise CalendarError("the end must be after the start")
        rec = validate_recurrence(f["recurrence"]) if f.get("recurrence") is not None else ev["recurrence"]
        rm = int(f["reminder_min"]) if f.get("reminder_min") is not None else ev["reminder_min"]
        if not 0 <= rm <= 10080:
            raise CalendarError("reminder must be 0-10080 minutes before")
        self.db.execute("UPDATE events SET title=?,start_ts=?,end_ts=?,tz=?,location=?,notes=?,recurrence=?,reminder_min=?,updated=? WHERE id=?",
                        (clean(f["title"], 200) if f.get("title") else ev["title"], s, e, tz, clean(f["location"], 200) if f.get("location") is not None else ev["location"],
                         clean(f["notes"], 1000) if f.get("notes") is not None else ev["notes"], rec, rm, self.clock(), eid))
        self._sync_reminder(eid)
        self.audit.log(actor, "calendar.update", {"id": eid})
        return self.get(eid)

    def skip_occurrence(self, eid, when, actor="user") -> dict | None:
        """Cancel ONE occurrence of a recurring event (EXDATE); the series stays."""
        ev = self._ev(eid)
        if not ev:
            return None
        if ev["recurrence"] == "none":
            raise CalendarError("this event does not repeat; cancel it instead")
        t = int(parse_dt(when, ev["tz"]))
        if not occurrences(ev, t - 1, t + 1):
            raise CalendarError("the event has no occurrence at that time")
        ex = [x for x in (ev["exdates"] or "").split(",") if x] + [str(t)]
        self.db.execute("UPDATE events SET exdates=?,updated=? WHERE id=?", (",".join(dict.fromkeys(ex)), self.clock(), eid))
        self.audit.log(actor, "calendar.skip", {"id": eid, "at": t})
        return self.get(eid)

    def cancel(self, eid, actor="user") -> dict | None:
        ev = self._ev(eid)
        if not ev:
            return None
        self.db.execute("UPDATE events SET status='cancelled',updated=? WHERE id=?", (self.clock(), eid))
        self._sync_reminder(eid)
        self.audit.log(actor, "calendar.cancel", {"id": eid})
        return self.get(eid)

    def delete(self, eid, actor="user") -> bool:
        ev = self._ev(eid)
        if not ev:
            return False
        if ev["reminder_id"]:
            self.scheduler.delete(ev["reminder_id"])
        self.db.execute("DELETE FROM events WHERE id=?", (eid,))
        self.audit.log(actor, "calendar.delete", {"id": eid})
        return True

    def between(self, start: float, end: float, include_cancelled=False) -> list[dict]:
        if end <= start or end - start > MAX_RANGE_DAYS * 86400:
            raise CalendarError(f"the range must be positive and at most {MAX_RANGE_DAYS} days")
        rows = self.db.query("SELECT * FROM events WHERE (? OR status='active') AND start_ts < ? AND (recurrence != 'none' OR end_ts > ?)", (1 if include_cancelled else 0, end, start))
        occ = []
        for r in rows:
            occ += occurrences(r, start, end)
        occ.sort(key=lambda o: o["occ_start"])
        return [{"id": o["id"], "title": o["title"], "start": fmt(o["occ_start"], o["tz"]), "end": fmt(o["occ_end"], o["tz"]), "start_ts": o["occ_start"], "end_ts": o["occ_end"],
                 "location": o["location"], "recurrence": o["recurrence"], "status": o["status"]} for o in occ][:MAX_OCC]

    def conflicts(self, start: float, end: float, exclude_id=None) -> list[dict]:
        return [o for o in self.between(start, end) if o["id"] != exclude_id]

    def day_bounds(self, day: str | None, tz=None):
        d = datetime.fromisoformat(day) if day else datetime.fromtimestamp(self.clock(), get_tz(tz))
        s = datetime(d.year, d.month, d.day, tzinfo=get_tz(tz))
        return s.timestamp(), (s + timedelta(days=1)).timestamp()

    def free(self, day=None, minutes=30, work_start="09:00", work_end="17:00", tz=None) -> list[dict]:
        if not 5 <= int(minutes) <= 480:
            raise CalendarError("duration must be 5-480 minutes")
        d0, _ = self.day_bounds(day, tz)
        base = datetime.fromtimestamp(d0, get_tz(tz))
        def at(hm):
            try:
                h, m = hm.split(":"); return base.replace(hour=int(h), minute=int(m)).timestamp()
            except (ValueError, AttributeError):
                raise CalendarError("working hours must look like 09:00") from None
        ws, we = at(work_start), at(work_end)
        if we <= ws:
            raise CalendarError("working hours end before they start")
        busy = [(o["start_ts"], o["end_ts"]) for o in self.between(ws, we)]
        return [{"start": fmt(a, tz), "end": fmt(b, tz), "minutes": int((b - a) // 60)} for a, b in free_slots(busy, ws, we, int(minutes))]

    def briefing(self, day=None, tz=None) -> dict:
        s, e = self.day_bounds(day, tz)
        ev = self.between(s, e)
        dd = datetime.fromtimestamp(s, get_tz(tz)).strftime("%Y-%m-%d")
        tasks = self.db.query("SELECT id,project,title,priority,due FROM tasks WHERE status!='done' AND due IS NOT NULL AND due<=? ORDER BY priority,due LIMIT 20", (dd,))
        rem = [r for r in self.scheduler.list() if s <= r["due_ts"] < e]
        lines = [f"{x['start'][11:]}-{x['end'][11:]} {x['title']}" + (f" @ {x['location']}" if x["location"] else "") for x in ev]
        return {"day": dd, "events": ev, "tasks_due": tasks, "reminders": [{"id": r["id"], "title": r["title"], "at": fmt(r["due_ts"], r.get("tz"))} for r in rem],
                "summary": (f"{len(ev)} event(s), {len(tasks)} task(s) due or overdue, {len(rem)} reminder(s)." + ("\n" + "\n".join(lines) if lines else ""))}

    def export_ics(self) -> str:
        return to_ics(self.db.query("SELECT * FROM events WHERE status='active' ORDER BY start_ts"))

    def import_ics(self, text: str, actor="user") -> dict:
        evs = parse_ics(text)
        have = {r["uid"] for r in self.db.query("SELECT uid FROM events WHERE uid IS NOT NULL")}
        added = skipped = 0
        for e in evs:
            if e["uid"] and e["uid"] in have:
                skipped += 1; continue
            ev = self.add(e["title"], e["start_ts"], e["end_ts"], None, e["location"], e["notes"], e["recurrence"], 0, actor, e["uid"] or None)
            if e.get("exdates"):
                self.db.execute("UPDATE events SET exdates=? WHERE id=?", (e["exdates"], ev["id"]))
            added += 1
        self.audit.log(actor, "calendar.import", {"added": added, "skipped": skipped})
        return {"added": added, "skipped_duplicates": skipped}

    # ---- tools
    def _register(self):
        S = lambda req=True: {"type": "string", "required": req}
        I = lambda req=True: {"type": "integer", "required": req}
        r = self.executor.register
        r(Tool("calendar_agenda", "List events between two date-times (default: today).", 1, {"from": S(False), "to": S(False)}, self._t_agenda))
        r(Tool("calendar_briefing", "Daily briefing: events, tasks due and reminders for a day (default: today).", 1, {"day": S(False)}, lambda a: self.briefing(a.get("day"))))
        r(Tool("calendar_free", "Find free slots on a day within working hours.", 1, {"day": S(False), "minutes": I(False)}, lambda a: {"slots": self.free(a.get("day"), a.get("minutes") or 30)}))
        r(Tool("calendar_add", "Add an event (conflicts are shown on the approval card).", 2, {"title": S(), "start": S(), "end": S(False), "location": S(False), "recurrence": S(False), "reminder_min": I(False)},
               self._t_add, risk=self._risk_add))
        r(Tool("calendar_update", "Change an event.", 2, {"id": I(), "title": S(False), "start": S(False), "end": S(False), "location": S(False)}, self._t_update,
               risk=lambda a: Risk(2, "calendar.write", "calendar", f"changes event {a.get('id')}")))
        r(Tool("calendar_cancel", "Cancel an event (kept in the list as cancelled).", 2, {"id": I()}, lambda a: self._need(self.cancel(a["id"], "tool")),
               risk=lambda a: Risk(2, "calendar.write", "calendar", f"cancels event {a.get('id')}")))
        r(Tool("calendar_import_ics", "Import events from an .ics file inside the sandbox.", 2, {"path": S()}, self._t_import,
               risk=lambda a: Risk(2, "calendar.write", "calendar", f"imports events from {str(a.get('path'))[:80]}")))

    @staticmethod
    def _need(x):
        if not x:
            raise CalendarError("no such event")
        return x

    def _t_agenda(self, a):
        if a.get("from") or a.get("to"):
            s = parse_dt(a.get("from") or self.clock()); e = parse_dt(a["to"]) if a.get("to") else s + 86400
        else:
            s, e = self.day_bounds(None)
        return {"events": self.between(s, e)}

    def _risk_add(self, a):
        try:
            s = parse_dt(a.get("start")); e = parse_dt(a["end"]) if a.get("end") else s + 3600
            if e <= s:
                return Risk(0, deny="the end must be after the start")
            clash = self.conflicts(s, e)
        except ToolError as ex:
            return Risk(0, deny=str(ex))
        warn = f" CONFLICT with: {', '.join(c['title'] for c in clash[:3])}." if clash else ""
        return Risk(2, "calendar.write", "calendar", f"adds '{clean(a.get('title', ''), 80)}' on {fmt(s)}-{fmt(e)[11:]}.{warn}")

    def _t_add(self, a):
        ev = self.add(a["title"], a["start"], a.get("end"), None, a.get("location", ""), "", a.get("recurrence") or "none", a.get("reminder_min") or 0, "tool")
        clash = [c["title"] for c in self.conflicts(ev["start_ts"], ev["end_ts"], ev["id"])]
        return {"event": {k: ev[k] for k in ("id", "title", "start", "end", "recurrence", "reminder_min")}, "conflicts": clash, "verified": bool(self._ev(ev["id"]))}

    def _t_update(self, a):
        ev = self.update(a["id"], "tool", **{k: a[k] for k in ("title", "start", "end", "location") if a.get(k)})
        return {"event": self._need(ev) and {k: ev[k] for k in ("id", "title", "start", "end")}, "verified": True}

    def _t_import(self, a):
        p = self.executor.sandbox.resolve(a["path"])
        if not p.is_file() or p.stat().st_size > ICS_MAX:
            raise CalendarError("not a readable .ics file (max 500 KB)")
        return self.import_ics(p.read_text(encoding="utf-8", errors="replace"), "tool")
