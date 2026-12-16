"""Rocket League stats to CSV, by itself, as the game sends them (owen, 2026-12-16).

Nothing to press: while the HUD reads a match (Stats API on this PC, or an
observer PC sending it here) these files in the CSV folder stay up to date:

- "Live - players.csv"      the match being played now, one row per player,
                            rewritten a few times a second.
- "Matches\\<date> <time> <Blue> vs <Orange>.csv"
                            the same rows for that one match, kept up to
                            date during it and marked Final when it ends.
- "All players.csv"         one row per player per finished match (appended).
- "All matches.csv"         one row per finished match (appended).
- "All goals.csv"           one row per goal, written the moment it's scored.

Data is never lost: the "All" files are only ever added to; a match's own file
is only rewritten with the same rows or more; players who leave keep their last
stats; and what's been written is remembered (csv-export.json in the HUD's data
folder), so a HUD restart in the middle of a match carries on in the same file
and a finished match is never added twice. A file open in Excel (which
locks it) is written again as soon as it's closed; nothing is dropped.
The demo match is never written.
"""

import csv
import io
import json
import os
import re
import threading
import time

LIVE_FILE = "Live - players.csv"
ALL_PLAYERS = "All players.csv"
ALL_MATCHES = "All matches.csv"
ALL_GOALS = "All goals.csv"
MATCH_DIR = "Matches"
WRITE_EVERY = 0.25          # seconds between rewrites of the live files (as the game sends, 4 a second at most)
RETRY_EVERY = 3            # seconds between tries at a file another program has open
KEEP_MATCHES = 200          # matches remembered in csv-export.json

PLAYER_COLUMNS = [
    "Match ID", "Date", "Start time", "Status", "Arena", "Event", "Stage",
    "Blue team", "Orange team", "Blue goals", "Orange goals",
    "Side", "Team", "Player", "Platform ID",
    "Score", "Goals", "Assists", "Saves", "Shots", "Shooting %", "Touches", "Demos",
    "Result", "Left early", "Updated",
]
MATCH_COLUMNS = [
    "Match ID", "Date", "Start time", "End time", "Status", "Arena", "Event", "Stage", "Best of",
    "Blue team", "Orange team", "Blue goals", "Orange goals", "Winner", "Overtime",
    "Blue shots", "Orange shots", "Blue saves", "Orange saves", "Blue demos", "Orange demos",
]
GOAL_COLUMNS = [
    "Match ID", "Date", "Time", "Arena", "Blue team", "Orange team", "Goal #",
    "Side", "Team", "Scorer", "Assist", "Goal speed (km/h)", "Clock", "Overtime",
    "Blue goals", "Orange goals",
]

SIDES = ("Blue", "Orange")


def _safe(text, limit=40):
    """A file-name-safe piece of text."""
    text = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "", str(text or "")).strip(" .")
    return text[:limit] or "Team"


def _clock(seconds, overtime=False):
    s = max(int(seconds or 0), 0)
    return ("+" if overtime else "") + f"{s // 60}:{s % 60:02d}"


def _csv_text(columns, rows):
    out = io.StringIO()
    w = csv.DictWriter(out, columns, extrasaction="ignore", lineterminator="\r\n")
    w.writeheader()
    w.writerows(rows)
    return out.getvalue()


def default_folder(data_dir):
    """Documents\\SCC Rocket League stats in the installed app (when there's a
    Documents folder), else stats-csv in the HUD's data folder."""
    docs = os.path.join(os.path.expanduser("~"), "Documents")
    if os.environ.get("SCCBE_DATA") and os.path.isdir(docs):
        return os.path.join(docs, "SCC Rocket League stats")
    return os.path.join(data_dir, "stats-csv")


