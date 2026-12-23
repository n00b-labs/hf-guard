"""Paths and keys in every format, ordinary text that must pass, speed."""

import os, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from samples import *


def t(name, data, want, label=""):
    expect("%s %s" % (name, label), name, data, want)


# must be caught
t("config.json", j({"_name_or_path": W}), True, "show")
t("a.txt", W.encode(), True)
t("a.txt", b"x\n\nQ:/projects/secret/a.py", True, "show")
t("a.txt", ("p=" + W).encode("utf-16"), True, "utf16")
t("a.yaml", b"d: /home/alice/data", True)
t("a.md", b"/c/Users/someone1/x", True)
t("a.md", b"file:///C:/Users/someone1/x", True)
t("a.md", b"/mnt/c/Users/bob/x", True)
t("a.py", b'r"Q:\\Projects\\x.py"', True)
t("l.log", b"Q:\\projects\\new\\x", True)
t("m.safetensors", st({"src": W}), True, "show")
t("k.py", b"t='hf_" + b"A" * 34 + b"'", True, "show")
t(".env", b"a=1", True)
t("x/server.pem", b"", True)


class A:
    pass


a = A()
a.output_dir = W
a.p = pathlib.PureWindowsPath(W)
for p in range(2, 6):
    t("args.bin", pickle.dumps({"output_dir": W}, p), True, p)
    t("args.bin", pickle.dumps(pathlib.PureWindowsPath(W), p), True, "path%d" % p)
    t("args.bin", pickle.dumps(pathlib.PurePosixPath("/home/alice/x"), p), True, "posix%d" % p)
t("m.pt", z(pickle.dumps({"cfg": W}, 2)), True, "show")
t("m.pt", z(pickle.dumps({"cfg": "x"}, 2)), False)
t("m.gguf", gg(W, ["a"]), True, "show")
t("m.gguf", gg("x", ["C:\\", "C:/", "/home/"]), False)
for q in ("C:\\Users\\someone1\\" + "a" * k for k in range(40, 75)):
    t("m.onnx", pb(2, b"pytorch") + pb(7, pb(1, pb(3, q.encode()))), True)
t("m.onnx", pb(2, b"pytorch") + pb(7, pb(1, pb(3, b"/model/layers.0/Add"))), False)
b = io.BytesIO()
tf = tarfile.open(fileobj=b, mode="w:gz")
i = tarfile.TarInfo("c.yaml")
i.size = len(W)
tf.addfile(i, io.BytesIO(W.encode()))
tf.close()
t("m.nemo", b.getvalue(), True)
t("x.bin", b"\0" * 50 + W.encode() + b"\0" * 9000, True)
big = b"a line of text\n" * (1 << 21)
n = big[: g.CHUNK - 6] + b"\n" + W.encode() + b"\n" + big
t("big.txt", n, True, "show")
for start in (b"\xff\xfe", b"\xfe\xff"):  # looks like UTF-16 text, is not
    t("weights.bin", start + b"\x01\x02\x00" * 3001 + W.encode() + b"\0", True, "utf16 mark by chance")
# must pass
for n, s in [
    ("README.md", "$f:\\mathbb{R}\\to\\mathbb{R}$ and x:\\alpha\\beta"),
    ("README.md", "https://huggingface.co/a/bc/ http://x/home/y s3://b/c"),
    ("README.md", "cd /home/user/app; C:\\path\\to\\model; C:\\Users\\<you>\\x; /home/<USER>/x"),
    ("d.jsonl", json.dumps({"t": "Q:\nWhat?\nA:\nYes\nNo"})),
    ("d.jsonl", json.dumps({"t": json.dumps({"x": "A:\nYes\nNo"})})),
    ("t.py", "print('%s:\\n' % x); re.compile(r'(?i:\\d)')"),
    ("tokenizer.json", j({"C:\\": 1, ":/": 2, "D:/": 3}).decode()),
    ("a.yml", "volumes: ./a:/app/x\n - /usr/lib/x /tmp/y /content/z"),
    ("r.py", "import x from '../home/page'; '/home/index.html'"),
    ("c.json", '{"u":"https:\\/\\/huggingface.co\\/a"}'),
    ("a.sh", "sed 's/a/b/g' /d/e/f"),
    ("a.md", "C:\\Windows\\System32 D:/ 12:/30"),
]:
    t(n, s.encode(), False)
x = os.urandom(1 << 28)
t0 = time.time()
t("rand.bin", b"\0" + x, False)
print("raw binary MB/s", int(256 / (time.time() - t0)))
t0 = time.time()
g.scan(b"some ordinary words: here, http://x.y/z and more\n" * 2000000, "t.txt")
print("text MB/s", int(98 / (time.time() - t0)))
finish()
