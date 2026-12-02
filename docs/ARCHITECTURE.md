# Architecture

## Built today (single process)
```
Browser dashboard (static JS, CSP, no innerHTML)
        | HTTPS via reverse proxy (not included) -> 127.0.0.1:8765
FastAPI  /api/*  (bearer token, per-IP rate limit, security headers)
  |-- Brain        slash commands, memory retrieval, bounded tool loop (max 4), persistence
  |-- Router       classify -> candidate models by tier/price -> budget guard -> call -> fallback -> usage rows
  |     |-- Anthropic / OpenAI / Gemini adapters (httpx)      |-- OfflineProvider (labelled stub, only if NO provider)
  |-- ToolExecutor L1 run | L2 approval | L3 approval + exact phrase; sandbox; stop switch; arg-hash bound approvals
  |-- MemoryStore  SQLite FTS5, dedupe, versions, secret refusal
  |-- Audit        append-only SHA-256 hash chain, secret redaction
  |-- Capabilities live probe -> honest status table
SQLite (WAL): memories, versions, fts, messages, usage, approvals, audit, projects, tasks, provider_tests
```

## Production target (designed, not built)
```
Caddy/Nginx (TLS, HSTS)  ->  Next.js UI  ->  FastAPI core  ->  Postgres(+pgvector) | Redis | MinIO
                                              |-> worker pool (LangGraph agents, scheduler)
                                              |-> n8n (webhook workflows)      |-> WhatsApp webhook service (HMAC verified)
                                              |-> voice gateway (WebRTC)       |-> desktop companion (outbound WS, allow-listed dirs)
Monitoring: Prometheus/Grafana read-only adapters -> alert engine -> approval -> remediation tool (L2/L3)
```
Migration path: the `Database` class is the only SQL entry point besides `memory.py`/`audit.py`; swap to SQLAlchemy/psycopg + pgvector in P8. Tools, router and providers are already registry-based, so new agents/integrations plug in without changing the Brain.

## Security model
- Untrusted: model output, tool results, memory text, web/doc content. Wrapped in `<tool_result untrusted>` / `<memory untrusted>`; a tool call from the model goes through the same executor and approval gates as a human call (tested: injected `fs_delete` stays pending).
- Secrets: never stored in memory (regex refusal), redacted from audit; API keys only via environment; admin token file mode 0600.
- Known gaps: single admin identity, no TLS in-process, no encryption at rest, regex-based secret detection is best-effort.
