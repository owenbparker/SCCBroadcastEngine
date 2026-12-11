"""Reads each player's health and mana off the spectator side bars.

Riot's live game data has no health or mana, but the spectator screen shows
both teams down the sides (blue on the left, red on the right): each
player's portrait with a green health bar and a mana bar (blue, or yellow
energy, red fury...) under it. This measures how full each bar is from the
same capture of the League window as the top bar's gold (ocr.py), so it
needs no text recognition: a filled part is coloured, an empty part dark.

    python -m lolhud.sidebar screenshot.png    print the bars of a saved screenshot
"""

import math
import sys

# Where the bars are on a 1920x1080 spectator screen. x is the distance from
# that side's edge to the start and end of the bar (both sides fill from left
# to right); y is the middle row of the first player's bars, and each next
# player is STEP rows lower. They scale with the window's height.
REF_HEIGHT = 1080
BARS = {"x": [31, 73], "hp_y": 209, "mana_y": 218, "step": 102.75}
ROWS = 650          # rows of the screen the bars need (1080p)
PLAYERS = 5

# The pictures beside each player's portrait (1080p, first player; x from
# that side's edge): the two summoner spells stacked on the outside (the
# keystone rune under them), the ultimate in the circle on the portrait's
# top corner, and the portrait itself. On cooldown the game darkens a
# picture and uncovers it clockwise from 12 o'clock as it comes back
# (cooldowns.py reads that).
ICONS = {"spells": [(15, 166.5), (15, 190.5)], "spell_r": 8.0,
         "ult": (71.5, 162.5), "ult_r": 7.5,
         # Only the outer ring of each picture is measured: the game writes the
         # seconds left in white across the middle while it's down, which
         # would light up the covered slices.
         "inner": 0.45,
         "face": (34, 163, 68, 184)}   # the portrait's upper part (the level number sits below)
SECTORS = 24


def _lit(p):
    """A filled part of a bar: a strong colour, or near white (a shield)."""
    hi, lo = max(p), min(p)
    return (hi > 85 and hi - lo > 45) or lo > 150


def _dark(p):
    return max(p) < 70


def fill(image, x0, x1, y, s):
    """How full the bar between columns x0..x1 on row y is (0-1), or None
    when this doesn't look like a bar (the side bars hidden, something over
    them)."""
    px = image.load()
    rows = [r for r in (y - round(s), y, y + round(s)) if 0 <= r < image.height]
    lit = dark = 0
    marks = []
    for x in range(x0 + 1, x1 - 1):   # (the ends blend into the frame)
        votes = [_lit(px[x, r]) for r in rows]
        if sum(votes) * 2 > len(votes):
            lit += 1
            marks.append(1)
        elif all(_dark(px[x, r]) for r in rows):
            dark += 1
            marks.append(0)
        else:
            marks.append(None)
    n = len(marks)
    if not n or (lit + dark) < n * 0.8:
        return None
    # A bar fills from the left: lit columns after the first dark run are noise.
    stray = sum(1 for i, m in enumerate(marks) if m == 1 and 0 in marks[:i])
    if stray > max(2, n * 0.1):
        return None
    return round(lit / n, 3)


def read_bars(image, height=None, bars=None):
    """{"blue": [{"hp": 0.92, "mana": 0.4}, ...5], "red": [...]} from a
    capture of the League window (at least its top ROWS rows at 1080p).
    A bar that can't be read is None."""
    from PIL import Image  # noqa: F401  (image is a PIL image)
    height = height or image.height
    b = bars or BARS
    s = height / REF_HEIGHT
    rgb = image.convert("RGB")
    out = {}
    for team in ("blue", "red"):
        a, z = round(b["x"][0] * s), round(b["x"][1] * s)
        x0, x1 = (a, z) if team == "blue" else (rgb.width - z, rgb.width - a)
        players = []
        for i in range(PLAYERS):
            row = {}
            for kind in ("hp", "mana"):
                y = round((b[kind + "_y"] + i * b["step"]) * s)
                row[kind] = fill(rgb, x0, x1, y, s) if y < rgb.height else None
            try:
                row["icons"] = read_icons(rgb, s, team, i)
            except Exception:   # a bonus; never lose the bars over it
                row["icons"] = None
            players.append(row)
        out[team] = players
    return out


