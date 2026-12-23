"""NumPy, joblib, HDF5, UTF-16. Needs numpy, joblib and h5py."""

import os, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from samples import *
import numpy as np, joblib, h5py

D = "Q:\\projects\\secret\\a.pt"
T = tempfile.mkdtemp()
t = expect


def jl(o, **k):
    p = os.path.join(T, "a.joblib")
    joblib.dump(o, p, **k)
    return open(p, "rb").read()


for w, n in ((W, "home"), (D, "drive")):
    a = np.array(["cat", w, "dog"])
    for p in range(6):
        t("pickle protocol %d, %s in str" % (p, n), "m.pkl", pickle.dumps({"p": w}, p), True)
        t("pickle protocol %d, %s in numpy array" % (p, n), "m.pkl", pickle.dumps({"p": a}, p), True)
    b = io.BytesIO()
    np.savez(b, x=a)
    t("npz " + n, "m.npz", b.getvalue(), True)
    b = io.BytesIO()
    np.savez_compressed(b, x=a)
    t("npz compressed " + n, "m.npz", b.getvalue(), True)
    b = io.BytesIO()
    np.save(b, np.array([w, 1], dtype=object))
    t("npy object " + n, "m.npy", b.getvalue(), True)
    for c in (0, 3, ("bz2", 3), ("lzma", 3), ("xz", 3)):
        t(
            "joblib %s, str after an array, %s" % (c, n),
            "m.joblib",
            jl({"w": np.arange(50000.0), "p": w}, compress=c),
            True,
        )
        t("joblib %s, string array, %s" % (c, n), "m.joblib", jl({"p": a}, compress=c), True)
    for z in (None, "gzip"):
        p = os.path.join(T, "a.h5")
        with h5py.File(p, "w") as f:
            f.attrs["training_config"] = json.dumps({"dir": w})
            f.create_dataset("w", data=np.arange(9000.0), compression=z)
        t("keras h5 attribute, weights %s, %s" % (z, n), "m.h5", open(p, "rb").read(), True)
    t("utf-16 inside a binary " + n, "m.bin", b"\1\0\2" * 9 + w.encode("utf-16-le") + b"\0\0\7", True)
b = io.BytesIO()
with zipfile.ZipFile(b, "w") as z:
    z.writestr("a", "x")
    z.comment = W.encode()
t("zip comment", "m.zip", b.getvalue(), True)
h = b'{"__metadata__":{"p":"' + json.dumps(W)[1:-1].encode() + b'"},,}'
t("safetensors, broken header", "m.safetensors", struct.pack("<Q", len(h)) + h, True)
for s in (
    "/kaggle/input/datasets/someone1/x/a.csv",
    "/kaggle/input/my-private-data/a.csv",
    "/content/drive/MyDrive/Work/x",
    "/content/drive/My Drive/Work",
):
    t(s, "a.ipynb", json.dumps({"s": "\n" + s}).encode(), True)
for s in (
    "/kaggle/working/out",
    "/kaggle/input/",
    "/content/drive/MyDrive",
    "/content/sample_data",
    "https://www.kaggle.com/input/x",
):
    t(s, "a.py", s.encode(), False)
t("clean numpy", "m.pkl", pickle.dumps({"a": np.array(["cat", "dog"]), "b": np.random.rand(99999)}), False)
t("clean joblib", "m.joblib", jl({"a": np.random.rand(99999)}), False)
finish()
