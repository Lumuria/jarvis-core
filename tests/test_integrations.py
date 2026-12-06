"""Slice 12 - n8n + WhatsApp Business.
REAL: HMAC signing/verification, replay protection, allow-list, dedupe, outbox retry against a real local HTTP server (stands in for n8n),
credential-store secrets, billing guard. SIMULATED (httpx.MockTransport): Meta's Graph API. NOT VERIFIED: anything against Meta or a real n8n."""
import hashlib
import hmac
import http.server
import json
import threading
import time

import httpx
import pytest
from fastapi.testclient import TestClient

from jarvis_core.api import create_app
from jarvis_core.integrations import sign
from tests.conftest import Scripted

OWNER = "963912345678"
APP_SECRET = "meta-app-secret-xyz"


def mk(settings, providers=None):
    app = create_app(settings, providers or [])
    return app, TestClient(app, headers={"Authorization": "Bearer " + settings.token})


def wa_setup(app, c, sent):
    def handler(req: httpx.Request):
        sent.append((req.url.path, json.loads(req.content), req.headers.get("authorization")))
        return httpx.Response(200, json={"messages": [{"id": "wamid.out"}]})
    app.integrations.transport = httpx.MockTransport(handler)
    for n, v in (("wa_token", "EAAG-test-token-123"), ("wa_app_secret", APP_SECRET), ("wa_verify_token", "verify-me-123")):
        assert c.put(f"/api/integrations/secrets/{n}", json={"value": v}).status_code == 200
    r = c.put("/api/integrations/whatsapp", json={"phone_number_id": "109876543210", "owner_numbers": ["+963 912 345 678"], "enabled": True})
    assert r.status_code == 200, r.text


def wa_payload(text, sender=OWNER, mid="wamid.1", typ="text"):
    m = {"id": mid, "from": sender, "type": typ}
    if typ == "text":
        m["text"] = {"body": text}
    return {"object": "whatsapp_business_account", "entry": [{"changes": [{"value": {"messages": [m]}}]}]}


