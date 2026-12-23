"""Files with invented private data in them, and what the tests share."""

import io, json, os, pathlib, pickle, struct, sys, tarfile, tempfile, time, zipfile, zlib

GUARD = os.environ.get("HF_GUARD_DIR") or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.environ.setdefault("HF_GUARD_HOME", tempfile.mkdtemp())  # your own lists change nothing here
sys.dont_write_bytecode = True
sys.path.insert(0, GUARD)
import hf_guard as g

W = "C:\\Users\\someone1\\runs"
failures = []


def check(label, ok, detail=""):
    if not ok:
        failures.append(label)
    print("ok  " if ok else "FAIL", label, "" if ok else detail)


def expect(label, name, data, want):
    """want: True when the guard must refuse the file."""
    try:
        found = g.scan(data, name)
    except Exception as e:
        return check(label, False, repr(e))
    check(("catch " if want else "pass ") + label, bool(found) == want, found[:2] or data[:70])


def finish():
    print("FAILURES", len(failures))
    sys.exit(bool(failures))


j = lambda o: json.dumps(o).encode()
st = lambda m: (lambda h: struct.pack("<Q", len(h)) + h + b"\0" * 16)(
    j({"__metadata__": m, "w": {"dtype": "F32", "shape": [4], "data_offsets": [0, 16]}})
)


def z(pkl):
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as f:
        f.writestr("archive/data.pkl", pkl)
        f.writestr("archive/data/0", os.urandom(1 << 20))
    return b.getvalue()


s8 = lambda s: struct.pack("<Q", len(s.encode())) + s.encode()


def gg(v, toks):
    return (
        b"GGUF"
        + struct.pack("<IQQ", 3, 0, 2)
        + s8("general.source")
        + struct.pack("<I", 8)
        + s8(v)
        + s8("tok")
        + struct.pack("<IIQ", 9, 8, len(toks))
        + b"".join(map(s8, toks))
    )


pb = lambda n, b: (
    bytes([n << 3 | 2]) + (lambda L: bytes([L]) if L < 128 else bytes([L & 127 | 128, L >> 7]))(len(b)) + b
)
