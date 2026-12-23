"""hf-guard doctor: an install of its own is broken in every way, and each time it must say so. Needs huggingface_hub."""

import os, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from samples import *
import shutil

if os.name != "nt":
    print("skipped: Windows only")
    sys.exit()
import winreg

NAME = "HF_GUARD_TEST_DOCTOR"
T = tempfile.mkdtemp()
HOME, CONFIG = os.path.join(T, "a home \u0438's", ".hf-guard"), os.path.join(T, "gitconfig")
SITE, EXE = os.path.join(HOME, "site"), os.path.join(HOME, "hf-guard.exe")
GIT = pathlib.Path(shutil.which("git"))  # its folder "cmd" is the one on PATH; run from mingw64/bin alone it crashes in a push
GIT = next((str(x / "cmd") for x in GIT.parents if (x / "cmd" / "git.exe").exists()), str(GIT.parent))
PATH = [os.path.dirname(sys.executable), GIT]
ENV = {k: v for k, v in os.environ.items() if k not in ("HF_GUARD_SKIP", "PYTHONPATH")}
ENV.update(HF_GUARD_TEST_VARIABLE=NAME, GIT_CONFIG_GLOBAL=CONFIG, HF_GUARD_HOME=HOME, PATH=";".join(PATH + [os.path.join(os.environ["SystemRoot"], "System32")]))
NEW = {NAME: SITE}  # what a terminal opened after the install has


def run(what, **more):
    r = subprocess.run([PROGRAM, what], env=dict(ENV, **more), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=100)
    return r.returncode, r.stdout.decode("utf-8", "replace")


def write(path, text):
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def config(*args):
    subprocess.run(["git", "config", "--global"] + list(args), env=ENV, check=True)


def broken(label, says, breaks, **more):
    """After the break doctor names the problem and fails; after a new install all is well again."""
    breaks()
    code, out = run("doctor", **dict(NEW, **more))
    check(label, code == 1 and says in out, out)
    run("install")


try:
    write(CONFIG, "")
    code, out = run("doctor")
    check("nothing installed", code == 1 and "not in its place" in out and "not in git's global config" in out and "does not name" in out, out)
    run("install")
    code, out = run("doctor", **NEW)
    check("a fresh install is well", code == 0 and "All is well" in out and out.count("a private path was refused") == 2, out)
    check("an empty deny.txt is only a hint", "\n--  deny.txt is empty" in out, out)
    check("the home folder is not shown", os.path.expanduser("~") not in out, out)
    code, out = run("doctor")
    check("an old terminal", code == 1 and "opened before the install" in out, out)
    broken("the program is deleted", "not in its place", lambda: os.remove(EXE))
    broken("another program there", "the installed program does not run", lambda: write(EXE, "x"))
    broken("a file for Python is changed", "missing or changed", lambda: write(os.path.join(SITE, "hf_guard.py"), "def patch(m): pass"))
    broken("that change lets uploads through, and it is seen", "was NOT refused", lambda: write(os.path.join(SITE, "hf_guard.py"), "def patch(m): pass"))
    broken("no hook", "not in git's global config", lambda: config("--unset", "hook.hf-guard.command"))
    broken("the hook of another copy", "another copy", lambda: config("hook.hf-guard.command", "x"))
    broken("skipped for this terminal", "HF_GUARD_SKIP=1 is set", lambda: None, HF_GUARD_SKIP="1")
    config("hook.hf-guard.enabled", "false")
    code, out = run("doctor", **NEW)
    check("the hook is switched off", code == 1 and "a push with a private path was NOT refused" in out, out)
    config("--unset", "hook.hf-guard.enabled")
    for entry in ("C:\\", "/home/", "c:/Users"):
        write(os.path.join(HOME, "allow.txt"), entry)
        code, out = run("doctor", **NEW)
        check("allow.txt lets all through: " + entry, code == 1 and "as wide as" in out, out)
    write(os.path.join(HOME, "allow.txt"), "")
    write(os.path.join(HOME, "deny.txt"), "zebra crossing\nIvan Petrov")
    code, out = run("doctor", **NEW)
    check("your words are counted, not shown", code == 0 and "2 in deny.txt" in out and "zebra" not in out and "Ivan" not in out, out)
    code, out = run("doctor", **dict(NEW, PATH=os.path.join(os.environ["SystemRoot"], "System32")))
    check("without git and Python", code == 0 and "git is not installed" in out and "no Python was found" in out, out)
finally:
    K = winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment", 0, winreg.KEY_READ | winreg.KEY_WRITE)
    try:
        winreg.DeleteValue(K, NAME)
    except FileNotFoundError:
        pass
finish()
