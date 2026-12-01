"""Post-game stats for the series summary and MVP / individual stats pages,
BLAST R6 style: each player's EPS, K/D, Entry, KOST, KPR, plants and the
operators they played, map by map and over the series, sent to the GFX
Engine's Team stats and Player stats (the operators in the champion picture,
taking turns every few seconds).

Where they come from: Siege's own Match Replay files (the game writes one
.rec file per round in its MatchReplay folder, on the PC that hosts or
spectates the custom match), read with r6-dissect
(github.com/redraskal/r6-dissect, MIT), bundled as bin/r6-dissect.exe. From
each round's kill feed:

    K/D     kills-deaths ("18-27")
    Entry   opening kills / opening deaths ("3/4"): the round's first kill
    KOST    the share of rounds with a Kill, an Objective (plant or defuse),
            Survived, or Traded (their killer killed by a teammate within
            TRADE_SECS)
    KPR     kills per round
    Plant   defuser plants
    Ops     the operators played, most played first
    EPS     BLAST's own player score isn't published, so this is ours, on the
            same scale (100 = an average player): 45% kills per round, 35%
            KOST, 20% survival, each against a typical pro's. A number typed
            in replaces it.

Every number can also be typed in (or corrected) on the Post-game Stats page,
and that's what's kept: a replay read again fills in only what it has.
r6-dissect was last updated for Year 10 Season 3 (September 2025): newer
replays may not read, then the stats are typed in.
"""

import glob
import json
import os
import subprocess
import sys
import threading
import time

from .config import DATA_DIR, RESOURCE_DIR
from .log import log
from .names import same_player

TRADE_SECS = 10
STATS_PATH = os.path.join(DATA_DIR, "stats.json")
FIELDS = ("kills", "deaths", "assists", "entry_kills", "entry_deaths", "kost_rounds", "rounds", "plants", "score", "hs")
# A typical pro's numbers (EPS 100): kills per round, KOST, survival.
TYPICAL = {"kpr": 0.75, "kost": 0.65, "srv": 0.40}


def blank_player(name=""):
    return dict({k: 0 for k in FIELDS}, name=name, ops=[], eps="")


def blank_map():
    return {"left": [blank_player() for _ in range(5)], "right": [blank_player() for _ in range(5)],
            "source": "", "at": 0, "map": "", "match": ""}


def blank():
    return {"maps": {}}


# --- the numbers ---------------------------------------------------------------

def _n(p, k):
    try:
        return int(p.get(k) or 0)
    except (TypeError, ValueError):
        return 0


def kd(p):
    return f"{_n(p, 'kills')}-{_n(p, 'deaths')}"


def entry(p):
    return f"{_n(p, 'entry_kills')}/{_n(p, 'entry_deaths')}"


def kost_known(p):
    """False when the numbers came off the scoreboard, which hasn't got KOST
    (and none was typed in)."""
    return p.get("kost_known", True) is not False


def kost(p):
    r = _n(p, "rounds")
    if not kost_known(p):
        return "-"
    return f"{round(100 * _n(p, 'kost_rounds') / r)}%" if r else "0%"


def kpr(p):
    r = _n(p, "rounds")
    return f"{_n(p, 'kills') / r:.2f}" if r else "0.00"


def eps_calc(p):
    """Our EPS (see the top): 100 = a typical pro."""
    r = _n(p, "rounds")
    if not r:
        return 0
    k = _n(p, "kills") / r / TYPICAL["kpr"]
    s = max(0, r - _n(p, "deaths")) / r / TYPICAL["srv"]
    if not kost_known(p):    # (off the scoreboard: kills and survival only, same scale)
        return round(100 * (0.45 * k + 0.20 * s) / 0.65)
    o = _n(p, "kost_rounds") / r / TYPICAL["kost"]
    return round(100 * (0.45 * k + 0.35 * o + 0.20 * s))


