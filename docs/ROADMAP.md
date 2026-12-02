# Implementation roadmap (realistic)

Rule: a feature is "operational" only when a test or live probe proves it. Dashboard `Roadmap` tab and `docs/REQUIREMENTS.md` track status per spec section.

| Phase | Scope | Exit criteria | Status |
|---|---|---|---|
| **P1 Core** | Backend, auth, router, memory, tool executor, audit | Test suite green; live provider test passes with a real key | **Built & tested (mocked providers). Live LLM verification pending keys.** |
| **P2 Agents** | Real sub-agents (research, engineering, infra, security, UX, BI, marketing, data, PM, QA), delegation, verifier | Each agent has scoped tools + eval cases; QA agent blocks unverified output | Planned |
| **P3 Control Center** | Dashboard, projects, usage, memory, audit | All panels show real data only | **Mostly built** (Agents + Automation panels wait for P2/P8) |
| **P4 WhatsApp** | Cloud API webhook, identity allow-list (one number), approvals over chat, file delivery | Signed-webhook verified; round-trip message test with real Meta sandbox | Planned - needs Meta credentials + public HTTPS |
| **P5 Voice** | Push-to-talk STT/TTS, Arabic+English | Recorded round-trip test | Planned |
| **P6 Computer/Dev** | Sandboxed shell, repo workflows, browser automation, doc formats (PDF/DOCX/XLSX) | Executes a real change in a test repo with tests passing | Planned |
| **P7 IT monitoring** | Prometheus/SSH/SNMP/Synology API read-only first, alert pipeline | Detect an induced failure on a test host | Planned |
| **P8 Advanced** | n8n, pgvector semantic memory, proactive reports, RBAC, PostgreSQL migration | Migration test; recall benchmark | Planned |

## Next concrete steps
1. Export `JARVIS_ANTHROPIC_API_KEY`, start the server, press **Test** on the provider row (turns the status from `configured_untested` to `operational` only on a real success).
2. Phase 2: agent runner on the existing router + executor (agents reuse the same permission gates).
3. Phase 4 prerequisites (user action): Meta Business account, WhatsApp Cloud API app, permanent token stored via environment, public HTTPS URL.
