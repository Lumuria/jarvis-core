"""Slice 20 - visual desktop understanding. Pure helpers + policy run everywhere; real window/OCR tests run on Windows only
(OCR test is skipped, not passed, when Windows has no OCR language installed)."""
import json
import subprocess
import sys
import time

import pytest

from jarvis_core import desktop as dk
from jarvis_core import vision as v
from jarvis_core.api import create_app

WIN = sys.platform == "win32"


def test_limiter_blocks_rapid_and_excess_captures():
    t = [1000.0]
    lim = v.CaptureLimiter(2.0, 3, clock=lambda: t[0])
    lim.check(); lim.record()
    with pytest.raises(v.VisionError, match="never captures continuously"):
        lim.check()
    for _ in range(2):
        t[0] += 3; lim.check(); lim.record()
    t[0] += 3
    with pytest.raises(v.VisionError, match="limit reached"):
        lim.check()
    t[0] += 3600
    lim.check()


def test_describe_elements_groups_masks_passwords():
    els = [{"name": "Save", "type": "Button", "enabled": True}, {"name": "Cancel", "type": "Button", "enabled": False}, {"name": "secret123", "type": "Edit", "password": True},
           {"name": "Name", "type": "Edit"}, {"name": "", "id": "", "type": "Pane"}]
    d = v.describe_elements(els)
    assert "Button (2): Save, Cancel (disabled)" in d and "(password field)" in d and "secret123" not in d and "Pane" not in d
    assert v.describe_elements([]) == "no labelled controls found"


def test_find_words_single_multi_and_none():
    lines = [{"text": "Hello world 12345", "words": [{"t": "Hello", "x": 10, "y": 5, "w": 40, "h": 10}, {"t": "world", "x": 55, "y": 5, "w": 40, "h": 10}, {"t": "12345.", "x": 100, "y": 5, "w": 50, "h": 10}]}]
    assert v.find_words(lines, "12345")[0]["center"] == [125, 10]
    m = v.find_words(lines, "hello WORLD")[0]
    assert (m["x"], m["w"]) == (10, 85)
    assert v.find_words(lines, "absent") == [] and v.find_words(lines, "  ") == []


def test_tesseract_tsv_parse():
    tsv = "level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext\n" \
          "5\t1\t1\t1\t1\t1\t10\t20\t30\t12\t96\tHi\n5\t1\t1\t1\t1\t2\t45\t20\t30\t12\t96\tthere\n4\t1\t1\t1\t1\t0\t0\t0\t0\t0\t-1\t\n"
    l = v.parse_tesseract_tsv(tsv)
    assert l[0]["text"] == "Hi there" and l[0]["words"][1]["x"] == 45


@pytest.fixture
def app(settings):
    return create_app(settings, [])


def test_off_by_default_and_status_is_honest(app):
    st = json.loads(app.executor.execute("vision_status", {})["result"])
    assert st["continuous_capture"] is False and "does not interpret pictures" in st["image_understanding"]
    r = app.executor.execute("vision_capture", {"window": "Notepad"})
    assert r["status"] == "pending_approval" and r["level"] == 2
    out = app.executor.approve(r["approval_id"])
    assert out["status"] == "error"                          # computer control off (or not Windows): approval alone never captures anything


def test_sensitive_windows_refused_without_approval(app):
    if WIN:
        pytest.skip("on Windows the window must exist to be classified")
    # off-Windows the title cannot be resolved, so the classifier falls back to the text the user passed
    r = app.executor.execute("vision_ocr", {"window": "Sign in to your bank"})
    assert r["status"] == "error" and "refused by policy" in r["error"] and not app.executor.list_approvals("pending")
    assert app.executor.execute("vision_describe", {"window": "KeePass"})["status"] == "error"


def test_png_size_reader(tmp_path):
    import struct, zlib
    def chunk(t, d): return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d))
    f = tmp_path / "a.png"
    f.write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 123, 45, 8, 2, 0, 0, 0)) + chunk(b"IEND", b""))
    assert v.png_size(f) == (123, 45)
    f.write_bytes(b"nope" * 10)
    with pytest.raises(v.VisionError):
        v.png_size(f)


class _On:
    def _gate(self): pass


class _Reg:
    def register(self, t): pass


class _Aud:
    def log(self, *a, **k): pass


@pytest.fixture
def notepad():
    if not WIN:
        pytest.skip("real window vision needs Windows")
    p = subprocess.Popen(["notepad.exe"])
    try:
        for _ in range(40):
            if any("Notepad" in w["title"] for w in dk.list_windows()):
                break
            time.sleep(0.25)
        w = dk.resolve("Notepad")
        assert dk.focus(w["hwnd"])
        dk.type_text("JARVIS vision test 12345"); time.sleep(0.8)
        yield w
    finally:
        p.kill()


@pytest.mark.skipif(not WIN, reason="real window vision needs Windows")
def test_real_describe_capture_verify(notepad, tmp_path):
    vis = v.Vision(_On(), _Reg(), _Aud(), tmp_path, limiter=v.CaptureLimiter(0, 100))
    d = vis._describe({"window": "Notepad"})
    assert d["untrusted_external_content"] and d["count"] > 0 and d["app"] == "notepad.exe", d
    c = vis._capture({"window": "Notepad"})
    assert c["verified"] and c["bytes"] > 1000, c
    assert vis._verify({"window": "Notepad", "expect": "vision test 12345"})["verified"]
    assert not vis._verify({"window": "Notepad", "expect": "definitely absent text"})["verified"]
    t0 = vis.limiter.stamps[-1]
    vis.limiter.min_interval = 60
    with pytest.raises(v.VisionError, match="never captures continuously"):
        vis._capture({"window": "Notepad"})


@pytest.mark.skipif(not WIN, reason="real window vision needs Windows")
def test_real_ocr_finds_text_or_skips_when_no_language(notepad, tmp_path):
    vis = v.Vision(_On(), _Reg(), _Aud(), tmp_path, limiter=v.CaptureLimiter(0, 100))
    prov = vis.ocr_providers()
    if not (prov["windows_ocr"]["available"] or prov["tesseract"]["available"]):
        pytest.skip("no OCR provider on this machine: " + prov["windows_ocr"]["detail"])
    o = vis._ocr({"window": "Notepad"})
    assert "12345" in o["text"].replace(" ", ""), o
    f = vis._find({"window": "Notepad", "text": "12345"})
    assert f["found"] and f["matches"][0]["click_x"] > 0
    assert not list((tmp_path / "screenshots").glob(".ocr_*"))              # temporary image removed
