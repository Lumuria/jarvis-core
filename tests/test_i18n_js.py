"""Slice 14 - Arabic coverage of the dashboard (static analysis + real Node execution of tx())."""
import json
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parent.parent / "jarvis_core" / "static" / "app.js"
TEXT = SRC.read_text(encoding="utf-8")


def i18n_keys():
    i = TEXT.index("const I18N"); j = TEXT.index("\n};", i)
    return set(re.findall(r'"((?:[^"\\]|\\.)*)"\s*:', TEXT[i:j]))


# literal UI text intentionally NOT translated (examples, technical names, brands, numbers)
ALLOWED = {"Enter", "Esc", "Space", "C:\\\\Users\\\\you\\\\Desktop", "Client ID", "Client secret", "Get-Process | Sort-Object CPU -Descending | Select-Object -First 5", "+963912345678", "109876543210", "192.168.1.10  /  https://example.com", "en-US", "http://localhost:5678/webhook/jarvis", "Mahmoud", "Mrs", "HTTP(S)",
           "Microsoft Edge", "n8n ", "POST → ", "Webhook → ", " code block. ", " link ", " memories stored", "اسمك بالعربي", "WhatsApp Business (Meta Cloud API) ",
           "C:\\\\Program Files\\\\...\\\\app.exe", "D:\\\\JarvisBackups  or  \\\\\\\\nas\\\\share\\\\jarvis", "action prefix, e.g. tool.",
           "JARVIS uses the voices installed on your PC. For the most realistic free voices, open JARVIS in ",
           ': it offers \\"Online (Natural)\\" neural voices (English and Arabic) at no cost. Chrome offers Google voices. Premium AI voices need a paid speech service.',
           'Spoken when the Talk screen opens: \\"Good morning / afternoon / evening, <title> <name>\\".',
           'You can also say it in Talk: \\"remind me in 10 minutes to stretch\\" / \\"ذكرني بعد 10 دقائق ب...\\".'}


def test_every_direct_ui_string_has_an_arabic_translation():
    i = TEXT.index("const I18N"); j = TEXT.index("\n};", i)
    keys = i18n_keys(); body = TEXT[:i] + TEXT[j:]
    missing = set()
    for m in re.finditer(r'(?:h\("[a-z0-9]+"(?:,\s*\{[^{}]*\})?,\s*|,\s*)"((?:[^"\\\n]|\\.){3,})"(?=\s*[,)])', body):
        t = m.group(1)
        if re.search(r"[A-Za-z]", t) and t not in keys and t not in ALLOWED and not re.fullmatch(r"[a-z0-9_./:-]+", t) and not t.startswith(("/", "http", "b-", "pill", "panel", "row", "grow")):
            missing.add(t)
    for m in re.finditer(r'(?:placeholder|title|aria-label):\s*"([^"]{3,})"', body):
        if m.group(1) not in keys and m.group(1) not in ALLOWED:
            missing.add(m.group(1))
    missing = {t for t in missing if len(t) < 200 and not re.search(r"[;{}]", t)}
    assert not missing, sorted(missing)[:40]


@pytest.mark.skipif(not shutil.which("node"), reason="node not installed")
def test_tx_translates_exact_and_padded_text_only_in_arabic():
    js = r'''
const src = require("fs").readFileSync(process.argv[2], "utf8");
function grab(name) { const i = src.indexOf("function " + name + "("); let d = 0, j = src.indexOf("{", i);
  for (let k = j; k < src.length; k++) { if (src[k] === "{") d++; if (src[k] === "}" && --d === 0) return src.slice(i, k + 1); } }
const a = src.indexOf("const I18N"), b = src.indexOf("\n};", a) + 3;
let LANG = "ar"; eval(src.slice(a, b) + ";" + grab("tx") + ";globalThis.run = (l, t) => { LANG = l; return tx(t); };");
console.log(JSON.stringify([run("ar", "Backups"), run("ar", "Month spend: "), run("ar", "  Reminders "), run("ar", "Some user text"), run("en", "Backups")]));
'''
    fd, f = tempfile.mkstemp(suffix=".js"); os.close(fd)
    Path(f).write_text(js, encoding="utf-8")
    out = subprocess.run(["node", f, str(SRC)], capture_output=True, text=True, encoding="utf-8", timeout=30)
    os.unlink(f)
    assert out.returncode == 0, out.stderr
    r = json.loads(out.stdout)
    assert r[0] == "النسخ الاحتياطي" and r[1] == "إنفاق الشهر: " and r[2] == "  تذكيرات " and r[3] == "Some user text" and r[4] == "Backups"


def test_nav_tab_names_are_translated():
    keys = i18n_keys()
    for tab in ["Talk", "Reminders", "Memory", "Agents", "Projects", "Approvals", "System", "Settings"]:
        assert tab in keys or re.search(r"\b" + tab + r":", TEXT), tab
