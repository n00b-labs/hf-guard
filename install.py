"""Turns hf-guard on for this user: python install.py. Off: python install.py --uninstall"""
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SITE = os.path.join(HERE, "site")
VARIABLE = "PYTHONPATH"


def is_guard(folder):
    """This copy, or one that was moved or deleted since."""
    folder = os.path.normpath(folder)
    return os.path.normcase(folder) == os.path.normcase(SITE) or (
        os.path.basename(folder) == "site" and os.path.basename(os.path.dirname(folder)).lower() in ("hf-guard", ".hf-guard", "hf-guard-main", "hf-guard-master"))


def new_value(old, uninstall):
    kept = [p for p in old.split(os.pathsep) if p and not is_guard(p)]
    return os.pathsep.join(kept if uninstall else [SITE] + kept)


def set_windows_variable(uninstall):
    import ctypes
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment", 0, winreg.KEY_READ | winreg.KEY_WRITE) as key:
        try:
            old, kind = winreg.QueryValueEx(key, VARIABLE)
        except FileNotFoundError:
            old, kind = "", winreg.REG_SZ
        value = new_value(old, uninstall)
        if value:
            winreg.SetValueEx(key, VARIABLE, 0, kind, value)
        elif old:
            winreg.DeleteValue(key, VARIABLE)
    # Tells the desktop, so that programs started from now on see the change.
    ctypes.windll.user32.SendMessageTimeoutW(0xFFFF, 0x1A, 0, "Environment", 2, 5000, None)


def set_git_hook(uninstall):
    if uninstall:
        subprocess.run(["git", "config", "--global", "--remove-section", "hook.hf-guard"], stderr=subprocess.DEVNULL)
        return
    script = os.path.join(HERE, "pre-push.sh").replace("\\", "/").replace("'", "'\\''")
    subprocess.run(["git", "config", "--global", "hook.hf-guard.event", "pre-push"], check=True)
    # Git adds the arguments at the end. With the folder gone, pushes everywhere must still work.
    command = ("test ! -f '%s' && echo 'hf-guard: its folder is gone, nothing is checked. To remove the hook: "
               "git config --global --remove-section hook.hf-guard' >&2 || sh '%s'" % (script, script))
    subprocess.run(["git", "config", "--global", "hook.hf-guard.command", command], check=True)


def main():
    uninstall = "--uninstall" in sys.argv[1:]
    set_git_hook(uninstall)
    if os.name == "nt":
        set_windows_variable(uninstall)
    else:
        line = 'export PYTHONPATH="%s${PYTHONPATH:+:$PYTHONPATH}"' % SITE
        print("%s your shell profile:\n  %s" % ("Remove this line from" if uninstall else "Add this line to", line))
    sys.path.insert(0, HERE)
    sys.dont_write_bytecode = True
    import hf_guard
    if not uninstall:
        hf_guard.create_lists()
    if os.path.isdir(hf_guard.HOME):
        print("Your lists%s: %s" % (" stay in" if uninstall else "", hf_guard.HOME))
    version = tuple(map(int, re.findall(r"\d+", subprocess.check_output(["git", "--version"]).decode())[:2]))
    if not uninstall and version < (2, 54):
        print("Git %d.%d may ignore hooks in its config: `git push` may go unchecked. Update to 2.54." % version)
    print("hf-guard is %s. Restart your terminals and editor." % ("off" if uninstall else "on"))


if __name__ == "__main__":
    main()
