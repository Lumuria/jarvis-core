"""Credential storage tests.

Windows DPAPI is exercised ONLY by tests marked `windows_only`, which call the real Windows API and are skipped elsewhere
(they run on the GitHub Actions windows-latest runner). Everything else tests the store/migration LOGIC using the
non-Windows development backend and makes no claim about DPAPI."""
import json
import os
import time

import pytest
from fastapi.testclient import TestClient

from jarvis_core.api import build_providers, create_app
from jarvis_core.config import Settings
from jarvis_core.secrets_store import ENTROPY, PlainDevBackend, SecretStore, default_backend

KEY = "gsk_" + "A1b2C3d4" * 6
KEY2 = "gsk_" + "Z9y8X7w6" * 6
windows_only = pytest.mark.skipif(os.name != "nt", reason="uses the real Windows DPAPI")


def fresh(tmp_path):
    s = Settings(data_dir=tmp_path / "d", sandbox_roots=[tmp_path / "w"], token="t" * 40)
    s.data_dir.mkdir(); s.sandbox_roots[0].mkdir()
    return s


def reload(s):
    s2 = Settings(data_dir=s.data_dir, sandbox_roots=s.sandbox_roots, token=s.token)
    s2.apply_saved_providers()
    return s2


def write_legacy(s, **keys):
    s.provider_file.write_text(json.dumps({n: {"key": k, "models": [["m", 1]], "free": True} for n, k in keys.items()}), encoding="utf-8")


# ---------------------------------------------------------------- store logic (any OS)
def test_roundtrip_replace_delete_and_restart(tmp_path):
    st = SecretStore(tmp_path)
    assert st.get("groq") == (None, "missing")
    st.set("groq", KEY); assert st.get("groq") == (KEY, "ok")
    st.set("groq", KEY2); assert SecretStore(tmp_path).get("groq") == (KEY2, "ok")      # replacement persists across restart
    assert st.delete("groq") is True and st.delete("groq") is False
    assert SecretStore(tmp_path).get("groq") == (None, "missing")
    assert KEY2 not in (tmp_path / "secrets.dat").read_text(encoding="utf-8")            # deleted value gone from the file


def test_default_backend_matches_os_and_is_labelled_honestly(tmp_path):
    st = SecretStore(tmp_path); i = st.info()
    if os.name == "nt":
        assert i["encrypted"] is True and "dpapi" in i["backend"]
    else:
        assert i["encrypted"] is False and "NOT encrypted" in i["protection"] and "dpapi" not in i["protection"].lower().replace("not", "")


def test_corrupted_file_is_set_aside_not_crashing(tmp_path):
    (tmp_path / "secrets.dat").write_text("{ this is not json", encoding="utf-8")
    st = SecretStore(tmp_path)
    assert st.get("groq") == (None, "missing") and st.problem and list(tmp_path.glob("secrets.dat.corrupt-*"))
    st.set("groq", KEY); assert SecretStore(tmp_path).get("groq")[0] == KEY            # usable again afterwards


def test_wrong_structure_and_other_backend_set_aside(tmp_path):
    (tmp_path / "secrets.dat").write_text(json.dumps({"version": 1, "backend": "some-other", "entries": {"groq": "x"}}), encoding="utf-8")
    st = SecretStore(tmp_path); assert st.get("groq")[1] == "missing" and st.problem


class Exploding(PlainDevBackend):
    name = "plaintext-dev"
    def decrypt(self, blob): raise RuntimeError("cannot decrypt")


def test_undecryptable_entry_reported_unreadable_never_raises(tmp_path):
    SecretStore(tmp_path, PlainDevBackend()).set("groq", KEY)
    st = SecretStore(tmp_path, Exploding())
    assert st.get("groq") == (None, "unreadable")


def test_unreadable_key_gives_safe_state_and_no_crash(tmp_path, monkeypatch):
    s = fresh(tmp_path); s.save_provider("groq", KEY, [("m", 1)], True)
    monkeypatch.setattr("jarvis_core.secrets_store.SecretStore.get", lambda self, n: (None, "unreadable") if n == "groq" else (None, "missing"))
    s2 = reload(s)
    assert s2.groq_key == "" and s2.key_status["groq"] == "unreadable"
    app = create_app(s2, build_providers(s2)); c = TestClient(app, headers={"Authorization": "Bearer " + s2.token})
    v = {p["name"]: p for p in c.get("/api/settings/providers").json()}["groq"]
    assert v["state"] == "NOT_CONFIGURED" and "cannot be decrypted" in v["state_detail"] and v["key_unreadable"] and not v["has_key"]
    assert c.post("/api/chat", json={"message": "hi"}).status_code == 200            # app keeps working (local assistant)


