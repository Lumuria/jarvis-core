# J.A.R.V.I.S. Implementation Status

Last updated: 2026-12-04 (slices 1-3). Statuses are exact; nothing is listed as working unless a test or live check proves it.
"Simulated HTTP" = tests use a fake network to check JARVIS's own logic. That does NOT prove a real provider works.

## Slice 1 - Billing guard, provider states, new providers  (DONE)
| Item | Status | Evidence |
|---|---|---|
| Defaults: hybrid / free_only / allow_paid=false / budget 0 | Done | `test_defaults_are_free_only` |
| Paid/unverified provider gets **zero** network calls (chat and Test button) | Done | `test_paid_provider_makes_zero_network_calls`, `test_test_button_is_also_blocked` |
| Frontend cannot bypass (extra request fields, settings endpoints, no endpoint can enable paid) | Done | `test_frontend_cannot_bypass_via_request_fields`, `test_no_endpoint_can_enable_paid` |
| Paid needs BOTH `JARVIS_ALLOW_PAID=true` and `JARVIS_BILLING_MODE=paid_allowed` (env only) | Done | `test_paid_requires_both_flags` |
| "Free for my account" declaration (user's own claim; persisted; revocable) | Done | `test_free_declaration_*` |
| Never silently switches to paid when free ones are down | Done | `test_all_blocked_never_silently_uses_paid` |
| Provider states: NOT_CONFIGURED, REQUIRES_AUTHENTICATION, CONNECTED, INVALID_KEY, RATE_LIMITED, QUOTA_EXCEEDED, UNAVAILABLE, DISABLED | Done (simulated HTTP) | `test_state_*`, `test_error_states`, `test_disabled_state` |
| CONNECTED only after a successful real request | Done | `test_state_requires_authentication_until_real_test` |
| Rate-limit cooldown (no hammering) | Done | `test_rate_limit_cooldown_stops_hammering` |
| GitHub Models adapter (`models.github.ai/inference/chat/completions`, PAT with models:read) | Code done; endpoint from official docs; **never called for real** | `test_new_providers_registered_with_official_endpoints` |
| xAI adapter (`api.x.ai/v1/chat/completions`) | Code done; endpoint from official docs; **never called for real** | same |
| Real authenticated calls to ANY provider | **NOT VERIFIED** - no API key available to the developer. Needs the user's own key. | - |

## Slice 2 - Reminder scheduler  (DONE, with limits)
| Item | Status | Evidence |
|---|---|---|
| Persistent reminders (SQLite), background thread | Done | `test_background_thread_really_fires` (real clock/thread) |
| Survives restart (future one still fires) | Done | `test_survives_restart_future_reminder_still_fires` |
| Missed reminders flagged, delivered exactly once after restart | Done | `test_restart_after_due_time_reports_missed_exactly_once` |
| Duplicate prevention (DB unique constraint) | Done | `test_duplicate_occurrence_is_blocked_by_database` |
| Daily/weekly/monthly/every-N recurrence, time-zone/DST aware | Done | `test_daily_weekly_monthly_recurrence`, `test_recurrence_respects_timezone_dst` |
| Edit, delete, snooze, complete | Done | `test_snooze_edit_done_delete` |
| Natural language EN/AR ("remind me in 10 minutes...", "ذكرني بعد 5 دقائق...") | Done | `test_parse_*`, `test_chat_sets_real_reminder` |
| Dashboard Reminders tab + toast (snooze/done/dismiss) + browser notification | Done, browser-tested (Chrome, headless) | manual Playwright run |
| Start-with-Windows (HKCU Run key, `--background`) | Logic tested with fake registry; real-registry round trip **passed on Windows CI** (run 9155353). It first failed on a fresh profile with no Run key; fixed with CreateKeyEx | `test_startup_manager_logic_*`, `test_real_windows_registry_roundtrip` |
| Windows toast notification (PowerShell) | Superseded: see Slice 5 (verified accepted by Windows on CI) | - |
| Alerts when JARVIS is closed | **Not possible by design.** Missed ones appear on next start. | - |

## Slice 3 - Backup, restore, memory export  (DONE, with limits)
| Item | Status | Evidence |
|---|---|---|
| Consistent online backup (SQLite backup API) + integrity check + SHA-256 manifest | Done | `test_backup_roundtrip_*` |
| Restore brings back memories AND reminders; makes a safety backup first (undo possible); audit chain stays valid | Done | `test_backup_roundtrip_restore_restores_memory_and_reminders` |
| Restore needs exact phrase `RESTORE <name>` (enforced by API, not just UI) | Done | `test_restore_needs_exact_phrase` |
| Tampered/damaged backup detected and refused; live data untouched | Done | `test_tampered_backup_is_detected_and_refused` |
| Path traversal / bad names rejected | Done | `test_bad_names_rejected` |
| Backups and config snapshot contain no API keys | Done | `test_backups_contain_no_secrets` |
| Automatic daily backup (+ on start), keep 14 | Done | `test_auto_backup_once_per_day_and_prune`, `test_background_backup_thread_runs` |
| Memory export (JSON) | Done | `test_memory_export` |
| Backup stored only on the same disk | **Limit** - user must copy elsewhere | - |
| Config *restore* (providers/free flags) from a backup | **Not implemented** (config is saved in manifest only) | - |

## Slice 4 - Encrypted credential storage (Windows DPAPI)  (DONE, with limits)
Evidence: GitHub Actions run 47418228119 on `windows-latest`, commit 49e2b93: 162 tests passed, 2 skipped (the skips are the "not Windows" tests); cross-user step PASS.
| Item | Status | Evidence |
|---|---|---|
| Keys encrypted with real Windows DPAPI (current user + app entropy) in `data/secrets.dat` | **Verified on real Windows CI** | `test_dpapi_roundtrip_*`, `test_dpapi_full_api_flow_no_leaks` |
| No plaintext (UTF-8 or UTF-16) key bytes on disk; ciphertext randomised per encryption | **Verified on Windows CI** | `test_dpapi_roundtrip_ciphertext_differs_and_no_plaintext_on_disk`, `test_dpapi_blob_is_randomised_per_encryption` |
| Another Windows user cannot decrypt | **Verified on Windows CI** with a real second local account (control: same user OK; other user `DECRYPT_FAILED`) | `tests/ci/dpapi_wronguser.py` (first attempts were INCONCLUSIVE because the second user could not be created; fixed) |
| Tampered / non-base64 blob -> "unreadable", never crashes | Verified on Windows CI | `test_dpapi_tampered_blob_is_unreadable` |
| Different app entropy cannot decrypt | Verified on Windows CI (not a substitute for the cross-user test) | `test_dpapi_wrong_application_entropy_cannot_decrypt` |
| Migration from `provider_settings.json`: preserves keys + models + free flag; verify-then-remove; idempotent | Done (any OS + real DPAPI on Windows) | `test_migration_*`, `test_dpapi_migration_end_to_end` |
| Interrupted migration is recoverable (crash before store write, after store write before cleanup, half-written temp file, failed verification) | Done | `test_crash_*`, `test_half_written_temp_file_is_ignored`, `test_verification_failure_keeps_plaintext` |
| Corrupted/other-backend `secrets.dat` set aside (not overwritten), app keeps working | Done | `test_corrupted_file_is_set_aside_*`, `test_unreadable_key_gives_safe_state_and_no_crash` |
| Replace, rotate (verify new key with a real request, roll back to old on failure), delete | Done (rotation uses simulated HTTP) | `test_rotation_*`, `test_delete_removes_key_everywhere_*` |
| No key in API responses, audit log, SQLite, backups, Git | Done | `test_key_never_in_responses_logs_db_or_backups` |
| Secret filter now also catches Groq `gsk_`, xAI `xai-`, GitHub `github_pat_` keys (gap found by these tests) | Done | `test_secret_detector_covers_all_supported_providers` |
| Non-Windows fallback labelled "NOT encrypted, file-permissions-only" in API and UI | Done | `test_default_backend_matches_os_and_is_labelled_honestly` |
| Admin token (`data/admin.token`) | **Not DPAPI-protected** (owner-only file permissions) | see SECURITY_STATUS.md |
| Dependency pinning | Added: fastapi 0.165.1 + opentelemetry-api 1.46.0 crashed every API test on a fresh install; requirements are now pinned to the last green set | CI run 47417522241 |

## Slice 5 - Windows toast + reliable background reminders  (DONE, one thing cannot be proven by CI)
Evidence: GitHub Actions `windows-latest` run 47423952532 (commit f7d43da): 180 passed, 3 skipped; cross-user DPAPI step still PASS.
| Item | Status | Evidence |
|---|---|---|
| Native toast via WinRT/PowerShell with JARVIS's own registered AppUserModelID (HKCU, no admin) | **Windows accepted it on a real runner**: `setting=Enabled`, toast stored in Action Center history (count >= 1 asserted) | `test_real_toast_call_executes_and_reports_honestly`, `test_real_aumid_registration_in_registry` |
| A human actually SEEing the pop-up | **NOT VERIFIED** - CI has no interactive desktop. Use the new "Send test notification" button on your PC. | - |
| Honest reporting: notifications disabled / Focus Assist / unknown state is reported as a problem, never as success | Done | `test_disabled_notifications_are_reported_not_hidden`, `test_unknown_state_is_not_claimed_as_displayed` |
| Toast text can't inject PowerShell (passed via env vars) | Done | `test_text_goes_through_environment_not_script_text` |
| Real-process reminder firing (actual `python -m jarvis_core`, real scheduler thread) | Verified on Linux **and Windows CI** | `test_real_process_fires_reminder_in_background_thread` |
| Hard kill (crash) then restart: overdue reminder delivered exactly once as MISSED, not duplicated after further restarts | Verified on Linux and Windows CI | `test_hard_kill_then_restart_delivers_once_and_never_twice` |
| Future reminder survives a hard kill and still fires | Verified on Linux and Windows CI | `test_future_reminder_survives_kill_and_still_fires` |
| Single instance per data folder (second copy refused, exit 3; lock auto-released when the process dies) | Verified on Linux and Windows CI | `test_second_instance_refused_and_lock_survives_crash` |
| Start-with-Windows: the REAL registered command string, executed like Windows would, brings JARVIS up | Verified on Windows CI (uses the dev `python -m` form; the packaged exe form is the same code path but not separately run) | `test_registered_startup_command_really_starts_jarvis` |
| `--background`: console window hidden (Windows), log written to `data/jarvis.log` | Log verified; **hidden window not verifiable on CI** | `test_real_process_fires_*` (log) |
| "Send test notification" button (reports each channel honestly) | Done | `test_test_notification_endpoint_reports_channels_honestly` |
| Reminders while JARVIS is not running | **Impossible by design**; missed ones show on next start | - |
| Reminders while the PC is asleep | Fire late as MISSED when it wakes (same code path as restart); not separately tested | - |

## Slice 6 - External backup destination  (DONE)
- Destination = any absolute folder (local drive, USB, mapped drive, UNC share). Validated: absolute, existing/creatable, a directory, not a drive root, not JARVIS's own data/backup folder (or a parent/child of it), real write+read+delete probe.
- Every backup is copied atomically (`.part` then rename), re-verified (SHA-256 vs manifest + `PRAGMA integrity_check`); a copy that fails verification is deleted. Only DB + manifest are copied - never `secrets.dat` or keys.
- Destination offline/failed => the local backup is still made; failure is recorded and shown (never reported as success). `Copy missing backups now` catches up.
- Disaster restore: verified external copy -> local folder -> normal restore (phrase `RESTORE <name>`, pre-restore safety backup). Tampered external copy is detected and refused with nothing changed.
- Settings-only restore (`RESTORE CONFIG <name>`): model lists + free declarations only; never keys, billing_mode, allow_paid or budget.
- External retention for auto copies (default 30). UI panel in System > Backups.
- Tests: tests/test_external_backup.py (9 pass, 1 Windows-only skipped on Linux). Full suite locally: 182 passed / 11 skipped (also under ASCII locale).
- Windows CI run 47491824312 (commit with fix): 190 passed / 3 skipped, including the real UNC admin-share test (`\\localhost\C$\...`). That test first FAILED (run 47491601139): SQLite cannot be opened in place on a network share, so external copies are now verified (SHA-256 + integrity_check) on a local temp copy.
- NOT verified: a real NAS (tests use a temp dir as stand-in); the real UNC admin-share test runs only on Windows CI and skips if the share is unreachable. Config-restore does not restore keys by design. External copies are unencrypted (they contain memory text).

## UI refresh (interim, before Slice 14)  (DONE, visual check only)
- New dark Command Center shell: left sidebar (desktop) / bottom tab bar + top status bar (phones), pending-approvals count on the Approvals tab, chat-first Talk screen with compact orb, pinned composer (mic + text + send), chips row.
- Arabic/English UI switch with real RTL (CSS logical properties). Translated: navigation, sections, login, Talk screen. NOT translated yet: the content of Reminders, Memory, Projects, Approvals, System and Settings tabs (still English).
- Greeting: on opening Talk, JARVIS says "Good morning/afternoon/evening, Mr Mahmoud" (Arabic: "صباح/مساء الخير سيد محمود"); title and names editable in Settings > Voice. Browsers block speech before the first click/key, so on a fresh page load it speaks at the first interaction. The name is now spoken as the word "Jarvis"/"جارفس", not spelled out as letters.
- Greeting/pronunciation logic tested by running the real JS in Node (tests/test_greeting_js.py); spoken call verified in headless Chromium with a stubbed speechSynthesis. NOT verified: how it sounds with your actual Windows/Edge voices.
- Evidence: Playwright screenshots at 1280x800 and 390x780, English and Arabic, zero console errors; existing test that forbids innerHTML / inline style / inline script still passes; full suite 182 passed / 11 skipped locally. No automated visual-regression tests.

## Slice 8 - Memory + document retrieval  (DONE as a lexical/n-gram hybrid; NOT neural semantic search)
- Upload text/Markdown/CSV/JSON/code, PDF (text layer only), Word .docx (up to 10 MB). Chunked (~900 chars), indexed in SQLite FTS5 (BM25) + hashed word/bigram/char-trigram vectors, fused by reciprocal-rank fusion. Arabic normalisation (diacritics, alef/yaa/taa-marbuta variants).
- Secret-looking strings inside documents are replaced by [REDACTED] before storage/indexing. Duplicates (same SHA-256) are not re-added. Delete removes chunks and index. Documents live in the main DB, so they are part of backups/restore.
- Memory recall (`/recall`, local assistant, AI context) now uses the hybrid ranking; AI context also gets matching document passages, marked untrusted. New: `/docs <query>`, "search my documents for ...", Arabic equivalent, `GET /api/search`, `/api/documents` (upload/list/delete). UI: Memory > Documents & search, English + Arabic.
- Tests: tests/test_retrieval.py (11) incl. real .docx (python-docx) and a real minimal PDF; `test_known_limits` pins what it does NOT do: no synonym matching ("automobile" vs "vehicle"), no Arabic<->English matching.
- NOT done / not verified: neural embeddings (needs a model or a provider key - left for the keys phase), OCR for scanned PDFs, performance at very large corpora (vectors are compared in Python; fine for thousands of chunks, untested beyond that), PyInstaller exe with pypdf/docx not run-tested (build flags added).

## Slice 9 - Specialised agents  (DONE for the framework; never run against a real model)
- 7 agents + fallback: Researcher, Planner, Coder, IT Admin, Security Reviewer, Secretary, Analyst, General. Each has a role prompt, a HARD tool whitelist (enforced in code; a disallowed tool is refused, audited as `agent.tool_denied`, never executed or even queued for approval), a step limit, and keyword routing (EN + AR, deterministic, no AI).
- Existing approval levels still apply on top: Coder's `fs_write` stops at `waiting_approval`; no agent has the L3 `fs_delete`. Agents cannot start agents. Orchestrated chains of up to 4 agents pass output forward as untrusted data and stop at the first non-completed step.
- No AI provider connected: only Researcher, IT Admin, Security Reviewer run (local search / real system_info / audit-chain check), labelled "no AI"; the others return `needs_ai` and do nothing. The stop switch halts runs. Billing guard applies (agents use the same router).
- New read-only tools: docs_search, audit_recent, task_list, task_add. Run history in `agent_runs` (persisted, redacted, in backups). API: /api/agents, /api/agents/run, /api/agents/runs[/id]. UI: Agents tab (EN/AR).
- Tests: tests/test_agents.py (12) - scripted model = SIMULATED LLM; routing, whitelist, approval, step limit, halt, secrets, persistence, chains, billing guard are the real code. NOT verified: behaviour with a real model (tool-call formatting, quality of results).

## Slice 10 - Safe Windows computer control  (DONE)
- OFF by default. Turning it on needs the exact phrase `ENABLE COMPUTER CONTROL` (API + UI), persists across restarts, and every tool refuses at execution time while OFF even if an approval was granted earlier.
- Tools (all L2 = per-call human approval, except the read-only `launched_apps` L1): `app_launch` (allow-list only; optional sandbox file), `app_close` (only processes JARVIS itself launched), `open_url` (plain http/https only; no file:/javascript:/ms-*/credentials), `window_list`, `clipboard_get/set`, `screenshot` (PNG into sandbox), `lock_screen`.
- Allow-list: Windows defaults found on PATH (notepad, calculator, paint, explorer, edge, chrome) + user-added programs (phrase `ADD APP <name>`, absolute existing file; programs inside the sandbox or data folder are refused so an agent cannot write-then-allow an exe).
- Deliberately NOT implemented: arbitrary command/PowerShell execution, keyboard/mouse injection, killing arbitrary processes, files outside the sandbox. No agent has any computer tool. Clipboard text is never written to the audit log (length only). The global stop switch blocks all of it.
- Tests: tests/test_computer.py - real child processes launched/closed on Linux and Windows (python registered as the allowed app), real non-JARVIS process proven untouched, URL scheme matrix, allow-list tamper cases. Windows-only tests (real Notepad launch+close, window list, clipboard round-trip, screenshot) run on Windows CI; clipboard/screenshot SKIP (not pass) when the runner has no interactive desktop.
- Windows CI run 47517432445: 236 passed / 3 skipped (the same 3 pre-existing skips): real Notepad launch + close, window list, clipboard round-trip and screenshot (valid PNG) all PASSED on the runner.
- NOT verified: a real human-visible desktop session (what the user sees), URL opening in a real browser (opener is injected in tests), lock_screen (never executed in CI: it would lock the runner).

## Slice 11 - IT monitoring  (DONE for this PC + TCP/HTTP targets)
- Host: real CPU %, memory %, uptime and disk free on Linux (/proc) AND Windows (ctypes: GlobalMemoryStatusEx, GetSystemTimes, GetTickCount64). Before this slice Windows showed no memory/uptime at all.
- Availability checks you define: TCP port (NAS, router, server, DB) and HTTP(S) endpoint (up = server answered with status < 500; optional TLS verify off for self-signed NAS). Interval 30 s-24 h, timeout 1-10 s, max 50 checks, 500 results kept per check. Link-local/metadata addresses, file:/credentials URLs and bad hostnames are refused.
- Alerts only on state transitions: DOWN after N consecutive failures (default 2), recovery notice when back, no repeat spam (re-alert after 6 h if still down). Host thresholds (disk free < 10 %, memory > 90 %, CPU avg of 3 samples > 90 %) with hysteresis. Alerts are in-app notifications (toast popup + voice in the dashboard) and Windows toasts via the Slice 5 notifier. Alert state survives restart without duplicate alerts. Everything is in the DB, so it is in backups.
- Monitor loop starts with the app (and in `--background` mode). IT Admin agent and `monitor_status` tool report it (works without AI).
- Tests: tests/test_monitor.py (22) - REAL localhost TCP listener started/stopped and real HTTP server returning 200/401/503; injected-snapshot tests for disk/memory thresholds are logic tests; toast delivery uses a stub notifier (real toasts: Slice 5).
- Windows CI run 47555944631: 258 passed / 3 skipped, including real Windows CPU/memory/uptime sampling and the real-socket tests.
- NOT implemented: ICMP ping, SNMP, remote agents, log/event-log collection, authenticated checks, monitoring while JARVIS is closed (like reminders, it only runs while the app/background process runs).

## Not started (preserved for later slices)
Agent system, advanced memory (embeddings/RAG, backup/restore UI), Windows computer control, advanced voice (wake word, mic selection, local STT/TTS), IT monitoring/NOC, automation hub (n8n, WhatsApp, email, calendar), RBAC, update verification, config restore, provider discovery/onboarding flows.

## Known issues
- Admin token is not encrypted; SQLite database and backups are not encrypted (no keys inside).
- Rate limits/free quotas of providers are not tracked per provider (only reactive cooldown).

## Slice 12 - n8n + official WhatsApp Business (Meta Cloud API)

**Implemented (jarvis_core/integrations.py, routes in api.py, Settings > Integrations tab, bilingual)**
- n8n outbound: events alert / recovery / reminder / approval_pending / test via a persistent outbox, HMAC-SHA256 over `<timestamp>.<body>` (headers X-Jarvis-Timestamp / X-Jarvis-Signature), retries at 1s/5s/25s then `failed`.
- n8n inbound `/hooks/n8n`: signature + 5-minute window + nonce replay table, 200 KB cap, rate limit; actions limited to notify / remember / task_add / chat. `chat` cannot approve or execute (approvals stay pending). Unknown actions (approve, run_tool...) rejected.
- WhatsApp: GET verify handshake, POST with X-Hub-Signature-256 (app secret), owner-number allow-list (others ignored + audited), dedupe by message id, text only, approvals never over WhatsApp, replies inside the 24 h window are free; JARVIS-initiated messages blocked unless allow_paid env AND billing_mode=paid_allowed.
- Secrets (n8n_secret, wa_token, wa_app_secret, wa_verify_token) live only in the credential store (DPAPI on Windows); write-only API; never in config file, audit, log, status.
- URL validation: http(s) only, no credentials, link-local/unspecified/metadata hosts refused (bug found by tests: the check was being swallowed by `except ValueError`; fixed).
- State is honest: `connected` only after a real successful send (and webhook verification for WhatsApp).

**Tests (Linux, this run): tests/test_integrations.py 19 passed; full suite 266 passed / 14 skipped; ASCII-locale run also green after making test_greeting_js pass the script as a file.**
- REAL: HMAC/replay/allow-list/dedupe logic, real local HTTP server receiving signed outbound n8n events incl. retry/backoff, real monitor alert -> event.
- SIMULATED: Meta Graph API (httpx.MockTransport).
- **NOT VERIFIED: any real Meta WhatsApp account/number, any real n8n instance, public HTTPS tunnel.** Needs the user's own Meta app + tunnel (see final documentation).

## Slice 13 - Arabic/English voice (browser-based)

**Implemented (app.js, pure helpers + wiring)**
- `scriptRuns`: mixed Arabic/English replies are split into runs and each run is spoken with a voice of its own language (before: one voice for the whole text).
- `nextMicLang`: the microphone language follows what you just said (Arabic -> ar-SY unless you chose another Arabic variant; English -> en-US), switchable in Settings > Voice ("Follow my language").
- `voiceCommand`: spoken "stop / اسكت / وقف / كفى / bye ..." ends conversation mode locally and is never sent to the AI; "Jarvis ..." / "جارفس ..." prefix is stripped. Only the exact short command counts ("stop the backup job" is a normal request).
- Existing: hold-to-talk, hands-free conversation loop, Esc/Stop, voice picker, rate/pitch, greeting.

**Tests:** tests/test_voice_js.py (17, real Node on the real app.js functions). Linux full suite + ASCII-locale run see commit CI.
**NOT implemented / NOT verified:** wake word ("Hey Jarvis" without pressing anything), streaming/real-time duplex conversation, server-side or offline speech, Arabic dialect-quality recognition. Real browser microphone/speech-synthesis behaviour and Arabic Windows voices cannot be verified on CI.

## Audit + Slice 14 (Arabic coverage, real exe run)

- Audit: ruff F-rules clean (unused imports removed); real-process smoke of all main routes; security fixes: tunnel guard (requests carrying proxy headers reach only /webhook/whatsapp and /hooks/n8n, everything else 404 + audit `proxy.blocked`), n8n URL validation bug (link-local accepted), build_exe.bat flags aligned with CI (pypdf/docx).
- Voice: removed the flawed transcript-based language detection (browser returns text in the mic language, so it cannot detect the spoken language). Now: explicit EN/AR button, low-confidence/empty results are not sent to the AI (conversation mode retries in the other language), best of 3 alternatives, pointer capture on hold-to-talk, 350 ms quiet gap after speech. Real microphone quality still NOT verifiable on CI.
- Slice 14: `tx()` auto-translates literal UI text via I18N.ar in h() (~160 new entries); tests/test_i18n_js.py enforces coverage and runs tx() in Node. Known limit: server-provided dynamic text stays English; user content that exactly equals a UI label (e.g. a project named "System") is displayed translated in Arabic mode.
- **Real exe run on Windows CI** (tests/ci/exe_smoke.py against dist/JARVIS.exe): 18/18 checks PASS (health, auth, local chat, static bundle, DOCX+TXT upload, Arabic/English search, monitor, integrations, backup create+verify, tunnel guard, single-instance exit 3, no traceback). CI run after commit: 300 passed / 3 skipped.
- NOT verified: exe on the user's own PC, real AI provider (Slice 7 pending keys), Meta WhatsApp, n8n, NAS, microphone/browser speech.

## Slice 15 - Desktop Automation Engine (IN PROGRESS)
- Done: permission core (Risk classifier per call, session_grants, approval reason/category/target/expected/risk, grants API, UI approval card + grants list), `jarvis_core/desktop.py` (13 tools), Desktop control tab with honest timeline. Tests: tests/test_permissions.py (9), tests/test_desktop.py (12 pass + 1 Windows-only real Notepad test, skipped on Linux).
- NOT done / NOT verified: real Windows run of the Notepad test (CI pending), UIA tools on real apps, job runner (multi-step + cancel), local-brain intents, run on the owner's PC.

## Slice 16 - Advanced File/Folder Management (BUILT)
- `jarvis_core/files.py`: 14 tools (see CHANGELOG). Writes are scoped by folder for limited session approvals; deletions never are. Every mutating result reports `verified`.
- Tests: tests/test_files.py 11 pass (path escape, overwrite refusal, organize/undo, collision rename, duplicates, zip roundtrip, zip-slip + bomb, trash/restore, root refusal, session grant scope).
- NOT verified: Windows-specific paths/locking (CI runs the same tests on Windows), very large folders, chat intents.

## Slice 17 - Secure PowerShell & Windows Ops (BUILT, Windows CI pending)
- `jarvis_core/winops.py`; tests/test_winops.py (57 classifier/policy pass everywhere; 2 real-PowerShell tests Windows-only). Known limit: the classifier is a heuristic deny-list plus ConstrainedLanguage; it is not a sandbox. Anything unknown becomes L3 with the exact script shown.

## Slice 18 - Email / Gmail (BUILT, simulated Google only)
- `jarvis_core/mail.py`, routes /api/email*, tests/test_mail.py (20). Real Gmail: unverified until the owner creates a Google OAuth Desktop client and connects. Outlook not implemented. Attachments not supported.

## Slice 19 - Browser automation (BUILT)
- `jarvis_core/browser.py` (CDP over `websockets`), tests/test_browser.py (policy pure + 8 real-browser tests, skipped when no Chrome/Edge). Found+fixed during testing: CDP event handlers ran on the reader thread and deadlocked (10 s stalls). Isolated profile only; no access to the user's real browser sessions.

## Slice 20 - Visual desktop understanding (BUILT, Windows CI pending)
- `jarvis_core/vision.py`, tests/test_vision.py (7 pass + 2 Windows-only). OCR availability depends on installed Windows language packs; reported by `vision_status`.

## Slice 21 - Agent orchestration (BUILT, simulated model)
- `jarvis_core/orchestrator.py`, new roles in agents.py, table `workflows`, routes /api/workflows*. Quality of real AI plans/verdicts is unknown until a real provider is connected.

## Slice 22 - Calendar & productivity (BUILT, local only)
- ✅ jarvis_core/calendar_.py + `events` table; API /api/calendar/{events,free,briefing,export,import}; UI Reminders > Calendar.
- ✅ Tested (tests/test_calendar.py, 10): recurrence expansion, free slots, conflicts, reminder link/removal, ICS roundtrip + dedupe + hostile text, approval gating with CONFLICT on the card, policy refusal of bad input, API CRUD/errors.
- ❓ Not implemented: Google/Outlook calendar sync (needs extra OAuth scope), TZID in imported ICS, exceptions/EXDATE, attendees/invitations, all-day UI.

## Slice 23 - Memory & personalization (BUILT)
- ✅ pin/archive/usage tracking, review suggestions, forget-with-preview, profile (validated, secret-refusing), prompt injection of profile, tools + API + UI (Memory > Personalization).
- ✅ Tested (tests/test_memory_plus.py, 9) including that the profile and used memory really reach the (scripted) model prompt and that review changes nothing.
- ❓ No automatic learning of preferences, no semantic merge of memories, summarization/consolidation by an LLM not implemented.

## Slice 24 - Integration & security audit (BUILT) -> release 0.15.0
- ✅ tests/test_security_audit.py (9): whole-app sweeps (auth on every route, tool levels, irreversible tools L3, agent whitelists, no secrets in audit/memory/profile, audit chain, CSP/no inline/innerHTML/eval, STOP semantics, static scan).
- ✅ Slices 15-23 each verified on Linux and on real Windows CI (see per-slice sections).
- ❓ Still unverified with real services: AI providers (Slice 7, needs your key in Settings), real Gmail, real Meta WhatsApp/n8n, NAS, real websites for the browser, OCR language packs, the .exe on your own PC.
- ❓ This is an in-repo audit, not an independent penetration test.

## Slice 7 - Real AI providers (HARDENED in 0.15.1, still UNVERIFIED with real accounts)
- ✅ Adapters exist for Anthropic, OpenAI, Gemini, Groq, DeepSeek, OpenRouter, GitHub Models, xAI, Ollama; health states, cooldown, fallback, free-only billing guard, token/cost tracking, retries (new).
- ✅ tests/test_providers_http.py: real sockets, simulated server (Groq/Gemini wire formats).
- ❓ NOT verified with a real key. To verify: Settings > AI providers > paste your key (never in chat) > Save & test. Until a real request succeeds, JARVIS reports the provider as unverified.

## Chat intents for tools (0.16.0)
- ✅ 9 fixed EN/AR commands reach calendar, memory, files, email, windows through the executor (tests/test_chat_ops.py). ❓ Not natural language; a real AI provider is needed for free-form tool use. Desktop typing/clicking, PowerShell, browser and vision are intentionally NOT exposed by chat phrases (they need explicit parameters via Tools/Agents).

## Outlook mail + ICS fidelity (0.17.0)
- ✅ OutlookProvider (Graph) with the same safety model as Gmail, tests/test_outlook.py (9, simulated Graph server, real sockets); ICS TZID/EXDATE + skip-one-occurrence (tests/test_calendar.py).
- ❓ Outlook not verified with a real Microsoft account. Not implemented: attachments, calendar sync with Google/Outlook, attendees.

## Audit hardening (0.17.1)
- ✅ Baseline suite re-run, flaky midnight-crossing tests fixed, SQL-column and bidi-character hardening with regression tests (tests/test_hardening.py), corrupt-DB startup test. pip-audit clean. See CHANGELOG 0.17.1.
- ❓ Still unverified: real AI provider request, real Gmail/Outlook/WhatsApp/n8n/NAS, exe trial on a real PC.

## Provider error hints (0.17.2)
- ✅ `explain_error` in router.py + UI display; failure-injection tests (all providers down, concurrency, key not echoed). ❓ Real provider messages not exhaustively verified.

## Desktop folders + app launch from chat (0.17.3)
- ✅ AllowedFolders (folders.py), API, Settings tab, chat intents, tests/test_folders_apps.py. ❓ Not verified on the owner's Windows PC yet.

## Briefings + heads-up (0.18.0)
- ✅ briefing.py, scheduler periodic jobs, API, UI tab, chat intent, tests/test_briefing.py. ❓ Real WhatsApp push of a brief; email/ads data are NOT part of it (email reads need approval; no ads integration).

## UI/UX redesign 0.20.0  (DONE; verified in headless Chrome only)
- Design system v3, grouped/collapsible sidebar, breadcrumb, command palette, shortcuts, loading/empty/error states, EN/AR RTL. See `docs/DESIGN.md`. Tests: `tests/test_ui_shell.py`.
- NOT verified: real Windows rendering/fonts, screen readers, touch devices, Safari/Firefox. Backend-provided text and some long help paragraphs remain English in Arabic mode. `web/jarvis-web.html` (separate browser edition) keeps its own older look.

## Windows app mode 0.21.0  (code + fake-GUI tests DONE; real-desktop behaviour UNVERIFIED)
- Native window (pywebview/WebView2) + tray (pystray), hide-to-tray, single-instance "show", auto sign-in, fallback to browser. `jarvis_core/window.py`, `tests/test_window.py`.
- Verified: logic with fake GUI libs on Linux; the exe still builds and serves in Windows CI (see smoke "INFO ui log" line). NOT verified: the window/tray actually appearing, WebView2 on the user's PC, notification popup, console hiding. No installer yet (planned: Inno Setup).
