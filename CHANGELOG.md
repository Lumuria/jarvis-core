# Changelog

Versioning: `MAJOR.MINOR.PATCH`. **0.x** = every planned slice is built and tested, but not yet verified against real external services. **1.0.0** = first release verified with a real AI provider (Slice 7). Each release is published on GitHub as `vX.Y.Z` automatically by CI the first time a new number appears on `main`. The number lives in `jarvis_core/version.py` (a test keeps it in sync with this file).

Evidence labels: ✅ tested (Linux + real Windows CI) · ⚠️ partly simulated · ❓ not verified with the real service.

## 0.21.2 (2027-01-01) - signing in to the Windows app without copy/paste
Reported: in the Windows app the admin token could not be copied/pasted (console hidden, file hard to reach).
- The window now opens with the token in the URL *fragment* (`/#jt=...`, never sent to the server, erased from the address at once), so it is signed in even if the old in-page injection ran too early.
- Login page: new **Paste from clipboard** button (reads the clipboard and signs in; if the browser blocks it, it says to press Ctrl+V).
- Tray menu: **Copy admin token** (Windows clipboard) and **Open data folder**.
- Verified in headless Chrome: `/#jt=` signs in and clears the hash; the paste button signs in; a wrong token shows the login page. NOT verified inside the real WebView2 window on Windows.

## 0.21.1 (2026-12-31)
- Fix (found by Windows CI): on Windows the locked `jarvis.lock` cannot be read by a second launch, so it never learned the running copy's URL/UI mode. Details are now also written to `data/jarvis.info`.

## 0.21.0 (2026-12-31) - Windows app mode: own window + tray icon
JARVIS.exe now opens in its own window (WebView2, the Edge engine built into Windows 10/11) instead of a browser tab, and lives in the system tray.
- **Window:** same dashboard, same local server and auth. The admin token is handed to the window's own memory so it opens already signed in; theme/language are remembered between runs.
- **Tray icon:** Open / Open in browser / Quit. Closing the window with X hides it to the tray (reminders, monitoring, alerts keep running); only Quit stops JARVIS. A one-time notice says so.
- **Single copy:** launching JARVIS.exe again brings the running window to the front (no second copy, no extra browser tab).
- **Start with Windows** (`--background`) now starts in the tray with no window and no console box; click the icon to open.
- **Safe fallbacks:** if the GUI libraries or WebView2 fail, JARVIS keeps running and opens the browser as before. `--browser` or `JARVIS_UI=browser` forces the old behaviour. `python run_jarvis.py` in development is unchanged.
- New dependencies (used only in app mode): pywebview 6.2.1, pystray 0.19.5, Pillow 13.0.0. New app icon `packaging/jarvis.ico`.
- Tests: tests/test_window.py (10) with fake GUI libraries. NOT verified: that the window and tray icon actually appear on a real Windows desktop (CI only proves the exe still builds and serves; its smoke test prints the UI log line).

## 0.20.1 (2026-12-31) - Arabic completeness pass
- Scanned all 34 screens in Arabic mode for visible English text: 0 untranslated on Talk, Reminders, Memory, Agents, Projects, Monitoring, Backups, Usage, Computer/Desktop control and most of Voice/Integrations.
- Translated about 80 strings that were missing: reminder quick-times, voice sliders, backup/usage table headers, agent descriptions, AI-provider help texts and the dev-environment key warning, integration help, status words, notification-permission line, message meta line.
- Still English in Arabic mode (backend-provided, not translated on purpose for now): the ~88 tool descriptions in Approvals, capability notes in System > Overview, Roadmap rows, audit event codes, provider ids, the Calendar summary line.

## 0.20.0 (2026-12-23) - UI/UX redesign: calm command center
Full redesign of the dashboard shell and design system (same features, APIs, permissions and strict CSP; no new dependencies). Details: `docs/DESIGN.md`.
- **Identity:** graphite surfaces, one accent, no gradients on controls, new ring-and-core mark; light and dark themes.
- **Navigation:** sidebar grouped into Assistant / Automation / Control, collapsible to an icon rail (Ctrl/Cmd+B, remembered); breadcrumb + page title; vertical secondary menu (Settings no longer wraps onto two rows); bottom tab bar on phones.
- **Command palette (Ctrl/Cmd+K):** every page and sub-page, actions (stop/resume tools, theme, language, sidebar, shortcuts, sign out), recent pages, and memory search through the existing read-only API.
- **Shortcuts:** `?` help dialog, `g` then `t r m a p o y s` to jump to a page; ignored while typing.
- **States:** loading skeletons, dashed empty states, error box with "Try again"; page transition; reduced-motion support; skip link.
- **Fixes found by QA:** grid tiles widened the page on phones (hidden before by overflow-x), flex rows could not shrink, Arabic logo dots/breadcrumb separators were reversed.
- Tests: tests/test_ui_shell.py (7). Verified in headless Chrome only: every screen, EN/AR, 390/820/1366 px.