def test_save_never_writes_plaintext_next_to_store(tmp_path):
    s = fresh(tmp_path); s.save_provider("groq", KEY, [("m", 1)], True)
    assert KEY not in s.provider_file.read_text(encoding="utf-8")
    assert reload(s).groq_key == KEY


# ---------------------------------------------------------------- migration (atomic + recoverable)
def test_migration_preserves_keys_and_removes_plaintext(tmp_path):
    s = fresh(tmp_path); write_legacy(s, groq=KEY, openai=KEY2)
    s2 = reload(s)
    assert (s2.groq_key, s2.openai_key) == (KEY, KEY2) and s2.migration_error is None
    assert s2.key_source["groq"] == "saved" and "groq" in s2.free_providers and s2.groq_models == [("m", 1)]   # metadata preserved
    assert KEY not in s.provider_file.read_text(encoding="utf-8") and KEY2 not in s.provider_file.read_text(encoding="utf-8")
    s3 = reload(s); assert s3.groq_key == KEY                                        # second start: nothing to migrate, still works


def test_migration_is_idempotent(tmp_path):
    s = fresh(tmp_path); write_legacy(s, groq=KEY)
    assert s.migrate_legacy_keys() == ["groq"] and s.migrate_legacy_keys() == []


def test_crash_before_store_write_leaves_plaintext_intact_and_recovers(tmp_path, monkeypatch):
    s = fresh(tmp_path); write_legacy(s, groq=KEY)
    def boom(self, name, value): raise OSError("power cut")
    monkeypatch.setattr(SecretStore, "set", boom)
    s2 = reload(s)
    assert s2.migration_error and s2.groq_key == KEY and s2.key_source["groq"] == "saved-legacy"   # no key lost this session
    assert KEY in s.provider_file.read_text(encoding="utf-8")                                      # plaintext untouched
    monkeypatch.undo()
    s3 = reload(s)                                                                                  # next start finishes the job
    assert s3.groq_key == KEY and s3.migration_error is None and KEY not in s.provider_file.read_text(encoding="utf-8")


def test_crash_after_store_write_before_cleanup_recovers(tmp_path, monkeypatch):
    s = fresh(tmp_path); write_legacy(s, groq=KEY)
    def boom(self, d): raise OSError("power cut before cleanup")
    monkeypatch.setattr(Settings, "_write_saved", boom)
    reload(s)
    assert KEY in s.provider_file.read_text(encoding="utf-8") and SecretStore(s.data_dir).get("groq")[0] == KEY   # both copies exist
    monkeypatch.undo()
    s3 = reload(s)
    assert s3.groq_key == KEY and KEY not in s.provider_file.read_text(encoding="utf-8")


def test_half_written_temp_file_is_ignored(tmp_path):
    s = fresh(tmp_path); write_legacy(s, groq=KEY)
    (s.data_dir / "secrets.tmp").write_text('{"half', encoding="utf-8")                              # leftover from an interrupted write
    assert reload(s).groq_key == KEY


def test_verification_failure_keeps_plaintext(tmp_path, monkeypatch):
    s = fresh(tmp_path); write_legacy(s, groq=KEY)
    monkeypatch.setattr(SecretStore, "get", lambda self, n: ("something-else", "ok"))
    s2 = reload(s)
    assert s2.migration_error and "verification" in s2.migration_error and KEY in s.provider_file.read_text(encoding="utf-8")


# ---------------------------------------------------------------- API: no leaks, rotation, deletion
class Net:
    def __init__(self, ok=True): self.ok, self.calls = ok, 0
    @property
    def transport(self):
        import httpx
        def h(r):
            self.calls += 1
            if not self.ok or r.headers.get("authorization", "").endswith(KEY2) is False and r.headers["authorization"].endswith(KEY2 + "x"):
                return httpx.Response(401, json={"error": {"message": "invalid api key"}})
            return httpx.Response(200, json={"choices": [{"message": {"content": "OK"}}], "usage": {"prompt_tokens": 1, "completion_tokens": 1}})
        return httpx.MockTransport(h)


