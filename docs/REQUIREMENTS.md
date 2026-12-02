# Requirements traceability

Source of truth: `docs/make_requirements.py`. Full original text: `SPEC_ORIGINAL.md` (nothing removed).

| § | Area | Phase | Status | Notes |
|---|---|---|---|---|
| 1 | Core identity | P1 | **partial** | Identity/honesty rules are in the system prompt sent to models. The 12 professional roles are not separate capabilities; they rely on the underlying model. |
| 2 | Personality & communication | P1 | **partial** | Prompt enforces honesty + Arabic/English rules; memory search handles Arabic text (tested). Syrian-Arabic style quality is unverified until a real provider is connected. |
| 3 | Central intelligence (Brain) | P1 | **partial** | Done: intent classification, memory retrieval, routing, bounded tool loop, conversation persistence, audit. Missing: task decomposition, delegation to agents, result validation, project-context awareness, health/budget awareness in prompts. |
| 4 | Multi-model AI + router + cost control | P1 | **partial** | Done & tested with mocks: tier/cost-aware router, fallback, Anthropic/OpenAI/Gemini adapters, monthly budget guard, token+cost tracking. Missing: live verification of adapters (needs keys), per-provider limits, context-capacity routing, image/voice models, result-quality retry, pre-run cost approval prompts. |
| 5 | Multi-agent ecosystem (10 agents) | P2 | **planned** | Nothing running. Phase 2 will add real sub-agent execution with per-agent prompts, tool scopes and a QA verifier; simulated roles will be labelled as such. |
| 6 | Control Center dashboard | P3 | **partial** | Done: login, Command Center (live capability probe, host health), Chat, Memory Explorer, Tools & Approvals, Projects, Audit (+verify), Usage & Cost, Roadmap. Missing: Agents panel (needs P2), Automation Center (P8), remote system monitoring (P7). |
| 7 | WhatsApp integration | P4 | **planned** | Not built. Needs Meta WhatsApp Business Cloud API credentials, a public HTTPS webhook, approved templates. Number is reserved in config (JARVIS_WHATSAPP_NUMBER). |
| 8 | Voice JARVIS | P5 | **partial** | Done (browser-based): push-to-talk via browser speech recognition, read-aloud via browser/Windows voices (English + Arabic if an Arabic voice is installed), sound effects. Missing: wake word, real-time interruptible conversation, server-side STT/TTS, voice via WhatsApp. |
| 9 | Computer use & browser automation | P6 | **partial** | Done: sandboxed file list/read/write/delete with backups/trash and approval gates, stop switch, execution log. Missing: apps, browser, forms, dev-project automation, desktop companion. |
| 10 | Persistent memory & knowledge | P1 | **partial** | Done & tested: 13 categories, FTS5 keyword retrieval, dedupe, versions, edit/delete, secret refusal, survives restart. Missing: semantic/vector search, knowledge relationships, per-project context resume, document object storage. |
| 11 | Project management & scheduling | P3 | **partial** | Done: projects, tasks, status, priority, progress. Missing: scheduler/reminders, deadline/blocker detection, daily/weekly summaries, calendar integration. |
| 12 | IT infrastructure & monitoring | P7 | **partial** | Done: local-host CPU/RAM/disk/uptime only. Missing: servers, network, NAS/Synology, Prometheus/Grafana, alerting & remediation workflow. |
| 13 | Software development ecosystem | P6 | **planned** | Not built as an agent workflow (inspect repo -> plan -> edit -> test -> report). Depends on P2 agents + P6 sandboxed shell. |
| 14 | Business intelligence & operations | P2 | **planned** | Not built. Document generation and BI agent planned after agents + file formats. |
| 15 | Marketing & creative | P2 | **planned** | Not built; text work will come via a marketing agent, image/video via optional tools. |
| 16 | Documents, files & data | P6 | **partial** | Done: read/write UTF-8 text in sandbox with backups. Missing: PDF/DOCX/XLSX/PPTX/images/archives, summarise/compare/convert pipelines. |
| 17 | Automation engine (n8n) | P8 | **planned** | Not built. |
| 18 | Security, privacy & permissions | P1 | **partial** | Done & tested: L1/L2/L3 approvals bound to argument hash, exact-phrase L3 confirm, expiry, sandbox (symlink/.. safe), stop switch, bearer auth + rate limit, secret refusal/redaction, tamper-evident audit, untrusted-content wrapping, CSP headers. Missing: RBAC/multi-user, TLS (use reverse proxy), encryption at rest, secret vault, session management, retention controls. |
| 19 | Proactive intelligence | P8 | **planned** | Not built. |
| 20 | System architecture & stack | P1 | **partial** | Built on FastAPI + SQLite + vanilla JS dashboard. Production target (PostgreSQL+pgvector, Redis, Next.js, LangGraph, Docker Compose, reverse proxy/HTTPS) is designed in docs/ARCHITECTURE.md but not built. |
| 21 | Multi-platform experience | P3 | **partial** | Responsive web UI done. Desktop companion, mobile app, WhatsApp, voice and cross-channel task tracking not built. |
| 22 | Reliability & quality control | P1 | **partial** | Done: errors captured and surfaced, no silent fake fallback (offline stub is labelled), failures audited. Missing: QA agent, automated verification of generated work. |
| 23 | User experience & command interface | P3 | **partial** | Natural-language chat + /commands + dashboard. Intent-to-tool selection quality depends on a real model (untested here). |
| 24 | Implementation roadmap | P1 | **implemented** | docs/ROADMAP.md: 8 phases with exit criteria. P1 complete; P3 partially. |
| 25 | First startup procedure | P1 | **partial** | Live capability probe covers environment/provider/memory/security checks and states what is NOT available. Missing: automated initial project scaffolding and spoken/written intro flow. |
| 26 | Final operating directives | P1 | **partial** | Honesty/verification directives are enforced in code where possible (capability truth table, labelled offline mode, audit). |
