import os
import subprocess
import sys

import pytest

from jarvis_core.scheduler import AUMID, WindowsToast, parse_toast_output


# ---- logic of interpreting Windows' answer (any OS)
def test_enabled_setting_is_success():
    ok, d = parse_toast_output(0, "setting=Enabled;history=1\r\n", "")
    assert ok and "history=1" in d


@pytest.mark.parametrize("setting", ["DisabledForUser", "DisabledByGroupPolicy", "DisabledForApplication", "DisabledByManifest"])
def test_disabled_notifications_are_reported_not_hidden(setting):
    ok, d = parse_toast_output(0, f"setting={setting};history=n/a", "")
    assert ok is False and setting in d and "Focus Assist" in d


def test_unknown_state_is_not_claimed_as_displayed():
    ok, d = parse_toast_output(0, "setting=unknown;history=n/a", "")
    assert ok is False and "cannot confirm" in d


def test_powershell_failure_is_reported():
    ok, d = parse_toast_output(1, "", "Show : Exception calling Show")
    assert ok is False and "failed" in d


def test_garbage_output_is_not_success():
    assert parse_toast_output(0, "", "")[0] is False


def test_not_windows_never_claims_success():
    if os.name == "nt":
        pytest.skip("Windows")
    t = WindowsToast(); assert t.available() is False and t.notify("a", "b") == (False, "not Windows")


def test_text_goes_through_environment_not_script_text():
    seen = {}
    class R: returncode, stdout, stderr = 0, "setting=Enabled;history=0", ""
    def runner(cmd, **kw):
        seen["cmd"], seen["env"] = cmd, kw["env"]; return R()
    t = WindowsToast(runner=runner); t.registered = True
    t.available = lambda: True
    evil = "'; Remove-Item C:\\ -Recurse #"
    assert t.notify(evil, evil)[0]
    assert evil not in " ".join(seen["cmd"]) and seen["env"]["JV_TITLE"] == evil and seen["env"]["JV_AUMID"] == AUMID


# ---- REAL Windows (CI windows-latest only)
@pytest.mark.skipif(os.name != "nt", reason="uses the real Windows registry and notification API")
def test_real_aumid_registration_in_registry():
    import winreg
    t = WindowsToast(); assert t.register_app_id() is True
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, rf"Software\Classes\AppUserModelId\{AUMID}") as k:
        assert winreg.QueryValueEx(k, "DisplayName")[0] == "J.A.R.V.I.S."
        assert winreg.QueryValueEx(k, "ShowInSettings")[0] == 1


@pytest.mark.skipif(os.name != "nt", reason="uses the real Windows notification API")
def test_real_toast_call_executes_and_reports_honestly(capsys):
    """Proves the WinRT toast call runs on a real Windows machine and that Windows' answer is parsed.
    It can NOT prove a human saw a pop-up (the CI runner has no interactive desktop); the printed detail shows what Windows said."""
    ok, detail = WindowsToast().notify("J.A.R.V.I.S. CI", "toast API test")
    with capsys.disabled():
        print(f"\nREAL TOAST RESULT ok={ok} detail={detail}")
    assert "PowerShell/toast API failed" not in detail, detail          # the API call itself must not error
    if ok:                                                              # Windows says Enabled AND the toast is stored in the Action Center history
        import re
        assert int(re.search(r"history=(\d+)", detail).group(1)) >= 1, detail
