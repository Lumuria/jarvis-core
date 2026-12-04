"""The local assistant must be genuinely useful with no API key, in English and Arabic, and never overclaim."""
import pytest
from conftest import Scripted


def say(c, msg, cid=None):
    return c.post("/api/chat", json={"message": msg, "conversation_id": cid}).json()


def test_greeting_and_identity_are_honest(make_app):
    _, c = make_app()
    g = say(c, "Hello Jarvis")
    assert g["handled_by"] == "local" and "online" in g["reply"] and "local mode" in g["reply"]
    w = say(c, "who are you")["reply"]
    assert "not an AI model" in w
    assert "جارفس" in say(c, "مرحبا")["reply"]


def test_time_date_and_arabic(make_app):
    _, c = make_app()
    import re
    assert re.search(r"\d\d:\d\d", say(c, "what time is it")["reply"])
    assert re.search(r"\d\d:\d\d", say(c, "كم الساعة؟")["reply"])
    assert "Today is" in say(c, "what's the date")["reply"]
    assert "اليوم" in say(c, "شو التاريخ")["reply"]


@pytest.mark.parametrize("q,a", [("calculate 12*5", "60"), ("what is 15% of 200", "30"), ("احسب 15% من 200", "30"),
                                 ("2 + 3 * 4", "14"), ("calc (10+5)/3", "5"), ("احسب ٣×٤", "12"), ("7 x 6", "42")])
def test_calculator(make_app, q, a):
    _, c = make_app()
    assert say(c, q)["reply"] == a


def test_calculator_rejects_code(make_app):
    _, c = make_app()
    r = say(c, "calculate __import__('os').system('x')")
    assert r["handled_by"] == "local" and "os" not in r["reply"] and r["intent"] is None  # falls to honest fallback


def test_remember_recall_english_and_arabic(make_app):
    app, c = make_app()
    assert "stored as memory" in say(c, "remember that the supplier prefers email")["reply"]
    assert "already have" in say(c, "remember that the supplier prefers email")["reply"]
    assert "supplier prefers email" in say(c, "what do you know about the supplier")["reply"]
    assert "حفظتها" in say(c, "تذكر أن اجتماع العميل يوم الثلاثاء")["reply"]
    assert "اجتماع العميل" in say(c, "شو بتعرف عن العميل")["reply"]
    assert "nothing stored" in say(c, "what do you know about zebras")["reply"]


def test_never_stores_secrets(make_app):
    app, c = make_app()
    r = say(c, "remember that my password: hunter2hunter2")
    assert "didn't store" in r["reply"] and app.memory.stats()["total"] == 0


def test_reminder_without_a_time_is_only_a_note(make_app):
    app, c = make_app()
    r = say(c, "remind me to call the bank")["reply"]
    assert "nothing will alert you" in r and app.memory.search("bank")[0]["category"] == "tasks_reminders"
    assert app.scheduler.list() == []          # no fake scheduled reminder
    assert "ما رح أنبهك" in say(c, "ذكرني بدفع الفاتورة")["reply"]


def test_tasks_and_projects_flow(make_app):
    app, c = make_app()
    assert "added to Sales" in say(c, "add task call supplier to Sales")["reply"]
    assert "added to General" in say(c, "add task buy milk")["reply"]
    assert "أضفت المهمة" in say(c, "أضف مهمة فحص السيرفر")["reply"]
    lst = say(c, "list tasks")["reply"]
    assert "call supplier" in lst and "buy milk" in lst
    assert "marked done" in say(c, "done 1")["reply"] and "call supplier" not in say(c, "my tasks")["reply"]
    assert "no task #99" in say(c, "done 99")["reply"]
    assert "created" in say(c, "create project Website")["reply"] and "already exists" in say(c, "create project Website")["reply"]
    assert "Sales: 1/1" in say(c, "list projects")["reply"]
    assert any(a["action"] == "task.create" and a["actor"] == "local" for a in app.audit.list(50))


def test_system_check_reports_real_numbers(make_app):
    _, c = make_app()
    r = say(c, "check the system")["reply"]
    assert "This computer" in r and ("Disk" in r or "Memory" in r) and "other servers" in r
    assert "هالجهاز" in say(c, "افحص النظام")["reply"]


def test_files_listing_is_sandboxed(make_app, settings):
    _, c = make_app()
    (settings.sandbox_roots[0] / "report.txt").write_text("hello world")
    assert "report.txt" in say(c, "list files")["reply"]
    assert "hello world" in say(c, "read file report.txt")["reply"]
    assert "couldn't read" in say(c, "read file ../../etc/passwd")["reply"]


def test_unknown_gets_helpful_fallback_not_an_echo(make_app):
    _, c = make_app()
    r = say(c, "write me a poem about the sea")["reply"]
    assert "local mode" in r and "AI Providers" in r and "poem about the sea" not in r
    assert "الوضع المحلي" in say(c, "اكتب لي قصيدة عن البحر")["reply"]


def test_help(make_app):
    _, c = make_app()
    assert "rule-based, not AI" in say(c, "what can you do")["reply"]


def test_with_real_ai_only_action_intents_are_local(make_app):
    p = Scripted(["AI says hi"])
    app, c = make_app([p])
    assert say(c, "hello")["reply"] == "AI says hi" and say(c, "what is 6*7")["reply"] == "AI says hi"  # chit-chat/calc -> AI
    assert say(c, "add task ship it")["handled_by"] == "local"                                           # actions stay deterministic
    assert say(c, "remember that x is y")["handled_by"] == "local"
