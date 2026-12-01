"""The post-game stats: read off Call of Duty's end-of-game scoreboard (the
CDL one: both teams' tables, KILLS/DEATHS, ASSISTS, NON-TRADED KILLS,
HIGHEST STREAK, DAMAGE, then the mode's own columns).

The screen is found by its layout: under each team's name a coloured line
right across the table (the team's colour), and grey lines down the table
between the names, the first columns and the mode's columns. The numbers
are read by matching each character against the game's own digits (in
glyphs.py, cut from a real screenshot): no text recognition needed, and no
trouble with lone digits. The names (players' and teams') are read with
Windows' text recognition when it's there; without it the players are
named from the in-game scoreboards, in order.

    python -m codhud.postgame screenshot.png     read a saved screenshot
"""

import difflib
import re
import threading
import time

import numpy as np

import os

from .config import WEB_DIR
from .glyphs import GLYPHS, H as GH, W as GW
from .log import log

# A real end-of-game scoreboard (Hardpoint), for the build's checks.
SAMPLE = os.path.join(WEB_DIR, "assets", "demo", "postgame.png")

# Where things are on a 1920x1080 picture.
TABLE_X = (200, 1820)       # the coloured line under a team's name spans this
DIVIDERS = (257, 670, 1213)  # the grey lines down the table
ROW_DY, ROW_STEP, ROWS = 34, 60, 4   # first row's middle below the line, between rows, rows per team
ROW_H = 40
# Each number's column: (field, left, right).
COLUMNS = (("kd", 676, 772), ("assists", 782, 876), ("ntk", 888, 982), ("streak", 994, 1088), ("damage", 1100, 1194))
NAME_X = (322, 664)          # the player's name (after the number in front of it)
TEAM_NAME = (196, 664, -46, -6)   # the team's name: x from, x to, y from/to the line
STATS = ("kills", "deaths", "assists", "damage", "ntk", "streak")
READ_EVERY = 1.0             # seconds between looks for the screen
STALE_AFTER = 60             # seconds of the caster HUD back up (the next game) before the stats stop going out


# --- finding the screen ------------------------------------------------------------

def find_lines(frame):
    """The tops of the coloured lines under the teams' names (y, top to
    bottom), where the grey lines run down the table below them."""
    f = frame.astype(np.int16)
    band = f[:, TABLE_X[0]:TABLE_X[1]:4]
    mean = band.mean(axis=1)
    flat = band.std(axis=1).max(axis=1) < 14
    out = []
    y = 20
    while y < f.shape[0] - 260:
        if flat[y] and flat[y + 1] and np.abs(mean[y] - mean[y - 6]).max() > 45 and np.abs(mean[y + 1] - mean[y + 8]).max() > 45 \
                and _dividers(f, y):
            out.append(y)
            y += ROW_STEP * ROWS
        else:
            y += 1
    return out


def _dividers(f, y):
    """The grey lines down the table under a line at y."""
    rows = f[y + 12:y + 12 + ROW_STEP * ROWS - 30].mean(axis=2)
    for d in DIVIDERS:
        x = d - 4 + int(rows[:, d - 4:d + 5].mean(axis=0).argmax())    # (a pixel or two either way)
        line = rows[:, x]
        side = (rows[:, x - 5] + rows[:, x + 5]) / 2
        if not ((line - side > 25).mean() > 0.85 and line.std() < 12):
            return False
    return True


def is_postgame(frame):
    return frame is not None and len(find_lines(frame)) >= 2


# --- reading the numbers ------------------------------------------------------------

def _gray(cell):
    return cell.astype(np.float32).mean(axis=2) if cell.ndim == 3 else cell.astype(np.float32)


def _ink(cell):
    """Light text on the table's dark background: True where it's ink."""
    g = _gray(cell)
    bg = float(np.median(g))
    return (g - bg) > max(45.0, (float(g.max()) - bg) * 0.4), g, bg


