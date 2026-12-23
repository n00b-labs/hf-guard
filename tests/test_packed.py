"""Archives in unusual forms, files made to break the check, and what is refused because nobody could read it."""

import os, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from samples import *
import bz2, gzip, lzma

LINE = "p = '%s'\n" % W
SECRET = (LINE * 50).encode()
CLEAN = b"hello there\n" * 20


def zipped(*files, comment=b""):
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w", zipfile.ZIP_DEFLATED) as f:
        for name, data in files:
            f.writestr(name, data)
        f.comment = comment
    return b.getvalue()


def first_member(data, method=None, encrypted=False):
    """The same zip, its first file marked as encrypted or packed in another way."""
    d = bytearray(data)
    for mark, at, flag in ((b"PK\x03\x04", 8, 6), (b"PK\x01\x02", 10, 8)):
        i = d.find(mark)
        if method is not None:
            struct.pack_into("<H", d, i + at, method)
        d[i + flag] |= encrypted
    return bytes(d)


def tarred(name="a.txt", data=CLEAN, format=tarfile.PAX_FORMAT, **header):
    b = io.BytesIO()
    with tarfile.open(fileobj=b, mode="w", format=format) as f:
        i = tarfile.TarInfo(name)
        i.size = len(data)
        for k, x in header.items():
            setattr(i, k, x)
        f.addfile(i, io.BytesIO(data) if i.isreg() else None)
    return b.getvalue()


def found(data, name, word):
    return any(word in x for x in g.scan(data, name))


# ---- several streams one after another, rubbish behind, a cut end
for what, pack in (("gz", gzip.compress), ("bz2", bz2.compress), ("xz", lzma.compress), ("zlib", zlib.compress)):
    expect(what, "a.bin", pack(SECRET), True)
    expect(what + ", second stream", "a.bin", pack(CLEAN) + pack(SECRET), True)
    expect(what + ", clean streams", "a.bin", pack(CLEAN) + pack(CLEAN), False)
    expect(what + ", text behind it", "a.bin", pack(CLEAN) + SECRET, True)
    random = os.urandom(2000000)
    expect(what + ", the end is cut off", "a.bin", pack(SECRET + random)[:-1000], True)
expect("gz, file name in its header", "a.gz", b"\x1f\x8b\x08\x08" + b"\0" * 6 + W.encode() + b"\0" + gzip.compress(CLEAN)[10:], True)

# ---- zip
expect("zip, clean", "a.zip", zipped(("a", CLEAN), ("b", CLEAN)), False)
expect("zip, comment", "a.zip", zipped(("a", CLEAN), comment=W.encode()), True)
expect("zip, file name", "a.zip", zipped(("home/someone1/a", CLEAN), ("/home/someone1/a", CLEAN)), True)
expect("zip, text in front", "a.zip", SECRET + zipped(("a", CLEAN)), True)
expect("zip, text behind", "a.zip", zipped(("a", CLEAN)) + SECRET, True)
expect("zip, a number in a data folder is no tensor", "a.zip", zipped(("x/data/0", SECRET)), True)
two = zipped(("a.bin", CLEAN), ("b.py", SECRET))
for what, odd in (("encrypted", first_member(two, encrypted=True)), ("unknown packing", first_member(two, 97))):
    check("zip, %s: said so" % what, found(odd, "a.zip", "a.zip!a.bin: not checked"), g.scan(odd, "a.zip"))
    check("zip, %s: the next file is read" % what, found(odd, "a.zip", "someone1"), g.scan(odd, "a.zip"))
