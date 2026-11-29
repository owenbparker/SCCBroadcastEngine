"""The scanner: grabs the game's picture over and over (for the reader and
the Calibration preview), and keeps what the overlay needs in a Hub the
overlay pages listen to.
"""

import threading
import time

from .capture import Capture, make_dpi_aware
from .log import log
from .reader import Reader


class Hub:
    """The latest reading, with a version that goes up when it changes; the
    overlay's event stream waits on it."""

    def __init__(self):
        self.version = 0
        self.state = {"timer": "", "spec_name": "", "reading": False}
        self._cond = threading.Condition()

    def publish(self, state):
        with self._cond:
            changed = state != self.state
            if changed:
                self.state = state
                self.version += 1
                self._cond.notify_all()
        return changed

    def touch(self):
        with self._cond:
            self.version += 1
            self._cond.notify_all()

    def wait(self, after, timeout):
        with self._cond:
            self._cond.wait_for(lambda: self.version != after, timeout)
            return self.version, dict(self.state)


class Scanner:
    def __init__(self, config, hub, demo=False):
        self.config = config
        self.hub = hub
        self.demo = demo
        self.capture = Capture()
        self.reader = Reader()
        self.frame = None
        self.status = "Starting"
        self.fps = 0.0
        self._stop = threading.Event()
        # Observer Client: this PC only shows the GFX PC's HUD, so it reads nothing.
        self.paused = False
        self._last_status = None

    def set_demo(self, on):
        self.demo = bool(on)
        self.reader.reset()
        self.reader._demo_at = 0.0
        log("Demo match started" if on else "Reading the game")

    def start(self):
        make_dpi_aware()
        threading.Thread(target=self._run, daemon=True, name="scanner").start()
        self.reader.start(self, self.config)
        return self

    def stop(self):
        self._stop.set()
        self.reader.stop()

    def info(self):
        return {"demo": self.demo, "status": self.status, "fps": round(self.fps, 1), "reader": self.reader.info()}

    def _run(self):
        frames, counted_at = 0, time.monotonic()
        while not self._stop.is_set():
            if self.paused:
                self.frame = None
                self._set_status("Observer Client: the GFX PC reads the game")
                self._stop.wait(0.5)
                continue
            t0 = time.monotonic()
            cfg = self.config.get()
            try:
                self.step(cfg, t0)
            except Exception as e:     # keep going: one bad grab mustn't stop the overlay
                self._set_status(f"Read error: {e!r}")
            frames += 1
            if t0 - counted_at >= 1:
                self.fps, frames, counted_at = frames / (t0 - counted_at), 0, t0
            poll = max(20, int(cfg["capture"].get("poll_ms") or 100)) / 1000
            self._stop.wait(max(poll - (time.monotonic() - t0), 0.003))

    def _set_status(self, text):
        self.status = text
        if text != self._last_status:
            self._last_status = text
            log(text)

    def step(self, cfg, now):
        if self.demo:
            self.frame = None
            self._set_status("Demo match (made up: not reading the game)")
        else:
            frame, status = self.capture.grab(cfg, now)
            self._set_status(status)
            self.frame = frame
        r = self.reader.info()
        self.hub.publish({"timer": r["timer"], "spec_name": r["spectated"],
                          "reading": bool(r["age"] is not None and r["age"] < 3)})