def segments(cell):
    """The pieces of text in a cell: [(x0, x1, y0, y1)], left to right (a
    piece can be two characters run together in a scaled picture)."""
    ink = _ink(cell)[0]
    cols = ink.sum(axis=0)
    out, start = [], None
    for x, c in enumerate(list(cols) + [0]):
        if c and start is None:
            start = x
        elif not c and start is not None:
            if ink[:, start:x].sum() >= 4:
                out.append(_box(ink, start, x))
            start = None
    return out


def _box(ink, x0, x1):
    ys = np.where(ink[:, x0:x1].any(axis=1))[0]
    return (x0, x1, int(ys[0]), int(ys[-1]) + 1) if len(ys) else (x0, x1, 0, 0)


def glyph(cell, seg):
    """A character cut out and scaled to the templates' size (0..1 ink)."""
    from PIL import Image
    x0, x1, y0, y1 = seg
    _, g, bg = _ink(cell)
    top = float(g[y0:y1, x0:x1].max()) - bg
    piece = np.clip((g[y0:y1, x0:x1] - bg) / max(60.0, top * 0.65), 0, 1)
    img = Image.fromarray((piece * 255).astype(np.uint8), "L").resize((GW, GH), Image.BILINEAR)
    return np.asarray(img, np.float32) / 255


def match(cell, seg, height):
    """(character, distance, margin): the template it looks most like, and
    how much further off the next most like character is (a small margin:
    it could be either)."""
    x0, x1, y0, y1 = seg
    if y1 - y0 < 2:
        return None, 9.0, 0.0
    g = glyph(cell, seg)
    aspect = (x1 - x0) / max(1, y1 - y0)
    tall = (y1 - y0) / max(1, height)
    per = {}
    for ch, looks in GLYPHS.items():
        per[ch] = min(float(np.abs(g - tmpl).mean()) + abs(aspect - t_aspect) * 0.4 + abs(tall - t_tall) * 0.6
                      for tmpl, t_aspect, t_tall in looks)
    ranked = sorted(per.items(), key=lambda kv: kv[1])
    return ranked[0][0], ranked[0][1], ranked[1][1] - ranked[0][1]


LIMIT = 0.25     # (how unlike the game's characters a piece can be and still count)
MARGIN_OK = 0.05  # (a character this much closer to one of the game's than to any other is surely it)


def split(cell, seg, height, ink):
    """A piece read as one or more characters: (text, worst distance,
    smallest margin). Two characters run together are cut where the ink is
    thinnest."""
    ch, d, margin = match(cell, seg, height)
    x0, x1 = seg[0], seg[1]
    if d <= LIMIT or x1 - x0 < height * 0.6:
        return (ch or "", d, margin)
    cols = ink[:, x0:x1].sum(axis=0)
    cuts = [x0] + [x0 + i for i in range(2, len(cols) - 1) if cols[i] <= max(1, cols.max() * 0.35)] + [x1]
    best = {0: ("", 0.0, 9.0)}
    for j in range(1, len(cuts)):
        for i in range(j):
            if i not in best or not (height * 0.15 <= cuts[j] - cuts[i] <= height * 0.9):
                continue
            c, dd, mm = match(cell, _box(ink, cuts[i], cuts[j]), height)
            if dd > LIMIT:
                continue
            text, worst, low = best[i]
            cand = (text + c, max(worst, dd), min(low, mm))
            if j not in best or (len(cand[0]), cand[1]) < (len(best[j][0]), best[j][1]):
                best[j] = cand
    return best.get(len(cuts) - 1, (ch or "", d, margin))


