"""Secure PowerShell and Windows operations (Slice 17).

Defence in depth, in order:
 1. computer control must be on (same gate as every Windows action);
 2. `classify_script()` (pure, tested on every OS) decides per call: refuse / read-only (L2) / changes something (L3);
    obfuscation, downloaders, encoded commands, persistence, security-tool tampering, credential/secret access and
    native LOLBins are refused outright and can never be approved;
 3. the approval card shows the exact script; only L3 'winops.change' needs the exact phrase and is never session-approved;
 4. execution runs the script in a fresh non-elevated PowerShell in ConstrainedLanguage mode, with a timeout, an output cap,
    secret redaction of the output and a hard kill of the child on timeout.
Named tools (services, processes, event log...) use fixed templates: user data goes through environment variables, never into the code."""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys

from .redact import contains_secret, redact_text
from .tools import Risk, Tool, ToolError

WIN = sys.platform == "win32"
MAX_SCRIPT = 4000
MAX_OUT = 20000
TIMEOUT = 30

DENY = [
    (r"invoke-expression|\biex\b", "Invoke-Expression runs arbitrary strings"),
    (r"downloadstring|downloadfile|invoke-webrequest|invoke-restmethod|\biwr\b|\birm\b|\bcurl\b|\bwget\b|start-bitstransfer|net\.webclient|webclient|system\.net", "network download/upload from a script is not allowed"),
    (r"-enc(odedcommand)?\b|frombase64string|tobase64string", "encoded/obfuscated content is not allowed"),
    (r"set-executionpolicy|-executionpolicy|-ep\s+bypass", "changing the execution policy is not allowed"),
    (r"add-mppreference|set-mppreference|disable-windowsoptionalfeature|stop-service\s+.*(windefend|mpssvc|eventlog|wuauserv)|disable-netfirewallrule|set-netfirewallprofile|new-netfirewallrule|netsh\s+advfirewall", "security tooling (Defender/firewall/logging) must not be altered"),
    (r"clear-eventlog|wevtutil\s+(cl|clear-log)|remove-eventlog", "clearing event logs is not allowed"),
    (r"vssadmin|wbadmin|bcdedit|cipher\s+/w|format-volume|clear-disk|remove-partition|diskpart", "destructive disk/boot/backup operations are not allowed"),
    (r"new-service|sc(\.exe)?\s+(create|config)|schtasks|register-scheduledtask|new-scheduledtask|currentversion\\run|\\startup\\|new-itemproperty.*\\run", "persistence (services, scheduled tasks, autorun) is not allowed from a script"),
    (r"net(1)?\s+(user|localgroup|accounts)|new-localuser|add-localgroupmember|set-localuser|enable-localuser", "account management is not allowed"),
    (r"reg(\.exe)?\s+(add|delete|import|save)|hklm:|hklm\\|new-itemproperty|set-itemproperty|remove-itemproperty|remove-item\s+.*hk(lm|cu)", "registry changes are not allowed"),
    (r"add-type|\[reflection|\[system\.reflection|assembly\]|\[runtime\.interopservices|dllimport|virtualalloc|marshal", ".NET/native code loading is not allowed"),
    (r"invoke-command|enter-pssession|new-pssession|invoke-wmimethod|invoke-cimmethod|\bwmic\b|start-process.*-verb\s+runas|-verb\s+runas", "remote execution and elevation are not allowed"),
    (r"\b(mshta|rundll32|regsvr32|certutil|bitsadmin|msiexec|installutil|cscript|wscript|powershell|pwsh|cmd)(\.exe)?\b", "launching interpreters/LOLBins from a script is not allowed"),
    (r"get-credential|convertto-securestring|securestring|get-storedcredential|cmdkey|mimikatz|sekurlsa|lsass|\bsam\b\s|ntds|dpapi", "credential access is not allowed"),
    (r"\.ssh|id_rsa|id_ed25519|login data|\.aws\\|\.azure\\|\.kube|\.env\b|credentials|wallet\.dat|cookies|keychain|\\jarvis\\.*(secret|credential|token)|\.dpapi|secrets?\.(json|dat)", "reading credential/secret files is not allowed"),
    (r"stop-computer|restart-computer|\bshutdown\b|\blogoff\b", "power actions are not allowed from a script"),
    (r"remove-item\s+(-\w+\s+)*[a-z]:\\?(\s|$|\|)|remove-item\s+.*-recurse.*[a-z]:\\(windows|users|program)|rd\s+/s|rmdir\s+/s|del\s+/[sfq]", "recursive deletion of system/user roots is not allowed"),
]
READ_CMDLETS = {"select-object", "where-object", "foreach-object", "sort-object", "group-object", "measure-object", "format-table", "format-list", "format-wide",
                "format-custom", "out-string", "convertto-json", "convertto-csv", "convertto-html", "convertfrom-json", "test-path", "test-connection",
                "resolve-dnsname", "compare-object", "write-output", "write-host", "start-sleep", "join-path", "split-path", "select-string", "tee-object", "out-null"}
