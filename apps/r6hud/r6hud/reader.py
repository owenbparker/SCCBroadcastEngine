"""Reading Siege's spectator HUD off the game's picture: each team's rounds
won, the round timer and the spectated player's name, with Windows' own text
recognition (see names.py). Rainbow Six Siege has no live data an observer
can use (Ubisoft's official feed is GRID's, for teams and paid; Overwolf is
the other route, dropped from the VALORANT HUD), so the picture it is.

Each box is set on the Calibration page (config["reader"]): in 1920x1080
pixels, wherever the spectator HUD draws it.

A round score only changes once the same new number is read twice in a row
and it's one more than before (or the map restarted at 0-0), so one misread
can't jump the score. Sides and the round number follow from the score and
the BLAST R6 match settings (see sides()).
"""

import re
import threading
import time

from .detect import crop
from .log import log
from .names import WindowsOcr, clean_name, ink

# BLAST R6 match settings (Global Rulebook 2026, 5.1.2): 12 rounds, roles swap
# after 6, overtime at 6-6 (3 rounds, 2 rounds ahead, i.e. first to 8),
# roles change every round in overtime.
REGULATION = 12
SWAP_AFTER = 6
WIN = 7


def other(side):
    return "defence" if side == "attack" else "attack"


def sides(left_start, left, right, swap_after=SWAP_AFTER, win=WIN, ot_left_side=""):
    """The side ("attack" / "defence") the left team plays the round being
    played on, after left-right rounds. left_start: the side it started the
    map on; ot_left_side: the side it picked (or was given) for overtime's
    first round ("" = the side it started the map on)."""
    left_start = "defence" if left_start == "defence" else "attack"
    played = max(0, int(left or 0)) + max(0, int(right or 0))
    swap_after = max(1, int(swap_after or SWAP_AFTER))
    regulation = 2 * max(1, int(win or WIN) - 1)
    if played < regulation:
        return left_start if (played // swap_after) % 2 == 0 else other(left_start)
    first = ot_left_side if ot_left_side in ("attack", "defence") else left_start
    return first if (played - regulation) % 2 == 0 else other(first)


def map_over(left, right, win=WIN):
    """Has someone won the map? (first to 7; from 6-6, first to 8)"""
    left, right, win = int(left or 0), int(right or 0), int(win or WIN)
    hi, lo = max(left, right), min(left, right)
    return hi >= win if lo < win - 1 else hi >= win + 1   # (overtime: first to 8, 3 rounds at most)


def parse_score(text):
    """'4' -> 4; misread letters for digits; None when it isn't a score."""
    t = str(text or "").strip().upper().translate(str.maketrans({"O": "0", "D": "0", "Q": "0", "I": "1", "L": "1", "|": "1",
                                                                 "S": "5", "Z": "2", "B": "8", "G": "6", "T": "7"}))
    m = re.fullmatch(r"[^\dA-Z]*(\d{1,2})[^\dA-Z]*", t)
    if not m:
        return None
    n = int(m.group(1))
    return n if n <= 20 else None


def parse_timer(text):
    """'1:19' / '0:07' / '45' / '1 19' -> '1:19', '0:07', '0:45'; '' when it isn't a time."""
    t = str(text or "").strip().upper().translate(str.maketrans({"O": "0", "D": "0", "I": "1", "L": "1", "|": "1", "S": "5",
                                                                 ";": ":", ".": ":", ",": ":", "'": ":"}))
    t = re.sub(r"\s+", " ", t)
    m = re.fullmatch(r"\D*([0-3])\s?[: ]\s?([0-5]\d)\D*", t) or re.fullmatch(r"\D*([0-3])([0-5]\d)\D*", t)
    if m:
        return f"{int(m.group(1))}:{m.group(2)}"
    m = re.fullmatch(r"\D*([0-5]?\d)\D*", t)
    if m:
        return f"0:{int(m.group(1)):02d}"
    return ""


class ScoreKeeper:
    """A team's rounds won, as read: a change counts once read twice in a row,
    and only one round up (or back to 0, a new map)."""

    def __init__(self):
        self.value = None
        self._cand = None

    def feed(self, n):
        if n is None:
            return self.value
        if self.value is None or n == self.value:
            if self.value is None and n == self._cand:
                self.value = n
            self._cand = n if self.value is None else None
            return self.value
        if n == self._cand and (n == self.value + 1 or n == 0):
            self.value, self._cand = n, None
        else:
            self._cand = n
        return self.value

    def set(self, n):
        self.value, self._cand = n, None


class Reader:
    """Reads the spectator HUD in a thread of its own, from the scanner's
    latest picture. info() -> what it read."""

    def __init__(self):
        self.status = "Starting"
        self.left, self.right = ScoreKeeper(), ScoreKeeper()
        self.timer = ""
        self.timer_at = 0.0
        self.spectated = ""
        self.raw = {}
        self.read_at = 0.0
        self.on_score = None   # (left, right) -> None: a new score was read
        self._ocr = None
        self._tried = False
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._spec_cand = ""

    def available(self):
        if not self._tried:
            self._tried = True
            try:
                self._ocr = WindowsOcr()
                self.status = "Ready"
            except Exception as e:   # (not Windows, or no winrt)
                self._ocr = None
                self.status = f"Text recognition unavailable: {e}"
                log(f"The spectator HUD can't be read on this PC ({e})", "warn")
        return self._ocr is not None

    def info(self):
        with self._lock:
            fresh = time.time() - self.timer_at < 1.5
            return {"status": self.status, "left": self.left.value, "right": self.right.value,
                    "timer": self.timer if fresh else "", "spectated": self.spectated, "raw": dict(self.raw),
                    "age": round(time.time() - self.read_at, 1) if self.read_at else None}

    def reset(self, left=None, right=None):
        """The scores as set by hand (a new map, or a correction)."""
        with self._lock:
            self.left.set(left)
            self.right.set(right)

    def start(self, scanner, config):
        threading.Thread(target=self._run, args=(scanner, config), daemon=True, name="reader").start()
        return self

    def stop(self):
        self._stop.set()

    def _run(self, scanner, config):
        while not self._stop.is_set():
            cfg = config.get()
            r = cfg["reader"]
            self._stop.wait(max(100, int(r.get("every_ms") or 250)) / 1000)
            if not r.get("enabled", True):
                self.status = "Off"
                continue
            if scanner.demo:
                self._demo(scanner)
                continue
            frame = scanner.frame
            if frame is None or not self.available():
                continue
            try:
                self.read(frame, r)
            except Exception as e:     # (keep going: the next picture may read)
                self.status = f"Read error: {e!r}"

    def _text(self, frame, box):
        if not box or not box.get("enabled", True):
            return ""
        cell = crop(frame, box["x"], box["y"], box["w"], box["h"])
        words = sorted(self._ocr.words(ink(cell)), key=lambda w: w[1])
        return " ".join(t for t, _, _ in words)

    def read(self, frame, r):
        raw = {k: self._text(frame, r.get(k)) for k in ("score_left", "score_right", "timer")}
        if r.get("names", True):
            raw["spectated"] = self._text(frame, r.get("spectated"))
        self.take(raw, r)

    def take(self, raw, r=None):
        """What was read (text per box) into the reading."""
        r = r or {}
        before = (self.left.value, self.right.value)
        with self._lock:
            self.raw = raw
            if r.get("scores", True):
                self.left.feed(parse_score(raw.get("score_left")))
                self.right.feed(parse_score(raw.get("score_right")))
            t = parse_timer(raw.get("timer"))
            if t:
                self.timer, self.timer_at = t, time.time()
            name = clean_name(raw.get("spectated") or "")
            if name and name == self._spec_cand:
                self.spectated = name
            self._spec_cand = name
            self.status = "Reading"
            self.read_at = time.time()
            after = (self.left.value, self.right.value)
        if after != before and None not in after and self.on_score:
            self.on_score(*after)

    # --- the demo: a made-up match --------------------------------------------------
    _demo_at = 0.0

    def _demo(self, scanner):
        now = time.time()
        if not self._demo_at:
            self._demo_at = now
        t = now - self._demo_at
        rnd, into = int(t // 40) % 12, t % 40
        left = sum(1 for k in range(rnd) if k % 3 != 1)
        right = rnd - left
        secs = max(0, 180 - int(into * 4.5))
        names = ["Rexen", "Spoit", "Canadian", "Ambi", "Surf", "P9", "Guardz", "hashom-7", "jlaD", "Tr1ixd"]
        self.take({"score_left": str(left), "score_right": str(right), "timer": f"{secs // 60}:{secs % 60:02d}",
                   "spectated": names[int(t // 6) % len(names)]}, {"scores": True})
        self.status = "Demo match"
