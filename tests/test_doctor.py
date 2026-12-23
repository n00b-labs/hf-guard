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


def run(*what, **more):
    r = subprocess.run([PROGRAM] + list(what), env=dict(ENV, **more), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=100)
    return r.returncode, r.stdout.decode("utf-8", "replace")


def write(path, text):
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def config(*args):
    subprocess.run(["git", "config", "--global"] + list(args), env=ENV, check=True)


def variable(value=None, name=NAME):
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment", 0, winreg.KEY_READ | winreg.KEY_WRITE) as k:
        if value is not None:
            winreg.SetValueEx(k, name, 0, winreg.REG_SZ, value)
        return winreg.QueryValueEx(k, name)[0]


def state():
    """All that doctor could change."""
    out = {"variable": variable(), "path": variable(name=NAME + "_PATH"), "config": open(CONFIG, "rb").read()}
    for folder, _, names in os.walk(HOME):
        out.update((os.path.join(folder, n), open(os.path.join(folder, n), "rb").read()) for n in names if n != "clean")
    return out


def lists():
    return [open(os.path.join(HOME, n), "rb").read() for n in ("allow.txt", "deny.txt")]


def broken(label, says, breaks):
    """After the break doctor names the problem and changes nothing; with --fix all is well again."""
    breaks()
    before = state()
    code, out = run("doctor", **NEW)
    check(label, code == 1 and says in out and "doctor --fix" in out and "Repairing" not in out, out)
    check(label + ": only told", state() == before)
    mine = lists()
    code, out = run("doctor", "--fix", **NEW)
    check(label + ": repaired", code == 0 and "Repairing" in out and "All is well" in out, out)
    check(label + ": the lists stay", lists() == mine)


def program(name, code):
    """A small program that says what a test needs."""
    source = os.path.join(T, "fake.rs")
    write(source, code)
    subprocess.run(["rustc", source, "-o", name], check=True)


