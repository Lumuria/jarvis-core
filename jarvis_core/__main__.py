import logging
import logging.handlers
import os
import sys
import threading
import time
import webbrowser

import uvicorn

from .api import create_app
from .config import Settings
from .instance import AlreadyRunning, InstanceLock
from . import window as winmod


def _hide_console(show=False):
    """Start-with-Windows runs with --background: hide the console window so no black box appears at login. Output goes to data/jarvis.log.
    (show=True brings it back, used if the native window fails so the person can still read the admin token.)"""
    if os.name != "nt":
        return
    try:
        import ctypes
        hwnd = ctypes.windll.kernel32.GetConsoleWindow()
        if hwnd:
            ctypes.windll.user32.ShowWindow(hwnd, 5 if show else 0)
    except Exception:
        pass


def _log_to_file(data_dir):
    h = logging.handlers.RotatingFileHandler(data_dir / "jarvis.log", maxBytes=1_000_000, backupCount=3, encoding="utf-8")
    h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    for name in ("", "uvicorn", "uvicorn.error", "uvicorn.access"):
        lg = logging.getLogger(name)
        lg.addHandler(h)
        lg.setLevel(logging.INFO if name == "" else lg.level or logging.WARNING)


def _ui_mode():
    """'window' = native window + tray (the packaged Windows app); 'browser' = open the default browser (development, or if the GUI libraries fail).
    Returns (mode, gui). `--browser` or JARVIS_UI=browser forces the old behaviour."""
    if "--browser" in sys.argv or os.environ.get("JARVIS_UI") == "browser":
        return "browser", None
    if not (getattr(sys, "frozen", False) or os.environ.get("JARVIS_UI") == "window"):
        return "browser", None
    try:
        return "window", winmod.load_gui()
    except Exception as e:     # missing library, no GUI backend...
        logging.getLogger("jarvis").warning("native window unavailable (%s); using the browser", e)
        return "browser", None


def main():
    s = Settings.from_env()
    url = f"http://{s.host}:{s.port}"
    background = "--background" in sys.argv   # used by the Windows start-up entry: no browser pop-up, no console window
    s.data_dir.mkdir(parents=True, exist_ok=True)
    mode, gui = _ui_mode()
    lock = InstanceLock(s.data_dir)
    try:
        lock.acquire(url, ui=mode)
    except AlreadyRunning as e:
        where = e.info.get("url") or url
        print(f"J.A.R.V.I.S. is already running for this data folder ({where}, pid {e.info.get('pid', '?')}). Not starting a second copy.", flush=True)
        if not background and getattr(sys, "frozen", False):
            if e.info.get("ui") == "window":
                winmod.request_show(s.data_dir)      # the running copy brings its window to the front
            else:
                webbrowser.open(where)
        sys.exit(3)
    if background:
        _hide_console()
    _log_to_file(s.data_dir)
    logging.getLogger("jarvis").info("starting pid=%s url=%s background=%s ui=%s", os.getpid(), url, background, mode)
    print("=" * 60)
    print(f" J.A.R.V.I.S. is running at {url}")
    print(f" Data folder : {s.data_dir}")
    print(f" ADMIN TOKEN : {s.token}")
    print(" (paste the token into the login page; keep it private)")
    print(" Press Ctrl+C or close this window to stop.")
    print("=" * 60, flush=True)
    if mode == "browser" and not background and (getattr(sys, "frozen", False) or os.environ.get("JARVIS_OPEN_BROWSER") == "1"):
        threading.Timer(1.5, lambda: webbrowser.open(url)).start()
    app = create_app(s)
    app.scheduler.start()
    app.backups.start()
    app.monitor.start()
    app.integrations.start()
    server = uvicorn.Server(uvicorn.Config(app, host=s.host, port=s.port, log_level="warning"))
    if mode != "window":
        server.run()
        return
    _run_with_window(server, s, url, background, gui)


def _run_with_window(server, s, url, background, gui):
    """Server in a background thread, GUI loop on the main thread. If the GUI cannot start, JARVIS keeps running headless
    (and opens the browser unless it was started in the background) - a GUI problem must never take the assistant down."""
    log = logging.getLogger("jarvis")
    t = threading.Thread(target=server.run, name="jarvis-server", daemon=True)
    t.start()
    for _ in range(150):
        if server.started or not t.is_alive():
            break
        time.sleep(0.1)
    if not server.started:
        t.join()
        return
    shell = None
    _hide_console()                          # app mode: the window is the interface, no black console box
    try:
        shell = winmod.DesktopShell(url, s.token, s.data_dir, background=background, on_quit=lambda: setattr(server, "should_exit", True), gui=gui)
        shell.run()
    except Exception:
        log.exception("native window failed; continuing without it")
        _hide_console(show=True)
        try:
            if shell is not None and shell.icon is not None:
                shell.icon.stop()            # do not leave a tray icon that controls nothing
        except Exception:
            pass
        if not background:
            webbrowser.open(url)
    if shell is not None and shell.quitting:
        server.should_exit = True
    t.join()


if __name__ == "__main__":
    main()
