"""A real `git push` with git-lfs to a local stub: after a refusal no byte may have left. Also names, and a check that fails."""

import os, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from samples import *
import http.server, threading

T = tempfile.mkdtemp().replace("\\", "/")
sent = []


class Lfs(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def answer(self, body):
        self.send_response(200)
        self.send_header("Content-Type", "application/vnd.git-lfs+json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        q = json.loads(self.rfile.read(int(self.headers["Content-Length"])) or b"{}")
        put = lambda o: {"upload": {"href": "http://127.0.0.1:%d/put" % server.server_port}}
        self.answer(json.dumps({"objects": [dict(o, actions=put(o)) for o in q.get("objects", [])]}).encode())

    def do_PUT(self):
        sent.append(self.rfile.read(int(self.headers["Content-Length"])))
        self.answer(b"")

    def log_message(self, *a):
        pass


server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Lfs)
server.handle_error = lambda *a: None  # git is stopped in the middle of a talk
threading.Thread(target=server.serve_forever, daemon=True).start()
URL, WORK, HOME = "https://huggingface.co/a/b", T + "/work", T + "/home"
os.mkdir(HOME)
env = dict(os.environ, GIT_CONFIG_GLOBAL=T + "/config", GIT_CONFIG_NOSYSTEM="1", HF_GUARD_HOME=HOME, GIT_ALLOW_PROTOCOL="file")
open(T + "/config", "w").close()


def git(*args, cwd=WORK, fails=False, **more):
    r = subprocess.run(["git", *args], cwd=cwd, env=dict(env, **more), stdout=subprocess.PIPE, stdin=subprocess.DEVNULL, stderr=subprocess.STDOUT, timeout=300)
    if r.returncode and not fails:
        raise SystemExit("git %s: %s" % (args, r.stdout.decode("utf-8", "replace")))
    return r.returncode, r.stdout.decode("utf-8", "replace")


def commit(name, data):
    path = os.path.join(WORK, name)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(data)
    git("add", ".")
    git("commit", "-qm", "a")


def push(label, refused, branch="main", word="hf-guard: this push", **more):
    sent.clear()
    code, out = git("push", URL, "HEAD:refs/heads/" + branch, fails=True, **more)
    there = git("ls-remote", T + "/hub.git", "refs/heads/" + branch)[1].split("\t")[0]
    if refused:
        check(label, code != 0 and word in out and not sent and there != git("rev-parse", "HEAD")[1].strip(), (code, len(sent), out))
    else:
        check(label, code == 0 and there == git("rev-parse", "HEAD")[1].strip(), (code, out))


program = PROGRAM.replace("\\", "/")
for key, value in (("user.name", "t"), ("user.email", "t@users.noreply.huggingface.co"), ("url.%s/hub.git.insteadOf" % T, URL),
                   ("hook.hf-guard.command", "'%s' pre-push" % program), ("hook.hf-guard.event", "pre-push")):
    git("config", "--global", key, value, cwd=T)
git("init", "-q", "--bare", "hub.git", cwd=T)
git("init", "-q", "work", cwd=T)
for key, value in (("clean", "git-lfs clean -- %f"), ("smudge", "git-lfs smudge -- %f"), ("process", "git-lfs filter-process"), ("required", "true")):
    git("config", "filter.lfs." + key, value)
with open(WORK + "/.git/hooks/pre-push", "w", newline="\n") as f:  # what `git lfs install` writes
    f.write('#!/bin/sh\ngit lfs pre-push "$@"\n')
os.chmod(WORK + "/.git/hooks/pre-push", 0o755)
git("config", "lfs.url", "http://127.0.0.1:%d/lfs" % server.server_port)
git("config", "lfs.locksverify", "false")
with open(WORK + "/.gitattributes", "w") as f:
    f.write("*.bin filter=lfs diff=lfs merge=lfs -text\n")
commit("model.bin", b"clean weights\n")
push("a clean push goes", False)
check("with its LFS file", sent == [b"clean weights\n"], sent)

commit("model.bin", json.dumps({"dir": W}).encode())
push("a private path in an LFS file: refused, nothing sent", True)
git("config", "--global", "alias.up", "push")
code, out = git("up", URL, "HEAD:refs/heads/main", fails=True)
check("the same through an alias", code != 0 and not sent, (code, out))
os.remove(HOME + "/deny.txt")
os.mkdir(HOME + "/deny.txt")  # a list that cannot be read
push("the check itself fails: nothing sent", True, word="the check itself failed")
os.rmdir(HOME + "/deny.txt")
git("reset", "-q", "--hard", "HEAD~1")

# ---- names
with open(HOME + "/deny.txt", "w") as f:
    f.write("zebraproject\n")
push("a private word in the name of a branch", True, "zebraproject-1")
commit("b.txt", b"some text\n")
git("mv", "b.txt", "zebraproject.txt")
git("commit", "-qm", "b")
push("a new name of a file already in the push", True)
git("reset", "-q", "--hard", "HEAD~2")
commit("copy/zebraproject.txt", b"clean weights\n")
push("a copy under a private name", True)
git("reset", "-q", "--hard", "HEAD~1")
commit("c.txt", b"fine\n")
git("checkout", "-qb", "side", "HEAD~1")
commit("d.txt", b"fine too\n")
git("merge", "-q", "--no-edit", "-")
push("a clean merge goes", False)
finish()
