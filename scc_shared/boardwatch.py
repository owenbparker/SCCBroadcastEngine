"""Watching the game's picture for its scoreboard (Tab, or the end of the
match), so the post-game stats fill in by themselves.

Every few seconds the game's picture is looked at; when a scoreboard is on
it, it's read. The same numbers read twice in a row are taken (a read made
mid-change, or a misread, isn't), and the same reading isn't taken twice.

    BoardWatch(grab, read, take, enabled).start()

grab() -> (picture or None, status); read(picture) -> {"teams": [[...], [...]]}
(empty teams: no scoreboard on it); take(teams) puts the stats in, returns
a line for the status. enabled() is checked each time.
"""

import json
import threading
import time


def signature(teams):
    """What has to match between two reads."""
    return json.dumps(teams, sort_keys=True, default=str)


def enough(teams, per_team=3):
    """Both tables found, with at least per_team players each."""
    return len(teams) >= 2 and all(len(t) >= per_team for t in teams[:2])


class BoardWatch:
    def __init__(self, grab, read, take, enabled, every=3.0, log=None, per_team=3):
        self.grab, self.read, self.take, self.enabled = grab, read, take, enabled
        self.every = every
        self.per_team = per_team
        self.log = log or (lambda *a, **k: None)
        self.status = "Off"
        self.last_at = 0.0          # when stats were last taken
        self._last = None           # (the previous read's signature)
        self._taken = None          # (the last signature taken)
        self._stop = threading.Event()

    def info(self):
        return {"status": self.status, "taken_at": self.last_at}

    def start(self):
        threading.Thread(target=self._run, daemon=True, name="scoreboard-watch").start()
        return self

    def stop(self):
        self._stop.set()

    def _run(self):
        while not self._stop.wait(self.every):
            try:
                if not self.enabled():
                    self.status, self._last = "Off", None
                    continue
                self.step()
            except Exception as e:      # (keep watching: the next picture may read)
                self.status = f"Read error: {e!r}"
                self._last = None

    def step(self, picture=None):
        """One look (picture: this one, else grab()). Returns True if stats were taken."""
        status = ""
        if picture is None:
            picture, status = self.grab()
            if picture is None:
                self.status, self._last = status or "No picture of the game", None
                return False
        teams = (self.read(picture) or {}).get("teams") or []
        if not enough(teams, self.per_team):
            self.status = "Watching for the scoreboard" + (f" ({status})" if status else "")
            self._last = None
            return False
        sig = signature(teams)
        if sig != self._last:
            self._last = sig
            self.status = "Scoreboard on screen: checking it"
            return False
        if sig == self._taken:
            self.status = "Scoreboard read (nothing new)"
            return False
        self._taken = sig
        self.last_at = time.time()
        line = self.take(teams) or "Stats read off the scoreboard"
        self.status = line
        self.log(line)
        return True
