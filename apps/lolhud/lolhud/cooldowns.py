"""Summoner spell and ultimate cooldowns, and Mega Gnar, off the spectator
side bars.

Riot's live game data has no cooldowns (and nothing about Gnar's form) for
anyone, so they come off the screen like health and mana (sidebar.py reads
the raw pictures). On cooldown the game darkens a spell's picture and
uncovers it again clockwise from 12 o'clock as the cooldown runs out, so:

- each picture is cut into SECTORS slices round its middle;
- the brightest each slice has been while that spell was up is kept as its
  "ready" look (a new spell - Teleport turning into Unleashed Teleport -
  starts again);
- a slice much darker than its ready look is still covered; the covered
  slices run from some angle round to 12 o'clock, and how far round they
  start is how much of the cooldown is left.

A picture already dark the first time it's seen (the HUD started while the
spell was down) is caught by comparing it with the spell's own picture from
Data Dragon. Seconds left are worked out from how fast the cover shrinks.

Gnar's portrait is compared with his small form's, taken in the first
minute and a half (or with the default Gnar / Mega Gnar pictures when the
HUD started later).
"""

import io
import threading
import time
import urllib.request

from .sidebar import SECTORS

DIM = 0.6            # a slice below this share of its ready brightness is covered
REF_DIM = 0.6        # a whole picture below this share of Data Dragon's is down
GNAR_REFS = {
    "mini": "https://ddragon.leagueoflegends.com/cdn/{v}/img/champion/Gnar.png",
    "mega": "https://raw.communitydragon.org/latest/game/assets/characters/gnarbig/hud/gnarbig_square.png",
}


class Refs:
    """Pictures from the web, fetched once in the background."""

    def __init__(self):
        self.images, self._asked = {}, set()

    def get(self, url):
        if not url:
            return None
        if url in self.images:
            return self.images[url]
        if url not in self._asked:
            self._asked.add(url)
            threading.Thread(target=self._fetch, args=(url,), daemon=True).start()
        return None

    def _fetch(self, url):
        try:
            from PIL import Image
            with urllib.request.urlopen(url, timeout=10) as r:
                self.images[url] = Image.open(io.BytesIO(r.read())).convert("RGB")
        except Exception:
            self.images[url] = None

    def mean(self, url, round_=False):
        """Mean brightness of the middle of a picture (as sidebar.sectors sees it)."""
        img = self.get(url)
        if img is None:
            return None
        key = ("mean", url, round_)
        if key not in self.images:
            from .sidebar import ICONS, sectors
            small = img.resize((40, 40))
            vals = sectors(small.load(), 20, 20, 20 * 0.85, round_=round_, inner=ICONS["inner"])
            self.images[key] = sum(vals) / len(vals)
        return self.images[key]

    def grid(self, url):
        """The picture's colours on sidebar.face's grid (upper part of a portrait)."""
        img = self.get(url)
        if img is None:
            return None
        key = ("grid", url)
        if key not in self.images:
            from .sidebar import face
            # The side bar shows the portrait's 34-68 x 163-184 of a 31-70 x 160-199 frame.
            w, h = img.size
            crop = img.crop((round(w * 3 / 39), round(h * 3 / 39), round(w * 37 / 39), round(h * 24 / 39)))
            crop = crop.resize((34, 21))
            self.images[key] = face(crop.load(), (0, 0, 34, 21), "blue", 34, 1.0)
        return self.images[key]


def _boundary(dim):
    """Where the covered slices start (0..n): the covered part runs from there
    to 12 o'clock. Picks the cut that fits the most slices."""
    n = len(dim)
    best, best_cost = n, None
    for f in range(n + 1):
        cost = sum(1 for k in range(f) if dim[k]) + sum(1 for k in range(f, n) if not dim[k])
        if best_cost is None or cost < best_cost:
            best, best_cost = f, cost
    return best


class CooldownTracker:
    def __init__(self):
        self.refs = Refs()
        self.reset()

    def reset(self):
        self.ready = {}     # (who, slot, icon url) -> ready brightness of each slice
        self.history = {}   # (who, slot) -> [(time, left)] since the cooldown started
        self.faces = {}     # who -> {"mini": grid, "mega": grid}
        self.forms = {}     # who -> (form, votes)
        self.last = {}      # (who, slot) -> ((read time, url), answer)

    def cooldown(self, who, slot, url, slices, at=None, round_=False):
        """{"left": 0-1 of the cooldown left, "secs": seconds or None}, or
        None when it's up (or can't be told)."""
        if not slices or len(slices) != SECTORS or not url:
            return None
        at = time.time() if at is None else at
        memo = self.last.get((who, slot))
        if memo and memo[0] == (at, url):
            return memo[1]     # the same read again (the state is rebuilt more often than the screen's read)
        out = self._cooldown(who, slot, url, slices, at, round_)
        self.last[(who, slot)] = ((at, url), out)
        return out

    def _cooldown(self, who, slot, url, slices, at, round_):
        key = (who, slot, url)
        mean = sum(slices) / len(slices)
        ref = self.refs.mean(url, round_)
        down = ref is not None and mean < REF_DIM * ref
        base = self.ready.get(key)
        if base is None:
            if down:
                return self._track(who, slot, 1.0, at)   # down since before we looked
            base = list(slices)
        base = [max(b, v) for b, v in zip(base, slices)]
        self.ready[key] = base
        if down and sum(base) / len(base) < REF_DIM * ref:
            return self._track(who, slot, 1.0, at)       # never seen it up yet
        dim = [b > 12 and v < DIM * b for b, v in zip(base, slices)]
        left = (SECTORS - _boundary(dim)) / SECTORS
        if left < 1.5 / SECTORS:
            self.history.pop((who, slot), None)
            return None
        return self._track(who, slot, left, at)

    def _track(self, who, slot, left, at):
        h = self.history.setdefault((who, slot), [])
        if h and left > h[-1][1] + 0.2:
            h.clear()          # used again
        h.append((at, left))
        del h[:-40]
        secs = None
        first = next((p for p in h if p[1] < 0.999), None)   # rate only once the cover moves
        if first and at - first[0] >= 2 and first[1] - left > 0.03:
            rate = (first[1] - left) / (at - first[0])
            secs = max(1, min(999, round(left / rate)))
        return {"left": round(left, 3), "secs": secs}

    def form(self, who, champion, grid, game_time, dead, version="16.24.1"):
        """"mega" while Gnar is big, else None."""
        if champion != "Gnar" or not grid or dead:
            return self.forms.get(who, (None, 0))[0] if champion == "Gnar" else None
        known = self.faces.setdefault(who, {})
        if game_time < 90:
            known["mini"] = grid             # always small at the start
        mini = known.get("mini") or self.refs.grid(GNAR_REFS["mini"].format(v=version))
        mega = known.get("mega") or self.refs.grid(GNAR_REFS["mega"])
        if not mini:
            return None
        d_mini = _dist(grid, mini)
        if mega:
            big = _dist(grid, mega) < d_mini
        else:
            big = d_mini > 45
        if big and "mini" in known and d_mini > 45:
            known["mega"] = grid            # his own skin's big look, from now on
        form, votes = self.forms.get(who, (None, 0))
        now = "mega" if big else None
        if now == form:
            votes = 0
        else:
            votes += 1
            if votes >= 2:                   # two reads in a row before it flips
                form, votes = now, 0
        self.forms[who] = (form, votes)
        return form


def _dist(a, b):
    return sum(abs(x - y) for x, y in zip(a, b)) / max(1, len(a))
