"""Times the VALORANT reader's slow steps with and without the Rust fast
paths (scc_native), on this PC. Windows: screen copy, PrintWindow, Windows
Graphics Capture, text recognition; every PC: agent matching and whole
reads of the test frames.

    python tools/native_bench.py            (prints a table and saves native-bench.json)

Also measures how late a 20 ms wait wakes on another thread while the reader
works (how much the reader holds the rest of the app up)."""
import glob
import json
import os
import statistics
import sys
import threading
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "apps", "valhud"))

from PIL import Image  # noqa: E402
from scc_shared import native  # noqa: E402
from valhud import reader  # noqa: E402

FIX = os.path.join(ROOT, "apps", "valhud", "tests", "fixtures")


def frames():
    out = []
    for p in sorted(glob.glob(os.path.join(FIX, "**", "*.*"), recursive=True)):
        if p.endswith(".json"):
            continue
        im = Image.open(p).convert("RGB")
        if im.size[0] >= 1900:
            out.append(im)
    return out


class Stalls:
    def __init__(self):
        self.late, self._stop = [], threading.Event()

    def __enter__(self):
        def run():
            while not self._stop.is_set():
                t = time.perf_counter()
                time.sleep(0.02)
                self.late.append((time.perf_counter() - t - 0.02) * 1000)
        self._t = threading.Thread(target=run, daemon=True)
        self._t.start()
        return self

    def __exit__(self, *a):
        self._stop.set()
        self._t.join()

    def summary(self):
        s = sorted(self.late) or [0]
        return {"p50": round(s[len(s) // 2], 1), "p95": round(s[int(len(s) * 0.95)], 1), "max": round(s[-1], 1)}


def timed(fn, n):
    ts = []
    for _ in range(n):
        t = time.perf_counter()
        fn()
        ts.append((time.perf_counter() - t) * 1000)
    ts.sort()
    return {"ms_median": round(statistics.median(ts), 2), "ms_p95": round(ts[int(len(ts) * 0.95) - 1], 2)}


def run(use_native, fr):
    saved = native.native
    native.native = saved if use_native else None
    out = {}
    try:
        big = fr[0]
        frame = reader.Frame(big)

        def portraits():
            reader._identified.clear()
            for side in ("left", "right"):
                for slot in range(1, 6):
                    c = reader.top_portrait(frame, side, slot)
                    reader.identify_agent(c, [34, 36, 38], kind="top")
        with Stalls() as st:
            out["match 10 portraits"] = timed(portraits, 10)
        out["match 10 portraits"]["stall"] = st.summary()
        if sys.platform == "win32":
            reader.make_dpi_aware()
            ocr = reader.WindowsOcr()
            cell = reader.ink(big.crop((600, 300, 1300, 340)))

            def ocr_once():
                ocr._words(cell)
            with Stalls() as st:
                out["text recognition (one line)"] = timed(ocr_once, 20)
            out["text recognition (one line)"]["stall"] = st.summary()
            box = (0, 0, 1920, 1080)
            with Stalls() as st:
                out["screen copy 1920x1080"] = timed(lambda: reader._gdi_grab(box), 20)
            out["screen copy 1920x1080"]["stall"] = st.summary()
            out["screen copy top 170 rows"] = timed(lambda: reader._gdi_grab((0, 0, 1920, 170)), 20)
            import ctypes
            hwnd = ctypes.windll.user32.GetForegroundWindow() or ctypes.windll.user32.GetShellWindow()
            if use_native and hwnd:
                try:
                    native.native.grab_window(int(hwnd), [(0, 0, 400, 300)], 2000)
                    out["window capture (WGC) 400x300 area"] = timed(
                        lambda: native.native.grab_window(int(hwnd), [(0, 0, 400, 300)], 1000), 20)
                except Exception as e:
                    out["window capture (WGC) 400x300 area"] = {"error": repr(e)}
        else:
            ocr = None

        class NoOcr:
            def words(self, im):
                return []
        o = ocr or NoOcr()

        def reads():
            for im in fr:
                reader._identified.clear()
                if ocr:
                    ocr._memo.clear()
                reader.read_frame(im, o, {}, None)
        with Stalls() as st:
            r = timed(reads, 2)
        out[f"read_frame x{len(fr)} test frames" + ("" if ocr else " (no OCR)")] = dict(r, per_frame_ms=round(
            r["ms_median"] / len(fr), 1), stall=st.summary())
    finally:
        native.native = saved
    return out


def main():
    fr = frames()
    res = {"platform": sys.platform, "native": native.capabilities() if native.native else None,
           "python": run(False, fr)}
    if native.native:
        res["native_paths"] = run(True, fr)
        res["paths_used"] = native.paths()
    for k in res["python"]:
        a, b = res["python"][k], (res.get("native_paths") or {}).get(k, {})
        print(f"{k:42} python {a.get('ms_median', '-'):>8} ms (stall p95 {a.get('stall', {}).get('p95', '-')})"
              f"   native {b.get('ms_median', '-'):>8} ms (stall p95 {b.get('stall', {}).get('p95', '-')})")
    for k in (res.get("native_paths") or {}):
        if k not in res["python"]:
            print(f"{k:42} native {res['native_paths'][k]}")
    with open("native-bench.json", "w") as f:
        json.dump(res, f, indent=1)
    print("saved native-bench.json")


if __name__ == "__main__":
    main()
