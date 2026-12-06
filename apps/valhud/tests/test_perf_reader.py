"""The reader made quicker must read exactly what it read before:

  - _drop_currency (the credits cell) by numpy, against the old pixel-at-a-time
    version, on every scoreboard fixture;
  - the observer PC's spectate loop reading only the areas it needs
    (RegionFrame), against the whole frame, on every fixture;
  - and the reader's timings (Settings > Performance) are kept."""

import glob
import os
import unittest

FIXTURES = os.path.join(os.path.dirname(__file__), "fixtures")


def _frames():
    from PIL import Image
    out = []
    for path in sorted(glob.glob(os.path.join(FIXTURES, "**", "*.*"), recursive=True)):
        if path.endswith(".json"):
            continue
        img = Image.open(path).convert("RGB")
        out.append((os.path.relpath(path, FIXTURES).replace(os.sep, "/"), img))
    return out


def old_drop_currency(cell):
    """reader._drop_currency as it was (pixel by pixel), the reference."""
    w, h = cell.size
    cols = [any(cell.getpixel((x, y)) < 128 for y in range(h)) for x in range(w)]
    runs, x = [], 0
    while x < w:
        if cols[x]:
            start = x
            while x < w and cols[x]:
                x += 1
            runs.append((start, x))
        x += 1
    if len(runs) >= 2 and runs[1][0] - runs[0][1] >= 6:
        return cell.crop((runs[1][0] - 2, 0, w, h))
    return cell


class RecordingOcr:
    """Says nothing, but keeps every picture it was given (so two reads can
    be compared picture for picture)."""

    def __init__(self):
        self.seen = []

    def words(self, image):
        self.seen.append((image.mode, image.size, image.tobytes()))
        return []


class DropCurrencyTests(unittest.TestCase):
    def test_same_as_pixel_by_pixel_on_every_fixture(self):
        from valhud import reader
        n = 0
        for name, img in _frames():
            frame = reader.Frame(img)
            for side in ("left", "right"):
                for r in range(5):
                    for level in (150, 120, 185):
                        cell = reader.ink(reader.row_cell(frame, side, r, "creds", 3), 1, level)
                        new, old = reader._drop_currency(cell), old_drop_currency(cell)
                        self.assertEqual((new.size, new.tobytes()), (old.size, old.tobytes()), f"{name} {side} {r}")
                        n += 1
        self.assertGreater(n, 100)

    def test_odd_cells(self):
        from PIL import Image
        from valhud import reader
        import random
        rnd = random.Random(7)
        for w, h in ((1, 1), (0, 5), (5, 0), (30, 1), (90, 34), (7, 40)):
            for _ in range(5):
                cell = Image.new("L", (w, h), 255)
                if w and h:
                    cell.putdata([rnd.choice((0, 60, 127, 128, 200, 255)) for _ in range(w * h)])
                new, old = reader._drop_currency(cell), old_drop_currency(cell)
                self.assertEqual((new.size, new.tobytes()), (old.size, old.tobytes()))

    def test_ink_same_as_before(self):
        """ink()'s black-and-white table, made once a level, gives the same picture."""
        from PIL import Image
        from valhud import reader
        img = dict(_frames())["tab_scoreboard.png"].crop((600, 330, 1300, 420))
        for level in (115, 120, 140, 150, 160, 185, 200):
            for scale in (1, 2, 3):
                gray = img.convert("L").point(lambda v: 0 if v >= level else 255)
                old = gray.resize((gray.width * scale, gray.height * scale), Image.LANCZOS)
                new = reader.ink(img, scale, level)
                self.assertEqual((new.mode, new.size, new.tobytes()), (old.mode, old.size, old.tobytes()))

    def test_read_scoreboard_unchanged(self):
        """The whole Tab scoreboard read (OCR pictures included) is the same."""
        from PIL import Image
        from valhud import reader
        img = Image.open(os.path.join(FIXTURES, "tab_scoreboard.png")).convert("RGB")
        a, b = RecordingOcr(), RecordingOcr()
        first = reader.read_frame(img, a, {}, None)
        saved = reader._drop_currency
        reader._drop_currency = old_drop_currency
        try:
            second = reader.read_frame(img, b, {}, None)
        finally:
            reader._drop_currency = saved
        self.assertEqual(first, second)
        self.assertEqual(a.seen, b.seen)


def grabber(img, calls=None, covered=False):
    """RegionFrame's capture, off a saved whole frame (as capture_valorant(region=) does)."""
    def grab(box):
        if calls is not None:
            calls.append(box)
        if covered:
            part, origin = img.copy(), (0, 0)
        else:
            part, origin = img.crop(box), box[:2]
        part.info.update(origin=origin, full_width=img.width, full_height=img.height)
        return part
    return grab