def api(s, net=None):
    app = create_app(s, build_providers(s, (net or Net()).transport))
    return app, TestClient(app, headers={"Authorization": "Bearer " + s.token})


def test_key_never_in_responses_logs_db_or_backups(tmp_path):
    s = fresh(tmp_path); s.free_providers.add("groq"); app, c = api(s)
    c.post("/api/settings/providers/groq", json={"api_key": KEY, "models": "m:1"})
    c.post("/api/providers/groq/test"); c.post("/api/chat", json={"message": "hello"}); c.post("/api/backups")
    for path in ["/api/status", "/api/settings/providers", "/api/security/credentials", "/api/audit?limit=500", "/api/usage", "/api/backups", "/api/memory/export", "/api/requirements"]:
        assert KEY not in c.get(path).text, path
    assert KEY not in json.dumps(app.audit.list(500))
    for f in (s.data_dir / "backups").iterdir():
        assert KEY.encode() not in f.read_bytes(), f.name                       # backups carry no key (and no secrets.dat)
    assert not list((s.data_dir / "backups").glob("secrets*"))
    db = s.db_path.read_bytes() + (s.data_dir / (s.db_path.name + "-wal")).read_bytes() if (s.data_dir / (s.db_path.name + "-wal")).exists() else s.db_path.read_bytes()
    assert KEY.encode() not in db                                               # not in SQLite either


def test_memory_refuses_to_store_the_key(tmp_path):
    s = fresh(tmp_path); app, c = api(s)
    r = c.post("/api/memory", json={"content": f"my groq key is {KEY}", "category": "general"})
    assert r.status_code >= 400 and app.memory.stats()["total"] == 0


def test_rotation_success_replaces_key(tmp_path):
    s = fresh(tmp_path); s.free_providers.add("groq"); app, c = api(s)
    c.post("/api/settings/providers/groq", json={"api_key": KEY, "models": "m:1"})
    r = c.post("/api/settings/providers/groq/rotate", json={"api_key": KEY2}).json()
    assert r["ok"] and not r["rolled_back"] and reload(s).groq_key == KEY2
    assert KEY not in (s.data_dir / "secrets.dat").read_text(encoding="utf-8") or os.name == "nt"


def test_rotation_failure_rolls_back_to_old_key(tmp_path):
    s = fresh(tmp_path); s.free_providers.add("groq")
    import httpx
    def h(r):
        return httpx.Response(200 if r.headers["authorization"].endswith(KEY) else 401,
                              json={"choices": [{"message": {"content": "OK"}}], "usage": {"prompt_tokens": 1, "completion_tokens": 1}, "error": {"message": "invalid api key"}})
    app = create_app(s, build_providers(s, httpx.MockTransport(h))); c = TestClient(app, headers={"Authorization": "Bearer " + s.token})
    c.post("/api/settings/providers/groq", json={"api_key": KEY, "models": "m:1"})
    r = c.post("/api/settings/providers/groq/rotate", json={"api_key": KEY2}).json()
    assert r["ok"] is False and r["rolled_back"] is True
    assert reload(s).groq_key == KEY and s.groq_key == KEY                       # old key restored in storage and live


def test_rotation_validation_and_env_keys_protected(tmp_path):
    s = fresh(tmp_path); app, c = api(s)
    assert c.post("/api/settings/providers/groq/rotate", json={"api_key": "short"}).status_code == 422
    s.groq_key = KEY; s.key_source["groq"] = "env"
    assert c.post("/api/settings/providers/groq/rotate", json={"api_key": KEY2}).status_code == 409


def test_delete_removes_key_everywhere_and_survives_restart(tmp_path):
    s = fresh(tmp_path); app, c = api(s)
    c.post("/api/settings/providers/groq", json={"api_key": KEY, "models": "m:1"})
    assert c.delete("/api/settings/providers/groq").json()["has_key"] is False
    s2 = reload(s)
    assert s2.groq_key == "" and KEY not in (s.data_dir / "secrets.dat").read_text(encoding="utf-8") and KEY not in s.provider_file.read_text(encoding="utf-8")


