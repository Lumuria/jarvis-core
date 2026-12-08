import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from jarvis_core.api import create_app  # noqa: E402
from jarvis_core.config import Settings  # noqa: E402
from jarvis_core.router import Completion, ModelSpec, Provider, ProviderError  # noqa: E402


class Scripted(Provider):
    """Test double standing in for a real LLM provider."""
    name = "scripted"

    def __init__(self, replies=None, tier=2, name="scripted", fail=False):
        super().__init__([ModelSpec(name, f"{name}-m", tier)])
        self.name, self.replies, self.fail, self.calls = name, list(replies or ["ok"]), fail, []

    async def complete(self, model, system, messages, max_tokens):
        self.calls.append((system, messages))
        if self.fail:
            raise ProviderError(f"{self.name}: boom")
        text = self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]
        return Completion(text, 10, 5, self.name, model)


@pytest.fixture
def settings(tmp_path):
    s = Settings(data_dir=tmp_path / "data", sandbox_roots=[tmp_path / "ws"], token="t" * 40)
    s.data_dir.mkdir(); s.sandbox_roots[0].mkdir()
    # test providers stand in for providers the user has declared free; billing-guard tests clear this set
    s.free_providers = {"scripted", "cheap", "strong", "anthropic", "openai", "gemini", "a", "b", "primary", "backup"}
    return s


@pytest.fixture
def make_app(settings):
    def _make(providers=None):
        app = create_app(settings, providers if providers is not None else [])
        c = TestClient(app, headers={"Authorization": "Bearer " + settings.token})
        return app, c
    return _make


@pytest.fixture(autouse=True)
def _no_retry_sleep(monkeypatch):
    """Provider retry backoff would only slow the suite down; tests that check retries set their own delays."""
    from jarvis_core import router
    monkeypatch.setattr(router._HttpProvider, "RETRY_DELAYS", (0, 0))
