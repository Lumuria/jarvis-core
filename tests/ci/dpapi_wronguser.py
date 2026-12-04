"""REAL cross-user DPAPI check, run as a separate CI step on windows-latest (not by pytest).
1. Encrypt a secret as the runner user with the real SecretStore.
2. Control: the SAME user must decrypt it.
3. Create a second local Windows user and try to decrypt the same file as THAT user: it must fail.
Exit 0 only if control==OK and other==DECRYPT_FAILED. If the other-user process cannot even run, the result is INCONCLUSIVE (exit 2),
never reported as a pass."""
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(r"C:\jv_dpapi")
CODE = ROOT / "code"
SECRET = "gsk_CIwrongUserCheck1234567890ABCDEF"
USER, PW = "jvother", "Jv-Other#2026-xK9"


def sh(cmd, **kw):
    return subprocess.run(cmd, capture_output=True, text=True, **kw)


def main():
    shutil.rmtree(ROOT, ignore_errors=True)
    (ROOT / "data").mkdir(parents=True); CODE.mkdir()
    src = Path(__file__).resolve().parents[2] / "jarvis_core" / "secrets_store.py"
    shutil.copy(src, CODE / "secrets_store.py")
    (CODE / "try_decrypt.py").write_text(
        "import sys, os\nsys.path.insert(0, os.path.dirname(__file__))\nfrom secrets_store import SecretStore\n"
        "who = sys.argv[1]\ntry:\n    v, st = SecretStore(r'C:\\jv_dpapi\\data').get('groq')\n    out = 'OK' if v == %r else 'DECRYPT_FAILED:' + st\n"
        "except Exception as e:\n    out = 'DECRYPT_FAILED:exception:' + type(e).__name__\n"
        "open(r'C:\\jv_dpapi\\result_' + who + '.txt', 'w').write(out)\n" % SECRET, encoding="utf-8")
    sys.path.insert(0, str(CODE))
    from secrets_store import SecretStore
    st = SecretStore(ROOT / "data"); st.set("groq", SECRET)
    assert st.info()["backend"] == "dpapi", "not running on Windows DPAPI"
    sh(["icacls", str(ROOT), "/grant", "Users:(OI)(CI)M", "/T"])

    sh([sys.executable, str(CODE / "try_decrypt.py"), "same"])
    control = (ROOT / "result_same.txt").read_text() if (ROOT / "result_same.txt").exists() else "NO_RESULT"
    print("control (same user):", control)

    sh(["net", "user", USER, "/delete"])
    r = sh(["net", "user", USER, PW, "/add", "/y"])
    print("net user add rc", r.returncode, (r.stdout + r.stderr).strip()[:300])
    if r.returncode != 0:     # fall back to PowerShell with a clean module path (the runner's PSModulePath breaks Windows PowerShell 5)
        env = {k: v for k, v in os.environ.items() if k.upper() != "PSMODULEPATH"}
        r = sh(["powershell", "-NoProfile", "-Command",
                "Import-Module Microsoft.PowerShell.LocalAccounts; New-LocalUser -Name '%s' -Password (ConvertTo-SecureString '%s' -AsPlainText -Force) -PasswordNeverExpires | Out-String" % (USER, PW)], env=env)
        print("New-LocalUser rc", r.returncode, (r.stdout + r.stderr).strip()[:400])
    r = sh(["net", "user", USER]); print("user exists check rc", r.returncode, r.stdout.splitlines()[0] if r.stdout else r.stderr[:100])
    r = sh(["net", "localgroup", "Administrators", USER, "/add"])   # lets the task start; it is still a DIFFERENT user with its own DPAPI keys
    print("add to admins rc", r.returncode, (r.stdout + r.stderr).strip()[:150])
    qualified = os.environ.get("COMPUTERNAME", ".") + "\\" + USER
    try:
        tr = '"%s" "%s" other' % (sys.executable, CODE / "try_decrypt.py")
        r = sh(["schtasks", "/Create", "/TN", "jvdpapi", "/TR", tr, "/SC", "ONCE", "/ST", "23:59", "/RU", qualified, "/RP", PW, "/RL", "HIGHEST", "/F"])
        print("schtasks create rc", r.returncode, (r.stdout + r.stderr)[:200])
        r = sh(["schtasks", "/Run", "/TN", "jvdpapi"])
        print("schtasks run rc", r.returncode, (r.stdout + r.stderr)[:200])
        import time
        for _ in range(60):                                         # up to ~120 s
            if (ROOT / "result_other.txt").exists():
                break
            time.sleep(2)
    finally:
        sh(["schtasks", "/Delete", "/TN", "jvdpapi", "/F"])
        sh(["net", "user", USER, "/delete"])
    other = (ROOT / "result_other.txt").read_text() if (ROOT / "result_other.txt").exists() else "NO_RESULT"
    print("other user:", other)
    if control != "OK":
        print("INCONCLUSIVE: control failed"); return 2
    if other == "NO_RESULT":
        print("INCONCLUSIVE: the second user's process did not run, so cross-user protection is NOT verified"); return 2
    if other.startswith("DECRYPT_FAILED"):
        print("PASS: another Windows user cannot decrypt the credential"); return 0
    print("FAIL: another user could read the credential!"); return 1


if __name__ == "__main__":
    sys.exit(main())
