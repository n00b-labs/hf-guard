"""hf-guard install on a variable, a git config and a home of its own."""

import os, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from samples import *
import shutil

if os.name != "nt":
    print("skipped: Windows only")
    sys.exit()
import winreg

NAME = "HF_GUARD_TEST_VAR"
T = tempfile.mkdtemp()
HOME = os.path.join(T, "a home \u0438's", ".hf-guard")
CONFIG = os.path.join(T, "gitconfig")
open(CONFIG, "w").close()
ENV = dict(os.environ, HF_GUARD_TEST_VARIABLE=NAME, GIT_CONFIG_GLOBAL=CONFIG, HF_GUARD_HOME=HOME)
K = winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment", 0, winreg.KEY_READ | winreg.KEY_WRITE)
S, EXE = os.path.join(HOME, "site"), os.path.join(HOME, "hf-guard.exe")


def v():
    try:
        return winreg.QueryValueEx(K, NAME)
    except FileNotFoundError:
        return None, None


def path(value=None):
    """The stand-in for PATH of the user."""
    if value is not None:
        winreg.SetValueEx(K, NAME + "_PATH", 0, winreg.REG_EXPAND_SZ, value)
    try:
        return winreg.QueryValueEx(K, NAME + "_PATH")
    except FileNotFoundError:
        return None


def config():
    return subprocess.run(["git", "config", "--global", "--get-regexp", "hook"], env=ENV, stdout=subprocess.PIPE).stdout.decode()