## 0.19.0 (2026-12-20) - new look
Visual redesign of the dashboard (same features, same strict CSP, no new dependencies):
- New design system: calmer dark palette with one accent, sentence-case headings instead of tiny uppercase labels, larger type and spacing, softer cards, consistent controls and focus rings.
- **Light theme** with a sun/moon button (remembers your choice; follows the system setting the first time).
- **Line icons (SVG)** instead of emoji in the navigation; the active page shows an accent marker instead of a solid cyan block; sub-pages are tabs with an underline.
- **Talk screen:** smaller orb, rounded message bubbles, a single rounded composer, suggestion chips only until your first message, quiet secondary controls.
- Mobile: bottom bar scrolls so every section is reachable. Arabic/RTL kept (markers and bubbles mirror).
- ✅ Checked in a real headless Chrome at 1366 px dark/light and 390 px, with no console errors; automated tests unchanged and passing. ❓ Not yet seen on your Windows screen or in Arabic by me; tell me what still bothers you.

## 0.18.0 (2026-12-20) - daily briefings and heads-up alerts
Inspired by "an assistant that only calls you when it matters".
- **Reminders > Briefing:** an optional morning (default 08:00) and evening (18:00) brief built from JARVIS's own data: calendar, reminders, tasks due, pending approvals, missed reminders, monitors that are down, memory-cleanup suggestions. Stored, shown in Notifications, and forwarded through the existing WhatsApp/n8n hook. A brief that is more than 6 h late (PC was off) is skipped instead of being delivered as fresh. One per kind per day.
- **Heads-ups (work even if briefs are off):** an event starting within 30 min and an approval waiting 15+ min, each pushed once.
- **Chat:** `morning brief`, `brief me`, `ملخص اليوم` (read-only tool `briefing_now`).
- **Safety:** it never reads your mailbox (email reads need approval, so they cannot run unattended), never sends or changes anything, a failing hook cannot stop reminders (periodic jobs are isolated). API `GET /api/briefing`, `PUT /api/briefing/config`, `POST /api/briefing/run`.
- ✅ tests/test_briefing.py (13). ❓ Real WhatsApp delivery of a brief not verified; not connected to ads/email platforms.

## 0.17.6 (2026-12-11) - weakness hunt
Found by probing, each fixed with a regression test (tests/test_hardening.py):
- **Medium - calculator hang (CPU DoS):** `calc` is level 1 (no approval) and `(((9**99)**99)**99)**99` ran for over 20 s because only the exponent was capped. Results above ~1200 digits are now refused ("number too large"), also for products.
- **Low - DNS-rebinding defence:** requests whose Host header is not localhost/127.0.0.1/::1 get HTTP 421 (the signed webhooks behind a tunnel are exempt; not applied when you deliberately bind 0.0.0.0).
- **Low - reminders:** a failing Windows toast or integration hook could abort the reminder loop (or the app at startup) and lose later reminders; now caught and audited, the in-app notification is always kept.
- **Low - data loss:** two overwrites of the same file within one second reused one backup name (first backup lost); names now use nanoseconds. `fs_write` also refuses non-text and >5M characters.
- **Low - unbounded reads:** `limit=-1` on audit and memory listings meant "no limit"; now at least 1.

## 0.17.5 (2026-12-11) - approval feedback + launch verification
- **Approvals tab:** "Approve & run" now shows the result (or the exact error) in the card itself. Before, a failed request was swallowed and a popup could be blocked, so it looked like nothing happened.
- **App launch:** JARVIS waits ~0.8 s and checks the process. If it died immediately it reports the exit code instead of "launched"; if it handed its window to another process (Calculator) it says so. ✅ tests/test_computer.py (+2). ❓ Whether a window actually appears on your desktop is not verified.

