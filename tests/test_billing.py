"""Billing guard + provider state tests.

NOTE: HTTP is simulated with httpx.MockTransport. These tests prove JARVIS's own logic (what it blocks, what state it reports).
They do NOT prove any real provider works; that requires a real key and is reported separately in IMPLEMENTATION_STATUS.md.
"""
import httpx
import pytest
from fastapi.testclient import TestClient

from jarvis_core.api import build_providers, create_app
from jarvis_core.config import Settings
from jarvis_core.router import RouterError

KEY = "k" * 32


class Net:
    """Simulated network that counts every outbound request."""
    def __init__(self, status=200):
        self.status, self.calls = status, 0

    def handler(self, request):
        self.calls += 1
        if self.status != 200:
            return httpx.Response(self.status, json={"error": {"message": {429: "rate limit", 402: "insufficient credit", 401: "invalid api key", 500: "boom"}.get(self.status, "x")}})
        return httpx.Response(200, json={"choices": [{"message": {"content": "pong"}}], "usage": {"prompt_tokens": 1, "completion_tokens": 1}})

    @property
    def transport(self):
        return httpx.MockTransport(self.handler)


@pytest.fixture
def strict(tmp_path):
    s = Settings(data_dir=tmp_path / "d", sandbox_roots=[tmp_path / "w"], token="t" * 40)
    s.data_dir.mkdir(); s.sandbox_roots[0].mkdir()
    assert s.billing_mode == "free_only" and s.allow_paid is False and s.monthly_budget_usd == 0 and s.mode == "hybrid"  # defaults
    return s


def make(s, net, provider="openai", model="m:2"):
    setattr(s, f"{provider}_key", KEY)
    from jarvis_core.config import parse_models
    setattr(s, f"{provider}_models", parse_models(model))
    app = create_app(s, build_providers(s, net.transport))
    return app, TestClient(app, headers={"Authorization": "Bearer " + s.token})


def test_defaults_are_free_only(strict):
    assert (strict.mode, strict.billing_mode, strict.allow_paid, strict.monthly_budget_usd) == ("hybrid", "free_only", False, 0.0)


def test_paid_provider_makes_zero_network_calls(strict):
    net = Net(); app, c = make(strict, net)
    r = c.post("/api/chat", json={"message": "explain the architecture trade-offs of microservices in depth"}).json()
    assert net.calls == 0, "a paid/unverified provider must never be contacted"
    assert "charged" in r["reply"] or r.get("error")


def test_test_button_is_also_blocked(strict):
    net = Net(); app, c = make(strict, net)
    r = c.post("/api/providers/openai/test").json()
    assert r["ok"] is False and "blocked" in r["detail"] and net.calls == 0


def test_frontend_cannot_bypass_via_request_fields(strict):
    net = Net(); app, c = make(strict, net)
    c.post("/api/chat", json={"message": "hi", "allow_paid": True, "billing_mode": "paid_allowed", "provider": "openai", "model": "m"})
    c.post("/api/settings/providers/openai", json={"models": "m:2", "allow_paid": True, "billing_mode": "paid_allowed"})
    assert net.calls == 0
    assert strict.allow_paid is False and strict.billing_mode == "free_only"


def test_no_endpoint_can_enable_paid(strict):
    net = Net(); app, c = make(strict, net)
    for path in ["/api/settings", "/api/billing", "/api/settings/billing", "/api/config"]:
        for m in (c.post, c.put):
            assert m(path, json={"allow_paid": True, "billing_mode": "paid_allowed"}).status_code in (404, 405)
    assert strict.allow_paid is False and net.calls == 0


def test_paid_requires_both_flags(strict):
    for allow, mode in [(True, "free_only"), (False, "paid_allowed")]:
        strict.allow_paid, strict.billing_mode = allow, mode
        net = Net(); app, c = make(strict, net)
        c.post("/api/chat", json={"message": "hi"})
        assert net.calls == 0, (allow, mode)
    strict.allow_paid, strict.billing_mode = True, "paid_allowed"
    net = Net(); app, c = make(strict, net)
    assert c.post("/api/chat", json={"message": "hi"}).json()["reply"] == "pong" and net.calls == 1