def run(what, program=PROGRAM, fails=False):
    r = subprocess.run([program, what], env=ENV, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    if r.returncode and not fails:
        check(what, False, r.stdout)
    return r.returncode


def pasted(line):
    """The exit code of a printed command in PowerShell, cmd and Git Bash."""
    bash = next(str(x / "bin" / "bash.exe") for x in pathlib.Path(shutil.which("git")).parents if (x / "bin" / "bash.exe").exists())
    ends = {
        ("powershell", "-NoProfile", "-Command", "-"): "\nexit $LASTEXITCODE\n",
        ("cmd", "/d"): "\nexit /b %errorlevel%\n",
        (bash, "-s"): "\nexit $?\n",
    }
    return [subprocess.run(k, input=(line + end).encode(), env=ENV, stdout=subprocess.PIPE, stderr=subprocess.STDOUT).returncode for k, end in ends.items()]


def push():
    """The hook as git runs it: an address that is not the Hub's, then one that is."""
    command = [x for x in config().splitlines() if x.startswith("hook.hf-guard.command ")][0].split(" ", 1)[1]
    sh = shutil.which("sh") or os.path.join(os.path.dirname(os.path.dirname(shutil.which("git"))), "bin", "sh.exe")
    lines = b"refs/heads/m broken\n"
    urls = ("https://github.com/a/b", "https://huggingface.co/a/b")
    return [subprocess.run([sh, "-c", command + ' "$@"', "sh", "origin", u], input=lines, env=ENV, stderr=subprocess.PIPE).returncode for u in urls]


try:
    run("install")
    check("PATH is made", path() == (HOME, winreg.REG_SZ), path())
    run("uninstall")
    check("and goes, and nothing stays", path() is None and v()[0] is None and not os.path.exists(HOME), path())
    run("install")
    run("uninstall", EXE)
    for _ in range(50):  # the program goes as it ends
        time.sleep(0.1)
        if not os.path.exists(HOME):
            break
    left = os.listdir(os.path.dirname(HOME))
    check("it removes itself while it runs, and nothing stays", left == [], left)
    run("install")
    with open(os.path.join(HOME, "deny.txt"), "a") as f:
        f.write("mine\n")
    run("uninstall", EXE)
    time.sleep(2)
    check("only the list with your words stays", os.listdir(HOME) == ["deny.txt"], os.listdir(HOME))
    os.remove(os.path.join(HOME, "deny.txt"))
    foreign = os.path.join(T, "a project")
    os.makedirs(os.path.join(foreign, "site"))
    names = ["allow.txt", "clean", "site/index.html"]
    for x in names:
        open(os.path.join(foreign, x), "w").close()
    there = lambda: all(os.path.exists(os.path.join(foreign, x)) for x in names)
    ENV["HF_GUARD_HOME"] = foreign
    run("uninstall")
    check("uninstall in a folder that is not ours takes nothing", there(), os.listdir(foreign))
    run("install")
    run("uninstall")
    left = sorted(os.listdir(os.path.join(foreign, "site")))
    check("a file of others in site stays", left == ["index.html"], left)
    ENV["HF_GUARD_HOME"] = HOME
    system = os.path.join(os.environ["SystemRoot"], "System32")
    r = subprocess.run([PROGRAM, "install"], env=dict(ENV, PATH=system), stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    check("without git Python is still guarded", r.returncode == 0 and v()[0] == S and b"git is not installed" in r.stdout, (r.stdout, v()))
    run("install")
    open(EXE, "w").close()
    r = push()
    check("an empty program is no silent pass", r == [0, 0] and "test ! -s" in config(), r)
    run("install")
    check("no parts are left", sorted(os.listdir(HOME)) == ["allow.txt", "deny.txt", "hf-guard.exe", "site"], os.listdir(HOME))
    run("uninstall")
    mine = r"%USERPROFILE%\bin;;C:\some tools\;X:\x"
    path(mine + ";")
    run("install")
    run("install")
    check("PATH: added once at the end, all else as it was", path() == (mine + ";" + HOME, winreg.REG_EXPAND_SZ), path())
    run("uninstall")
    check("PATH as before", path() == (mine, winreg.REG_EXPAND_SZ), path())
    winreg.SetValueEx(K, NAME + "_PATH", 0, winreg.REG_DWORD, 7)
    code = run("install", fails=True)
    check("a PATH that is no text is not overwritten", code != 0 and path() == (7, winreg.REG_DWORD), path())
    path("X:\\x")
    run("install")
    check("variable, program, lists", v()[0] == S and sorted(os.listdir(HOME)) == ["allow.txt", "deny.txt", "hf-guard.exe", "site"], (v(), os.listdir(HOME)))
    check("the hook runs, in a folder with spaces and a quote", push() == [0, 1], push())
    run("install")
    run("install", EXE)
    check("again, also from its own place", v()[0] == S and os.path.exists(EXE))
    lists = [os.path.join(HOME, n) for n in ("allow.txt", "deny.txt")]
    for x in lists:
        with open(x, "w") as f:
            f.write("mine")
    run("install")
    run("uninstall")
    check("uninstalled", v()[0] is None and config() == "" and sorted(os.listdir(HOME)) == ["allow.txt", "deny.txt"], (v(), config(), os.listdir(HOME)))
    check("your lists survive", [open(x).read() for x in lists] == ["mine", "mine"])
    winreg.SetValueEx(K, NAME, 0, winreg.REG_EXPAND_SZ, r"X:\old\hf-guard\site;X:\hf-guard-tools\site;%USERPROFILE%\mine")
    run("install")
    check("your entries stay, an old copy goes", v() == (S + r";X:\hf-guard-tools\site;%USERPROFILE%\mine", winreg.REG_EXPAND_SZ), v())
    run("uninstall")
    run("uninstall")
    check("only yours is left", v() == (r"X:\hf-guard-tools\site;%USERPROFILE%\mine", winreg.REG_EXPAND_SZ), v())
    run("install")
    old = [subprocess.Popen([EXE, "check"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, env=ENV)]
    time.sleep(0.3)
    run("install")
    old.append(subprocess.Popen([EXE, "check"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, env=ENV))
    time.sleep(0.3)
    run("install")
    check("two updates while old ones run", all(p.poll() is None for p in old) and os.path.exists(EXE), os.listdir(HOME))
    for p in old:
        p.stdin.close()
        p.wait()
    run("install")
    check("the old ones are gone after the next", not [x for x in os.listdir(HOME) if ".old" in x], os.listdir(HOME))
    open(CONFIG + ".lock", "w").close()
    code = run("uninstall", fails=True)
    os.remove(CONFIG + ".lock")
    check("git's config is locked: uninstall says so", code != 0 and config() != "", (code, config()))
    run("uninstall")
    check("and works the next time", config() == "", config())
    open(CONFIG, "w").close()
    for place in ("plain", "with a space, it's"):
        ENV["HF_GUARD_HOME"] = os.path.join(T, place, ".hf-guard")
        out = subprocess.run([PROGRAM, "install"], env=ENV, stdout=subprocess.PIPE, stderr=subprocess.STDOUT).stdout.decode()
        ENV["PATH"], old_path = ENV["HF_GUARD_HOME"] + ";" + ENV["PATH"], ENV["PATH"]
        line = [x for x in out.splitlines() if x.startswith("To remove it:")][0].split(":", 1)[1].strip()
        check("install says how to go on, " + place, "Restart your terminals" in out and " doctor" in out, out)
        codes = pasted("hf-guard --version") + pasted(line)[:1]
        check("its command works in three shells, " + place, codes == [0, 0, 0, 0] and config() == "" and place not in v()[0], (line, codes, config(), v()))
        ENV["PATH"] = old_path
        run("install")
        here = os.path.join(ENV["HF_GUARD_HOME"], "hf-guard.exe")
        out = subprocess.run([here, "doctor"], env=dict(ENV, PROMPT="$P$G"), stdout=subprocess.PIPE, stderr=subprocess.STDOUT).stdout.decode("utf-8", "replace")
        line = out.strip().splitlines()[-1].split("check again: ")[-1]
        codes = pasted(line.replace(" doctor", " --version"))
        check("doctor's command works before PATH is there, " + place, "hf-guard.exe" in line and codes == [0, 0, 0], (line, codes, out))
finally:
    if v()[0] is not None:
        winreg.DeleteValue(K, NAME)
    if path() is not None:
        winreg.DeleteValue(K, NAME + "_PATH")
finish()
