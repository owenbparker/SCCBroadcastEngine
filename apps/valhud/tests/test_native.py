"""The Rust module (scc_native, via scc_shared/native.py) reads exactly what
the Python reader does. Skipped where the module isn't installed."""
import glob
import json
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(HERE))))

from valhud import reader  # noqa: E402
from scc_shared import native  # noqa: E402

FIXTURES = os.path.join(HERE, "fixtures")


class _Ocr:
    def __init__(self):
        self.seen = []

    def words(self, image):
        self.seen.append((image.mode, image.size, image.tobytes()))
        return []


def _frames():
    from PIL import Image
    for path in sorted(glob.glob(os.path.join(FIXTURES, "**", "*.*"), recursive=True)):
        if path.endswith(".json"):
            continue
        image = Image.open(path).convert("RGB")
        if image.size[0] >= 1900:
            yield os.path.basename(path), image


@unittest.skipIf(native.native is None, "scc_native isn't installed")
class NativeMatchesPython(unittest.TestCase):
    def read_all(self, use_native):
        saved = native.native
        native.native = saved if use_native else None
        try:
            out = {}
            for name, image in _frames():
                reader._identified.clear()
                ocr = _Ocr()
                update = reader.read_frame(image, ocr, {}, None)
                out[name] = (json.dumps(update, sort_keys=True, default=str), ocr.seen)
            return out
        finally:
            native.native = saved

    def test_read_frame_identical(self):
        fast, slow = self.read_all(True), self.read_all(False)
        self.assertEqual(sorted(fast), sorted(slow))
        for name in fast:
            self.assertEqual(fast[name], slow[name], name)

    def test_identify_agent_identical(self):
        for name, image in _frames():
            frame = reader.Frame(image)
            for side in ("left", "right"):
                for slot in range(1, 6):
                    crop = reader.top_portrait(frame, side, slot)
                    if crop is None:
                        continue
                    import numpy as np
                    c = np.asarray(crop)
                    args = ([34, 36, 38], 3, list(reader.game.AGENTS), "top")
                    self.assertEqual(reader._identify_agent(c, *args), reader._identify_agent_numpy(c, *args),
                                     f"{name} {side} {slot}")


if __name__ == "__main__":
    unittest.main()
