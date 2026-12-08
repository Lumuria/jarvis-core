"""Slice 7 - provider HTTP behaviour over REAL TCP sockets (httpx -> a local HTTP server in a thread).
SIMULATED: the server only imitates the wire formats of Groq (OpenAI-compatible) and Gemini. This proves JARVIS's request shape, auth headers,
retry, fallback, health state and token/cost tracking. It does NOT prove a real Groq/Gemini account works - that needs the owner's own key
entered in Settings > AI providers followed by the 'Save & test' button (a real request)."""
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from jarvis_core.config import Settings, parse_models
from jarvis_core.router import GeminiProvider, ModelSpec, OpenAICompatProvider, Router, RouterError, _HttpProvider


class Fake:
    def __init__(self):
        self.log, self.script = [], {}          # script: path-prefix -> list of (status, body|None) consumed in order

    def start(self):
        outer = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a): pass

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers.get("content-length", 0))) or b"{}")
                outer.log.append({"path": self.path, "auth": self.headers.get("authorization"), "gkey": self.headers.get("x-goog-api-key"), "body": body})
                q = next((v for k, v in outer.script.items() if self.path.startswith(k)), [])
                status, payload = q.pop(0) if q else (200, None)
                if payload is None:
                    payload = ({"candidates": [{"content": {"parts": [{"text": "gemini-ok"}]}}], "usageMetadata": {"promptTokenCount": 11, "candidatesTokenCount": 5}}
                               if "generateContent" in self.path else {"choices": [{"message": {"content": "groq-ok"}}], "usage": {"prompt_tokens": 7, "completion_tokens": 3}})
                raw = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
                self.send_response(status); self.send_header("content-type", "application/json"); self.send_header("content-length", str(len(raw))); self.end_headers(); self.wfile.write(raw)

        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.srv.server_address[1]}"
        return self

    def stop(self):
        self.srv.shutdown(); self.srv.server_close()


@pytest.fixture
def fake():
    f = Fake().start()
    yield f
    f.stop()


def build(tmp_path, fake, **kw):
    s = Settings(data_dir=tmp_path / "d", sandbox_roots=[tmp_path / "w"], token="t" * 40, **kw)
    s.free_providers = {"groq", "gemini"}                  # as if the owner declared both free for their account
    s.data_dir.mkdir(); s.sandbox_roots[0].mkdir()
    from jarvis_core.db import Database
    db = Database(s.data_dir / "j.db")
    groq = OpenAICompatProvider("groq", "gsk_" + "a" * 30, fake.base, [ModelSpec("groq", "llama-test", 1)], path="/openai/v1/chat/completions")
    gem = GeminiProvider("g" * 32, fake.base, [ModelSpec("gemini", "gemini-test", 2)])
    return Router([groq, gem], db, s, None), db


def run(coro):
    import asyncio
    return asyncio.run(coro)


def test_groq_request_shape_and_token_tracking(tmp_path, fake):
    r, db = build(tmp_path, fake)
    c = run(r.providers["groq"].complete("llama-test", "SYS", [{"role": "user", "content": "hi"}], 50))
    assert c.text == "groq-ok" and (c.tokens_in, c.tokens_out) == (7, 3) and c.provider == "groq"
    q = fake.log[-1]
    assert q["path"] == "/openai/v1/chat/completions" and q["auth"].startswith("Bearer gsk_")
    assert q["body"]["messages"][0] == {"role": "system", "content": "SYS"} and q["body"]["model"] == "llama-test" and q["body"]["max_tokens"] == 50


def test_gemini_request_shape(tmp_path, fake):
    r, db = build(tmp_path, fake)
    c = run(r.providers["gemini"].complete("gemini-test", "SYS", [{"role": "user", "content": "hi"}, {"role": "assistant", "content": "yo"}, {"role": "user", "content": "again"}], 40))
    assert c.text == "gemini-ok" and (c.tokens_in, c.tokens_out) == (11, 5)
    q = fake.log[-1]
    assert q["path"] == "/v1beta/models/gemini-test:generateContent" and q["gkey"] == "g" * 32 and q["auth"] is None
    assert [x["role"] for x in q["body"]["contents"]] == ["user", "model", "user"] and q["body"]["systemInstruction"]["parts"][0]["text"] == "SYS"


