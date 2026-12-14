"""Global configuration: the event's basics (the two teams, the series, the
event), set once per workspace and used by any graphic as the data source
"Global": {{Global!Left name}}, {{Global!Left logo}}, {{Global!Left score}}...
(a logo is a picture's path, so an image field can use it too).

It also holds what most graphics share: the tournament's logo, the sponsors
(shown one after another wherever a graphic has the sponsor spot, each for
its own number of seconds) and the background loop behind the full-screen
boards (its video, colour, brightness and speed), the ticker's lines and
the tournament's brackets (see tournament.py) and the upcoming schedule
(see schedule.py).

Game HUDs connected to the engine keep the series score up to date, and can
take the team names, short names and logos from here.
"""

import copy
import re
import time

from . import matchup, results, schedule, standings, tournament

DEFAULT = {
    "event": "", "stage": "", "best_of": 3, "game": "",   # game: "" = from the score
    # (game: the team's game in the team list, for the one school with several)
    "left": {"name": "", "short": "", "logo": "", "color": "#0b6b3a", "score": 0, "game": ""},
    "right": {"name": "", "short": "", "logo": "", "color": "#b8191c", "score": 0, "game": ""},
    "custom": [],    # [[label, value], ...]
    # The tournament's logos: the 1:1 one (tournament_logo) and the dynamic one
    # (tournament_logo_wide: any shape, e.g. the mark with text beside it). Each
    # graphic picks one; one not set shows the other (tournament_logos).
    "tournament_logo": "", "tournament_logo_wide": "",
    # The game's logo: a picture set here, or none (the logo of the game being
    # played: the connected game HUD's, else the teams' game; see game_logo).
    "game_logo": "",
    # [{"logo": "assets/sponsors/x.png", "secs": 10}, ...]; the rotation is
    # counted from sponsor_epoch (when the list last changed) so every output
    # shows the same one at the same time.
    "sponsors": [], "sponsor_epoch": 0,
    # The rows of sponsor logos at the foot of the full-page graphics (and the
    # sponsor spots set to white): all white like the design's, or every logo
    # in its own colours. Each sponsor can also keep its colours on its own.
    "footer_white": True,
    "bgloop": {"on": True, "src": "", "color": "#2fa85a", "brightness": 1.6, "speed": 1},
    "ticker": [],    # its lines, shown one after another
    "tournament": tournament.default(),
    "schedule": schedule.default(),
    "standings": standings.default(),   # the Standings graphics' teams (see standings.py)
    "results": results.default(),       # past match results, for Recent Results (see results.py)
    # Where Recent Results takes its matches: "manual" (the Past results typed in
    # or imported on the Tournament page) or "recent" (the matches saved with
    # "Save stats and export data", see matchstats.py).
    "results_src": "manual",
    # The clock graphics show ({{clock}} and {{Global!Clock label}}): the time of
    # day, or a countdown to "until" for Starting Soon or Be Right Back.
    "clock": {"mode": "time", "until": "", "zone": "EST"},
    # The timer ({{timer}}): "secs" when stopped (or when it was started), counting
    # from "started" (the engine's time.time(), 0 = stopped), up or "down" to 0.
    # Reset goes back to "from".
    "timer": {"secs": 0, "from": 0, "down": False, "started": 0},
    "roster": "left",    # whose players the player graphics show: "left", "right" or "team" (roster_team)
    # ...a team from the Teams tab picked instead of Global's ("team"): its name and game.
    "roster_team": {"name": "", "game": ""},
    # The CEN Desk Front TV board's teams and game: Global's (empty), or a team
    # from the Teams tab ({"name", "game"}) and a game's logo ("valorant"...).
    "desk": {"left": {"name": "", "game": ""}, "right": {"name": "", "game": ""}, "game": ""},
    # who the Player stats page shows: the top player ("auto") or one picked ("left 3")
    "player_stats": "auto",
    # The Head Chicklet's player ("left 2"), and the Head to Head board's two
    # (each side's top player by the stats, "auto", or the one picked: "3").
    "spotlight": "left 1",
    # The EAFC overlay's camera border: the left or the right player's name.
    "cam_side": "left",
    # ...picked by name: that player's side wherever they are (follows a side swap).
    "cam_player": "",
    # The Back in bug: the live background loop behind VS and its tabs (else the design's picture).
    "bug_loop": True,
    # ...and how far it's zoomed in (100 = as it is, 300 = three times as big).
    "bug_loop_zoom": 100,
    # (and where its numbers come from: see matchup.clean_h2h)
    "h2h": {"left": "auto", "right": "auto", "mode": "recent", "count": 0,
            "manual": {"titles": ["", "", "", ""], "left": ["", "", "", ""], "right": ["", "", "", ""]}},
    # The caster lower third: how many boxes, the box's colour (primary), its
    # edge and shadow's (secondary) and the text's (none set: the secondary).
    "caster": {"count": 1, "primary": "#c2bdff", "secondary": "#001a1a"},
    # The graphics' text: most of it is the primary colour (white), the lines
    # picked out (the stage, LOCAL TIME...) the secondary (gold). Set in Control.
    "text": {"primary": "#ffffff", "secondary": "#ffc52a"},
    # The graphics' primary colour: the gold highlights (bars, underlines,
    # dividers, frames, gold text) of every graphic are drawn in it instead
    # (the gold as designed until it's changed). Set in Global.
    "accent": "#ffc52a",
    # ...and their secondary colour: the dark green panels and boxes (behind
    # the text, the ticker, the sponsor box...) in it instead.
    "accent2": "#000b05",
    # The graphics whose own output (/output?comp=id) is switched on: it always
    # shows its graphic, on Program or not (the rest show nothing, to save the PC).
    "outputs_on": [],
    # What the stats pages show for each team's players: their "headshot" or "champion".
    "pictures": {"team": {"left": "headshot", "right": "headshot"}, "player": {"left": "headshot", "right": "headshot"}},
    # Which of each team's colours a graphic uses where it has a team's colour
    # ({{Global!Left color}}...): {graphic id: {"left": "secondary"}}; a graphic
    # (or side) not here uses the primary colour, the team's Colour.
    "team_colours": {},
}
# The caster box in the design (x, y, w, h), and where the boxes go: their
# bottom edge, the gap between them, and how big they are for 1-4 boxes.
CASTER_BOX = (619, 451, 683, 178)
CASTER_BOTTOM, CASTER_GAP = 975, 40
CASTER_SCALE = {1: 1, 2: 1, 3: 0.85, 4: 0.63}


