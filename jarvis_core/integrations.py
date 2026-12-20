"""n8n + official WhatsApp Business (Cloud API) integration.

n8n  <->  JARVIS: both directions are plain HTTPS/HTTP webhooks signed with HMAC-SHA256 over "<timestamp>.<body>" using a shared secret
(replay window 5 min + nonce table). Inbound automation can only: notify, remember, add a task, or chat - it can NEVER execute tools or
approve anything. WhatsApp: Meta's official Cloud API only (no unofficial libraries). Meta calls our webhook with X-Hub-Signature-256
(HMAC of the raw body with the app secret); only numbers on YOUR allow-list can talk to JARVIS; approvals can never be granted over WhatsApp.
Billing: replying to a message you sent within 24 h is a free service conversation; JARVIS-initiated messages would need paid templates
and are therefore blocked by the free-only guard unless paid mode was enabled in the environment.
Secrets live in the encrypted credential store, never in the config file, logs or frontend."""
from __future__ import annotations

import hashlib
import hmac
import ipaddress
import json
import re
import secrets as pysecrets
import threading
import time
from urllib.parse import urlsplit

import httpx

from .redact import redact_text

SECRETS = ("n8n_secret", "wa_token", "wa_app_secret", "wa_verify_token")
EVENTS = ("alert", "recovery", "reminder", "reminder_missed", "approval_pending", "test")
REPLAY_S = 300
MAX_BODY = 200_000
GRAPH = "https://graph.facebook.com/v21.0"
FREE_WINDOW_S = 24 * 3600
BACKOFF = (1, 5, 25)


class IntegrationError(ValueError):
    pass


def sign(secret: str, ts: str, body: bytes) -> str:
    return "sha256=" + hmac.new(secret.encode(), ts.encode() + b"." + body, hashlib.sha256).hexdigest()


def _digits(n: str) -> str:
    return re.sub(r"\D", "", n or "")


