"""Multi-provider model router: task classification, tier/cost-aware selection, budget guard, fallback, usage tracking.
Provider adapters for Anthropic/OpenAI/Gemini are implemented against their documented HTTP APIs but are only
reported as verified after POST /api/providers/<name>/test succeeds with real credentials."""
from __future__ import annotations
import re
import time
from dataclasses import dataclass
import httpx


class ProviderError(Exception):
    pass


class RouterError(Exception):
    pass


@dataclass
class ModelSpec:
    provider: str
    id: str
    tier: int  # 1 fast/cheap, 2 balanced, 3 strongest


@dataclass
class Completion:
    text: str
    tokens_in: int
    tokens_out: int
    provider: str
    model: str
    offline: bool = False


@dataclass
class TaskProfile:
    complexity: str  # low | medium | high
    tier: int
    reasons: list


class Provider:
    name = "base"
    real = True

    def __init__(self, models: list[ModelSpec]):
        self.models = models

    def available(self) -> bool:
        return True

    async def complete(self, model: str, system: str, messages: list[dict], max_tokens: int) -> Completion:
        raise NotImplementedError


class _HttpProvider(Provider):
    def __init__(self, key, base, models, transport=None):
        super().__init__(models)
        self.key, self.base, self.transport = key, base.rstrip("/"), transport

    def available(self):
        return bool(self.key) and bool(self.models)

    async def _post(self, path, headers, body):
        try:
            async with httpx.AsyncClient(transport=self.transport, timeout=90) as c:
                r = await c.post(self.base + path, headers=headers, json=body)
        except httpx.HTTPError as e:
            raise ProviderError(f"{self.name}: network error: {type(e).__name__}") from e
        if r.status_code >= 400:
            raise ProviderError(f"{self.name}: HTTP {r.status_code}: {r.text[:200]}")
        try:
            return r.json()
        except ValueError as e:
            raise ProviderError(f"{self.name}: invalid JSON response") from e


class AnthropicProvider(_HttpProvider):
    name = "anthropic"

    async def complete(self, model, system, messages, max_tokens):
        d = await self._post("/v1/messages", {"x-api-key": self.key, "anthropic-version": "2023-06-01"},
                             {"model": model, "max_tokens": max_tokens, "system": system, "messages": messages})
        try:
            text = "".join(b.get("text", "") for b in d["content"] if b.get("type") == "text")
            return Completion(text, d["usage"]["input_tokens"], d["usage"]["output_tokens"], self.name, model)
        except (KeyError, TypeError) as e:
            raise ProviderError("anthropic: unexpected response shape") from e


class OpenAICompatProvider(_HttpProvider):
    """Any server speaking the OpenAI chat-completions format (OpenAI, DeepSeek, OpenRouter, Groq, Ollama...)."""

    def __init__(self, name, key, base, models, transport=None, path="/v1/chat/completions",
                 token_param="max_tokens", key_required=True):
        super().__init__(key, base, models, transport)
        self.name, self.path, self.token_param, self.key_required = name, path, token_param, key_required

    def available(self):
        return bool(self.models) and (bool(self.key) or not self.key_required)

    async def complete(self, model, system, messages, max_tokens):
        headers = {"Authorization": f"Bearer {self.key}"} if self.key else {}
        d = await self._post(self.path, headers, {"model": model, self.token_param: max_tokens,
                                                  "messages": [{"role": "system", "content": system}] + messages})
        try:
            u = d.get("usage") or {}
            return Completion(d["choices"][0]["message"]["content"] or "", u.get("prompt_tokens", 0),
                              u.get("completion_tokens", 0), self.name, model)
        except (KeyError, IndexError, TypeError, AttributeError) as e:
            raise ProviderError(f"{self.name}: unexpected response shape") from e


class OpenAIProvider(OpenAICompatProvider):
    def __init__(self, key, base, models, transport=None):
        super().__init__("openai", key, base, models, transport, token_param="max_completion_tokens")


# name -> (base url, path, token param, key required). Endpoints checked against each vendor's docs (Dec 2026).
COMPAT = {
    "deepseek": ("https://api.deepseek.com", "/chat/completions", "max_tokens", True),
    "openrouter": ("https://openrouter.ai/api", "/v1/chat/completions", "max_tokens", True),
    "groq": ("https://api.groq.com/openai", "/v1/chat/completions", "max_tokens", True),
    "ollama": ("http://127.0.0.1:11434", "/v1/chat/completions", "max_tokens", False),
}


