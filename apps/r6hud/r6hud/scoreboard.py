"""Reads the players' stats off Siege's scoreboard (Tab, or the end of the
match), with Windows' text recognition (scc_shared/ocrtable.py, shared with
the Overwatch HUD).

Siege's scoreboard is two tables of five, one team over the other: each row
the operator, the player's name, then their points, kills, assists and
deaths (and ping). Its column titles are icons, not words, so which number
is which comes from where it stands: the points are the column with the
biggest numbers, and the order after it is postgame.board_cols
("score,kills,assists,deaths" unless set otherwise). Ping and anything else
after them is left out.

What this gives (per map, as the game counts it): kills, assists, deaths and
points. Rounds come from the HUD's round score. Entry, KOST and plants
aren't on the scoreboard: they stay as typed (or as a match replay read them).

    python -m r6hud.scoreboard screenshot.png    read a saved screenshot
"""

import io
import os
import statistics
import sys

from scc_shared import ocrtable

from .config import WEB_DIR
from .names import same_player

ocrtable.FONT = ocrtable.FONT or os.path.join(WEB_DIR, "fonts", "Inter.ttf")

ORDER = ("score", "kills", "assists", "deaths")
KNOWN = {"score", "kills", "assists", "deaths", "ping"}


def order_of(text):
    """"score,kills,assists,deaths" -> the columns' order (bad names dropped)."""
    cols = [c.strip().lower() for c in str(text or "").split(",") if c.strip().lower() in KNOWN]
    return tuple(cols) if {"kills", "deaths"} <= set(cols) else ORDER