def wa_post(client, payload, secret=APP_SECRET, sig=None):
    body = json.dumps(payload).encode()
    h = {"X-Hub-Signature-256": sig or "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest(), "Content-Type": "application/json"}
    return client.post("/webhook/whatsapp", content=body, headers=h)


# ------------------------------------------------------------------ WhatsApp
def test_whatsapp_webhook_verification_handshake(settings):
    app, c = mk(settings); wa_setup(app, c, [])
    anon = TestClient(app)
    r = anon.get("/webhook/whatsapp", params={"hub.mode": "subscribe", "hub.verify_token": "verify-me-123", "hub.challenge": "CH123"})
    assert r.status_code == 200 and r.text == "CH123"
    assert anon.get("/webhook/whatsapp", params={"hub.mode": "subscribe", "hub.verify_token": "wrong", "hub.challenge": "x"}).status_code == 403
    assert app.integrations.cfg()["whatsapp"]["webhook_verified"] is True


def test_signature_required_and_bad_signature_never_reaches_the_brain(settings):
    prov = Scripted(["should not run"]); app, c = mk(settings, [prov]); sent = []; wa_setup(app, c, sent)
    anon = TestClient(app)
    assert wa_post(anon, wa_payload("hi"), secret="wrong-secret").status_code == 403
    assert anon.post("/webhook/whatsapp", json=wa_payload("hi")).status_code == 403        # no signature at all
    assert sent == [] and prov.calls == []
    assert any(a["action"] == "whatsapp.bad_signature" for a in app.audit.list(20))


def test_owner_message_gets_a_reply_via_graph_api_and_secrets_stay_out(settings):
    app, c = mk(settings); sent = []; wa_setup(app, c, sent)
    anon = TestClient(app)
    r = wa_post(anon, wa_payload("what time is it"))
    assert r.status_code == 200
    assert len(sent) == 1 and sent[0][0].endswith("/109876543210/messages") and sent[0][1]["to"] == OWNER
    assert sent[0][1]["messaging_product"] == "whatsapp" and "clock" in sent[0][1]["text"]["body"].lower()
    assert sent[0][2] == "Bearer EAAG-test-token-123"
    blob = str(app.audit.list(100)) + str(app.integrations.log(100)) + str(c.get("/api/integrations").json()) + app.integrations.file.read_text()
    assert "EAAG-test-token-123" not in blob and APP_SECRET not in blob and "verify-me-123" not in blob and OWNER not in str(c.get("/api/integrations").json())


def test_unknown_sender_is_ignored_silently(settings):
    app, c = mk(settings); sent = []; wa_setup(app, c, sent)
    assert wa_post(TestClient(app), wa_payload("hello", sender="15551234567")).status_code == 200
    assert sent == []
    assert any(a["action"] == "whatsapp.ignored_sender" and not a["ok"] for a in app.audit.list(30))


def test_meta_retries_are_deduplicated(settings):
    app, c = mk(settings); sent = []; wa_setup(app, c, sent)
    anon = TestClient(app)
    wa_post(anon, wa_payload("what time is it", mid="wamid.same")); wa_post(anon, wa_payload("what time is it", mid="wamid.same"))
    assert len(sent) == 1


def test_non_text_and_approval_requests_are_handled_safely(settings):
    tool = '```jarvis-tool\n{"tool": "fs_write", "args": {"path": "w.txt", "content": "x"}}\n```'
    prov = Scripted([tool]); app, c = mk(settings, [prov]); sent = []; wa_setup(app, c, sent)
    anon = TestClient(app)
    wa_post(anon, wa_payload("", typ="image", mid="m1"))
    assert "only handle text" in sent[-1][1]["text"]["body"]
    wa_post(anon, wa_payload("please write the file w.txt with x", mid="m2"))
    assert "approve it in the JARVIS dashboard" in sent[-1][1]["text"]["body"]
    assert not (settings.sandbox_roots[0] / "w.txt").exists()                # nothing executed
    pend = app.executor.list_approvals("pending")
    assert len(pend) == 1
    wa_post(anon, wa_payload(f"APPROVE {pend[0]['id']}", mid="m3"))           # trying to approve over WhatsApp
    assert app.executor.list_approvals("pending")[0]["status"] == "pending" and not (settings.sandbox_roots[0] / "w.txt").exists()


def test_proactive_whatsapp_is_blocked_by_free_only_guard_outside_window(settings):
    app, c = mk(settings); sent = []; wa_setup(app, c, sent)
    c.put("/api/integrations/whatsapp", json={"phone_number_id": "109876543210", "owner_numbers": [OWNER], "enabled": True, "forward_alerts": True})
    r = c.post("/api/integrations/whatsapp/test")
    assert r.status_code == 409 and "no free window" in r.json()["detail"] and sent == []
    app.integrations.on_notification("alert", "NAS is DOWN", "x")                       # forwarded alert, no window
    assert sent == [] and any("free-only billing guard" in l["detail"] for l in app.integrations.log(10))
    wa_post(TestClient(app), wa_payload("hello", mid="open-window"))                    # owner writes first -> 24 h free window
    n = len(sent)
    app.integrations.on_notification("alert", "NAS is DOWN", "x")
    assert len(sent) == n + 1 and "NAS is DOWN" in sent[-1][1]["text"]["body"]
    assert c.post("/api/integrations/whatsapp/test").status_code == 200


def test_paid_mode_requires_env_flags_not_the_api(settings):
    app, c = mk(settings); sent = []; wa_setup(app, c, sent)
    assert not settings.allow_paid
    settings.allow_paid, settings.billing_mode = True, "paid_allowed"                    # (only env can do this in real life)
    app.integrations.wa_send(OWNER, "proactive", proactive=True)
    assert len(sent) == 1


def test_state_is_honest_until_real_success(settings):
    app, c = mk(settings)
    assert c.get("/api/integrations").json()["whatsapp"]["state"] == "not_configured"
    sent = []; wa_setup(app, c, sent)
    assert c.get("/api/integrations").json()["whatsapp"]["state"] == "configured_untested"
    anon = TestClient(app)
    anon.get("/webhook/whatsapp", params={"hub.mode": "subscribe", "hub.verify_token": "verify-me-123", "hub.challenge": "c"})
    wa_post(anon, wa_payload("what time is it"))
    assert c.get("/api/integrations").json()["whatsapp"]["state"] == "connected"        # only after verify + a successful send


def test_config_validation_and_auth(settings):
    app, c = mk(settings)
    assert c.put("/api/integrations/whatsapp", json={"phone_number_id": "abc", "owner_numbers": [], "enabled": True}).status_code == 422
    assert c.put("/api/integrations/whatsapp", json={"phone_number_id": "12345", "owner_numbers": ["12"], "enabled": True}).status_code == 422
    assert c.put("/api/integrations/secrets/evil_name", json={"value": "x"}).status_code == 422
    assert c.put("/api/integrations/secrets/wa_token", json={"value": "has space"}).status_code == 422
    anon = TestClient(app)
    for m, u in [("get", "/api/integrations"), ("put", "/api/integrations/secrets/wa_token"), ("post", "/api/integrations/n8n/test")]:
        assert getattr(anon, m)(u).status_code in (401, 403, 405, 422)
    assert anon.get("/api/integrations").status_code in (401, 403)


# ------------------------------------------------------------------ n8n
class Receiver(http.server.BaseHTTPRequestHandler):
    got, secret, fail = [], "", 0
    def do_POST(self):
        n = int(self.headers["Content-Length"]); body = self.rfile.read(n)
        ok = hmac.compare_digest(sign(Receiver.secret, self.headers["X-Jarvis-Timestamp"], body), self.headers["X-Jarvis-Signature"])
        if Receiver.fail > 0:
            Receiver.fail -= 1; self.send_response(503); self.end_headers(); return
        Receiver.got.append((ok, json.loads(body)))
        self.send_response(200 if ok else 401); self.end_headers()
    def log_message(self, *a):
        pass


@pytest.fixture
def n8n_server():
    Receiver.got, Receiver.fail = [], 0
    srv = http.server.HTTPServer(("127.0.0.1", 0), Receiver)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield srv, f"http://127.0.0.1:{srv.server_address[1]}/webhook/test"
    srv.shutdown()


def n8n_setup(c, url, events=("alert", "recovery", "test")):
    secret = c.post("/api/integrations/n8n/generate-secret").json()["secret"]
    Receiver.secret = secret
    assert c.put("/api/integrations/n8n", json={"out_url": url, "enabled": True, "events": list(events)}).status_code == 200
    return secret


def test_outbound_events_are_delivered_signed_to_a_real_http_receiver(settings, n8n_server):
    _, url = n8n_server
    app, c = mk(settings); n8n_setup(c, url)
    r = c.post("/api/integrations/n8n/test")
    assert r.status_code == 200 and r.json()["ok"] is True
    ok, body = Receiver.got[0]
    assert ok is True and body["event"] == "test"
    cid = c.post("/api/monitor/checks", json={"name": "NAS", "kind": "tcp", "target": "127.0.0.1", "port": 1}).json()["id"]
    c.post(f"/api/monitor/checks/{cid}/run"); c.post(f"/api/monitor/checks/{cid}/run")       # real monitor alert -> event
    app.integrations.process_outbox()
    assert [b["event"] for _, b in Receiver.got][-1] == "alert" and "NAS is DOWN" in Receiver.got[-1][1]["data"]["title"]
    assert c.get("/api/integrations").json()["n8n"]["state"] == "connected"


def test_outbox_retries_with_backoff_then_succeeds_and_then_gives_up(settings, n8n_server):
    _, url = n8n_server
    app, c = mk(settings); n8n_setup(c, url)
    Receiver.fail = 2
    app.integrations.emit("alert", {"title": "x", "body": "y"})
    t = time.time()
    assert app.integrations.process_outbox(t) == 1 and Receiver.got == []                  # 503, retry scheduled
    assert app.integrations.process_outbox(t + 2) == 1 and Receiver.got == []             # 503 again
    assert app.integrations.process_outbox(t + 3) == 0                                      # backoff not elapsed
    assert app.integrations.process_outbox(t + 10) == 1 and len(Receiver.got) == 1         # delivered
    Receiver.fail = 99
    app.integrations.emit("alert", {"title": "z"})
    for k in range(6):
        app.integrations.process_outbox(t + 100 + k * 60)
    assert app.db.one("SELECT status FROM integration_outbox ORDER BY id DESC LIMIT 1")["status"] == "failed"


def test_disabled_or_unlisted_events_are_not_sent(settings, n8n_server):
    _, url = n8n_server
    app, c = mk(settings); n8n_setup(c, url, events=("alert",))
    app.integrations.emit("reminder", {"title": "x"})
    assert app.db.one("SELECT COUNT(*) n FROM integration_outbox")["n"] == 0


def n8n_call(client, secret, payload, ts=None, sig=None):
    body = json.dumps(payload).encode(); ts = ts or str(int(time.time()))
    return client.post("/hooks/n8n", content=body, headers={"X-Jarvis-Timestamp": ts, "X-Jarvis-Signature": sig or sign(secret, ts, body)})


def test_inbound_actions_work_with_valid_signature(settings):
    app, c = mk(settings); secret = c.post("/api/integrations/n8n/generate-secret").json()["secret"]
    anon = TestClient(app)
    assert n8n_call(anon, secret, {"action": "notify", "title": "Backup done", "body": "ok"}).json() == {"ok": True}
    assert any(n["kind"] == "automation" and n["title"] == "Backup done" for n in app.scheduler.notifications(False))
    r = n8n_call(anon, secret, {"action": "remember", "content": "Invoice 77 was paid by Acme"}).json()
    assert r["ok"] and app.memory.search("Acme")
    assert n8n_call(anon, secret, {"action": "task_add", "title": "Call the vendor", "project": "Ops"}).json()["ok"]
    assert app.db.one("SELECT title FROM tasks WHERE project='Ops'")["title"] == "Call the vendor"
    assert any(a["actor"] == "automation:n8n" for a in app.audit.list(50))


def test_inbound_rejects_bad_signature_old_timestamp_replay_and_unknown_actions(settings):
    app, c = mk(settings); secret = c.post("/api/integrations/n8n/generate-secret").json()["secret"]
    anon = TestClient(app)
    assert n8n_call(anon, "wrong", {"action": "notify", "title": "x"}).status_code == 403
    assert n8n_call(anon, secret, {"action": "notify", "title": "x"}, ts=str(int(time.time()) - 4000), sig=None).status_code == 403
    body = json.dumps({"action": "notify", "title": "once"}).encode(); ts = str(int(time.time())); sig = sign(secret, ts, body)
    h = {"X-Jarvis-Timestamp": ts, "X-Jarvis-Signature": sig}
    assert anon.post("/hooks/n8n", content=body, headers=h).status_code == 200
    assert anon.post("/hooks/n8n", content=body, headers=h).status_code == 403              # replay
    assert n8n_call(anon, secret, {"action": "approve", "id": "x"}).status_code == 422
    assert n8n_call(anon, secret, {"action": "run_tool", "tool": "fs_delete"}).status_code == 422
    assert anon.post("/hooks/n8n", content=b"x" * 300_000, headers=h).status_code == 413
    assert sum(1 for n in app.scheduler.notifications(False) if n["title"] == "once") == 1


def test_inbound_without_configured_secret_is_refused(settings):
    app, c = mk(settings)
    assert n8n_call(TestClient(app), "anything", {"action": "notify"}).status_code == 403


def test_inbound_chat_cannot_approve_or_execute(settings):
    tool = '```jarvis-tool\n{"tool": "fs_write", "args": {"path": "n.txt", "content": "x"}}\n```'
    app, c = mk(settings, [Scripted([tool])]); secret = c.post("/api/integrations/n8n/generate-secret").json()["secret"]
    r = n8n_call(TestClient(app), secret, {"action": "chat", "message": "write n.txt"}).json()
    assert r["pending_approvals"] and not (settings.sandbox_roots[0] / "n.txt").exists()


def test_n8n_url_validation_and_secrets_not_in_config(settings):
    app, c = mk(settings)
    for bad in ["file:///x", "http://u:p@h/", "http://169.254.169.254/x", "ftp://h"]:
        assert c.put("/api/integrations/n8n", json={"out_url": bad, "enabled": True}).status_code == 422
    assert c.put("/api/integrations/n8n", json={"out_url": "http://localhost:5678/webhook/a", "enabled": True, "events": ["bogus"]}).status_code == 422
    s = c.post("/api/integrations/n8n/generate-secret").json()["secret"]
    assert s not in app.integrations.file.read_text() if app.integrations.file.exists() else True
    assert s not in str(app.audit.list(100))
    assert app.integrations.secret("n8n_secret") == s                               # encrypted store, readable by the app only


def test_approval_pending_event_is_emitted(settings, n8n_server):
    _, url = n8n_server
    app, c = mk(settings); n8n_setup(c, url, events=("approval_pending",))
    app.executor.execute("fs_write", {"path": "a.txt", "content": "x"}, source="llm")
    app.integrations.process_outbox()
    assert Receiver.got and Receiver.got[-1][1]["event"] == "approval_pending"


# ------------------------------------------------------------------ tunnel exposure guard
def test_requests_arriving_through_a_proxy_can_only_reach_the_two_webhooks(settings):
    app, c = mk(settings)
    via = {"X-Forwarded-For": "203.0.113.9"}
    anon = TestClient(app)
    for path in ("/", "/api/health", "/api/status", "/api/integrations", "/api/approvals"):
        assert anon.get(path, headers=via).status_code == 404, path
    assert c.get("/api/integrations", headers=via).status_code == 404          # even WITH the right admin token
    assert anon.get("/webhook/whatsapp", headers={"CF-Connecting-IP": "1.2.3.4"}, params={"hub.mode": "subscribe", "hub.verify_token": "x", "hub.challenge": "c"}).status_code in (200, 403)
    assert anon.post("/hooks/n8n", content=b"{}", headers=via).status_code == 403   # reaches the handler (bad signature), not 404
    assert c.get("/api/integrations").status_code == 200                         # direct localhost access unchanged
    assert any(a["action"] == "proxy.blocked" for a in app.audit.list(30))
