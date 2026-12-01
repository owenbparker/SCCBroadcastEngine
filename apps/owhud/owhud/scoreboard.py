"""Reads the post-game stats off a screenshot of Overwatch's scoreboard.

The Stats page takes a screenshot (dropped, pasted or picked): its text is
read with Windows' built-in text recognition (Windows.Media.Ocr, nothing
extra to install). That finds the players' rows by their names, but it skips
short numbers standing on their own ("0", "5"), so each row's numbers are
then cut out of the picture one by one and read again in a made-up line of
words ("max 5 max 0 max 11,234 ..."), where they're read well. Two tables
(or a table either side of the screen) are the two teams.

Windows only; elsewhere the stats are typed in.

    python -m owhud.scoreboard screenshot.png    read a saved screenshot
"""

import io
import os
import re
import statistics
import sys

# (the reading itself is shared with the R6 HUD: scc_shared/ocrtable.py)
from scc_shared import ocrtable
from scc_shared.ocrtable import (MAX_SIDE, WindowsOcr, _candidates, _DIGITS, _junk, _lines, _split_rows,  # noqa: F401
                                 _tokens, blobs, compose, debug, image_rows, number, ocr_words, pieces, read_number)

from .config import WEB_DIR

ocrtable.FONT = ocrtable.FONT or os.path.join(WEB_DIR, "fonts", "Inter.ttf")

COLS = ("kills", "assists", "deaths", "damage", "healing")
HEADERS = {"E": "kills", "A": "assists", "D": "deaths", "DMG": "damage", "H": "healing"}


def rows_of(words):
    """[{"name", "y", "x", "nums": [(value, x_centre)]}] for each line that
    looks like a player's (a name and at least 4 numbers), and the header
    lines ("E A D DMG H MIT") as {"header": {col: x_centre}}."""
    if not words:
        return []
    tall = statistics.median(w[4] for w in words) or 1
    out = []
    for line in _lines(words):
        for part in _split_rows(line, tall):
            toks = _tokens(part)
            labels = {HEADERS[t[0].upper()]: t[1] + t[3] / 2 for t in toks if t[0].upper() in HEADERS}
            if len(labels) >= 4:
                out.append({"header": labels, "y": line["y"], "x": toks[0][1]})
                continue
            while toks and number(toks[0][0]) is not None:
                toks = toks[1:]       # (a number before the name: the ultimate charge)
            nums = [(number(t[0]), t[1] + t[3] / 2) for t in toks if number(t[0]) is not None]
            first = next((i for i, t in enumerate(toks) if number(t[0]) is not None), len(toks))
            name = " ".join(t[0] for t in toks[:first] if not t[0].endswith("%")).strip()   # (not an ult charge)
            if len(nums) >= 4 and name:
                out.append({"name": name, "y": line["y"], "x": toks[0][1], "nums": nums})
    return out


