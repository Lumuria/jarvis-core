"""Slice 11 - IT monitoring. Probes are REAL: a real TCP listener and a real HTTP server are started on localhost and then stopped.
Host-threshold tests inject the snapshot (the disk can't be made full on demand) - those are labelled logic tests; the real host
sampler is exercised separately. Toast delivery uses a stub notifier (real toasts were proven in Slice 5)."""
import http.server
import socket
import threading
import time

import pytest
from fastapi.testclient import TestClient

from jarvis_core.api import create_app
from jarvis_core.monitoring import CpuSampler, system_snapshot


def mk(settings):
    app = create_app(settings, [])
    return app, TestClient(app, headers={"Authorization": "Bearer " + settings.token})


def free_port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p


class Listener:
    def __init__(self, port):
        self.port, self.s = port, None
    def start(self):
        self.s = socket.socket(); self.s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1); self.s.bind(("127.0.0.1", self.port)); self.s.listen(16); return self
    def stop(self):
        if self.s:
            self.s.close(); self.s = None


class H(http.server.BaseHTTPRequestHandler):
    code = 200
    def do_GET(self):
        self.send_response(type(self).code); self.end_headers(); self.wfile.write(b"x")
    def log_message(self, *a):
        pass


def notes(app, kind=None):
    return [n for n in app.scheduler.notifications(False) if kind is None or n["kind"] == kind]


def add_tcp(c, port, name="NAS", **kw):
    r = c.post("/api/monitor/checks", json={"name": name, "kind": "tcp", "target": "127.0.0.1", "port": port, "timeout_s": 1, **kw})
    assert r.status_code == 200, r.text
    return r.json()["id"]


def test_real_tcp_down_alert_once_then_recovery(settings):
    app, c = mk(settings)
    port = free_port(); srv = Listener(port).start()
    cid = add_tcp(c, port)
    r = c.post(f"/api/monitor/checks/{cid}/run").json()
    assert r["state"] == "up" and r["last"]["ok"] == 1 and r["last"]["latency_ms"] is not None and notes(app) == []
    srv.stop()                                                          # the NAS goes away
    assert c.post(f"/api/monitor/checks/{cid}/run").json()["state"] == "up"      # 1 failure: debounce, no alert yet
    assert notes(app, "alert") == []
    assert c.post(f"/api/monitor/checks/{cid}/run").json()["state"] == "down"    # 2nd consecutive failure
    assert len(notes(app, "alert")) == 1 and "DOWN" in notes(app, "alert")[0]["title"]
    for _ in range(3):
        c.post(f"/api/monitor/checks/{cid}/run")
    assert len(notes(app, "alert")) == 1                                # no spam while still down
    srv = Listener(port).start()                                        # it comes back
    try:
        assert c.post(f"/api/monitor/checks/{cid}/run").json()["state"] == "up"
        assert len(notes(app, "recovery")) == 1 and "UP" in notes(app, "recovery")[0]["title"]
        assert app.audit.verify()["ok"]
    finally:
        srv.stop()


def test_real_http_status_handling(settings):
    srv = http.server.HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    app, c = mk(settings)
    url = f"http://127.0.0.1:{srv.server_address[1]}/"
    cid = c.post("/api/monitor/checks", json={"name": "web", "kind": "http", "target": url, "timeout_s": 2}).json()["id"]
    try:
        H.code = 200; assert c.post(f"/api/monitor/checks/{cid}/run").json()["last"]["detail"] == "HTTP 200"
        H.code = 401; assert c.post(f"/api/monitor/checks/{cid}/run").json()["last"]["ok"] == 1          # server answered -> up
        H.code = 503
        c.post(f"/api/monitor/checks/{cid}/run"); r = c.post(f"/api/monitor/checks/{cid}/run").json()
        assert r["state"] == "down" and r["last"]["detail"] == "HTTP 503"
    finally:
        H.code = 200; srv.shutdown()


def test_tick_runs_due_checks_on_their_interval_with_injected_clock(settings):
    app, c = mk(settings)
    srv = Listener(free_port()).start()
    try:
        cid = add_tcp(c, srv.port, interval_s=60)
        t = 1_000_000.0
        assert app.monitor.tick(t)["checked"] == 1
        assert app.monitor.tick(t + 30)["checked"] == 0                 # not due yet
        assert app.monitor.tick(t + 61)["checked"] == 1
        assert len(c.get(f"/api/monitor/checks/{cid}/history").json()) == 2
    finally:
        srv.stop()


def test_state_and_alert_survive_restart_without_duplicate_alert(settings):
    app, c = mk(settings)
    cid = add_tcp(c, free_port())                                       # nothing listens -> down
    c.post(f"/api/monitor/checks/{cid}/run"); c.post(f"/api/monitor/checks/{cid}/run")
    assert len(notes(app, "alert")) == 1
    app2, c2 = mk(settings)                                             # restart
    assert c2.get("/api/monitor").json()["checks"][0]["state"] == "down"
    c2.post(f"/api/monitor/checks/{cid}/run"); c2.post(f"/api/monitor/checks/{cid}/run")
    assert len(notes(app2, "alert")) == 1


