"""Windows app mode (native window + tray): the logic is tested with fake GUI libraries on every OS.
NOT covered here (needs a real Windows desktop): that WebView2 actually draws the window and the tray icon appears."""
import json
import time

import pytest

from jarvis_core import window as W
from jarvis_core.instance import AlreadyRunning, InstanceLock

PIL = pytest.importorskip("PIL")
from PIL import Image, ImageDraw  # noqa: E402


class Ev:
    def __init__(self):
        self.fns = []

    def __iadd__(self, f):
        self.fns.append(f)
        return self

    def fire(self, *a):
        return [f(*a) for f in self.fns]


class FakeWindow:
    def __init__(self, hidden=False):
        self.events = type("E", (), {"loaded": Ev(), "closing": Ev()})()
        self.calls, self.js, self.hidden = [], [], hidden

    def evaluate_js(self, code):
        self.js.append(code)

    def show(self): self.calls.append("show"); self.hidden = False
    def restore(self): self.calls.append("restore")
    def hide(self): self.calls.append("hide"); self.hidden = True
    def destroy(self): self.calls.append("destroy")


class FakeWebview:
    def __init__(self, script=None):
        self.win, self.script, self.started_with = None, script, None

    def create_window(self, title, url, **kw):
        self.win = FakeWindow(kw.get("hidden", False)); self.kw = kw; self.title, self.url = title, url
        return self.win

    def start(self, **kw):
        self.started_with = kw
        if self.script:
            self.script(self.win)


class FakeIcon:
    instances = []

    def __init__(self, name, image, title, menu):
        self.name, self.image, self.title, self.menu = name, image, title, menu
        self.notes, self.stopped, self.detached = [], False, False
        FakeIcon.instances.append(self)

    def run_detached(self): self.detached = True
    def stop(self): self.stopped = True
    def notify(self, msg, title=None): self.notes.append(msg)


class FakeItem:
    def __init__(self, text, action, default=False): self.text, self.action, self.default = text, action, default


class FakeMenu:
    SEPARATOR = object()
    def __init__(self, *items): self.items = [i for i in items if isinstance(i, FakeItem)]


class FakePystray:
    Icon, MenuItem, Menu = FakeIcon, FakeItem, FakeMenu


def shell(tmp_path, wv=None, background=False, token="tok'en\"</script>", pystray=FakePystray):
    quit_calls = []
    sh = W.DesktopShell("http://127.0.0.1:8787", token, tmp_path, background=background, on_quit=lambda: quit_calls.append(1),
                        gui=(wv or FakeWebview(), pystray, Image, ImageDraw))
    return sh, quit_calls


def test_icon_image_is_drawn_without_files():
    img = W.make_icon_image(Image, ImageDraw, 64)
    assert img.size == (64, 64) and img.getpixel((32, 32))[3] == 255 and img.getpixel((0, 0))[3] == 0


def test_window_opens_dashboard_url_keeps_preferences_and_signs_in_once(tmp_path):
    wv = FakeWebview(script=lambda w: (w.events.loaded.fire(), w.events.loaded.fire()))
    sh, _ = shell(tmp_path, wv)
    sh.run()
    assert wv.url == "http://127.0.0.1:8787/#jt=tok%27en%22%3C%2Fscript%3E" and wv.title == "J.A.R.V.I.S."
    assert wv.started_with["private_mode"] is False and wv.started_with["storage_path"].endswith("webview")
    assert len(wv.win.js) == 1                                   # token injected once, not on every reload
    code = wv.win.js[0]
    assert code.startswith("sessionStorage.setItem('jt', ") and json.dumps("tok'en\"</script>") in code   # safely JSON-escaped
    assert "http" not in code and (tmp_path / "jarvis.log").exists() is False   # token only goes to the window, never to a file


def test_closing_hides_to_tray_and_notifies_once(tmp_path):
    seen = []
    wv = FakeWebview(script=lambda w: seen.extend([w.events.closing.fire()[0], w.events.closing.fire()[0]]))
    FakeIcon.instances.clear()
    sh, quits = shell(tmp_path, wv)
    sh.run()
    assert seen == [False, False]                                # close cancelled both times
    assert wv.win.calls.count("hide") == 2
    assert len(FakeIcon.instances[0].notes) == 1                 # the "still running" hint is shown once only
    assert quits == [1] and sh.quitting                          # run() ending == quit: the server is told to stop


