"""One player in the spotlight, and two players head to head.

"Spotlight" (the Head Chicklet lower third): one player picked in Control
from either team in Global ("left 2"), with their headshot, name, flag,
team and game:

    {{Spotlight!Name}}, {{Spotlight!Headshot}}, {{Spotlight!Line}} (SCC VALORANT)...

"Head to head" (the Head to Head board): a player from each team, the top
one by the game's stats unless one is picked in Control, with four of
their numbers side by side (the game's own: VALORANT K/D/A, ADR or first
kills, KP%, ACS):

    {{Head to head!Left name}}, {{Head to head!Left headshot}},
    {{Head to head!Row 1 title}}, {{Head to head!Left row 1}} ...
"""

import re

from . import matchstats
from .stats import GAMES, _kd, _show, _values
from .teams import player_picture

SIDES = ("left", "right")
# The four rows for each game; "adr|fk": ADR when the HUD reports it, else first kills.
ROWS = {"valorant": ("kda", "adr|fk", "kp", "acs"), "lol": ("kda", "cs", "kp", "dmg"),
        "rl": ("goals", "saves", "assists", "score"), "overwatch": ("kda", "dmg", "kp", "healing"),
        "cod": ("kda", "dmg", "kp", "kd"), "r6": ("kdl", "entry", "kost", "eps")}
TITLES = {"kda": "K/D/A", "adr": "ADR", "fk": "FK", "kp": "KP%", "acs": "ACS", "cs": "CS", "dmg": "DMG",
          "healing": "HEAL", "kd": "K/D", "kdl": "K/D", "entry": "ENTRY", "kost": "KOST", "eps": "EPS", "goals": "GOALS", "saves": "SAVES", "assists": "AST", "score": "SCORE"}
EMPTY = {"kda": "0/0/0", "kp": "0%", "kd": "0.00"}
PICK = re.compile(r"^(left|right) ([1-9]|10)$")


def clean_spotlight(v):
    v = str(v or "")
    return v if PICK.match(v) else "left 1"


def _four(xs):
    xs = [str(x if x is not None else "").strip()[:40] for x in (xs if isinstance(xs, list) else [])[:4]]
    return xs + [""] * (4 - len(xs))


def clean_h2h(v):
    """{"left"/"right": "auto" or a roster number, "mode": "recent" (the game's
    stats: this game, or the last "count" saved matches) or "manual" (typed in
    Control: "manual" {"titles", "left", "right"}: four each)}."""
    v = v if isinstance(v, dict) else {}
    out = {}
    for side in SIDES:
        x = str(v.get(side) or "auto")
        out[side] = x if re.match(r"^([1-9]|10)$", x) else "auto"
    out["mode"] = "manual" if v.get("mode") == "manual" else "recent"
    out["count"] = matchstats.clean_count(v.get("count", 0))
    m = v.get("manual") if isinstance(v.get("manual"), dict) else {}
    out["manual"] = {k: _four(m.get(k)) for k in ("titles", "left", "right")}
    return out


def _player(team, n):
    players = (team or {}).get("players") or []
    return players[n - 1] if 0 < n <= len(players) else None


def _game_name(game):
    return {"League of Legends": "LEAGUE", "Rocket League": "ROCKET LEAGUE", "Call of Duty": "CALL OF DUTY",
            "Super Smash Bros. Ultimate": "SMASH"}.get(game, game or "")


def spotlight_rows(g, find, flag, eafc=None):
    """find(side) -> that side's team from the team list (or None); flag(country) -> its flag;
    eafc: the EA FC HUD's fields (see _solo)."""
    pick = clean_spotlight(g.get("spotlight"))
    side, n = pick.split()
    team = find(side) or {}
    gt = g[side]
    p = _player(team, int(n)) or {"name": "", "ign": "", "country": "", "photo": ""}
    short = gt.get("short") or team.get("short") or gt.get("name") or ""
    game = _game_name(team.get("game") or gt.get("game") or "")
    return [["Field", "Value"], ["Pick", pick], ["Side", side], ["Name", p["name"] or p["ign"]], ["ID", p["ign"]],
            ["Headshot", player_picture(p, team.get("game") or gt.get("game"))], ["Country", p["country"]], ["Flag", flag(p["country"]) if p["country"] else ""],
            ["Team", gt.get("name") or team.get("name", "")], ["Team short", short],
            ["Team logo", gt.get("logo") or team.get("logo", "")], ["Team color", gt.get("color", "")],
            ["Game", game], ["Line", " ".join(x for x in (short, game) if x)]] + _names(find) + _solo(g, find, eafc)


