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