def test_host_thresholds_alert_once_with_hysteresis_and_recover(settings):
    app, c = mk(settings)
    state = {"free": 50.0, "mem": 40.0}
    app.monitor.snapshot = lambda: {"disks": {"C:\\": {"used_pct": 100 - state["free"]}}, "memory": {"used_pct": state["mem"]}}
    t = 2_000_000.0
    app.monitor.host_sample(t)
    assert notes(app) == []
    state.update(free=5.0, mem=95.0)
    app.monitor.host_sample(t + 30); app.monitor.host_sample(t + 60)
    titles = sorted(n["title"] for n in notes(app, "alert"))
    assert titles == ["High memory use", "Low disk space on C:\\"]                   # once each, not per sample
    state.update(free=11.0, mem=88.0)                                    # inside hysteresis band: still alerting
    app.monitor.host_sample(t + 90)
    assert notes(app, "recovery") == []
    state.update(free=40.0, mem=50.0)
    app.monitor.host_sample(t + 120)
    assert len(notes(app, "recovery")) == 2


def test_threshold_api_validation_and_effect(settings):
    app, c = mk(settings)
    assert c.put("/api/monitor/thresholds", json={"disk_free_pct_min": 50}).json()["disk_free_pct_min"] == 50
    assert c.put("/api/monitor/thresholds", json={"disk_free_pct_min": 0}).status_code == 422
    assert c.put("/api/monitor/thresholds", json={"evil": 1}).status_code == 422
    assert c.put("/api/monitor/thresholds", json={"cpu_pct_max": True}).status_code == 422
    app2, c2 = mk(settings)
    assert c2.get("/api/monitor").json()["thresholds"]["disk_free_pct_min"] == 50     # persisted


@pytest.mark.parametrize("body", [
    {"name": "x", "kind": "icmp", "target": "127.0.0.1"},
    {"name": "x", "kind": "tcp", "target": "169.254.169.254", "port": 80},
    {"name": "x", "kind": "tcp", "target": "metadata.google.internal", "port": 80},
    {"name": "x", "kind": "tcp", "target": "bad host!", "port": 80},
    {"name": "x", "kind": "tcp", "target": "127.0.0.1"},
    {"name": "x", "kind": "http", "target": "file:///etc/passwd"},
    {"name": "x", "kind": "http", "target": "http://u:p@127.0.0.1/"},
    {"name": "x", "kind": "http", "target": "http://169.254.169.254/latest"},
    {"name": "x", "kind": "tcp", "target": "127.0.0.1", "port": 80, "interval_s": 5},
    {"name": "", "kind": "tcp", "target": "127.0.0.1", "port": 80},
])
def test_check_validation_rejects_unsafe_or_invalid(settings, body):
    app, c = mk(settings)
    assert c.post("/api/monitor/checks", json=body).status_code in (422,)
    assert c.get("/api/monitor").json()["checks"] == []


def test_check_limit_delete_and_auth(settings):
    app, c = mk(settings)
    for i in range(50):
        assert c.post("/api/monitor/checks", json={"name": f"c{i}", "kind": "tcp", "target": "127.0.0.1", "port": 1000 + i}).status_code == 200
    assert c.post("/api/monitor/checks", json={"name": "x", "kind": "tcp", "target": "127.0.0.1", "port": 9}).status_code == 422
    cid = c.get("/api/monitor").json()["checks"][0]["id"]
    assert c.delete(f"/api/monitor/checks/{cid}").status_code == 200 and c.delete(f"/api/monitor/checks/{cid}").status_code == 404
    assert c.post("/api/monitor/checks/999/run").status_code == 404
    anon = TestClient(app)
    assert anon.get("/api/monitor").status_code in (401, 403) and anon.post("/api/monitor/checks", json={}).status_code in (401, 403)


def test_results_are_capped(settings, monkeypatch):
    import jarvis_core.monitor as M
    monkeypatch.setattr(M, "KEEP_RESULTS", 5)
    app, c = mk(settings)
    cid = add_tcp(c, free_port())
    for _ in range(9):
        c.post(f"/api/monitor/checks/{cid}/run")
    assert len(c.get(f"/api/monitor/checks/{cid}/history", params={"limit": 100}).json()) == 5


def test_toast_notifier_is_used_for_alerts(settings):
    app, c = mk(settings)
    sent = []
    class N:
        def available(self): return True
        def notify(self, t, b): sent.append((t, b)); return True, "ok"
    app.scheduler.notifier = N()                                         # stub: real toast delivery was verified in Slice 5
    cid = add_tcp(c, free_port())
    c.post(f"/api/monitor/checks/{cid}/run"); c.post(f"/api/monitor/checks/{cid}/run")
    assert len(sent) == 1 and "DOWN" in sent[0][1] and "windows-toast: ok" in notes(app, "alert")[0]["delivery"]


def test_real_host_metrics_on_this_machine():
    s = system_snapshot(["."])
    assert 0 <= s["memory"]["used_pct"] <= 100 and s["memory"]["total"] > 0 and s["uptime_s"] > 0 and s["disks"]
    cs = CpuSampler()
    assert cs.sample() is None
    t = time.time()
    while time.time() - t < 0.3:
        sum(range(10000))
    v = cs.sample()
    assert v is not None and 0 <= v <= 100


def test_real_host_sample_is_stored_and_overview_reports_it(settings):
    app, c = mk(settings)
    app.monitor.host_sample(); time.sleep(0.2); app.monitor.host_sample()
    o = c.get("/api/monitor").json()
    assert o["host_latest"]["mem_pct"] is not None and len(o["host_history"]) == 2 and "No ICMP" in o["scope"]


def test_it_admin_agent_reports_monitoring_without_ai(settings):
    app, c = mk(settings)
    add_tcp(c, free_port(), name="Router")
    r = c.post("/api/agents/run", json={"task": "system health", "agent": "it_admin"}).json()
    assert r["mode"] == "no_ai" and "Monitoring" in r["result"] and "Router" in r["result"]