def _clusters(rows, tall):
    """The x positions the rows' numbers line up in, left to right:
    [(x, [values])] for columns at least half the rows have a number in."""
    pts = sorted((x, v) for r in rows for v, x in r["nums"] if v is not None)
    groups = []
    for x, v in pts:
        if groups and x - groups[-1][-1][0] < max(12, tall * 0.9):
            groups[-1].append((x, v))
        else:
            groups.append([(x, v)])
    need = max(2, (len(rows) + 1) // 2)
    return [(statistics.median(x for x, _ in g), [v for _, v in g]) for g in groups if len(g) >= need]


def columns(rows, order=ORDER, tall=20):
    """Each stat's x for a team's rows: {stat: x}."""
    cl = _clusters(rows, tall)
    if not cl:
        return {}
    if "score" in order:
        i = order.index("score")
        # (the points: the biggest numbers, with room for the columns around them)
        fits = [s for s in range(len(cl)) if s - i >= 0 and s - i + len(order) <= len(cl)] or list(range(len(cl)))
        s = max(fits, key=lambda k: (statistics.median(cl[k][1]), -k))
        start = max(0, s - i)
    else:
        start = 0
    return {c: cl[start + k][0] for k, c in enumerate(order) if start + k < len(cl)}


def _values(row, cols):
    xs = sorted(cols.values())
    gap = min((b - a for a, b in zip(xs, xs[1:])), default=200)
    out = dict.fromkeys(c for c in cols if c != "ping")
    for value, x in row["nums"]:
        if value is None:
            continue
        col, cx = min(cols.items(), key=lambda c: abs(c[1] - x))
        if col in out and abs(cx - x) < gap * 0.6 and out[col] is None:
            out[col] = value
    return out


def split_teams(rows, width):
    """The two tables: side by side (rows starting far apart) or one over the
    other (split at the biggest gap between rows). First = top / left."""
    if not rows:
        return [[], []]
    xs = sorted(r["x"] for r in rows)
    split_x = next((b for a, b in zip(xs, xs[1:]) if b - a > width * 0.25), None)
    if split_x is not None:
        return [sorted([r for r in rows if r["x"] < split_x], key=lambda r: r["y"]),
                sorted([r for r in rows if r["x"] >= split_x], key=lambda r: r["y"])]
    rows = sorted(rows, key=lambda r: r["y"])
    if len(rows) < 2:
        return [rows, []]
    gaps = [(rows[i + 1]["y"] - rows[i]["y"], i) for i in range(len(rows) - 1)]
    step = statistics.median(g for g, _ in gaps)
    big, at = max(gaps)
    if big < step * 1.4 and len(rows) <= 5:
        return [rows, []]
    if big < step * 1.4:   # (evenly spaced: five and five)
        at = 4
    return [rows[:at + 1], rows[at + 1:]]


def parse(rows, width, order=ORDER):
    """Rows read off the picture ([{"name", "y", "x", "nums": [(value, x)]}])
    -> {"teams": [[{"name", "score", "kills", "assists", "deaths"}...] x2]}."""
    # (a row whose name couldn't be read still counts: its numbers go to a
    # player by where the row is)
    rows = [r for r in rows if len(r.get("nums") or ()) >= 3]
    teams = []
    for group in split_teams(rows, width):
        group = group[:5]
        if not group:
            teams.append([])
            continue
        tall = statistics.median(abs(b["y"] - a["y"]) for a, b in zip(group, group[1:])) / 2 if len(group) > 1 else 20
        cols = columns(group, order, tall)
        teams.append([dict(name=r["name"], **_values(r, cols)) for r in group] if "kills" in cols else [])
    return {"teams": (teams + [[], []])[:2]}


def read(image, order=ORDER):
    """A picture of the scoreboard (PIL image) -> parse()'s result."""
    ocrtable.debug.clear()
    words = ocrtable.ocr_words(image)
    rows = ocrtable.image_rows(image, words)
    named = [r for r in rows if r["name"]]
    for r in rows:
        if not r["name"] and r["nums"]:
            r["name"] = read_name(image, r, named)
    return parse(rows, image.width, order)


def read_name(image, row, named):
    """A name the first reading missed: the row's part between the table's
    names and its first number, enlarged, light text made dark on white."""
    from PIL import ImageOps
    xs = [r["x"] for r in named] or [row["x"]]
    x0 = max(0, int(statistics.median(xs)) - 30)
    x1 = int(min(x for _, x in row["nums"])) - 40
    hs = [abs(b["y"] - a["y"]) for a, b in zip(named, named[1:]) if abs(b["y"] - a["y"]) > 5]
    h = (min(hs) if hs else 40) * 0.45
    if x1 - x0 < 20:
        return ""
    crop = image.crop((x0, max(0, int(row["y"] - h)), x1, min(image.height, int(row["y"] + h)))).convert("L")
    for variant in (crop, ImageOps.invert(ImageOps.autocontrast(crop))):
        big = variant.resize((variant.width * 3, variant.height * 3))
        words = [w for w in ocrtable._ocr.words(big) if not ocrtable._junk(w)]
        if words:
            name = " ".join(w[0] for w in sorted(words, key=lambda w: w[1]))
            ocrtable.debug.append(f"name at {row['y']:.0f} read again: {name!r}")
            return name
    ocrtable.debug.append(f"name at {row['y']:.0f}: not read")
    return ""


def read_screen(image, order=ORDER):
    """The game's picture -> parse()'s result, or no teams when there's no
    scoreboard on it (a quick look first)."""
    if ocrtable.board_rows(ocrtable.quick_words(image)) < 6:
        return {"teams": [[], []]}
    return read(image, order)


def read_bytes(data, order=ORDER):
    from PIL import Image
    return read(Image.open(io.BytesIO(data)).convert("RGB"), order)


def assign(teams, rosters, current=None):
    """Which table is which side: {"left": [...], "right": [...]} and whether
    the top table went right. By the players' names (the rosters' in-game
    names, else the names already in the stats), else top = left."""
    a, b = (teams + [[], []])[:2]

    def hits(team, names):
        return sum(1 for p in team if any(same_player(p["name"], n) for n in names if n))

    def names(side):
        out = list(rosters.get(side) or [])
        for p in (current or {}).get(side) or []:
            out.append(p.get("name") or "")
        return out

    straight = hits(a, names("left")) + hits(b, names("right"))
    crossed = hits(a, names("right")) + hits(b, names("left"))
    swap = crossed > straight
    return {"left": b if swap else a, "right": a if swap else b}, swap


SAMPLE = [[("Rexen", 3120, 14, 3, 6, 21), ("Spoit", 2450, 9, 5, 8, 18), ("Canadian", 1980, 7, 2, 7, 30),
           ("Ambi", 1500, 5, 6, 9, 25), ("Surf", 980, 3, 1, 10, 9)],
          [("Guardz", 2890, 12, 4, 7, 40), ("hashom-7", 2210, 10, 2, 8, 33), ("jlaD", 1750, 8, 3, 9, 22),
           ("Tr1ixd", 1210, 6, 1, 10, 28), ("P9", 860, 4, 0, 11, 51)]]


def sample():
    """A made-up scoreboard laid out like Siege's (blue team over orange,
    operator icon, name, points K A D ping): the build reads it to check the
    text recognition."""
    from PIL import Image, ImageDraw, ImageFont
    img = Image.new("RGB", (1920, 1080), (18, 20, 26))
    d = ImageDraw.Draw(img)
    name_font = ImageFont.truetype(os.path.join(WEB_DIR, "fonts", "Inter.ttf"), 24)
    stat = ImageFont.truetype(os.path.join(WEB_DIR, "fonts", "Inter.ttf"), 22)
    cols = (1080, 1190, 1270, 1350, 1450)
    for t, team in enumerate(SAMPLE):
        colour = (30, 100, 190) if t == 0 else (210, 110, 30)
        for i, (name, *nums) in enumerate(team):
            y = (300 if t == 0 else 640) + i * 54
            d.rectangle((520, y - 24, 1500, y + 24), fill=tuple(c * 45 // 100 for c in colour))
            d.rectangle((520, y - 24, 528, y + 24), fill=colour)
            d.rectangle((540, y - 20, 580, y + 20), fill=colour)          # (the operator's icon)
            d.text((600, y), name, font=name_font, fill=(240, 240, 240), anchor="lm")
            for v, x in zip(nums, cols):
                d.text((x, y), str(v), font=stat, fill=(235, 235, 235), anchor="mm")
    return img


if __name__ == "__main__":
    from PIL import Image
    args = sys.argv[1:]
    if args == ["--sample"]:
        found = read_screen(sample())["teams"]      # (the quick look first, as on the game's picture)
        want = [[dict(zip(("name", "score", "kills", "assists", "deaths"), p[:5])) for p in team] for team in SAMPLE]
        pairs = [(f, w) for ft, wt in zip(found, want) for f, w in zip(ft, wt)]
        good = sum(1 for f, w in pairs for k in w if k != "name" and f.get(k) == w[k])
        names = sum(1 for f, w in pairs if f.get("name", "").lower().replace("i", "l") == w["name"].lower().replace("i", "l"))
        print(f"{good}/40 numbers read right, {names}/10 names")
        for team in found:
            print("  ---")
            for p in team:
                print("  ", p)
        if good < 36 or names < 8:
            print("\n".join(ocrtable.debug[-80:]))
            sys.exit(1)
        sys.exit(0)
    for path in args:
        for n, team in enumerate(read(Image.open(path).convert("RGB"))["teams"], 1):
            print(f"Team {n}")
            for p in team:
                print("  ", p)
