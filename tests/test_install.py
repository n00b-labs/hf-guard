"""install.py on a variable and a git config of its own."""

import os, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from samples import *
import subprocess

if os.name != "nt":
    print("skipped: Windows only")
    sys.exit()
import winreg, install as i

i.VARIABLE = "HFGUARD_TEST_VAR"
os.environ["GIT_CONFIG_GLOBAL"] = os.path.join(tempfile.mkdtemp(), "gitconfig")
open(os.environ["GIT_CONFIG_GLOBAL"], "w").close()
K = winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment", 0, winreg.KEY_READ | winreg.KEY_WRITE)


def v():
    try:
        return winreg.QueryValueEx(K, i.VARIABLE)[0]
    except FileNotFoundError:
        return None


def g():
    return subprocess.run(
        ["git", "config", "--global", "--get-regexp", "hook"], capture_output=True, text=True
    ).stdout.strip()


def run(*a):
    sys.argv = ["install.py", *a]
    i.main()


S = i.SITE
try:
    run()
    assert v() == S and GUARD.replace("\\", "/") + "/pre-push.sh" in g()
    run()
    assert v() == S
    run("--uninstall")
    assert v() is None and g() == ""
    winreg.SetValueEx(K, i.VARIABLE, 0, winreg.REG_SZ, r"X:\old\hf-guard\site;X:\mine")
    run()
    assert v() == S + r";X:\mine", v()
    run("--uninstall")
    assert v() == r"X:\mine"
    run("--uninstall")
    assert v() == r"X:\mine"
    winreg.DeleteValue(K, i.VARIABLE)
    check("variable and git config", True)
    lists = [os.path.join(os.environ["HF_GUARD_HOME"], n) for n in ("allow.txt", "deny.txt")]
    for x in lists:
        with open(x, "w") as f:
            f.write("mine")
    run()
    run("--uninstall")
    check("your lists survive", [open(x).read() for x in lists] == ["mine", "mine"])
    finish()
finally:
    if v() is not None:
        winreg.DeleteValue(K, i.VARIABLE)