def read_cell(cell):
    """The number(s) in a cell as text ("17/10") and how sure (0..1): ("", 1)
    for an empty cell, (None, 0) when a character doesn't look like any of
    the game's."""
    segs = segments(cell)
    if not segs:
        return "", 1.0
    ink = _ink(cell)[0]
    height = max(s[3] - s[2] for s in segs)
    out, sure = "", 1.0
    for s in segs:
        if s[3] - s[2] < height * 0.3:
            continue     # (a speck)
        text, d, margin = split(cell, s, height, ink)
        if d > LIMIT:
            return None, 0.0
        out += text
        sure = min(sure, max(0.05, 1 - d / LIMIT) * min(1.0, max(0.15, margin / MARGIN_OK)))
    return out, sure


def read_text(cell):
    """The number(s) in a cell as text ("17/10"), or None when a character
    doesn't look like any of the game's."""
    return read_cell(cell)[0]


def number(text):
    return int(text) if text and text.isdigit() else None


NUMBERS = ("kills", "deaths", "assists", "damage", "ntk", "streak")
NEEDED = ("kills", "deaths", "assists", "damage")


def read_row(frame, y):
    """A player's numbers on the row whose middle is at y: {"kills", ...,
    "sure": {field: 0..1}}, None for an empty row, or {"error": ...} when one
    doesn't read (the numbers that did read are kept with it)."""
    top, bottom = y - ROW_H // 2, y + ROW_H // 2
    texts, sure = {}, {}
    for field, x0, x1 in COLUMNS:
        texts[field], sure[field] = read_cell(frame[top:bottom, x0:x1])
    if not any(texts.values()):
        return None
    m = re.fullmatch(r"(\d+)/(\d+)", texts["kd"] or "")
    row = {"kills": int(m.group(1)) if m else None, "deaths": int(m.group(2)) if m else None,
           **{k: number(texts[k]) for k in ("assists", "ntk", "streak", "damage")}}
    row["sure"] = {"kills": sure["kd"], "deaths": sure["kd"], **{k: sure[k] for k in ("assists", "ntk", "streak", "damage")}}
    for k in NUMBERS:
        if row[k] is None:
            row["sure"][k] = 0.0
    # The game's own rules: no more non-traded kills, nor a longer streak, than kills.
    for k in ("ntk", "streak"):
        if None not in (row[k], row["kills"]) and row[k] > row["kills"]:
            for f in (k, "kills"):
                row["sure"][f] *= 0.3
    bad = [k for k in NEEDED if row[k] is None]
    if bad:
        row["error"] = f"couldn't read {', '.join(bad)} ({texts})"
    return row


def problems(got):
    """Everything that doesn't add up in a reading: [(why, cells)] where
    cells are the (team, row, field) that could be the misread one.

    Every kill on one team is a death on the other (deaths can also be falls
    and suicides), so a team's kills are never more than the other team's
    deaths; a player never has more non-traded kills, nor a longer streak,
    than kills."""
    teams = (got or {}).get("teams") or []
    out = []
    for t, team in enumerate(teams):
        for r, p in enumerate(team["players"]):
            for k in ("ntk", "streak"):
                if None not in (p.get(k), p.get("kills")) and p[k] > p["kills"]:
                    out.append((f"{p.get('name') or 'a player'}'s {'non-traded kills' if k == 'ntk' else 'streak'} ({p[k]}) "
                                f"are more than their kills ({p['kills']})", [(t, r, k), (t, r, "kills")]))
            if (p.get("kills") or 0) > 150 or (p.get("deaths") or 0) > 150 or (p.get("damage") or 0) > 40000:
                out.append((f"a number too big to be right ({ {k: p.get(k) for k in NUMBERS} })",
                            [(t, r, k) for k in ("kills", "deaths", "damage")]))
    if len(teams) == 2 and all(t["players"] for t in teams):
        total = lambda t, k: sum(p.get(k) or 0 for p in t["players"])
        for a, b, which in ((0, 1, "top"), (1, 0, "bottom")):
            if total(teams[a], "kills") > total(teams[b], "deaths"):
                out.append((f"the {which} team's kills ({total(teams[a], 'kills')}) are more than the other team's deaths "
                            f"({total(teams[b], 'deaths')}): a number's misread",
                            [(a, r, "kills") for r in range(len(teams[a]["players"]))]
                            + [(b, r, "deaths") for r in range(len(teams[b]["players"]))]))
    return out


