# Changelog

Versioning: `MAJOR.MINOR.PATCH`. **0.x** = every planned slice is built and tested, but not yet verified against real external services. **1.0.0** = first release verified with a real AI provider (Slice 7). Each release is published on GitHub as `vX.Y.Z` automatically by CI the first time a new number appears on `main`. The number lives in `jarvis_core/version.py` (a test keeps it in sync with this file).

Evidence labels: ✅ tested (Linux + real Windows CI) · ⚠️ partly simulated · ❓ not verified with the real service.

## Unreleased (toward 0.15.0 "Autonomous Desktop Command Center")
- **Slice 15 (in progress):** risk-based permissions (per-call risk, reason/target/expected on approval cards, limited session approvals, revoke, STOP withdraws them) ✅ unit-tested; desktop engine (windows, focus, min/max/restore, close without force-kill, type, hotkey, scroll, click, UI Automation find/invoke/read text) with refusal of credential/payment/security windows and secrets ✅ policy tests, ⚠️ real Windows test runs on CI only; Desktop control tab + execution timeline. NOT done: multi-step job runner, local-brain intents. Slices 16-24 and real AI providers (Slice 7) pending.

- **Slice 16 (built):** file/folder management inside the sandbox: search (name/text), info+SHA-256, duplicate finder (read only), organize plan -> apply with undo manifest, copy/move (never overwrite), mkdir, zip/unzip (zip-slip, symlink and zip-bomb refusal), folder delete to trash (strict approval, no session pre-approval, shows file count), restore, trash list; Files tab. ✅ tests/test_files.py (11, real files). NOT done: access to folders outside the sandbox (must be added by the owner as sandbox roots), natural-language file intents in chat.

- **Slice 17 (built):** secure PowerShell + Windows ops: `ps_explain` (dry run), `ps_run` (classifier: refuse / read-only L2 / change L3 with the exact script on the approval card; ConstrainedLanguage, non-elevated, 30 s, output cap + secret redaction), overview, processes, services, event log, network (fixed templates), service control (critical/security services refused) and process stop (system processes refused, verified). ✅ classifier tests (57, incl. obfuscation); ⚠️ real PowerShell tests run on Windows CI only. NOT done: software install/uninstall, elevation, scheduled tasks, registry writes (refused by design).

- **Slice 18 (built):** Gmail via OAuth2 (PKCE, loopback redirect, one-time state; refresh token + client secret only in the DPAPI store, never audited/returned). Tools: email_status, email_list/read (L2, session-approvable, content untrusted + sanitized + injection-flagged), email_draft (L2, never sends), email_send / email_forward / email_trash (L3, never session-approved; card shows recipients, subject, body start, warns when an email was read moments earlier). Limits: 10 recipients, no secrets, 20 sends/day, no attachments, trash only (no permanent delete scope). Email tab. ✅ 20 tests over real sockets against a SIMULATED Google server; ❓ NOT verified with a real Gmail account (needs your Google OAuth client). Outlook: provider interface ready, not implemented.

- **Slice 19 (built):** browser automation over the Chrome DevTools Protocol (no new dependency): JARVIS's own Chrome/Edge window with an empty isolated profile; every request passes a network policy (http/https only, no loopback/private/link-local/metadata, redirects and sub-resources included); downloads denied; dialogs dismissed; popups folded into the tab. Tools: browser_status/open/read/type/click/screenshot/close. Page text untrusted (sanitized, injection-flagged); typing refused into password/code/card fields, for secrets and on sign-in/payment pages; destructive-sounding controls = strict approval; STOP closes the browser. ✅ 9 tests against a REAL headless Chrome (Linux) + real Chrome on Windows CI; ❓ not verified on real sites or on your PC. Not done: file upload, multi-tab, cookie/login reuse (by design).

- **Slice 20 (built):** visual desktop understanding, modular and on request only: `vision_describe` (UI Automation, password values never read), `vision_capture` (PrintWindow of ONE window, PNG in the data folder), `vision_ocr` / `vision_find_text` (Windows OCR or optional Tesseract; temp image deleted; click coordinates relative to the window), `vision_verify` (UIA text first, then controls), `vision_status` (honest provider availability). No continuous capture: min 2 s between captures, 30/hour, each audited (app name only); sign-in/payment/security windows and password managers refused; output untrusted + redacted. ✅ pure/policy tests everywhere, real-Windows tests on CI (OCR test skips if Windows has no OCR language). NOT done: understanding pictures/icons (needs a vision-capable AI provider), screen recording.

