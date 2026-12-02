"""Environment-driven settings. No secrets are hard-coded; the admin token is generated on first run."""
from __future__ import annotations
import json
import os
import secrets
import sys
from dataclasses import dataclass, field
from pathlib import Path


def _models(env: str) -> list[tuple[str, int]]:
    """Parse 'model-id:tier,model-id:tier' (tier 1=fast/cheap, 2=balanced, 3=strongest)."""
    out = []
    for part in os.environ.get(env, "").split(","):
        part = part.strip()
        if part:
            mid, _, tier = part.rpartition(":")
            if mid and tier.isdigit() and 1 <= int(tier) <= 3:
                out.append((mid, int(tier)))
    return out


@dataclass
class Settings:
    data_dir: Path
    sandbox_roots: list[Path]
    host: str = "127.0.0.1"
    port: int = 8765
    token: str = ""
    monthly_budget_usd: float = 0.0          # 0 = no cap configured
    allow_unpriced: bool = False             # allow models with unknown price while a budget is set
    prices: dict = field(default_factory=dict)   # "provider:model" -> [usd_per_mtok_in, usd_per_mtok_out]
    anthropic_key: str = ""
    openai_key: str = ""
    gemini_key: str = ""
    anthropic_models: list = field(default_factory=lambda: [("claude-haiku-5-5", 1), ("claude-sonnet-5-5", 2), ("claude-opus-5-5", 3)])
    openai_models: list = field(default_factory=list)   # must be configured explicitly (not verified here)
    gemini_models: list = field(default_factory=list)
    anthropic_base: str = "https://api.anthropic.com"
    openai_base: str = "https://api.openai.com"
    gemini_base: str = "https://generativelanguage.googleapis.com"
    approval_ttl_s: int = 900
    rate_limit_per_min: int = 240
    whatsapp_number: str = ""                # reserved for Phase 4; unused today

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
        s.allow_unpriced = os.environ.get("JARVIS_ALLOW_UNPRICED", "") == "1"
        s.prices = json.loads(os.environ.get("JARVIS_PRICES", "{}"))
        s.anthropic_key = os.environ.get("JARVIS_ANTHROPIC_API_KEY", "")
        s.openai_key = os.environ.get("JARVIS_OPENAI_API_KEY", "")
        s.gemini_key = os.environ.get("JARVIS_GEMINI_API_KEY", "")
        if _models("JARVIS_ANTHROPIC_MODELS"):
            s.anthropic_models = _models("JARVIS_ANTHROPIC_MODELS")
        s.openai_models = _models("JARVIS_OPENAI_MODELS")
        s.gemini_models = _models("JARVIS_GEMINI_MODELS")
        s.whatsapp_number = os.environ.get("JARVIS_WHATSAPP_NUMBER", "")
        s.token = os.environ.get("JARVIS_TOKEN", "") or s.load_or_create_token()
        return s

    def load_or_create_token(self) -> str:
        p = self.data_dir / "admin.token"
        if p.exists():
            return p.read_text(encoding="utf-8").strip()
        tok = secrets.token_urlsafe(32)
        fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(tok)
        return tok
