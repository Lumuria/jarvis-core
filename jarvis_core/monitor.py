"""IT monitoring: (1) this host's CPU / memory / disk against thresholds, (2) availability checks of things you name - TCP ports
(NAS, router, server, database) and HTTP(S) endpoints. Real network probes, results stored, alerts raised only on state *transitions*
(down after N consecutive failures, back up) so nothing spams. Alerts become in-app notifications and, on Windows, toasts.
NOT implemented: ICMP ping (needs raw sockets/admin), SNMP, agents on remote machines, log collection, authenticated checks."""
from __future__ import annotations

import ipaddress
import json
import re
import socket
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlsplit

import httpx

from .monitoring import CpuSampler, system_snapshot

MAX_CHECKS = 50
MIN_INTERVAL, MAX_INTERVAL = 30, 86400
KEEP_RESULTS = 500
KEEP_HOST = 1000
HOST_EVERY_S = 30
REALERT_S = 6 * 3600
BLOCKED_HOSTS = {"metadata.google.internal", "169.254.169.254", "metadata", "fd00:ec2::254"}
HOST_RE = re.compile(r"^[A-Za-z0-9]([A-Za-z0-9.\-]{0,251}[A-Za-z0-9])?$")
DEFAULT_THRESHOLDS = {"disk_free_pct_min": 10.0, "mem_used_pct_max": 90.0, "cpu_pct_max": 90.0, "cpu_samples": 3, "fail_threshold": 2}


class MonitorError(ValueError):
    pass


def validate_host(h: str) -> str:
    h = (h or "").strip().strip("[]")
    if not h or len(h) > 253 or h.lower() in BLOCKED_HOSTS:
        raise MonitorError("invalid or blocked host")
    try:
        ip = ipaddress.ip_address(h)
        if ip.is_link_local or ip.is_multicast or ip.is_unspecified or str(ip) in BLOCKED_HOSTS:
            raise MonitorError("link-local/multicast/unspecified addresses are not allowed")
        return str(ip)
    except ValueError:
        pass
    if not HOST_RE.match(h):
        raise MonitorError("host must be a hostname or IP address")
    return h


def validate_url(u: str) -> str:
    u = (u or "").strip()
    sp = urlsplit(u)
    if sp.scheme not in ("http", "https") or not sp.hostname or sp.username or sp.password or len(u) > 500 or re.search(r"[\s\x00]", u):
        raise MonitorError("URL must be plain http(s) without credentials or spaces")
    validate_host(sp.hostname)
    return u


def probe_tcp(host: str, port: int, timeout: float) -> tuple[bool, float | None, str]:
    t = time.perf_counter()
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True, round((time.perf_counter() - t) * 1000, 1), "connected"
    except OSError as e:
        return False, None, f"{type(e).__name__}: {str(e)[:80]}"


def probe_http(url: str, timeout: float, verify: bool) -> tuple[bool, float | None, str]:
    t = time.perf_counter()
    try:
        r = httpx.get(url, timeout=timeout, follow_redirects=False, verify=verify)
        ms = round((time.perf_counter() - t) * 1000, 1)
        return r.status_code < 500, ms, f"HTTP {r.status_code}"
    except httpx.HTTPError as e:
        return False, None, f"{type(e).__name__}: {str(e)[:80]}"


