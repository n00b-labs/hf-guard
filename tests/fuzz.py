"""Damages files at random: python fuzz.py SEED [SECONDS]. No crash, no hang. Needs numpy and joblib."""

import os, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from samples import *
import collections, gzip, random, tracemalloc
import joblib, numpy as np

SEED = sys.argv[1]
SECONDS = float((sys.argv + ["30"])[2])
TMP = tempfile.mkdtemp()
P = {"cfg": W, "n": list(range(50))}
A = np.array(["a", W])


def jl(c):
    q = os.path.join(TMP, "a.joblib")
    joblib.dump({"w": np.arange(300.0), "p": W, "a": A}, q, compress=c)
    d = open(q, "rb").read()
    os.remove(q)
    return d


def buf(f):
    b = io.BytesIO()
    f(b)
    return b.getvalue()


def tar(b):
    with tarfile.open(fileobj=b, mode="w:gz") as t:
        i = tarfile.TarInfo("c.yaml")
        i.size = len(W)
        t.addfile(i, io.BytesIO(W.encode()))


S = {
    "m.safetensors": st({"src": W}),
    "m.pt": b"",
    "p2.pkl": pickle.dumps(P, 2),
    "p5.pkl": pickle.dumps({"a": A, **P}, 5),
    "m.gguf": gg(W, ["a", "b"]),
    "m.onnx": pb(2, b"pytorch") + pb(7, pb(1, pb(3, W.encode())) + pb(1, pb(3, b"/model/Add"))),
    "m.npy": buf(lambda b: np.save(b, A)),
    "o.npy": buf(lambda b: np.save(b, np.array([W, 1], dtype=object))),
    "m.npz": buf(lambda b: np.savez(b, a=A)),
    "c.npz": buf(lambda b: np.savez_compressed(b, a=A)),
    "j0.joblib": jl(0),
    "j3.joblib": jl(3),
    "jl.joblib": jl(("lzma", 3)),
    "m.nemo": buf(tar),
    "a.json.gz": gzip.compress(json.dumps(P).encode()),
    "u16.txt": W.encode("utf-16"),
    "c.json": json.dumps(P).encode(),
}
import zipfile


def pt(b):
    with zipfile.ZipFile(b, "w") as f:
        f.writestr("a/data.pkl", pickle.dumps(P, 2))
        f.writestr("a/data/0", bytes(500))


S["m.pt"] = buf(pt)
for n, d in S.items():
    assert g.scan(d, n), n
R = random.Random(int(SEED))
C = collections.Counter()
ex = {}
worst = (0, "")
peak = (0, "")
lost = collections.Counter()
t0 = time.time()
tracemalloc.start()
raw = W.encode()
while time.time() - t0 < SECONDS:
    n = R.choice(list(S))
    b = bytearray(S[n])
    k = R.choice("flip bytes big insert delete dup cut".split())
    i = R.randrange(len(b))
    if k == "flip":
        for _ in range(R.randint(1, 6)):
            b[R.randrange(len(b))] ^= 1 << R.randrange(8)
    elif k == "bytes":
        for _ in range(R.randint(1, 6)):
            b[R.randrange(len(b))] = R.choice((0, 255, 127, 128, R.randrange(256)))
    elif k == "big":
        w = R.choice((2, 4, 8))
        v = R.choice((2 ** (8 * w) - 1, 2 ** (8 * w - 1) - 1, 2**31 % 2 ** (8 * w)))
        b[i : i + w] = v.to_bytes(w, "little")
    elif k == "insert":
        b[i:i] = R.randbytes(R.randint(1, 64))
    elif k == "delete":
        del b[i : i + R.randint(1, 64)]
    elif k == "dup":
        b[i:i] = b[i : i + 200]
    else:
        del b[max(1, i) :]
    b = bytes(b)
    C[n] += 1
    tracemalloc.reset_peak()
    t = time.perf_counter()
    try:
        res = g.scan(b, n)
    except BaseException as e:
        ex.setdefault((n, type(e).__name__, str(e)[:60]), (k, b))
        continue
    dt = time.perf_counter() - t
    worst = max(worst, (dt, n))
    peak = max(peak, (tracemalloc.get_traced_memory()[1] >> 20, n))
    if raw in b and not res:
        lost[n] += 1
print(
    "seed",
    SEED,
    "cases",
    sum(C.values()),
    "exceptions",
    len(ex),
    "slowest %.2fs %s" % worst,
    "peak MB",
    peak,
    "plain path still there but missed:",
    {k: "%d/%d" % (v, C[k]) for k, v in lost.items()},
)
for k in list(ex)[:6]:
    print("  EXC", k)
sys.exit(bool(ex))