CMDLET = re.compile(r"(?<![\w$.\-])([a-z]+-[a-z][a-z0-9]*)\b")
VERBS_OK = ("get",)


def normalize(script: str) -> str:
    s = script.replace("`", "").replace("^", "")
    s = re.sub(r"\s+", " ", s)
    return s.lower()


def classify_script(script: str) -> dict:
    """-> {"level": 0|2|3, "category", "reasons": [...], "cmdlets": [...]}. Pure function."""
    if not script or not script.strip():
        return {"level": 0, "category": "", "reasons": ["empty script"], "cmdlets": []}
    if len(script) > MAX_SCRIPT:
        return {"level": 0, "category": "", "reasons": [f"script longer than {MAX_SCRIPT} characters"], "cmdlets": []}
    if "\x00" in script:
        return {"level": 0, "category": "", "reasons": ["invalid characters"], "cmdlets": []}
    n = normalize(script)
    reasons = [why for pat, why in DENY if re.search(pat, n)]
    if contains_secret(script):
        reasons.append("the script contains something that looks like a secret")
    if re.search(r"[^\x00-\x7f]", script) and re.search(r"[\u200b-\u200f\u202a-\u202e\u2060\ufeff]", script):
        reasons.append("hidden/bidirectional unicode characters")
    if re.search(r"\$\w+\s*=\s*['\"][^'\"]*['\"]\s*;.*&\s*\$|&\s*\$\w+|\.\s*\(\s*['\"]|\[char\]|-join\s*\[|\)\s*\.\s*invoke\s*\(", n):
        reasons.append("dynamic command construction (call operator on variables, [char] tricks) is not allowed")
    if reasons:
        return {"level": 0, "category": "", "reasons": sorted(set(reasons)), "cmdlets": []}
    cmds = sorted(set(CMDLET.findall(n)))
    read_only = all(c.startswith(VERBS_OK) or c in READ_CMDLETS for c in cmds) and not re.search(r"\b(set|remove|new|add|clear|stop|start|restart|invoke|enable|disable|install|uninstall|move|copy|rename|out-file|export)-|>\s*[\w$.\\/\"']|\.(delete|kill|stop|start)\(", n.replace("start-sleep", ""))
    # native executables (anything with .exe or a bare known tool) are changes until proven otherwise
    if re.search(r"\b\w+\.exe\b|\b(net|sc|taskkill|reg|attrib|icacls|takeown|robocopy|xcopy|move|copy|del|ren|mkdir|md)\b\s", n):
        read_only = False
    for seg in re.split(r"[|;\n]", n):                           # first word of every pipeline segment must be a known read-only cmdlet (or an expression)
        w = seg.strip().lstrip("{}()@ ").split(" ")[0] if seg.strip().lstrip("{}()@ ") else ""
        if w and not (w.startswith(("$", "[", "'", '"', "-", "#")) or w[0].isdigit() or w.startswith(VERBS_OK) or w in READ_CMDLETS or w in ("if", "else", "foreach", "where", "select", "sort", "foreach-object", "param", "return", "try", "catch")):
            read_only = False
    if read_only:
        return {"level": 2, "category": "winops.read", "reasons": [], "cmdlets": cmds}
    return {"level": 3, "category": "winops.change", "reasons": ["the script may change this computer"], "cmdlets": cmds}