## 0.17.4 (2026-12-11) - test fix
- 0.17.3 failed Windows CI: the Windows temp dir lives under AppData, which the new folder rule refuses on purpose. Tests now relax only that rule for positive cases; the refusal itself stays tested. No product change.

## 0.17.3 (2026-12-11) - Desktop files/folders and opening apps
- **Why it failed before:** tools could only touch `data\\workspace` and there was no way in the UI to allow the Desktop; and apps need "Computer control" ON, but chat gave no hint and no "open notepad" command existed.
- **Settings > Allowed folders:** one button each for Desktop / Documents / Downloads (or any full path). Needs the typed phrase `ALLOW FOLDER`, is audited, persists in `data/allowed_folders.json`, can be revoked. Refused: drive roots, your whole user folder, Windows/Program Files/ProgramData/AppData/.ssh, and JARVIS's own data folder. `GET/POST /api/settings/folders`, `POST /api/settings/folders/remove`.
- **Chat:** `open notepad|calculator|paint|explorer|edge|chrome` (Arabic: `افتح المفكرة|الحاسبة|...`), `create folder X [on desktop]`, `create file X [on desktop] with text ...` (Arabic: `أنشئ مجلد X على سطح المكتب`). If Computer control is OFF, or the Desktop is not allowed yet, the reply says exactly what to turn on instead of failing; otherwise the normal approval card appears and nothing runs before you approve.
- ✅ tests/test_folders_apps.py (15) on Linux. ⚠️ The Windows Desktop path (`%USERPROFILE%\\Desktop`, OneDrive Desktop) and real app launch are covered by logic/simulation here; ❓ not yet verified on your PC.

## 0.17.2 (2026-12-10) - clearer provider errors + failure tests
- **Settings > AI providers:** a failed Save & test now adds a plain-language next step (English | Arabic) for HTTP 400/401/403 (key rejected: create a new one), 404 (model name belongs to another provider, e.g. a Gemini model typed into Groq), 429 (free quota: wait or switch) and 5xx/network. The hint never contains the key. ✅ tests/test_hardening.py. ❓ Hints are based on error text; not checked against every real provider message.
- **Failure injection:** all providers failing, 16 concurrent chat requests, and a rejected key/model entry never produce a 5xx or echo the key. Full suite run before release.

## 0.17.1 (2026-12-10) - audit hardening
- **Audit baseline:** full suite 489 passed / 1 failed. The failure was a time-of-day-dependent test (an event "now + 1h" crossed local midnight); tests/test_chat_ops.py and tests/test_calendar.py now use a fixed offset from the start of the day. No product bug. pip-audit: no known vulnerabilities in requirements.
- **Hardening (defense in depth):** `_save` in agents.py and orchestrator.py rejects column names that are not identifiers (the names were always code constants; bandit B608 was a false positive, now structurally impossible). The invisible-character filter in mail.py uses explicit `\u` escapes instead of raw bidi characters (bandit B613, same behaviour). The undo batch id checksum is marked `usedforsecurity=False`.
- **Failure injection:** a corrupt database stops startup with a clear error and leaves the file untouched. ✅ tests/test_hardening.py (4). Full suite: 493 passed, 19 skipped.

