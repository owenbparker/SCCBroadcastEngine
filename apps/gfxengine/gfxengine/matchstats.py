"""Saved match stats: "Save stats and export data" (owen, 2026-12-10).

Each save keeps the match as it is now on this PC: both teams and the series
score from Global, the game's final stats (every player's numbers, from the
post-game readers), and the connected game HUDs' own fields (map picks and
bans, map scores...). One JSON file a save, in the app's data folder
(match-stats/, beside the workspaces), so every workspace and tournament on
the PC can call them back. A save is never thrown away: Delete moves its file
to match-stats/.deleted/.

They feed two graphics when Control is set to "Recent match data":
  - Recent Results: the team's latest saved matches (one row a series).
  - Head to Head: each player's numbers over their last N saved matches
    (5, 10, 15... or every one), and the two teams' record against each other.

A "match" is a series: saving after every map keeps each map, and saves on
the same day with the same two teams (and stage) are one series.
"""

import csv
import io
import json
import os
import re
import threading
import time
import uuid
import zipfile

from . import safefile
from .stats import GAMES, _kd, _values

SIDES = ("left", "right")
MAX_KEEP = 5000        # saved games read back (the newest)
COUNTS = (0, 3, 5, 10, 15, 20, 30, -1)   # Control's choices: 0 = this game (live), -1 = every saved match


def _low(v):
    return re.sub(r"\s+", " ", str(v or "")).strip().lower()


def ign_key(v):
    return str(v or "").split("#")[0].strip().lower()


def _id():
    return time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:6]


def _num(v):
    try:
        f = float(str(v).strip().rstrip("%"))
        return f
    except (TypeError, ValueError):
        return None


def clean_count(v):
    try:
        n = int(v)
    except (TypeError, ValueError):
        return 0
    return -1 if n < 0 else min(n, 500)


def count_label(n):
    return "THIS GAME" if n == 0 else "ALL MATCHES" if n < 0 else f"LAST {n} MATCH{'' if n == 1 else 'ES'}"


# --- making a save ------------------------------------------------------------------

def make(g, stats, feeds, previous=None, workspace="", tournament="", now=None):
    """A saved match from Global (g), the game's stats (stats.Stats.data, or
    None) and the connected HUDs' fields ({name: {"game", "rows"}}).
    previous: the saves so far (newest last), to find this one's series."""
    now = time.time() if now is None else now
    game = (stats or {}).get("game") or ""
    hud = {}
    for name, f in (feeds or {}).items():
        fields = {str(r[0]): r[1] for r in (f.get("rows") or [])[1:] if isinstance(r, (list, tuple)) and len(r) >= 2}
        hud[str(name)] = {"game": f.get("game", ""), "fields": fields}
        game = game or f.get("game", "")
    rec = {
        "version": 1, "id": _id(), "saved_at": now, "date": time.strftime("%Y-%m-%d", time.localtime(now)),
        "workspace": workspace, "tournament": tournament,
        "event": g.get("event", ""), "stage": g.get("stage", ""), "best_of": g.get("best_of", 3),
        "game": game, "game_name": GAMES.get(game, g.get("left", {}).get("game") or game),
        "left": {k: g["left"].get(k, "") for k in ("name", "short", "logo", "color", "score")},
        "right": {k: g["right"].get(k, "") for k in ("name", "short", "logo", "color", "score")},
        "stats": stats or None, "hud": hud,
    }
    rec["series_id"] = _series_of(rec, previous or [])
    rec["map"] = sum(1 for r in previous or [] if r.get("series_id") == rec["series_id"]) + 1
    return rec


def _teams(r):
    return frozenset((_low(r["left"]["name"]), _low(r["right"]["name"])))


def _series_of(rec, previous):
    """The series this save is a map of: the last save of the same day with the
    same two teams and stage, else a new one."""
    for r in reversed(previous):
        if r.get("date") == rec["date"] and _teams(r) == _teams(rec) and _low(r.get("stage")) == _low(rec["stage"]) \
                and _low(r.get("event")) == _low(rec["event"]):
            return r.get("series_id") or r["id"]
        if r.get("date") != rec["date"]:
            break
    return rec["id"]


