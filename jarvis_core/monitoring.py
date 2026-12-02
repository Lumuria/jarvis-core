"""Real, local-host-only health metrics. Remote servers/NAS/network monitoring is NOT implemented (Phase 7)."""
import os
import shutil
import time


def system_snapshot(paths: list[str]) -> dict:
    s: dict = {"scope": "this host only (the machine running JARVIS)", "ts": time.time()}
    try:
        s["load_avg"] = list(os.getloadavg())
        s["cpu_count"] = os.cpu_count()
    except (OSError, AttributeError):  # getloadavg does not exist on Windows
        s["cpu_count"] = os.cpu_count()
    try:
        mem = {}
        with open("/proc/meminfo") as f:
            for line in f:
                k, v = line.split(":", 1)
                if k in ("MemTotal", "MemAvailable"):
                    mem[k] = int(v.split()[0]) * 1024
        if "MemTotal" in mem and "MemAvailable" in mem:
            s["memory"] = {"total": mem["MemTotal"], "available": mem["MemAvailable"],
                           "used_pct": round(100 * (1 - mem["MemAvailable"] / mem["MemTotal"]), 1)}
    except (OSError, ValueError):
        pass
    try:
        with open("/proc/uptime") as f:
            s["uptime_s"] = float(f.read().split()[0])
    except (OSError, ValueError):
        pass
    disks = {}
    for p in paths:
        try:
            u = shutil.disk_usage(p)
            disks[p] = {"total": u.total, "free": u.free, "used_pct": round(100 * (u.total - u.free) / u.total, 1)}
        except OSError:
            pass
    s["disks"] = disks
    return s
