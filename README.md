# J.A.R.V.I.S. Core (Phases 1 + 3 subset)

Incremental build of the JARVIS spec (`docs/SPEC_ORIGINAL.md`, kept verbatim). **Only what is listed as operational in the dashboard's capability table is operational.** See `docs/REQUIREMENTS.md` for status of all 26 spec sections, `docs/ROADMAP.md` for phases, `docs/ARCHITECTURE.md` for design.

## Run
```bash
pip install -r requirements.txt
python -m jarvis_core                    # http://127.0.0.1:8765, admin token in data/admin.token
python -m pytest -q                      # full suite (see CI for the current count)
```
**Full usage + modification guide: [`docs/USER_GUIDE.md`](docs/USER_GUIDE.md).** Honest per-feature status and test evidence: [`IMPLEMENTATION_STATUS.md`](IMPLEMENTATION_STATUS.md). Keys are entered only in Settings > AI providers (never in chat, Git or env files).

Only what the dashboard's capability table lists as operational is operational. No live LLM, Meta WhatsApp or n8n call has been verified yet (see the guide).
