"""Real, local-host health metrics (Linux /proc and Windows via ctypes). Remote checks live in monitor.py."""
import os
import shutil
import sys
import time

WIN = sys.platform == "win32"


class CpuSampler:
    """CPU busy % between two calls (needs a previous sample, so the first call returns None)."""
    def __init__(self):
        self.prev = None

    @staticmethod
    def _read():
        if WIN:
            import ctypes
            from ctypes import wintypes
            i, k, u = wintypes.FILETIME(), wintypes.FILETIME(), wintypes.FILETIME()
            if not ctypes.windll.kernel32.GetSystemTimes(ctypes.byref(i), ctypes.byref(k), ctypes.byref(u)):
                return None
            q = lambda f: (f.dwHighDateTime << 32) | f.dwLowDateTime
            idle, total = q(i), q(k) + q(u)            # kernel time already includes idle time
            return idle, total
        try:
            with open("/proc/stat") as f:
                v = [int(x) for x in f.readline().split()[1:]]
            return v[3] + (v[4] if len(v) > 4 else 0), sum(v[:8])
        except (OSError, ValueError, IndexError):
            return None

    def sample(self):
        cur = self._read()
        prev, self.prev = self.prev, cur
        if not cur or not prev or cur[1] <= prev[1]:
            return None
        return round(100 * (1 - (cur[0] - prev[0]) / (cur[1] - prev[1])), 1)


def _memory():
    if WIN:
        import ctypes

        class MS(ctypes.Structure):
            _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong), ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                        ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong), ("ullTotalVirtual", ctypes.c_ulonglong),
                        ("ullAvailVirtual", ctypes.c_ulonglong), ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
        m = MS(); m.dwLength = ctypes.sizeof(MS)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m)):
            return {"total": m.ullTotalPhys, "available": m.ullAvailPhys, "used_pct": float(m.dwMemoryLoad)}
        return None
    try:
        mem = {}
        with open("/proc/meminfo") as f:
            for line in f:
                k, v = line.split(":", 1)
                if k in ("MemTotal", "MemAvailable"):
                    mem[k] = int(v.split()[0]) * 1024
        if "MemTotal" in mem and "MemAvailable" in mem:
            return {"total": mem["MemTotal"], "available": mem["MemAvailable"], "used_pct": round(100 * (1 - mem["MemAvailable"] / mem["MemTotal"]), 1)}
    except (OSError, ValueError):
        pass
    return None


def _uptime():
    if WIN:
        import ctypes
        k = ctypes.windll.kernel32
        k.GetTickCount64.restype = ctypes.c_ulonglong
        return k.GetTickCount64() / 1000.0
    try:
        with open("/proc/uptime") as f:
            return float(f.read().split()[0])
    except (OSError, ValueError):
        return None


def system_snapshot(paths: list[str]) -> dict:
    s: dict = {"scope": "this host only (the machine running JARVIS)", "ts": time.time(), "cpu_count": os.cpu_count()}
    try:
        s["load_avg"] = list(os.getloadavg())
    except (OSError, AttributeError):  # getloadavg does not exist on Windows
        pass
    m = _memory()
    if m:
        s["memory"] = m
    u = _uptime()
    if u is not None:
        s["uptime_s"] = u
    disks = {}
    for p in paths:
        try:
            d = shutil.disk_usage(p)
            disks[p] = {"total": d.total, "free": d.free, "used_pct": round(100 * (d.total - d.free) / d.total, 1)}
        except OSError:
            pass
    s["disks"] = disks
    return s