def summary(r):
    """One line of the list in Control."""
    st = r.get("stats") or {}
    players = sum(1 for side in SIDES for p in ((st.get(side) or {}).get("players") or []) if p.get("name"))
    return {"id": r["id"], "date": r.get("date", ""), "saved_at": r.get("saved_at", 0), "game": r.get("game", ""),
            "game_name": r.get("game_name", ""), "event": r.get("event", ""), "stage": r.get("stage", ""),
            "team1": r["left"]["name"], "team2": r["right"]["name"],
            "score1": str(r["left"].get("score", "")), "score2": str(r["right"].get("score", "")),
            "map": r.get("map", 1), "series_id": r.get("series_id", r["id"]), "players": players,
            "map_score": f"{(st.get('left') or {}).get('score', '')}-{(st.get('right') or {}).get('score', '')}" if st else "",
            "tournament": r.get("tournament", ""), "workspace": r.get("workspace", "")}


# --- Recent Results from the saves ----------------------------------------------------

def series(records):
    """One result a series, oldest first: its last save's series score (or the
    map's score when the series score was never set)."""
    last = {}
    for r in records:
        last[r.get("series_id") or r["id"]] = r
    out = []
    for r in sorted(last.values(), key=lambda r: r.get("saved_at", 0)):
        s1, s2 = r["left"].get("score", 0), r["right"].get("score", 0)
        if not s1 and not s2 and r.get("stats"):
            s1, s2 = r["stats"]["left"].get("score", ""), r["stats"]["right"].get("score", "")
        label = " - ".join(x for x in (r.get("stage"), r.get("game_name") if not r.get("stage") else "") if x)
        out.append({"id": r.get("series_id") or r["id"], "label": label or r.get("event", ""), "date": r.get("date", ""),
                    "team1": r["left"]["name"], "score1": str(s1), "team2": r["right"]["name"], "score2": str(s2),
                    "_at": r.get("saved_at", 0)})
    return out


def results_list(records):
    """As Global "results" (results.py), for the Recent Results graphic."""
    return [{k: v for k, v in x.items() if not k.startswith("_")} for x in series(records)]


# --- Head to Head over the last N matches ----------------------------------------------

def _players(rec, side=None):
    st = rec.get("stats") or {}
    for s in ((side,) if side else SIDES):
        for p in (st.get(s) or {}).get("players") or []:
            if p.get("name"):
                yield s, p


def _side_of(rec, team):
    t = _low(team)
    return next((s for s in SIDES if t and _low(rec[s]["name"]) == t), None)


def _last_matches(recs, n):
    """The saves in the last n series (newest series first)."""
    if n < 0:
        return list(recs)
    seen, out = [], []
    for r in sorted(recs, key=lambda r: r.get("saved_at", 0), reverse=True):
        sid = r.get("series_id") or r["id"]
        if sid not in seen:
            if len(seen) >= n:
                continue
            seen.append(sid)
        out.append(r)
    return out


def player_games(records, game, ids, n):
    """[(save, side, player)] of the player (any of ids: in-game names) in their last n matches."""
    ids = {ign_key(i) for i in ids if ign_key(i)}
    mine = [r for r in records if (not game or r.get("game") == game)
            and any(ign_key(p["name"]) in ids for _, p in _players(r))]
    out = []
    for r in _last_matches(mine, n):
        for s, p in _players(r):
            if ign_key(p["name"]) in ids:
                out.append((r, s, p))
                break
    return out


def _fmt(x):
    if x is None:
        return "–"
    x = round(x, 1)
    return str(int(x)) if x == int(x) else f"{x:.1f}"


