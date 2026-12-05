import logging
import logging.handlers
import os
import sys
import threading
import webbrowser

import uvicorn

from .api import create_app
from .config import Settings
from .instance import AlreadyRunning, InstanceLock


def _hide_console():
    """Start-with-Windows runs with --background: hide the console window so no black box appears at login. Output goes to data/jarvis.log."""
    if os.name != "nt":
        return
    try:
        import ctypes
        hwnd = ctypes.windll.kernel32.GetConsoleWindow()
        if hwnd:
            ctypes.windll.user32.ShowWindow(hwnd, 0)
    except Exception:
        pass


def _log_to_file(data_dir):
    h = logging.handlers.RotatingFileHandler(data_dir / "jarvis.log", maxBytes=1_000_000, backupCount=3, encoding="utf-8")
    h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    for name in ("", "uvicorn", "uvicorn.error", "uvicorn.access"):
        lg = logging.getLogger(name)
        lg.addHandler(h)
        lg.setLevel(logging.INFO if name == "" else lg.level or logging.WARNING)


def main():
    s = Settings.from_env()
    url = f"http://{s.host}:{s.port}"
    background = "--background" in sys.argv   # used by the Windows start-up entry: no browser pop-up, no console window
    s.data_dir.mkdir(parents=True, exist_ok=True)
    lock = InstanceLock(s.data_dir)
    try:
        lock.acquire(url)
    except AlreadyRunning as e:
        where = e.info.get("url") or url
        print(f"J.A.R.V.I.S. is already running for this data folder ({where}, pid {e.info.get('pid', '?')}). Not starting a second copy.", flush=True)
        if not background and getattr(sys, "frozen", False):
            webbrowser.open(where)
        sys.exit(3)
    if background:
        _hide_console()
    _log_to_file(s.data_dir)
    logging.getLogger("jarvis").info("starting pid=%s url=%s background=%s", os.getpid(), url, background)
    print("=" * 60)
    print(f" J.A.R.V.I.S. is running at {url}")
    print(f" Data folder : {s.data_dir}")
    print(f" ADMIN TOKEN : {s.token}")
    print(" (paste the token into the login page; keep it private)")
    print(" Press Ctrl+C or close this window to stop.")
    print("=" * 60, flush=True)
    if not background and (getattr(sys, "frozen", False) or os.environ.get("JARVIS_OPEN_BROWSER") == "1"):
        threading.Timer(1.5, lambda: webbrowser.open(url)).start()
    app = create_app(s)
    app.scheduler.start()
    app.backups.start()
    app.monitor.start()
    app.integrations.start()
    uvicorn.run(app, host=s.host, port=s.port, log_level="warning")


if __name__ == "__main__":
    main()
