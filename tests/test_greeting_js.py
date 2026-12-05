"""Greeting + pronunciation logic of the dashboard, executed for real in Node (skipped if Node is not installed)."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

SRC = str(Path(__file__).resolve().parent.parent / "jarvis_core" / "static" / "app.js")   # path, not contents: Windows limits argv length
JS = r'''
const src = require("fs").readFileSync(process.argv[2], "utf8");
const grab = (n) => { const i = src.indexOf("function " + n); let d = 0; for (let k = src.indexOf("{", i); k < src.length; k++) { if (src[k] == "{") d++; if (src[k] == "}" && !--d) return src.slice(i, k + 1); } };
const store = JSON.parse(process.argv[3]); const PREF = { get: (k, d) => (k in store ? store[k] : d) };
const isArabic = (s) => /[؀-ۿ]/.test(s);
const RealDate = Date; let H = +process.argv[4];
globalThis.Date = class extends RealDate { getHours() { return H; } };
eval(grab("cleanForSpeech") + ";" + grab("greeting") + ";globalThis.c = cleanForSpeech; globalThis.g = greeting;");
console.log(JSON.stringify({ en: g("en"), ar: g("ar"), s1: c("J.A.R.V.I.S. is online"), s2: c("JARVIS ready"), s3: c("مرحبا J.A.R.V.I.S."), s4: c("Reminder #12: call Sam") }));
'''


def run(hour, prefs=None, tmp_path=None):
    import tempfile, os
    fd, script = tempfile.mkstemp(suffix=".js"); os.close(fd)
    with open(script, "w", encoding="utf-8") as f:
        f.write(JS)                      # script as a file: argv must stay ASCII-safe on non-UTF-8 locales
    out = subprocess.run(["node", script, SRC, json.dumps(prefs or {}), str(hour)], capture_output=True, text=True, encoding="utf-8", timeout=30)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


@pytest.mark.skipif(not shutil.which("node"), reason="node not installed")
def test_greeting_by_time_of_day_and_name():
    assert run(8)["en"] == "Good morning, Mr Mahmoud" and run(8)["ar"].startswith("صباح الخير سيد")
    assert run(13)["en"] == "Good afternoon, Mr Mahmoud"
    assert run(20)["en"] == "Good evening, Mr Mahmoud" and run(20)["ar"].startswith("مساء الخير")
    assert run(9, {"title": "Dr", "name_en": "Sam"})["en"] == "Good morning, Dr Sam"


@pytest.mark.skipif(not shutil.which("node"), reason="node not installed")
def test_name_is_spoken_as_a_word_not_spelled_out():
    r = run(10)
    assert r["s1"] == "Jarvis is online" and r["s2"] == "Jarvis ready" and r["s3"] == "مرحبا جارفس"
    assert "J.A.R" not in r["s1"] and "12" in r["s4"]