def aggregate(game, games):
    """A player's numbers over their saved games: an average a game (K/D/A,
    ACS, damage...), K/D and KP% from the totals. -> ({key: shown}, played)."""
    if not games:
        return {}, 0
    n = len(games)
    tot = {}
    k = d = a = team_kills = 0
    r6 = {"_ek": 0, "_ed": 0, "_kost": 0, "_rounds": 0, "eps_w": 0}
    for rec, side, p in games:
        st = p.get("stats") or [0, 0, 0]
        k, d, a = k + st[0], d + st[1], a + st[2]
        team_kills += sum((q.get("stats") or [0])[0] for _, q in _players(rec, side))
        for key, v in _values(game, p).items():
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                tot.setdefault(key, [0, 0])
                tot[key][0] += v
                tot[key][1] += 1
        vals = p.get("values") or {}
        for key in ("_ek", "_ed", "_kost", "_rounds"):
            r6[key] += int(vals.get(key) or 0)
        r6["eps_w"] += int(vals.get("eps") or 0) * int(vals.get("_rounds") or 0)
    avg = {key: s / c for key, (s, c) in tot.items() if c}
    out = {key: _fmt(v) for key, v in avg.items()}
    out["kills"], out["deaths"], out["assists"] = _fmt(k / n), _fmt(d / n), _fmt(a / n)
    out["kda"] = f"{_fmt(k / n)}/{_fmt(d / n)}/{_fmt(a / n)}"
    out["kd"] = _kd(k, d)
    out["kp"] = f"{round(100 * (k + a) / team_kills)}%" if team_kills else "0%"
    if game == "r6":
        out["kdl"] = f"{k}-{d}"
        out["entry"] = f"{r6['_ek']}/{r6['_ed']}"
        out["kost"] = f"{round(100 * r6['_kost'] / r6['_rounds'])}%" if r6["_rounds"] else "-"
        out["eps"] = str(round(r6["eps_w"] / r6["_rounds"])) if r6["_rounds"] else out.get("eps", "0")
    return out, n


def rank_key(game, agg, row_keys):
    """For "top player": the last H2H row when it's a number (ACS, score...), then kills."""
    first = _num(agg.get(row_keys[-1])) if row_keys else None
    return (first if first is not None else _num(agg.get("kills")) or 0, _num(agg.get("kills")) or 0)


def team_players(records, game, team, n):
    """In-game names that played for the team in its last n matches (most games first)."""
    mine = [r for r in records if (not game or r.get("game") == game) and _side_of(r, team)]
    counts = {}
    for r in _last_matches(mine, n):
        for _, p in _players(r, _side_of(r, team)):
            key = ign_key(p["name"])
            counts.setdefault(key, [0, p["name"]])[0] += 1
    return [v[1] for v in sorted(counts.values(), key=lambda v: -v[0])]


def meetings(records, team1, team2, n):
    """The two teams' series against each other (last n): (team1 wins, team2 wins, played)."""
    pair = frozenset((_low(team1), _low(team2)))
    w1 = w2 = 0
    played = series([r for r in records if _teams(r) == pair])
    if n >= 0:
        played = played[-n:] if n else []
    for x in played:
        a, b = _num(x["score1"]), _num(x["score2"])
        if a is None or b is None or a == b:
            continue
        winner = x["team1"] if a > b else x["team2"]
        if _low(winner) == _low(team1):
            w1 += 1
        else:
            w2 += 1
    return w1, w2, len(played)


# --- exports ----------------------------------------------------------------------------

PLAYER_COLS = ("Saved", "Date", "Event", "Stage", "Game", "Series", "Map", "Team", "Opponent", "Side",
               "Series score", "Map score", "Player", "Character", "Kills", "Deaths", "Assists", "K/D")
MATCH_COLS = ("Saved", "Date", "Event", "Stage", "Game", "Series", "Map", "Team 1", "Score 1", "Score 2", "Team 2",
              "Map score 1", "Map score 2", "Tournament", "Workspace")


def _when(r):
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(r.get("saved_at", 0)))


def players_csv(records):
    extra = []
    for r in records:
        for _, p in _players(r):
            for k in (p.get("values") or {}):
                if not k.startswith("_") and k not in extra:
                    extra.append(k)
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(list(PLAYER_COLS) + [k.upper() for k in extra])
    for r in records:
        st = r.get("stats") or {}
        for side, p in _players(r):
            other = "right" if side == "left" else "left"
            s = p.get("stats") or [0, 0, 0]
            vals = p.get("values") or {}
            w.writerow([_when(r), r.get("date", ""), r.get("event", ""), r.get("stage", ""), r.get("game_name", ""),
                        r.get("series_id", ""), r.get("map", 1), r[side]["name"], r[other]["name"], side,
                        f"{r[side].get('score', '')}-{r[other].get('score', '')}",
                        f"{(st.get(side) or {}).get('score', '')}-{(st.get(other) or {}).get('score', '')}",
                        p.get("name", ""), p.get("character", ""), s[0], s[1], s[2], _kd(s[0], s[1])]
                       + ["" if vals.get(k) is None else vals.get(k) for k in extra])
    return buf.getvalue()


