"""Checks of this repository's own hooks, made with hf_guard's scanner. Called by the files beside this one.

check.py staged | message FILE | push        (push reads git's list of refs from stdin)
"""
import os
import re
import subprocess
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import hf_guard as g

TYPES = "build|chore|ci|docs|feat|fix|perf|refactor|revert|style|test"


def git(*args, **kw):
    return subprocess.run(("git",) + args, stdout=subprocess.PIPE, check=True, **kw).stdout


def own(data, name):
    """Tests and examples are full of invented paths and keys, so there only the marks of this very machine count."""
    text = data.decode("utf-8", "replace")
    out = []
    if g.OWN_USER and re.search(r"(?<!\w)%s(?!\w)" % re.escape(g.OWN_USER), text, re.I):
        out.append("%s: your user name" % name)
    for _, what, excerpt in g.find(text):
        drive = re.match(r"([A-Za-z]):[\\/]+([\w.\- ]+)", excerpt)
        exists = drive and drive.group(2).lower() not in ("users", "windows") and g._exists(*drive.groups())
        if exists or what == "denied word" or (g._HOST and excerpt.lower() == g._HOST.lower()):
            out.append("%s: %s: %s" % (name, what, excerpt))
    for hints, rx in g.KEYS:
        if "://" not in hints and any(not re.match(r"\w", text[max(0, m.start() - 1):m.start()]) for m in rx.finditer(text)):
            out.append("%s: something shaped like a live key (not shown)" % name)
    return out


def check(data, name):
    return own(data, name) if name.startswith(("tests/", "examples/")) else g.scan(data, name)


def staged():
    names = git("diff", "--cached", "--name-only", "--diff-filter=ACMR", "-z").decode("utf-8").split("\0")
    return [x for n in names if n for x in check(git("show", ":" + n), n)]


def message(path):
    with open(path, encoding="utf-8", errors="replace") as f:
        text = re.sub(r"(?ms)^#[^\n]*>8.*", "", f.read())
    subject = text.lstrip("\n").split("\n")[0]
    out = g.scan(text.encode("utf-8"), "commit message")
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
        out += g.scan(git("log", "--format=%h %B", *revs), "commit message")
        if git("cat-file", "-t", local).strip() == b"tag":
            out += g.scan(re.sub(rb"(?m)^tagger .*", b"", git("cat-file", "-p", local)), "tag " + ref)
        for row in git("rev-list", "--objects", *revs).decode("utf-8", "replace").splitlines():
            oid, _, name = row.partition(" ")
            if name and row not in seen and git("cat-file", "-t", oid).strip() == b"blob":
                out += check(git("cat-file", "blob", oid), name)
            seen.add(row)
    return out


if __name__ == "__main__":
    sys.stderr.reconfigure(encoding="utf-8", errors="backslashreplace")
    found = {"staged": staged, "message": message, "push": push}[sys.argv[1]](*sys.argv[2:3] if sys.argv[1] == "message" else ())
    if found:
        print("Refused:\n  " + "\n  ".join(dict.fromkeys(found)), file=sys.stderr)
        sys.exit(1)
