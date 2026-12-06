import re
from pathlib import Path

from fastapi.testclient import TestClient

from jarvis_core.api import create_app
from jarvis_core.version import VERSION

ROOT = Path(__file__).resolve().parent.parent


def test_version_is_semver_and_matches_changelog_and_web_edition():
    assert re.fullmatch(r"\d+\.\d+\.\d+", VERSION)
    assert re.search(r"^## " + re.escape(VERSION) + r" ", (ROOT / "CHANGELOG.md").read_text(encoding="utf-8"), re.M)
    assert "v" + VERSION in (ROOT / "web" / "jarvis-web.html").read_text(encoding="utf-8")


def test_version_is_reported_by_the_api(settings):
    app = create_app(settings, [])
    c = TestClient(app, headers={"Authorization": "Bearer " + settings.token})
    assert TestClient(app).get("/api/health").json()["version"] == VERSION
    assert c.get("/api/status").json()["version"] == VERSION
