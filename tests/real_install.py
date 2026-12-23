"""The README's steps on a clean machine: install, be refused, uninstall. Changes this user's settings, so only on CI."""

import os
import subprocess
import sys
import tempfile
import winreg

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
URL = "https://huggingface.co/a/b"
failed = []


def check(label, ok, detail=""):
    print("ok  " if ok else "FAIL", label, "" if ok else detail)
    if not ok:
        failed.append(label)


def user_variable(name="PYTHONPATH"):
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as key:
        try:
            return winreg.QueryValueEx(key, name)[0]
        except FileNotFoundError:
            return None


def new_terminal(*command):
    """A program started after the install sees the variable as Windows keeps it."""
    env = {k: v for k, v in os.environ.items() if k.upper() != "PYTHONPATH"}
    env.update(HF_ENDPOINT="http://127.0.0.1:9", HF_TOKEN="x", PYTHONIOENCODING="utf-8")
    if user_variable():
        env["PYTHONPATH"] = user_variable()
    r = subprocess.run(command, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=120)
    return r.returncode, r.stdout.decode("utf-8", "replace")


def install(what="install"):
    subprocess.run([os.path.join(ROOT, "target", "release", "hf-guard.exe"), what], check=True)


def main():
    if not os.environ.get("CI"):
        sys.exit("only on CI: it installs and removes hf-guard for real")
    top = tempfile.mkdtemp()
    os.chdir(top)
    for command in (
        "init -q --bare hub.git",
        "init -q work",
        "config --global user.name t",
        "config --global user.email t@users.noreply.huggingface.co",
        "config --global url.%s/hub.git.insteadOf %s" % (top.replace("\\", "/"), URL),
    ):
        subprocess.run(["git"] + command.split(), check=True)
    os.chdir("work")
    with open("config.json", "w") as f:
        f.write('{"path": "C:/Users/someone1/runs"}')
    subprocess.run(["git", "add", "."], check=True)
    subprocess.run(["git", "commit", "-qm", "a"], check=True)
    upload = (
        sys.executable,
        "-c",
        "from huggingface_hub import HfApi; "
        "HfApi().upload_file(path_or_fileobj='config.json', path_in_repo='c', repo_id='a/b')",
    )
    push = ("git", "push", URL, "HEAD:refs/heads/main")

    code, out = new_terminal(*upload)
    check("before: the guard is absent", code and "hf-guard" not in out, out)
    path = user_variable("Path")
    install()
    lists = os.path.join(os.path.expanduser("~"), ".hf-guard")
    check("PATH has the program", (user_variable("Path") or "").split(";")[-1] == lists, user_variable("Path"))
    check("the variable is set", user_variable() == os.path.join(lists, "site"), user_variable())
    check("the lists are created", {"allow.txt", "deny.txt"} <= set(os.listdir(lists)))
    code, out = new_terminal(*upload)
    check("upload refused", code and "hf-guard: this upload" in out, out)
    code, out = new_terminal(*push)
    check("git push refused", code and "hf-guard: this push" in out, out)
    install("uninstall")
    check("nothing stays", not os.path.exists(lists))
    check("PATH is as before", user_variable("Path") == path.rstrip(";"), (user_variable("Path"), path))
    check("the variable is gone", user_variable() is None, user_variable())
    code, out = new_terminal(*upload)
    check("after: upload is not checked", code and "hf-guard" not in out, out)
    code, out = new_terminal(*push)
    check("after: git push works", code == 0 and "hf-guard" not in out, out)
    return bool(failed)


if __name__ == "__main__":
    sys.exit(main())