def test_transient_errors_are_retried_then_succeed(tmp_path, fake, monkeypatch):
    monkeypatch.setattr(_HttpProvider, "RETRY_DELAYS", (0.01, 0.01))
    r, db = build(tmp_path, fake)
    fake.script["/openai"] = [(503, {"error": "busy"}), (502, {"error": "bad gw"}), (200, None)]
    c = run(r.providers["groq"].complete("llama-test", "S", [{"role": "user", "content": "x"}], 10))
    assert c.text == "groq-ok" and len(fake.log) == 3


def test_retries_are_bounded(tmp_path, fake, monkeypatch):
    from jarvis_core.router import ProviderError
    monkeypatch.setattr(_HttpProvider, "RETRY_DELAYS", (0, 0))
    r, db = build(tmp_path, fake)
    fake.script["/openai"] = [(503, {"e": 1})] * 10
    with pytest.raises(ProviderError, match="HTTP 503"):
        run(r.providers["groq"].complete("llama-test", "S", [{"role": "user", "content": "x"}], 10))
    assert len(fake.log) == 3                                           # 1 try + 2 retries, never a storm


@pytest.mark.parametrize("status", [401, 403, 429, 400])
def test_client_errors_are_not_retried(tmp_path, fake, status):
    from jarvis_core.router import ProviderError
    r, db = build(tmp_path, fake)
    fake.script["/openai"] = [(status, {"error": {"message": "nope"}})] * 5
    with pytest.raises(ProviderError, match=f"HTTP {status}"):
        run(r.providers["groq"].complete("llama-test", "S", [{"role": "user", "content": "x"}], 10))
    assert len(fake.log) == 1


def test_malformed_and_unexpected_bodies_become_provider_errors(tmp_path, fake):
    from jarvis_core.router import ProviderError
    r, db = build(tmp_path, fake)
    fake.script["/openai"] = [(200, b"<html>not json</html>"), (200, {"unexpected": True})]
    for _ in range(2):
        with pytest.raises(ProviderError):
            run(r.providers["groq"].complete("llama-test", "S", [{"role": "user", "content": "x"}], 10))


def test_connection_refused_is_a_clean_provider_error(tmp_path, fake, monkeypatch):
    from jarvis_core.router import ProviderError
    monkeypatch.setattr(_HttpProvider, "RETRY_DELAYS", (0, 0))
    dead = GeminiProvider("g" * 32, "http://127.0.0.1:1", [ModelSpec("gemini", "gemini-test", 2)])      # nothing listens on port 1
    with pytest.raises(ProviderError, match="network error"):
        run(dead.complete("gemini-test", "S", [{"role": "user", "content": "x"}], 10))


def test_router_falls_back_to_second_provider_and_records_health(tmp_path, fake):
    r, db = build(tmp_path, fake)
    fake.script["/openai"] = [(429, {"error": {"message": "rate limit"}})]
    c = run(r.complete("SYS", [{"role": "user", "content": "hello there"}], r.classify("hello there")))
    assert c.provider == "gemini" and c.text == "gemini-ok"
    assert r.in_cooldown("groq") and not r.in_cooldown("gemini")        # the rate-limited provider is left alone for a while
    rows = db.query("SELECT provider,ok FROM usage ORDER BY id")
    assert [(x["provider"], x["ok"]) for x in rows] == [("groq", 0), ("gemini", 1)]
    assert db.query("SELECT tokens_in,tokens_out FROM usage WHERE provider='gemini'")[0] == {"tokens_in": 11, "tokens_out": 5}


def test_all_providers_down_gives_a_clear_error_not_a_crash(tmp_path, fake):
    r, db = build(tmp_path, fake)
    fake.script["/openai"] = [(401, {"error": "bad key"})]
    fake.script["/v1beta"] = [(401, {"error": "bad key"})]
    with pytest.raises(RouterError, match="All providers failed"):
        run(r.complete("SYS", [{"role": "user", "content": "hello there"}], r.classify("hello there")))
