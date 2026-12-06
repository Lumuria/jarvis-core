"""Slice 13 - bilingual voice helpers (pure functions from app.js, executed with real Node).
NOT verifiable here: actual browser speech recognition/synthesis, Arabic Windows voices, microphone behaviour."""
import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

import pytest

SRC = str(Path(__file__).resolve().parent.parent / "jarvis_core" / "static" / "app.js")
JS = r'''
const src = require("fs").readFileSync(process.argv[2], "utf8");
function grab(name) { const i = src.indexOf("function " + name + "("); let d = 0, j = src.indexOf("{", i);
  for (let k = j; k < src.length; k++) { if (src[k] === "{") d++; if (src[k] === "}" && --d === 0) return src.slice(i, k + 1); } }
eval(grab("scriptRuns") + ";" + grab("otherMicLang") + ";" + grab("lowConfidence") + ";" + grab("bestAlternative") + ";" + grab("voiceCommand") + ";globalThis.f = {scriptRuns, otherMicLang, lowConfidence, bestAlternative, voiceCommand};");
const [fn, ...args] = JSON.parse(process.argv[3]);
console.log(JSON.stringify(f[fn](...args)));
'''


def call(*a):
    fd, script = tempfile.mkstemp(suffix=".js"); os.close(fd)
    with open(script, "w", encoding="utf-8") as fh:
        fh.write(JS)
    out = subprocess.run(["node", script, SRC, json.dumps(list(a))], capture_output=True, text=True, encoding="utf-8", timeout=30)
    os.unlink(script)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


pytestmark = pytest.mark.skipif(not shutil.which("node"), reason="node not installed")


def test_mixed_text_is_split_into_language_runs():
    r = call("scriptRuns", "Your meeting is at 5 PM مع أحمد في المكتب tomorrow")
    assert [l for l, _ in r] == ["en", "ar", "en"]
    assert r[0][1].startswith("Your meeting") and "أحمد" in r[1][1] and r[2][1] == "tomorrow"


def test_pure_arabic_pure_english_and_digits():
    assert call("scriptRuns", "مرحبا بك") == [["ar", "مرحبا بك"]]
    assert call("scriptRuns", "Hello there") == [["en", "Hello there"]]
    assert call("scriptRuns", "12345") == [["en", "12345"]]
    assert call("scriptRuns", "") == []
    assert [l for l, _ in call("scriptRuns", "الساعة 5 مساءً")] == ["ar"]      # digits stay with the surrounding run


def test_mic_language_toggle_is_explicit():
    assert call("otherMicLang", "en-US") == "ar-SY" and call("otherMicLang", "en-GB") == "ar-SY"
    assert call("otherMicLang", "ar-SY") == "en-US" and call("otherMicLang", "ar-SA") == "en-US"


def test_low_confidence_or_empty_results_are_not_sent_to_the_ai():
    assert call("lowConfidence", "", 0.9) is True
    assert call("lowConfidence", "   ", 0.9) is True
    assert call("lowConfidence", "what time is it", 0.2) is True
    assert call("lowConfidence", "what time is it", 0.93) is False
    assert call("lowConfidence", "what time is it", 0) is False            # browsers that report no confidence are trusted


def test_best_recognizer_alternative_is_chosen():
    alts = [{"transcript": "weather in dama", "confidence": 0.4}, {"transcript": "weather in Damascus", "confidence": 0.8}, {"transcript": "x", "confidence": 0.1}]
    assert call("bestAlternative", alts) == {"text": "weather in Damascus", "confidence": 0.8}
    assert call("bestAlternative", []) == {"text": "", "confidence": 0}


@pytest.mark.parametrize("said", ["stop", "Stop.", "Jarvis, stop", "hey jarvis stop!", "اسكت", "جارفس وقف", "يا جارفس كفى", "be quiet", "bye"])
def test_stop_commands_are_local(said):
    assert call("voiceCommand", said)["cmd"] == "stop"


@pytest.mark.parametrize("said", ["stop the backup job", "what is the stop loss", "وقف الخدمة الفلانية", "remind me to stop by the bank"])
def test_stop_inside_a_real_request_is_not_a_command(said):
    assert call("voiceCommand", said)["cmd"] is None


def test_jarvis_prefix_is_stripped_but_it_is_not_a_wake_word():
    assert call("voiceCommand", "Jarvis, what time is it") == {"cmd": None, "text": "what time is it"}
    assert call("voiceCommand", "جارفس كم الساعة") == {"cmd": None, "text": "كم الساعة"}
    assert call("voiceCommand", "what time is it")["text"] == "what time is it"