locked = first_member(zipped(("a.bin", CLEAN)), encrypted=True)
check("zip, encrypted: allowed by its name", g.scan(locked, "a.zip", allow=["a.zip!a.bin"], deny=[]) == [], g.scan(locked, "a.zip", allow=["a.zip!a.bin"], deny=[]))
check("zip, damaged: said so", found(two[: len(two) // 2], "a.zip", "not checked"), g.scan(two[: len(two) // 2], "a.zip"))
deep = CLEAN
for _ in range(12):
    deep = zipped(("in.zip", deep))
check("zip in zip, too deep: said so", found(deep, "a.zip", "not checked"), g.scan(deep, "a.zip"))

# ---- tar
expect("tar, clean", "a.tar", tarred(), False)
expect("tar, second archive behind", "a.tar", tarred() + tarred(data=SECRET), True)
expect("tar, target of a link", "a.tar", tarred(type=tarfile.SYMTYPE, linkname="/home/someone1/x"), True)
expect("tar, comment", "a.tar", tarred(pax_headers={"comment": W}), True)
expect("tar, tool as owner", "a.tar", tarred(uname="root", gname="wheel"), False)
me = os.environ.get("USERNAME") or os.environ.get("USER") or ""
if len(me) > 3 and me.lower() not in ("root", "runner", "runneradmin", "user"):
    check("tar, you as owner", found(tarred(uname=me), "a.tar", "owner of the files"), "not found")

# ---- more unpacked than is reasonable
t = time.time()
huge = gzip.compress(b"\0" * (1 << 20), 9) * 1400
r = g.scan(huge, "a.gz")
check("1.4 GB out of 1 MB is not checked", any("not checked" in x for x in r) and time.time() - t < 30, (r, time.time() - t))

# ---- other formats
expect("pickle, a letter of two bytes", "a.pkl", pickle.dumps({"d\u00e9": 0, "x": W}, 4), True)
expect("pickle, a letter of two bytes, clean", "a.pkl", pickle.dumps({"d\u00e9": 0, "x": 1}, 4), False)
h = j({"w": {"dtype": "F32", "shape": [4], "data_offsets": [0, 16], "from": W}})
expect("safetensors, unknown field", "a.safetensors", struct.pack("<Q", len(h)) + h + b"\0" * 16, True)
h = j({"w": {"dtype": "F32", "shape": [4], "data_offsets": [0, 1 << 60]}})
expect("safetensors, offsets out of range", "a.safetensors", struct.pack("<Q", len(h)) + h + W.encode(), True)

# ---- letters whose lower case is longer or shorter
for letter in "\u0130\u1e9e\u212a":
    for n in (1, 40, g.CHUNK // len(letter.encode()) - 20):
        r = g.scan(("a\n" + letter * n + " zzqword\n" + "ok\n" * 200).encode(), "a.txt", allow=[], deny=["zzqword"])
        check("a word after %d of U+%04X" % (n, ord(letter)), r[:1] == ["a.txt:2: denied word: zzqword"], r)

# ---- a thousand others before yours
r = b"\0" + b"".join(b"user%d@gmail.com\n" % k for k in range(1500)) + b" " * 300 + b"alice.b@gmail.com\n"
check("your address after 1500 others", len(g.scan(r, "a.bin", allow=[], deny=["alice.b@gmail.com"])) == 1)
r = b"\0" + b"Petrova Anna\n" * 1500 + b" " * 300 + b"Ivan Petrov\n"
check("your name after 1500 others", len(g.scan(r, "a.bin", allow=[], deny=["Ivan Petrov"])) == 1)

# ---- keys
key = "ghp_" + "aB3dE6gH9k" * 3 + "aB3dE6"
expect("key in binary data", "a.bin", b"\0\1" + key.encode() + b"\0", True)
r = g.scan(("t = " + key).encode(), "a.py")
mark = r[0].split()[-1] if r else ""
check("a key shows its mark and not itself", mark.startswith("key:") and key not in str(r), r)
check("the mark allows this key", g.scan(("t = " + key).encode(), "a.py", allow=[mark], deny=[]) == [], mark)
check("and no other", g.scan(("t = " + key[:-1] + "7").encode(), "a.py", allow=[mark], deny=[]) != [], mark)

# ---- text that makes a pattern begin again and again
MB = 1 << 20
for what, d in (("sk-", b"xsk-" * (MB // 4)), ("xox", b"xoxb-" * (MB // 5)), ("address", b"://a:bbb@" * (MB // 9)), ("slack", b"hooks.slack.com/services/TAAAAAAAA" * (MB // 34)),
                ("private key", b"-----BEGIN PRIVATE KEY-----a: " * (MB // 30)), ("drive", b"C:\\" * (MB // 3)), ("mail", b"a@a." * (MB // 4)), ("digits", b"1 " * (MB // 2)), ("slashes", b"/home/" * (MB // 6))):
    t = time.time()
    g.scan(d, "a.txt", allow=[], deny=["alice.b@gmail.com", "+49 151 23456789", "Ivan Petrov"])
    check("1 MB of %s in time" % what, time.time() - t < 5, "%.1f s" % (time.time() - t))
finish()