def sectors(px, cx, cy, r, n=SECTORS, round_=False, inner=0.0):
    """Brightness of n equal slices of the picture centred on cx, cy (a
    square of half-side r, or a circle of radius r), clockwise from 12
    o'clock, leaving out the middle (within inner * r of the centre). Each
    slice's value is its median, so a little white text over part of it
    (the seconds left) doesn't light up a covered slice."""
    vals = [[] for _ in range(n)]
    hole = max(1.0, (inner * r) ** 2)
    for y in range(int(cy - r), int(cy + r) + 1):
        for x in range(int(cx - r), int(cx + r) + 1):
            dx, dy = x + .5 - cx, y + .5 - cy
            if abs(dx) > r or abs(dy) > r or (round_ and dx * dx + dy * dy > r * r) or dx * dx + dy * dy < hole:
                continue
            k = int((math.degrees(math.atan2(dx, -dy)) % 360) / 360 * n) % n
            p = px[x, y]
            vals[k].append((p[0] + p[1] + p[2]) / 3)
    out = []
    for v in vals:
        if not v:
            out.append(0.0)
            continue
        v.sort()
        m = len(v) // 2
        out.append(round(v[m] if len(v) % 2 else (v[m - 1] + v[m]) / 2, 1))
    return out


def face(px, box, team, width, s, grid=(4, 2)):
    """Mean colour of each cell of a coarse grid over the portrait."""
    x0, y0, x1, y1 = box
    if team != "blue":
        x0, x1 = width / s - x1, width / s - x0
    out = []
    gw, gh = grid
    for gy in range(gh):
        for gx in range(gw):
            a, b = x0 + (x1 - x0) * gx / gw, x0 + (x1 - x0) * (gx + 1) / gw
            c, d = y0 + (y1 - y0) * gy / gh, y0 + (y1 - y0) * (gy + 1) / gh
            tot, n = [0, 0, 0], 0
            for y in range(round(c * s), round(d * s)):
                for x in range(round(a * s), round(b * s)):
                    p = px[x, y]
                    tot[0] += p[0]; tot[1] += p[1]; tot[2] += p[2]
                    n += 1
            out += [round(t / n) if n else 0 for t in tot]
    return out


def read_icons(rgb, s, team, i, icons=None):
    """The raw readings cooldowns.py works from, for one player."""
    ic = icons or ICONS
    px, w = rgb.load(), rgb.width
    dy = i * BARS["step"]
    X = (lambda x: x * s) if team == "blue" else (lambda x: w - x * s)
    if (ic["face"][3] + dy) * s >= rgb.height:
        return None
    inner = ic.get("inner", ICONS["inner"])
    return {
        "spells": [sectors(px, X(x), (y + dy) * s, ic["spell_r"] * s, inner=inner) for x, y in ic["spells"]],
        "ult": sectors(px, X(ic["ult"][0]), (ic["ult"][1] + dy) * s, ic["ult_r"] * s, round_=True, inner=inner),
        "face": face(px, (ic["face"][0], ic["face"][1] + dy, ic["face"][2], ic["face"][3] + dy), team, w, s),
    }


def plausible(bars):
    """True when most health bars read: the side bars are on screen."""
    hp = [p["hp"] for t in bars.values() for p in t]
    return sum(v is not None for v in hp) >= 6


def main(argv):
    from PIL import Image
    image = Image.open(argv[0])
    for team, players in read_bars(image).items():
        print(team, " ".join(f"{p['hp']}/{p['mana']}" for p in players))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
