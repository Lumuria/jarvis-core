"""Local assistant: deterministic, rule-based, English + Arabic. NOT an AI model.
Runs with no API key and no internet. It only does things it can really do (memory, tasks, clock, calculator,
host health, sandbox file listing) and says so plainly when it cannot understand or cannot do something."""
from __future__ import annotations
import datetime
import re
import time

from .scheduler import parse_when
from .memory import MemoryRefused
from .monitoring import system_snapshot

_AR = re.compile(r"[؀-ۿ]")
_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩٫", "0123456789.")
_HAMZA = str.maketrans("أإآىة", "اااهي"[:3] + "يه")
_WD_AR = ["الاثنين", "الثلاثاء", "الأربعاء", "الخميس", "الجمعة", "السبت", "الأحد"]
_MON_AR = ["كانون الثاني", "شباط", "آذار", "نيسان", "أيار", "حزيران", "تموز", "آب", "أيلول", "تشرين الأول", "تشرين الثاني", "كانون الأول"]


def is_ar(t: str) -> bool:
    return bool(_AR.search(t))


def _gb(n):
    return f"{n / 1073741824:.1f} GB"


class LocalAssistant:
    def __init__(self, db, memory, executor, audit, settings):
        self.db, self.memory, self.executor, self.audit, self.settings = db, memory, executor, audit, settings

    # ------------------------------------------------------------------ entry
    def handle(self, msg: str, actions_only: bool = False) -> dict | None:
        """Return {"reply", "intent"} or None if no rule matched. actions_only=True skips chit-chat/calc/time
        (used when a real AI is connected so the AI handles those)."""
        raw = msg.strip()
        ar = is_ar(raw)
        low = raw.lower().translate(_DIGITS).translate(_HAMZA)
        low = re.sub(r"\s+", " ", low).strip(" .!؟?")
        T = (lambda en, a: a if ar else en)
        order = [self._remember, self._remind, self._docs, self._recall, self._tasks, self._projects, self._system, self._files, self._ops]
        if not actions_only:
            order = [self._help, self._greet, self._who, self._time, self._calc] + order
        for fn in order:
            r = fn(raw, low, T)
            if r:
                self.audit.log("user", "local.intent", {"intent": fn.__name__.lstrip("_"), "chars": len(raw)})
                return {"reply": r, "intent": fn.__name__.lstrip("_")}
        return None

    def fallback(self, msg: str) -> str:
        if is_ar(msg):
            return ("أنا بالوضع المحلي (بدون نموذج ذكاء اصطناعي)، فبفهم أوامر محددة بس، وما فهمت طلبك.\n"
                    "جرّب: «كم الساعة»، «تذكر أن ...»، «شو بتعرف عن ...»، «أضف مهمة ...»، «افحص النظام»، «احسب 15% من 200».\n"
                    "للمحادثة المفتوحة وصّل ذكاء اصطناعي مجاني من الإعدادات ← مزودو الذكاء الاصطناعي (Ollama يشتغل على جهازك، وGroq وOpenRouter فيهم باقة مجانية).")
        return ("I'm in local mode (no AI model connected), so I only understand specific commands, and I didn't understand that.\n"
                "Try: \"what time is it\", \"remember that ...\", \"what do you know about ...\", \"add task ...\", \"check the system\", \"calculate 15% of 200\".\n"
                "For open conversation connect a free AI under Settings > AI Providers (Ollama runs on this PC; Groq and OpenRouter have free tiers).")

    # ------------------------------------------------------------------ chit-chat
    def _help(self, raw, low, T):
        if re.search(r"^(help|what can you do|what do you do|commands|capabilities)\b", low) or re.search(r"(شو بتقدر|ماذا تستطيع|ماذا تفعل|شو بتعمل|مساعده|ساعدني)", low):
            return T(
                "I'm the local assistant (rule-based, not AI). I can:\n"
                "- tell the time and date\n- calculate (\"calculate 15% of 200\")\n- remember things (\"remember that the client prefers email\") and recall them (\"what do you know about the client\")\n"
                "- manage projects and tasks (\"add task call supplier to Sales\", \"list tasks\", \"done 3\")\n- check this PC (\"check the system\")\n- list your sandbox files (\"list files\")\n"
                "- set timed reminders (\"remind me in 10 minutes to stretch\", \"remind me tomorrow at 9:00 to call Sam\")\n- calendar and more: \"agenda\", \"free time\", \"add event Dentist on 2026-12-20 10:30\", \"review memory\", \"forget <topic>\", \"find file <name>\", \"email status\", \"list windows\" (anything that changes something waits for your approval)\nFor open conversation, connect an AI under Settings > AI Providers.",
                "أنا المساعد المحلي (يعتمد على قواعد، مو ذكاء اصطناعي). بقدر:\n"
                "- أقولك الوقت والتاريخ\n- أحسب («احسب 15% من 200»)\n- أحفظ معلومات («تذكر أن العميل بفضّل الإيميل») وأرجع أجيبها («شو بتعرف عن العميل»)\n"
                "- أدير المشاريع والمهام («أضف مهمة اتصال بالمورد»، «المهام»، «خلصت 3»)\n- أفحص جهازك («افحص النظام»)\n- أعرض ملفات مجلد العمل («اعرض الملفات»)\n"
                "- أضبط تذكيرات بوقت («ذكرني بعد 10 دقائق ب...»، «ذكرني بكرة الساعة 9 ب...»)\n- التقويم وغيره: «جدولي اليوم»، «وقت فاضي»، «انسى <موضوع>»، «حالة الايميل»، «اعرض النوافذ» (أي شي بيغيّر شي ينتظر موافقتك)\nللمحادثة المفتوحة وصّل ذكاء اصطناعي من الإعدادات.")

    def _greet(self, raw, low, T):
        if re.match(r"^(hi|hello|hey|yo|good (morning|afternoon|evening)|jarvis|hello jarvis|hi jarvis|hey jarvis)\b", low) or \
           re.match(r"^(مرحبا|اهلا|اهلين|هلا|سلام|السلام عليكم|صباح الخير|مساء الخير|هاي|جارفس)", low):
            h = datetime.datetime.now().hour
            en = "Good morning" if h < 12 else "Good afternoon" if h < 18 else "Good evening"
            ar = "صباح الخير" if h < 12 else "مساء الخير"
            return T(f"{en}. J.A.R.V.I.S. is online and at your service. I'm running in local mode, so ask me for the time, a calculation, a note, a task or a system check.",
                     f"{ar}. جارفس جاهز لخدمتك. أنا بالوضع المحلي، فاسألني عن الوقت، حساب، ملاحظة، مهمة أو فحص للنظام.")

    def _who(self, raw, low, T):
        if re.match(r"^(who|what) are you\b", low) or re.match(r"^(مين|من|شو) (انت|أنت)", low):
            return T("I'm J.A.R.V.I.S. running on your PC. Right now I'm the local rule-based assistant: fast, private and free, but not an AI model, so I handle specific commands only.",
                     "أنا جارفس شغال على جهازك. هلق أنا المساعد المحلي المعتمد على قواعد: سريع وخاص ومجاني، بس مو نموذج ذكاء اصطناعي، فبفهم أوامر محددة بس.")

    def _time(self, raw, low, T):
        now = datetime.datetime.now()
        if re.search(r"\b(what time|current time|time now|time is it)\b|^time$", low) or re.search(r"(كم الساعه|الساعه كم|شو الوقت|كم الوقت|الوقت الان)", low):
            return T(f"It's {now:%H:%M} (this computer's clock).", f"الساعة {now:%H:%M} (حسب ساعة الجهاز).")
        if re.search(r"\b(what('?s| is)? (the )?date|today'?s date|what day)\b|^(date|today)$", low) or re.search(r"(التاريخ|شو اليوم|اي يوم|ايش اليوم)", low):
            return T(f"Today is {now:%A, %d %B %Y}.", f"اليوم {_WD_AR[now.weekday()]} {now.day} {_MON_AR[now.month - 1]} {now.year}.")

    def _calc(self, raw, low, T):
        m = re.match(r"^(?:calculate|calc|compute|what is|what's|whats|solve|احسب|كم يساوي|كم)\s+(.+)$", low)
        expr = m.group(1) if m else (low if re.fullmatch(r"[\d\s.+\-*/()^%x×÷]+", low) and re.search(r"\d\s*[+\-*/^x×÷]\s*\d", low) else None)
        if not expr:
            return None
        pm = re.fullmatch(r"([\d.]+)\s*%\s*(?:of|من)\s*([\d.]+)", expr.strip())
        if pm:
            expr = f"({pm.group(1)}*{pm.group(2)})/100"
        expr = expr.replace("×", "*").replace("÷", "/").replace("^", "**")
        expr = re.sub(r"(?<=\d)\s*x\s*(?=\d)", "*", expr)
        if not re.fullmatch(r"[\d\s.+\-*/()%]+", expr):
            return None
        r = self.executor.execute("calc", {"expression": expr.replace("%", "/100")}, source="local")
        if r["status"] != "completed":
            return T("I couldn't evaluate that expression.", "ما قدرت أحسب هالتعبير.")
        val = r["result"]
        try:
            f = float(val)
            val = str(int(f)) if f == int(f) else f"{f:.6g}"
        except ValueError:
            pass
        return T(f"{val}", f"{val}")

    # ------------------------------------------------------------------ memory
    def _remember(self, raw, low, T):
        m = re.match(r"^(?:please )?(?:remember|note|save|store|memorize)(?: that| this)?[:,]?\s+(.+)$", raw, re.I | re.S) or \
            re.match(r"^(?:تذكر|احفظ|سجل|دون|خزن)\s*(?:أن|ان|إن)?[:،]?\s*(.+)$", raw, re.S)
        if not m:
            return None
        text = m.group(1).strip()
        try:
            r = self.memory.add(text, "general", actor="local")
        except MemoryRefused as e:
            return T(f"I didn't store that: {e}.", f"ما خزّنتها: {e}.")
        if r["duplicate"]:
            return T(f"I already have that (memory #{r['id']}).", f"هاي المعلومة محفوظة أصلاً (ذاكرة رقم {r['id']}).")
        return T(f"Noted and stored as memory #{r['id']}.", f"تمام، حفظتها بالذاكرة رقم {r['id']}.")

    def _remind(self, raw, low, T):
        m = re.match(r"^remind me (?:to |about |that )?(.+)$", raw, re.I | re.S) or re.match(r"^(?:ذكرني|ذكّرني)\s+(.+)$", raw, re.S)
        if not m:
            return None
        body = m.group(1).strip()
        sch = getattr(self, "scheduler", None)
        if sch is not None:
            nb = body.lower().translate(_DIGITS).translate(_HAMZA)
            w = parse_when(nb, time.time()) if len(nb) == len(body) else parse_when(body.lower().translate(_DIGITS), time.time())
            if w:
                due, (a, b) = w
                title = re.sub(r"^(?:to|about|that|ب|أن|ان)\s+", "", (body[:a] + " " + body[b:]).strip(" ,.-"), flags=re.I).strip(" ,.-") or body
                try:
                    r = sch.add(title, due)
                except (ValueError, MemoryRefused) as e:
                    return T(f"I couldn't set that reminder: {e}.", f"ما قدرت أضبط التذكير: {e}.")
                when = time.strftime("%a %d %b %H:%M", time.localtime(due))
                return T(f"Reminder #{r['id']} set for {when}: \"{title}\". I'll alert you in the dashboard (and a Windows notification) while JARVIS is running; if it's closed at that time you'll see it marked missed next time it starts.",
                         f"ضبطت التذكير رقم {r['id']} على {when}: «{title}». رح أنبهك بالواجهة (وإشعار ويندوز) طالما JARVIS شغال؛ إذا كان مسكّر بذاك الوقت بتشوفه «فائت» أول ما يشتغل.")
        try:
            r = self.memory.add("Reminder: " + body, "tasks_reminders", actor="local")
        except MemoryRefused as e:
            return T(f"I didn't store that: {e}.", f"ما خزّنتها: {e}.")
        return T(f"I saved that as a reminder note (memory #{r['id']}) but I couldn't find a time in it, so nothing will alert you. Say e.g. \"remind me in 10 minutes to ...\" or \"remind me tomorrow at 9:00 to ...\".",
                 f"حفظتها كملاحظة (رقم {r['id']}) بس ما لقيت وقت فيها فما رح أنبهك. قول مثلاً «ذكرني بعد 10 دقائق ب...» أو «ذكرني بكرة الساعة 9 ب...».")

    def _docs(self, raw, low, T):
        m = re.match(r"^(?:search|look)\s+(?:in\s+)?(?:my\s+)?(?:documents?|files?|docs)\s*(?:for|about)?\s*(.*)$", low) or \
            re.match(r"^(?:دور|ابحث)\s*(?:في|ب)\s*(?:المستندات|الملفات|الوثائق)\s*(?:عن)?\s*(.*)$", low)
        if not m or not m.group(1).strip():
            return None
        hits = self.memory.docs.search(m.group(1).strip(" ?؟"), 3)
        if not hits:
            return T("I found nothing about that in your documents.", "ما لقيت شي عن هالموضوع بمستنداتك.")
        lines = "\n".join(f"- {h['text'][:220].strip()} ({h['document']})" for h in hits)
        return T(f"From your documents:\n{lines}", f"من مستنداتك:\n{lines}")

    def _recall(self, raw, low, T):
        m = re.match(r"^(?:what do you (?:remember|know)(?: about)?|what did i (?:tell|say)(?: you)?(?: about)?|search (?:my )?memory(?: for)?|recall|do you remember)\s*(.*)$", low) or \
            re.match(r"^(?:شو|ماذا|ايش)\s*(?:بتعرف|تعرف|بتتذكر|تتذكر|حفظت)\s*(?:عن)?\s*(.*)$", low) or \
            re.match(r"^(?:ابحث في الذاكره|دور في الذاكره)\s*(?:عن)?\s*(.*)$", low)
        if not m:
            return None
        q = m.group(1).strip(" ?؟")
        q = re.sub(r"^(?:the|my|about)\s+", "", q)
        hits = self.memory.hybrid(q, 5)
        if not hits:
            return T("I have nothing stored about that." if q else "My memory is empty.", "ما عندي شي محفوظ عن هالموضوع." if q else "الذاكرة فاضية.")
        lines = "\n".join(f"- {h['content'][:200]} (#{h['id']})" for h in hits)
        return T(f"Here is what I have:\n{lines}", f"هاد اللي عندي:\n{lines}")

    # ------------------------------------------------------------------ projects & tasks
    def _ensure_project(self, name: str):
        if not self.db.one("SELECT 1 FROM projects WHERE name=?", (name,)):
            self.db.execute("INSERT INTO projects(name,description,created) VALUES(?,?,?)", (name, "", time.time()))
            self.audit.log("local", "project.create", {"name": name})

    def _tasks(self, raw, low, T):
        m = re.match(r"^(?:add|create|new)\s+(?:a\s+)?task[:\s]+(.+?)(?:\s+(?:to|in|for)\s+(?:project\s+)?(.+))?$", raw.strip(" .!"), re.I | re.S) or \
            re.match(r"^(?:اضف|أضف|سجل|انشئ|أنشئ)\s*(?:مهمه|مهمة)\s*[:،]?\s*(.+?)(?:\s+(?:الى|إلى|في|ب)\s+(?:مشروع\s+)?(.+))?$", raw.strip(" .!"), re.S)
        if m:
            title, proj = m.group(1).strip(), (m.group(2) or "General").strip()
            self._ensure_project(proj)
            now = time.time()
            cur = self.db.execute("INSERT INTO tasks(project,title,created,updated) VALUES(?,?,?,?)", (proj, title, now, now))
            self.audit.log("local", "task.create", {"id": cur.lastrowid, "project": proj})
            return T(f"Task #{cur.lastrowid} added to {proj}: {title}", f"أضفت المهمة رقم {cur.lastrowid} إلى {proj}: {title}")
        d = re.match(r"^(?:done|complete|completed|finish|finished|mark)\s+(?:task\s+)?#?(\d+)(?:\s+(?:as\s+)?done)?$", low) or \
            re.match(r"^(?:انجزت|خلصت|اكتملت|انتهت|تمت)\s*(?:المهمه|مهمه)?\s*#?(\d+)$", low)
        if d:
            tid = int(d.group(1))
            if not self.db.one("SELECT 1 FROM tasks WHERE id=?", (tid,)):
                return T(f"There is no task #{tid}.", f"ما في مهمة رقم {tid}.")
            self.db.execute("UPDATE tasks SET status='done', updated=? WHERE id=?", (time.time(), tid))
            self.audit.log("local", "task.update", {"id": tid, "status": "done"})
            return T(f"Task #{tid} marked done.", f"تم تعليم المهمة {tid} كمنجزة.")
        if re.match(r"^(?:list|show|what are|what's)?\s*(?:my |the |open )*(?:tasks|to-?do(?: list)?)$", low) or re.match(r"^(?:المهام|مهامي|شو مهامي|اعرض المهام)$", low):
            rows = self.db.query("SELECT id,project,title,status FROM tasks WHERE status!='done' ORDER BY priority,id LIMIT 15")
            if not rows:
                return T("No open tasks.", "ما في مهام مفتوحة.")
            return T("Open tasks:\n", "المهام المفتوحة:\n") + "\n".join(f"#{r['id']} [{r['project']}] {r['title']} ({r['status']})" for r in rows)

    def _projects(self, raw, low, T):
        m = re.match(r"^(?:create|new|start)\s+(?:a\s+)?project\s+(.+)$", raw.strip(" .!"), re.I) or \
            re.match(r"^(?:مشروع جديد|انشئ مشروع|أنشئ مشروع|ابدأ مشروع)\s+(.+)$", raw.strip(" .!"))
        if m:
            name = m.group(1).strip()
            if self.db.one("SELECT 1 FROM projects WHERE name=?", (name,)):
                return T(f"Project {name} already exists.", f"المشروع {name} موجود أصلاً.")
            self._ensure_project(name)
            return T(f"Project {name} created.", f"تم إنشاء المشروع {name}.")
        if re.match(r"^(?:list|show)?\s*(?:my |the )*projects$", low) or re.match(r"^(?:المشاريع|مشاريعي|اعرض المشاريع)$", low):
            rows = self.db.query("SELECT p.name, COUNT(t.id) n, COALESCE(SUM(t.status='done'),0) d FROM projects p LEFT JOIN tasks t ON t.project=p.name GROUP BY p.name")
            if not rows:
                return T("No projects yet.", "ما في مشاريع بعد.")
            return "\n".join(f"{r['name']}: {r['d']}/{r['n']} " + T("tasks done", "مهام منجزة") for r in rows)

    # ------------------------------------------------------------------ host + files
    def _system(self, raw, low, T):
        if not (re.search(r"^(?:check |show )?(?:the |my )?(?:system|pc|computer|server|machine)(?: status| health| check)?$|^how is (?:the|my) (?:system|pc|computer)|^system (?:status|health)|^check (?:the |my )?(?:system|pc|computer|server)", low)
                or re.search(r"^(?:افحص|فحص|شو حاله|حاله)\s*(?:ال)?(?:نظام|جهاز|سيرفر)", low) or re.search(r"^حاله (?:النظام|الجهاز)", low)):
            return None
        s = system_snapshot([str(self.settings.data_dir)])
        parts = []
        if "memory" in s:
            parts.append(T(f"Memory {s['memory']['used_pct']}% used ({_gb(s['memory']['total'] - s['memory']['available'])} of {_gb(s['memory']['total'])})",
                           f"الذاكرة مستخدمة {s['memory']['used_pct']}% ({_gb(s['memory']['total'] - s['memory']['available'])} من {_gb(s['memory']['total'])})"))
        for p, d in s.get("disks", {}).items():
            parts.append(T(f"Disk {d['used_pct']}% used, {_gb(d['free'])} free", f"القرص مستخدم {d['used_pct']}%، المتبقي {_gb(d['free'])}"))
        if "load_avg" in s:
            parts.append(T(f"Load {s['load_avg'][0]:.2f} on {s['cpu_count']} CPUs", f"الحمل {s['load_avg'][0]:.2f} على {s['cpu_count']} معالج"))
        elif "cpu_count" in s:
            parts.append(T(f"{s['cpu_count']} CPUs", f"{s['cpu_count']} معالج"))
        if "uptime_s" in s:
            parts.append(T(f"Up {s['uptime_s'] / 3600:.1f} h", f"شغال من {s['uptime_s'] / 3600:.1f} ساعة"))
        head = T("This computer: ", "هالجهاز: ")
        return head + "; ".join(parts) + T(". (I can't see other servers or devices yet.)", ". (ما بقدر أشوف سيرفرات أو أجهزة ثانية لسا.)") if parts else T("I couldn't read system metrics on this OS.", "ما قدرت أقرأ بيانات النظام.")

    def _files(self, raw, low, T):
        if re.match(r"^(?:list|show) (?:my )?(?:files|folder)$|^files$", low) or re.match(r"^(?:اعرض|عرض|شو)\s*(?:ال)?(?:ملفات)$", low):
            r = self.executor.execute("fs_list", {}, source="local")
            if r["status"] != "completed":
                return T(f"I couldn't list files: {r.get('error')}", f"ما قدرت أعرض الملفات: {r.get('error')}")
            import json
            items = json.loads(r["result"])
            if not items:
                return T("The workspace folder is empty.", "مجلد العمل فاضي.")
            return T("Workspace files:\n", "ملفات مجلد العمل:\n") + "\n".join(f"- {i['name']}{'/' if i['type'] == 'dir' else ''}" for i in items[:30])
        m = re.match(r"^(?:read|open|show) file (.+)$", raw, re.I)
        if m:
            r = self.executor.execute("fs_read", {"path": m.group(1).strip()}, source="local")
            return (r["result"][:1200] if r["status"] == "completed" else T(f"I couldn't read it: {r.get('error')}", f"ما قدرت أقرأه: {r.get('error')}"))

    # ------------------------------------------------------------------ Slices 15-23 by chat (always through the executor: approvals/gates still apply)
    def _run(self, tool, args, T, fmt=None):
        import json
        r = self.executor.execute(tool, args, source="local")
        st = r.get("status")
        if st == "pending_approval":
            return T(f"This needs your approval (level {r.get('level')}). Open the Approvals tab and approve or reject request {r['approval_id']}. Nothing has been done yet.",
                     f"هذا الطلب يحتاج موافقتك (المستوى {r.get('level')}). افتح تبويب الموافقات ووافق أو ارفض الطلب {r['approval_id']}. لم يُنفَّذ شيء بعد.")
        if st != "completed":
            return T(f"I couldn't do that: {r.get('error')}", f"ما قدرت أنفّذ: {r.get('error')}")
        data = json.loads(r["result"]) if isinstance(r.get("result"), str) else r.get("result")
        return fmt(data) if fmt else json.dumps(data, ensure_ascii=False)[:1500]

    _APP_ALIASES = {"notepad": "notepad", "المفكره": "notepad", "نوتباد": "notepad", "نوت باد": "notepad", "calculator": "calculator", "calc": "calculator",
                    "الحاسبه": "calculator", "الالهه الحاسبه": "calculator", "paint": "paint", "الرسام": "paint", "explorer": "explorer",
                    "file explorer": "explorer", "المستكشف": "explorer", "edge": "edge", "chrome": "chrome", "كروم": "chrome", "ايدج": "edge",
                    "المتصفح": "edge"}

    def _desktop_target(self, name, T):
        """Resolve a name on the real Desktop; returns (path_str, None) or (None, explanation)."""
        from .folders import desktop_path
        d = desktop_path()
        if d is None:
            return None, T("I could not find your Desktop folder.", "ما لقيت مجلد سطح المكتب.")
        if any(c in name for c in '/\\:*?"<>|') or name in (".", ".."):
            return None, T("The name cannot contain / \\ : * ? \" < > |", "الاسم ما بيصح يحتوي / \\ : * ? \" < > |")
        try:
            self.executor.sandbox.resolve(str(d / name))
        except Exception:
            return None, T("The Desktop is not an allowed folder yet. Open Settings > Allowed folders, press the Desktop button and type ALLOW FOLDER. Then ask me again.",
                           "سطح المكتب مو مجلد مسموح بعد. افتح الإعدادات ← المجلدات المسموحة، اضغط زر سطح المكتب واكتب ALLOW FOLDER. بعدها اطلب مني من جديد.")
        return str(d / name), None

    def _ops_files_apps(self, raw, low, T):
        ex = self.executor.tools
        m = re.match(r"^(?:open|launch|start) (?:the )?(.+)$", low) or re.match(r"^(?:افتح|شغل|شغّل) (?:لي )?(.+)$", low)
        if m and "app_launch" in ex:
            key = m.group(1).strip()
            app = self._APP_ALIASES.get(key) or self._APP_ALIASES.get(re.sub(r"^ال", "", key))
            if app:
                cc = getattr(self.executor, "computer", None)
                if cc is not None and not cc.enabled:
                    return T("Computer control is OFF, so I cannot open apps yet. Turn it on in Settings > Computer control (type ENABLE COMPUTER CONTROL), then ask again. Each launch will still ask for your approval.",
                             "التحكم بالجهاز مطفي، فما بقدر أفتح تطبيقات. فعّله من الإعدادات ← التحكم بالجهاز (اكتب ENABLE COMPUTER CONTROL) وبعدها اطلب من جديد. كل فتح رح يطلب موافقتك.")
                if cc is not None and app not in cc.apps():
                    return T(f"'{app}' is not available on this computer. Allowed apps: {', '.join(sorted(cc.apps())) or 'none (Windows only)'}. You can add one in Settings > Computer control.",
                             f"'{app}' مو متوفر على هذا الجهاز. التطبيقات المسموحة: {', '.join(sorted(cc.apps())) or 'لا شي (ويندوز فقط)'}. فيك تضيف تطبيق من الإعدادات ← التحكم بالجهاز.")
                return self._run("app_launch", {"app": app}, T, lambda d: T(f"Opened {d['launched']} (pid {d['pid']}).", f"فتحت {d['launched']} (pid {d['pid']})."))
        m = re.match(r"^(?:create|make|new) (?:a )?(?:new )?(folder|file)(?: named| called)? (.+?)(?: on (?:the |my )?desktop)?(?: with (?:text |content )(.+))?$", raw, re.I) \
            or re.match(r"^(?:انشئ|سوي|اعمل|جهز) (?:لي )?(مجلد|ملف) (.+?)(?: (?:على|ع|عل) (?:ال)?سطح (?:ال)?مكتب)?$", low)
        if m:
            kind = "folder" if m.group(1) in ("folder", "مجلد") else "file"
            name = m.group(2).strip().strip("\"'")
            tail = (m.group(3) if m.lastindex and m.lastindex >= 3 else None) or ""
            on_desktop = bool(re.search(r"desktop|سطح (?:ال)?مكتب", raw, re.I))
            if on_desktop:
                path, err = self._desktop_target(name, T)
                if err:
                    return err
            else:
                path = name
            if kind == "folder" and "fs_mkdir" in ex:
                return self._run("fs_mkdir", {"path": path}, T, lambda d: T(f"Created the folder {d['created']}.", f"أنشأت المجلد {d['created']}."))
            if kind == "file" and "fs_write" in ex:
                return self._run("fs_write", {"path": path, "content": tail}, T, lambda d: T("Created the file.", "أنشأت الملف."))
        return None

    def _ops(self, raw, low, T):
        r = self._ops_files_apps(raw, low, T)
        if r:
            return r
        ex = self.executor.tools
        if re.match(r"^(?:(?:give me |show me )?(?:my )?(?:daily |morning |evening )?(?:brief|briefing|summary)(?: of (?:my )?day)?|brief me|what(?:'s| is) my day(?: like)?|(?:ملخص(?: اليوم)?|احكيلي شو عندي|شو (?:وضعي|الاخبار) اليوم))$", low) and "briefing_now" in ex:
            return self._run("briefing_now", {}, T, lambda d: d["text"])
        if re.match(r"^(?:my )?(?:agenda|schedule|calendar)(?: today)?$|^what(?:'s| is) on my (?:calendar|schedule)(?: today)?$|^(?:جدولي|اجندتي|مواعيدي|تقويمي)(?: اليوم)?$|^شو (?:عندي|مواعيدي) اليوم$", low) and "calendar_briefing" in ex:
            return self._run("calendar_briefing", {}, T, lambda d: d["summary"] if d["events"] or d["tasks_due"] or d["reminders"] else T("Nothing scheduled today.", "ما في شي مجدول اليوم."))
        if re.match(r"^(?:find |show )?(?:my )?free (?:time|slots?)$|^(?:وقت|اوقات) فاضي$|^(?:وقت|اوقات) فارغ$|^وقتي الفاضي$", low) and "calendar_free" in ex:
            return self._run("calendar_free", {}, T, lambda d: T("Free today: ", "فاضي اليوم: ") + ", ".join(f"{x['start'][11:]}-{x['end'][11:]}" for x in d["slots"]) if d["slots"] else T("No free 30-minute slot in working hours.", "ما في فترة فاضية 30 دقيقة بساعات العمل."))
        m = re.match(r"^(?:add|create) (?:an? )?(?:event|meeting|appointment) (.+?) (?:on|at) (\d{4}-\d{2}-\d{2}[ t]\d{1,2}:\d{2})$", low)
        if m and "calendar_add" in ex:
            title = re.match(r"^(?:add|create) (?:an? )?(?:event|meeting|appointment) (.+?) (?:on|at) ", raw, re.I).group(1)
            return self._run("calendar_add", {"title": title, "start": m.group(2).replace(" ", "T")}, T)
        if re.match(r"^(?:review|clean up|tidy) (?:my )?memory$|^(?:راجع|نظف|نضف) (?:ال)?ذاكره$", low) and "memory_review" in ex:
            return self._run("memory_review", {}, T, lambda d: T(f"{len(d['duplicate_groups'])} group(s) of similar memories and {len(d['stale'])} unused for {d['stale_days']} days. Nothing was changed; review them in Memory > Personalization.",
                                                               f"{len(d['duplicate_groups'])} مجموعة ذكريات متشابهة و{len(d['stale'])} لم تُستخدم منذ {d['stale_days']} يوم. لم يتغير شيء؛ راجعها من الذاكرة ← التخصيص."))
        m = re.match(r"^forget (?:everything )?(?:about )?(.+)$", low) or re.match(r"^(?:انسي|انسى|انس|امسح من الذاكره)\s+(?:كل شي عن |كل شيء عن |عن )?(.+)$", low)
        if m and "memory_forget" in ex:
            return self._run("memory_forget", {"query": m.group(1).strip()}, T)
        m = re.match(r"^(?:find|search) files? (?:named |called )?(.+)$", raw, re.I) or re.match(r"^(?:دور|ابحث) (?:على |عن )?ملف (.+)$", raw)
        if m and "fs_search" in ex:
            q = m.group(1).strip()
            return self._run("fs_search", {"name": q if any(c in q for c in "*?") else f"*{q}*"}, T,
                             lambda d: ("\n".join(f"- {x.get('path') or x}" for x in (d.get("matches") or d.get("results") or [])[:20]) or T("No files found.", "ما لقيت ملفات.")) if isinstance(d, dict) else str(d)[:1500])
        if re.match(r"^(?:email|gmail|mail) status$|^(?:حاله|حالة) (?:ال)?(?:ايميل|بريد)$", low) and "email_status" in ex:
            return self._run("email_status", {}, T, lambda d: T("Email: connected." if d.get("connected") else "Email: not connected (Settings > Email).", "البريد: متصل." if d.get("connected") else "البريد: غير متصل (الإعدادات ← البريد)."))
        if re.match(r"^(?:list|show|check) (?:my )?(?:emails?|inbox)$|^(?:اعرض|شوف) (?:ال)?(?:ايميلات|بريد|الوارد)$", low) and "email_list" in ex:
            return self._run("email_list", {"limit": 5}, T)
        if re.match(r"^(?:list|show) (?:open )?windows$|^(?:اعرض|شو) (?:ال)?نوافذ$", low) and "desktop_windows" in ex:
            return self._run("desktop_windows", {}, T)
        return None
