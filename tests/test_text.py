"""What stands around a path, key shapes, false alarms."""

import os, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from samples import *
import bz2, lzma

t = expect


def npy(s):
    h = ("{'descr': '<U%d', 'fortran_order': False, 'shape': (1,), }" % len(s)).ljust(117) + "\n"
    return b"\x93NUMPY\x01\x00" + struct.pack("<H", len(h)) + h.encode() + s.encode("utf-32-le")


hd = json.dumps({"w": {"dtype": "F32", "shape": [1], "data_offsets": [0, 4]}}).encode()
t("newline before path in json", "a.ipynb", json.dumps({"text": "saved to:\nQ:\\projects\\x\\y"}).encode(), True)
t("newline before home in json", "a.ipynb", json.dumps({"text": "saved:\n/home/alice/x"}).encode(), True)
t("newline before key in json", "a.ipynb", json.dumps({"text": "k:\nhf_" + "A" * 34}).encode(), True)
t("ansi colour before path", "t.log", b"\x1b[32mQ:\\projects\\x\\y\x1b[0m", True)
t("ansi in json", "a.ipynb", json.dumps({"t": "\x1b[32m/home/alice/x"}).encode(), True)
t("cp1251 user name", "a.txt", "C:\\Users\\Иван\\x".encode("cp1251"), True)
t("cyrillic user in binary", "x.bin", b"\0" * 20 + "C:\\Users\\Иван\\x".encode() + b"\0" * 9, True)
t("numpy string array", "a.npy", npy(W), True)
for n, c in (("zlib", zlib.compress), ("bz2", bz2.compress), ("xz", lzma.compress)):
    t("joblib " + n, "m.joblib", c(pickle.dumps({"p": W})), True)
t("bytes after safetensors", "m.safetensors", struct.pack("<Q", len(hd)) + hd + b"\0" * 4 + W.encode(), True)
A = "abcdefghij0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghij0123456789"
for n, s in [
    ("gitlab", "glpat-" + A[:20]),
    ("npm", "npm_" + A[:36]),
    ("pypi", "pypi-AgEIcHlwaS5vcmc" + A[:60]),
    ("stripe", "sk_live_" + A[:24]),
    ("wandb", "WANDB_API_KEY='" + "0123456789abcdef" * 2 + "01234567'"),
    ("wandb environ", "os.environ['WANDB_API_KEY'] = '" + "0123456789abcdef" * 2 + "01234567'"),
    ("kaggle", json.dumps({"username": "a", "key": "0123456789abcdef" * 2})),
    ("telegram", "12345678:AA" + A[:33]),
    ("replicate", "r8_" + A[:37]),
    ("sendgrid", "SG." + A[:22] + "." + A[:43]),
    ("aws temp", "ASIA" + "0123456789ABCDEF"),
    ("url password", "postgres://u:s3cretpw@db.x.io/a"),
    ("slack hook", "https://hooks.slack.com/services/T" + "A1" * 5 + "/B" + "A1" * 5 + "/" + A[:24]),
]:
    t("key: " + n, "c.txt", s.encode(), True)
for n in (".netrc", "kaggle.json", ".git-credentials", ".pypirc"):
    t("file " + n, n, b"x", True)
import platform

H = os.environ.get("COMPUTERNAME") or platform.node()
if len(H) >= 6 and any(c in ".-" or c.isdigit() for c in H):  # a plain word would match everywhere
    t("own computer name in tfevents", "runs/events.out.tfevents.1.%s.1.0" % H, b"x", True)
# must pass
for u in {"ubuntu", "runner", "jovyan", "root", "sagemaker-user"} - {os.path.basename(os.path.expanduser("~"))}:
    t("/home/" + u, "a.txt", ("/home/%s/x" % u).encode(), False)
t("PEM header in prose", "a.md", b"starts with -----BEGIN PRIVATE KEY----- and so on", False)
t("url placeholder", "a.md", b"postgres://user:password@localhost/db http://u:<pw>@h/ https://x.io:8080/a@b", False)
t("chat json", "d.jsonl", json.dumps({"t": "x\nA:\nYes\nNo\nB:\nGo"}).encode(), False)
t("tokens", "c.json", b'{"eos_token":"</s>","sk-learn":"task-0123456789abcdef0123456789abcdefgh"}', False)
finish()