# The gold the SCC graphics were made with: its golds (lighter, darker,
# a little warmer or cooler) become the primary colour's, by how gold they are.
# The same sums as runtime.js GFX.accentPixels, which does a picture's pixels.
ACCENT_GOLD = "#ffc52a"


def _hsl(r, g, b):
    r, g, b = r / 255, g / 255, b / 255
    mx, mn = max(r, g, b), min(r, g, b)
    lum, d = (mx + mn) / 2, mx - mn
    if not d:
        return 0.0, 0.0, lum
    s = d / (1 - abs(2 * lum - 1))
    h = ((g - b) / d) % 6 if mx == r else (b - r) / d + 2 if mx == g else (r - g) / d + 4
    return h * 60, min(1.0, s), lum


def _rgb(h, s, lum):
    c = (1 - abs(2 * lum - 1)) * s
    x = c * (1 - abs((h / 60) % 2 - 1))
    m = lum - c / 2
    r, g, b = ((c, x, 0), (x, c, 0), (0, c, x), (0, x, c), (x, 0, c), (c, 0, x))[int(h // 60) % 6]
    return (r + m) * 255, (g + m) * 255, (b + m) * 255


def gold_weight(h, s, lum):
    """How much a colour is the design's gold (0 to 1)."""
    dh = abs(h - 44)
    wh = 1.0 if dh <= 9 else max(0.0, 1 - (dh - 9) / 8)
    ws = 1.0 if s >= 0.6 else max(0.0, (s - 0.4) / 0.2)
    wl = 1.0 if 0.2 <= lum <= 0.85 else max(0.0, 1 - (0.2 - lum) / 0.1 if lum < 0.2 else 1 - (lum - 0.85) / 0.1)
    return wh * ws * wl


def accent_colour(c, accent):
    """A colour ("#rrggbb") with its gold made the primary colour's."""
    if not isinstance(c, str) or not re.match(r"^#[0-9a-fA-F]{6}$", c or ""):
        return c
    if not accent or accent.lower() == ACCENT_GOLD:
        return c
    n = int(c[1:], 16)
    r, g, b = n >> 16 & 255, n >> 8 & 255, n & 255
    h, s, lum = _hsl(r, g, b)
    w = gold_weight(h, s, lum)
    if not w:
        return c
    a = int(accent[1:], 16)
    th, ts, tl = _hsl(a >> 16 & 255, a >> 8 & 255, a & 255)
    gh, gs, gl = _hsl(255, 197, 42)
    nl = lum * tl / gl if lum <= gl else tl + (lum - gl) * (1 - tl) / (1 - gl)
    nr, ng, nb = _rgb(th, ts * min(1.0, s / gs), nl)
    out = [round(o * (1 - w) + n2 * w) for o, n2 in ((r, nr), (g, ng), (b, nb))]
    return "#" + "".join(f"{max(0, min(255, v)):02x}" for v in out)


def caster_moves(count):
    """Each caster box's "dx dy scale" from the design's place: side by side,
    centred, along the bottom of the screen."""
    x, y, w, h = CASTER_BOX
    sc = CASTER_SCALE[count]
    total = count * w * sc + (count - 1) * CASTER_GAP
    left = (1920 - total) / 2
    dy = CASTER_BOTTOM - h * sc - y
    return [f"{round(left + i * (w * sc + CASTER_GAP) - x)} {round(dy)} {sc}" for i in range(count)]
CLOCK_LABELS = {"time": "LOCAL TIME", "soon": "STARTING SOON", "brb": "BE RIGHT BACK"}
TICKER_GAP = "  |  "
TEAM_KEYS = ("name", "short", "logo", "color", "score", "game")
DEFAULT_LOOP = "loops/scc-bg-loop.webm"   # (comes with the engine, in web/)
# Each game's own logo (with the engine, in web/games/), by the names a game
# goes by: the HUDs' codes ("valorant", "lol", "cod"...) or the team list's.
GAME_LOGOS = {"lol": "games/lol.svg", "valorant": "games/valorant.svg", "cod": "games/cod.png",
              "rl": "games/rocketleague.png", "smash": "games/smash.png", "overwatch": "games/overwatch.png",
              "r6": "games/r6.png", "eafc": "games/eafc.png"}
GAME_CODES = {"league": "lol", "leagueoflegends": "lol", "val": "valorant", "callofduty": "cod",
              "rocketleague": "rl", "ssbu": "smash", "smashultimate": "smash", "supersmashbrosultimate": "smash",
              "smashbros": "smash", "ow": "overwatch", "ow2": "overwatch", "overwatch2": "overwatch",
              "rainbowsix": "r6", "siege": "r6", "rainbowsixsiege": "r6", "r6siege": "r6", "rainbow6": "r6",
              "easportsfc": "eafc", "fc": "eafc", "fifa": "eafc", "eafc25": "eafc", "eafc26": "eafc", "fc25": "eafc", "fc26": "eafc"}


def game_code(name):
    """"VALORANT", "League of Legends", "cod"... -> "valorant", "lol", "cod" ("" if not a game we know)."""
    low = re.sub(r"[^a-z0-9]", "", str(name or "").lower())
    return low if low in GAME_LOGOS else GAME_CODES.get(low, "")


def game_logo(g, live_game=""):
    """The game logo the graphics show: the one set in Global, else the game
    being played's (the connected game HUD's, else the teams' game)."""
    if g.get("game_logo"):
        return g["game_logo"]
    for name in (live_game, g["left"].get("game"), g["right"].get("game")):
        if game_code(name):
            return GAME_LOGOS[game_code(name)]
    return ""


# A team's name over two lines, a big one and a small one, as the CEN desk
# board has them: "St. Clair Saints" = small "St. Clair" over a big "Saints";
# "Fuel Esports" = a big "Fuel" over a small "Esports".
NAME_SUFFIXES = {"esports", "esport", "e-sports", "gaming", "gg", "club", "academy", "team", "college",
                 "university", "univ", "varsity", "jv", "ec"}


def name_lines(name):
    """(small over, big low, big high, small under): two of them used, the rest ""."""
    words = str(name or "").split()
    if len(words) >= 2 and words[-1].lower().strip(".") in NAME_SUFFIXES:
        return "", "", " ".join(words[:-1]), words[-1]
    if len(words) >= 2:
        return " ".join(words[:-1]), words[-1], "", ""
    return "", " ".join(words), "", ""


def team_pick(v):
    """A team picked from the Teams tab: {"name", "game"} (an empty name: none, Global's)."""
    v = v if isinstance(v, dict) else {}
    return {"name": str(v.get("name") or "").strip()[:120], "game": str(v.get("game") or "").strip()[:60]}


def desk_rows(g, find, live_game=""):
    """The "Desk" table the CEN Desk Front TV board reads: Global's rows, with
    each side's team and the game's logo replaced by the ones picked for it in
    Control (a team from the Teams tab: its name, short name, colour and logo)."""
    g = clean(g)
    pick = g["desk"]
    for side in ("left", "right"):
        p = pick[side]
        if not p["name"]:
            continue
        team = find(p["name"], p["game"]) or {"name": p["name"], "short": "", "logo": "", "color": "", "game": p["game"]}
        t = g[side]
        same = team["name"].lower() == t["name"].lower()
        # (the team playing on that side keeps its series score; any other starts at 0)
        g[side] = dict(t, name=team["name"], short=team.get("short") or "", logo=team.get("logo") or "",
                       color=team.get("color") or t["color"], game=team.get("game") or t["game"],
                       score=t["score"] if same else 0)
    if pick["game"]:
        g["game_logo"] = GAME_LOGOS[pick["game"]]
    return rows(g, live_game, find)


def _num(v, lo, hi, default):
    try:
        return max(lo, min(hi, float(v)))
    except (TypeError, ValueError):
        return default


def tournament_logos(g):
    """The (1:1, wide) tournament logos graphics show: each one that isn't
    set is the other, so a tournament with one logo shows it everywhere."""
    square, wide = g.get("tournament_logo") or "", g.get("tournament_logo_wide") or ""
    return square or wide, wide or square


def clean(g):
    out = copy.deepcopy(DEFAULT)
    g = g or {}
    for k in ("event", "stage", "game"):
        out[k] = str(g.get(k, out[k]) or "")[:200]
    try:
        out["best_of"] = max(1, min(9, int(g.get("best_of") or 3)))
    except (TypeError, ValueError):
        pass
    for side in ("left", "right"):
        team = g.get(side) or {}
        for k in TEAM_KEYS:
            if k in team:
                out[side][k] = team[k]
        try:
            out[side]["score"] = max(0, int(out[side]["score"] or 0))
        except (TypeError, ValueError):
            out[side]["score"] = 0
        out[side] = {k: (v if k == "score" else str(v or "")[:300]) for k, v in out[side].items()}
    out["custom"] = [[str(r[0])[:80], str(r[1])[:500]] for r in (g.get("custom") or [])
                     if isinstance(r, (list, tuple)) and len(r) >= 2 and str(r[0]).strip()]
    out["tournament_logo"] = str(g.get("tournament_logo") or "")[:300]
    out["tournament_logo_wide"] = str(g.get("tournament_logo_wide") or "")[:300]
    out["game_logo"] = str(g.get("game_logo") or "")[:300]
    # (white: drawn all white in the rows of sponsor logos, like the design's)
    out["sponsors"] = [{"logo": str(sp.get("logo"))[:300], "secs": _num(sp.get("secs"), 1, 600, 10), "white": sp.get("white", True) is not False}
                       for sp in (g.get("sponsors") or []) if isinstance(sp, dict) and sp.get("logo")][:40]
    out["sponsor_epoch"] = _num(g.get("sponsor_epoch"), 0, 1e11, 0)
    out["footer_white"] = g.get("footer_white", True) is not False
    loop = dict(DEFAULT["bgloop"], **(g.get("bgloop") or {}))
    out["bgloop"] = {"on": bool(loop.get("on")), "src": str(loop.get("src") or "")[:300],
                     "color": str(loop.get("color") or DEFAULT["bgloop"]["color"])[:30],
                     "brightness": _num(loop.get("brightness"), 0, 4, 1.6), "speed": _num(loop.get("speed"), 0.1, 4, 1)}
    out["ticker"] = [str(x).strip()[:300] for x in (g.get("ticker") or []) if str(x).strip()][:40]
    out["tournament"] = tournament.clean(g.get("tournament"))
    out["schedule"] = schedule.clean(g.get("schedule"))
    out["standings"] = standings.clean(g.get("standings"))
    out["results"] = results.clean(g.get("results"))
    out["results_src"] = "recent" if g.get("results_src") == "recent" else "manual"
    out["spotlight"] = matchup.clean_spotlight(g.get("spotlight"))
    out["cam_side"] = "right" if g.get("cam_side") == "right" else "left"
    out["cam_player"] = str(g.get("cam_player") or "").strip()[:120]
    out["bug_loop"] = g.get("bug_loop", True) is not False
    out["bug_loop_zoom"] = int(round(_num(g.get("bug_loop_zoom"), 100, 400, 100)))
    out["h2h"] = matchup.clean_h2h(g.get("h2h"))
    out["roster"] = g.get("roster") if g.get("roster") in ("right", "team") else "left"
    out["roster_team"] = team_pick(g.get("roster_team"))
    if out["roster"] == "team" and not out["roster_team"]["name"]:
        out["roster"] = "left"
    desk = g.get("desk") if isinstance(g.get("desk"), dict) else {}
    out["desk"] = {"left": team_pick(desk.get("left")), "right": team_pick(desk.get("right")),
                   "game": desk.get("game") if desk.get("game") in GAME_LOGOS else ""}
    pick = str(g.get("player_stats") or "")
    out["player_stats"] = pick if re.match(r"^(left|right) ([1-9]|10)$", pick) else "auto"
    caster = dict(DEFAULT["caster"], **(g.get("caster") or {}))
    try:
        count = int(caster.get("count") or 1)
    except (TypeError, ValueError):
        count = 1
    colour = lambda v, d: v if isinstance(v, str) and re.match(r"^#[0-9a-fA-F]{6}$", v) else d
    # Team stats ("team") and Player stats ("player") each have their own;
    # the one setting before (v1.0.20-23: {"left", "right"}) becomes both.
    pics = g.get("pictures") or {}
    if "left" in pics or "right" in pics:
        pics = {"team": pics, "player": pics}
    out["pictures"] = {page: {side: "champion" if (pics.get(page) or {}).get(side) == "champion" else "headshot"
                              for side in ("left", "right")} for page in ("team", "player")}
    tc = g.get("team_colours") if isinstance(g.get("team_colours"), dict) else {}
    out["team_colours"] = {}
    for cid, sides in list(tc.items())[:500]:
        picked = {sd: "secondary" for sd in ("left", "right")
                  if isinstance(sides, dict) and sides.get(sd) == "secondary"}
        if picked and isinstance(cid, str) and cid:
            out["team_colours"][cid[:60]] = picked
    out["outputs_on"] = [str(i)[:40] for i in (g.get("outputs_on") or []) if isinstance(i, str)][:200]
    out["caster"] = {"count": count if count in CASTER_SCALE else 1,
                     "primary": colour(caster.get("primary"), DEFAULT["caster"]["primary"]),
                     "secondary": colour(caster.get("secondary"), DEFAULT["caster"]["secondary"])}
    out["caster"]["text"] = colour(caster.get("text"), out["caster"]["secondary"])
    text = g.get("text") if isinstance(g.get("text"), dict) else {}
    out["text"] = {k: colour(text.get(k), DEFAULT["text"][k]) for k in ("primary", "secondary")}
    out["accent"] = colour(g.get("accent"), DEFAULT["accent"]).lower()
    out["accent2"] = colour(g.get("accent2"), DEFAULT["accent2"]).lower()
    clock = dict(DEFAULT["clock"], **(g.get("clock") or {}))
    until = str(clock.get("until") or "").strip()
    out["clock"] = {"mode": clock.get("mode") if clock.get("mode") in CLOCK_LABELS else "time",
                    "until": until if re.match(r"^\d{1,2}:\d{2}$", until) else "",
                    "zone": str(clock.get("zone") or "")[:12]}
    timer = dict(DEFAULT["timer"], **(g.get("timer") or {}))
    out["timer"] = {"secs": _num(timer.get("secs"), 0, 359999, 0), "from": _num(timer.get("from"), 0, 359999, 0),
                    "down": bool(timer.get("down")), "started": _num(timer.get("started"), 0, 1e11, 0)}
    return out


def timer_now(t, now=None):
    """The timer's seconds at a moment."""
    if not t["started"]:
        return t["secs"]
    run = (now or time.time()) - t["started"]
    return max(0.0, t["secs"] - run) if t["down"] else t["secs"] + run


def timer_running(t, now=None):
    """Running (a countdown that reached 0 has stopped)."""
    return bool(t["started"]) and not (t["down"] and timer_now(t, now) <= 0)


def timer_action(t, action, secs=None, down=None, now=None):
    """The timer after start / stop / toggle / reset / set (secs, and down: up or down)."""
    now = now or time.time()
    running = timer_running(t, now)
    t = dict(t, secs=round(timer_now(t, now), 3))
    if action == "toggle":
        action = "stop" if running else "start"
    if action == "start":
        if t["down"] and t["secs"] <= 0:
            t["secs"] = t["from"]   # (a countdown that ran out starts again)
        t["started"] = round(now, 3)
    elif action == "stop":
        t["started"] = 0
    elif action == "reset":
        t["secs"] = t["from"]
        t["started"] = round(now, 3) if running else 0
    elif action == "set":
        if down is not None:
            t["down"] = bool(down)
        if secs is not None:
            t["secs"] = t["from"] = _num(secs, 0, 359999, 0)
            t["started"] = round(now, 3) if running else 0
    else:
        raise ValueError("start, stop, toggle, reset or set")
    return t


def parse_secs(v):
    """Seconds from "m:ss", "h:mm:ss" or a number."""
    parts = str(v or "0").strip().split(":")
    try:
        n = [float(x or 0) for x in parts][-3:]
    except ValueError:
        raise ValueError("A time like 5:00 or 1:30:00")
    total = 0.0
    for x in n:
        total = total * 60 + x
    return total


def sponsors_changed(old, new):
    """The rotation starts again from the first sponsor when the list changes."""
    if [(s["logo"], s["secs"]) for s in old.get("sponsors", [])] != [(s["logo"], s["secs"]) for s in new["sponsors"]]:
        new["sponsor_epoch"] = round(time.time(), 3)
    return new


def sponsor_now(g, now=None):
    """(index of the sponsor showing, seconds it has left) at a moment, or (-1, 0)."""
    sp = g.get("sponsors") or []
    if not sp:
        return -1, 0
    total = sum(s["secs"] for s in sp)
    t = ((now or time.time()) - g.get("sponsor_epoch", 0)) % total
    for i, s in enumerate(sp):
        if t < s["secs"]:
            return i, s["secs"] - t
        t -= s["secs"]
    return len(sp) - 1, 0


def game_number(g):
    return g.get("game") or str(int(g["left"]["score"]) + int(g["right"]["score"]) + 1)


def rows(g, live_game="", find=None):
    """The "Global" data source's table: label | value (live_game: the game
    the connected game HUD plays, for the game logo; find(name, game): the
    team list's team, for each side's overlay name and secondary colour)."""
    g = clean(g)
    out = [["Field", "Value"], ["Event", g["event"]], ["Stage", g["stage"]], ["Best of", str(g["best_of"])],
           ["Game", game_number(g)]]
    for side in ("left", "right"):
        t = g[side]
        S = side.title()
        out += [[f"{S} name", t["name"]], [f"{S} short", t["short"]], [f"{S} logo", t["logo"]],
                [f"{S} color", t["color"]], [f"{S} score", str(t["score"])], [f"{S} game", t["game"]]]
        # The name the broadcast overlays show (the team list's overlay name:
        # "Ole Miss" for The University of Mississippi; else the name) and the
        # team's secondary colour (else its colour), from the Teams tab.
        team = (find(t["name"], t["game"]) if find and t["name"] else None) or {}
        out += [[f"{S} overlay name", team.get("overlay") or t["name"]],
                [f"{S} secondary color", team.get("color2") or t["color"]]]
        # (the boxes for games won: "1" once the team has won n games)
        lines = name_lines(t["name"])
        out += [[f"{S} name {k}", v] for k, v in zip(("small over", "big low", "big high", "small under"), lines)]
        out += [[f"{S} won {n}", "1" if int(t["score"]) >= n else ""] for n in range(1, 5)]
    # (how many of those boxes a side shows: the games to win the series)
    out += [[f"Game box {n}", "1" if n <= (int(g["best_of"]) + 1) // 2 else ""] for n in range(1, 5)]
    loop = g["bgloop"]
    sp = g["sponsors"]
    square, wide = tournament_logos(g)
    out += [["Tournament logo", square], ["Tournament logo wide", wide], ["Game logo", game_logo(g, live_game)],
            ["Sponsor logo", sp[0]["logo"] if sp else ""], ["Sponsors", str(len(sp))],
            ["BG loop", (loop["src"] or DEFAULT_LOOP) if loop["on"] else ""], ["BG loop colour", loop["color"]],
            ["BG loop brightness", str(loop["brightness"])], ["BG loop speed", str(loop["speed"])],
            ["Ticker", TICKER_GAP.join(g["ticker"]) + (TICKER_GAP if g["ticker"] else "")],
            ["Clock mode", g["clock"]["mode"]], ["Clock until", g["clock"]["until"]], ["Clock zone", g["clock"]["zone"]],
            ["Clock label", CLOCK_LABELS[g["clock"]["mode"]]],
            ["Timer secs", str(g["timer"]["secs"])], ["Timer started", str(g["timer"]["started"])],
            ["Timer down", "1" if g["timer"]["down"] else ""], ["Bug loop", "1" if g["bug_loop"] else ""],
            ["Bug loop zoom", str(g.get("bug_loop_zoom", 100) / 100)]]
    c = g["caster"]
    moves = caster_moves(c["count"])
    out += [["Caster boxes", str(c["count"])], ["Caster primary", c["primary"]], ["Caster secondary", c["secondary"]],
            ["Caster text", c["text"]], ["Text primary", g["text"]["primary"]],
            # (gold text follows the primary colour; a secondary set to another colour stays)
            ["Text secondary", accent_colour(g["text"]["secondary"], g["accent"])],
            ["Primary colour", g["accent"]], ["Secondary colour", g["accent2"]]]
    for i in range(4):
        out += [[f"Caster {i + 1} shown", "1" if i < c["count"] else ""], [f"Caster {i + 1} move", moves[i] if i < c["count"] else ""]]
    out += [[k, v] for k, v in g["custom"]]
    return out


def team_colour_rows(g):
    """The "Team colours" table: each graphic set to a team's secondary colour
    (graphic id | left | right: "secondary" or "primary"). The graphics read it
    for {{Global!Left color}}, {{Desk!Right color}}... (see runtime.js)."""
    g = clean(g)
    return [["Graphic", "Left", "Right"]] + [[cid, sides.get("left", "primary"), sides.get("right", "primary")]
                                             for cid, sides in g["team_colours"].items()]


def sponsor_rows(g):
    """The "Sponsors" table the sponsor spots rotate through: logo | seconds | from (s) | white in rows."""
    g = clean(g)
    return [["Logo", "Seconds", "Epoch", "White"]] + [[s["logo"], str(s["secs"]), str(g["sponsor_epoch"]), "1" if s["white"] and g["footer_white"] else ""]
                                                      for s in g["sponsors"]]
