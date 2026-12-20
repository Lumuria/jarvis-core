"""HTTP API + static dashboard. All /api routes except /api/health require the bearer token."""
from __future__ import annotations
import hmac
import json
import time
from collections import defaultdict, deque
from pathlib import Path

from fastapi import BackgroundTasks, Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import capabilities
from .audit import Audit
from .brain import Brain
from .config import PROVIDERS, Settings, parse_models
from .local_brain import LocalAssistant
from .db import Database
from .agents import AGENTS, AgentRunner
from .orchestrator import Orchestrator, WorkflowError
from .computer import ComputerControl
from .desktop import Desktop
from .files import Files
from .winops import WinOps
from .mail import Mail, MailError
from .browser import Browser
from .vision import Vision
from .profile import Profile, ProfileError
from .calendar_ import Calendar, CalendarError
from .integrations import MAX_BODY, IntegrationError, Integrations
from .monitor import Monitor, MonitorError
from .tools import ToolError
from .memory import CATEGORIES, MemoryRefused, MemoryStore
from .monitoring import system_snapshot
from .scheduler import Scheduler, WindowsToast, get_tz
from .startup import StartupManager
from .version import CODENAME, VERSION
from .backup import BackupError, BackupManager
from .router import COMPAT, AnthropicProvider, GeminiProvider, ModelSpec, OpenAICompatProvider, OpenAIProvider, Router
from .tools import ToolExecutor

STATIC = Path(__file__).parent / "static"
REQ_JSON = Path(__file__).resolve().parent.parent / "docs" / "requirements.json"


class Limiter:
    def __init__(self):
        self.hits = defaultdict(deque)

    def check(self, key, limit, window=60.0) -> bool:
        now, q = time.time(), self.hits[key]
        while q and now - q[0] > window:
            q.popleft()
        if len(q) >= limit:
            return False
        q.append(now)
        return True


class ChatIn(BaseModel):
    message: str = Field(min_length=1, max_length=20000)
    project: str | None = Field(None, max_length=100)
    conversation_id: str | None = Field(None, max_length=40)


class MemIn(BaseModel):
    content: str = Field(min_length=1, max_length=20000)
    category: str = "general"
    project: str | None = None


class MemUpd(BaseModel):
    content: str = Field(min_length=1, max_length=20000)


class ToolIn(BaseModel):
    tool: str
    args: dict = {}


class ApproveIn(BaseModel):
    confirm_text: str = ""
    session_minutes: int = Field(0, ge=0, le=60)   # >0: also pre-approve the same action category on the same target for N minutes (level 2 only)


class HaltIn(BaseModel):
    halt: bool


class ProviderIn(BaseModel):
    api_key: str | None = Field(None, max_length=500)
    models: str | None = Field(None, max_length=500)
    free: bool | None = None


class BriefCfgIn(BaseModel):
    enabled: bool | None = None
    morning: str | None = Field(None, max_length=5)
    evening: str | None = Field(None, max_length=5)
    tz: str | None = Field(None, max_length=40)
    push: bool | None = None
    lang: str | None = Field(None, max_length=4)


class BriefRunIn(BaseModel):
    kind: str = Field("now", max_length=10)
    push: bool = False


class FolderIn(BaseModel):
    path: str = Field(..., max_length=500)
    confirm: str = Field("", max_length=50)


class EventIn(BaseModel):
    title: str | None = None
    start: str | None = None
    end: str | None = None
    tz: str | None = None
    location: str | None = None
    notes: str | None = None
    recurrence: str | None = None
    reminder_min: int | None = None


class ProfileIn(BaseModel):
    display_name: str | None = None
    language: str | None = None
    tone: str | None = None
    length: str | None = None
    notes: str | None = None

class ForgetIn(BaseModel):
    query: str
    confirm: bool = False


class MailProviderIn(BaseModel):
    provider: str


class IcsIn(BaseModel):
    text: str


class ReminderIn(BaseModel):
    title: str | None = Field(None, max_length=500)
    due: str | None = Field(None, max_length=40)          # ISO local time, e.g. 2026-12-05T09:00 (in `tz`)
    in_minutes: float | None = Field(None, gt=0, le=525600)
    recurrence: str | None = Field(None, max_length=20)
    tz: str | None = Field(None, max_length=40)


class ExternalIn(BaseModel):
    path: str = Field(..., max_length=500)
    enabled: bool = True
    keep: int = Field(30, ge=1, le=365)


class DocIn(BaseModel):
    name: str = Field(..., min_length=1, max_length=200)
    content_base64: str = Field(..., max_length=15_000_000)
    project: str | None = Field(None, max_length=80)


class AgentRunIn(BaseModel):
    task: str = Field(..., min_length=1, max_length=4000)
    agent: str | None = Field(None, max_length=40)
    chain: list[str] | None = Field(None, max_length=4)
    project: str | None = Field(None, max_length=80)


class WorkflowStepIn(BaseModel):
    agent: str = Field(..., max_length=40)
    task: str = Field(..., min_length=1, max_length=2000)


class WorkflowIn(BaseModel):
    goal: str = Field(..., min_length=1, max_length=4000)
    steps: list[WorkflowStepIn] | None = Field(None, max_length=6)
    project: str | None = Field(None, max_length=80)


class ComputerIn(BaseModel):
    enabled: bool
    confirm: str = Field("", max_length=80)


class AppIn(BaseModel):
    name: str = Field(..., max_length=30)
    path: str = Field(..., max_length=500)
    confirm: str = Field("", max_length=80)


class CheckIn(BaseModel):
    name: str = Field(..., min_length=1, max_length=60)
    kind: str = Field(..., max_length=8)
    target: str = Field(..., max_length=500)
    port: int | None = Field(None, ge=1, le=65535)
    interval_s: int = Field(60, ge=30, le=86400)
    timeout_s: float = Field(5, ge=1, le=10)
    verify_tls: bool = True