def test_free_declaration_allows_use(strict):
    net = Net(); app, c = make(strict, net)
    assert c.post("/api/settings/providers/openai", json={"free": True}).json()["free_declared"] is True
    assert c.post("/api/chat", json={"message": "hi"}).json()["reply"] == "pong" and net.calls == 1
    c.post("/api/settings/providers/openai", json={"free": False})
    n = net.calls; c.post("/api/chat", json={"message": "again"}); assert net.calls == n   # blocked again


def test_free_declaration_survives_restart(strict):
    net = Net(); app, c = make(strict, net)
    c.post("/api/settings/providers/openai", json={"free": True})
    s2 = Settings(data_dir=strict.data_dir, sandbox_roots=strict.sandbox_roots, token=strict.token); s2.apply_saved_providers()
    assert "openai" in s2.free_providers


def test_free_by_nature_models(strict):
    net = Net(); app, c = make(strict, net, "openrouter", "openrouter/free:1")
    assert c.post("/api/chat", json={"message": "hi"}).json()["reply"] == "pong" and net.calls == 1
    net2 = Net(); app2, c2 = make(strict, net2, "openrouter", "some/paid-model:2")
    c2.post("/api/chat", json={"message": "hi"}); assert net2.calls == 0


def test_all_blocked_never_silently_uses_paid(strict):
    net = Net(); app, c = make(strict, net)
    with pytest.raises(RouterError):
        import asyncio
        asyncio.run(app.router_.complete("s", [{"role": "user", "content": "hi"}], app.router_.classify("hi")))
    assert net.calls == 0


# ---- provider states
def state(c, name):
    return {p["name"]: p for p in c.get("/api/settings/providers").json()}[name]["state"]


def test_state_not_configured(strict):
    app = create_app(strict, build_providers(strict)); c = TestClient(app, headers={"Authorization": "Bearer " + strict.token})
    assert state(c, "groq") == "NOT_CONFIGURED"


def test_state_requires_authentication_until_real_test(strict):
    strict.free_providers.add("groq"); net = Net(); app, c = make(strict, net, "groq", "llama:1")
    assert state(c, "groq") == "REQUIRES_AUTHENTICATION"       # key saved but never verified: NOT connected
    assert c.post("/api/providers/groq/test").json()["ok"]
    assert state(c, "groq") == "CONNECTED"


@pytest.mark.parametrize("status,expected", [(401, "INVALID_KEY"), (429, "RATE_LIMITED"), (402, "QUOTA_EXCEEDED"), (500, "UNAVAILABLE")])
def test_error_states(strict, status, expected):
    strict.free_providers.add("groq"); net = Net(status); app, c = make(strict, net, "groq", "llama:1")
    assert c.post("/api/providers/groq/test").json()["ok"] is False
    assert state(c, "groq") == expected


def test_disabled_state(strict):
    strict.free_providers.add("groq"); strict.disabled_providers.add("groq"); net = Net(); app, c = make(strict, net, "groq", "llama:1")
    assert state(c, "groq") == "DISABLED"
    c.post("/api/chat", json={"message": "hi"}); assert net.calls == 0


def test_rate_limit_cooldown_stops_hammering(strict):
    strict.free_providers.add("groq"); net = Net(429); app, c = make(strict, net, "groq", "llama:1")
    c.post("/api/chat", json={"message": "hi"}); n = net.calls
    c.post("/api/chat", json={"message": "hi again"})
    assert net.calls == n, "a rate-limited provider is in cooldown and must not be retried immediately"


def test_new_providers_registered_with_official_endpoints(strict):
    from jarvis_core.router import COMPAT
    assert COMPAT["github"][0] == "https://models.github.ai" and COMPAT["github"][1] == "/inference/chat/completions"
    assert COMPAT["xai"][0] == "https://api.x.ai" and COMPAT["xai"][1] == "/v1/chat/completions"
