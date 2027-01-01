"""Windows app mode: a native window (WebView2 via pywebview) plus a system-tray icon, instead of a browser tab.

Design rules
- Nothing here is required: if pywebview/pystray are missing or fail, JARVIS keeps serving over HTTP and the browser works as before.
- The window loads the same local dashboard (127.0.0.1) - no new server, no new API, no weaker auth. The admin token is handed to
  the window's own sessionStorage in memory (never written to a file or the log), so the person does not have to paste it each time.
- Closing the window hides it to the tray (reminders, monitoring and alerts keep running). "Quit" in the tray really stops JARVIS.
- A second launch does not start a second copy: it drops data/show.signal and the running copy shows its window.
- The GUI libraries are injected (`webview`, `pystray`, `imaging`) so the logic is unit-tested with fakes on any OS."""
from __future__ import annotations

import json
import logging
import os
import subprocess
import threading
import time
import webbrowser
from urllib.parse import quote
from pathlib import Path

log = logging.getLogger("jarvis.window")
SHOW_SIGNAL = "show.signal"
TITLE = "J.A.R.V.I.S."


def request_show(data_dir) -> None:
    """Called by a second launch: ask the running copy to bring its window to the front."""
    try:
        (Path(data_dir) / SHOW_SIGNAL).write_text(str(time.time()), encoding="utf-8")
    except OSError:
        pass


def load_gui():
    """Import the real GUI libraries. Returns (webview, pystray, PIL.Image, PIL.ImageDraw) or raises ImportError."""
    import webview            # noqa: PLC0415 - optional dependency
    import pystray            # noqa: PLC0415
    from PIL import Image, ImageDraw   # noqa: PLC0415
    return webview, pystray, Image, ImageDraw


def make_icon_image(Image, ImageDraw, size: int = 64):
    """The J.A.R.V.I.S. mark (ring, ring, core) drawn at runtime so no image file has to ship."""
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    c = size // 2
    d.ellipse((1, 1, size - 2, size - 2), fill=(10, 13, 18, 255))
    for r, w, col in ((c - 5, max(2, size // 22), (76, 184, 255, 255)), (c - 15, max(2, size // 32), (76, 184, 255, 150))):
        d.ellipse((c - r, c - r, c + r, c + r), outline=col, width=w)
    k = max(3, size // 9)
    d.ellipse((c - k, c - k, c + k, c + k), fill=(76, 184, 255, 255))
    return img


class DesktopShell:
    def __init__(self, url: str, token: str, data_dir, *, background: bool, on_quit, gui=None):
        self.url, self.token, self.data_dir = url, token, Path(data_dir)
        # The token travels in the URL *fragment*: browsers/WebView2 never send it to the server, and the dashboard moves it into
        # sessionStorage and erases it from the address at once. This does not depend on the page being ready (unlike evaluate_js).
        self.window_url = url + ("/#jt=" + quote(token, safe="") if token else "")
        self.background, self.on_quit = background, on_quit
        self.webview, self.pystray, self.Image, self.ImageDraw = gui if gui else load_gui()
        self.window = None
        self.icon = None
        self.quitting = False
        self._injected = False
        self._told = False
        self._stop_watch = threading.Event()

    # ------------------------------------------------------------ window
    def _on_loaded(self):
        """First page load: put the token into this window's sessionStorage and reload, so the dashboard opens already signed in."""
        if self._injected or not self.token:
            return
        self._injected = True
        try:
            self.window.evaluate_js("sessionStorage.setItem('jt', %s); location.reload();" % json.dumps(self.token))
        except Exception as e:   # the dashboard still works: the person can paste the token
            log.warning("auto sign-in failed: %s", e)

    def _on_closing(self):
        """The X button hides to the tray when a tray icon exists; otherwise it quits (never leaves an invisible JARVIS the person cannot reach)."""
        if self.quitting or self.icon is None:
            return True
        self.hide()
        if not self._told:
            self._told = True
            try:
                self.icon.notify("J.A.R.V.I.S. is still running here. Right-click the icon to quit.", TITLE)
            except Exception:
                pass
        return False       # cancel the close

    def show(self):
        try:
            if self.window is not None:
                self.window.show(); self.window.restore()
        except Exception as e:
            log.warning("show failed: %s", e)

    def hide(self):
        try:
            if self.window is not None:
                self.window.hide()
        except Exception as e:
            log.warning("hide failed: %s", e)

    # ------------------------------------------------------------ helpers the tray offers when sign-in by hand is awkward
    def copy_token(self):
        """Put the admin token on the clipboard (Windows `clip`), so it can be pasted even when no console/file is at hand."""
        if os.name != "nt" or not self.token:
            return False
        try:
            subprocess.run(["clip"], input=self.token.encode("ascii", "ignore"), check=True, timeout=10, creationflags=0x08000000)
            try:
                self.icon.notify("Admin token copied. Paste it with Ctrl+V.", TITLE)
            except Exception:
                pass
            return True
        except Exception as e:
            log.warning("copy token failed: %s", e)
            return False

    def open_data_folder(self):
        try:
            os.startfile(str(self.data_dir))      # noqa: S606 - Windows only; opens Explorer on the person's own data folder
        except Exception as e:
            log.warning("open folder failed: %s", e)

    # ------------------------------------------------------------ tray
    def _start_tray(self):
        try:
            ps = self.pystray
            menu = ps.Menu(
                ps.MenuItem("Open J.A.R.V.I.S.", lambda *_: self.show(), default=True),
                ps.MenuItem("Open in browser", lambda *_: webbrowser.open(self.url)),
                ps.MenuItem("Copy admin token", lambda *_: self.copy_token()),
                ps.MenuItem("Open data folder", lambda *_: self.open_data_folder()),
                ps.Menu.SEPARATOR,
                ps.MenuItem("Quit", lambda *_: self.quit()))
            self.icon = ps.Icon("JARVIS", make_icon_image(self.Image, self.ImageDraw), TITLE, menu)
            self.icon.run_detached()
            return True
        except Exception as e:
            log.warning("tray icon unavailable (%s); closing the window will quit", e)
            self.icon = None
            return False

    def _watch_show_signal(self):
        sig = self.data_dir / SHOW_SIGNAL
        while not self._stop_watch.wait(1.0):
            try:
                if sig.exists():
                    sig.unlink()
                    self.show()
            except OSError:
                pass

    # ------------------------------------------------------------ lifecycle
    def quit(self):
        if self.quitting:
            return
        self.quitting = True
        self._stop_watch.set()
        try:
            self.on_quit()
        except Exception as e:
            log.warning("on_quit failed: %s", e)
        try:
            if self.icon is not None:
                self.icon.stop()
        except Exception:
            pass
        try:
            if self.window is not None:
                self.window.destroy()
        except Exception:
            pass

    def run(self):
        """Blocks on the GUI loop (must be the main thread). Returns when the person quits."""
        try:
            (self.data_dir / SHOW_SIGNAL).unlink()
        except OSError:
            pass
        self._start_tray()
        wv = self.webview
        self.window = wv.create_window(TITLE, self.window_url, width=1280, height=820, min_size=(420, 560), background_color="#0a0d12",
                                       hidden=self.background and self.icon is not None, text_select=True)
        ev = self.window.events
        ev.loaded += self._on_loaded
        ev.closing += self._on_closing
        threading.Thread(target=self._watch_show_signal, name="jarvis-show-signal", daemon=True).start()
        store = self.data_dir / "webview"       # keeps theme/language/preferences between runs
        store.mkdir(parents=True, exist_ok=True)
        wv.start(private_mode=False, storage_path=str(store))
        self.quit()
