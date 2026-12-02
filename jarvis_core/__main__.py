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
    print(f"J.A.R.V.I.S. core on {url}\nAdmin token file: {s.data_dir / 'admin.token'}\nPress Ctrl+C to stop.")
    if getattr(sys, "frozen", False) or os.environ.get("JARVIS_OPEN_BROWSER") == "1":
        threading.Timer(1.5, lambda: webbrowser.open(url)).start()
    uvicorn.run(create_app(s), host=s.host, port=s.port, log_level="warning")


if __name__ == "__main__":
    main()
