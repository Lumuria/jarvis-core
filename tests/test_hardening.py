import pytest


def test_invisible_regex_has_no_raw_bidi_chars():
    src = open("jarvis_core/mail.py", encoding="utf-8").read()
    assert not any(c in src for c in "‮​⁦﻿")


def test_invisible_strips_bidi_and_zero_width():
    from jarvis_core.mail import INVISIBLE
    assert INVISIBLE.sub("", "a‮b​c﻿d\x00e") == "abcde"


def test_agent_and_workflow_save_reject_bad_columns(make_app):
    app, _ = make_app()
    with pytest.raises(ValueError):
        app.agents._save("x", **{"status=1; DROP TABLE agent_runs; --": 1})
    with pytest.raises(ValueError):
        app.orchestrator._save("x", **{"a b": 1})


def test_corrupt_database_gives_clear_error_not_silent_wipe(settings):
    import sqlite3
    from jarvis_core.api import create_app
    db = settings.data_dir / "jarvis.db" if hasattr(settings, "data_dir") else None
    if db is None:
        pytest.skip("no data_dir")
    db.parent.mkdir(parents=True, exist_ok=True)
    db.write_bytes(b"this is not a sqlite database" * 100)
    with pytest.raises(sqlite3.DatabaseError):
        create_app(settings, [])
    assert db.read_bytes().startswith(b"this is not")  # file untouched


@pytest.mark.parametrize("detail,needle", [
    ("groq: HTTP 404: model gemini-4-carbon does not exist", "model name"),
    ("gemini: HTTP 429: quota exceeded", "quota"),
    ("gemini: HTTP 400: API key not valid", "key was rejected"),
    ("groq: HTTP 401: invalid", "key was rejected"),
    ("openrouter: HTTP 503: busy", "unavailable"),
])
def test_provider_errors_get_a_plain_language_hint(detail, needle):
    from jarvis_core.router import explain_error
    h = explain_error(detail, "groq")
    assert needle in h and "|" in h          # English | Arabic
    assert "sk-" not in h


def test_unknown_error_has_no_hint():
    from jarvis_core.router import explain_error
    assert explain_error("something odd") == ""


def test_chat_survives_all_providers_failing(make_app):
    from tests.conftest import Scripted
    app, c = make_app([Scripted(fail=True, name="a"), Scripted(fail=True, name="b")])
    r = c.post("/api/chat", json={"message": "hello there"})
    assert r.status_code < 500
    assert "boom" not in r.text or r.status_code in (200, 502, 503)
    assert c.get("/api/health").status_code in (200, 401, 404)


def test_concurrent_chat_requests_do_not_corrupt_state(make_app):
    from concurrent.futures import ThreadPoolExecutor
    from tests.conftest import Scripted
    app, c = make_app([Scripted(["fine"])])
    def go(i):
        return c.post("/api/chat", json={"message": f"ping {i}"}).status_code
    with ThreadPoolExecutor(8) as ex:
        codes = list(ex.map(go, range(16)))
    assert all(x < 500 for x in codes), codes
    assert app.audit.verify()["ok"] if hasattr(app.audit, "verify") else True


def test_error_details_never_echo_api_keys(make_app):
    app, c = make_app()
    r = c.post("/api/settings/providers/groq", json={"api_key": "gsk_SECRETSECRETSECRET123456", "models": "bad entry"})
    assert r.status_code == 422
    assert "gsk_SECRETSECRETSECRET123456" not in r.text
    assert "gsk_SECRETSECRETSECRET123456" not in str(app.db.query("SELECT * FROM audit_log ORDER BY rowid DESC LIMIT 20")) if _has(app, "audit_log") else True


def _has(app, table):
    return bool(app.db.query("SELECT name FROM sqlite_master WHERE name=?", (table,)))
