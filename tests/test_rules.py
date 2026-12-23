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


def al(entry, content, name="config.txt"):
    open(os.path.join(d, "allow.txt"), "w").write(entry + "\n")
    q = os.path.join(d, "q")
    shutil.rmtree(q, 1)
    os.mkdir(q)
    open(os.path.join(q, name), "w").write(content)
    return subprocess.run([sys.executable, os.path.join(d, "hf_guard.py"), "scan", q], capture_output=True).returncode


P = r"C:\Users\someone1\runs\exp7 (README copy)"
check("allow word elsewhere", al("README", P) == 1)
check("allow folder", al(r"C:\Users\someone1", P) == 0)
check("allow json", al(r"C:\Users\someone1", P.replace("\\", "\\\\")) == 0)
check("allow not a longer name", al(r"C:\Users\someone", P) == 1)
check("allow posix", al("/home/wauplin", "x=/home/wauplin/.cache") == 0)
check("allow host", al("DESKTOP-ABC1234", "h DESKTOP-ABC1234") == 0)
finish()
