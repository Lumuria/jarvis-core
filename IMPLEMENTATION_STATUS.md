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
| Windows toast notification (PowerShell) | Written, **never run on Windows** - best effort; in-app notification is the guaranteed channel | - |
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

## Not started (preserved for later slices)
Agent system, advanced memory (embeddings/RAG, backup/restore UI), Windows computer control, advanced voice (wake word, mic selection, local STT/TTS), IT monitoring/NOC, automation hub (n8n, WhatsApp, email, calendar), RBAC, update verification, config restore, provider discovery/onboarding flows.

## Known issues
- Admin token is not encrypted; SQLite database and backups are not encrypted (no keys inside).
- Rate limits/free quotas of providers are not tracked per provider (only reactive cooldown).