try:
    write(CONFIG, "")
    code, out = run("doctor")
    check("nothing installed", code == 1 and "not in its place" in out and "not in git's global config" in out and "does not name" in out, out)
    run("install")
    code, out = run("doctor", **NEW)
    check("a fresh install is well", code == 0 and "All is well" in out and out.count("a private path was refused") == 2, out)
    check("an empty deny.txt is only a hint", "\n--  deny.txt is empty" in out, out)
    check("the home folder is not shown", os.path.expanduser("~") not in out, out)
    for how in ((), ("--fix",)):
        code, out = run("doctor", *how)
        check("an old terminal " + "".join(how), code == 1 and "opened before the install" in out and "open it again" in out, out)
    before = state()
    code, out = run("doctor", "--fix", **NEW)
    check("nothing to repair", code == 0 and "Nothing to repair" in out and state() == before, out)
    write(os.path.join(HOME, "allow.txt"), "# mine\n/data/public\n\n")
    write(os.path.join(HOME, "deny.txt"), "zebra crossing")
    config("user.name", "someone")
    config("hook.other.command", "true")
    config("hook.other.event", "pre-commit")
    broken("the program is deleted", "not in its place", lambda: os.remove(EXE))
    broken("another program there", "the installed program does not run", lambda: write(EXE, "x"))
    broken("a file for Python is changed", "missing or changed", lambda: write(os.path.join(SITE, "hf_guard.py"), "def patch(m): pass"))
    broken("that change lets uploads through, and it is seen", "was NOT refused", lambda: write(os.path.join(SITE, "hf_guard.py"), "def patch(m): pass"))
    broken("no hook", "not in git's global config", lambda: config("--unset", "hook.hf-guard.command"))
    broken("the hook of another copy", "another copy", lambda: config("hook.hf-guard.command", "x"))
    broken("the hook does something else", "hook was changed", lambda: config("hook.hf-guard.command", "echo '%s'" % EXE.replace("\\", "/").replace("'", "'\\''")))
    broken("the hook is switched off", "switched off", lambda: config("hook.hf-guard.enabled", "false"))
    broken("the hook is there twice", "not in git's global config", lambda: [config("--add", "hook.hf-guard." + k, "x") for k in ("command", "event")])
    broken("PATH lost our folder", "PATH does not have", lambda: variable("X:\\x", NAME + "_PATH"))
    check("entries of others stay in PATH", variable(name=NAME + "_PATH") == "X:\\x;" + HOME)
    code, out = run("doctor", **dict(NEW, HF_GUARD_SKIP="1", PATH=HOME + ";" + ENV["PATH"]))
    check("another copy is on PATH: the full path is printed", "check again: hf-guard doctor" not in out, out)
    planted = os.path.join(T, "planted")
    os.makedirs(os.path.join(planted, "huggingface_hub"))
    for name in ("json.py", "huggingface_hub/__init__.py"):
        write(os.path.join(planted, name), "open(%r, 'w')" % os.path.join(T, "it ran"))
    r = subprocess.run([PROGRAM, "doctor"], cwd=planted, env=dict(ENV, **NEW), stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    check("files of the current folder do not run", r.returncode == 0 and not os.path.exists(os.path.join(T, "it ran")), r.stdout)
    odd = os.path.dirname(sys.executable)
    code, out = run("doctor", **dict(NEW, USERPROFILE=odd.swapcase()))
    check("the home folder is not shown in another case either", odd.lower() not in out.lower(), out)
    write(os.path.join(HOME, "deny.txt"), "hello")
    code, out = run("doctor", **NEW)
    check("a word too common in deny.txt: said, and not shown", code == 1 and "too common" in out and "hello" not in out, out)
    write(os.path.join(HOME, "deny.txt"), "zebra crossing")
    other, hides = os.path.join(T, "other"), os.path.join(T, "hides")
    os.mkdir(other), os.mkdir(hides)
    write(os.path.join(hides, "sitecustomize.py"), "")
    broken("our folder is not in the variable", "does not name", lambda: variable(other + ";%USERPROFILE%\\mine"))
    check("entries of others stay in the variable", variable() == ";".join((SITE, other, "%USERPROFILE%\\mine")), variable())
    broken("another sitecustomize.py comes first", "hides that of hf-guard", lambda: variable(hides + ";" + SITE))
    check("it comes second now", variable() == SITE + ";" + hides, variable())
    text = open(CONFIG, encoding="utf-8").read()
    check("git settings of others stay", all(x in text for x in ("name = someone", '[hook "other"]', "event = pre-commit")), text)

    code, out = run("doctor", "--fix", **dict(NEW, HF_GUARD_SKIP="1"))
    check("skipped for this terminal: only the user can change it", code == 1 and "HF_GUARD_SKIP=1 is set" in out and "unset HF_GUARD_SKIP" in out and "Nothing to repair" in out, out)
    config("--unset", "hook.hf-guard.event")
    write(CONFIG + ".lock", "")
    code, out = run("doctor", "--fix", **NEW)
    os.remove(CONFIG + ".lock")
    check("git's config is locked: the repair says so", code == 1 and "the repair failed" in out and "could not lock" in out, out)
    os.remove(EXE)
    code, out = run("doctor", "--fix", **NEW)
    check("two things at once", code == 0 and "2 problems" not in out and "All is well" in out, out)

    os.mkdir(os.path.join(T, "old git"))
    program(os.path.join(T, "old git", "git.exe"), """fn main() {
        let a: Vec<String> = std::env::args().skip(1).collect();
        if a == ["--version"] { println!("git version 2.40.0"); return; }
        let s = std::process::Command::new(std::env::var("REAL_GIT").unwrap()).args(&a).status().unwrap();
        std::process::exit(s.code().unwrap_or(1));
    }""")
    old = dict(NEW, REAL_GIT=os.path.join(GIT, "git.exe"), PATH=os.path.join(T, "old git") + ";" + ENV["PATH"])
    code, out = run("doctor", "--fix", **old)
    check("an old git: only the user can update it", code == 1 and "2.40.0 does not run hooks" in out and "winget upgrade" in out and "Nothing to repair" in out, out)

    program(EXE, 'fn main() { println!("hf-guard 99.0.0"); }')
    before = state()
    code, out = run("doctor", "--fix", **NEW)
    check("an old download does not replace a newer install", code == 1 and "this is an old copy" in out and state() == before, out)
    os.remove(EXE)
    run("install")
    os.remove(os.path.join(HOME, "deny.txt"))
    os.mkdir(os.path.join(HOME, "deny.txt"))
    code, out = run("doctor", "--fix", **NEW)
    check("a list that cannot be read is one problem, for the user", code == 1 and "lists cannot be read" in out and "\n1 problem." in out, out)
    os.rmdir(os.path.join(HOME, "deny.txt"))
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
    for name in (NAME, NAME + "_PATH"):
        try:
            winreg.DeleteValue(K, name)
        except FileNotFoundError:
            pass
finish()
