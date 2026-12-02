# J.A.R.V.I.S. Core (Phases 1 + 3 subset)

Incremental build of the JARVIS spec (`docs/SPEC_ORIGINAL.md`, kept verbatim). **Only what is listed as operational in the dashboard's capability table is operational.** See `docs/REQUIREMENTS.md` for status of all 26 spec sections, `docs/ROADMAP.md` for phases, `docs/ARCHITECTURE.md` for design.

## Run
```bash
pip install -r requirements.txt
python -m jarvis_core                    # http://127.0.0.1:8765, admin token in data/admin.token
python -m pytest -q tests                # 46 tests
```
Open the URL, paste the token, then open the **AI Providers** tab, paste an API key and press **Save & test**. Without a key chat runs in a clearly-labelled OFFLINE mode. (Environment variables `JARVIS_*_API_KEY` also work; see `.env.example`.)

## What works now
Auth + rate limiting | model router (3 provider adapters, tiers, fallback, budget guard) | persistent memory (FTS5, dedupe, versions, secret refusal) | permission-gated tools (approvals, sandbox, stop switch) | hash-chained audit | projects/tasks | usage/cost | dashboard.

## Not built (do not assume)
Multi-agent execution, WhatsApp, voice, browser/desktop control, remote monitoring, n8n, semantic memory, RBAC, PostgreSQL. Provider adapters were tested against mocked HTTP only; no live LLM call has been made in this environment (no API keys).
