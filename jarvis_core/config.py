"""Environment-driven settings. No secrets are hard-coded; the admin token is generated on first run."""
from __future__ import annotations
import json
import os
import secrets
import sys
from dataclasses import dataclass, field
from pathlib import Path


def parse_models(text: str, strict: bool = False) -> list[tuple[str, int]]:
    """Parse 'model-id:tier,model-id:tier' (tier 1=fast/cheap, 2=balanced, 3=strongest)."""
    out = []
    for part in (text or "").split(","):
        part = part.strip()
        if not part:
            continue
        mid, _, tier = part.rpartition(":")
        if mid and tier.isdigit() and 1 <= int(tier) <= 3 and " " not in mid:
            out.append((mid, int(tier)))
        elif strict:
            raise ValueError(f"bad model entry '{part}' (use model-id:tier, tier 1-3)")
    return out


def _models(env: str) -> list[tuple[str, int]]:
    return parse_models(os.environ.get(env, ""))


PROVIDERS = ("anthropic", "openai", "gemini", "deepseek", "openrouter", "groq", "github", "xai", "ollama")


@dataclass
class Settings:
    data_dir: Path
    sandbox_roots: list[Path]
    host: str = "127.0.0.1"
    port: int = 8765
    # Host header allow-list (DNS-rebinding defence). "testserver" is the single-label name used by test clients; it cannot be reached through public DNS.
    allowed_hosts: frozenset = frozenset({"127.0.0.1", "localhost", "::1", "testserver"})
    token: str = ""
    monthly_budget_usd: float = 0.0          # 0 = no cap configured
    mode: str = "hybrid"
    billing_mode: str = "free_only"          # free_only | paid_allowed
    allow_paid: bool = False                 # paid models run only when this is explicitly true
    free_models: set = field(default_factory=set)   # "provider:model" ids YOU declare free (verify on the provider's site)
    disabled_providers: set = field(default_factory=set)
    allow_unpriced: bool = False             # allow models with unknown price while a budget is set
    prices: dict = field(default_factory=dict)   # "provider:model" -> [usd_per_mtok_in, usd_per_mtok_out]
    anthropic_key: str = ""
    openai_key: str = ""
    gemini_key: str = ""
    anthropic_models: list = field(default_factory=lambda: [("claude-haiku-5-5", 1), ("claude-sonnet-5-5", 2), ("claude-opus-5-5", 3)])
    openai_models: list = field(default_factory=list)   # must be configured explicitly (not verified here)
    gemini_models: list = field(default_factory=list)
    deepseek_key: str = ""
    deepseek_models: list = field(default_factory=list)
    openrouter_key: str = ""
    openrouter_models: list = field(default_factory=list)
    groq_key: str = ""
    groq_models: list = field(default_factory=list)
    github_key: str = ""
    github_models: list = field(default_factory=list)
    xai_key: str = ""
    xai_models: list = field(default_factory=list)
    free_providers: set = field(default_factory=set)   # providers YOU declared free for your account (verify on their site)
    ollama_key: str = ""   # Ollama needs no key; field kept for uniformity
    ollama_models: list = field(default_factory=list)
    anthropic_base: str = "https://api.anthropic.com"
    openai_base: str = "https://api.openai.com"
    gemini_base: str = "https://generativelanguage.googleapis.com"
    approval_ttl_s: int = 900
    rate_limit_per_min: int = 240
    whatsapp_number: str = ""                # reserved for Phase 4; unused today
    key_source: dict = field(default_factory=lambda: {n: None for n in PROVIDERS})
    key_status: dict = field(default_factory=dict)       # provider -> "ok" | "unreadable" (saved key exists but cannot be decrypted)
    migration_error: str | None = None
    _store: object = field(default=None, repr=False)

    @property
    def db_path(self) -> Path:
        return self.data_dir / "jarvis.db"

    @classmethod
    def from_env(cls) -> "Settings":
        default_data = (Path(sys.executable).parent / "data") if getattr(sys, "frozen", False) else Path("./data")
        data_dir = Path(os.environ.get("JARVIS_DATA_DIR", str(default_data))).resolve()
        data_dir.mkdir(parents=True, exist_ok=True)
        roots = [Path(p).resolve() for p in os.environ.get("JARVIS_SANDBOX", str(data_dir / "workspace")).split(os.pathsep) if p]
        for r in roots:
            r.mkdir(parents=True, exist_ok=True)
        s = cls(data_dir=data_dir, sandbox_roots=roots)
        s.host = os.environ.get("JARVIS_HOST", s.host)
        s.port = int(os.environ.get("JARVIS_PORT", s.port))
        s.monthly_budget_usd = float(os.environ.get("JARVIS_MONTHLY_BUDGET_USD", 0))
        s.mode = os.environ.get("JARVIS_MODE", s.mode)
        s.billing_mode = os.environ.get("JARVIS_BILLING_MODE", s.billing_mode)
        s.allow_paid = os.environ.get("JARVIS_ALLOW_PAID", "false").lower() in ("1", "true", "yes")
        s.free_models = {x.strip() for x in os.environ.get("JARVIS_FREE_MODELS", "").split(",") if x.strip()}
        s.free_providers = {x.strip() for x in os.environ.get("JARVIS_FREE_PROVIDERS", "").split(",") if x.strip()}
        s.disabled_providers = {x.strip() for x in os.environ.get("JARVIS_DISABLED_PROVIDERS", "").split(",") if x.strip()}
        s.allow_unpriced = os.environ.get("JARVIS_ALLOW_UNPRICED", "") == "1"
        s.prices = json.loads(os.environ.get("JARVIS_PRICES", "{}"))
        for n in PROVIDERS:
            setattr(s, f"{n}_key", os.environ.get(f"JARVIS_{n.upper()}_API_KEY", ""))
            m = _models(f"JARVIS_{n.upper()}_MODELS")
            if m:
                setattr(s, f"{n}_models", m)
        s.whatsapp_number = os.environ.get("JARVIS_WHATSAPP_NUMBER", "")
        s.token = os.environ.get("JARVIS_TOKEN", "") or s.load_or_create_token()
        s.key_source = {n: ("env" if getattr(s, f"{n}_key") else None) for n in PROVIDERS}
        s.apply_saved_providers()
        return s

    # ---- provider keys saved from the dashboard (local file, mode 0600; never logged or returned by the API)
    @property
    def provider_file(self) -> Path:
        return self.data_dir / "provider_settings.json"

    def _read_saved(self) -> dict:
        try:
            return json.loads(self.provider_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def _write_saved(self, d: dict):
        tmp = self.provider_file.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(d, f)
        os.replace(tmp, self.provider_file)

    # ---- credentials: DPAPI-encrypted on Windows (see secrets_store.py); metadata (models, free flag) stays in provider_settings.json
    @property
    def secret_store(self):
        if self._store is None:
            from .secrets_store import SecretStore
            self._store = SecretStore(self.data_dir)
        return self._store

    def migrate_legacy_keys(self) -> list[str]:
        """Move plaintext keys from the old provider_settings.json into the secret store.
        Crash-safe order: (1) write+verify every key in the store (each write atomic), (2) only then remove the plaintext copy
        (atomic rewrite). Interrupted at any point -> the next start finds either the plaintext (still intact) or both, and finishes."""
        d = self._read_saved()
        legacy = {n: v["key"] for n, v in d.items() if isinstance(v, dict) and isinstance(v.get("key"), str) and v["key"]}
        if not legacy:
            return []
        store = self.secret_store
        for n, k in legacy.items():
            if store.get(n)[0] != k:
                store.set(n, k)
        for n, k in legacy.items():
            if store.get(n)[0] != k:
                raise RuntimeError("verification of migrated credential failed; plaintext file left untouched")
        for n in legacy:
            d[n].pop("key", None)
        self._write_saved(d)
        return sorted(legacy)

    def apply_saved_providers(self):
        self.migration_error = None
        try:
            self.migrate_legacy_keys()
        except Exception as e:            # never lose a working key because migration failed: keep using the legacy copy this session
            self.migration_error = f"{type(e).__name__}: {e}"[:200]
        saved = self._read_saved()
        for n, v in saved.items():
            if n in PROVIDERS and isinstance(v, dict):
                if v.get("free"):
                    self.free_providers.add(n)
                if v.get("models"):
                    setattr(self, f"{n}_models", [tuple(m) for m in v["models"]])
                if v.get("key") and not getattr(self, f"{n}_key"):       # only present if migration failed
                    setattr(self, f"{n}_key", v["key"]); self.key_source[n] = "saved-legacy"; self.key_status[n] = "ok"
        store = self.secret_store
        for n in PROVIDERS:
            if getattr(self, f"{n}_key"):
                continue
            val, st = store.get(n)
            if st == "ok":
                setattr(self, f"{n}_key", val); self.key_source[n] = "saved"; self.key_status[n] = "ok"
            elif st == "unreadable":
                self.key_status[n] = "unreadable"

    def save_provider(self, name: str, key: str | None, models: list | None, free: bool | None = None):
        d = self._read_saved(); cur = d.get(name, {})
        if key is not None:
            self.secret_store.set(name, key)          # encrypted first; if this raises nothing else changes
            cur.pop("key", None)                      # never keep a plaintext copy next to it
            setattr(self, f"{name}_key", key); self.key_source[name] = "saved"; self.key_status[name] = "ok"
        if models is not None:
            cur["models"] = [list(m) for m in models]
            setattr(self, f"{name}_models", [tuple(m) for m in models])
        if free is not None:
            cur["free"] = bool(free)
            (self.free_providers.add if free else self.free_providers.discard)(name)
        d[name] = cur
        self._write_saved(d)

    def remove_provider_key(self, name: str):
        self.secret_store.delete(name)
        d = self._read_saved()
        if name in d:
            d[name].pop("key", None)
            self._write_saved(d)
        setattr(self, f"{name}_key", ""); self.key_source[name] = None; self.key_status.pop(name, None)

    def load_or_create_token(self) -> str:
        p = self.data_dir / "admin.token"
        if p.exists():
            return p.read_text(encoding="utf-8").strip()
        tok = secrets.token_urlsafe(32)
        fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(tok)
        return tok
