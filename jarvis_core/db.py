"""SQLite persistence (WAL + FTS5). Production target is PostgreSQL; see docs/ARCHITECTURE.md."""
from __future__ import annotations
import sqlite3
import threading
from contextlib import contextmanager

SCHEMA = """
PRAGMA journal_mode=WAL;
PRAGMA foreign_keys=ON;
CREATE TABLE IF NOT EXISTS memories(
  id INTEGER PRIMARY KEY, category TEXT NOT NULL, project TEXT, content TEXT NOT NULL,
  norm_hash TEXT NOT NULL, version INTEGER NOT NULL DEFAULT 1, created REAL NOT NULL, updated REAL NOT NULL);
CREATE UNIQUE INDEX IF NOT EXISTS ux_mem_hash ON memories(norm_hash);
CREATE TABLE IF NOT EXISTS memory_versions(
  id INTEGER PRIMARY KEY, memory_id INTEGER NOT NULL, version INTEGER NOT NULL, content TEXT NOT NULL, changed REAL NOT NULL);
CREATE VIRTUAL TABLE IF NOT EXISTS memories_fts USING fts5(content, category, project);
CREATE TABLE IF NOT EXISTS documents(
  id INTEGER PRIMARY KEY, name TEXT NOT NULL, sha256 TEXT NOT NULL UNIQUE, kind TEXT NOT NULL, size INTEGER NOT NULL,
  chunks INTEGER NOT NULL, redactions INTEGER NOT NULL DEFAULT 0, project TEXT, created REAL NOT NULL);
CREATE TABLE IF NOT EXISTS chunks(
  id INTEGER PRIMARY KEY, doc_id INTEGER NOT NULL, idx INTEGER NOT NULL, text TEXT NOT NULL, vec TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS ix_chunks_doc ON chunks(doc_id);
CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(text);
CREATE TABLE IF NOT EXISTS agent_runs(
  id TEXT PRIMARY KEY, ts REAL NOT NULL, agent TEXT NOT NULL, task TEXT NOT NULL, status TEXT NOT NULL, mode TEXT, result TEXT,
  steps TEXT, tokens_in INTEGER, tokens_out INTEGER, provider TEXT, model TEXT, project TEXT, chain_id TEXT);
CREATE TABLE IF NOT EXISTS events(
  id INTEGER PRIMARY KEY, title TEXT NOT NULL, start_ts REAL NOT NULL, end_ts REAL NOT NULL, tz TEXT, location TEXT, notes TEXT,
  recurrence TEXT NOT NULL DEFAULT 'none', reminder_min INTEGER NOT NULL DEFAULT 0, reminder_id INTEGER, status TEXT NOT NULL DEFAULT 'active',
  uid TEXT, created REAL NOT NULL, updated REAL NOT NULL);
CREATE INDEX IF NOT EXISTS events_start ON events(start_ts);
CREATE TABLE IF NOT EXISTS profile(key TEXT PRIMARY KEY, value TEXT NOT NULL, updated REAL NOT NULL);
CREATE TABLE IF NOT EXISTS workflows(
  id TEXT PRIMARY KEY, ts REAL NOT NULL, goal TEXT NOT NULL, status TEXT NOT NULL, plan TEXT NOT NULL, cursor INTEGER NOT NULL DEFAULT 0,
  steps TEXT NOT NULL DEFAULT '[]', result TEXT, project TEXT, actor TEXT, pending TEXT, updated REAL);
CREATE TABLE IF NOT EXISTS monitor_checks(
  id INTEGER PRIMARY KEY, name TEXT NOT NULL, kind TEXT NOT NULL, target TEXT NOT NULL, port INTEGER, interval_s INTEGER NOT NULL,
  timeout_s REAL NOT NULL, verify_tls INTEGER NOT NULL DEFAULT 1, enabled INTEGER NOT NULL DEFAULT 1, created REAL NOT NULL);
CREATE TABLE IF NOT EXISTS monitor_results(
  id INTEGER PRIMARY KEY, check_id INTEGER NOT NULL, ts REAL NOT NULL, ok INTEGER NOT NULL, latency_ms REAL, detail TEXT);
CREATE INDEX IF NOT EXISTS ix_mres ON monitor_results(check_id, id);
CREATE TABLE IF NOT EXISTS monitor_alerts(key TEXT PRIMARY KEY, active INTEGER NOT NULL, since REAL NOT NULL, last_alert REAL NOT NULL, detail TEXT);
CREATE TABLE IF NOT EXISTS monitor_host(id INTEGER PRIMARY KEY, ts REAL NOT NULL, cpu_pct REAL, mem_pct REAL, disk_free_pct REAL);
CREATE TABLE IF NOT EXISTS integration_log(id INTEGER PRIMARY KEY, ts REAL NOT NULL, channel TEXT NOT NULL, direction TEXT NOT NULL, event TEXT, ok INTEGER NOT NULL, detail TEXT);
CREATE TABLE IF NOT EXISTS integration_outbox(id INTEGER PRIMARY KEY, ts REAL NOT NULL, event TEXT NOT NULL, body TEXT NOT NULL, attempts INTEGER NOT NULL, status TEXT NOT NULL, next_try REAL NOT NULL);
CREATE TABLE IF NOT EXISTS integration_nonces(nonce TEXT PRIMARY KEY, ts REAL NOT NULL);
CREATE TABLE IF NOT EXISTS wa_seen(msg_id TEXT PRIMARY KEY, sender TEXT NOT NULL, ts REAL NOT NULL);
CREATE TABLE IF NOT EXISTS messages(
  id INTEGER PRIMARY KEY, conv_id TEXT NOT NULL, role TEXT NOT NULL, content TEXT NOT NULL, ts REAL NOT NULL, meta TEXT);
CREATE INDEX IF NOT EXISTS ix_msg_conv ON messages(conv_id, id);
CREATE TABLE IF NOT EXISTS usage(
  id INTEGER PRIMARY KEY, ts REAL NOT NULL, provider TEXT NOT NULL, model TEXT NOT NULL,
  tokens_in INTEGER, tokens_out INTEGER, cost_usd REAL, project TEXT, ok INTEGER NOT NULL, offline INTEGER NOT NULL DEFAULT 0, error TEXT);
CREATE TABLE IF NOT EXISTS provider_tests(id INTEGER PRIMARY KEY, provider TEXT, ts REAL, ok INTEGER, detail TEXT);
CREATE TABLE IF NOT EXISTS approvals(
  id TEXT PRIMARY KEY, tool TEXT NOT NULL, args_json TEXT NOT NULL, args_hash TEXT NOT NULL, level INTEGER NOT NULL,
  status TEXT NOT NULL, source TEXT NOT NULL, requested REAL NOT NULL, expires REAL NOT NULL,
  decided REAL, result_json TEXT);
CREATE TABLE IF NOT EXISTS audit(
  seq INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL, actor TEXT NOT NULL, action TEXT NOT NULL,
  ok INTEGER NOT NULL, detail TEXT NOT NULL, prev_hash TEXT NOT NULL, hash TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS projects(
  id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE, description TEXT, status TEXT NOT NULL DEFAULT 'active', created REAL NOT NULL);
CREATE TABLE IF NOT EXISTS tasks(
  id INTEGER PRIMARY KEY, project TEXT NOT NULL, title TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'todo',
  priority INTEGER NOT NULL DEFAULT 2, due TEXT, created REAL NOT NULL, updated REAL NOT NULL);
CREATE TABLE IF NOT EXISTS session_grants(
  id TEXT PRIMARY KEY, category TEXT NOT NULL, target TEXT NOT NULL, created REAL NOT NULL, expires REAL NOT NULL,
  max_uses INTEGER NOT NULL, uses INTEGER NOT NULL DEFAULT 0, revoked INTEGER NOT NULL DEFAULT 0, source_approval TEXT);
"""
# columns added after 0.14.0 (CREATE TABLE IF NOT EXISTS never alters an existing table)
MIGRATIONS = {"events": [("exdates", "TEXT")],
              "memories": [("pinned", "INTEGER NOT NULL DEFAULT 0"), ("archived", "INTEGER NOT NULL DEFAULT 0"), ("last_used", "REAL"), ("use_count", "INTEGER NOT NULL DEFAULT 0")],
              "approvals": [("reason", "TEXT"), ("category", "TEXT"), ("target", "TEXT"), ("expected", "TEXT"), ("risk", "TEXT")]}


class Database:
    def __init__(self, path):
        self.conn = sqlite3.connect(str(path), check_same_thread=False, isolation_level=None)
        self.conn.row_factory = sqlite3.Row
        self.lock = threading.RLock()
        self._depth = 0
        with self.lock:
            self.conn.executescript(SCHEMA)
            for table, cols in MIGRATIONS.items():
                have = {r["name"] for r in self.conn.execute(f"PRAGMA table_info({table})").fetchall()}
                for name, typ in cols:
                    if name not in have:
                        self.conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {typ}")

    def execute(self, sql, params=()):
        with self.lock:
            return self.conn.execute(sql, params)

    def query(self, sql, params=()) -> list[dict]:
        with self.lock:
            return [dict(r) for r in self.conn.execute(sql, params).fetchall()]

    def one(self, sql, params=()):
        rows = self.query(sql, params)
        return rows[0] if rows else None

    @contextmanager
    def tx(self):
        with self.lock:
            if self._depth:
                yield
                return
            self.conn.execute("BEGIN IMMEDIATE")
            self._depth = 1
            try:
                yield
                self.conn.execute("COMMIT")
            except BaseException:
                self.conn.execute("ROLLBACK")
                raise
            finally:
                self._depth = 0