class Integrations:
    def __init__(self, settings, db, audit, brain, transport=None, clock=time.time):
        self.settings, self.db, self.audit, self.brain, self.transport, self.clock = settings, db, audit, brain, transport, clock
        self.file = settings.data_dir / "integrations.json"
        self._stop, self._thread, self._lock = threading.Event(), None, threading.Lock()
        self.graph_base = GRAPH

    # ------------------------------------------------------------------ config + secrets
    def cfg(self) -> dict:
        try:
            d = json.loads(self.file.read_text(encoding="utf-8"))
            d = d if isinstance(d, dict) else {}
        except (OSError, ValueError):
            d = {}
        d.setdefault("n8n", {"enabled": False, "out_url": "", "events": ["alert", "recovery"]})
        d.setdefault("whatsapp", {"enabled": False, "phone_number_id": "", "owner_numbers": [], "forward_alerts": False, "webhook_verified": False, "last_send": None})
        return d

    def _save(self, d: dict):
        import os
        tmp = self.file.with_suffix(".tmp"); tmp.write_text(json.dumps(d), encoding="utf-8"); os.replace(tmp, self.file)

    def secret(self, name: str) -> str | None:
        v, st = self.settings.secret_store.get(name)
        return v if st == "ok" else None

    def set_secret(self, name: str, value: str):
        if name not in SECRETS:
            raise IntegrationError("unknown secret name")
        if not value or len(value) > 1000 or re.search(r"\s", value):
            raise IntegrationError("value must be non-empty, no spaces, max 1000 chars")
        self.settings.secret_store.set(name, value)
        self.audit.log("user", "integration.secret_set", {"name": name})          # name only, never the value

    def generate_n8n_secret(self) -> str:
        v = pysecrets.token_urlsafe(32)
        self.settings.secret_store.set("n8n_secret", v)
        self.audit.log("user", "integration.secret_generated", {"name": "n8n_secret"})
        return v

    def status(self) -> dict:
        c = self.cfg()
        wa = c["whatsapp"]; need = [n for n in ("wa_token", "wa_app_secret", "wa_verify_token") if not self.secret(n)]
        wa_state = ("not_configured" if need or not wa["phone_number_id"] or not wa["owner_numbers"] else
                    "connected" if (wa.get("last_send") or {}).get("ok") and wa["webhook_verified"] else "configured_untested")
        return {"n8n": {**c["n8n"], "secret_set": bool(self.secret("n8n_secret")),
                        "state": "not_configured" if not (c["n8n"]["out_url"] and self.secret("n8n_secret")) else "configured_untested" if not self._ever("n8n") else "connected"},
                "whatsapp": {**wa, "owner_numbers": [n[:3] + "***" + n[-3:] for n in wa["owner_numbers"]], "missing_secrets": need, "state": wa_state},
                "public_urls": {"whatsapp_webhook": "/webhook/whatsapp", "n8n_inbound": "/hooks/n8n"},
                "note": "Meta and n8n Cloud need a public HTTPS URL for the inbound paths (e.g. a Cloudflare Tunnel to this PC); JARVIS itself only listens on localhost.",
                "billing": "WhatsApp replies inside the 24 h window you open are free; JARVIS-initiated messages need paid templates and are blocked in free-only mode."}

    def _ever(self, ch: str) -> bool:
        return bool(self.db.one("SELECT 1 FROM integration_log WHERE channel=? AND ok=1 AND direction='out' LIMIT 1", (ch,)))

    def set_n8n(self, out_url: str, enabled: bool, events: list[str]):
        if out_url:
            sp = urlsplit(out_url)
            if sp.scheme not in ("http", "https") or not sp.hostname or sp.username or sp.password or len(out_url) > 500:
                raise IntegrationError("n8n URL must be plain http(s) without credentials")
            try:
                ip = ipaddress.ip_address(sp.hostname)
            except ValueError:
                ip = None
            if ip is not None and (ip.is_link_local or ip.is_unspecified):
                raise IntegrationError("link-local/unspecified addresses are not allowed")
            if sp.hostname.lower() in ("metadata.google.internal", "metadata"):
                raise IntegrationError("blocked host")
        bad = [e for e in events if e not in EVENTS]
        if bad:
            raise IntegrationError(f"unknown events: {bad}")
        d = self.cfg(); d["n8n"] = {"enabled": bool(enabled), "out_url": out_url, "events": events}
        self._save(d); self.audit.log("user", "integration.n8n_config", {"enabled": enabled, "events": events})

    def set_whatsapp(self, phone_number_id: str, owner_numbers: list[str], enabled: bool, forward_alerts: bool):
        if phone_number_id and not re.fullmatch(r"\d{5,25}", phone_number_id):
            raise IntegrationError("phone_number_id is the numeric ID from Meta (digits only)")
        nums = list(dict.fromkeys(_digits(n) for n in owner_numbers))
        if any(not 8 <= len(n) <= 15 for n in nums) or len(nums) > 5:
            raise IntegrationError("owner numbers: 1-5 international numbers, 8-15 digits each")
        d = self.cfg(); old = d["whatsapp"]
        d["whatsapp"] = {**old, "enabled": bool(enabled), "phone_number_id": phone_number_id, "owner_numbers": nums, "forward_alerts": bool(forward_alerts)}
        self._save(d); self.audit.log("user", "integration.whatsapp_config", {"enabled": enabled, "numbers": len(nums), "forward_alerts": forward_alerts})

    # ------------------------------------------------------------------ log
    def _log(self, channel, direction, event, ok, detail):
        self.db.execute("INSERT INTO integration_log(ts,channel,direction,event,ok,detail) VALUES(?,?,?,?,?,?)", (self.clock(), channel, direction, event, int(ok), redact_text(str(detail))[:300]))
        self.db.execute("DELETE FROM integration_log WHERE id NOT IN (SELECT id FROM integration_log ORDER BY id DESC LIMIT 500)")

    def log(self, limit=50):
        return self.db.query("SELECT ts,channel,direction,event,ok,detail FROM integration_log ORDER BY id DESC LIMIT ?", (min(limit, 200),))

    # ------------------------------------------------------------------ event fan-out (called by scheduler / monitor / approvals)
    def on_notification(self, kind: str, title: str, body: str):
        try:
            self.emit(kind, {"title": title, "body": body})
            wa = self.cfg()["whatsapp"]
            if wa["enabled"] and wa["forward_alerts"] and kind in ("alert", "recovery", "reminder", "reminder_missed", "brief", "headsup"):
                for n in wa["owner_numbers"]:
                    try:
                        self.wa_send(n, f"JARVIS {kind}: {title} - {body}", proactive=True)
                    except IntegrationError as e:
                        self._log("whatsapp", "out", kind, False, str(e))
        except Exception as e:                                              # an integration must never break the core loop
            self.audit.log("system", "integration.hook_error", {"error": type(e).__name__}, ok=False)

    # ------------------------------------------------------------------ n8n outbound
    def emit(self, event: str, payload: dict):
        n = self.cfg()["n8n"]
        if not (n["enabled"] and n["out_url"] and event in n["events"] and self.secret("n8n_secret")):
            return
        body = json.dumps({"event": event, "ts": self.clock(), "data": payload}, ensure_ascii=False)
        self.db.execute("INSERT INTO integration_outbox(ts,event,body,attempts,status,next_try) VALUES(?,?,?,0,'pending',?)", (self.clock(), event, redact_text(body), self.clock()))

    def process_outbox(self, now: float | None = None) -> int:
        now = self.clock() if now is None else now
        n, secret, done = self.cfg()["n8n"], self.secret("n8n_secret"), 0
        for r in self.db.query("SELECT * FROM integration_outbox WHERE status='pending' AND next_try<=? ORDER BY id LIMIT 20", (now,)):
            ok, detail = self._post_n8n(n["out_url"], secret, r["body"].encode("utf-8"), now) if (n["out_url"] and secret) else (False, "n8n not configured")
            att = r["attempts"] + 1
            if ok:
                self.db.execute("UPDATE integration_outbox SET status='sent',attempts=? WHERE id=?", (att, r["id"]))
            elif att >= len(BACKOFF) + 1:
                self.db.execute("UPDATE integration_outbox SET status='failed',attempts=? WHERE id=?", (att, r["id"]))
            else:
                self.db.execute("UPDATE integration_outbox SET attempts=?,next_try=? WHERE id=?", (att, now + BACKOFF[att - 1], r["id"]))
            self._log("n8n", "out", r["event"], ok, detail)
            done += 1
        self.db.execute("DELETE FROM integration_outbox WHERE status!='pending' AND id NOT IN (SELECT id FROM integration_outbox ORDER BY id DESC LIMIT 200)")
        return done

    def _post_n8n(self, url, secret, body: bytes, now) -> tuple[bool, str]:
        ts = str(int(now))
        try:
            with httpx.Client(timeout=5, transport=self.transport) as c:
                r = c.post(url, content=body, headers={"Content-Type": "application/json", "X-Jarvis-Timestamp": ts, "X-Jarvis-Signature": sign(secret, ts, body)})
            return r.status_code < 300, f"HTTP {r.status_code}"
        except httpx.HTTPError as e:
            return False, f"{type(e).__name__}"

    def send_test(self) -> dict:
        self.emit("test", {"message": "JARVIS n8n test"})
        if not self.db.one("SELECT 1 FROM integration_outbox WHERE event='test' AND status='pending'"):
            raise IntegrationError("n8n is not enabled/configured (URL + shared secret + 'test' event needed)")
        self.process_outbox()
        r = self.log(1)[0]
        return {"ok": bool(r["ok"]), "detail": r["detail"]}

    # ------------------------------------------------------------------ n8n inbound
    def verify_signed(self, body: bytes, ts: str, sig: str) -> None:
        secret = self.secret("n8n_secret")
        if not secret:
            raise IntegrationError("n8n inbound is not configured")
        try:
            skew = abs(self.clock() - int(ts))
        except (TypeError, ValueError):
            raise IntegrationError("bad timestamp")
        if skew > REPLAY_S:
            raise IntegrationError("timestamp outside the replay window")
        if not hmac.compare_digest(sign(secret, ts, body), sig or ""):
            raise IntegrationError("bad signature")
        nonce = hashlib.sha256(sig.encode()).hexdigest()
        self.db.execute("DELETE FROM integration_nonces WHERE ts<?", (self.clock() - REPLAY_S * 2,))
        if self.db.execute("INSERT OR IGNORE INTO integration_nonces(nonce,ts) VALUES(?,?)", (nonce, self.clock())).rowcount == 0:
            raise IntegrationError("replayed request")

    async def handle_n8n(self, body: bytes, ts: str, sig: str) -> dict:
        try:
            self.verify_signed(body, ts, sig)
        except IntegrationError as e:
            self.audit.log("anonymous", "n8n.rejected", {"reason": str(e)}, ok=False)
            self._log("n8n", "in", "?", False, str(e))
            raise
        try:
            d = json.loads(body)
            act = d["action"]
        except (ValueError, KeyError, TypeError):
            raise IntegrationError("body must be JSON with an 'action'")
        who = "automation:n8n"
        if act == "notify":
            title = str(d.get("title", ""))[:120] or "n8n"
            self.db.execute("INSERT INTO notifications(ts,kind,title,body,reminder_id,delivery) VALUES(?,?,?,?,NULL,?)", (self.clock(), "automation", title, redact_text(str(d.get("body", "")))[:300], "in-app"))
            res = {"ok": True}
        elif act == "remember":
            from .memory import MemoryRefused
            try:
                res = {"ok": True, **self.brain.memory.add(str(d.get("content", "")), str(d.get("category", "general")), None, actor=who)}
            except MemoryRefused as e:
                raise IntegrationError(f"not stored: {e}")
        elif act == "task_add":
            r = self.brain.executor.execute("task_add", {"title": str(d.get("title", "")), "project": str(d.get("project", "Inbox"))}, source=who)
            res = {"ok": r["status"] == "completed", "result": r.get("result") or r.get("error")}
        elif act == "chat":
            r = await self.brain.handle(str(d.get("message", ""))[:4000], None, "n8n-" + hashlib.sha256(who.encode()).hexdigest()[:6])
            res = {"ok": True, "reply": r["reply"], "pending_approvals": r.get("pending_approvals", [])}
        else:
            raise IntegrationError("unsupported action (allowed: notify, remember, task_add, chat)")
        self.audit.log(who, "n8n.action", {"action": act})
        self._log("n8n", "in", act, True, "ok")
        return res

    # ------------------------------------------------------------------ WhatsApp
    def wa_verify(self, mode: str, token: str, challenge: str) -> str:
        expected = self.secret("wa_verify_token")
        if mode == "subscribe" and expected and hmac.compare_digest((token or "").encode(), expected.encode()):
            d = self.cfg(); d["whatsapp"]["webhook_verified"] = True; self._save(d)
            self._log("whatsapp", "in", "verify", True, "webhook verified by Meta")
            return challenge
        self._log("whatsapp", "in", "verify", False, "bad verify token")
        raise IntegrationError("verification failed")

    def wa_check_signature(self, body: bytes, header: str):
        secret = self.secret("wa_app_secret")
        if not secret:
            raise IntegrationError("whatsapp app secret not set")
        want = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
        if not hmac.compare_digest(want, header or ""):
            self.audit.log("anonymous", "whatsapp.bad_signature", {}, ok=False)
            raise IntegrationError("bad signature")

    @staticmethod
    def wa_messages(payload: dict) -> list[dict]:
        out = []
        for e in payload.get("entry", []) or []:
            for ch in e.get("changes", []) or []:
                for m in (ch.get("value") or {}).get("messages", []) or []:
                    if isinstance(m, dict) and m.get("id") and m.get("from"):
                        out.append(m)
        return out

    def _window_open(self, number: str) -> bool:
        r = self.db.one("SELECT MAX(ts) t FROM wa_seen WHERE sender=?", (number,))
        return bool(r and r["t"] and self.clock() - r["t"] < FREE_WINDOW_S)

    def wa_send(self, to: str, text: str, proactive: bool = False) -> dict:
        wa = self.cfg()["whatsapp"]; tok = self.secret("wa_token")
        if not (wa["enabled"] and wa["phone_number_id"] and tok):
            raise IntegrationError("whatsapp is not enabled/configured")
        to = _digits(to)
        if to not in wa["owner_numbers"]:
            raise IntegrationError("recipient is not on your allow-list")
        if proactive and not self._window_open(to):
            s = self.settings
            if not (s.allow_paid and s.billing_mode == "paid_allowed"):
                raise IntegrationError("blocked by the free-only billing guard: JARVIS-initiated WhatsApp messages outside your 24 h window need paid templates")
        body = {"messaging_product": "whatsapp", "to": to, "type": "text", "text": {"body": redact_text(text)[:4000]}}
        try:
            with httpx.Client(timeout=10, transport=self.transport) as c:
                r = c.post(f"{self.graph_base}/{wa['phone_number_id']}/messages", json=body, headers={"Authorization": "Bearer " + tok})
        except httpx.HTTPError as e:
            self._record_send(False, type(e).__name__); raise IntegrationError(f"send failed: {type(e).__name__}")
        ok = r.status_code < 300
        self._record_send(ok, f"HTTP {r.status_code}")
        if not ok:
            raise IntegrationError(f"Meta rejected the message (HTTP {r.status_code})")
        return {"sent": True}

    def _record_send(self, ok: bool, detail: str):
        d = self.cfg(); d["whatsapp"]["last_send"] = {"ok": ok, "at": self.clock(), "detail": detail}; self._save(d)
        self._log("whatsapp", "out", "message", ok, detail)

    async def wa_process(self, payload: dict):
        wa = self.cfg()["whatsapp"]
        if not wa["enabled"]:
            return
        for m in self.wa_messages(payload):
            sender, mid = _digits(m["from"]), str(m["id"])[:200]
            if self.db.execute("INSERT OR IGNORE INTO wa_seen(msg_id,sender,ts) VALUES(?,?,?)", (mid, sender, self.clock())).rowcount == 0:
                continue                                                    # Meta retry: already handled
            if sender not in wa["owner_numbers"]:
                self.audit.log("anonymous", "whatsapp.ignored_sender", {"suffix": sender[-3:]}, ok=False)
                self._log("whatsapp", "in", "ignored", False, "sender not on allow-list")
                continue
            if m.get("type") != "text":
                reply = "I only handle text messages here."
            else:
                text = str((m.get("text") or {}).get("body", ""))[:4000]
                r = await self.brain.handle(text, None, "wa-" + sender[-4:])
                reply = r["reply"] + ("\n(An action is waiting for approval - approve it in the JARVIS dashboard; I never accept approvals over WhatsApp.)" if r.get("pending_approvals") else "")
            self._log("whatsapp", "in", "message", True, "owner message handled")
            try:
                self.wa_send(sender, reply)
            except IntegrationError as e:
                self.audit.log("system", "whatsapp.reply_failed", {"error": str(e)[:150]}, ok=False)

    def wa_test(self) -> dict:
        wa = self.cfg()["whatsapp"]
        if not wa["owner_numbers"]:
            raise IntegrationError("add your number first")
        n = wa["owner_numbers"][0]
        if not self._window_open(n):
            raise IntegrationError("no free window: send any message to your JARVIS WhatsApp number first, then press Test (replies within 24 h are free)")
        return self.wa_send(n, "JARVIS test message", proactive=True)

    # ------------------------------------------------------------------ background outbox loop
    def start(self):
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        def loop():
            while not self._stop.wait(2):
                try:
                    self.process_outbox()
                except Exception as e:
                    self.audit.log("system", "integration.loop_error", {"error": type(e).__name__}, ok=False)
        self._thread = threading.Thread(target=loop, name="jarvis-integrations", daemon=True); self._thread.start()

    def stop(self):
        self._stop.set()