def eps(p):
    """The EPS typed in, else ours."""
    v = p.get("eps")
    if v not in (None, ""):
        try:
            return int(float(v))
        except (TypeError, ValueError):
            pass
    return eps_calc(p)


def merge_ops(lists):
    """Operators from several maps / rounds, most played first: [[name, rounds]...] or [name...]."""
    count, order = {}, []
    for ops in lists:
        for o in ops or ():
            name, n = (o[0], int(o[1])) if isinstance(o, (list, tuple)) else (o, 1)
            if name not in count:
                order.append(name)
            count[name] = count.get(name, 0) + n
    return [[o, count[o]] for o in sorted(order, key=lambda o: (-count[o], order.index(o)))]


def series(data):
    """Every map's players added up, by name (the order of the first map
    they're in); a side's slots without a name stay empty. EPS: each map's
    (typed or ours), averaged over the rounds."""
    out = {}
    maps = [data["maps"][k] for k in sorted(data.get("maps") or {}, key=lambda k: int(k))]
    for side in ("left", "right"):
        rows, by = [], {}
        for m in maps:
            for p in m.get(side) or []:
                if not p.get("name"):
                    continue
                key = p["name"].lower()
                if key not in by:
                    by[key] = dict(blank_player(p["name"]), _eps=0)
                    rows.append(by[key])
                t = by[key]
                for f in FIELDS:
                    t[f] += _n(p, f)
                t["_eps"] += eps(p) * _n(p, "rounds")
                t["kost_known"] = kost_known(t) and kost_known(p)
                t["ops"] = merge_ops([t["ops"], p.get("ops")])
        for t in rows:
            t["eps"] = round(t.pop("_eps") / t["rounds"]) if t["rounds"] else ""
            if t["eps"] == 0 and not t["rounds"]:
                t["eps"] = ""
        out[side] = (rows + [blank_player() for _ in range(5)])[:max(5, len(rows))]
    return out


# --- reading the replays -------------------------------------------------------

def dissect_exe():
    """The bundled r6-dissect, or one on the PATH / in the data folder."""
    name = "r6-dissect.exe" if sys.platform == "win32" else "r6-dissect"
    for p in (os.path.join(RESOURCE_DIR, "bin", name), os.path.join(DATA_DIR, name)):
        if os.path.isfile(p):
            return p
    for folder in os.environ.get("PATH", "").split(os.pathsep):
        p = os.path.join(folder, name)
        if folder and os.path.isfile(p):
            return p
    return None


