"""Where the time goes (SCC Broadcast Engine's Settings > Performance).

Every part's web server answers GET /api/perf with what this process can say
about itself, and takes the overlay pages' frame reports at POST
/api/perf/frame. The shell's Performance panel asks each part's port (the
part can run in the app's own process or as a program of its own: the
answer says which process it is, by pid).

  - Stats: rolling timings (the last 60 s: count, average, p95, max), e.g.
    each stage of the VALORANT reader. Adding one is a perf_counter and a
    deque append: always on.
  - The stall probe: a thread that sleeps 20 ms over and over and notes how
    late it wakes. Python runs one thread at a time (the GIL), so a long
    wake-up means something held it (a screen read, a big JSON...). It runs
    only while someone is looking (the panel open, or a recording): it starts
    with the first /api/perf and stops 2 minutes after the last.
  - Frame reports: the overlay pages' own frame rate and long frames, sent
    every 5 s while watched (see watched()).
  - Threads: this process's threads by name with their CPU time (psutil when
    it's there), so the panel can tell the reader's loops from the web
    servers' threads.
"""

import os
import threading
import time
from collections import deque
from contextlib import contextmanager

WINDOW = 60.0          # seconds the rolling numbers cover
WATCH_FOR = 120.0      # the probe and the pages' frame meters keep going this long after the last look

_lock = threading.Lock()


