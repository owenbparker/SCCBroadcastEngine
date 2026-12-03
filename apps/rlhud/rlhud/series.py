"""The series, as the game tells it (owen, 2026-12-03):

- Sides: Rocket League's team 0 is always Blue and team 1 Orange, and the HUD
  draws Blue on the left. Which of the two teams on Players & Teams is on Blue
  is read from the game: the in-game team names (a private match's custom
  names), and the players in each team (the GFX Engine's Global rosters, and
  the players seen with each team in its earlier games). When the game has
  them the other way round, the HUD swaps its sides (once a game; Swap sides
  by hand still works and stands).
- Wins: when a game ends, the colour that won (MatchEnded's WinnerTeamNum)
  is that side's team: it gets a game in the series, once a game (the
  game's MatchGuid is remembered, so a restart on the end screen doesn't
  count it again). The + / - buttons still correct it by hand.
"""

import re
import time

# In-game team names that say nothing about who's playing.
GENERIC = {"", "blue", "orange", "team1", "team2", "teamblue", "teamorange", "blueteam", "orangeteam"}
NAME_WEIGHT = 3          # a team name match counts as this many players
KEEP_LINEUPS = 64        # teams remembered (their players), most recent first


def norm(text):
    return re.sub(r"[^a-z0-9]+", "", str(text or "").lower())


def team_key(team):
    """A team on Players & Teams, to remember its players by."""
    return norm((team or {}).get("name")) or norm((team or {}).get("tricode"))


def wins_needed(cfg):
    return int(cfg.get("best_of") or 7) // 2 + 1


class SeriesWatch:
    def __init__(self, config, swap, log, global_teams=lambda: None, changed=lambda: None):
        self.config = config
        self.swap = swap                 # swap_sides() of the app
        self.log = log
        self.global_teams = global_teams  # the engine's Global {"left": {"players": [...]}, ...} or None
        self.changed = changed
        self._sides_for = None           # the game whose sides are settled
        self._won_here = False           # this match was given a win (for a game with no MatchGuid)

    def on(self):
        return (self.config.get().get("auto_series") or {})

    # --- one Stats API message, after GameState took it ------------------------------

    def feed(self, event, data, state):
        """event/data: the message; state: the GameState (after it)."""
        data = data if isinstance(data, dict) else {}
        guid = data.get("MatchGuid") or state.match_guid or ""
        if event in ("MatchCreated", "MatchInitialized"):
            self._sides_for, self._won_here = None, False
        if event == "UpdateState" and self.on().get("sides", True):
            self._check_sides(guid, state)
        if event == "MatchEnded" and self.on().get("wins", True):
            self.game_won(data.get("WinnerTeamNum"), guid, state)

    # --- sides ---------------------------------------------------------------

    def _check_sides(self, guid, state):
        snap = state.snapshot()
        key = guid or "?"
        if self._sides_for == key or snap["phase"] in ("ended", "podium"):
            return
        players = [{norm(p["name"]) for p in snap["players"] if p["team"] == t and not p.get("left")} for t in (0, 1)]
        if not players[0] or not players[1]:
            return   # (wait until both teams are in)
        cfg = self.config.get()
        known = self._known_players(cfg)
        keep = len(players[0] & known["left"]) + len(players[1] & known["right"])
        swap = len(players[0] & known["right"]) + len(players[1] & known["left"])
        names = [norm(t.get("name")) for t in snap["teams"]]
        for i, n in enumerate(names):
            if n in GENERIC:
                continue
            ours = [{norm(cfg[s].get("name")), norm(cfg[s].get("tricode"))} - {""} for s in ("left", "right")]
            if n in ours[i]:
                keep += NAME_WEIGHT
            elif n in ours[1 - i]:
                swap += NAME_WEIGHT
        if not keep and not swap:
            return   # (nothing known about these players yet: look again as more comes in)
        self._sides_for = key
        if swap > keep:
            self.log(f"The game has {cfg['right']['name'] or 'the orange team'} on Blue and "
                     f"{cfg['left']['name'] or 'the blue team'} on Orange: sides swapped to match")
            self.swap()

    def _known_players(self, cfg):
        """The players known for each side's team: Global's roster (when
        connected) and the players seen with that team in its earlier games."""
        out = {"left": set(), "right": set()}
        g = self.global_teams() or {}
        lineups = cfg.get("lineups") or {}
        for side in ("left", "right"):
            team = g.get(side) if isinstance(g.get(side), dict) else {}
            if team and norm(team.get("name")) and norm(team.get("name")) != norm(cfg[side].get("name")):
                team = {}   # (Global has another team there just now)
            for p in team.get("players") or []:
                if isinstance(p, dict):
                    out[side].add(norm(p.get("ign") or p.get("name")))
            for name in (lineups.get(team_key(cfg[side])) or {}).get("players") or []:
                out[side].add(norm(name))
            out[side].discard("")
        # (a player known on both sides tells nothing)
        both = out["left"] & out["right"]
        return {s: v - both for s, v in out.items()}

    # --- wins ----------------------------------------------------------------

    def game_won(self, winner, guid, state):
        """The game's over and the team on colour `winner` (0 Blue, 1 Orange) won."""
        try:
            winner = int(winner)
        except (TypeError, ValueError):
            return False
        if winner not in (0, 1):
            return False
        cfg = self.config.get()
        last = cfg.get("last_game_won") or {}
        if guid and last.get("match") == guid:
            return False   # (counted already)
        if not guid and self._won_here:
            return False   # (no MatchGuid: once until the next match starts)
        side = ("left", "right")[winner]
        snap = state.snapshot()
        self._remember_lineups(cfg, snap)
        self._won_here = True
        need = wins_needed(cfg)
        wins = int(cfg[side].get("wins") or 0)
        other = int(cfg[("right", "left")[winner]].get("wins") or 0)
        mark = {"last_game_won": {"match": guid, "side": side, "at": round(time.time())}}
        if wins >= need or other >= need:
            self.config.update(mark)
            self.log(f"{'Blue' if winner == 0 else 'Orange'} won the game, but the series is already over: not counted")
            return False
        self.config.update(dict(mark, **{side: {"wins": wins + 1}}))
        score = snap["teams"]
        lw = wins + 1 if side == "left" else other
        rw = other if side == "left" else wins + 1
        self.log(f"{'Blue' if winner == 0 else 'Orange'} ({cfg[side]['tricode'] or cfg[side]['name']}) won the game "
                 f"{score[0]['score']}-{score[1]['score']}: series {cfg['left']['tricode']} {lw}-{rw} {cfg['right']['tricode']}")
        self.changed()
        return True

    def _remember_lineups(self, cfg, snap):
        """The players each team had this game, for telling the sides next game."""
        lineups = dict(cfg.get("lineups") or {})
        for t, side in enumerate(("left", "right")):
            key = team_key(cfg[side])
            names = sorted({p["name"] for p in snap["players"] if p["team"] == t and p["name"]})
            if key and names:
                lineups.pop(key, None)
                lineups[key] = {"players": names, "at": round(time.time())}
        if len(lineups) > KEEP_LINEUPS:
            lineups = dict(list(lineups.items())[-KEEP_LINEUPS:])
        # ("lineups" is replaced whole: config.update merges dicts key by key)
        self.config.replace("lineups", lineups)