class GeminiProvider(_HttpProvider):
    name = "gemini"

    async def complete(self, model, system, messages, max_tokens):
        contents = [{"role": "user" if m["role"] == "user" else "model", "parts": [{"text": m["content"]}]} for m in messages]
        d = await self._post(f"/v1beta/models/{model}:generateContent", {"x-goog-api-key": self.key},
                             {"systemInstruction": {"parts": [{"text": system}]}, "contents": contents,
                              "generationConfig": {"maxOutputTokens": max_tokens}})
        try:
            text = "".join(p.get("text", "") for p in d["candidates"][0]["content"]["parts"])
            u = d.get("usageMetadata", {})
            return Completion(text, u.get("promptTokenCount", 0), u.get("candidatesTokenCount", 0), self.name, model)
        except (KeyError, IndexError, TypeError) as e:
            raise ProviderError("gemini: unexpected response shape") from e


class OfflineProvider(Provider):
    """Not an AI. Deterministic placeholder used only when NO real provider is configured. Always labelled."""
    name = "offline"
    real = False

    def __init__(self):
        super().__init__([ModelSpec("offline", "offline-stub", 1)])

    async def complete(self, model, system, messages, max_tokens):
        last = messages[-1]["content"] if messages else ""
        txt = ("[OFFLINE MODE - no AI provider is configured, so this is NOT an AI-generated answer.]\n"
               "Open the AI Providers tab and add an API key to enable reasoning. "
               "Commands that work without a model: /remember, /recall, /tools, /help.\n"
               f"Received {len(last)} characters.")
        return Completion(txt, 0, 0, "offline", "offline-stub", offline=True)


_HIGH = re.compile(r"(?i)\b(architect|refactor|design|migrat|security audit|root cause|prove|trade-?off|"
                   r"codebase|multi-?step|optimi[sz]e|معمار|صمم|حلل)\w*")
_CODE = re.compile(r"(?i)(```|\bdef \b|\bclass \b|\bfunction\b|\bSELECT\b|\bbug\b|\bstack ?trace\b|\berror\b)")