def test_quit_stops_server_tray_and_allows_close(tmp_path):
    wv = FakeWebview()
    FakeIcon.instances.clear()
    sh, quits = shell(tmp_path, wv)
    sh._start_tray(); sh.window = wv.create_window("t", "u")
    sh.quit(); sh.quit()                                         # idempotent
    assert quits == [1] and FakeIcon.instances[0].stopped and "destroy" in wv.win.calls
    assert sh._on_closing() is True


def test_without_tray_closing_the_window_quits(tmp_path):
    class Boom(FakePystray):
        class Icon:
            def __init__(self, *a): raise RuntimeError("no tray")
    wv = FakeWebview(script=lambda w: setattr(wv, "closed", w.events.closing.fire()[0]))
    sh, quits = shell(tmp_path, wv, pystray=Boom)
    sh.run()
    assert sh.icon is None and wv.closed is True                 # never an invisible JARVIS with no way to reach it
    assert wv.kw["hidden"] is False


def test_background_start_hides_window_when_tray_exists(tmp_path):
    wv = FakeWebview()
    sh, _ = shell(tmp_path, wv, background=True)
    sh.run()
    assert wv.kw["hidden"] is True


def test_token_goes_in_url_fragment_only_and_is_quoted(tmp_path):
    sh, _ = shell(tmp_path, token='a b/c+d')
    assert sh.window_url == 'http://127.0.0.1:8787/#jt=a%20b%2Fc%2Bd' and sh.url == 'http://127.0.0.1:8787'
    assert shell(tmp_path, token='')[0].window_url == 'http://127.0.0.1:8787'


def test_tray_menu_has_open_browser_and_quit(tmp_path):
    FakeIcon.instances.clear()
    sh, _ = shell(tmp_path)
    sh._start_tray()
    items = {i.text: i for i in FakeIcon.instances[0].menu.items}
    assert set(items) == {"Open J.A.R.V.I.S.", "Open in browser", "Copy admin token", "Open data folder", "Quit"} and items["Open J.A.R.V.I.S."].default


def test_second_launch_signal_shows_window(tmp_path):
    wv = FakeWebview()
    sh, _ = shell(tmp_path, wv)
    sh.window = wv.create_window("t", "u")
    import threading
    threading.Thread(target=sh._watch_show_signal, daemon=True).start()
    W.request_show(tmp_path)
    for _ in range(40):
        if "show" in wv.win.calls:
            break
        time.sleep(0.1)
    sh._stop_watch.set()
    assert "show" in wv.win.calls and not (tmp_path / W.SHOW_SIGNAL).exists()   # consumed, so it fires once


def test_instance_lock_records_ui_mode_for_the_second_launch(tmp_path):
    a = InstanceLock(tmp_path); a.acquire("http://x", ui="window")
    try:
        with pytest.raises(AlreadyRunning) as e:
            InstanceLock(tmp_path).acquire("http://x", ui="window")
        assert e.value.info["ui"] == "window"
    finally:
        a.release()


def test_ui_mode_is_browser_in_development_and_when_forced(monkeypatch):
    from jarvis_core import __main__ as m
    monkeypatch.delenv("JARVIS_UI", raising=False)
    assert m._ui_mode() == ("browser", None)                     # plain `python run_jarvis.py` keeps the old behaviour
    monkeypatch.setenv("JARVIS_UI", "window")
    monkeypatch.setattr(m.winmod, "load_gui", lambda: (_ for _ in ()).throw(ImportError("no gui")))
    assert m._ui_mode() == ("browser", None)                     # GUI libraries missing -> falls back instead of crashing
    monkeypatch.setattr(m.winmod, "load_gui", lambda: ("wv", "ps", "I", "D"))
    assert m._ui_mode()[0] == "window"
    monkeypatch.setattr(m.sys, "argv", ["x", "--browser"])
    assert m._ui_mode() == ("browser", None)