class N8nIn(BaseModel):
    out_url: str = Field("", max_length=500)
    enabled: bool = False
    events: list[str] = Field(default_factory=lambda: ["alert", "recovery"], max_length=10)


class WaIn(BaseModel):
    phone_number_id: str = Field("", max_length=25)
    owner_numbers: list[str] = Field(default_factory=list, max_length=5)
    enabled: bool = False
    forward_alerts: bool = False


class MailClientIn(BaseModel):
    client_id: str = Field(..., min_length=1, max_length=300)
    client_secret: str = Field("", max_length=300)


class SecretIn(BaseModel):
    value: str = Field(..., min_length=1, max_length=1000)


class RestoreIn(BaseModel):
    confirm: str = ""


class ProjectIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    description: str = ""


class TaskIn(BaseModel):
    project: str
    title: str = Field(min_length=1, max_length=300)
    priority: int = Field(2, ge=1, le=3)
    due: str | None = None


class TaskUpd(BaseModel):
    status: str | None = None
    title: str | None = None
    priority: int | None = Field(None, ge=1, le=3)


def build_providers(s: Settings, transport=None):
    def specs(name, models):
        return [ModelSpec(name, m, t) for m, t in models]
    return [AnthropicProvider(s.anthropic_key, s.anthropic_base, specs("anthropic", s.anthropic_models), transport),
            OpenAIProvider(s.openai_key, s.openai_base, specs("openai", s.openai_models), transport),
            GeminiProvider(s.gemini_key, s.gemini_base, specs("gemini", s.gemini_models), transport)] + [
        OpenAICompatProvider(n, getattr(s, f"{n}_key"), base, specs(n, getattr(s, f"{n}_models")), transport, path, tp, kr)
        for n, (base, path, tp, kr) in COMPAT.items()]


