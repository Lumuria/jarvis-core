"""Smoke test of the REAL built executable (or `python -m jarvis_core` when no path is given).
Starts it as a separate process with a temp data dir, then drives it over real HTTP:
health, auth, local chat, document upload (DOCX + TXT => proves python-docx is bundled), search, monitor, integrations status, backup create+verify,
tunnel guard. Exit code != 0 on any failure."""
import base64
import io
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

PORT = 8793
BASE = f"http://127.0.0.1:{PORT}"


def call(method, path, token=None, body=None, headers=None):
    h = dict(headers or {})
    if token:
        h["Authorization"] = "Bearer " + token
    data = None
    if body is not None:
        data = json.dumps(body).encode(); h["Content-Type"] = "application/json"
    req = urllib.request.Request(BASE + path, data=data, method=method, headers=h)
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            raw = r.read(); return r.status, (json.loads(raw) if raw[:1] in (b"{", b"[") else raw.decode("utf-8", "replace"))
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")


def main():
    exe = sys.argv[1] if len(sys.argv) > 1 else None
    tmp = tempfile.mkdtemp()
    env = {**os.environ, "JARVIS_DATA_DIR": tmp, "JARVIS_PORT": str(PORT), "PYTHONUTF8": "1"}
    cmd = [exe, "--background"] if exe else [sys.executable, "-m", "jarvis_core", "--background"]
    log = open(os.path.join(tmp, "stdout.txt"), "wb")
    p = subprocess.Popen(cmd, env=env, stdout=log, stderr=subprocess.STDOUT)
    fails = []

    def check(name, cond, detail=""):
        print(("PASS " if cond else "FAIL ") + name + ("" if cond else f"  -> {detail}")[:300]); 
        if not cond:
            fails.append(name)

    try:
        for _ in range(60):
            if p.poll() is not None:
                break
            try:
                if call("GET", "/api/health")[0] == 200:
                    break
            except Exception:
                pass
            time.sleep(1)
        check("process started and /api/health answers", p.poll() is None and call("GET", "/api/health")[0] == 200, f"exit={p.poll()}")
        time.sleep(6)   # give the native window/tray (app mode) time to start or fail; the HTTP checks below must pass either way
        try:
            lg = open(os.path.join(tmp, "jarvis.log"), encoding="utf-8", errors="replace").read().splitlines()
            print("INFO ui log:", [x[-170:] for x in lg if "ui=" in x or "window" in x.lower() or "tray" in x.lower()][:8])
        except OSError as e:
            print("INFO no jarvis.log yet:", e)
        tok = open(os.path.join(tmp, "admin.token"), encoding="utf-8").read().strip()
        check("API refuses missing token", call("GET", "/api/status")[0] == 401)
        s, st = call("GET", "/api/status", tok); check("API accepts admin token", s == 200, st)
        s, r = call("POST", "/api/chat", tok, {"message": "what time is it"}); check("local chat answers", s == 200 and "reply" in r, r)
        s, page = call("GET", "/"); check("dashboard HTML served", s == 200 and "app.js" in page)
        s, js = call("GET", "/app.js"); check("dashboard JS served (static bundled)", s == 200 and "integrationsTab" in js)
        from docx import Document
        d = Document(); d.add_paragraph("The quarterly invoice for Acme Corporation was paid on Tuesday."); buf = io.BytesIO(); d.save(buf)
        s, r = call("POST", "/api/documents", tok, {"name": "acme.docx", "content_base64": base64.b64encode(buf.getvalue()).decode()})
        check("DOCX upload extracts text (python-docx bundled)", s == 200 and not r.get("duplicate"), r)
        s, r = call("POST", "/api/documents", tok, {"name": "note.txt", "content_base64": base64.b64encode("اجتماع الفريق يوم الأحد الساعة العاشرة".encode()).decode()})
        check("TXT (Arabic) upload", s == 200, r)
        s, r = call("GET", "/api/search?q=Acme+invoice", tok); check("search finds the DOCX passage", s == 200 and "Acme" in json.dumps(r), r)
        s, r = call("GET", "/api/search?q=" + urllib.request.quote("اجتماع الفريق"), tok); check("Arabic search finds the TXT", s == 200 and "الأحد" in json.dumps(r, ensure_ascii=False), r)
        s, r = call("GET", "/api/monitor", tok); check("monitor overview", s == 200 and "thresholds" in r, r)
        s, r = call("GET", "/api/integrations", tok); check("integrations status", s == 200 and r["whatsapp"]["state"] == "not_configured", r)
        s, r = call("POST", "/api/backups", tok); check("backup create", s == 200, r)
        name = r.get("name") if isinstance(r, dict) else None
        if name:
            s, v = call("POST", f"/api/backups/{name}/verify", tok); check("backup verify", s == 200 and v.get("ok"), v)
        s, _ = call("GET", "/", headers={"X-Forwarded-For": "1.2.3.4"}); check("tunnel guard: proxied request to dashboard -> 404", s == 404)
        s, _ = call("GET", "/api/status", tok, headers={"CF-Connecting-IP": "1.2.3.4"}); check("tunnel guard: proxied API request even with token -> 404", s == 404)
        c = subprocess.run([exe or sys.executable] + ([] if exe else ["-m", "jarvis_core"]), env=env, capture_output=True, text=True, timeout=60)
        check("second instance refuses to start (exit 3)", c.returncode == 3, c.returncode)
        log_txt = open(os.path.join(tmp, "jarvis.log"), encoding="utf-8", errors="replace").read() if os.path.exists(os.path.join(tmp, "jarvis.log")) else ""
        check("no traceback in jarvis.log", "Traceback" not in log_txt, log_txt[-400:])
    finally:
        p.terminate()
        try:
            p.wait(15)
        except Exception:
            p.kill()
    print("RESULT:", "ALL PASSED" if not fails else f"{len(fails)} FAILED: {fails}")
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    main()
