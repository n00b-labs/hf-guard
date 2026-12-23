"""Many and large files: several processes give what one gives, clean files are remembered, a change is noticed."""

import os, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from samples import *
import random

T = tempfile.mkdtemp()
R = random.Random(1)
LINE = "a line of ordinary text, number %d, with nothing private in it \u0438 \u0435\u0449\u0451\n"
g.HOME = os.path.join(T, "home")


def put(name, data, age=100):
    path = os.path.join(T, name)
    with open(path, "wb") as f:
        f.write(data)
    os.utime(path, (time.time() - age,) * 2)
    return path


def fresh():
    g._cache.clear()
    g._clean_files = None


# ---- one large text, cut into parts
lines = [LINE % k for k in range(60000)]
for k in (0, 7, 20011, 41234, 59999):
    lines[k] = "saved to C:\\Users\\someone%d\\runs\n" % k
big = put("big.jsonl", "".join(lines).encode())
whole = g._scan_path(big, "big.jsonl")
g.SPREAD = g.PIECE = 1 << 20
started = []
spread = g._spread
g._spread = lambda jobs, sizes: started.append(len(jobs)) or spread(jobs, sizes)
check("a large text in parts: same findings, same lines", g.scan(big, "big.jsonl") == whole and len(whole) == 5, whole)
check("it was cut", started and started[0] > 2, started)
check("cuts are at ends of lines", all(open(big, "rb").read()[c - 1 : c] == b"\n" for c in g._cuts(big, os.path.getsize(big))[1:]))
at = [0]
for _ in range(30):  # something private around every possible cut
    fresh()
    k = R.randrange(60000)
    some = [LINE % n for n in range(60000)]
    some[k] = "x" * R.randrange(100) + " C:\\Users\\someone1\\runs\n"
    path = put("cut.csv", "".join(some).encode())
    if g.scan(path, "cut.csv") != ["cut.csv:%d: path: C:\\Users\\someone1\\runs" % (k + 1)]:
        at.append(k)
check("30 random places are found with their line", at == [0], at)

# ---- many files
names = []
for k in range(40):
    names.append("f%02d.bin" % k)
    put(names[-1], os.urandom(200000) + (W.encode() if k % 7 == 3 else b"") + b"\0" * 10)
pairs = [(os.path.join(T, n), n) for n in names]
fresh()
together = g.scan_all(pairs)
check("many files: same as one by one", together == [x for p, n in pairs for x in g._scan_path(p, n)] and len(together) == 6, together)
fresh()
real, sys.executable = sys.executable, os.path.join(T, "python.exe")
check("processes that do not start: read here", g.scan_all(pairs) == together)
sys.executable = os.path.join(T, "blender.exe")
fresh()
check("a program with Python inside is never started again", g.scan_all(pairs) == together)
sys.executable = real
fresh()
try:
    g.scan_all(pairs + [(os.path.join(T, "absent"), "absent")])
    check("a missing file is an error", False)
except OSError:
    check("a missing file is an error, and leaves nothing behind", g.scan_all(pairs) == together)

# ---- memory of clean files
g.SPREAD = 1 << 40
reads = []
scan_path = g._scan_path
g._scan_path = lambda path, name: reads.append(name) or scan_path(path, name)
data = os.urandom(2 << 20)
clean, dirty, young = put("clean.bin", data), put("dirty.bin", data + W.encode() + b"\0"), put("young.bin", data, 0)
three = [(clean, "clean.bin"), (dirty, "dirty.bin"), (young, "young.bin")]


def again():
    fresh()
    del reads[:]
    return bool(g.scan_all(three)), list(reads)


check("first time all are read", again() == (True, ["clean.bin", "dirty.bin", "young.bin"]))
check("then only what was not clean, or just written", again() == (True, ["dirty.bin", "young.bin"]), reads)
put("clean.bin", data[:-40] + W.encode() + b"\0" * (40 - len(W)), 50)
check("a change of the same size is noticed", "clean.bin" in again()[1])
put("clean.bin", data)
again()
g.DENY.append(("zebra", "denied word", g._own_entry("zebra")))
check("a new word in deny.txt: all are read again", len(again()[1]) == 3)
g.DENY.pop()
check("the memory holds no path", "clean.bin" not in open(os.path.join(g.HOME, "clean")).read())
with open(os.path.join(g.HOME, "clean"), "wb") as f:
    f.write(b"\xff\xfe broken")
check("a broken memory is ignored", len(again()[1]) == 3)
finish()