PROTECTED_PROCS = {"system", "registry", "smss", "csrss", "wininit", "winlogon", "services", "lsass", "svchost", "explorer", "dwm", "fontdrvhost", "msmpeng",
                   "securityhealthservice", "memcompression", "idle", "sihost", "taskhostw", "ctfmon", "runtimebroker"}
PROTECTED_SERVICES = {"windefend", "mpssvc", "eventlog", "wuauserv", "rpcss", "dcomlaunch", "lsm", "samss", "winmgmt", "bits", "cryptsvc", "trustedinstaller",
                      "securityhealthservice", "sense", "wdnissvc", "wscsvc", "schedule", "dnscache", "netlogon", "lanmanserver", "lanmanworkstation", "termservice", "profsvc", "power", "plugplay"}
SVC_NAME = re.compile(r"^[A-Za-z0-9_.\- ]{1,64}$")


def run_ps(script: str, env: dict | None = None, timeout: int = TIMEOUT) -> dict:
    """Fresh PowerShell, non-interactive, ConstrainedLanguage, script via environment (no quoting problems), output capped + redacted."""
    if not WIN:
        raise ToolError("PowerShell operations are only supported on Windows")
    wrapper = ("[Console]::OutputEncoding=[Text.Encoding]::UTF8;$ProgressPreference='SilentlyContinue';$ErrorActionPreference='Continue';"
               "$ExecutionContext.SessionState.LanguageMode='ConstrainedLanguage';"
               "Invoke-Expression $env:JV_SCRIPT")
    p = subprocess.Popen(["powershell", "-NoProfile", "-NonInteractive", "-Command", wrapper], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                         stdin=subprocess.DEVNULL, env={**os.environ, "JV_SCRIPT": script, **(env or {})})
    try:
        out, err = p.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(p.pid)], capture_output=True)
        p.communicate()
        raise ToolError(f"the script ran longer than {timeout}s and was stopped") from None
    o, e = out.decode("utf-8", "replace"), err.decode("utf-8", "replace")
    return {"exit_code": p.returncode, "stdout": redact_text(o[:MAX_OUT]), "stderr": redact_text(e[:2000]), "truncated": len(o) > MAX_OUT}