def matches_csv(records):
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(MATCH_COLS)
    for r in records:
        st = r.get("stats") or {}
        w.writerow([_when(r), r.get("date", ""), r.get("event", ""), r.get("stage", ""), r.get("game_name", ""),
                    r.get("series_id", ""), r.get("map", 1), r["left"]["name"], r["left"].get("score", ""),
                    r["right"].get("score", ""), r["right"]["name"], (st.get("left") or {}).get("score", ""),
                    (st.get("right") or {}).get("score", ""), r.get("tournament", ""), r.get("workspace", "")])
    return buf.getvalue()


def export_zip(records):
    """matches.csv + players.csv (open in Excel) + matches.json (everything saved)."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        # (a BOM so Excel reads names with accents right)
        z.writestr("matches.csv", "﻿" + matches_csv(records))
        z.writestr("players.csv", "﻿" + players_csv(records))
        z.writestr("matches.json", json.dumps(records, indent=1, ensure_ascii=False))
    return buf.getvalue()


def export_name(records):
    if len(records) == 1:
        r = records[0]
        name = f"{r.get('date', '')} {r['left'].get('short') or r['left']['name']} vs {r['right'].get('short') or r['right']['name']}"
        name += f" map {r.get('map', 1)}" if r.get("map", 1) > 1 else ""
    else:
        name = f"SCC match stats {time.strftime('%Y-%m-%d')}"
    return re.sub(r"[^\w\- .()&]+", "", name).strip() or "match stats"


# --- the folder --------------------------------------------------------------------------

class MatchStore:
    """The saves on this PC (DATA_DIR/match-stats), kept in memory too."""

    def __init__(self, folder):
        self.folder = folder
        self.lock = threading.Lock()
        self.rev = 0
        self.records = []
        self._load()

    def _load(self):
        out = []
        if os.path.isdir(self.folder):
            for name in sorted(os.listdir(self.folder))[-MAX_KEEP:]:
                if not name.endswith(".json"):
                    continue
                r = safefile.read_json(os.path.join(self.folder, name), None, what=f"Saved match stats ({name})")
                if isinstance(r, dict) and r.get("id") and isinstance(r.get("left"), dict) and isinstance(r.get("right"), dict):
                    out.append(r)
        out.sort(key=lambda r: r.get("saved_at", 0))
        self.records = out

    def all(self):
        with self.lock:
            return list(self.records)

    def get(self, rid):
        return next((r for r in self.all() if r["id"] == rid), None)

    def save(self, g, stats, feeds, workspace="", tournament=""):
        with self.lock:
            rec = make(g, stats, feeds, self.records, workspace, tournament)
            os.makedirs(self.folder, exist_ok=True)
            safefile.write_json(os.path.join(self.folder, rec["id"] + ".json"), rec, sync=True, indent=1)
            self.records.append(rec)
            self.rev += 1
            return rec

    def delete(self, rid):
        """Moved to .deleted/, never thrown away."""
        with self.lock:
            src = os.path.join(self.folder, re.sub(r"[^\w\-]", "", str(rid)) + ".json")
            if not os.path.isfile(src):
                raise KeyError("No such saved match")
            bin_ = os.path.join(self.folder, ".deleted")
            os.makedirs(bin_, exist_ok=True)
            os.replace(src, os.path.join(bin_, os.path.basename(src)))
            self.records = [r for r in self.records if r["id"] != rid]
            self.rev += 1

    def restore_all(self):
        """Puts back every deleted save."""
        bin_ = os.path.join(self.folder, ".deleted")
        n = 0
        with self.lock:
            if os.path.isdir(bin_):
                for name in os.listdir(bin_):
                    if name.endswith(".json") and not os.path.exists(os.path.join(self.folder, name)):
                        os.replace(os.path.join(bin_, name), os.path.join(self.folder, name))
                        n += 1
            self._load()
            self.rev += 1
        return n