def _columns(rows, header):
    """Each stat's x: from the header if there is one, else from the rows
    with the most numbers (E A D DMG H, then MIT)."""
    if header and len(header) == len(COLS):
        return header
    # The columns the rows' numbers line up in (there can be others: icons
    # read as numbers, MIT); DMG is the one with the biggest numbers that has
    # three columns to its left (E A D) and one to its right (H).
    pts = sorted((x, v) for r in rows for v, x in r["nums"] if v is not None)
    clusters = []
    for x, v in pts:
        if clusters and x - clusters[-1][-1][0] < 20:
            clusters[-1].append((x, v))
        else:
            clusters.append([(x, v)])
    keep = [c for c in clusters if len(c) >= max(2, len(rows) // 2)]
    xs = [statistics.median(x for x, v in c) for c in keep]
    if len(keep) >= len(COLS):
        options = range(3, len(keep) - 1)
        if header and "damage" in header:
            d = min(options, key=lambda i: abs(xs[i] - header["damage"]))
        else:
            d = max(options, key=lambda i: statistics.median(v for x, v in keep[i]))
        return dict(zip(COLS, xs[d - 3:d + 2]))
    counts = [len(r["nums"]) for r in rows]
    most = max(set(counts), key=lambda c: (counts.count(c), c))
    full = [r for r in rows if len(r["nums"]) == most]
    xs = [statistics.median(r["nums"][i][1] for r in full) for i in range(most)]
    cols = dict(zip(COLS, xs))
    cols.update(header or {})
    return cols


def _values(row, cols):
    """The row's numbers by stat, each to the nearest column (None: not read)."""
    xs = sorted(cols.values())
    gap = min((b - a for a, b in zip(xs, xs[1:])), default=200)
    out = dict.fromkeys(COLS)
    for value, x in row["nums"]:
        if value is None:
            continue
        col, cx = min(cols.items(), key=lambda c: abs(c[1] - x))
        if abs(cx - x) < gap * 0.6 and out[col] is None:
            out[col] = value
    return out


def parse(words, width, rows=None):
    """The players on a scoreboard: {"teams": [[player, ...], [player, ...]]},
    each player {"name", "kills"... (None if it couldn't be read)}. The first
    team is the table at the top (or on the left). rows: the rows read from
    the picture (else they're the lines of words with numbers)."""
    found = rows_of(words)
    if rows is not None:
        found = [r for r in found if "header" in r] + rows
    rows = [r for r in found if "nums" in r]
    if not rows:
        return {"teams": [[], []]}
    heads = [r for r in found if "header" in r]
    # Two tables: side by side (the rows start far apart), or one under the other.
    xs = sorted(r["x"] for r in rows)
    split_x = next((b for a, b in zip(xs, xs[1:]) if b - a > width * 0.25), None)
    if split_x is not None:
        groups = [[r for r in rows if r["x"] < split_x], [r for r in rows if r["x"] >= split_x]]
        heads_of = [[h for h in heads if h["x"] < split_x], [h for h in heads if h["x"] >= split_x]]
    else:
        rows.sort(key=lambda r: r["y"])
        second = sorted(h["y"] for h in heads)[1:2]
        if second and any(r["y"] < second[0] for r in rows) and any(r["y"] > second[0] for r in rows):
            groups = [[r for r in rows if r["y"] < second[0]], [r for r in rows if r["y"] > second[0]]]
        else:
            groups = [rows[:5], rows[5:]]
        heads_of = [heads, heads]
    teams = []
    for group, hs in zip(groups, heads_of):
        group = sorted(group, key=lambda r: r["y"])[:5]
        if not group:
            teams.append([])
            continue
        cols = _columns(group, hs[0]["header"] if hs else None)
        teams.append([dict(name=r["name"], **_values(r, cols)) for r in group])
    return {"teams": teams}


def read(image):
    """A screenshot (a PIL image) -> parse()'s result."""
    debug.clear()
    words = ocr_words(image)
    return parse(words, image.width, image_rows(image, words))


def read_screen(image):
    """The game's picture -> parse()'s result, or no teams when there's no
    scoreboard on it (a quick look first: the full reading only when at least
    6 lines look like players' rows)."""
    if ocrtable.board_rows(ocrtable.quick_words(image)) < 6:
        return {"teams": [[], []]}
    return read(image)


def read_bytes(data):
    from PIL import Image
    return read(Image.open(io.BytesIO(data)).convert("RGB"))


def _key(name):
    return re.sub(r"[^a-z0-9]", "", str(name).lower().translate(str.maketrans("015", "ois")))


def merge(current, teams):
    """The HUD's stats with a screenshot's read in: {"left": [...], "right": [...]},
    and which team on the screenshot went to which side.

    The screenshot's teams go to the sides whose players' names they match
    (else top/left team -> left). A player goes to the row with their name,
    or the first row without a match; a number that couldn't be read keeps
    what was there."""
    def score(team, players):
        names = {_key(p["name"]) for p in players if p["name"]}
        return sum(1 for p in team if _key(p["name"]) in names)

    a, b = (teams + [[], []])[:2]
    swap = score(a, current["right"]) + score(b, current["left"]) > score(a, current["left"]) + score(b, current["right"])
    by_side = {"left": b if swap else a, "right": a if swap else b}
    out, missing = {}, []
    for side, team in by_side.items():
        rows = [dict(p) for p in current[side]]
        if not team:
            out[side] = rows
            continue
        free = list(range(len(rows)))
        place = {}
        for i, p in enumerate(team):
            j = next((j for j in free if rows[j]["name"] and _key(rows[j]["name"]) == _key(p["name"])), None)
            if j is not None:
                place[i] = j
                free.remove(j)
        for i, p in enumerate(team):
            if i not in place and free:
                # (a slot nobody's name matched: keep its typed name only if empty)
                j = next((j for j in free if not rows[j]["name"]), free[0])
                place[i] = j
                free.remove(j)
                rows[j]["name"], rows[j]["hero"] = p["name"], ""
        for i, j in place.items():
            if team[i].get("hero"):
                rows[j]["hero"] = team[i]["hero"]
            for k in COLS:
                if team[i][k] is None:
                    missing.append(f"{rows[j]['name']} {k}")
                else:
                    rows[j][k] = team[i][k]
        out[side] = rows
    return out, {"swapped": swap, "players": sum(len(t) for t in by_side.values()), "missing": missing}


SAMPLE = [[("SAINT ONE", 22, 5, 6, 11234, 300, 4021), ("Saint2", 10, 0, 4, 5000, 9800, 0), ("Saint3", 1, 2, 3, 400, 0, 0),
           ("Saint4", 0, 0, 0, 0, 0, 0), ("Saint5", 3, 3, 3, 3, 3, 3)],
          [("HOUND", 7, 8, 9, 12000, 0, 100), ("Hound2", 1, 1, 1, 1, 1, 1), ("Hound3", 15, 4, 2, 9876, 120, 5555),
           ("Hound4", 0, 12, 1, 2345, 15678, 0), ("Hound5", 4, 4, 4, 4444, 4, 44)]]


def sample(fonts):
    """A made-up scoreboard laid out like Overwatch's Tab screen (fonts: the
    HUD's fonts folder): the build reads it to check the text recognition
    works. Each row: portrait, ultimate charge, name (and a title under some),
    role icon, E A D DMG H MIT, report button."""
    from PIL import Image, ImageDraw, ImageFont
    img = Image.new("RGB", (1920, 1080), (40, 22, 18))
    d = ImageDraw.Draw(img)
    name_font = ImageFont.truetype(os.path.join(fonts, "SairaCondensed-Bold.ttf"), 28)
    stat = ImageFont.truetype(os.path.join(fonts, "Inter.ttf"), 17)
    title = ImageFont.truetype(os.path.join(fonts, "Inter.ttf"), 15)
    cols = (940, 991, 1041, 1122, 1213, 1305)
    d.rectangle((530, 157, 1390, 188), fill=(225, 225, 228))
    for label, x in zip(("E", "A", "D", "DMG", "H", "MIT"), cols):
        d.text((x, 172), label, font=stat, fill=(40, 40, 50), anchor="mm")
    for t, team in enumerate(SAMPLE):
        for i, (name, *nums) in enumerate(team):
            y = (221 if t == 0 else 627) + i * 66
            colour = (30, 120, 190) if t == 0 else (160, 30, 50)
            d.rectangle((530, y - 32, 1390, y + 32), fill=colour)
            d.rectangle((916, y - 32, 1066, y + 32), fill=tuple(c * 85 // 100 for c in colour))
            d.rectangle((1354, y - 32, 1390, y + 32), fill=tuple(c * 70 // 100 for c in colour))
            d.rectangle((558, y - 32, 620, y + 32), fill=(200, 160, 120))           # (the hero's portrait)
            d.ellipse((631, y - 16, 663, y + 16), outline=(255, 255, 255), width=2)
            d.text((647, y), "0", font=stat, fill=(255, 255, 255), anchor="mm")     # (ultimate charge)
            d.text((676, y - (8 if i % 2 else 0)), name, font=name_font, fill=(255, 255, 255), anchor="lm")
            if i % 2:
                d.text((677, y + 21), "Title", font=title, fill=(230, 230, 230), anchor="lm")
            d.ellipse((860, y - 24, 908, y + 24), fill=(255, 255, 255))           # (the role icon)
            d.polygon([(872, y + 10), (884, y - 12), (896, y + 10)], fill=(20, 20, 30))
            d.polygon([(1362, y + 10), (1372, y - 10), (1382, y + 10)], fill=(200, 200, 210))   # (report)
            for v, x in zip(nums, cols):
                d.text((x, y), f"{v:,}", font=stat, fill=(255, 255, 255), anchor="mm")
    return img


if __name__ == "__main__":
    from PIL import Image
    if sys.argv[1:] == ["--sample"]:      # (the build's check: the quick look, then the reading)
        found = read_screen(sample(os.path.join(WEB_DIR, "fonts")))["teams"]
        good = sum(1 for ft, wt in zip(found, SAMPLE) for f, w in zip(ft, wt)
                   for k, v in zip(("name",) + COLS, w) if f.get(k) == v)
        print(f"{good}/60 read right")
        for team in found:
            for p in team:
                print("  ", p)
        if good < 54:
            print("\n".join(debug[-80:]))
        sys.exit(0 if good >= 54 else 1)
    for path in sys.argv[1:]:
        img = Image.open(path).convert("RGB")
        words = ocr_words(img)
        for r in rows_of(words):
            print(r)
        for n, team in enumerate(parse(words, img.width)["teams"], 1):
            print(f"Team {n}")
            for p in team:
                print("  ", p)
