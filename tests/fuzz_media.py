"""The same for pictures: python fuzz_media.py SEED [SECONDS]."""

import os, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from samples import *
import random, re
from samples_media import bad

R = random.Random(int(sys.argv[1]))
keep = {k: v for k, v in bad.items() if re.search(r"png|jpg|webp|tif|wandb", k)}
bad_n = 0
slow = 0
n = 0
t0 = time.time()
while time.time() - t0 < float((sys.argv + ["30"])[2]):
    k = R.choice(list(keep))
    b = bytearray(keep[k])
    for _ in range(R.randint(1, 6)):
        op = R.random()
        i = R.randrange(len(b)) if b else 0
        if op < 0.6 and b:
            b[i] = R.choice([0, 255, R.randrange(256)])
        elif op < 0.8:
            del b[i : i + R.randint(1, 20)]
        else:
            b[i:i] = bytes(R.randrange(256) for _ in range(R.randint(1, 8)))
    t = time.time()
    n += 1
    try:
        g.scan(bytes(b), k)
    except Exception as e:
        bad_n += 1
        print("EXC", k, repr(e)) if bad_n < 6 else 0
    slow = max(slow, time.time() - t)
print("imgfuzz", n, "exceptions", bad_n, "slowest %.3f" % slow)
sys.exit(bool(bad_n))