- **Slice 21 (built):** agent orchestration. 5 new roles (Desktop Operator, File Manager, Email Assistant, Browser Agent, Verifier) on top of the 7 existing ones; none holds an irreversible tool (no delete, send, forward, scripts, service/process control, close window, blind click). A central `Orchestrator` is the only thing that starts agents: goal -> validated plan (<=6 steps, from you or an AI planner) -> sequential agent runs -> independent Verifier. Every tool call keeps the normal whitelist + risk + human approval; an approval pauses the workflow (`waiting_approval`), rejection/STOP/cancel end it, plan output is untrusted data for the next step. `completed` only when the Verifier answers `VERIFIED: yes`; otherwise `unverified` / `executed_unverified` (no AI). API /api/workflows*, Workflows panel with the 6-stage timeline. ✅ tests/test_orchestrator.py (15, scripted model = SIMULATED LLM); ❓ not verified with a real AI planner/verifier (Slice 7).
- **Slice 22 (built):** local calendar & productivity (`calendar_.py`). Events with time zone, recurrence (daily/weekly/monthly), conflict detection, free-slot search, daily briefing (events + tasks due + reminders), optional reminder N minutes before (a real scheduler reminder, removed when the event is cancelled), .ics import/export (imported text sanitized as untrusted; duplicates skipped by UID). Tools: calendar_agenda/briefing/free (L1), calendar_add/update/cancel/import_ics (L2, approval card shows any CONFLICT). API /api/calendar/*, UI Reminders > Calendar. ✅ tests/test_calendar.py (10). ❓ No Google/Outlook sync (not implemented); all-day/multi-timezone ICS is basic (TZID parameters are not honored, floating times use the local zone).

## 0.14.0 "Command Center" - 2026-12-06
First consolidated release: everything built so far in one numbered version.
- **Core (Slices 1-3):** FastAPI + SQLite (WAL, FTS5), admin token, rate limit, memory, permission-gated tools with approvals (L1/L2/L3), hash-chained audit, projects/tasks, usage and cost, model router with free-only billing guard. ✅
- **0.4 DPAPI credential store** ✅ (real second Windows user checked on CI)
- **0.5 Background reminders + Windows toast** ✅
- **0.6 Backups + external destination (drive/NAS/UNC)** ✅ (real NAS ❓)
- **0.8 Documents + hybrid semantic search** (PDF/DOCX/TXT/MD, Arabic normalisation) ✅
- **0.9 Agents** (8 agents, hard tool whitelists) ⚠️ (without AI only 3 run locally)
- **0.10 Safe computer control** (off by default, allow-list, per-call approval) ✅
- **0.11 IT monitoring** (TCP/HTTP checks, CPU/RAM/disk, alerts) ✅
- **0.12 n8n + WhatsApp Business (Meta Cloud API)** (signed webhooks, outbox, allow-list, free-window guard) ⚠️ real Meta/n8n ❓
- **0.13 Arabic/English voice** (per-language voices, conversation mode, EN/AR mic switch, local stop commands) ⚠️ browser dependent
- **0.14 Complete bilingual UI + real exe run test** (all tabs Arabic/English, RTL, mobile) ✅; `JARVIS.exe` is started and driven over HTTP on Windows CI (18 checks).
- **Audit fixes in this release:** tunnel guard (proxied requests reach only the two signed webhooks), n8n URL validation (link-local), exe build flags, mic language logic rewritten (browsers cannot detect the spoken language from the transcript).
- **JARVIS Web** (`web/jarvis-web.html`): browser edition for Claude artifacts. Local assistant + Claude answers (no API key). No files/monitoring/backup/WhatsApp. ⚠️ mic/speech depend on the host app.
- Tests: 300 passed / 3 skipped on Windows CI.

### Known gaps carried into the next versions
- ❓ No real AI provider call yet (keys deferred) -> blocks 1.0.0.
- ❓ Real WhatsApp, n8n, NAS, human-visible toast, exe on the owner's PC.
- ❌ Wake word, streaming voice, OCR, neural embeddings, multi-user, PostgreSQL, encrypted backups, DPAPI-protected admin token.

## Planned
- **0.15.x** fixes found while the owner tests 0.14.0 on his own PC.
- **1.0.0** Slice 7 verified: owner enters a free provider key in Settings > AI providers, "Test" passes, a real chat answer is recorded in `IMPLEMENTATION_STATUS.md`.