## 0.17.0 (2026-12-08) - Outlook + calendar import fidelity
- **Outlook / Microsoft 365 mail (Microsoft Graph):** `OutlookProvider` next to Gmail, same tools, same approvals (read/draft L2; send/forward/trash L3, never session-approved), same sanitizing and limits. OAuth2 + PKCE loopback (public client, secret optional, scopes offline_access + Mail.ReadWrite + Mail.Send), refresh-token rotation handled, 401 -> refresh -> retry. Send is verified by looking for the message in Sent Items (Graph's send returns no body); trash moves to Deleted Items and is verified. Choose the provider in Settings > Email (`PUT /api/email/provider`); credentials are stored separately per provider. ✅ tests/test_outlook.py (9) against a SIMULATED Graph server over real sockets; Gmail tests unchanged (20). ❓ NOT verified with a real Microsoft account (needs your Entra app registration); attachments are still listed by name only.
- **Calendar import:** `.ics` `TZID=` zones (unknown zone falls back to local) and `EXDATE` are honored; recurring events can skip a single occurrence (`Calendar.skip_occurrence`); export writes EXDATE. ✅ tests/test_calendar.py (12).

## 0.16.0 (2026-12-08) - tools from chat
- **Chat intents for Slices 15-23 (offline rule-based assistant, EN + AR):** `agenda`, `free time`, `add event <title> on YYYY-MM-DD HH:MM`, `review memory`, `forget <topic>`, `find file <name>`, `email status`, `list/check emails`, `list windows`. Every command goes through the ToolExecutor, so approvals, the computer-control gate, risk cards and audit behave exactly as in the Tools tab (adding an event, forgetting memory, reading mail and listing windows reply "needs your approval" and do nothing until approved). ✅ tests/test_chat_ops.py (8). ❓ Fixed phrases only; with a real AI provider (Slice 7) the model can call any tool itself.

## 0.15.1 (2026-12-08) - provider retries
- **Slice 7 (hardened, still not verified with a real account):** provider calls now retry transient failures (network error, HTTP 500/502/503/504) twice with backoff (0.5 s, 1.5 s); 400/401/403/429 are never retried and go straight to the router's health, cooldown and fallback logic, so a rate limit is not hammered. ✅ tests/test_providers_http.py (12) run over REAL TCP sockets against a local server that imitates the Groq (OpenAI-compatible) and Gemini wire formats: request shape and auth headers, token tracking, retry limits, malformed bodies, refused connection, fallback groq->gemini with health/usage rows, all-providers-down error. ❓ SIMULATED server: a real Groq/Gemini account is still unverified; it needs your own key in Settings > AI providers and the Save & test button. 1.0.0 stays blocked until then.

## 0.15.0 (2026-12-08) "Autonomous Desktop Command Center"
- **Slice 15 (built):** risk-based permissions (per-call risk, reason/target/expected on approval cards, limited session approvals, revoke, STOP withdraws them) ✅ unit-tested; desktop engine (windows, focus, min/max/restore, close without force-kill, type, hotkey, scroll, click, UI Automation find/invoke/read text) with refusal of credential/payment/security windows and secrets ✅ policy tests, ⚠️ real Windows test runs on CI only; Desktop control tab + execution timeline. NOT done: multi-step job runner, local-brain intents. Slices 16-24 and real AI providers (Slice 7) pending.

- **Slice 16 (built):** file/folder management inside the sandbox: search (name/text), info+SHA-256, duplicate finder (read only), organize plan -> apply with undo manifest, copy/move (never overwrite), mkdir, zip/unzip (zip-slip, symlink and zip-bomb refusal), folder delete to trash (strict approval, no session pre-approval, shows file count), restore, trash list; Files tab. ✅ tests/test_files.py (11, real files). NOT done: access to folders outside the sandbox (must be added by the owner as sandbox roots), natural-language file intents in chat.

- **Slice 17 (built):** secure PowerShell + Windows ops: `ps_explain` (dry run), `ps_run` (classifier: refuse / read-only L2 / change L3 with the exact script on the approval card; ConstrainedLanguage, non-elevated, 30 s, output cap + secret redaction), overview, processes, services, event log, network (fixed templates), service control (critical/security services refused) and process stop (system processes refused, verified). ✅ classifier tests (57, incl. obfuscation); ⚠️ real PowerShell tests run on Windows CI only. NOT done: software install/uninstall, elevation, scheduled tasks, registry writes (refused by design).

- **Slice 18 (built):** Gmail via OAuth2 (PKCE, loopback redirect, one-time state; refresh token + client secret only in the DPAPI store, never audited/returned). Tools: email_status, email_list/read (L2, session-approvable, content untrusted + sanitized + injection-flagged), email_draft (L2, never sends), email_send / email_forward / email_trash (L3, never session-approved; card shows recipients, subject, body start, warns when an email was read moments earlier). Limits: 10 recipients, no secrets, 20 sends/day, no attachments, trash only (no permanent delete scope). Email tab. ✅ 20 tests over real sockets against a SIMULATED Google server; ❓ NOT verified with a real Gmail account (needs your Google OAuth client). Outlook: provider interface ready, not implemented.

- **Slice 19 (built):** browser automation over the Chrome DevTools Protocol (no new dependency): JARVIS's own Chrome/Edge window with an empty isolated profile; every request passes a network policy (http/https only, no loopback/private/link-local/metadata, redirects and sub-resources included); downloads denied; dialogs dismissed; popups folded into the tab. Tools: browser_status/open/read/type/click/screenshot/close. Page text untrusted (sanitized, injection-flagged); typing refused into password/code/card fields, for secrets and on sign-in/payment pages; destructive-sounding controls = strict approval; STOP closes the browser. ✅ 9 tests against a REAL headless Chrome (Linux) + real Chrome on Windows CI; ❓ not verified on real sites or on your PC. Not done: file upload, multi-tab, cookie/login reuse (by design).

- **Slice 20 (built):** visual desktop understanding, modular and on request only: `vision_describe` (UI Automation, password values never read), `vision_capture` (PrintWindow of ONE window, PNG in the data folder), `vision_ocr` / `vision_find_text` (Windows OCR or optional Tesseract; temp image deleted; click coordinates relative to the window), `vision_verify` (UIA text first, then controls), `vision_status` (honest provider availability). No continuous capture: min 2 s between captures, 30/hour, each audited (app name only); sign-in/payment/security windows and password managers refused; output untrusted + redacted. ✅ pure/policy tests everywhere, real-Windows tests on CI (OCR test skips if Windows has no OCR language). NOT done: understanding pictures/icons (needs a vision-capable AI provider), screen recording.

- **Slice 21 (built):** agent orchestration. 5 new roles (Desktop Operator, File Manager, Email Assistant, Browser Agent, Verifier) on top of the 7 existing ones; none holds an irreversible tool (no delete, send, forward, scripts, service/process control, close window, blind click). A central `Orchestrator` is the only thing that starts agents: goal -> validated plan (<=6 steps, from you or an AI planner) -> sequential agent runs -> independent Verifier. Every tool call keeps the normal whitelist + risk + human approval; an approval pauses the workflow (`waiting_approval`), rejection/STOP/cancel end it, plan output is untrusted data for the next step. `completed` only when the Verifier answers `VERIFIED: yes`; otherwise `unverified` / `executed_unverified` (no AI). API /api/workflows*, Workflows panel with the 6-stage timeline. ✅ tests/test_orchestrator.py (15, scripted model = SIMULATED LLM); ❓ not verified with a real AI planner/verifier (Slice 7).
- **Slice 22 (built):** local calendar & productivity (`calendar_.py`). Events with time zone, recurrence (daily/weekly/monthly), conflict detection, free-slot search, daily briefing (events + tasks due + reminders), optional reminder N minutes before (a real scheduler reminder, removed when the event is cancelled), .ics import/export (imported text sanitized as untrusted; duplicates skipped by UID). Tools: calendar_agenda/briefing/free (L1), calendar_add/update/cancel/import_ics (L2, approval card shows any CONFLICT). API /api/calendar/*, UI Reminders > Calendar. ✅ tests/test_calendar.py (10). ❓ No Google/Outlook sync (not implemented); all-day/multi-timezone ICS is basic (TZID parameters are not honored, floating times use the local zone).
- **Slice 23 (built):** memory curation + personalization. Memories can be pinned (retrieved first) or archived (kept, restorable, never used in answers); usage is tracked (`use_count`, `last_used`); `memory_review` / `/api/memory/review` only SUGGESTS near-duplicate groups and stale entries (never auto-merges or deletes); `forget` previews matches then deletes on confirm. A validated profile (name, language, tone, length, short notes; secrets refused, notes fenced as untrusted) is added to the model prompt as style-only preferences. Tools: memory_review (L1), memory_archive (L2), memory_forget (L3, card lists what will be deleted). UI: Memory > Personalization. ✅ tests/test_memory_plus.py (9). ❓ Duplicate/stale detection is keyword-overlap based (no semantic merge); nothing is learned about you automatically; profile reaches a real AI only once a provider is configured (Slice 7).
- **Slice 24 (built):** integration + security audit. `tests/test_security_audit.py` sweeps the whole app: every API route rejects missing/wrong tokens (except the documented public ones), every tool has a valid level and state-changing tools are not level 1, irreversible tools are level 3, no agent holds level-3 or computer-control tools, secrets never reach the audit log/memory/profile, the audit hash chain stays intact, the UI keeps a strict CSP with no inline script/innerHTML/eval, STOP blocks tool execution and approvals until resumed. Static scan: no shell=True, os.system, pickle, TLS-verify-off or hard-coded keys in `jarvis_core`. ✅ Linux + Windows CI. ❓ Not an independent third-party penetration test; real Gmail/AI/NAS/Meta/n8n and the exe on the owner's own PC remain unverified (see IMPLEMENTATION_STATUS).
- Web edition (`web/jarvis-web.html`) only carries the version label; the new desktop/automation features exist only in the Windows app.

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
