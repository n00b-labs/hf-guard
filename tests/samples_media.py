"""Pictures and training files: `bad` must be refused, `good` must pass."""

from samples import *

P = "C:\\Users\\someone1\\ComfyUI\\models\\x.safetensors"
L = "/home/someone1/ComfyUI/in.png"


def ch(t, d):
    return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d))


def png(*c):
    return (
        b"\x89PNG\r\n\x1a\n"
        + ch(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0))
        + b"".join(c)
        + ch(b"IDAT", zlib.compress(b"\0\0\0\0"))
        + ch(b"IEND", b"")
    )


wf = json.dumps({"nodes": [{"widgets_values": [P]}]}).encode()


def gps(le="<"):
    # TIFF, IFD0 -> GPS IFD with latitude
    b = (b"II" if le == "<" else b"MM") + struct.pack(le + "HI", 42, 8)
    b += struct.pack(le + "H", 1) + struct.pack(le + "HHII", 0x8825, 4, 1, 26) + struct.pack(le + "I", 0)
    b += (
        struct.pack(le + "H", 2)
        + struct.pack(le + "HHI", 1, 2, 2)
        + b"N\0\0\0"
        + struct.pack(le + "HHII", 2, 5, 3, 56)
        + struct.pack(le + "I", 0)
    )
    return b + struct.pack(le + "6I", 50, 1, 27, 1, 0, 1)


jpg = lambda e: b"\xff\xd8\xff\xe1" + struct.pack(">H", len(e) + 8) + b"Exif\0\0" + e + b"\xff\xda\0\2\0\0\xff\xd9"


def webp(e):
    c = b"EXIF" + struct.pack("<I", len(e)) + e
    b = b"WEBP" + b"VP8X" + struct.pack("<I", 10) + b"\x08" + b"\0" * 9 + c
    return b"RIFF" + struct.pack("<I", len(b)) + b


bad = {
    "png_tEXt.png": png(ch(b"tEXt", b"workflow\0" + wf)),
    "png_zTXt.png": png(ch(b"zTXt", b"workflow\0\0" + zlib.compress(wf))),
    "png_iTXt.png": png(ch(b"iTXt", b"workflow\0\0\0\0\0" + wf)),
    "png_iTXtz.png": png(ch(b"iTXt", b"workflow\0\1\0\0\0" + zlib.compress(wf))),
    "png_gps.png": png(ch(b"eXIf", gps())),
    "jpg_gps.jpg": jpg(gps()),
    "jpg_gps_mm.jpg": jpg(gps(">")),
    "webp_gps.webp": webp(gps()),
    "webp_wf.webp": webp(b"II*\0\x08\0\0\0" + b"Workflow:" + wf),
    "kohya.safetensors": st({"ss_output_dir": P, "ss_dataset_dirs": json.dumps({"D:\\train\\me": {"n": 1}})}),
    "kohya_nested.safetensors": st({"ss_datasets": json.dumps([{"subsets": [{"image_dir": P}]}])}),
    "imatrix.gguf": b"GGUF"
    + struct.pack("<IQQ", 3, 0, 1)
    + struct.pack("<Q", 21)
    + b"quantize.imatrix.file"
    + struct.pack("<IQ", 8, len(L))
    + L.encode(),
    "out.ipynb": json.dumps({"cells": [{"outputs": [{"text": ["File " + P]}]}]}).encode(),
    "trainer_state.json": json.dumps({"best_model_checkpoint": P}).encode(),
    "events.out.tfevents.1700000000.DESKTOP-ABC1234.1.0": b"x",
    "events.out.tfevents.1700000000.Someones-MacBook-Pro.local.1.0": b"x",
    "tif_gps.tif": gps(),
    "a1111.jpg": jpg(b"II*\0\x08\0\0\0UNICODE\0" + ("Model " + P).encode("utf-16-be")),
    "imgs.zip": None,
    "wandb-metadata.json": json.dumps({"host": "DESKTOP-ABC1234", "username": "someone1"}).encode(),
    "w2/wandb-metadata.json": json.dumps({"email": "someone@example.org", "host": "box77"}).encode(),
}
z = io.BytesIO()
import zipfile

q = zipfile.ZipFile(z, "w")
q.writestr("p/a.jpg", bad["jpg_gps.jpg"])
q.close()
bad["imgs.zip"] = z.getvalue()
good = {
    "emptygps.jpg": jpg(gps()[:-24] + b"\0" * 24),
    "w3/wandb-metadata.json": b'{"host":"3f2a","username":"root","email":null}',
    "cut.png": png()[:30],
    "cut.jpg": jpg(gps())[:20],
    "lamp.md": b"DESKTOP-first, a MacBook Pro, LAPTOP-class",
    "plain.png": png(),
    "sd.png": png(ch(b"tEXt", b"parameters\0a cat, steps 20, Model: sdxl")),
    "noexif.jpg": jpg(b"II*\0\x08\0\0\0\0\0\0\0\0\0"),
    "cloud.tfevents": b"x",
    "card.json": json.dumps({"host": "huggingface.co"}).encode(),
}
