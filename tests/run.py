"""All tests at once: python tests/run.py. Needs cargo, uv, git and git-lfs; the uploads go to a local stub, never to the Hub."""

import os
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
HUBS = ("0.36.2", "1.14.0", "2.5.0")  # uploads work differently inside each of them


def uv(script, *args, packages=()):
    command = ["uv", "run", "--no-project", "--python", "3.12"]
    for package in packages:
        command += ["--with", package]
    return command + ["python", os.path.join(HERE, script)] + list(args)


def main():
    subprocess.run(["cargo", "build", "--release", "--manifest-path", os.path.join(ROOT, "Cargo.toml")], check=True)
    exe = "hf-guard.exe" if os.name == "nt" else "hf-guard"
    guard = tempfile.mkdtemp()  # as it is installed
    shutil.copy(os.path.join(ROOT, "target", "release", exe), guard)
    shutil.copytree(
        os.path.join(ROOT, "site"), os.path.join(guard, "site"), ignore=shutil.ignore_patterns("__pycache__")
    )
    # A home of its own, so your allow.txt and deny.txt change nothing.
    env = dict(
        os.environ,
        HF_GUARD_DIR=guard,
        HF_GUARD_HOME=os.path.join(guard, "home"),
        PYTHONIOENCODING="utf-8",
        PYTHONDONTWRITEBYTECODE="1",
    )
    env.pop("PYTHONPATH", None)
    env.pop("HF_GUARD_SKIP", None)
    guarded = dict(env, PYTHONPATH=os.path.join(guard, "site"))
    arrays = ("numpy", "joblib", "h5py")
    jobs = [
        (n, uv(n), env)
        for n in ("test_patterns.py", "test_text.py", "test_media.py", "test_rules.py", "test_many.py", "test_install.py", "test_packed.py", "test_push.py")
    ]
    jobs += [
        ("test_formats.py", uv("test_formats.py", packages=arrays), env),
        ("test_people.py", uv("test_people.py", packages=("phonenumbers", "email-normalize")), env),
        ("fuzz.py", uv("fuzz.py", "1", "15", packages=arrays), env),
        ("fuzz_media.py", uv("fuzz_media.py", "1", "15"), env),
    ]
    jobs += [
        ("%s, hub %s" % (n, v), uv(n, packages=("huggingface_hub==" + v, "click")), guarded)
        for v in HUBS
        for n in ("test_uploads.py", "test_cli.py")
    ]
    git = shutil.which("git")
    sh = shutil.which("sh") or os.path.join(os.path.dirname(os.path.dirname(git)), "bin", "sh.exe")
    jobs.append(("test_hook.sh", [sh, os.path.join(HERE, "test_hook.sh").replace("\\", "/")], env))

    jobs.insert(0, ("test_doctor.py", uv("test_doctor.py", packages=("huggingface_hub==" + HUBS[-1],)), env))  # the longest

    def run(job):
        name, command, environment = job
        r = subprocess.run(command, env=environment, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        out = r.stdout.decode("utf-8", "replace")
        print(
            "%s  %s  (%d checks)"
            % ("FAIL" if r.returncode else "ok  ", name, out.count("\nok ") + out.startswith("ok "))
        )
        if r.returncode:
            print("\n".join(x for x in out.splitlines() if not x.startswith("ok ")))
        return r.returncode

    try:
        with ThreadPoolExecutor(6) as pool:
            failed = sum(map(bool, pool.map(run, jobs)))
    finally:
        shutil.rmtree(guard, ignore_errors=True)
    print("%d of %d failed" % (failed, len(jobs)) if failed else "all passed")
    return bool(failed)


if __name__ == "__main__":
    sys.exit(main())