class CsvExport:
    def __init__(self, config, data_dir, log=lambda *a, **k: None, clock=time.time):
        self.config = config
        self.data_dir = data_dir
        self.log = log
        self.now = clock
        self.state_path = os.path.join(data_dir, "csv-export.json")
        self._lock = threading.RLock()
        self._saved = self._load()          # {"matches": {guid: {...}}, "order": [guid, ...]}
        self._match = None                  # the match being written: an entry of _saved["matches"]
        self._dirty = False
        self._last_write = 0.0
        self._pending = {}                  # file -> text not yet written (locked by Excel)
        self._appends = []                  # (file, columns, rows) not yet added
        self._warned = set()
        self.last_error = ""
        self.last_written = 0.0
        self.files_written = 0
        self._timer = None
        self._retry_timer = None            # (a file Excel had open: tried again every few seconds)
        self._local_guid = ""               # a match the game sends no MatchGuid for (offline)

    # --- settings -------------------------------------------------------------------

    def settings(self):
        s = self.config.get().get("csv_export") or {}
        return {"on": s.get("on", True) is not False, "folder": (s.get("folder") or "").strip() or default_folder(self.data_dir)}

    def folder(self):
        return self.settings()["folder"]

    def info(self):
        s = self.settings()
        m = self._match
        return {"on": s["on"], "folder": s["folder"], "default": default_folder(self.data_dir),
                "last_written": self.last_written, "age": round(self.now() - self.last_written, 1) if self.last_written else None,
                "files": self.files_written, "error": self.last_error, "waiting": sorted(self._pending),
                "match": os.path.join(MATCH_DIR, m["file"]) if m else "", "status": m["status"] if m else ""}

    # --- remembered between runs -----------------------------------------------------

    def _load(self):
        try:
            with open(self.state_path, encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict) and isinstance(data.get("matches"), dict):
                data.setdefault("order", list(data["matches"]))
                return data
        except (OSError, ValueError):
            pass
        return {"matches": {}, "order": []}

    def _store(self):
        order = self._saved["order"]
        for guid in order[:-KEEP_MATCHES]:
            self._saved["matches"].pop(guid, None)
        self._saved["order"] = order[-KEEP_MATCHES:]
        try:
            os.makedirs(self.data_dir, exist_ok=True)
            tmp = self.state_path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self._saved, f)
            os.replace(tmp, self.state_path)
        except OSError as e:
            self._warn("state", f"Couldn't remember the CSV export ({e})")

    # --- from the app --------------------------------------------------------------------

    def feed(self, event, data, state, cfg=None):
        """One Stats API message, after GameState took it. state: the GameState."""
        if not self.settings()["on"]:
            return
        data = data if isinstance(data, dict) else {}
        with self._lock:
            cfg = cfg or self.config.get()
            if event == "MatchCreated":
                self._local_guid = ""
            guid = state.match_guid or data.get("MatchGuid") or ""
            if not guid and event == "UpdateState" and state.players:
                # (no MatchGuid from the game, offline: one made up here, until the next match)
                self._local_guid = self._local_guid or "local-" + time.strftime("%Y%m%d-%H%M%S", time.localtime(self.now()))
                guid = self._local_guid
            if event == "UpdateState" and guid:
                self._open(guid, state, cfg)
                if self._update(state, cfg):
                    self._dirty = True
            if self._match is None:
                return
            if event == "GoalScored":
                self._goal(data, state, cfg)
            elif event == "MatchEnded" or (event == "UpdateState" and state.phase in ("ended", "podium") and state.winner is not None):
                self._finish(state, cfg, "Final")
            elif event == "MatchDestroyed" and self._match["status"] == "Live":
                # (the lobby closed before the end: kept, as not finished, when anyone did anything)
                if any(p.get("Score") or p.get("Touches") for p in self._match["players"].values()):
                    self._finish(state, cfg, "Not finished")
            self._flush()

    def _open(self, guid, state, cfg):
        m = self._saved["matches"].get(guid)
        if m is None:
            now = self.now()
            blue, orange = self._team_names(state, cfg)
            lt = time.localtime(now)
            name = f"{time.strftime('%Y-%m-%d %H%M', lt)} {_safe(blue)} vs {_safe(orange)}"
            existing = {e["file"] for e in self._saved["matches"].values()}
            file, n = name + ".csv", 2
            while file in existing or os.path.exists(os.path.join(self.folder(), MATCH_DIR, file)):
                file, n = f"{name} ({n}).csv", n + 1
            m = {"guid": guid, "file": file, "started": now, "ended": None, "status": "Live",
                 "date": time.strftime("%Y-%m-%d", lt), "time": time.strftime("%H:%M:%S", lt),
                 "players": {}, "goals": 0, "totals_written": False}
            self._saved["matches"][guid] = m
            self._saved["order"].append(guid)
            self._store()
            self.log(f'Stats to CSV: new match, writing "{os.path.join(MATCH_DIR, file)}"')
        elif m is not self._match and self._match is None:
            self.log(f'Stats to CSV: carrying on "{os.path.join(MATCH_DIR, m["file"])}"')
        self._match = m

    def _team_names(self, state, cfg):
        names = []
        for i, side in enumerate(("left", "right")):
            t = cfg.get(side) or {}
            names.append(t.get("name") or (state.teams[i].get("name") if i < len(state.teams) else "") or SIDES[i])
        return names

    def _update(self, state, cfg):
        """The match's numbers from the GameState; True when anything changed."""
        m = self._match
        if m["status"] != "Live":
            return False
        before = json.dumps([m.get("head"), m["players"]], sort_keys=True)
        blue, orange = self._team_names(state, cfg)
        m["head"] = {"Arena": state.arena, "Event": cfg.get("event") or "", "Stage": cfg.get("stage") or "",
                     "Blue team": blue, "Orange team": orange,
                     "Blue goals": state.teams[0].get("score", 0), "Orange goals": state.teams[1].get("score", 0),
                     "Best of": cfg.get("best_of") or "", "Overtime": "Yes" if state.overtime else "No"}
        for p in state.players:
            team = p.get("team")
            if team not in (0, 1):
                continue
            key = f"{team}:{p.get('id') or p.get('name')}"
            shots, goals = int(p.get("shots") or 0), int(p.get("goals") or 0)
            old = m["players"].get(key) or {}
            row = {"Side": SIDES[team], "Player": p.get("name") or old.get("Player", ""), "Platform ID": p.get("id") or "",
                   "Score": p.get("score", 0), "Goals": goals, "Assists": p.get("assists", 0), "Saves": p.get("saves", 0),
                   "Shots": shots, "Shooting %": round(100 * goals / shots, 1) if shots else 0,
                   "Touches": p.get("touches", 0), "Demos": p.get("demos", 0),
                   "Left early": "Yes" if p.get("left") else "No"}
            # (never fewer than already written: a restart's first numbers can't take stats away)
            for k in ("Score", "Goals", "Assists", "Saves", "Shots", "Touches", "Demos"):
                try:
                    row[k] = max(int(row[k] or 0), int(old.get(k) or 0))
                except (TypeError, ValueError):
                    pass
            row["Shooting %"] = round(100 * row["Goals"] / row["Shots"], 1) if row["Shots"] else 0
            m["players"][key] = row
        # players this GameState no longer lists (it dropped them after a restart) stay, marked as left
        here = {f"{p.get('team')}:{p.get('id') or p.get('name')}" for p in state.players}
        for key, row in m["players"].items():
            if key not in here:
                row["Left early"] = "Yes"
        changed = json.dumps([m["head"], m["players"]], sort_keys=True) != before
        if changed:
            m["updated"] = self.now()
        return changed

    def _rows(self, m):
        head = m.get("head") or {}
        updated = time.strftime("%H:%M:%S", time.localtime(m.get("updated") or self.now()))
        result = {}
        if m["status"] == "Final" and m.get("winner") in (0, 1):
            result = {SIDES[m["winner"]]: "Win", SIDES[1 - m["winner"]]: "Loss"}
        rows = []
        order = sorted(m["players"].values(), key=lambda r: (SIDES.index(r["Side"]), -int(r.get("Score") or 0), r["Player"].lower()))
        for r in order:
            rows.append(dict(head, **r, **{"Match ID": m["guid"], "Date": m["date"], "Start time": m["time"],
                                           "Status": m["status"], "Team": head.get(f"{r['Side']} team", r["Side"]),
                                           "Result": result.get(r["Side"], ""), "Updated": updated}))
        return rows

    def _goal(self, data, state, cfg):
        m = self._match
        if m["status"] != "Live":
            return
        scorer = data.get("Scorer") or {}
        team = scorer.get("TeamNum")
        # (numbered on from the goals already written, also after a restart)
        m["goals"] = number = int(m.get("goals") or 0) + 1
        blue, orange = self._team_names(state, cfg)
        side = SIDES[team] if team in (0, 1) else ""
        goal = state.goal or {}
        row = {"Match ID": m["guid"], "Date": m["date"], "Time": time.strftime("%H:%M:%S", time.localtime(self.now())),
               "Arena": state.arena, "Blue team": blue, "Orange team": orange, "Goal #": number,
               "Side": side, "Team": blue if team == 0 else orange if team == 1 else "",
               "Scorer": scorer.get("Name") or "", "Assist": (data.get("Assister") or {}).get("Name") or "",
               "Goal speed (km/h)": goal.get("speed", ""), "Clock": _clock(state.clock, state.overtime),
               "Overtime": "Yes" if state.overtime else "No",
               "Blue goals": state.teams[0].get("score", 0), "Orange goals": state.teams[1].get("score", 0)}
        self._appends.append((ALL_GOALS, GOAL_COLUMNS, [row]))
        self._store()
        self._dirty = True

    def _finish(self, state, cfg, status):
        m = self._match
        if m["status"] != "Live":
            return
        self._update(state, cfg)
        m["status"], m["ended"] = status, self.now()
        m["winner"] = state.winner if state.winner in (0, 1) else None
        head = m.get("head") or {}
        if m["winner"] is None and status == "Final":
            b, o = head.get("Blue goals", 0), head.get("Orange goals", 0)
            m["winner"] = 0 if b > o else 1 if o > b else None
        rows = self._rows(m)
        if not m.get("totals_written"):
            sums = {s: {k: sum(int(r.get(k) or 0) for r in rows if r["Side"] == s) for k in ("Shots", "Saves", "Demos")} for s in SIDES}
            match_row = dict(head, **{"Match ID": m["guid"], "Date": m["date"], "Start time": m["time"],
                                      "End time": time.strftime("%H:%M:%S", time.localtime(m["ended"])), "Status": status,
                                      "Winner": head.get(f"{SIDES[m['winner']]} team") if m["winner"] in (0, 1) else "",
                                      **{f"{s} {k.lower()}": sums[s][k] for s in SIDES for k in ("Shots", "Saves", "Demos")}})
            self._appends.append((ALL_MATCHES, MATCH_COLUMNS, [match_row]))
            self._appends.append((ALL_PLAYERS, PLAYER_COLUMNS, rows))
            m["totals_written"] = True
        self._store()
        self._dirty = True
        self._last_write = 0   # (written now, not in a quarter second)
        self.log(f'Stats to CSV: match {status.lower()}, saved "{os.path.join(MATCH_DIR, m["file"])}" and added it to "{ALL_MATCHES}"')

    # --- writing ---------------------------------------------------------------------------

    def _flush(self):
        now = self.now()
        if self._dirty and (now - self._last_write >= WRITE_EVERY or self._match["status"] != "Live" or self._appends):
            self._dirty = False
            self._last_write = now
            rows = self._rows(self._match)
            text = _csv_text(PLAYER_COLUMNS, rows)
            self._pending[os.path.join(MATCH_DIR, self._match["file"])] = text
            self._pending[LIVE_FILE] = text
        elif self._dirty and not self._timer:
            # (the last numbers before the game goes quiet are still written)
            self._timer = threading.Timer(WRITE_EVERY, self._later)
            self._timer.daemon = True
            self._timer.start()
        self._write_out()

    def _later(self):
        with self._lock:
            self._timer = None
            if self._match is not None and self._dirty:
                self._flush()

    def _write_out(self):
        folder = self.folder()
        try:
            os.makedirs(os.path.join(folder, MATCH_DIR), exist_ok=True)
        except OSError as e:
            return self._warn("folder", f"Stats to CSV: couldn't make the folder {folder} ({e})")
        for rel, text in list(self._pending.items()):
            path = os.path.join(folder, rel)
            try:
                tmp = path + ".tmp"
                with open(tmp, "w", encoding="utf-8-sig", newline="") as f:
                    f.write(text)
                os.replace(tmp, path)
                self._pending.pop(rel, None)
                self._ok(rel)
            except OSError as e:
                self._warn(rel, f'Stats to CSV: "{rel}" is open in another program (Excel?); it\'s written again once closed ({e.strerror or e})')
        while self._appends:
            rel, columns, rows = self._appends[0]
            path = os.path.join(folder, rel)
            try:
                new = not os.path.exists(path) or os.path.getsize(path) == 0
                if not new:
                    with open(path, encoding="utf-8-sig", newline="") as f:
                        header = next(csv.reader(f), [])
                    if header != columns:
                        # (an older file with other columns is kept as it was, beside the new one)
                        os.replace(path, path[:-4] + time.strftime(" (before %Y-%m-%d %H%M%S).csv"))
                        new = True
                text = _csv_text(columns, rows)
                if not new:
                    text = text.split("\r\n", 1)[1]
                with open(path, "a", encoding="utf-8-sig" if new else "utf-8", newline="") as f:
                    f.write(text)
                self._appends.pop(0)
                self._ok(rel)
            except OSError as e:
                self._warn(rel, f'Stats to CSV: "{rel}" is open in another program (Excel?); the rows are added once it\'s closed ({e.strerror or e})')
                break
        if (self._pending or self._appends) and not self._retry_timer:
            self._retry_timer = threading.Timer(RETRY_EVERY, self._retry)
            self._retry_timer.daemon = True
            self._retry_timer.start()

    def _retry(self):
        with self._lock:
            self._retry_timer = None
            if self._pending or self._appends:
                self._write_out()

    def _ok(self, rel):
        self.last_written = self.now()
        self.files_written += 1
        self._warned.discard(rel)
        if not (self._warned - {"state"}):
            self.last_error = ""

    def _warn(self, key, msg):
        self.last_error = msg
        if key not in self._warned:
            self._warned.add(key)
            self.log(msg, "warn")

    def forget_match(self):
        """The control panel's Clear stats: the next numbers start a new live file (written ones stay)."""
        with self._lock:
            self._match = None