def spectate_reading(reader, frame, ocr):
    """What one look of the spectate loop reads off a frame."""
    out = {"agent": reader.spectated_agent(frame), "text": reader.spectated_text(frame, ocr),
           "attackers": reader.attacking_side(frame)}
    if out["attackers"]:
        out["timeout"] = reader.read_timeout(frame, ocr)
        face = reader.clock_face(frame)
        out["clock"] = None if face is None else face.tobytes()
        out["buy"] = reader.buy_phase(frame)
    out["select_header"] = reader.select_header(frame)
    return out


class RegionFrameTests(unittest.TestCase):
    def test_areas_read_the_same_as_the_whole_frame(self):
        from PIL import Image
        from valhud import reader
        frames = _frames()
        # (and the same at other sizes: a 1440p and a 900p game)
        for name, img in list(frames):
            if name.startswith(("spectate", "timeout")):
                for size in ((2560, 1440), (1600, 900)):
                    frames.append((f"{name}@{size[1]}", img.resize(size, Image.BILINEAR)))
        attacked = 0
        for name, img in frames:
            whole = reader.Frame(img)
            for covered in (False, True):
                reader._timeout_ocr_at[0] = 0.0
                a_ocr, b_ocr = RecordingOcr(), RecordingOcr()
                a = spectate_reading(reader, whole, a_ocr)
                reader._timeout_ocr_at[0] = 0.0
                calls = []
                part = reader.RegionFrame(reader.geometry(whole), grabber(img, calls, covered))
                b = spectate_reading(reader, part, b_ocr)
                self.assertEqual(a, b, name)
                self.assertEqual(a_ocr.seen, b_ocr.seen, name)
                self.assertLessEqual(len(calls), 1 if covered else 3, name)
                attacked += bool(a["attackers"])
        self.assertGreater(attacked, 5)

    def test_letterboxed_frame(self):
        """A 16:10 screen showing the game inside black bars."""
        from PIL import Image
        from valhud import reader
        for name in ("spectate/card_gora46_cypher.webp", "timeout/active_attackers_40s.webp"):
            img = Image.open(os.path.join(FIXTURES, name)).convert("RGB").resize((1920, 1080))
            tall = Image.new("RGB", (1920, 1200))
            tall.paste(img, (0, 60))
            whole = reader.Frame(tall)
            self.assertEqual(whole.top, 60)
            part = reader.RegionFrame(reader.geometry(whole), grabber(tall))
            self.assertEqual(spectate_reading(reader, whole, RecordingOcr()), spectate_reading(reader, part, RecordingOcr()))

    def test_only_the_areas_are_taken(self):
        from valhud import reader
        img = dict(_frames())["spectate/card_gora46_cypher.webp"]
        calls = []
        part = reader.RegionFrame(reader.geometry(reader.Frame(img)), grabber(img, calls))
        spectate_reading(reader, part, RecordingOcr())
        taken = sum((x1 - x0) * (y1 - y0) for x0, y0, x1, y1 in calls)
        self.assertLess(taken, 0.4 * img.width * img.height)

    def test_window_resized(self):
        from valhud import reader
        img = dict(_frames())["spectate/card_gora46_cypher.webp"]
        geom = reader.geometry(reader.Frame(img.resize((1280, 720))))
        part = reader.RegionFrame(geom, grabber(img))
        with self.assertRaises(reader.GeometryChanged):
            reader.spectated_agent(part)


class TimingTests(unittest.TestCase):
    def test_stage_timings_kept(self):
        from valhud import reader
        reader.TIMES.add("read_frame", 12.0)
        with reader.TIMES.time("capture"):
            pass
        s = reader.TIMES.summary()
        self.assertGreaterEqual(s["read_frame"]["count"], 1)
        self.assertIn("capture", s)
        from scc_shared import perf
        self.assertIn("val.reader", perf.report("val")["timers"])

    def test_ocr_counted(self):
        from valhud import reader
        ocr = reader.WindowsOcr.__new__(reader.WindowsOcr)
        import threading
        ocr._memo, ocr._memo_lock = {}, threading.Lock()
        ocr._words = lambda image: [("7", 1, 1)]
        from PIL import Image
        before = reader.TIMES.stats("ocr").total
        img = Image.new("L", (10, 10), 255)
        self.assertEqual(ocr.words(img), [("7", 1, 1)])
        self.assertEqual(ocr.words(img), [("7", 1, 1)])   # (remembered: not read again)
        self.assertEqual(reader.TIMES.stats("ocr").total, before + 1)


if __name__ == "__main__":
    unittest.main()