class Router:
    def __init__(self, providers: list[Provider], db, settings, audit=None):
        self.providers = {p.name: p for p in providers}
        self.offline = OfflineProvider()
        self.db, self.settings, self.audit = db, settings, audit

    def has_real_provider(self) -> bool:
        return any(p.available() for p in self.providers.values())

    # ---- classification -------------------------------------------------
    def classify(self, text: str) -> TaskProfile:
        reasons, score = [], 0
        if len(text) > 1500:
            score += 2; reasons.append("long input")
        elif len(text) > 400:
            score += 1; reasons.append("medium input")
        hits = {m.group(0).lower() for m in _HIGH.finditer(text)}
        if hits:
            score += 3 if len(hits) >= 2 else 2
            reasons.append("architecture/analysis keywords")
        if _CODE.search(text):
            score += 1; reasons.append("code/debug content")
        if score >= 3:
            return TaskProfile("high", 3, reasons)
        if score >= 1:
            return TaskProfile("medium", 2, reasons)
        return TaskProfile("low", 1, reasons or ["short simple request"])

    # ---- cost / budget --------------------------------------------------
    def price(self, spec: ModelSpec):
        return self.settings.prices.get(f"{spec.provider}:{spec.id}")

    def cost(self, spec, tin, tout):
        p = self.price(spec)
        return None if p is None else (tin * p[0] + tout * p[1]) / 1_000_000

    def month_spend(self) -> float:
        start = time.strftime("%Y-%m-01")
        t0 = time.mktime(time.strptime(start, "%Y-%m-%d"))
        r = self.db.one("SELECT COALESCE(SUM(cost_usd),0) s FROM usage WHERE ts>=?", (t0,))
        return float(r["s"])

    def _budget_ok(self, spec, est_in, est_out) -> tuple[bool, str]:
        b = self.settings.monthly_budget_usd
        if b <= 0:
            return True, ""
        est = self.cost(spec, est_in, est_out)
        if est is None:
            return (self.settings.allow_unpriced, "price unknown for this model; set JARVIS_PRICES or JARVIS_ALLOW_UNPRICED=1")
        if self.month_spend() + est > b:
            return False, f"monthly budget ${b:.2f} would be exceeded"
        return True, ""

    # ---- selection ------------------------------------------------------
    def candidates(self, profile: TaskProfile) -> list[ModelSpec]:
        specs = [m for p in self.providers.values() if p.available() for m in p.models]
        pref = {"anthropic": 0, "openai": 1, "gemini": 2, "deepseek": 3, "groq": 4, "openrouter": 5, "ollama": 6}

        def key(m):
            pr = self.price(m)
            return (abs(m.tier - profile.tier) + (0.5 if m.tier < profile.tier else 0),  # prefer >= needed tier
                    pr[0] + pr[1] if pr else 1e9, pref.get(m.provider, 9))
        return sorted(specs, key=key)

    async def complete(self, system, messages, profile: TaskProfile, project=None, max_tokens=1024) -> Completion:
        cands = self.candidates(profile)
        if not cands:
            c = await self.offline.complete("offline-stub", system, messages, max_tokens)
            self._record(self.offline.models[0], c, None, project, True, offline=True)
            return c
        est_in = sum(len(m["content"]) for m in messages) // 4 + len(system) // 4
        errors, blocked = [], []
        for spec in cands:
            ok, why = self._budget_ok(spec, est_in, max_tokens)
            if not ok:
                blocked.append(f"{spec.provider}:{spec.id}: {why}")
                continue
            try:
                c = await self.providers[spec.provider].complete(spec.id, system, messages, max_tokens)
            except ProviderError as e:
                errors.append(str(e))
                self._record(spec, None, None, project, False, error=str(e))
                continue
            self._record(spec, c, self.cost(spec, c.tokens_in, c.tokens_out), project, True)
            return c
        if blocked and not errors:
            raise RouterError("Blocked by budget policy: " + "; ".join(blocked))
        raise RouterError("All providers failed: " + "; ".join(errors + blocked))

    def _record(self, spec, c, cost, project, ok, offline=False, error=None):
        self.db.execute(
            "INSERT INTO usage(ts,provider,model,tokens_in,tokens_out,cost_usd,project,ok,offline,error) VALUES(?,?,?,?,?,?,?,?,?,?)",
            (time.time(), spec.provider, spec.id, c.tokens_in if c else 0, c.tokens_out if c else 0, cost,
             project, int(ok), int(offline), (error or "")[:300]))

    # ---- verification ---------------------------------------------------
    async def test_provider(self, name: str) -> dict:
        p = self.providers.get(name)
        if not p:
            return {"ok": False, "detail": "unknown provider"}
        if not p.available():
            return {"ok": False, "detail": "no API key or no models configured"}
        spec = p.models[0]
        try:
            c = await p.complete(spec.id, "Reply with the single word OK.", [{"role": "user", "content": "ping"}], 16)
            res = {"ok": True, "detail": f"{spec.id} responded ({c.tokens_in}+{c.tokens_out} tokens)"}
            self._record(spec, c, self.cost(spec, c.tokens_in, c.tokens_out), "_provider_test", True)
        except ProviderError as e:
            res = {"ok": False, "detail": str(e)}
        self.db.execute("INSERT INTO provider_tests(provider,ts,ok,detail) VALUES(?,?,?,?)",
                        (name, time.time(), int(res["ok"]), res["detail"][:300]))
        if self.audit:
            self.audit.log("user", "provider.test", {"provider": name, **res}, ok=res["ok"])
        return res

    def usage_summary(self) -> dict:
        by = self.db.query("SELECT provider,model,COUNT(*) calls,SUM(ok) ok_calls,SUM(tokens_in) tin,SUM(tokens_out) tout,"
                           "SUM(cost_usd) cost,SUM(CASE WHEN cost_usd IS NULL THEN 1 ELSE 0 END) unpriced FROM usage GROUP BY provider,model")
        proj = self.db.query("SELECT COALESCE(project,'-') project,COUNT(*) calls,SUM(tokens_in+tokens_out) tokens,SUM(cost_usd) cost FROM usage GROUP BY project")
        return {"by_model": by, "by_project": proj, "month_spend_usd": self.month_spend(),
                "monthly_budget_usd": self.settings.monthly_budget_usd,
                "note": "Costs are computed only for models with a configured price (JARVIS_PRICES); others show tokens only."}
