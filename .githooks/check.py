"""Checks of this repository's own hooks, made with hf-guard itself. Called by the files beside this one.

check.py staged | message FILE | push        (push reads git's list of refs from stdin)
"""
import json
import os
import re
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EXE = "hf-guard.exe" if os.name == "nt" else "hf-guard"
PLACES = [os.path.join(ROOT, "target", "release", EXE), os.path.join(os.path.expanduser("~"), ".hf-guard", EXE)]
PROGRAM = next((p for p in [os.environ.get("HF_GUARD_PROGRAM", "")] + PLACES if os.path.isfile(p)), None)
USER = os.path.basename(os.path.expanduser("~"))
TYPES = "build|chore|ci|docs|feat|fix|perf|refactor|revert|style|test"


def git(*args, **kw):
    return subprocess.run(("git",) + args, stdout=subprocess.PIPE, check=True, **kw).stdout


def scan(data, name, mine=False):
    question = json.dumps({"data": [(name, len(data))], "mine": mine}).encode() + b"\n"
    r = subprocess.run((PROGRAM, "check"), input=question + data, stdout=subprocess.PIPE, check=True)
    return json.loads(r.stdout)["findings"]


def check(data, name):
    """Tests and examples are full of invented paths and keys, so there only the marks of this very machine count."""
    if not name.startswith(("tests/", "examples/")):
        return scan(data, name)
    out = scan(data, name, True)
    if USER and re.search(r"(?<!\w)%s(?!\w)" % re.escape(USER), data.decode("utf-8", "replace"), re.I):
        out.append("%s: your user name" % name)
    return out


def staged():
    names = git("diff", "--cached", "--name-only", "--diff-filter=ACMR", "-z").decode("utf-8").split("\0")
    return [x for n in names if n for x in check(git("show", ":" + n), n)]


def message(path):
    with open(path, encoding="utf-8", errors="replace") as f:
        text = re.sub(r"(?ms)^#[^\n]*>8.*", "", f.read())
    subject = text.lstrip("\n").split("\n")[0]
    out = scan(text.encode("utf-8"), "commit message")
    if not re.match(r"(Merge |Revert |fixup! |squash! |amend! )", subject):
        if not re.match(r"(%s)(\([^)]*\))?!?: ." % TYPES, subject):
            out.append("commit message: write it as <type>: <description>, with a type of " + TYPES.replace("|", " "))
        if len(re.findall("[\u0400-\u04ff]", subject)) > len(re.findall("[A-Za-z]", subject)):
            out.append("commit message: the first line must be in English")
    return out


def push():
    """Rebase and cherry-pick run no other hook: every file and message on its way out is read again."""
    out, seen = [], set()
    for line in sys.stdin.read().splitlines():
        ref, local, _, theirs = line.split()
        if not local.strip("0"):
            continue
        known = theirs.strip("0") and not subprocess.run(("git", "cat-file", "-e", theirs), stderr=subprocess.DEVNULL).returncode
        revs = [local] + (["^" + theirs] if known else [])
        out += scan(git("log", "--format=%h %B", *revs), "commit message")
        if git("cat-file", "-t", local).strip() == b"tag":
            out += scan(re.sub(rb"(?m)^tagger .*", b"", git("cat-file", "-p", local)), "tag " + ref)
        for row in git("rev-list", "--objects", *revs).decode("utf-8", "replace").splitlines():
            oid, _, name = row.partition(" ")
            if name and row not in seen and git("cat-file", "-t", oid).strip() == b"blob":
                out += check(git("cat-file", "blob", oid), name)
            seen.add(row)
    return out


if __name__ == "__main__":
    sys.stderr.reconfigure(encoding="utf-8", errors="backslashreplace")
    if not PROGRAM:
        sys.exit("hf-guard is neither built nor installed, so nothing was checked -- refused. Run: cargo build --release")
    found = {"staged": staged, "message": message, "push": push}[sys.argv[1]](*sys.argv[2:3] if sys.argv[1] == "message" else ())
    if found:
        print("Refused:\n  " + "\n  ".join(dict.fromkeys(found)), file=sys.stderr)
        sys.exit(1)
