"""allow.txt, PYTHONPATH, mount points, and lines made to hang a regular expression."""

import os, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from samples import *
import shutil, subprocess, install as i

S = i.SITE
check(
    "own pythonpath kept",
    i.new_value(r"C:\work\hf-guard-tools\site;C:\work\pylibs", False)
    == S + r";C:\work\hf-guard-tools\site;C:\work\pylibs",
)
check("old copy replaced", i.new_value(r"X:\hf-guard\site;C:\p", False) == S + r";C:\p")
for x in ("/mnt/data/train", "/mnt/images/coco", "/mnt/nvme1/x", "/mnt/disk-2/x"):
    check("quiet " + x, not g.scan(('d: "%s"' % x).encode(), "a.yaml"))
check("mnt nas", g.scan(b"d: /mnt/someones_nas/x", "a.yaml"))
K = "-----BEGIN RSA PRIVATE KEY-----\nProc-Type: 4,ENCRYPTED\nDEK-Info: AES-128-CBC,AB\n\n" + "QUJD" * 16
check("pem", g.scan(K.encode(), "a.txt"))
check("pem json", g.scan(repr(K).encode(), "a.txt"))
check("pem plain", g.scan(b"-----BEGIN PRIVATE KEY-----\n" + b"QUJD" * 16, "a.txt"))
n = 200000
for name, s in {
    "pem": "-----BEGIN PRIVATE KEY-----\n" + "a: " * n,
    "pem2": "-----BEGIN PRIVATE KEY-----\n" + "a: b\n" * n,
    "pem3": "-----BEGIN PRIVATE KEY-----" * 20000,
    "drv": "C:\\" + "a " * n,
    "drv2": "C:\\a a a a " * 50000,
    "drv3": "C:\\" * n,
    "drv4": "C:\\" + "a" * n,
    "slash": ":" + "/" * n,
    "slash2": "C:" + "\\" * n,
    "home": "/home/" * n,
    "url": "://" + "a" * n,
    "url2": "://a:" * n,
    "mac": "a-" * n + "-MacBook",
    "mac2": "-MacBook" * n,
    "wandb": "wandb_api_key" * 50000,
    "kag": '"username"key' * 50000,
    "nl": "\\n" * n,
    "sk": "sk-" * n,
    "users": ":\\Users\\" * 50000,
    "cloud": "/kaggle/input/" * 50000,
}.items():
    for b in (b"", b"\0"):
        a = time.time()
        g.scan(b + s.encode(), "a.txt")
        a = time.time() - a
        check("fast %s %s %.2f" % (name, "bin" if b else "txt", a), a < 2)
d = tempfile.mkdtemp()
shutil.copy(os.path.join(GUARD, "hf_guard.py"), d)


shutil.copytree(os.path.join(GUARD, "examples"), os.path.join(d, "examples"))


def al(entry, content, name="config.txt"):
    open(os.path.join(d, "allow.txt"), "w").write(entry + "\n")
    q = os.path.join(d, "q")
    shutil.rmtree(q, 1)
    os.mkdir(q)
    open(os.path.join(q, name), "w").write(content)
    return subprocess.run(
        [sys.executable, os.path.join(d, "hf_guard.py"), "scan", q],
        capture_output=True,
        env=dict(os.environ, HF_GUARD_HOME=d),
    ).returncode


P = r"C:\Users\someone1\runs\exp7 (README copy)"
check("allow word elsewhere", al("README", P) == 1)
check("allow folder", al(r"C:\Users\someone1", P) == 0)
check("allow json", al(r"C:\Users\someone1", P.replace("\\", "\\\\")) == 0)
check("allow forward slashes", al(r"C:\Users\someone1", "p: C:/Users/someone1/runs") == 0)
check("one line for one path", len(g.scan(b"p: C:/Users/someone1/runs", "a.txt")) == 1)
check("name before a colon", g.scan(b"path:/home/alice/x", "a.txt"))
check("allow not a longer name", al(r"C:\Users\someone", P) == 1)
check("allow posix", al("/home/wauplin", "x=/home/wauplin/.cache") == 0)
check("allow host", al("DESKTOP-ABC1234", "h DESKTOP-ABC1234") == 0)


def denied(word, data, encoding="utf-8", name="a.txt"):
    home = tempfile.mkdtemp()
    with open(os.path.join(home, "deny.txt"), "w", encoding=encoding) as f:
        f.write("# comment\n%s\n" % word)
    with open(os.path.join(home, name), "wb") as f:
        f.write(data)
    command = [sys.executable, os.path.join(d, "hf_guard.py"), "scan", os.path.join(home, name)]
    r = subprocess.run(command, capture_output=True, env=dict(os.environ, HF_GUARD_HOME=home))
    return b"denied word" in r.stderr


NAME = "\u0418\u0432\u0430\u043d \u041f\u0435\u0442\u0440\u043e\u0432"
for word in ("Ivan Petrov", NAME):
    for shape in (word, word.lower(), word.upper()):
        check("deny %a in text" % shape, denied(word, ("by " + shape + ".").encode()))
        check("deny %a in json" % shape, denied(word, json.dumps({"a": "x\n" + shape}).encode(), name="a.json"))
        check("deny %a in binary" % shape, denied(word, b"\0\1" + shape.encode() + b"\0" * 99, name="a.bin"))
    check("deny %a in pickle" % word, denied(word, pickle.dumps({"a": word}), name="a.pkl"))
    check("deny list in utf-16 %a" % word, denied(word, word.encode(), "utf-16"))
check("deny whole words only", not denied("ann", b"planning annual ANNA"))
check("deny comment is no entry", not denied("x1y2", b"# comment"))
check("deny e-mail", denied("i.petrov@example.com", b"mail: I.Petrov@example.com"))
for shape in ("+1 202 555 0100", "+12025550100", "12025550100", "+1 (202) 555-01-00", "+1.202.555.0100"):
    for entry in ("+1 202 555 0100", "+12025550100"):
        check("deny phone %s as %s" % (entry, shape), denied(entry, ("tel " + shape + ";").encode()))
check("deny phone in binary", denied("+1 202 555 0100", b"\0\1+12025550100\0", name="a.bin"))
for text in ("120255501007", "1 202 555 0101", "1, 202, 555, 0100, 7"[:9]):
    check("another number %s" % text, not denied("+1 202 555 0100", text.encode()))
home = tempfile.mkdtemp()
shutil.rmtree(home)
bad = os.path.join(d, "bad.txt")
with open(bad, "w") as f:
    f.write(W)
r = subprocess.run(
    [sys.executable, os.path.join(d, "hf_guard.py"), "scan", bad],
    capture_output=True,
    env=dict(os.environ, HF_GUARD_HOME=home),
)
check(
    "a refusal creates the lists", r.returncode == 1 and sorted(os.listdir(home)) == ["allow.txt", "deny.txt"], r.stderr
)
r = subprocess.run(
    [sys.executable, os.path.join(d, "hf_guard.py"), "scan", bad],
    capture_output=True,
    env=dict(os.environ, HF_GUARD_HOME=home),
)
check("the examples change nothing", r.returncode == 1 and b"denied" not in r.stderr, r.stderr)
finish()