def _solo(g, find, eafc=None):
    """One player a side (the EAFC overlay): the name the player typed in
    their Player Cam (the EA FC HUD's left_typed / right_typed, by Global
    side), else player 1 of the team's roster in the Teams tab, else the
    team's name in Global; and the camera border's player: the one picked by
    name in Control's Camera player list, on whichever side they are now (so
    it follows them through a side swap), else the left or right one
    (cam_side).

    "Pitch left name" / "Pitch right name": the players under the EA FC HUD's
    two cam boxes. The team on top of the score bug (Global left) starts on
    the left of the pitch; after HALF TIME (the HUD's half) the two swap,
    while the bug stays as it is."""
    eafc = eafc or {}
    out = {}
    for side in SIDES:
        typed = str(eafc.get(f"{side}_typed") or "").strip()
        p = _player(find(side), 1) or {}
        out[side] = typed or p.get("name") or p.get("ign") or g[side].get("name") or ""
    cam = "right" if g.get("cam_side") == "right" else "left"
    who = str(g.get("cam_player") or "").strip().casefold()
    if who:
        cam = next((side for side in (cam, "left", "right") if out[side].strip().casefold() == who), cam)
    half = str(eafc.get("half") or "") not in ("", "0")
    pitch = ("right", "left") if half else ("left", "right")
    return [["Left solo", out["left"]], ["Right solo", out["right"]], ["Cam side", cam], ["Cam name", out[cam]],
            ["Pitch left name", out[pitch[0]]], ["Pitch right name", out[pitch[1]]]]


def _names(find):
    """Both teams' players, for Control's pickers: "Left player 1"..."""
    out = []
    for side in SIDES:
        players = (find(side) or {}).get("players") or []
        out += [[f"{side.title()} player {n}", p.get("name") or p.get("ign") or ""] for n, p in enumerate(players[:10], 1)]
    return out


def _rank(game, p):
    v = _values(game, p)
    first = v.get(ROWS.get(game, ROWS["valorant"])[-1])   # (ACS, damage... when it's a number)
    return ((first if isinstance(first, int) else p["stats"][0]), p["stats"][0], p["stats"][2], -p["stats"][1])


def _value(key, game, p, team_kills):
    if p is None:
        return EMPTY.get(key, "0")
    v = _values(game, p)
    if key == "kp":
        k, _, a = p["stats"]
        return f"{round(100 * (k + a) / team_kills)}%" if team_kills else "0%"
    if key == "kd":
        return _kd(p["stats"][0], p["stats"][1])
    return _show(key, v.get(key, ""))


GAME_KEYS = {name.lower(): key for key, name in GAMES.items()}
GAME_KEYS.update({"league": "lol", "val": "valorant", "rocket league": "rl", "call of duty": "cod", "siege": "r6"})


def _row_keys(game, has):
    """The game's four rows; "adr|fk": ADR when has("adr"), else first kills."""
    keys = []
    for k in ROWS.get(game, ROWS["valorant"]):
        if "|" in k:
            a, b = k.split("|")
            k = a if has(a) else b
        keys.append(k)
    return keys


def _game_of(g, stats, saved):
    if stats and stats.get("game"):
        return stats["game"]
    for side in SIDES:
        k = GAME_KEYS.get(str(g[side].get("game") or "").strip().lower())
        if k:
            return k
    teams = {str(g[s].get("name") or "").strip().lower() for s in SIDES} - {""}
    for r in reversed(saved or []):
        if r.get("game") and teams & {str(r[s]["name"]).strip().lower() for s in SIDES}:
            return r["game"]
    return "valorant"


