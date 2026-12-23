"""Files with invented private data in them, and what the tests share."""

import io, json, os, pathlib, pickle, struct, subprocess, sys, tarfile, tempfile, time, zipfile, zlib

GUARD = os.environ.get("HF_GUARD_DIR") or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.environ.setdefault("HF_GUARD_HOME", tempfile.mkdtemp())  # your own lists change nothing here
sys.dont_write_bytecode = True
PROGRAM = os.path.join(GUARD, "hf-guard.exe" if os.name == "nt" else "hf-guard")


class Guard:
    """One running `hf-guard check` for all questions of a test. Lists given here replace those of the user."""

    CHUNK = 4 << 20  # the size of the pieces a long file is read in

    def __init__(self):
        self.p = None

    def ask(self, **q):
        if self.p is None or self.p.poll() is not None:
            self.p = subprocess.Popen([PROGRAM, "check"], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        data = q.pop("data", [])
        q["data"] = [(name, len(d)) for name, d in data]
        self.p.stdin.write(json.dumps(q).encode() + b"\n" + b"".join(d for _, d in data))
        self.p.stdin.flush()
        answer = json.loads(self.p.stdout.readline() or b'{"error": "it stopped"}')
        if "error" in answer:
            raise OSError(answer["error"])
        return answer["findings"]

    def scan(self, source, name, **lists):
        if isinstance(source, bytes):
            return self.ask(data=[(name, source)], **lists)
        return self.ask(files=[(source, name)], **lists)


g = Guard()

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