class Stats:
    """Timings (ms) of one thing over the last WINDOW seconds."""

    def __init__(self, window=WINDOW, keep=4000):
        self.window = window
        self._d = deque(maxlen=keep)
        self._lock = threading.Lock()
        self.total = 0           # (since the start)

    def add(self, ms, now=None):
        now = time.monotonic() if now is None else now
        with self._lock:
            self._d.append((now, float(ms)))
            self.total += 1

    def _recent(self, now):
        cut = now - self.window
        with self._lock:
            while self._d and self._d[0][0] < cut:
                self._d.popleft()
            return [v for _, v in self._d]

    def summary(self, now=None):
        now = time.monotonic() if now is None else now
        vals = self._recent(now)
        if not vals:
            return {"count": 0, "per_s": 0.0, "avg": None, "p50": None, "p95": None, "max": None}
        s = sorted(vals)
        n = len(s)
        return {"count": n, "per_s": round(n / self.window, 2), "avg": round(sum(s) / n, 2),
                "p50": round(s[n // 2], 2), "p95": round(s[min(n - 1, int(n * 0.95))], 2), "max": round(s[-1], 2)}


class Timers:
    """A named set of Stats (e.g. "val.reader": capture, read_frame, ocr...)."""

    def __init__(self):
        self._stats = {}
        self._lock = threading.Lock()

    def stats(self, name):
        st = self._stats.get(name)
        if st is None:
            with self._lock:
                st = self._stats.setdefault(name, Stats())
        return st

    def add(self, name, ms):
        self.stats(name).add(ms)

    @contextmanager
    def time(self, name):
        t0 = time.perf_counter()
        try:
            yield
        finally:
            self.stats(name).add((time.perf_counter() - t0) * 1000)

    def summary(self):
        with self._lock:
            items = list(self._stats.items())
        return {name: st.summary() for name, st in sorted(items)}


_timers = {}


def timers(group):
    """The process's timers for one group (created on first use)."""
    t = _timers.get(group)
    if t is None:
        with _lock:
            t = _timers.setdefault(group, Timers())
    return t


# --- the stall probe --------------------------------------------------------------

class StallProbe:
    """Sleeps TICK over and over; how late each wake-up is (ms)."""

    TICK = 0.02

    def __init__(self):
        self.stats = Stats(keep=int(WINDOW / self.TICK) + 100)
        self._thread = None
        self._until = 0.0
        self._lock = threading.Lock()

    def keep_running(self, now=None):
        """Started (or kept going) for WATCH_FOR seconds from now."""
        now = time.monotonic() if now is None else now
        with self._lock:
            self._until = now + WATCH_FOR
            if self._thread is None or not self._thread.is_alive():
                self._thread = threading.Thread(target=self._run, name="perf-stall-probe", daemon=True)
                self._thread.start()

    @property
    def running(self):
        return self._thread is not None and self._thread.is_alive()

    def _run(self):
        tick = self.TICK
        while time.monotonic() < self._until:
            t0 = time.perf_counter()
            time.sleep(tick)
            late = (time.perf_counter() - t0 - tick) * 1000
            self.stats.add(max(0.0, late))

    def summary(self):
        out = self.stats.summary()
        out["running"] = self.running
        return out


probe = StallProbe()

# --- being watched ------------------------------------------------------------------

_watched_at = 0.0


def look():
    """Someone's looking (the Performance panel or a recording asked)."""
    global _watched_at
    _watched_at = time.monotonic()
    probe.keep_running()


def watched():
    """Is anyone looking (asked within WATCH_FOR s)? The overlay pages only
    measure their frames then (a frame meter costs a little)."""
    return _watched_at > 0 and time.monotonic() - _watched_at < WATCH_FOR


# --- the pages' frame reports ---------------------------------------------------------

_frames = {}   # (part, page, client) -> report


def frame_report(part, body, client=""):
    """POST /api/perf/frame from an overlay page: {page, fps, long_frames,
    worst_ms, seconds, hidden}. Returns {"watch": bool} (go on measuring?)."""
    if not isinstance(body, dict):
        raise ValueError("Expected a JSON object")
    page = str(body.get("page") or "?")[:120]

    def num(k, lo=0.0, hi=1e6):
        try:
            return max(lo, min(hi, float(body.get(k) or 0)))
        except (TypeError, ValueError):
            return 0.0
    rep = {"part": part, "page": page, "client": str(client)[:60], "fps": round(num("fps", 0, 1000), 1),
           "long_frames": int(num("long_frames")), "worst_ms": round(num("worst_ms"), 1),
           "seconds": round(num("seconds", 0, 3600), 1), "hidden": bool(body.get("hidden")),
           "width": int(num("width", 0, 20000)), "height": int(num("height", 0, 20000)), "at": time.time()}
    with _lock:
        _frames[(part, page, rep["client"])] = rep
        for k in [k for k, v in _frames.items() if time.time() - v["at"] > 60]:
            del _frames[k]
    return {"watch": watched()}


def frames(part=None):
    now = time.time()
    with _lock:
        return [dict(v, age=round(now - v["at"], 1)) for v in _frames.values()
                if now - v["at"] < 30 and (part is None or v["part"] == part)]


# --- threads ----------------------------------------------------------------------

def threads():
    """This process's threads: [{id, name, cpu_s}] (cpu_s None without psutil)."""
    names = {}
    for t in threading.enumerate():
        nid = getattr(t, "native_id", None)
        if nid is not None:
            names[nid] = t.name
    times = {}
    try:
        import psutil
        for t in psutil.Process().threads():
            times[t.id] = t.user_time + t.system_time
    except Exception:
        pass
    ids = set(names) | set(times)
    return [{"id": i, "name": names.get(i) or "(not Python's)", "cpu_s": round(times[i], 3) if i in times else None}
            for i in sorted(ids)]


def _native():
    """Which of the Rust module's fast paths this process uses (scc_shared/native.py)."""
    try:
        from scc_shared import native
        return {"version": native.native.version() if native.native else None, "paths": native.paths()}
    except Exception as e:
        return {"version": None, "paths": {}, "error": repr(e)}


# --- the answer to GET /api/perf ------------------------------------------------------------

def report(part=None, looking=True):
    """What this process says about itself (and part's pages' frame reports).
    looking: someone asked (the probe keeps going); a program of its own
    saying it in its status (sccbe/parts.py) isn't."""
    if looking:
        look()
    out = {"pid": os.getpid(), "part": part, "time": time.time(), "stall": probe.summary(),
           "timers": {g: t.summary() for g, t in sorted(_timers.items())},
           "frames": frames(part), "threads": threads(), "native": _native()}
    try:
        import psutil
        p = psutil.Process()
        with p.oneshot():
            ct = p.cpu_times()
            out["cpu_s"] = round(ct.user + ct.system, 3)
            out["rss_mb"] = round(p.memory_info().rss / 1048576, 1)
    except Exception:
        pass
    return out

