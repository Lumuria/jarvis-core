"""0.20.0 UI shell: static checks of the design system + real Node execution of the palette's fuzzy matcher."""
import json
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

import pytest

ST = Path(__file__).resolve().parent.parent / "jarvis_core" / "static"
JS = (ST / "app.js").read_text(encoding="utf-8")
CSS = (ST / "style.css").read_text(encoding="utf-8")
HTML = (ST / "index.html").read_text(encoding="utf-8")


def test_html_has_shell_landmarks_and_no_inline_code():
    for i in ("pagehead", "crumbs", "pageTitle", "body", "subnav", "view", "toasts", "nav"):
        assert f'id="{i}"' in HTML, i
    assert 'aria-label="Breadcrumb"' in HTML and 'class="skip' in HTML
    assert "<script>" not in HTML and " style=" not in HTML and " onclick=" not in HTML   # strict CSP: no inline script/style/handlers


def test_every_nav_group_tab_exists_and_is_listed_once():
    tabs = re.search(r"const TABS = \[(.*?)\];", JS).group(1)
    tabs = re.findall(r'"([A-Za-z]+)"', tabs)
    groups = re.search(r"const GROUPS = (\[\[.*?\]\]);", JS, re.S).group(1)
    grouped = re.findall(r'"([A-Z][A-Za-z]+)"', groups)
    in_groups = [g for g in grouped if g in tabs]
    assert sorted(in_groups) == sorted(tabs) and len(set(in_groups)) == len(in_groups)


def test_palette_and_shortcuts_are_wired():
    for needle in ("function openPalette", "function openKeys", "function initShell", 'role: "combobox"', 'role: "listbox"', "showModal()",
                   'e.key.toLowerCase() === "k"', 'e.key === "?"', "const GOKEYS"):
        assert needle in JS, needle
    keys = re.search(r"const GOKEYS = \{(.*?)\};", JS).group(1)
    letters = re.findall(r'(\w): "', keys)
    assert len(letters) == len(set(letters)) == 8     # one unique letter per top-level page


def test_palette_never_executes_anything_but_navigation_and_known_buttons():
    seg = JS[JS.index("function paletteItems"):JS.index("let palState")]
    assert "api(" not in seg                           # items only navigate or click existing UI controls (STOP uses the real button)
    assert '$(".js-halt")' in seg


def test_design_tokens_states_and_motion_rules_exist():
    for tok in ("--accent:", "--s1:", "--r-lg:", "--ease:", ".skel{", "p.muted.empty", ".errbox", "dialog::backdrop", ".shell.collapsed .side"):
        assert tok in CSS, tok
    assert "prefers-reduced-motion:reduce" in CSS
    assert "html[data-theme=light]" in CSS
    assert "linear-gradient(135deg" not in CSS          # no gradient buttons any more
    assert re.search(r"\.grid>\*[^{]*\{min-width:0", CSS)  # prevents grid children from widening the page on phones


def test_logical_properties_used_for_direction_sensitive_layout():
    assert not re.search(r"(margin|padding)-(left|right)\s*:", CSS)
    assert not re.search(r"(?<![\w-])(left|right)\s*:\s*[\d-]", CSS)


@pytest.mark.skipif(not shutil.which("node"), reason="node not installed")
def test_fuzzy_matcher_ranks_prefix_over_substring_over_subsequence():
    js = r'''
const src = require("fs").readFileSync(process.argv[2], "utf8");
const i = src.indexOf("function fuzzy("); let d = 0, j = src.indexOf("{", i), k = j;
for (; k < src.length; k++) { if (src[k] === "{") d++; if (src[k] === "}" && --d === 0) break; }
eval(src.slice(i, k + 1) + ";globalThis.fz = fuzzy;");
console.log(JSON.stringify([fz("set", "Settings"), fz("ing", "Settings"), fz("prov", "Settings › AI providers"), fz("stg", "Settings"), fz("zzz", "Settings"), fz("", "x"), fz("p", "Projects")]));
'''
    fd, f = tempfile.mkstemp(suffix=".js"); os.close(fd)
    Path(f).write_text(js, encoding="utf-8")
    out = subprocess.run(["node", f, str(ST / "app.js")], capture_output=True, text=True, encoding="utf-8", timeout=30)
    os.unlink(f)
    assert out.returncode == 0, out.stderr
    prefix, sub, word, subseq, miss, empty, single = json.loads(out.stdout)
    assert prefix == 1 and word == 2 and sub == 3 and subseq == 4 and miss == -1 and empty == 0 and single == 1
