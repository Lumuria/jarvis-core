"""Windows 'start with Windows' registration (per-user Run key, no admin rights needed).
Registration is real only on Windows; elsewhere status() says unsupported. `winreg` is injectable for tests."""
from __future__ import annotations
import os
import sys

KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
NAME = "JARVIS"


def command() -> str:
    if getattr(sys, "frozen", False):
        return f'"{sys.executable}" --background'
    return f'"{sys.executable}" -m jarvis_core --background'


class StartupManager:
    def __init__(self, reg=None, name: str = NAME, key: str = KEY):
        self.name, self.key = name, key
        if reg is None and os.name == "nt":
            import winreg as reg  # type: ignore
        self.reg = reg

    def supported(self) -> bool:
        return self.reg is not None

    def status(self) -> dict:
        if not self.supported():
            return {"supported": False, "enabled": False, "detail": "Windows only"}
        try:
            with self.reg.OpenKey(self.reg.HKEY_CURRENT_USER, self.key, 0, self.reg.KEY_READ) as k:
                val, _ = self.reg.QueryValueEx(k, self.name)
            return {"supported": True, "enabled": True, "command": val, "matches_this_install": val == command()}
        except OSError:
            return {"supported": True, "enabled": False, "detail": "not registered"}

    def enable(self) -> dict:
        if not self.supported():
            return {"supported": False, "enabled": False, "detail": "Windows only"}
        with self.reg.CreateKeyEx(self.reg.HKEY_CURRENT_USER, self.key, 0, self.reg.KEY_SET_VALUE) as k:   # creates the Run key if a fresh profile lacks it
            self.reg.SetValueEx(k, self.name, 0, self.reg.REG_SZ, command())
        return self.status()

    def disable(self) -> dict:
        if not self.supported():
            return {"supported": False, "enabled": False, "detail": "Windows only"}
        try:
            with self.reg.OpenKey(self.reg.HKEY_CURRENT_USER, self.key, 0, self.reg.KEY_SET_VALUE) as k:
                self.reg.DeleteValue(k, self.name)
        except OSError:
            pass
        return self.status()
