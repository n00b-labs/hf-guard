"""Many and large files: several processes give what one gives, clean files are remembered, a change is noticed."""

import os, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from samples import *
import random

T = tempfile.mkdtemp()
R = random.Random(1)
LINE = "a line of ordinary text, number %d, with nothing private in it \u0438 \u0435\u0449\u0451\n"

def put(name, data, age=100):
    path = os.path.join(T, name)
    with open(path, "wb") as f:
        f.write(data)
    os.utime(path, (time.time() - age,) * 2)
    return path


def scan(pairs):
    return g.ask(files=pairs)


# ---- one large text, read in pieces
SOME = [LINE % k for k in range(200000)]
SIZE = len("".join(SOME).encode())
check("the text is longer than a few pieces", SIZE > 3 * g.CHUNK)
lines = list(SOME)
want = []
for k in (0, 7, 50011, 141234, 199999):
    lines[k] = "saved to C:\\Users\\someone%d\\runs\n" % k
    want.append("big.jsonl:%d: path: C:\\Users\\someone%d\\runs" % (k + 1, k))
big = put("big.jsonl", "".join(lines).encode())
check("a large text in pieces: all findings, right lines", scan([(big, "big.jsonl")]) == want, scan([(big, "big.jsonl")]))
wrong = []
text = "".join(SOME).encode()
for encoding in ("utf-8", "utf-16"):
    for turn in range(40):  # something private around every cut, and anywhere
        near = R.choice((1, 2, 3)) * g.CHUNK // (2 if encoding == "utf-16" else 1) + R.randrange(-300, 300)
        k = text.count(b"\n", 0, near if turn % 4 else R.randrange(len(text)))
        some = list(SOME)
        some[k] = "x" * R.randrange(100) + " C:\\Users\\someone1\\runs\n"
        found = g.scan("".join(some).encode(encoding), "cut.csv")
        if found[:1] != ["cut.csv:%d: path: C:\\Users\\someone1\\runs" % (k + 1)]:
            wrong.append((encoding, k, found))
check("80 places around the cuts are found with their line", not wrong, wrong[:3])
wrong = []
filler = {"binary": b"\0\1\2\3\4\5\6\7" * (g.CHUNK // 8 * 2), "one line": b"abcd efg" * (g.CHUNK // 8 * 2), "Cyrillic": "\u0438\u0439".encode() * (g.CHUNK // 2)}
secrets = {"path": W.encode() + b" ", "home": b" /home/alice/data ", "key": b" hf_" + b"A" * 34 + b" ", "words": "\u0418\u0432\u0430\u043d \u041f\u0435\u0442\u0440\u043e\u0432 ".encode(),
           "json": json.dumps("\u0418\u0432\u0430\u043d \u041f\u0435\u0442\u0440\u043e\u0432").encode(), "phone": b" +49 151 23456789 "}
for kind, fill in filler.items():
    for name, secret in secrets.items():
        if kind == "binary" and name == "json":
            continue
        for at in range(-len(secret) - 8, 9, 1 if kind == "one line" else 5):
            at = g.CHUNK + at // 2 * 2
            data = fill[:at] + b" " + secret + fill[at:]
            if not g.scan(data, "a.dat", allow=[], deny=["\u0418\u0432\u0430\u043d \u041f\u0435\u0442\u0440\u043e\u0432", "+49 151 23456789"]):
                wrong.append((kind, name, at))
check("nothing is lost where a long line or binary data is cut", not wrong, wrong[:5])

# ---- many files
names = []
for k in range(40):
    names.append("f%02d.bin" % k)
    put(names[-1], os.urandom(200000) + (W.encode() if k % 7 == 3 else b"") + b"\0" * 10)
pairs = [(os.path.join(T, n), n) for n in names]
together = scan(pairs)
check("many files: same as one by one", together == [x for p in pairs for x in scan([p])] and len(together) == 6, together)
try:
    scan(pairs + [(os.path.join(T, "absent"), "absent")])
    check("a missing file is an error", False)
except OSError:
    check("a missing file is an error, and the next question is answered", scan(pairs) == together)

# ---- memory of clean files
HOME = os.path.join(T, "home")
os.mkdir(HOME)
MEMORY = os.path.join(HOME, "clean")
data = os.urandom(17 << 20)
clean = put("clean.bin", data)


def run(name="clean.bin", word="", code=0):
    """Number of files now in the memory."""
    with open(os.path.join(HOME, "deny.txt"), "w") as f:
        f.write(word)
    r = subprocess.run([PROGRAM, "scan", os.path.join(T, name)], env=dict(os.environ, HF_GUARD_HOME=HOME), capture_output=True)
    assert r.returncode == code, r.stderr
    return len(open(MEMORY, "rb").read().split()) if os.path.exists(MEMORY) else 0


check("a clean file is remembered once", (run(), run()) == (1, 1))
put("clean.bin", data[:-40] + W.encode() + b"\0" * (40 - len(W)), 50)
check("a change of the same size is noticed", run(code=1) == 1)
put("clean.bin", data)
check("the old file again: still known, or read again", run() in (1, 2))
before = run()
check("a new word in deny.txt: read again", run(word="zebra") == before + 1)
put("young.bin", data, 0)
check("a file just written is not remembered", run("young.bin", "zebra") == before + 1)
check("the memory holds no path", b"clean.bin" not in open(MEMORY, "rb").read())
with open(MEMORY, "wb") as f:
    f.write(b"\xff\xfe broken")
check("a broken memory is ignored", run() >= 1)
finish()
