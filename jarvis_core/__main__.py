import os
import sys
import threading
import webbrowser

import uvicorn

from .api import create_app
from .config import Settings


def main():
    s = Settings.from_env()
    url = f"http://{s.host}:{s.port}"
    print("=" * 60)
    print(f" J.A.R.V.I.S. is running at {url}")
    print(f" Data folder : {s.data_dir}")
    print(f" ADMIN TOKEN : {s.token}")
    print(" (paste the token into the login page; keep it private)")
    print(" Press Ctrl+C or close this window to stop.")
    print("=" * 60, flush=True)
    background = "--background" in sys.argv   # used by the Windows start-up entry: no browser pop-up at login
    if not background and (getattr(sys, "frozen", False) or os.environ.get("JARVIS_OPEN_BROWSER") == "1"):
        threading.Timer(1.5, lambda: webbrowser.open(url)).start()
    app = create_app(s)
    app.scheduler.start()
    app.backups.start()
    uvicorn.run(app, host=s.host, port=s.port, log_level="warning")


if __name__ == "__main__":
    main()