def create_app(settings: Settings | None = None, providers=None) -> FastAPI:
    s = settings or Settings.from_env()
    app = FastAPI(title="J.A.R.V.I.S. Core", docs_url=None, redoc_url=None, openapi_url=None)
    app.settings = s
    app.db = Database(s.db_path)
    app.audit = Audit(app.db)
    app.memory = MemoryStore(app.db, app.audit)
    app.profile = Profile(app.db, app.audit)
    app.router_ = Router(providers if providers is not None else build_providers(s), app.db, s, app.audit)
    app.executor = ToolExecutor(s, app.db, app.audit, app.memory)
    app.scheduler = Scheduler(app.db, app.audit, WindowsToast())
    app.startup = StartupManager()
    app.backups = BackupManager(s, app.db, app.audit)
    app.local = LocalAssistant(app.db, app.memory, app.executor, app.audit, s)
    app.local.scheduler = app.scheduler
    app.monitor = Monitor(s, app.db, app.audit, app.scheduler)
    app.executor.monitor = app.monitor
    app.computer = ComputerControl(s, app.audit, app.executor)
    app.desktop = Desktop(app.computer, app.executor, app.audit)
    app.files = Files(app.executor, app.audit)
    app.winops = WinOps(app.computer, app.executor, app.audit)
    app.mail = Mail(s, app.executor, app.audit)
    app.browser = Browser(app.computer, app.executor, app.audit, s.data_dir)
    app.vision = Vision(app.computer, app.executor, app.audit, s.data_dir)
    app.calendar = Calendar(app.db, app.audit, app.scheduler, app.executor)
    app.agents = AgentRunner(app.db, app.memory, app.router_, app.executor, app.audit)
    app.orchestrator = Orchestrator(app.db, app.agents, app.router_, app.executor, app.audit)
    app.brain = Brain(app.db, app.memory, app.router_, app.executor, app.audit, app.local)
    app.brain.profile = app.profile
    app.integrations = Integrations(s, app.db, app.audit, app.brain)
    from .briefing import Briefings
    app.briefing = Briefings(s, app.db, app.audit, app.calendar, app.scheduler, app.executor, app.monitor, app.memory, app.profile)
    app.scheduler.periodic.append(app.briefing.tick)
    app.local.briefing = app.briefing
    app.scheduler.hook = app.integrations.on_notification
    app.executor.hook = app.integrations.on_notification
    limiter = Limiter()
    app.audit.log("system", "system.start", {"providers": [n for n, p in app.router_.providers.items() if p.available()]})

    PUBLIC_VIA_PROXY = ("/webhook/whatsapp", "/hooks/n8n")
    PROXY_HEADERS = ("cf-connecting-ip", "cf-ray", "x-forwarded-for", "x-forwarded-host", "x-real-ip", "forwarded")

    @app.middleware("http")
    async def headers(request: Request, call_next):
        # A tunnel (Cloudflare/ngrok/reverse proxy) runs on this PC, so every request looks like 127.0.0.1.
        # Anything that arrives through one may ONLY reach the two signed webhooks - never the dashboard or /api.
        if any(h in request.headers for h in PROXY_HEADERS) and request.url.path not in PUBLIC_VIA_PROXY:
            from fastapi.responses import PlainTextResponse
            app.audit.log("anonymous", "proxy.blocked", {"path": request.url.path[:80]}, ok=False)
            return PlainTextResponse("not found", status_code=404)
        if s.host not in ("0.0.0.0", "::") and request.url.path not in PUBLIC_VIA_PROXY:
            hh = request.headers.get("host", "")
            name = hh[1:hh.index("]")] if hh.startswith("[") and "]" in hh else hh.rsplit(":", 1)[0] if hh.count(":") == 1 else hh
            if name.lower() not in s.allowed_hosts and name.lower() != s.host.lower():
                from fastapi.responses import PlainTextResponse
                app.audit.log("anonymous", "host.blocked", {"host": hh[:80]}, ok=False)
                return PlainTextResponse("bad host", status_code=421)
        resp = await call_next(request)
        resp.headers["Content-Security-Policy"] = "default-src 'self'; style-src 'self'; script-src 'self'; img-src 'self' data:; frame-ancestors 'none'"
        resp.headers["X-Content-Type-Options"] = "nosniff"
        resp.headers["Referrer-Policy"] = "no-referrer"
        resp.headers["Cache-Control"] = "no-store"
        return resp

    def auth(request: Request):
        ip = request.client.host if request.client else "?"
        if not limiter.check(("req", ip), s.rate_limit_per_min):
            raise HTTPException(429, "rate limit exceeded")
        h = request.headers.get("authorization", "")
        tok = h[7:] if h.lower().startswith("bearer ") else ""
        if not hmac.compare_digest(tok.encode(), s.token.encode()):
            if not limiter.check(("fail", ip), 10):
                raise HTTPException(429, "too many failed attempts")
            app.audit.log("anonymous", "auth.failed", {"ip": ip}, ok=False)
            raise HTTPException(401, "invalid or missing token")

    A = [Depends(auth)]

    @app.get("/api/health")
    def health():
        return {"ok": True, "version": VERSION}

    @app.get("/api/status", dependencies=A)
    def status():
        caps = capabilities.probe(app)
        counts = {}
        for c in caps:
            counts[c["status"]] = counts.get(c["status"], 0) + 1
        return {"version": VERSION, "codename": CODENAME, "halted": app.executor.halted, "capabilities": caps, "counts": counts,
                "system": system_snapshot([str(s.data_dir)]), "memory": app.memory.stats(),
                "usage": app.router_.usage_summary(), "pending_approvals": len(app.executor.list_approvals("pending")),
                "offline_mode": not any(p.available() for p in app.router_.providers.values())}

    @app.post("/api/chat", dependencies=A)
    async def chat(b: ChatIn):
        return await app.brain.handle(b.message, b.project, b.conversation_id)

    @app.get("/api/conversations/{cid}", dependencies=A)
    def conv(cid: str):
        return app.db.query("SELECT role,content,ts,meta FROM messages WHERE conv_id=? ORDER BY id", (cid,))

    # ---- backups
    @app.get("/api/backups", dependencies=A)
    def bk_list():
        return app.backups.list()

    @app.post("/api/backups", dependencies=A)
    def bk_create():
        try:
            return app.backups.create()
        except BackupError as e:
            raise HTTPException(500, str(e))

    @app.post("/api/backups/{name}/verify", dependencies=A)
    def bk_verify(name: str):
        try:
            return app.backups.verify(name)
        except BackupError as e:
            raise HTTPException(404, str(e))

    @app.post("/api/backups/{name}/restore", dependencies=A)
    def bk_restore(name: str, b: RestoreIn):
        if b.confirm != f"RESTORE {name}":
            raise HTTPException(409, f'type the exact phrase "RESTORE {name}" to confirm; nothing was changed')
        try:
            return app.backups.restore(name)
        except BackupError as e:
            raise HTTPException(409, str(e))

    # ---- external backup destination
    @app.get("/api/backups/external", dependencies=A)
    def ext_get():
        return app.backups.ext_status()

    @app.post("/api/backups/external", dependencies=A)
    def ext_set(b: ExternalIn):
        try:
            return app.backups.set_external(b.path, b.enabled, b.keep)
        except BackupError as e:
            raise HTTPException(422, str(e))

    @app.delete("/api/backups/external", dependencies=A)
    def ext_clear():
        return app.backups.clear_external()

    @app.post("/api/backups/external/sync", dependencies=A)
    def ext_sync():
        return app.backups.sync_external()

    @app.get("/api/backups/external/list", dependencies=A)
    def ext_list():
        return app.backups.list_external()

    @app.post("/api/backups/external/{name}/verify", dependencies=A)
    def ext_verify(name: str):
        try:
            return app.backups.verify_external(name)
        except BackupError as e:
            raise HTTPException(404, str(e))

    @app.post("/api/backups/external/{name}/restore", dependencies=A)
    def ext_restore(name: str, b: RestoreIn):
        if b.confirm != f"RESTORE {name}":
            raise HTTPException(409, f'type the exact phrase "RESTORE {name}" to confirm; nothing was changed')
        try:
            return app.backups.restore_external(name)
        except BackupError as e:
            raise HTTPException(409, str(e))

    @app.post("/api/backups/{name}/restore-config", dependencies=A)
    def bk_restore_config(name: str, b: RestoreIn):
        if b.confirm != f"RESTORE CONFIG {name}":
            raise HTTPException(409, f'type the exact phrase "RESTORE CONFIG {name}" to confirm; nothing was changed')
        try:
            r = app.backups.restore_config(name)
        except BackupError as e:
            raise HTTPException(404, str(e))
        for n in r["providers"]:
            _apply_live(n)
        return r

    # ---- integrations: PUBLIC signed webhooks (no bearer token - protected by HMAC signatures, rate limit and size cap)
    def _public_guard(request: Request):
        ip = request.client.host if request.client else "?"
        if not limiter.check(("hook", ip), 120):
            raise HTTPException(429, "rate limit exceeded")

    @app.get("/webhook/whatsapp")
    def wa_verify(request: Request, mode: str = Query("", alias="hub.mode"), token: str = Query("", alias="hub.verify_token"), challenge: str = Query("", alias="hub.challenge")):
        _public_guard(request)
        try:
            return PlainTextResponse(app.integrations.wa_verify(mode, token, challenge[:200]))
        except IntegrationError:
            raise HTTPException(403, "forbidden")

    @app.post("/webhook/whatsapp")
    async def wa_receive(request: Request, bg: BackgroundTasks):
        _public_guard(request)
        body = await request.body()
        if len(body) > MAX_BODY:
            raise HTTPException(413, "too large")
        try:
            app.integrations.wa_check_signature(body, request.headers.get("x-hub-signature-256", ""))
            payload = json.loads(body)
        except (IntegrationError, ValueError):
            raise HTTPException(403, "forbidden")
        bg.add_task(app.integrations.wa_process, payload)
        return {"ok": True}

    @app.post("/hooks/n8n")
    async def n8n_in(request: Request):
        _public_guard(request)
        body = await request.body()
        if len(body) > MAX_BODY:
            raise HTTPException(413, "too large")
        try:
            return await app.integrations.handle_n8n(body, request.headers.get("x-jarvis-timestamp", ""), request.headers.get("x-jarvis-signature", ""))
        except IntegrationError as e:
            raise HTTPException(403 if "signature" in str(e) or "timestamp" in str(e) or "replayed" in str(e) or "not configured" in str(e) else 422, "rejected: " + str(e)[:100])

    # ---- integrations: admin
    @app.get("/api/integrations", dependencies=A)
    def integ_get():
        return app.integrations.status()

    @app.get("/api/integrations/log", dependencies=A)
    def integ_log():
        return app.integrations.log(50)

    @app.put("/api/integrations/n8n", dependencies=A)
    def integ_n8n(b: N8nIn):
        try:
            app.integrations.set_n8n(b.out_url.strip(), b.enabled, b.events)
        except IntegrationError as e:
            raise HTTPException(422, str(e))
        return app.integrations.status()

    @app.put("/api/integrations/whatsapp", dependencies=A)
    def integ_wa(b: WaIn):
        try:
            app.integrations.set_whatsapp(b.phone_number_id.strip(), b.owner_numbers, b.enabled, b.forward_alerts)
        except IntegrationError as e:
            raise HTTPException(422, str(e))
        return app.integrations.status()

    @app.put("/api/integrations/secrets/{name}", dependencies=A)
    def integ_secret(name: str, b: SecretIn):
        try:
            app.integrations.set_secret(name, b.value.strip())
        except IntegrationError as e:
            raise HTTPException(422, str(e))
        return {"ok": True, "name": name}           # write-only: the value is never returned

    @app.post("/api/integrations/n8n/generate-secret", dependencies=A)
    def integ_gen():
        return {"secret": app.integrations.generate_n8n_secret(), "note": "shown once - paste it into your n8n workflow now"}

    @app.post("/api/integrations/n8n/test", dependencies=A)
    def integ_n8n_test():
        try:
            return app.integrations.send_test()
        except IntegrationError as e:
            raise HTTPException(409, str(e))

    @app.post("/api/integrations/whatsapp/test", dependencies=A)
    def integ_wa_test():
        try:
            return app.integrations.wa_test()
        except IntegrationError as e:
            raise HTTPException(409, str(e))

    # ---- IT monitoring
    @app.get("/api/monitor", dependencies=A)
    def mon_get():
        return app.monitor.overview()

    @app.post("/api/monitor/checks", dependencies=A)
    def mon_add(b: CheckIn):
        try:
            return app.monitor.add_check(b.name, b.kind, b.target, b.port, b.interval_s, b.timeout_s, b.verify_tls)
        except MonitorError as e:
            raise HTTPException(422, str(e))

    @app.delete("/api/monitor/checks/{cid}", dependencies=A)
    def mon_del(cid: int):
        if not app.monitor.delete_check(cid):
            raise HTTPException(404, "no such check")
        return {"ok": True}

    @app.post("/api/monitor/checks/{cid}/run", dependencies=A)
    def mon_run(cid: int):
        try:
            return app.monitor.run_check(cid)
        except KeyError:
            raise HTTPException(404, "no such check")

    @app.get("/api/monitor/checks/{cid}/history", dependencies=A)
    def mon_hist(cid: int, limit: int = Query(100, ge=1, le=500)):
        if not app.monitor.get_check(cid):
            raise HTTPException(404, "no such check")
        return app.monitor.history(cid, limit)

    @app.put("/api/monitor/thresholds", dependencies=A)
    def mon_th(b: dict):
        try:
            return app.monitor.set_thresholds(b)
        except MonitorError as e:
            raise HTTPException(422, str(e))

    # ---- email (Gmail OAuth2)
    @app.get("/api/email", dependencies=A)
    def email_status():
        return app.mail.status()

    @app.put("/api/email/provider", dependencies=A)
    def email_provider(b: MailProviderIn):
        try:
            app.mail.select(b.provider)
        except MailError as e:
            raise HTTPException(422, str(e))
        return app.mail.status()

    @app.put("/api/email/client", dependencies=A)
    def email_client(b: MailClientIn):
        try:
            app.mail.set_client(b.client_id.strip(), b.client_secret.strip())
        except MailError as e:
            raise HTTPException(422, str(e))
        return {"ok": True}                                   # write-only

    @app.post("/api/email/connect", dependencies=A)
    def email_connect(request: Request):
        redirect = f"http://{request.url.hostname}:{request.url.port or 80}/api/email/oauth/callback"
        try:
            return {"auth_url": app.mail.p.start(redirect), "redirect_uri": redirect, "note": "Add this exact redirect URI to the OAuth client in Google Cloud if it asks."}
        except MailError as e:
            raise HTTPException(409, str(e))

    @app.get("/api/email/oauth/callback", response_class=HTMLResponse)
    def email_callback(state: str = Query("", max_length=200), code: str = Query("", max_length=2000), error: str = Query("", max_length=200)):
        # reached by the browser redirect from Google (no bearer header possible); protected by the one-time state + PKCE verifier
        def page(msg, ok):
            return HTMLResponse(f"<!doctype html><meta charset=utf-8><title>JARVIS</title><body style='font-family:sans-serif;background:#0b1220;color:#e6edf7;padding:40px'><h2>{'Gmail connected' if ok else 'Gmail not connected'}</h2><p>{msg}</p>", status_code=200 if ok else 400)
        if error or not code:
            app.audit.log("user", "mail.connect_failed", {"reason": "denied"}, ok=False)
            return page("Google did not grant access.", False)
        try:
            app.mail.p.finish(state, code)
        except MailError:
            app.audit.log("user", "mail.connect_failed", {"reason": "rejected"}, ok=False)
            return page("The sign-in attempt was not valid. Start again from JARVIS.", False)
        app.audit.log("user", "mail.connected", {})
        return page("You can close this tab and return to JARVIS.", True)

    @app.post("/api/email/disconnect", dependencies=A)
    def email_disconnect():
        app.audit.log("user", "mail.disconnected", {})
        return {"removed": app.mail.p.disconnect()}

    # ---- briefings
    @app.get("/api/briefing", dependencies=A)
    def brief_get():
        return {"config": app.briefing.config(), "latest": app.briefing.latest(10)}

    @app.put("/api/briefing/config", dependencies=A)
    def brief_cfg(b: BriefCfgIn):
        from .briefing import BriefError
        try:
            return app.briefing.set_config(**b.model_dump())
        except BriefError as e:
            raise HTTPException(422, str(e))

    @app.post("/api/briefing/run", dependencies=A)
    def brief_run(b: BriefRunIn):
        from .briefing import BriefError
        try:
            return app.briefing.make(b.kind, push=b.push)
        except BriefError as e:
            raise HTTPException(422, str(e))

    # ---- allowed folders
    @app.get("/api/settings/folders", dependencies=A)
    def folders_get():
        return app.executor.folders.list()

    @app.post("/api/settings/folders", dependencies=A)
    def folders_add(b: FolderIn):
        from .folders import FolderError
        try:
            return app.executor.folders.add(b.path, b.confirm)
        except FolderError as e:
            raise HTTPException(409, str(e))

    @app.post("/api/settings/folders/remove", dependencies=A)
    def folders_remove(b: FolderIn):
        return app.executor.folders.remove(b.path)

    # ---- computer control
    @app.get("/api/computer", dependencies=A)
    def computer_get():
        return app.computer.status()

    @app.post("/api/computer", dependencies=A)
    def computer_set(b: ComputerIn):
        try:
            return app.computer.set_enabled(b.enabled, b.confirm)
        except ToolError as e:
            raise HTTPException(409, str(e))

    @app.post("/api/computer/apps", dependencies=A)
    def computer_app_add(b: AppIn):
        try:
            return app.computer.add_app(b.name, b.path, b.confirm)
        except ToolError as e:
            raise HTTPException(409, str(e))

    @app.delete("/api/computer/apps/{name}", dependencies=A)
    def computer_app_del(name: str):
        return app.computer.remove_app(name)

    # ---- agents
    @app.get("/api/agents", dependencies=A)
    def agents_list():
        return [{"id": a.id, "name": a.name, "name_ar": a.ar, "description": a.description, "tools": sorted(a.tools), "max_steps": a.max_steps,
                 "works_without_ai": bool(a.offline)} for a in AGENTS.values()]

    @app.post("/api/agents/run", dependencies=A)
    async def agents_run(b: AgentRunIn):
        try:
            if b.chain:
                if any(x not in AGENTS for x in b.chain):
                    raise HTTPException(404, "unknown agent in chain")
                return await app.agents.run_chain(b.task, b.chain, b.project)
            return await app.agents.run(b.task, b.agent, b.project)
        except KeyError:
            raise HTTPException(404, "unknown agent")
        except ValueError as e:
            raise HTTPException(422, str(e))

    @app.get("/api/agents/runs", dependencies=A)
    def agents_runs(limit: int = Query(50, ge=1, le=200)):
        return app.agents.list_runs(limit)

    @app.get("/api/agents/runs/{rid}", dependencies=A)
    def agents_run_get(rid: str):
        r = app.agents.get_run(rid)
        if not r:
            raise HTTPException(404, "no such run")
        return r

    # ---- workflows (central orchestrator)
    @app.post("/api/workflows", dependencies=A)
    async def wf_create(b: WorkflowIn):
        try:
            return await app.orchestrator.create(b.goal, [x.model_dump() for x in b.steps] if b.steps else None, b.project)
        except WorkflowError as e:
            raise HTTPException(422, str(e))

    @app.get("/api/workflows", dependencies=A)
    def wf_list():
        return app.orchestrator.list()

    @app.get("/api/workflows/{wid}", dependencies=A)
    def wf_get(wid: str):
        r = app.orchestrator.get(wid)
        if not r:
            raise HTTPException(404, "no such workflow")
        return r

    @app.post("/api/workflows/{wid}/resume", dependencies=A)
    async def wf_resume(wid: str):
        try:
            return await app.orchestrator.resume(wid)
        except KeyError:
            raise HTTPException(404, "no such workflow")
        except WorkflowError as e:
            raise HTTPException(409, str(e))

    @app.post("/api/workflows/{wid}/cancel", dependencies=A)
    def wf_cancel(wid: str):
        try:
            return app.orchestrator.cancel(wid)
        except KeyError:
            raise HTTPException(404, "no such workflow")

    # ---- documents + unified search
    @app.get("/api/documents", dependencies=A)
    def docs_list():
        return app.memory.docs.list()

    @app.post("/api/documents", dependencies=A)
    def docs_add(b: DocIn):
        from .retrieval import DocError, b64
        try:
            return app.memory.docs.add(b.name, b64(b.content_base64), b.project)
        except DocError as e:
            raise HTTPException(422, str(e))

    @app.delete("/api/documents/{did}", dependencies=A)
    def docs_delete(did: int):
        if not app.memory.docs.delete(did):
            raise HTTPException(404, "no such document")
        return {"ok": True}

    @app.get("/api/search", dependencies=A)
    def search_all(q: str = Query("", max_length=300), scope: str = "all", k: int = Query(5, ge=1, le=20)):
        out = {"method": "hybrid: FTS5 BM25 + hashed n-gram similarity (not neural embeddings)"}
        if scope in ("all", "memory"):
            out["memories"] = [{"id": m["id"], "category": m["category"], "content": m["content"]} for m in app.memory.hybrid(q, k)]
        if scope in ("all", "documents"):
            out["documents"] = app.memory.docs.search(q, k)
        return out

    # ---- memory
    @app.get("/api/memory/export", dependencies=A)
    def mem_export():
        items = app.db.query("SELECT id,category,project,content,version,created,updated FROM memories ORDER BY id")
        app.audit.log("user", "memory.export", {"count": len(items)})
        return {"exported_at": time.time(), "count": len(items), "items": items}

    @app.get("/api/profile", dependencies=A)
    def profile_get():
        return app.profile.get()

    @app.put("/api/profile", dependencies=A)
    def profile_set(b: ProfileIn):
        try:
            return app.profile.set(b.model_dump(exclude_none=True))
        except ProfileError as e:
            raise HTTPException(422, str(e))

    @app.delete("/api/profile", dependencies=A)
    def profile_reset():
        app.profile.reset()
        return app.profile.get()

    @app.get("/api/memory/review", dependencies=A)
    def mem_review(stale_days: int = 90):
        return app.memory.review(max(1, min(stale_days, 3650)))

    @app.post("/api/memory/{mid}/pin", dependencies=A)
    def mem_pin(mid: int, on: bool = True):
        if not app.memory.pin(mid, on):
            raise HTTPException(404, "no such memory")
        return {"ok": True}

    @app.post("/api/memory/{mid}/archive", dependencies=A)
    def mem_archive(mid: int, on: bool = True):
        if not app.memory.archive(mid, on):
            raise HTTPException(404, "no such memory")
        return {"ok": True}

    @app.post("/api/memory/forget", dependencies=A)
    def mem_forget(b: ForgetIn):
        try:
            return app.memory.forget(b.query, b.confirm)
        except MemoryRefused as e:
            raise HTTPException(422, str(e))

    @app.get("/api/memory", dependencies=A)
    def mem_list(q: str = "", category: str | None = None, project: str | None = None, limit: int = 50, archived: bool = False):
        return {"items": app.memory.search(q, category, project, limit, archived=archived), "categories": CATEGORIES}

    @app.post("/api/memory", dependencies=A)
    def mem_add(b: MemIn):
        try:
            return app.memory.add(b.content, b.category, b.project)
        except MemoryRefused as e:
            raise HTTPException(422, str(e))

    @app.patch("/api/memory/{mid}", dependencies=A)
    def mem_upd(mid: int, b: MemUpd):
        try:
            return app.memory.update(mid, b.content)
        except KeyError:
            raise HTTPException(404, "not found")
        except MemoryRefused as e:
            raise HTTPException(422, str(e))

    @app.delete("/api/memory/{mid}", dependencies=A)
    def mem_del(mid: int):
        if not app.memory.delete(mid):
            raise HTTPException(404, "not found")
        return {"deleted": True}

    @app.get("/api/memory/{mid}/versions", dependencies=A)
    def mem_ver(mid: int):
        return app.memory.versions(mid)

    # ---- tools & approvals
    @app.get("/api/tools", dependencies=A)
    def tools():
        return app.executor.describe()

    @app.post("/api/tools/execute", dependencies=A)
    def tool_exec(b: ToolIn):
        return app.executor.execute(b.tool, b.args, source="user")

    @app.get("/api/approvals", dependencies=A)
    def approvals(status: str | None = None):
        return app.executor.list_approvals(status)

    @app.post("/api/approvals/{aid}/approve", dependencies=A)
    def approve(aid: str, b: ApproveIn):
        return app.executor.approve(aid, b.confirm_text, session_minutes=b.session_minutes)

    @app.get("/api/grants", dependencies=A)
    def grants():
        return app.executor.list_grants()

    @app.delete("/api/grants/{gid}", dependencies=A)
    def grant_revoke(gid: str):
        return app.executor.revoke_grant(gid)

    @app.post("/api/approvals/{aid}/reject", dependencies=A)
    def reject(aid: str):
        return app.executor.reject(aid)

    @app.post("/api/stop", dependencies=A)
    def stop(b: HaltIn):
        app.executor.set_halt(b.halt)
        if b.halt:
            app.browser.stop()                                  # STOP also closes JARVIS's browser
        return {"halted": app.executor.halted}

    # ---- audit / usage / providers
    @app.get("/api/audit", dependencies=A)
    def audit(limit: int = 100, action: str | None = None, actor: str | None = None):
        return app.audit.list(limit, action, actor)

    @app.get("/api/audit/verify", dependencies=A)
    def audit_verify():
        return app.audit.verify()

    @app.get("/api/usage", dependencies=A)
    def usage():
        return app.router_.usage_summary()

    @app.post("/api/providers/{name}/test", dependencies=A)
    async def ptest(name: str):
        return await app.router_.test_provider(name)

    # ---- AI provider settings (keys are write-only: never returned, logged or put in memory)
    def _provider_view(n):
        key = getattr(s, f"{n}_key"); models = getattr(s, f"{n}_models")
        return {"name": n, "has_key": bool(key), "key_hint": ("..." + key[-4:]) if len(key) >= 12 else ("set" if key else ""),
                "source": s.key_source.get(n), "models": ",".join(f"{m}:{t}" for m, t in models), "needs_models": not models,
                "key_required": getattr(app.router_.providers.get(n), "key_required", True),
                "free_declared": n in s.free_providers or n == "ollama",
                "key_unreadable": s.key_status.get(n) == "unreadable", "key_protection": s.secret_store.info()["protection"], **{"state": app.router_.provider_state(n)["state"], "state_detail": app.router_.provider_state(n)["detail"]}}

    def _apply_live(n):
        p = app.router_.providers.get(n)
        if p is None:
            return
        p.key = getattr(s, f"{n}_key")
        p.models = [ModelSpec(n, m, t) for m, t in getattr(s, f"{n}_models")]

    @app.get("/api/settings/providers", dependencies=A)
    def prov_get():
        return [_provider_view(n) for n in PROVIDERS]

    @app.post("/api/settings/providers/{name}", dependencies=A)
    def prov_set(name: str, b: ProviderIn):
        if name not in PROVIDERS:
            raise HTTPException(404, "unknown provider")
        key = b.api_key.strip() if b.api_key is not None else None
        if key is not None and (len(key) < 20 or any(c.isspace() for c in key)):
            raise HTTPException(422, "that does not look like an API key (too short or contains spaces)")
        try:
            models = parse_models(b.models, strict=True) if b.models and b.models.strip() else None
        except ValueError as e:
            raise HTTPException(422, str(e))
        if key is None and models is None and b.free is None:
            raise HTTPException(422, "nothing to save")
        try:
            s.save_provider(name, key, models, b.free)
        except Exception as e:
            raise HTTPException(500, f"could not store the key securely ({type(e).__name__}); nothing was saved")
        _apply_live(name)
        app.audit.log("user", "provider.configure", {"provider": name, "key_changed": key is not None, "models_changed": models is not None})
        return _provider_view(name)

    @app.post("/api/settings/providers/{name}/rotate", dependencies=A)
    async def prov_rotate(name: str, b: ProviderIn):
        """Replace the key, verify the NEW key with a real request, and roll back to the old key if it fails."""
        if name not in PROVIDERS:
            raise HTTPException(404, "unknown provider")
        if s.key_source.get(name) == "env":
            raise HTTPException(409, "this key comes from an environment variable; change it there and restart")
        new = (b.api_key or "").strip()
        if len(new) < 20 or any(c.isspace() for c in new):
            raise HTTPException(422, "that does not look like an API key")
        old = getattr(s, f"{name}_key")
        try:
            s.save_provider(name, new, None)
        except Exception as e:
            raise HTTPException(500, f"could not store the key securely ({type(e).__name__}); old key kept")
        _apply_live(name); app.router_.health.pop(name, None)
        res = await app.router_.test_provider(name)
        rolled = False
        if not res["ok"]:
            rolled = True
            if old:
                s.save_provider(name, old, None)
            else:
                s.remove_provider_key(name)
            _apply_live(name); app.router_.health.pop(name, None)
        app.audit.log("user", "provider.rotate", {"provider": name, "ok": res["ok"], "rolled_back": rolled}, ok=res["ok"])
        return {"ok": res["ok"], "detail": res["detail"], "rolled_back": rolled}

    @app.get("/api/security/credentials", dependencies=A)
    def cred_info():
        i = s.secret_store.info()
        return {**i, "migration_error": s.migration_error, "providers": {n: (s.key_status.get(n) or ("env" if s.key_source.get(n) == "env" else "none")) for n in PROVIDERS}}

    @app.delete("/api/settings/providers/{name}", dependencies=A)
    def prov_del(name: str):
        if name not in PROVIDERS:
            raise HTTPException(404, "unknown provider")
        if s.key_source.get(name) == "env":
            raise HTTPException(409, "this key comes from an environment variable; unset it and restart")
        s.remove_provider_key(name)
        _apply_live(name)
        app.audit.log("user", "provider.key_removed", {"provider": name})
        return _provider_view(name)

    # ---- reminders / notifications
    def _due(b: ReminderIn, fallback=None):
        if b.in_minutes is not None:
            return app.scheduler.clock() + b.in_minutes * 60
        if b.due:
            from datetime import datetime
            try:
                return datetime.fromisoformat(b.due).replace(tzinfo=get_tz(b.tz)).timestamp() if datetime.fromisoformat(b.due).tzinfo is None else datetime.fromisoformat(b.due).timestamp()
            except ValueError as e:
                raise HTTPException(422, f"bad time: {e}")
        return fallback

    def _cal(fn):
        try:
            return fn()
        except (CalendarError, ValueError) as e:
            raise HTTPException(422, str(e))

    @app.get("/api/calendar/events", dependencies=A)
    def cal_events(start: str | None = None, end: str | None = None):
        from .calendar_ import parse_dt
        def go():
            s, e = (parse_dt(start), parse_dt(end)) if start and end else app.calendar.day_bounds(None)
            return app.calendar.between(s, e)
        return _cal(go)

    @app.post("/api/calendar/events", dependencies=A)
    def cal_add(b: EventIn):
        return _cal(lambda: app.calendar.add(b.title or "", b.start, b.end, b.tz, b.location or "", b.notes or "", b.recurrence or "none", b.reminder_min or 0, "user"))

    @app.patch("/api/calendar/events/{eid}", dependencies=A)
    def cal_edit(eid: int, b: EventIn):
        r = _cal(lambda: app.calendar.update(eid, "user", **b.model_dump(exclude_none=True)))
        if not r:
            raise HTTPException(404, "no such event")
        return r

    @app.delete("/api/calendar/events/{eid}", dependencies=A)
    def cal_del(eid: int):
        if not app.calendar.delete(eid, "user"):
            raise HTTPException(404, "no such event")
        return {"ok": True}

    @app.get("/api/calendar/free", dependencies=A)
    def cal_free(day: str | None = None, minutes: int = 30):
        return {"slots": _cal(lambda: app.calendar.free(day, minutes))}

    @app.get("/api/calendar/briefing", dependencies=A)
    def cal_brief(day: str | None = None):
        return _cal(lambda: app.calendar.briefing(day))

    @app.get("/api/calendar/export", dependencies=A)
    def cal_export():
        from fastapi.responses import PlainTextResponse
        return PlainTextResponse(app.calendar.export_ics(), media_type="text/calendar")

    @app.post("/api/calendar/import", dependencies=A)
    def cal_import(b: IcsIn):
        return _cal(lambda: app.calendar.import_ics(b.text, "user"))

    @app.get("/api/reminders", dependencies=A)
    def rem_list(all: bool = False):
        return app.scheduler.list(include_closed=all)

    @app.post("/api/reminders", dependencies=A)
    def rem_add(b: ReminderIn):
        due = _due(b)
        if due is None or not b.title:
            raise HTTPException(422, "title and a time (due or in_minutes) are required")
        try:
            return app.scheduler.add(b.title, due, b.recurrence or "none", b.tz)
        except ValueError as e:
            raise HTTPException(422, str(e))

    @app.patch("/api/reminders/{rid}", dependencies=A)
    def rem_edit(rid: int, b: ReminderIn):
        try:
            r = app.scheduler.update(rid, b.title, _due(b), b.recurrence, b.tz)
        except ValueError as e:
            raise HTTPException(422, str(e))
        if not r:
            raise HTTPException(404, "no such reminder")
        return r

    @app.delete("/api/reminders/{rid}", dependencies=A)
    def rem_del(rid: int):
        if not app.scheduler.delete(rid):
            raise HTTPException(404, "no such reminder")
        return {"deleted": rid}

    @app.post("/api/reminders/{rid}/snooze", dependencies=A)
    def rem_snooze(rid: int, minutes: float = 10):
        r = app.scheduler.snooze(rid, minutes)
        if not r:
            raise HTTPException(404, "no such reminder")
        return r

    @app.post("/api/reminders/{rid}/done", dependencies=A)
    def rem_done(rid: int):
        r = app.scheduler.done(rid)
        if not r:
            raise HTTPException(404, "no such reminder")
        return r

    @app.get("/api/notifications", dependencies=A)
    def notif_list(all: bool = False):
        return app.scheduler.notifications(unacked_only=not all)

    @app.post("/api/notifications/{nid}/ack", dependencies=A)
    def notif_ack(nid: int):
        if not app.scheduler.ack(nid):
            raise HTTPException(404, "no such notification")
        return {"acked": nid}

    @app.post("/api/system/test-notification", dependencies=A)
    def test_notification():
        """Fire a real test notification through every channel and report each channel's honest result."""
        n = app.scheduler.notifier
        res = {"in_app": True, "windows_toast": None, "detail": "Windows toast only exists in the Windows app"}
        if n is not None and n.available():
            ok, detail = n.notify("J.A.R.V.I.S. test", "If you can read this, Windows notifications work.")
            res["windows_toast"], res["detail"] = ok, detail
        app.db.execute("INSERT INTO notifications(ts,kind,title,body,delivery) VALUES(?,?,?,?,?)",
                       (time.time(), "test", "Test notification", "This is a test.", "in-app" + (f"; windows-toast: {res['detail']}" if res["windows_toast"] is not None else "")))
        app.audit.log("user", "notification.test", {"windows_toast": res["windows_toast"]})
        return res

    @app.get("/api/system/startup", dependencies=A)
    def startup_status():
        return app.startup.status()

    @app.post("/api/system/startup", dependencies=A)
    def startup_set(enable: bool):
        if not app.startup.supported():
            raise HTTPException(409, "Start-with-Windows only works on Windows")
        r = app.startup.enable() if enable else app.startup.disable()
        app.audit.log("user", "system.startup", {"enabled": enable})
        return r

    # ---- projects
    @app.get("/api/projects", dependencies=A)
    def projects():
        ps = app.db.query("SELECT * FROM projects ORDER BY created DESC")
        for p in ps:
            c = app.db.one("SELECT COUNT(*) n, SUM(status='done') d FROM tasks WHERE project=?", (p["name"],))
            p["tasks"], p["done"] = c["n"], c["d"] or 0
        return ps

    @app.post("/api/projects", dependencies=A)
    def project_add(b: ProjectIn):
        try:
            app.db.execute("INSERT INTO projects(name,description,created) VALUES(?,?,?)", (b.name, b.description, time.time()))
        except Exception:
            raise HTTPException(409, "project exists")
        app.audit.log("user", "project.create", {"name": b.name})
        return {"ok": True}

    @app.get("/api/tasks", dependencies=A)
    def tasks(project: str | None = None):
        return app.db.query("SELECT * FROM tasks" + (" WHERE project=?" if project else "") + " ORDER BY status='done', priority, id",
                            (project,) if project else ())

    @app.post("/api/tasks", dependencies=A)
    def task_add(b: TaskIn):
        if not app.db.one("SELECT 1 FROM projects WHERE name=?", (b.project,)):
            raise HTTPException(404, "unknown project")
        now = time.time()
        cur = app.db.execute("INSERT INTO tasks(project,title,priority,due,created,updated) VALUES(?,?,?,?,?,?)",
                             (b.project, b.title, b.priority, b.due, now, now))
        app.audit.log("user", "task.create", {"id": cur.lastrowid, "project": b.project})
        return {"id": cur.lastrowid}

    @app.patch("/api/tasks/{tid}", dependencies=A)
    def task_upd(tid: int, b: TaskUpd):
        if b.status and b.status not in ("todo", "doing", "done", "blocked"):
            raise HTTPException(422, "bad status")
        if not app.db.one("SELECT 1 FROM tasks WHERE id=?", (tid,)):
            raise HTTPException(404, "not found")
        for col, val in (("status", b.status), ("title", b.title), ("priority", b.priority)):
            if val is not None:
                app.db.execute(f"UPDATE tasks SET {col}=?, updated=? WHERE id=?", (val, time.time(), tid))
        app.audit.log("user", "task.update", {"id": tid})
        return {"ok": True}

    @app.get("/api/requirements", dependencies=A)
    def requirements():
        return json.loads(REQ_JSON.read_text(encoding="utf-8")) if REQ_JSON.exists() else []

    app.mount("/", StaticFiles(directory=STATIC, html=True), name="ui")
    return app
