"""ComfyUI pictures, GPS, TensorBoard, W&B, LoRA metadata."""

import os, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from samples import *
from samples_media import bad, good

for want, group in ((True, bad), (False, good)):
    for name, data in group.items():
        expect(name, name, data, want)
finish()