def h2h_rows(g, stats, find, ign_match, saved=None):
    """stats: the game's stats (stats.read's dict, or None). find(side) -> the
    side's team; ign_match(team, name) -> the roster player the game calls name.
    saved: the saved matches (matchstats), for "Recent match data" over the
    last N matches. Control's "Fill in data manually" uses the numbers typed there."""
    h = clean_h2h(g.get("h2h"))
    picks, mode, count = h, h["mode"], h["count"]
    recent = mode == "recent" and count != 0
    game = _game_of(g, stats, saved) if (recent or mode == "manual") else ((stats or {}).get("game") or "valorant")
    if recent:
        has = lambda a: any((p.get("values") or {}).get(a) not in (None, "") for r in saved or [] if r.get("game") == game   # noqa: E731
                            for _, p in matchstats._players(r))
    else:
        players = [p for side in SIDES for p in ((stats or {}).get(side) or {}).get("players", []) if p["name"]]
        has = lambda a: any((p.get("values") or {}).get(a) not in (None, "") for p in players)   # noqa: E731
    keys = _row_keys(game, has)
    titles = [TITLES.get(k, k.upper()) for k in keys]
    if mode == "manual":
        titles = [t or titles[i] for i, t in enumerate(h["manual"]["titles"])]
        status, source = "MANUAL", ""
    elif recent:
        status, source = "RECENT", matchstats.count_label(count)
    else:
        status, source = ("LIVE" if stats else ""), (matchstats.count_label(0) if stats else "")
    out = [["Field", "Value"], ["Game", game], ["Status", status], ["Mode", mode], ["Source", source],
           ["Matches", "" if mode == "manual" else str(count)]]
    out += [[f"Row {i + 1} title", t] for i, t in enumerate(titles)]
    for side in SIDES:
        S = side.title()
        team = find(side) or {}
        gt = g[side]
        team_name = gt.get("name") or team.get("name", "")
        pick = picks[side]
        role, games = "", ""
        if mode == "manual":
            roster_p = _player(team, 1 if pick == "auto" else int(pick)) or {}
            name = roster_p.get("name") or roster_p.get("ign") or ""
            ign = roster_p.get("ign") or ""
            values = [v or EMPTY.get(keys[i], "0") for i, v in enumerate(h["manual"][side])]
        elif recent:
            roster_p, agg, n = _recent_player(saved or [], game, team, team_name, pick, count, keys, ign_match)
            roster_p = roster_p or {}
            name = roster_p.get("name") or roster_p.get("ign") or agg.get("_name", "")
            ign = roster_p.get("ign") or agg.get("_name", "")
            role = agg.get("_character", "")
            values = [agg.get(k, EMPTY.get(k, "0")) if n else EMPTY.get(k, "0") for k in keys]
            games = str(n)
        else:
            sp = [p for p in ((stats or {}).get(side) or {}).get("players", []) if p["name"]]
            team_kills = sum(p["stats"][0] for p in sp)
            roster_p, stat_p = None, None
            if pick == "auto":
                if sp:
                    stat_p = max(sp, key=lambda p: _rank(game, p))
                    roster_p = ign_match(team, stat_p["name"])
                else:
                    roster_p = _player(team, 1)
            else:
                roster_p = _player(team, int(pick))
                if roster_p:
                    ids = {x.lower() for x in (roster_p.get("ign"), roster_p.get("name")) if x}
                    stat_p = next((p for p in sp if p["name"].lower() in ids), None)
                elif int(pick) <= len(sp):
                    stat_p = sp[int(pick) - 1]
            roster_p = roster_p or {}
            name = roster_p.get("name") or roster_p.get("ign") or (stat_p or {}).get("name", "")
            ign = roster_p.get("ign") or (stat_p or {}).get("name", "")
            role = (stat_p or {}).get("character", "")
            values = [_value(k, game, stat_p, team_kills) for k in keys]
            games = "1" if stat_p else ""
        out += [[f"{S} name", name], [f"{S} ID", ign],
                [f"{S} headshot", player_picture(roster_p, team.get("game") or game)], [f"{S} role", role],
                [f"{S} team", team_name],
                [f"{S} team short", gt.get("short") or team.get("short", "") or gt.get("name", "")],
                [f"{S} team logo", gt.get("logo") or team.get("logo", "")], [f"{S} pick", pick], [f"{S} games", games]]
        out += [[f"{S} row {i + 1}", v] for i, v in enumerate(values)]
    # The two teams against each other in the saved matches (the same last N; "This game": all of them).
    w1, w2, played = matchstats.meetings(saved or [], g["left"].get("name"), g["right"].get("name"), count if recent else -1)
    out += [["Left series wins", str(w1)], ["Right series wins", str(w2)], ["Meetings", str(played)],
            ["Record", f"{w1}-{w2}" if played else ""]]
    return out


def _recent_player(saved, game, team, team_name, pick, count, keys, ign_match):
    """(roster player or None, their numbers over their last `count` matches, games)."""
    if pick != "auto":
        roster_p = _player(team, int(pick))
        if not roster_p:
            return None, {}, 0
        games = matchstats.player_games(saved, game, (roster_p.get("ign"), roster_p.get("name")), count)
        agg, n = matchstats.aggregate(game, games)
        if games:
            agg["_character"] = games[0][2].get("character", "")
        return roster_p, agg, n
    best = None
    for ign in matchstats.team_players(saved, game, team_name, count):
        games = matchstats.player_games(saved, game, (ign,), count)
        agg, n = matchstats.aggregate(game, games)
        if not n:
            continue
        agg["_name"], agg["_character"] = ign, games[0][2].get("character", "")
        rank = matchstats.rank_key(game, agg, keys)
        if best is None or rank > best[0]:
            best = (rank, ign, agg, n)
    if not best:
        return _player(team, 1), {}, 0
    _, ign, agg, n = best
    return ign_match(team, ign), agg, n