class Monitor:
    def __init__(self, settings, db, audit, scheduler, clock=time.time, snapshot=None):
        self.settings, self.db, self.audit, self.scheduler, self.clock = settings, db, audit, scheduler, clock
        self.snapshot = snapshot or (lambda: system_snapshot(self._disk_paths()))
        self.cfg_file = settings.data_dir / "monitor.json"
        self.cpu = CpuSampler()
        self.cpu_hist: list[float] = []
        self.next_check: dict[int, float] = {}
        self.next_host = 0.0
        self._stop, self._thread, self._lock = threading.Event(), None, threading.Lock()
        self.last_tick = 0.0

    # ------------------------------------------------------------------ config
    def thresholds(self) -> dict:
        try:
            d = json.loads(self.cfg_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            d = {}
        return {**DEFAULT_THRESHOLDS, **{k: d[k] for k in DEFAULT_THRESHOLDS if k in d}}

    def set_thresholds(self, new: dict) -> dict:
        cur = self.thresholds()
        lim = {"disk_free_pct_min": (1, 90), "mem_used_pct_max": (50, 99), "cpu_pct_max": (50, 100), "cpu_samples": (1, 20), "fail_threshold": (1, 10)}
        for k, v in new.items():
            if k not in lim or isinstance(v, bool) or not isinstance(v, (int, float)) or not lim[k][0] <= v <= lim[k][1]:
                raise MonitorError(f"{k}: allowed range {lim.get(k)}")
            cur[k] = v
        tmp = self.cfg_file.with_suffix(".tmp"); tmp.write_text(json.dumps(cur), encoding="utf-8")
        import os
        os.replace(tmp, self.cfg_file)
        self.audit.log("user", "monitor.thresholds", cur)
        return cur

    def _disk_paths(self) -> list[str]:
        import os
        return list(dict.fromkeys([str(self.settings.data_dir), os.path.abspath(os.sep)]))

    # ------------------------------------------------------------------ checks CRUD
    def add_check(self, name: str, kind: str, target: str, port: int | None = None, interval_s: int = 60, timeout_s: float = 5, verify_tls: bool = True) -> dict:
        name = (name or "").strip()
        if not name or len(name) > 60:
            raise MonitorError("name is required (max 60 chars)")
        if self.db.one("SELECT COUNT(*) n FROM monitor_checks")["n"] >= MAX_CHECKS:
            raise MonitorError(f"limit of {MAX_CHECKS} checks reached")
        if kind == "tcp":
            target = validate_host(target)
            if not isinstance(port, int) or not 1 <= port <= 65535:
                raise MonitorError("port 1-65535 required for a TCP check")
        elif kind == "http":
            target, port = validate_url(target), None
        else:
            raise MonitorError("kind must be 'tcp' or 'http' (ICMP ping is not implemented)")
        if not MIN_INTERVAL <= interval_s <= MAX_INTERVAL:
            raise MonitorError(f"interval must be {MIN_INTERVAL}-{MAX_INTERVAL} seconds")
        if not 1 <= timeout_s <= 10:
            raise MonitorError("timeout must be 1-10 seconds")
        cur = self.db.execute("INSERT INTO monitor_checks(name,kind,target,port,interval_s,timeout_s,verify_tls,enabled,created) VALUES(?,?,?,?,?,?,?,1,?)",
                              (name, kind, target, port, int(interval_s), float(timeout_s), int(bool(verify_tls)), self.clock()))
        self.audit.log("user", "monitor.check_add", {"id": cur.lastrowid, "name": name, "kind": kind, "target": target, "port": port})
        return self.get_check(cur.lastrowid)

    def delete_check(self, cid: int) -> bool:
        if not self.db.one("SELECT 1 FROM monitor_checks WHERE id=?", (cid,)):
            return False
        with self.db.tx():
            for t in ("monitor_results", "monitor_alerts"):
                self.db.execute(f"DELETE FROM {t} WHERE " + ("check_id=?" if t == "monitor_results" else "key=?"), (cid if t == "monitor_results" else f"check:{cid}",))
            self.db.execute("DELETE FROM monitor_checks WHERE id=?", (cid,))
        self.next_check.pop(cid, None)
        self.audit.log("user", "monitor.check_delete", {"id": cid})
        return True

    def get_check(self, cid: int):
        c = self.db.one("SELECT * FROM monitor_checks WHERE id=?", (cid,))
        return self._decorate(c) if c else None

    def _decorate(self, c: dict) -> dict:
        res = self.db.query("SELECT ts,ok,latency_ms,detail FROM monitor_results WHERE check_id=? ORDER BY id DESC LIMIT 100", (c["id"],))
        al = self.db.one("SELECT active,since FROM monitor_alerts WHERE key=?", (f"check:{c['id']}",))
        up = round(100 * sum(r["ok"] for r in res) / len(res), 1) if res else None
        return {**c, "state": ("down" if al and al["active"] else "up") if res else "unknown", "last": res[0] if res else None,
                "uptime_pct_recent": up, "down_since": al["since"] if al and al["active"] else None}

    def list_checks(self) -> list[dict]:
        return [self._decorate(c) for c in self.db.query("SELECT * FROM monitor_checks ORDER BY id")]

    def history(self, cid: int, limit: int = 100) -> list[dict]:
        return self.db.query("SELECT ts,ok,latency_ms,detail FROM monitor_results WHERE check_id=? ORDER BY id DESC LIMIT ?", (cid, min(limit, 500)))

    # ------------------------------------------------------------------ alerts
    def _alert(self, key: str, firing: bool, title_down: str, title_up: str, detail: str, now: float):
        row = self.db.one("SELECT * FROM monitor_alerts WHERE key=?", (key,))
        active = bool(row and row["active"])
        if firing and (not active or now - row["last_alert"] >= REALERT_S):
            self.db.execute("INSERT OR REPLACE INTO monitor_alerts(key,active,since,last_alert,detail) VALUES(?,?,?,?,?)",
                            (key, 1, row["since"] if active else now, now, detail[:200]))
            self._notify("alert", title_down, detail, now, key)
        elif not firing and active:
            self.db.execute("UPDATE monitor_alerts SET active=0,detail=? WHERE key=?", (detail[:200], key))
            self._notify("recovery", title_up, detail, now, key)

    def _notify(self, kind: str, title: str, body: str, now: float, key: str):
        delivery = "in-app"
        n = getattr(self.scheduler, "notifier", None)
        if n is not None and n.available():
            ok, d = n.notify("J.A.R.V.I.S. " + kind, f"{title} - {body}")
            delivery += f"; windows-toast: {'ok' if ok else 'failed (' + d + ')'}"
        self.db.execute("INSERT INTO notifications(ts,kind,title,body,reminder_id,delivery) VALUES(?,?,?,?,NULL,?)", (now, kind, title, body[:300], delivery))
        self.audit.log("system", f"monitor.{kind}", {"key": key, "title": title}, ok=(kind == "recovery"))
        if getattr(self.scheduler, "hook", None):
            self.scheduler.hook(kind, title, body)

    # ------------------------------------------------------------------ running
    def run_check(self, cid: int, now: float | None = None) -> dict:
        c = self.db.one("SELECT * FROM monitor_checks WHERE id=?", (cid,))
        if not c:
            raise KeyError(cid)
        now = self.clock() if now is None else now
        ok, ms, detail = probe_tcp(c["target"], c["port"], c["timeout_s"]) if c["kind"] == "tcp" else probe_http(c["target"], c["timeout_s"], bool(c["verify_tls"]))
        self._record(c, ok, ms, detail, now)
        return self.get_check(cid)

    def _record(self, c: dict, ok: bool, ms, detail: str, now: float):
        with self._lock:
            self.db.execute("INSERT INTO monitor_results(check_id,ts,ok,latency_ms,detail) VALUES(?,?,?,?,?)", (c["id"], now, int(ok), ms, detail))
            self.db.execute("DELETE FROM monitor_results WHERE check_id=? AND id NOT IN (SELECT id FROM monitor_results WHERE check_id=? ORDER BY id DESC LIMIT ?)", (c["id"], c["id"], KEEP_RESULTS))
            n = self.thresholds()["fail_threshold"]
            last = [r["ok"] for r in self.db.query("SELECT ok FROM monitor_results WHERE check_id=? ORDER BY id DESC LIMIT ?", (c["id"], int(n)))]
            tgt = f"{c['target']}:{c['port']}" if c["kind"] == "tcp" else c["target"]
            if ok:
                self._alert(f"check:{c['id']}", False, "", f"{c['name']} is back UP", f"{tgt} - {detail}" + (f", {ms} ms" if ms else ""), now)
            elif len(last) >= n and not any(last):
                self._alert(f"check:{c['id']}", True, f"{c['name']} is DOWN", "", f"{tgt} - {detail} (failed {n} times in a row)", now)

    def host_sample(self, now: float | None = None) -> dict:
        now = self.clock() if now is None else now
        snap = self.snapshot()
        cpu = self.cpu.sample()
        th = self.thresholds()
        if cpu is not None:
            self.cpu_hist = (self.cpu_hist + [cpu])[-int(th["cpu_samples"]):]
        mem = (snap.get("memory") or {}).get("used_pct")
        main = next(iter(snap.get("disks", {}).values()), None)
        self.db.execute("INSERT INTO monitor_host(ts,cpu_pct,mem_pct,disk_free_pct) VALUES(?,?,?,?)",
                        (now, cpu, mem, round(100 - main["used_pct"], 1) if main else None))
        self.db.execute("DELETE FROM monitor_host WHERE id NOT IN (SELECT id FROM monitor_host ORDER BY id DESC LIMIT ?)", (KEEP_HOST,))
        with self._lock:
            for path, d in snap.get("disks", {}).items():
                free = round(100 - d["used_pct"], 1)
                act = bool((self.db.one("SELECT active FROM monitor_alerts WHERE key=?", (f"disk:{path}",)) or {}).get("active"))
                bar = th["disk_free_pct_min"] + (2 if act else 0)               # hysteresis: must recover 2 points above the limit
                self._alert(f"disk:{path}", free < bar, f"Low disk space on {path}", f"Disk space on {path} recovered", f"{free}% free (limit {th['disk_free_pct_min']}%)", now)
            if mem is not None:
                act = bool((self.db.one("SELECT active FROM monitor_alerts WHERE key='mem'") or {}).get("active"))
                bar = th["mem_used_pct_max"] - (5 if act else 0)
                self._alert("mem", mem > bar, "High memory use", "Memory use back to normal", f"{mem}% used (limit {th['mem_used_pct_max']}%)", now)
            if len(self.cpu_hist) >= int(th["cpu_samples"]):
                avg = round(sum(self.cpu_hist) / len(self.cpu_hist), 1)
                act = bool((self.db.one("SELECT active FROM monitor_alerts WHERE key='cpu'") or {}).get("active"))
                bar = th["cpu_pct_max"] - (5 if act else 0)
                self._alert("cpu", avg > bar, "Sustained high CPU", "CPU back to normal", f"{avg}% average over {len(self.cpu_hist)} samples (limit {th['cpu_pct_max']}%)", now)
        return {"cpu_pct": cpu, "mem_pct": mem, "disks": snap.get("disks", {})}

    def tick(self, now: float | None = None) -> dict:
        now = self.clock() if now is None else now
        self.last_tick = now
        due = [c for c in self.db.query("SELECT * FROM monitor_checks WHERE enabled=1") if self.next_check.get(c["id"], 0) <= now]
        for c in due:
            self.next_check[c["id"]] = now + c["interval_s"]
        if due:
            def one(c):
                ok, ms, d = probe_tcp(c["target"], c["port"], c["timeout_s"]) if c["kind"] == "tcp" else probe_http(c["target"], c["timeout_s"], bool(c["verify_tls"]))
                return c, ok, ms, d
            with ThreadPoolExecutor(max_workers=min(8, len(due))) as ex:
                for c, ok, ms, d in ex.map(one, due):
                    self._record(c, ok, ms, d, now)
        host = None
        if now >= self.next_host:
            self.next_host = now + HOST_EVERY_S
            host = self.host_sample(now)
        return {"checked": len(due), "host": host is not None}

    def start(self):
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        def loop():
            while not self._stop.wait(5):
                try:
                    self.tick()
                except Exception as e:
                    self.audit.log("system", "monitor.error", {"error": type(e).__name__}, ok=False)
        self._thread = threading.Thread(target=loop, name="jarvis-monitor", daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()

    def running(self) -> bool:
        return bool(self._thread and self._thread.is_alive() and self.last_tick and self.clock() - self.last_tick < 60)

    def overview(self) -> dict:
        host = self.db.query("SELECT ts,cpu_pct,mem_pct,disk_free_pct FROM monitor_host ORDER BY id DESC LIMIT 60")
        alerts = self.db.query("SELECT key,since,detail FROM monitor_alerts WHERE active=1")
        return {"running": self.running(), "thresholds": self.thresholds(), "checks": self.list_checks(), "active_alerts": alerts,
                "host_latest": host[0] if host else None, "host_history": host[::-1],
                "scope": "this PC + the TCP/HTTP targets you add. No ICMP ping, SNMP or remote agents."}
