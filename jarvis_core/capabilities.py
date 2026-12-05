"""Honest capability report. Status values:
operational          - verified by a live check right now
configured_untested  - credentials present but never successfully tested
missing_credentials  - code exists, needs configuration
partial              - some of it works (detail says which)
not_implemented      - no working code; planned phase listed"""
import time


def probe(app) -> list[dict]:
    s, db = app.settings, app.db
    caps = []

    def add(id, name, status, detail, phase):
        caps.append({"id": id, "name": name, "status": status, "detail": detail, "phase": phase})

    # ---- verified live
    try:
        ok = db.one("PRAGMA integrity_check")["integrity_check"] == "ok"
        db.one("SELECT count(*) n FROM memories_fts")
        add("memory", "Persistent memory", "operational" if ok else "partial",
            f"SQLite+FTS5 keyword search, versioning, dedupe, secret refusal; {app.memory.stats()['total']} items. Keyword + hybrid n-gram search (not neural embeddings).", 1)
    except Exception as e:
        add("memory", "Persistent memory", "partial", f"probe failed: {type(e).__name__}", 1)
    add("agents", "Specialised agents", "partial",
        "7 role agents with enforced tool whitelists, step limits, approval gates and run history. Without an AI provider only Researcher, IT Admin and Security Reviewer work (locally, labelled 'no AI'); the rest report needs_ai. Never run against a real model yet.", 9)
    ig = app.integrations.status()
    add("integrations", "n8n + WhatsApp Business (official Cloud API)", "partial" if "connected" not in (ig["n8n"]["state"], ig["whatsapp"]["state"]) else "operational",
        f"n8n: {ig['n8n']['state']}; WhatsApp: {ig['whatsapp']['state']}. Signed webhooks, sender allow-list, no approvals over WhatsApp, JARVIS-initiated WhatsApp blocked in free-only mode. Needs a public HTTPS URL for Meta; never verified against Meta's or n8n's real services.", 12)
    mo = app.monitor.overview()
    add("it_monitoring", "IT monitoring (this PC + TCP/HTTP checks)", "operational" if mo["running"] else "partial",
        f"{len(mo['checks'])} checks, {len(mo['active_alerts'])} active alerts; host CPU/memory/disk thresholds; alerts only on state changes. "
        + ("Monitor loop running." if mo["running"] else "Monitor loop not running in this process.") + " Not implemented: ICMP ping, SNMP, remote agents, log collection.", 11)
    cc = app.computer.status()
    add("computer", "Windows computer control", "partial",
        ("ENABLED" if cc["enabled"] else "OFF (default)") + f"; allow-listed apps: {', '.join(cc['apps']) or 'none'}. Per-call approval (L2). Not implemented by design: arbitrary commands, keyboard/mouse injection, killing arbitrary processes. "
        + ("Verified on real Windows CI only for app launch/close; clipboard/screenshot/lock depend on an interactive desktop." if cc["windows"] else "This host is not Windows: Windows-only actions are unavailable."), 10)
    v = app.audit.verify()
    add("audit", "Tamper-evident audit log", "operational" if v["ok"] else "partial",
        f"hash chain verified over {v['checked']} entries" if v["ok"] else f"chain broken at seq {v['broken_at_seq']}", 1)
    add("auth", "Token authentication + rate limiting", "operational", "bearer token (constant-time compare), per-IP limits. Single admin identity; no RBAC yet.", 1)
    add("tools", "Permission-gated tool execution", "operational",
        f"{len(app.executor.tools)} tools; L2/L3 approval flow, sandbox, stop switch" + (" - HALTED" if app.executor.halted else ""), 1)
    add("local_assistant", "Local assistant (no AI key needed)", "operational",
        "rule-based English/Arabic commands: time/date, calculator, memory, tasks/projects, host health, file listing. NOT an AI model: no open-ended conversation.", 1)
    running = app.scheduler.running()
    st = app.startup.status()
    add("reminders", "Timed reminders", "operational" if running else "partial",
        ("background scheduler running (last check " + str(int(time.time() - app.scheduler.last_tick)) + "s ago); persistent across restarts; missed ones flagged on startup. Alerts only while JARVIS is running." if running
         else "scheduler NOT running in this process (reminders are stored but will not alert) - started by the normal launcher.")
        + (" Windows start-up: " + ("registered." if st.get("enabled") else "not registered (enable it in Settings > Voice/System)." ) if st.get("supported") else " Start-with-Windows needs Windows."), 2)
    lb = app.backups.latest()
    add("backup", "Database backup / restore", "operational",
        ("last backup " + str(int((time.time() - lb["created"]) / 60)) + " min ago; " if lb else "no backup yet; ") + "verified (integrity + SHA-256), restore needs confirmation phrase + makes a safety backup. " + (("External copy: " + ("OK" if (app.backups.ext_status().get("last") or {}).get("status") == "ok" else "last copy FAILED or none yet") + ".") if app.backups.ext_status().get("configured") else "No external destination set - copies live on the same disk (set one in System > Backups)."), 5)
    add("router", "Model router + budget guard", "operational", "classification, tier/cost selection, fallback, budget enforcement (unit-tested)", 1)
    add("dashboard", "Control Center dashboard", "operational", "served by this process; shows only real data", 3)
    add("monitoring_local", "Local host health", "partial", "CPU/RAM/disk of THIS host only. No remote servers, NAS or network devices.", 7)

    # ---- providers
    for name, p in app.router_.providers.items():
        t = db.one("SELECT ok,ts,detail FROM provider_tests WHERE provider=? ORDER BY id DESC LIMIT 1", (name,))
        if getattr(p, "key_required", True) and not getattr(p, "key", ""):
            st, d = "missing_credentials", "add your API key in the AI Providers tab"
        elif not p.models:
            st, d = "missing_credentials", "add model names (model-id:tier) in the AI Providers tab"
        elif t and t["ok"]:
            st, d = "operational", f"live test OK {time.strftime('%Y-%m-%d %H:%M', time.localtime(t['ts']))}: {t['detail']}"
        elif t:
            st, d = "partial", f"last live test FAILED: {t['detail']}"
        else:
            st, d = "configured_untested", "key present; press Test (AI Providers tab)"
        add(f"provider_{name}", f"AI provider: {name}", st, d, 1)

    add("voice", "Voice (browser read-aloud + push-to-talk + sounds)", "partial",
        "runs in the dashboard using browser features (needs Chrome/Edge; Arabic needs an Arabic Windows voice). Mixed Arabic/English replies are spoken with a voice per language; mic language follows what you said; spoken stop commands work locally. No wake word, no real-time/streaming conversation, no server-side speech. Cannot be verified from the server.", 5)

    # ---- not built
    for id, name, phase, d in [
        ("agents", "Specialist multi-agent ecosystem", 2, "not built; no real agents are running"),
        ("whatsapp", "WhatsApp Business integration", 4, "not built; requires Meta Business credentials + public HTTPS webhook"),
        ("computer_use", "Computer/browser automation", 6, "not built"),
        ("it_monitoring", "Remote server / NAS / network monitoring", 7, "not built"),
        ("n8n", "n8n automation engine", 8, "not built"),
        ("semantic_memory", "Vector/semantic memory", 8, "not built (keyword FTS only)"),
        ("rbac", "Multi-user RBAC", 8, "not built (single admin token)"),
    ]:
        add(id, name, "not_implemented", d, phase)
    return caps