def check(got):
    """Does the reading add up? Returns why not, or None (see problems())."""
    found = problems(got)
    return found[0][0] if found else None


class ScoreboardSaver:
    """Keeps the end-of-game scoreboards the reader saw (the picture and what
    it read, or why not) in a folder, so every real one can become a test:
    copy a picture and its .json into tests/fixtures/scoreboards/ and fix the
    .json's numbers if they were misread."""

    KEEP = 200          # pictures kept (the oldest go first)
    EVERY = 20.0        # seconds between saves of the same kind of reading

    def __init__(self, folder):
        self.folder = folder
        self._at = {}

    def save(self, frame, got=None, error=None):
        kind = "error" if error else "read"
        now = time.time()
        if now - self._at.get(kind, 0) < self.EVERY:
            return None
        self._at[kind] = now
        try:
            import json
            from PIL import Image
            os.makedirs(self.folder, exist_ok=True)
            base = os.path.join(self.folder, time.strftime("%Y%m%d-%H%M%S", time.localtime(now))
                                + f"-{int(now * 1000) % 1000:03d}" + ("-error" if error else ""))
            Image.fromarray(frame[:, :, :3].astype(np.uint8)).save(base + ".png")
            with open(base + ".json", "w", encoding="utf-8") as f:
                json.dump({"read": got, "error": error}, f, indent=1)
            self._prune()
            return base
        except Exception as e:
            log(f"Couldn't keep the scoreboard picture: {e!r}", "warn")
            return None

    def _prune(self):
        pics = sorted(n for n in os.listdir(self.folder) if n.endswith(".png"))
        for n in pics[:-self.KEEP] if len(pics) > self.KEEP else []:
            for ext in (".png", ".json"):
                try:
                    os.remove(os.path.join(self.folder, n[:-4] + ext))
                except OSError:
                    pass


# --- reading the names --------------------------------------------------------------

def read_words(frame, box, ocr):
    """Text in a box (x0, y0, x1, y1) with Windows' text recognition, words in order."""
    from .names import ink
    x0, y0, x1, y1 = box
    cell = frame[y0:y1, x0:x1]
    text = " ".join(t for t, _, _ in sorted(ocr.words(ink(cell)), key=lambda w: w[1])).strip()
    if not text:
        # (a short name in a wide cell can go unread: again, cut to the text and bigger)
        light = np.where(_gray(cell) - float(np.median(_gray(cell))) > 70)
        if len(light[1]):
            cx0, cx1 = max(0, int(light[1].min()) - 10), min(cell.shape[1], int(light[1].max()) + 11)
            text = " ".join(t for t, _, _ in sorted(ocr.words(ink(cell[:, cx0:cx1], scale=4)), key=lambda w: w[1])).strip()
    return text