def replay_folders():
    """Where Siege keeps its MatchReplay folder (Ubisoft Connect or Steam installs)."""
    roots = [os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"), os.environ.get("ProgramFiles", r"C:\Program Files")]
    out = []
    for r in roots:
        out += [os.path.join(r, "Ubisoft", "Ubisoft Game Launcher", "games", "Tom Clancy's Rainbow Six Siege", "MatchReplay"),
                os.path.join(r, "Steam", "steamapps", "common", "Tom Clancy's Rainbow Six Siege", "MatchReplay")]
    for d in "DEFGH":
        out += [rf"{d}:\SteamLibrary\steamapps\common\Tom Clancy's Rainbow Six Siege\MatchReplay",
                rf"{d}:\Ubisoft\Ubisoft Game Launcher\games\Tom Clancy's Rainbow Six Siege\MatchReplay"]
    return [p for p in out if os.path.isdir(p)]


def latest_match(folder):
    """The newest match's folder in a MatchReplay folder (or the folder itself
    when it's a match's)."""
    if not folder or not os.path.isdir(folder):
        return None
    if glob.glob(os.path.join(folder, "*.rec")):
        return folder
    subs = [p for p in glob.glob(os.path.join(folder, "*")) if os.path.isdir(p) and glob.glob(os.path.join(p, "*.rec"))]
    return max(subs, key=os.path.getmtime) if subs else None


def read_round(path, exe=None, timeout=30):
    """One .rec file -> r6-dissect's round JSON."""
    exe = exe or dissect_exe()
    if not exe:
        raise ValueError("r6-dissect isn't installed with this build")
    flags = 0x08000000 if sys.platform == "win32" else 0   # (no console window)
    out = subprocess.run([exe, path], capture_output=True, timeout=timeout, creationflags=flags)
    if out.returncode != 0 or not out.stdout.strip():
        raise ValueError((out.stderr or b"").decode("utf-8", "replace").strip()[-300:] or "r6-dissect couldn't read it")
    return json.loads(out.stdout.decode("utf-8", "replace").splitlines()[0])


def round_stats(rnd):
    """A round (r6-dissect's JSON) -> {username: {"team": index, kills, deaths,
    assists, entry_kills, entry_deaths, kost (0/1), score, hs}}."""
    players = {p.get("username"): p.get("teamIndex", 0) for p in rnd.get("players") or [] if p.get("username")}
    out = {u: dict(team=t, kills=0, deaths=0, assists=0, entry_kills=0, entry_deaths=0, kost=0, score=0, hs=0, plants=0, op="")
           for u, t in players.items()}
    for p in rnd.get("players") or []:
        if p.get("username") in out:
            op = (p.get("operator") or {}).get("name") if isinstance(p.get("operator"), dict) else p.get("operator")
            out[p["username"]]["op"] = str(op or "") if not str(op or "").isdigit() else ""
    for s in rnd.get("stats") or []:
        u = s.get("username")
        if u in out:
            out[u].update(score=int(s.get("score") or 0), assists=int(s.get("assists") or 0))
    feed = [e for e in rnd.get("matchFeedback") or [] if isinstance(e, dict)]
    # (time counts down: the first event has the highest timeInSeconds; keep the feed's order)
    kills = []
    for e in feed:
        if e.get("type") == "Kill" and e.get("username") in out and e.get("target") in out:
            kills.append((e["username"], e["target"], float(e.get("timeInSeconds") or 0), bool(e.get("headshot"))))
        elif e.get("type") == "Death" and e.get("username") in out:
            kills.append((None, e["username"], float(e.get("timeInSeconds") or 0), False))
    objective = {e.get("username") for e in feed if e.get("type") in ("DefuserPlantComplete", "DefuserDisableComplete")}
    for e in feed:
        if e.get("type") == "DefuserPlantComplete" and e.get("username") in out:
            out[e["username"]]["plants"] += 1
    died, traded = set(), set()
    for i, (killer, victim, t, hs) in enumerate(kills):
        if killer:
            out[killer]["kills"] += 1
            out[killer]["hs"] += 1 if hs else 0
        out[victim]["deaths"] += 1
        died.add(victim)
        if i == 0:
            if killer:
                out[killer]["entry_kills"] += 1
            out[victim]["entry_deaths"] += 1
        # Traded: the killer dies to the victim's team within TRADE_SECS.
        if killer:
            for k2, v2, t2, _ in kills[i + 1:]:
                if t - t2 > TRADE_SECS:
                    break
                if v2 == killer and k2 and out[k2]["team"] == out[victim]["team"]:
                    traded.add(victim)
                    break
    for u, p in out.items():
        p["kost"] = 1 if p["kills"] or u in objective or u not in died or u in traded else 0
    return out


def match_stats(rounds):
    """Every round's stats added up, per player: {username: {team, FIELDS..., hs}}."""
    total = {}
    for rnd in rounds:
        for u, s in round_stats(rnd).items():
            t = total.setdefault(u, dict(blank_player(u), team=s["team"]))
            for k in ("kills", "deaths", "assists", "entry_kills", "entry_deaths", "score", "hs", "plants"):
                t[k] += s[k]
            t["kost_rounds"] += s["kost"]
            t["rounds"] += 1
            if s["op"]:
                t["ops"] = merge_ops([t["ops"], [s["op"]]])
    return total


def assign_sides(total, rosters):
    """Which team index is the left team: the one whose players match the left
    roster's names more (rosters: {"left": [names], "right": [names]}), else 0."""
    score = {0: 0, 1: 0}
    for u, p in total.items():
        if any(same_player(u, n) for n in rosters.get("left") or ()):
            score[p["team"]] = score.get(p["team"], 0) + 1
        if any(same_player(u, n) for n in rosters.get("right") or ()):
            score[p["team"]] = score.get(p["team"], 0) - 1
    left = 1 if score.get(1, 0) > score.get(0, 0) else 0
    out = {"left": [], "right": []}
    for u, p in total.items():
        out["left" if p["team"] == left else "right"].append({k: v for k, v in p.items() if k != "team"})
    for side in out:
        out[side] = (sorted(out[side], key=lambda p: -p["kills"]) + [blank_player() for _ in range(5)])[:5]
    return out


class Stats:
    """The stats kept on disk (stats.json), map by map, and the replay watcher."""

    def __init__(self, path=STATS_PATH):
        self.path = path
        self.lock = threading.Lock()
        self.data = blank()
        self.status = ""
        self.on_change = None
        self._seen = {}
        self._stop = threading.Event()
        try:
            with open(path, encoding="utf-8") as f:
                saved = json.load(f)
            maps = {}
            for k, m in (saved.get("maps") or {}).items():
                if not str(k).isdigit() or not isinstance(m, dict):
                    continue
                m = dict(blank_map(), **m)
                for side in ("left", "right"):
                    rows = [dict(blank_player(), **(p or {})) for p in (m.get(side) or []) if isinstance(p, dict)][:5]
                    m[side] = rows + [blank_player() for _ in range(5 - len(rows))]
                maps[str(int(k))] = m
            self.data = {"maps": maps}
        except (OSError, ValueError, TypeError, AttributeError):
            pass

    def get(self):
        with self.lock:
            return json.loads(json.dumps(self.data))

    def map(self, n):
        return self.get()["maps"].get(str(int(n))) or blank_map()

    def _save(self, data):
        with self.lock:
            self.data = data
            os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=1)
            os.replace(tmp, self.path)
        if self.on_change:
            self.on_change()

    def save_map(self, n, m, source=None):
        data = self.get()
        if source is not None:
            m["source"] = source
        m["at"] = time.time()
        data["maps"][str(int(n))] = m
        self._save(data)

    def set_player(self, n, side, i, changes):
        """Typed on the page: {"name", "kills", "ops": "Ash, Thermite", "eps"...} for map n's player."""
        if side not in ("left", "right") or not 0 <= int(i) < 5 or not 1 <= int(n) <= 5:
            raise ValueError("which player?")
        m = self.map(n)
        p = m[side][int(i)]
        for k, v in (changes or {}).items():
            if k == "name":
                p["name"] = str(v or "").strip()[:32]
            elif k == "ops":
                names = [o.strip()[:20] for o in str(v or "").split(",") if o.strip()][:8]
                p["ops"] = [[o, 1] for o in names]
            elif k == "eps":
                p["eps"] = "" if str(v).strip() == "" else max(0, int(float(v)))
            elif k in FIELDS:
                if k == "kost_rounds":
                    p["kost_known"] = True
                try:
                    p[k] = max(0, int(float(v or 0)))
                except (TypeError, ValueError):
                    raise ValueError(f"{k}: type a number")
        src = m.get("source") or ""
        self.save_map(n, m, src if "by hand" in src else (src + ", corrected by hand" if src else "typed in by hand"))

    def clear(self, n=None):
        """Every map's stats (a new series), or one map's."""
        data = self.get()
        if n is None:
            data = blank()
        else:
            data["maps"].pop(str(int(n)), None)
        self._save(data)

    def swap(self):
        data = self.get()
        for m in data["maps"].values():
            m["left"], m["right"] = m["right"], m["left"]
        self._save(data)

    def read_replays(self, folder, rosters, n):
        """The newest match in the folder read into map n's stats (a match read
        before stays with the map it was read into)."""
        match = latest_match(folder)
        if not match:
            raise ValueError("No match replays (.rec files) in that folder")
        exe = dissect_exe()
        if not exe:
            raise ValueError("r6-dissect isn't installed with this build: type the stats in")
        for k, m in self.get()["maps"].items():
            if m.get("match") == os.path.basename(match):
                n = int(k)
        rounds, bad = [], 0
        for rec in sorted(glob.glob(os.path.join(match, "*.rec"))):
            try:
                rounds.append(read_round(rec, exe))
            except Exception as e:
                bad += 1
                log(f"Couldn't read the replay {os.path.basename(rec)}: {e}", "warn")
        if not rounds:
            raise ValueError("r6-dissect couldn't read this match's replays (a newer Siege season?): type the stats in")
        m = dict(blank_map(), **assign_sides(match_stats(rounds), rosters))
        m["map"] = ((rounds[-1].get("map") or {}).get("name") or "")
        m["match"] = os.path.basename(match)
        self.status = f"Map {n}: read {len(rounds)} round{'s' if len(rounds) != 1 else ''} of {m['match']}" + \
            (f" ({bad} couldn't be read)" if bad else "")
        self.save_map(n, m, f"match replay {m['match']}")
        log(f"Post-game stats: {self.status}")
        return self.status

    def read_board(self, teams, rosters, n, rounds=0):
        """A scoreboard read off the screen (scoreboard.py) into map n's stats:
        each player's kills, assists, deaths and points (and the map's rounds
        so far, from the round score), by name; what the scoreboard hasn't got
        (entry, KOST, plants, operators, EPS typed in) stays."""
        from .scoreboard import assign
        n = max(1, min(5, int(n or 1)))
        m = self.map(n)
        sides, swapped = assign(teams, rosters, m)
        read = 0
        for side in ("left", "right"):
            rows = m[side]
            free = list(range(5))
            place = {}
            for i, p in enumerate(sides[side][:5]):
                j = next((j for j in free if p["name"] and rows[j].get("name") and same_player(rows[j]["name"], p["name"])), None)
                if j is not None:
                    place[i] = j
                    free.remove(j)
            for i, p in enumerate(sides[side][:5]):
                if i not in place and free:
                    if not p["name"]:     # (its name wasn't read: the slot in the same place, as it is)
                        j = i if i in free else free[0]
                    else:
                        j = next((j for j in free if not rows[j].get("name")), free[0])
                        rows[j] = blank_player(p["name"])
                    place[i] = j
                    free.remove(j)
            for i, j in place.items():
                p = sides[side][i]
                rows[j]["name"] = rows[j].get("name") or p["name"]
                for k in ("kills", "assists", "deaths", "score"):
                    if p.get(k) is not None:
                        rows[j][k] = int(p[k])
                if rounds:
                    rows[j]["rounds"] = int(rounds)
                if not _n(rows[j], "kost_rounds"):
                    rows[j]["kost_known"] = False
                read += 1
        src = m.get("source") or ""
        self.status = f"Map {n}: read {read} players off the scoreboard" + (" (teams the other way up)" if swapped else "")
        self.save_map(n, m, src if src.startswith("match replay") else "scoreboard on screen")
        return self.status

    def watch(self, config, rosters, map_n):
        """While postgame.auto is on: a new round's replay is read in as it's written."""
        def run():
            while not self._stop.wait(5):
                cfg = config.get()["postgame"]
                if not cfg.get("auto"):
                    continue
                folder = cfg.get("replay_dir") or next(iter(replay_folders()), "")
                match = latest_match(folder)
                if not match:
                    continue
                recs = glob.glob(os.path.join(match, "*.rec"))
                key = (match, len(recs), max((os.path.getmtime(r) for r in recs), default=0))
                if self._seen.get("key") == key:
                    continue
                self._seen["key"] = key
                try:
                    self.read_replays(match, rosters(), map_n())
                except Exception as e:
                    self.status = str(e)
        threading.Thread(target=run, daemon=True, name="replays").start()

    def stop(self):
        self._stop.set()