def test_credentials_endpoint_reports_protection_honestly(tmp_path):
    s = fresh(tmp_path); app, c = api(s)
    j = c.get("/api/security/credentials").json()
    assert j["encrypted"] is (os.name == "nt") and ("windows-dpapi" in j["protection"]) is (os.name == "nt")
    assert c.post("/api/settings/providers/groq", json={"api_key": "x" * 5}).status_code == 422


# ---------------------------------------------------------------- REAL Windows DPAPI (CI windows-latest only)
@windows_only
def test_dpapi_roundtrip_ciphertext_differs_and_no_plaintext_on_disk(tmp_path):
    st = SecretStore(tmp_path); assert st.info()["backend"] == "dpapi" and st.info()["encrypted"]
    st.set("groq", KEY)
    raw = (tmp_path / "secrets.dat").read_bytes()
    assert KEY.encode() not in raw and KEY.encode("utf-16-le") not in raw and b"A1b2C3d4" not in raw
    assert SecretStore(tmp_path).get("groq") == (KEY, "ok")                          # restart persistence, real decryption
    st.set("groq", "é" + KEY2); assert SecretStore(tmp_path).get("groq")[0] == "é" + KEY2     # unicode survives


@windows_only
def test_dpapi_blob_is_randomised_per_encryption(tmp_path):
    b = default_backend(); assert b.encrypt(KEY) != b.encrypt(KEY)


@windows_only
def test_dpapi_tampered_blob_is_unreadable(tmp_path):
    import base64
    st = SecretStore(tmp_path); st.set("groq", KEY)
    d = json.loads((tmp_path / "secrets.dat").read_text(encoding="utf-8"))
    raw = bytearray(base64.b64decode(d["entries"]["groq"])); raw[len(raw) // 2] ^= 0xFF
    d["entries"]["groq"] = base64.b64encode(bytes(raw)).decode()
    (tmp_path / "secrets.dat").write_text(json.dumps(d), encoding="utf-8")
    assert SecretStore(tmp_path).get("groq") == (None, "unreadable")
    d["entries"]["groq"] = "!!!not base64!!!"; (tmp_path / "secrets.dat").write_text(json.dumps(d), encoding="utf-8")
    assert SecretStore(tmp_path).get("groq") == (None, "unreadable")


@windows_only
def test_dpapi_wrong_application_entropy_cannot_decrypt(tmp_path):
    """Different application context (entropy) must fail. NOTE: this is NOT the cross-user test; that runs in the CI wrong-user step."""
    from jarvis_core.secrets_store import DpapiBackend
    blob = DpapiBackend().encrypt(KEY)
    with pytest.raises(Exception):
        DpapiBackend(entropy=b"another-app").decrypt(blob)


@windows_only
def test_dpapi_migration_end_to_end(tmp_path):
    s = fresh(tmp_path); write_legacy(s, groq=KEY)
    s2 = reload(s)
    assert s2.groq_key == KEY and s2.migration_error is None
    assert KEY.encode() not in (s.data_dir / "secrets.dat").read_bytes() and KEY not in s.provider_file.read_text(encoding="utf-8")
    assert reload(s).groq_key == KEY


@windows_only
def test_dpapi_full_api_flow_no_leaks(tmp_path):
    s = fresh(tmp_path); s.free_providers.add("groq"); app, c = api(s)
    c.post("/api/settings/providers/groq", json={"api_key": KEY, "models": "m:1"})
    assert c.get("/api/security/credentials").json()["protection"].startswith("windows-dpapi")
    for f in s.data_dir.rglob("*"):
        if f.is_file() and f.suffix != ".db" and "wal" not in f.name and "shm" not in f.name:
            assert KEY.encode() not in f.read_bytes(), f.name
    assert reload(s).groq_key == KEY


@pytest.mark.parametrize("secret", ["gsk_" + "a" * 30, "xai-" + "b" * 30, "github_pat_" + "c" * 30, "ghp_" + "d" * 30, "sk-or-v1-" + "e" * 30, "sk-ant-api03-" + "f" * 30, "AIza" + "g" * 35])
def test_secret_detector_covers_all_supported_providers(secret):
    from jarvis_core.redact import contains_secret, redact_text
    assert contains_secret("key: " + secret) and secret not in redact_text("x " + secret + " y")
