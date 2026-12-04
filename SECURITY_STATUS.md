# Security status - credentials

Last updated: 2026-12-04 (Slice 4). Only facts backed by a test are marked verified.

## Where API keys are stored
| Item | Location | Protection |
|---|---|---|
| API keys | `data/secrets.dat` (one entry per provider) | **Windows app:** each key encrypted with **DPAPI** (`CryptProtectData`, current Windows user, app-specific entropy). **Non-Windows development only:** NOT encrypted, owner-only file permissions; the UI says so. |
| Provider settings (models, "free" flag) | `data/provider_settings.json` | Not secret. Never contains keys (the old plaintext `key` field is migrated away). |
| Admin login token | `data/admin.token` | Owner-only file permissions; **not** DPAPI-encrypted. It is shown in the console at start. |
| Environment variable keys (`JARVIS_<NAME>_API_KEY`) | process environment | Whatever Windows/your shell does; JARVIS never writes them to disk. |
| Memory (SQLite), audit log, usage, backups, Git | - | **Never contain keys** (secret filter refuses them; audit redacts; backups are DB-only + config without keys; `.gitignore` excludes `data/`). |

## What DPAPI does and does not protect against
- Protects against: someone copying `data/` to another PC or another Windows account; backups/cloud sync of the folder; accidental sharing of the folder.
- Does **not** protect against: malware or a person running as **you** on the logged-in machine (they can ask Windows to decrypt); an administrator who knows your password / resets it with domain tools. Disk recovery of deleted data on SSDs cannot be guaranteed.
- If your Windows profile is deleted or the password is reset by an admin, keys become unreadable: JARVIS shows "NOT CONFIGURED - enter the key again". It never crashes or guesses.

## Migration from the old file
Order: encrypt+verify every key -> only then remove the plaintext copy. Each step is an atomic file replace. Interrupted at any point, the next start finishes (idempotent); no key is lost (if migration fails, the legacy copy keeps working for that session and the error is shown).

## Verification evidence (see IMPLEMENTATION_STATUS.md for run IDs)
- Logic (migration atomicity, corruption, unreadable keys, rotation/rollback, deletion, no leaks): unit tests on the dev backend, any OS.
- **Real DPAPI** (round trip, no plaintext on disk, tampering, per-application entropy, migration, restart): tests marked `windows_only`, run on GitHub `windows-latest`.
- **Cross-user** (another Windows account cannot decrypt): separate CI step `tests/ci/dpapi_wronguser.py`; its outcome is recorded in IMPLEMENTATION_STATUS.md exactly as PASS / INCONCLUSIVE / FAIL.

## Evidence recorded
GitHub Actions run 47418228119 (windows-latest, commit 49e2b93): real-DPAPI tests passed (162 passed in total) and the cross-user step reported PASS with a real second local Windows account.

## Known gaps
- Admin token is not DPAPI-protected. No RBAC. No encryption of the SQLite database or backups themselves (they contain your notes/tasks/memory but no keys).
- Keys exist in process memory while JARVIS runs.
- Keys are never requested in chat; enter them only in Settings > AI providers.