def scan(frame, ocr=None, names=True):
    """The post-game screen as far as it reads: {"teams": [top, bottom],
    "errors": [why]} where each team is {"name", "players": [{"name",
    "kills", ..., "sure": {field: 0..1}}]} (a number that didn't read is
    None); None when it isn't on screen. names=False: the numbers only."""
    from .names import clean_name
    lines = find_lines(frame)
    if len(lines) < 2:
        return None
    teams, errors = [], []
    for line in lines[:2]:
        name = ""
        if ocr and names:
            x0, x1, dy0, dy1 = TEAM_NAME
            name = read_words(frame, (x0, max(0, line + dy0), x1, line + dy1), ocr)
        players = []
        for k in range(ROWS):
            y = line + ROW_DY + k * ROW_STEP
            row = read_row(frame, y)
            if row is None:
                continue
            if "error" in row:
                errors.append(f"{'top' if not teams else 'bottom'} team, row {k + 1}: {row.pop('error')}")
            row["name"] = clean_name(read_words(frame, (NAME_X[0], y - ROW_H // 2, NAME_X[1], y + ROW_H // 2), ocr)) \
                if ocr and names else ""
            row["row"] = k
            players.append(row)
        teams.append({"name": re.sub(r"\s+", " ", name), "players": players})
    if not any(t["players"] for t in teams):
        errors.append("no players' numbers on the scoreboard")
    return {"teams": teams, "errors": errors}


def read(frame, ocr=None):
    """The post-game screen -> {"teams": [top, bottom]} where each team is
    {"name", "players": [{"name", "kills", "deaths", "assists", "damage",
    "ntk", "streak"}]}; None when it isn't on screen; raises ValueError when
    it is but doesn't read."""
    got = scan(frame, ocr)
    if got is None:
        return None
    if got["errors"]:
        raise ValueError(got["errors"][0])
    for t in got["teams"]:
        for p in t["players"]:
            p.pop("sure", None)
            p.pop("row", None)
    return {"teams": got["teams"]}


# --- many looks at the screen, one reading ----------------------------------------------

class Tally:
    """The readings of one end-of-game scoreboard over many pictures: each
    number (and name) voted on, a vote counting for as sure as its read was.
    A number misread in one picture (the screen sliding in, a compressed or
    scaled frame, a character that could be either) is outvoted by the
    others; what's left that doesn't add up (problems()) is put right with
    the next most voted number where that makes it add up."""

    def __init__(self):
        self.votes = {}       # (team, row, field) -> {value: weight}
        self.frames = 0
        self.best = None      # (how sure, frame): the clearest picture, kept for the tests folder
        self.seen = {}        # (team, row on screen) -> looks it was in

    def add(self, got, frame=None):
        self.frames += 1
        sure_all = []
        for t, team in enumerate(got["teams"][:2]):
            self._vote((t, None, "name"), team.get("name"), 1.0)
            for i, p in enumerate(team["players"]):
                r = p.get("row", i)
                self.seen[(t, r)] = self.seen.get((t, r), 0) + 1
                self._vote((t, r, "name"), p.get("name"), 1.0)
                for f in NUMBERS:
                    w = (p.get("sure") or {}).get(f, 1.0)
                    sure_all.append(w if p.get(f) is not None else 0.0)
                    if p.get(f) is not None:
                        self._vote((t, r, f), p[f], max(0.05, w))
        sure = sum(sure_all) / len(sure_all) if sure_all else 0.0
        if frame is not None and (self.best is None or sure >= self.best[0]):
            self.best = (sure, frame)

    def _vote(self, key, value, weight):
        if value in (None, ""):
            return
        box = self.votes.setdefault(key, {})
        box[value] = box.get(value, 0.0) + weight

    def ranked(self, key):
        """[(value, weight)], most voted first."""
        return sorted((self.votes.get(key) or {}).items(), key=lambda kv: -kv[1])

    def rows(self, t):
        """The team's rows on screen (in most of the looks), top to bottom."""
        return sorted(r for (tt, r), n in self.seen.items() if tt == t and n * 2 >= self.frames)

    def names_known(self):
        """Every name read the same at least twice (so no need to read them again)."""
        keys = [(t, None, "name") for t in range(2)] + [(t, r, "name") for t in range(2) for r in self.rows(t)]
        return self.frames >= 2 and all((self.ranked(k) or [(None, 0)])[0][1] >= 2 for k in keys)

    def agreement(self, got):
        """How much of a reading (0..1) agrees with what's been voted so far."""
        same = total = 0
        for t, team in enumerate(got["teams"][:2]):
            for i, p in enumerate(team["players"]):
                r = p.get("row", i)
                for f in NUMBERS:
                    top = self.ranked((t, r, f))
                    if p.get(f) is None or not top:
                        continue
                    total += 1
                    same += p[f] == top[0][0]
        return same / total if total else 0.0

    def unsure(self, picked):
        """The numbers not voted clearly: [(team, row, field)]."""
        out = []
        for t, team in enumerate(picked["teams"]):
            for i, p in enumerate(team["players"]):
                for f in NUMBERS:
                    votes = dict(self.ranked((t, p.get("row", i), f)))
                    lead = votes.pop(p.get(f), 0.0)
                    second = max(votes.values(), default=0.0)
                    if lead < 1.2 or lead < 2 * second:
                        out.append((t, i, f))
        return out

    def result(self):
        """The most voted reading, put right where it doesn't add up:
        ({"teams": [...]}, [problems left], [unsure numbers])."""
        teams = []
        for t in range(2):
            players = []
            for r in self.rows(t):
                p = {"name": (self.ranked((t, r, "name")) or [("", 0)])[0][0], "row": r}
                for f in NUMBERS:
                    top = self.ranked((t, r, f))
                    p[f] = top[0][0] if top else None
                players.append(p)
            teams.append({"name": (self.ranked((t, None, "name")) or [("", 0)])[0][0], "players": players})
        picked = {"teams": teams}
        self._put_right(picked)
        missing = [f"{('top', 'bottom')[t]} team, row {p['row'] + 1}: no {f} yet" for t, team in enumerate(teams)
                   for p in team["players"] for f in NEEDED if p[f] is None]
        if not any(team["players"] for team in teams):
            missing.append("no players' numbers on the scoreboard")
        wrong, unsure = missing + [why for why, _ in problems(picked)], self.unsure(picked)
        for team in teams:
            for p in team["players"]:
                p.pop("row", None)
        return picked, wrong, unsure

    def _put_right(self, picked, tries=6):
        """Where the reading doesn't add up, the one number whose next most
        voted value makes it add up (losing the fewest votes) is changed."""
        for _ in range(tries):
            found = problems(picked)
            if not found:
                return
            before = len(found)
            best = None
            for _, cells in found:
                for t, r, f in cells:
                    ranked = self.ranked((t, picked["teams"][t]["players"][r].get("row", r), f))
                    if len(ranked) < 2:
                        continue
                    now = picked["teams"][t]["players"][r][f]
                    lead = dict(ranked).get(now, 0.0)
                    for value, w in ranked:
                        if value == now:
                            continue
                        picked["teams"][t]["players"][r][f] = value
                        left = len(problems(picked))
                        picked["teams"][t]["players"][r][f] = now
                        if left < before and (best is None or (left, lead - w) < best[0]):
                            best = ((left, lead - w), t, r, f, value)
            if best is None:
                return
            _, t, r, f, value = best
            log(f"Post-game stats: {('top', 'bottom')[t]} team, player {r + 1}'s {f} "
                f"{picked['teams'][t]['players'][r][f]} -> {value} (so the numbers add up)")
            picked["teams"][t]["players"][r][f] = value


# --- whose side ----------------------------------------------------------------------

def _team_key(name):
    return re.sub(r"[^a-z0-9]", "", str(name or "").lower())


def name_likeness(a, b):
    a, b = _team_key(a), _team_key(b)
    if not a or not b:
        return 0.0
    if a in b or b in a:
        return 1.0
    return difflib.SequenceMatcher(None, a, b).ratio()


def sides(teams, match, live_names):
    """Which side (left, right) the top table is: by the teams' names, else
    by the players' names (the in-game scoreboards: left team first), else
    the top one is the left team."""
    from .names import same_player
    top, bottom = teams[0], teams[1]
    straight = name_likeness(top["name"], match["left"].get("name")) + name_likeness(bottom["name"], match["right"].get("name"))
    crossed = name_likeness(top["name"], match["right"].get("name")) + name_likeness(bottom["name"], match["left"].get("name"))
    if abs(straight - crossed) >= 0.3:
        return ("left", "right") if straight > crossed else ("right", "left")
    left, right = [n for n in live_names[:4] if n], [n for n in live_names[4:8] if n]

    def hits(team, names):
        return sum(any(same_player(p["name"], n) for n in names) for p in team["players"] if p["name"])
    straight = hits(top, left) + hits(bottom, right)
    crossed = hits(top, right) + hits(bottom, left)
    return ("right", "left") if crossed > straight else ("left", "right")


def assign(result, match, live_names):
    """The read screen with each table on its side, players without a name
    read named from the in-game scoreboards in order: {"left": team, "right": team}."""
    order = sides(result["teams"], match, live_names)
    out = {}
    for team, side in zip(result["teams"], order):
        names = live_names[:4] if side == "left" else live_names[4:8]
        players = [dict(p, name=p["name"] or (names[i] if i < len(names) else "")) for i, p in enumerate(team["players"])]
        out[side] = {"name": team["name"], "players": players}
    return out


# --- watching for the screen ----------------------------------------------------------

class PostgameReader:
    """Looks at the scanner's picture every second while the caster HUD is
    away. Every look at the end-of-game scoreboard is a vote (Tally): the
    stats go out once every number's been read the same enough times and
    they add up, and are put right if later looks outvote a number, for as
    long as the screen's up."""

    SETTLED_LOOKS = 2       # looks before the stats can go out (when every number's voted clearly)
    UNSURE_LOOKS = 6        # looks before they go out anyway (some number not clearly voted)
    NEW_GAME = 0.7          # a look agreeing with less than this much of the votes is another scoreboard...
    GONE_AFTER = 20         # ...as is one after this many seconds of the screen away (or the HUD back)

    def __init__(self, on_read=None, saver=None):
        self.saver = saver      # (ScoreboardSaver: keeps the scoreboards seen, for tests)
        self.result = None      # {"at", "from", "left", "right", "stale", "looks", "unsure"}
        self.status = "Waiting for the end-of-game scoreboard"
        self.on_read = on_read
        self.tally = None       # (the votes for the scoreboard on screen)
        self._pending = None    # (a different scoreboard: replaces the tally once seen twice)
        self._seen_at = 0.0
        self._saved = None
        self._hud_on_since = None
        self._stop = threading.Event()
        self._lock = threading.Lock()

    def info(self):
        with self._lock:
            return {"status": self.status, "result": self.result}

    def start(self, scanner, config):
        threading.Thread(target=self._run, args=(scanner, config), daemon=True, name="postgame").start()
        return self

    def stop(self):
        self._stop.set()

    def clear(self):
        with self._lock:
            self.result, self.tally, self._pending = None, None, None
            self.status = "Cleared: waiting for the end-of-game scoreboard"
        log("Post-game stats cleared")

    def swap(self):
        with self._lock:
            if self.result:
                self.result = dict(self.result, left=self.result["right"], right=self.result["left"])
        log("Post-game stats: teams swapped")

    def _run(self, scanner, config):
        while not self._stop.wait(READ_EVERY):
            cfg = config.get()
            if not cfg["postgame"].get("enabled", True):
                continue
            hud = scanner.hub.state.get("hud")
            now = time.time()
            if hud == "on":
                self._hud_on_since = self._hud_on_since or now
                with self._lock:
                    if now - self._hud_on_since > self.GONE_AFTER:
                        self.tally = self._pending = None
                    if self.result and not self.result["stale"] and now - self._hud_on_since > STALE_AFTER:
                        self.result["stale"] = True
                        self.status = "Next game started: the last game's stats stay on the GFX Engine"
                continue
            self._hud_on_since = None
            frame = scanner.postgame_frame() if hasattr(scanner, "postgame_frame") else scanner.frame
            if frame is None:
                continue
            try:
                self.look(frame, cfg, scanner.names, now)
            except Exception as e:     # (keep going: the next picture may read)
                self.status = f"Read error: {e}"

    def look(self, frame, cfg, names, now=None):
        now = time.time() if now is None else now
        ocr = names._ocr if names.available() else None
        if self.tally and now - self._seen_at > self.GONE_AFTER:
            self.tally = self._pending = None      # (the screen's been away: the next one is another game's)
        tally = self.tally
        got = scan(frame, ocr, names=not (tally and tally.names_known()))
        if got is None:
            return
        self._seen_at = now
        if not any(t["players"] for t in got["teams"]):
            self.status = f"Scoreboard on screen but not read: {got['errors'][0]}"
            if self.saver:
                self.saver.save(frame, error=got["errors"][0])
            return
        if tally is None:
            tally = self.tally = Tally()
        elif tally.frames >= 2 and tally.agreement(got) < self.NEW_GAME:
            # Not the scoreboard voted on: a new one once it's seen twice (else one bad look).
            if self._pending and self._pending.agreement(got) >= self.NEW_GAME:
                tally = self.tally = self._pending
                self._pending = None
                log("Post-game stats: a different scoreboard on screen, reading it from scratch")
            else:
                self._pending = Tally()
                self._pending.add(got, frame)
                return
        self._pending = None
        tally.add(got, frame)
        picked, wrong, unsure = tally.result()
        if wrong:
            self.status = f"Scoreboard on screen, {tally.frames} looks, not read yet: {wrong[0]}"
            if self.saver and tally.frames in (3, 10):
                self.saver.save(frame, got=picked, error=wrong[0])
            return
        if tally.frames < self.SETTLED_LOOKS or (unsure and tally.frames < self.UNSURE_LOOKS):
            self.status = f"Reading the scoreboard ({tally.frames} looks)"
            return
        live = names.info()["names"]
        sided = assign(picked, cfg["match"], live)
        if self.result and not self.result["stale"] and all(self.result[s] == sided[s] for s in ("left", "right")):
            with self._lock:
                self.result["looks"], self.result["unsure"] = tally.frames, len(unsure)
            return
        if self.saver and tally.best is not None and self._saved is not tally:
            self._saved = tally
            self.saver.save(tally.best[1], got=picked)
        self.take(sided, "the game", looks=tally.frames, unsure=len(unsure))

    def take(self, sided, source, looks=1, unsure=0):
        with self._lock:
            self.result = {"at": time.time(), "from": source, "stale": False, "looks": looks, "unsure": unsure, **sided}
            n = sum(len(sided[s]["players"]) for s in ("left", "right"))
            how = f" ({looks} looks{f', {unsure} number(s) not clear' if unsure else ''})" if looks > 1 else ""
            self.status = f"Read {n} players' stats from {source} at {time.strftime('%H:%M')}{how}"
        log(f"Post-game stats read from {source}: " + "; ".join(
            f"{sided[s]['name'] or s}: " + ", ".join(f"{p['name'] or '?'} {p['kills']}/{p['deaths']}/{p['assists']} {p['damage']}"
                                                 for p in sided[s]["players"]) for s in ("left", "right")))
        if self.on_read:
            self.on_read()


def load_picture(data):
    """Picture bytes (a screenshot) -> a 1920x1080 frame."""
    import io
    from PIL import Image
    from .capture import smooth_reference
    return smooth_reference(Image.open(io.BytesIO(data)))


def main():
    import sys
    from PIL import Image
    from .capture import smooth_reference as to_reference
    from .names import WindowsOcr
    try:
        ocr = WindowsOcr()
    except Exception as e:
        ocr = None
        print(f"(no text recognition: {e})")
    for path in sys.argv[1:]:
        got = read(to_reference(Image.open(path)), ocr)
        print(path)
        for team in (got or {}).get("teams") or []:
            print(f"  {team['name']}")
            for p in team["players"]:
                print(f"    {p['name']:<20} K {p['kills']:>3}  D {p['deaths']:>3}  A {p['assists']:>3}  DMG {p['damage']:>5}"
                      f"  NTK {p['ntk']}  streak {p['streak']}")


if __name__ == "__main__":
    main()