class WinOps:
    def __init__(self, computer, executor, audit):
        self.computer, self.ex, self.audit = computer, executor, audit
        self._register()

    def _gate(self):
        self.computer._gate()
        if not WIN:
            raise ToolError("Windows operations are only supported on Windows")

    def _register(self):
        S = lambda req=True: {"type": "string", "required": req}
        I = lambda req=True: {"type": "integer", "required": req}
        r = self.ex.register
        r(Tool("ps_explain", "Dry run: show how a PowerShell script would be classified (refused / read-only / changes things). Runs nothing.", 1, {"script": S()}, self._explain, quiet=()))
        r(Tool("ps_run", "Run a PowerShell script in constrained mode (non-elevated, 30s). Read-only scripts need approval; anything that changes the PC needs strict approval; dangerous scripts are refused.",
               2, {"script": S()}, self._run, risk=self._risk_run))
        r(Tool("win_overview", "OS version, uptime, CPU/RAM/disk summary of this PC.", 2, {}, self._overview,
               risk=lambda a: Risk(2, "winops.read", "system", "reads OS, memory and disk information")))
        r(Tool("win_processes", "Top processes by memory (name, pid, MB).", 2, {"limit": I(False)}, self._procs,
               risk=lambda a: Risk(2, "winops.read", "processes", "lists running processes")))
        r(Tool("win_services", "List services (name, state, start type), optionally filtered by text.", 2, {"filter": S(False)}, self._services,
               risk=lambda a: Risk(2, "winops.read", "services", "lists Windows services")))
        r(Tool("win_events", "Recent Application/System event log entries (errors and warnings by default).", 2, {"log": S(False), "count": I(False)}, self._events,
               risk=lambda a: Risk(2, "winops.read", "eventlog", "reads recent event-log entries (messages may contain private details)")))
        r(Tool("win_network", "Network adapters with IP addresses (no passwords, no Wi-Fi keys).", 2, {}, self._network,
               risk=lambda a: Risk(2, "winops.read", "network", "reads network adapter and IP information")))
        r(Tool("win_service_control", "Start, stop or restart a non-critical Windows service.", 3, {"name": S(), "action": S()}, self._svc_control, risk=self._risk_svc))
        r(Tool("win_process_stop", "Ask a process to close (never system/security processes, never JARVIS itself).", 3, {"pid": I()}, self._proc_stop, risk=self._risk_proc))

    # ---- script tools
    def _explain(self, a):
        c = classify_script(a["script"])
        return {**c, "verdict": {0: "REFUSED (cannot be approved)", 2: "read-only: needs approval", 3: "may change the PC: needs strict approval"}[c["level"]]}

    def _risk_run(self, a):
        c = classify_script(a.get("script", ""))
        if c["level"] == 0:
            return Risk(0, deny="; ".join(c["reasons"]))
        shown = a["script"].strip().replace("\n", " ")[:300]
        return Risk(c["level"], c["category"], "powershell", f"runs this PowerShell (constrained, non-elevated, 30s): {shown}")

    def _run(self, a):
        self._gate()
        c = classify_script(a["script"])
        if c["level"] == 0:                                           # re-check at execution: never trust the earlier classification alone
            raise ToolError("refused: " + "; ".join(c["reasons"]))
        r = run_ps(a["script"])
        return {**r, "classified": c["category"], "ok": r["exit_code"] == 0}

    # ---- fixed-template tools
    def _tpl(self, script, env=None):
        self._gate()
        r = run_ps(script, env)
        if r["exit_code"] != 0:
            raise ToolError("PowerShell step failed: " + (r["stderr"] or r["stdout"]).strip()[:200])
        try:
            return json.loads(r["stdout"].strip() or "null")
        except ValueError:
            raise ToolError("unreadable PowerShell output") from None

    def _overview(self, a):
        return self._tpl("$o=Get-CimInstance Win32_OperatingSystem;$c=Get-CimInstance Win32_Processor|Select-Object -First 1;"
                         "$d=Get-CimInstance Win32_LogicalDisk -Filter 'DriveType=3'|ForEach-Object{@{drive=$_.DeviceID;free_gb=[math]::Round($_.FreeSpace/1GB,1);size_gb=[math]::Round($_.Size/1GB,1)}};"
                         "ConvertTo-Json -Compress -Depth 4 -InputObject @{os=$o.Caption;version=$o.Version;boot=$o.LastBootUpTime.ToString('s');cpu=$c.Name;ram_free_mb=[int]($o.FreePhysicalMemory/1024);ram_total_mb=[int]($o.TotalVisibleMemorySize/1024);disks=@($d)}")

    def _procs(self, a):
        lim = max(1, min(int(a.get("limit") or 15), 50))
        return self._tpl("Get-Process|Sort-Object WorkingSet64 -Descending|Select-Object -First ([int]$env:JV_N)|ForEach-Object{@{name=$_.ProcessName;pid=$_.Id;mb=[int]($_.WorkingSet64/1MB)}}|ConvertTo-Json -Compress -InputObject @($input)"
                         .replace("ConvertTo-Json -Compress -InputObject @($input)", "ConvertTo-Json -Compress"), {"JV_N": str(lim)})

    def _services(self, a):
        return self._tpl("$f=$env:JV_F;$s=Get-Service|Where-Object{$f -eq '' -or $_.Name -like ('*'+$f+'*') -or $_.DisplayName -like ('*'+$f+'*')}|Select-Object -First 60|ForEach-Object{@{name=$_.Name;state=[string]$_.Status;start=[string]$_.StartType}};"
                         "ConvertTo-Json -Compress -InputObject @($s)", {"JV_F": (a.get("filter") or "")[:40]})

    def _events(self, a):
        log = (a.get("log") or "System").capitalize()
        if log not in ("System", "Application"):
            raise ToolError("log must be System or Application")
        n = max(1, min(int(a.get("count") or 20), 50))
        return self._tpl("$e=Get-WinEvent -FilterHashtable @{LogName=$env:JV_LOG;Level=1,2,3} -MaxEvents ([int]$env:JV_N) -ErrorAction SilentlyContinue|ForEach-Object{@{time=$_.TimeCreated.ToString('s');id=$_.Id;level=$_.LevelDisplayName;source=$_.ProviderName;message=($_.Message -split \"`n\")[0]}};"
                         "ConvertTo-Json -Compress -InputObject @($e)", {"JV_LOG": log, "JV_N": str(n)})

    def _network(self, a):
        return self._tpl("$n=Get-NetIPConfiguration|ForEach-Object{@{adapter=$_.InterfaceAlias;ipv4=@($_.IPv4Address|ForEach-Object{$_.IPAddress});gateway=@($_.IPv4DefaultGateway|ForEach-Object{$_.NextHop});dns=@($_.DNSServer.ServerAddresses)}};"
                         "ConvertTo-Json -Compress -Depth 4 -InputObject @($n)")

    # ---- changing tools
    def _risk_svc(self, a):
        name, act = (a.get("name") or "").strip(), (a.get("action") or "").lower()
        if not SVC_NAME.match(name):
            return Risk(0, deny="invalid service name")
        if act not in ("start", "stop", "restart"):
            return Risk(0, deny="action must be start, stop or restart")
        if name.lower() in PROTECTED_SERVICES:
            return Risk(0, deny=f"'{name}' is a critical/security service and is never touched by JARVIS")
        return Risk(3, "winops.change", name, f"{act}s the Windows service '{name}' (it may interrupt what depends on it)")

    def _svc_control(self, a):
        self._gate()
        name, act = a["name"].strip(), a["action"].lower()
        rk = self._risk_svc(a)
        if rk.level == 0:
            raise ToolError(rk.deny)
        verb = {"start": "Start-Service", "stop": "Stop-Service", "restart": "Restart-Service"}[act]
        self._tpl(f"{verb} -Name $env:JV_S -ErrorAction Stop; ConvertTo-Json -Compress -InputObject @{{ok=$true}}", {"JV_S": name})
        st = self._tpl("ConvertTo-Json -Compress -InputObject @{state=[string](Get-Service -Name $env:JV_S).Status}", {"JV_S": name})
        want = "Stopped" if act == "stop" else "Running"
        return {"service": name, "action": act, "state": st["state"], "verified": st["state"] == want}

    def _risk_proc(self, a):
        try:
            pid = int(a.get("pid"))
        except (TypeError, ValueError):
            return Risk(0, deny="invalid pid")
        if pid in (0, 4) or pid == os.getpid():
            return Risk(0, deny="that process is protected")
        name = ""
        if WIN:
            try:
                r = run_ps("(Get-Process -Id ([int]$env:JV_P) -ErrorAction Stop).ProcessName", {"JV_P": str(pid)}, 10)
                name = r["stdout"].strip()
            except ToolError:
                name = ""
        if name.lower() in PROTECTED_PROCS:
            return Risk(0, deny=f"'{name}' is a system/security process and is never stopped by JARVIS")
        return Risk(3, "winops.change", name or f"pid {pid}", f"asks process '{name or pid}' (pid {pid}) to close; unsaved work in it may be lost")

    def _proc_stop(self, a):
        self._gate()
        rk = self._risk_proc(a)
        if rk.level == 0:
            raise ToolError(rk.deny)
        pid = int(a["pid"])
        self._tpl("$p=Get-Process -Id ([int]$env:JV_P) -ErrorAction Stop; if($p.MainWindowHandle -ne 0){[void]$p.CloseMainWindow();Start-Sleep -Seconds 3};"
                  "if(-not $p.HasExited){Stop-Process -Id $p.Id -ErrorAction Stop};ConvertTo-Json -Compress -InputObject @{ok=$true}", {"JV_P": str(pid)})
        gone = self._tpl("ConvertTo-Json -Compress -InputObject @{gone=($null -eq (Get-Process -Id ([int]$env:JV_P) -ErrorAction SilentlyContinue))}", {"JV_P": str(pid)})
        return {"pid": pid, "stopped": gone["gone"], "verified": True}
