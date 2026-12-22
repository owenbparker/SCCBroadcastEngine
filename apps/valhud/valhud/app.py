"""The running app: keeps the latest game state (from the live feed or the
demo game), serves the overlay and control panel over HTTP."""

import base64
import hashlib
import json
import mimetypes
import os
import re
import socket
import ssl
import subprocess
import sys
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlparse

from scc_shared import perf, remoteaccess   # (browser control from another device)
from . import appearance, game, mapbans, outputs, recolor, startpick
from .teamsides import AttackFirst, AutoSides, Rosters, norm as _norm, roster_flipped, swap_reading
from .agentselect import AgentSelect, AgentSelectDemo
from .steady import ObservedKeeper
from .cams import CamHub, cam_links
from .config import DATA_DIR, LOGO_DIR, PHOTO_DIR, SPONSOR_DIR, WEB_DIR, web_file
from hudbuilder import embed as hud_builder
from hudbuilder import hudedit   # (HUD Builder > Game HUDs: changes saved over this HUD's pages)
from .demo import DemoGame
from .enginelink import EngineLink, save_logo_bytes, save_sponsors, holds_follow
from .log import log, since
from . import reader as reader_mod
from .reader import ScreenReader
from . import series as series_mod
from .series import Series
from .riotclient import RiotClient, map_from_id as riot_map_name
from .source import LiveFeed
from .timeouts import TimeoutWatch
from .updater import Updater, clean_up_old_update

mimetypes.add_type("font/otf", ".otf")
mimetypes.add_type("font/ttf", ".ttf")
mimetypes.add_type("video/mp4", ".mp4")
mimetypes.add_type("video/mp4", ".m4v")
mimetypes.add_type("video/webm", ".webm")

# Bundled logos (shipped with the app) plus ones you've uploaded.
BUNDLED_LOGO_DIR = os.path.join(WEB_DIR, "assets", "logos")


class HudApp:
    def __init__(self, config, source=None, mode="live"):
        self.config = config
        self.mode = mode
        self.demo_speed = getattr(source, "speed", 4.0)
        self.feed = LiveFeed(config)          # live data posted to /api/ingest
        self.source = source or self.feed
        self.writer = outputs.FileWriter(config.output_dir())
        self.state = game.empty_state()
        self.fields = game.fields(self.state, config.get())
        self.updated_at = 0.0
        self.server = None
        self.builder = None         # Custom design: HUD Builder, built in (hudbuilder/embed.py)
        self.updater = Updater()
        try:   # (which of the Rust module's fast paths the reader uses goes in the log, once each)
            from scc_shared import native
            native.set_logger(lambda msg: log(f"Native: {msg}"))
        except Exception:
            pass
        self.reader = ScreenReader(self._reader_update)
        reader_mod.set_pick(config.get().get("capture"))   # Control > Live data > Game window
        # Keeps what the reader sees (about a frame a second, and every reading)
        # so a match can be replayed later: recordings/ next to the app.
        from .recorder import MatchRecorder
        from .version import VERSION
        self.recorder = MatchRecorder(os.path.join(DATA_DIR, "recordings"), version=VERSION,
                                      enabled=lambda: self.reader.enabled and self.config.get().get("record_matches", True))
        self.reader.recorder = self.recorder
        # No updating or going back while a match is being read (it restarts the app).
        self.updater.busy = lambda: ("A match is being read off the screen"
                                     if self.reader.enabled and time.time() - self.reader.read_at < 20 else None)
        self.overlay_window = None  # the desktop app's HUD-over-the-game window
        # "gfx" runs the HUD; "observer" only shows another PC's HUD over the
        # game here. None until one is picked.
        self.role = None
        self._lock = threading.Lock()
        self._stop = threading.Event()
        # The pages following the state (/api/state/stream) wait on this:
        # told whenever the state's made again or Control changes something.
        self._changed = threading.Condition()
        self._change_n = 0
        # The SCC GFX Engine: the game and series go to it; its teams can come here.
        self.engine = EngineLink("VALORANT HUD", "valorant", self._engine_snapshot, self._engine_apply_global,
                                 load=lambda: self.config.get().get("gfx_engine"),
                                 save=lambda d: self.config.update({"gfx_engine": d}), log=log,
                                 swap=lambda: self.swap_sides(engine=False))
        self._was_connected = None
        self._last_round = None
        # The observer client's reading of who it's spectating:
        # (text, time, agent, "attackers"/"defenders" or None).
        self.spectating = ("", 0.0, None, None)
        self._observed = ObservedKeeper()   # (who's on air as spectated, held through a misread)
        self.cams = CamHub()   # player webcams (SCC Player Cam, VALORANT mode)
        self.agent_select = AgentSelect()
        self._select_demo = None
        # Agent select and the roster's Riot IDs from the Riot Client on this
        # PC (sent the same way as the screen reader's readings).
        self.riot = RiotClient(self._reader_update, config, DATA_DIR, log)
        self.riot.on_json = self._riot_json
        self.riot.on_event = lambda kind, data: self.recorder.event(kind, data)
        self.riot_roster, self.riot_at, self._riot_select_at = None, 0.0, 0.0
        self._known_names = {}       # team name (normalised) -> {name (normalised): the name as written}
        self._sel = self._select_fresh()   # which source each team's agent select cards come from
        self.rosters = Rosters()     # players' names seen on each team (which side is which in agent select)
        self.autosides = AutoSides()  # one in-game name a team: the teams put on their sides by themselves
        self._attack_first = AttackFirst()
        self.timeouts = TimeoutWatch()   # (tactical timeouts read off the screen)
        self.riot.start()
        self.map_art = mapbans.MapArt()
        self.series = Series(config, log)   # maps from Map Bans, won maps, the series score

    def _riot_json(self, kind, match_id, data):
        """What the Riot Client gave for a match (pregame, core-game, and the
        finished match's details): kept with the match recording."""
        if kind == "match-details":
            self.recorder.attach("match-details.json", data, match_id=match_id)
        else:
            if isinstance(data, dict) and kind == "core-game":
                m = riot_map_name(data.get("MapID"))
                if m:
                    self.recorder.seen("match", m)
            self.recorder.attach(f"riot-{kind}.json", data)

    # --- agent select -------------------------------------------------------

    def agent_select_update(self, reading, source=""):
        """A reading of agent select (screen, demo or control panel). A map
        read off the screen becomes the map being played."""
        was_active = self.agent_select.state["active"]
        new_map = self.agent_select.apply(reading, source)
        if source not in ("demo", "control panel") and reading.get("active") and not was_active:
            # The next map: it's the current one, and the last one's data goes
            # (always: the last map's players left in would lend their names
            # to this agent select's cards by agent, and their agents and
            # deaths to the new map's first reads).
            self.series.agent_select_started()
            self.feed.apply({"source": "agent select", "reset": True})
            if self.config.get().get("scanned_names"):
                self.config.update({"scanned_names": []})   # (last map's, by agent)
        if new_map and source != "demo":
            cfg = self.config.get()
            maps = [dict(m) for m in cfg.get("maps") or []]
            i = int(cfg.get("current_map") or 0)
            later = next((j for j in range(i + 1, len(maps)) if maps[j].get("name") == new_map), None)
            if 0 <= i < len(maps) and maps[i].get("name") != new_map and later is not None \
                    and not any(maps[j].get("winner") for j in range(i + 1, len(maps))):
                # The series' next map (the last one's win wasn't seen):
                # it's the current one, rather than renaming the last.
                self.config.update({"current_map": later})
                log(f"Agent select: the map is {new_map}, map {later + 1} of the series, now the current map")
            elif 0 <= i < len(maps) and maps[i].get("name") != new_map and maps[i].get("manual"):
                log(f"Agent select: the map is {new_map}, but map {i + 1} was set by hand "
                    f"({maps[i].get('name') or '?'}): left as it is", "warn")
            elif 0 <= i < len(maps) and maps[i].get("name") != new_map:
                maps[i]["name"] = new_map
                self.config.update({"maps": maps})
                log(f"Agent select: the map is {new_map} (map {i + 1} of the series)")
            self.feed.apply({"source": source or "agent select", "match": {"map": new_map}})

    def _select_flip(self, reading):
        """An agent select reading whose names are plainly the other team's
        players (who attacks first set the wrong way round): turned round,
        and who attacks first put right for the rest of it."""
        cfg = self.config.get()
        # (the in-game names typed for each team, or the GFX Engine roster's,
        # say it surely; else the names seen on each team before)
        by_side = {side: [p.get("name") for p in reading.get("players") or [] if p.get("team") == side]
                   for side in ("left", "right")}
        verdict = self.autosides.verdict(by_side, cfg) if cfg.get("auto_sides", True) else None
        if verdict == "same" or (verdict is None and not self.rosters.flipped(reading, cfg)):
            return reading
        if verdict == "swapped":
            self.autosides.status = "Agent select: each team's in-game names were on the other side, so who attacks first was turned round"
        flip = {"left": "right", "right": "left"}
        now = flip.get(cfg.get("attack_first"), "right")
        self.config.update({"attack_first": now})
        self._sel = {"owner": {flip.get(side, side): v for side, v in self._sel["owner"].items()},
                     **{k: {(src, flip.get(side, side)): v for (src, side), v in self._sel[k].items()}
                        for k in ("count", "ahead", "lent")}}
        log(f"Agent select: the names on each side are the other team's players, so "
            f"{cfg[now]['name'] or now} attacks first (set in Series & maps)", "warn")
        # (what's been read so far is turned round too)
        with self.agent_select._lock:
            ps = self.agent_select.state["players"]
            ps["left"], ps["right"] = ps["right"], ps["left"]
        return swap_reading(reading)

    # Agent select comes from two places: the observer's screen (the cards as
    # the game draws them, read with portraits and text recognition) and the
    # Riot Client (exact Riot IDs, and agents where its account can see them).
    # Their seat orders differ, so each team's cards come from one of them
    # (its "owner"): whichever has that team's players first, handed over to
    # the other when the other plainly sees more of that team's agents. The
    # other still lends what it has: the Riot Client's exact names (matched by
    # agent, or by the name read off the screen) and agents the owner hasn't
    # got for a player both have. (Before, once the Riot Client had a team the
    # screen was shut out of it for two minutes, so a team whose picks the
    # Riot Client didn't show stayed empty.)

    SELECT_FRESH = 5.0   # seconds a source's reading of a team counts for

    @staticmethod
    def _select_fresh():
        return {"owner": {}, "count": {}, "ahead": {}, "lent": {}}

    def _select_merge(self, reading, src):
        """A reading from `src` ("screen" / "riot") cut down to the teams it
        owns, the other source's lent names and agents added."""
        from .teamsides import _close, _ign
        now = time.time()
        sel = self._sel
        if reading.get("active") and not self.agent_select.state["active"]:
            sel = self._sel = self._select_fresh()   # (a new agent select)
        if reading.get("active") is False:
            # (one source ending it while the other still has it going: not yet)
            others = [side for side, owner in sel["owner"].items() if owner != src
                      and now - sel["count"].get((owner, side), (0, 0))[1] < self.SELECT_FRESH]
            if others and src not in sel["owner"].values():
                return {}
            return reading
        if "players" not in reading:
            return reading
        keep = []
        for side in ("left", "right"):
            mine = [dict(p) for p in reading["players"] if p.get("team") == side]
            if not mine:
                continue
            n = sum(1 for p in mine if p.get("agent"))
            sel["count"][(src, side)] = (n, now)
            sel["lent"][(src, side)] = [(p.get("name") or "", p.get("agent") or "", bool(p.get("locked"))) for p in mine]
            owner = sel["owner"].setdefault(side, src)
            if owner != src:
                on, ot = sel["count"].get((owner, side), (0, 0.0))
                ahead = sel["ahead"][(src, side)] = sel["ahead"].get((src, side), 0) + 1 if n > on else 0
                if n > on and (ahead >= 2 or now - ot >= self.SELECT_FRESH):
                    log(f"Agent select: the {side} team's cards now come from the "
                        f"{'Riot Client' if src == 'riot' else 'screen'} (it sees {n} agents, the other {on})", "warn")
                    sel["owner"][side] = src
                    with self.agent_select._lock:
                        self.agent_select.state["players"][side] = [
                            {"agent": "", "locked": False, "name": ""} for _ in range(5)]
                else:
                    self._select_lend(side, src)
                    continue
            # The other source's names and agents for these players.
            other = "screen" if src == "riot" else "riot"
            lent = sel["lent"].get((other, side)) if now - sel["count"].get((other, side), (0, 0.0))[1] < 120 else None
            for p in mine:
                for name, agent, locked in lent or ():
                    same_agent = agent and agent == p.get("agent")
                    same_name = name and p.get("name") and _close(_ign(name), _ign(p["name"]))
                    if not (same_agent or same_name):
                        continue
                    if name and (other == "riot" or not p.get("name")):
                        p["name"] = name        # (the Riot ID, exact)
                    if agent and not p.get("agent") and same_name:
                        p["agent"], p["locked"] = agent, locked
                    break
                if src == "screen" and p.get("name"):
                    p["name"] = self._known_name(side, p["name"])
            keep += mine
        return dict(reading, players=keep) if keep else {k: v for k, v in reading.items() if k != "players"}

    def _known_name(self, side, read):
        """A name read off the agent select screen, as one of the team's
        players is known to write it (the GFX Engine roster's in-game IDs, the
        typed in-game name, the Riot IDs and names seen in its matches) when
        it's plainly theirs: text recognition cuts long names short
        ("snappypikachL") and slips letters ("HelicoptaMonl<E")."""
        import difflib
        from .teamsides import _ign
        cfg = self.config.get()
        team = _norm((cfg.get(side) or {}).get("name"))
        known = dict(self._known_names.get(team) or {})
        for n in list(self.autosides.global_igns.get(team) or []) + [self.autosides.typed(cfg, side)]:
            if n:
                known.setdefault(_ign(n), n.split("#")[0])
        r = _ign(read)
        if len(r) < 2 or not known or r in known:
            return known.get(r, read)
        scores = []
        for k, shown in known.items():
            if len(r) >= 3 and k.startswith(r) and len(k) > len(r):
                score = 0.9   # (cut short)
            else:
                score = difflib.SequenceMatcher(None, r, k).ratio()
            scores.append((score, shown))
        scores.sort(reverse=True)
        best = scores[0]
        if best[0] >= 0.8 and (len(scores) == 1 or best[0] - scores[1][0] >= 0.15):
            return best[1]
        return read

    def select_known_names(self):
        """Every name the two teams' players are known by: the GFX Engine
        roster's in-game IDs, the typed in-game names, the Riot Client's
        Riot IDs and the names seen in earlier maps. The agent select reader
        takes a card's name as one of these as soon as it reads plainly as
        it (this is what a read of the lobby would give it, and more:
        owen asked, 2026-12-01, whether to pre-read the lobby's names)."""
        cfg = self.config.get()
        out = []
        for side in ("left", "right"):
            team = _norm((cfg.get(side) or {}).get("name"))
            out += list((self._known_names.get(team) or {}).values())
            out += list(self.autosides.global_igns.get(team) or [])
            out.append(self.autosides.typed(cfg, side))
            out += [str(n) for n in (cfg.get("player_names") or {}).get(side) or [] if isinstance(n, str)]
        if self.riot_roster and time.time() - self.riot_at < 600:
            out += [q.get("name") for side in ("left", "right") for q in self.riot_roster.get(side) or []]
        seen, names = set(), []
        for n in out:
            n = str(n or "").split("#")[0].strip()
            if len(_norm(n)) >= 2 and _norm(n) not in seen:
                seen.add(_norm(n))
                names.append(n)
        return names[:80]

    def _learn_names(self, state, cfg):
        """Each team's players' names as seen in the match (by team name)."""
        for p in state.get("players") or []:
            team = _norm((cfg.get(p.get("team")) or {}).get("name"))
            name = str(p.get("name") or "").split("#")[0].strip()
            if team and len(_norm(name)) >= 3:
                book = self._known_names.setdefault(team, {})
                if len(book) < 40:
                    book[_norm(name)] = name

    def _select_lend(self, side, src):
        """`src` doesn't own `side`: what it has goes into the owner's cards now
        (a Riot ID for the card on the same agent or with that name read; an
        agent for a card with that name and no agent)."""
        from .teamsides import _close, _ign
        lent = self._sel["lent"].get((src, side)) or []
        with self.agent_select._lock:
            for card in self.agent_select.state["players"][side]:
                for name, agent, locked in lent:
                    same_agent = agent and agent == card["agent"]
                    same_name = name and card["name"] and _close(_ign(name), _ign(card["name"]))
                    if not (same_agent or same_name):
                        continue
                    if name and (src == "riot" or not card["name"]):
                        card["name"] = name[:32]
                    if agent and not card["agent"] and same_name:
                        card["agent"], card["locked"] = agent, locked
                    break

    def _select_sides(self, reading):
        """The agent select screen shows DEFENDERS left and ATTACKERS right:
        which of our teams those are comes from who attacks first."""
        attackers = self.config.get().get("attack_first") or "left"
        side = {"attackers": attackers, "defenders": "right" if attackers == "left" else "left"}
        players = []
        for p in reading.get("players") or []:
            p = dict(p)
            p["team"] = side.get(p.get("team"), p.get("team"))
            players.append(p)
        return dict(reading, players=players) if "players" in reading else reading

    def agent_select_demo(self, on):
        if self._select_demo:
            self._select_demo.stop()
            self._select_demo = None
        if on:
            cfg = self.config.get()
            maps = cfg.get("maps") or [{}]
            current = maps[min(int(cfg.get("current_map") or 0), len(maps) - 1)].get("name") or "Ascent"
            self.agent_select.clear()
            self._select_demo = AgentSelectDemo(self.agent_select, current).start()
            log(f"Agent select demo started ({current})")
        else:
            self.agent_select.apply({"active": False}, "demo")

    def set_mode(self, mode, speed=None):
        """Switch between the live feed ("live") and a simulated match ("demo")."""
        if speed:
            self.demo_speed = float(speed)
        cfg = self.config.get()
        if mode == "demo":
            maps = cfg.get("maps") or [{}]
            current = maps[min(int(cfg.get("current_map") or 0), len(maps) - 1)].get("name") or "Ascent"
            self.source = DemoGame(speed=self.demo_speed, attack_first=cfg.get("attack_first", "left"), map_name=current,
                                   team_size=cfg.get("team_size", 5))
            log(f"Demo match started ({self.demo_speed:g}x speed)")
        elif mode == "live":
            self.source = self.feed
            log("Using the live feed")
        else:
            raise ValueError(f"Unknown mode {mode!r}")
        self.mode = mode
        self._was_connected = None
        self.refresh()

    def _reader_update(self, update):
        """The screen reader's reading: used here, or sent to the GFX PC when
        this is an observer client."""
        self.recorder.event("reading", update)
        if isinstance(update, dict) and isinstance(update.get("riot_roster"), dict):
            # (the new reader, in shadow mode, goes by the Riot Client's players)
            self.reader.tracker.riot_roster([
                {"puuid": q.get("puuid"), "name": q.get("name"), "team": q.get("team_id"), "agent": q.get("agent")}
                for side in ("left", "right") for q in update["riot_roster"].get(side) or []])
        cfg = self.config.get()
        if self.role == "observer":
            if not cfg.get("observer_url"):
                return
            from .overlay_window import gfx_base_url
            req = urllib.request.Request(gfx_base_url(cfg["observer_url"]) + "/api/ingest",
                                         json.dumps(update).encode("utf-8"), {"Content-Type": "application/json"})
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            with opener.open(req, timeout=3) as r:
                return json.loads(r.read() or b"{}")
        else:
            return self.ingest(update)

    def set_reader(self, enabled):
        self.config.update({"screen_reader": bool(enabled)})
        if enabled and not self.reader.available:
            raise ValueError(self.reader.reason)
        self.reader.set_enabled(enabled)
        if not enabled:
            log("Stopped reading the screen")

    def ingest(self, update):
        """Live data from a feed (screen reader, Riot Client, another tool)."""
        if isinstance(update, dict) and isinstance(update.get("riot_roster"), dict):
            update = dict(update)
            roster, used = update.pop("riot_roster"), update.pop("attack_first", None)
            if used in ("left", "right") and used != (self.config.get().get("attack_first") or "left"):
                # (sides from another PC's "who attacks first", e.g. the
                # observer PC's, which is never set: turned round to this one's)
                roster = {"left": roster.get("right") or [], "right": roster.get("left") or []}
            self.riot_roster, self.riot_at = roster, time.time()
            if not update.get("match") and not update.get("players"):
                if self.mode == "live":
                    self.refresh()
                return {"ok": True}
        if isinstance(update, dict) and isinstance(update.get("summary"), list):
            # The client's end-of-match SUMMARY scoreboard: the game's own
            # final K/D/A and first bloods.
            self.summary_reading(update["summary"])
            return {"ok": True}
        if isinstance(update, dict) and isinstance(update.get("agent_select"), dict):
            update = dict(update)
            source = str(update.get("source") or "screen")
            # Agent select from the Riot Client first, then the screen.
            reading = self._select_sides(update.pop("agent_select"))
            used = reading.pop("attack_first", None) if source == "riot" else None
            if used in ("left", "right") and used != (self.config.get().get("attack_first") or "left"):
                reading = swap_reading(reading)   # (read before who attacks first changed)
            if source == "riot":
                self._riot_select_at = time.time()
            if reading.get("players"):
                reading = self._select_flip(reading)
            reading = self._select_merge(reading, "riot" if source == "riot" else "screen")
            if reading:
                self.agent_select_update(reading, "riot" if source == "riot" else "screen")
            if not update.get("match") and not update.get("players") and "spectating" not in update:
                if self.mode == "live":
                    self.refresh()   # (a map read off the screen)
                # (the screen reader's told every name the players are known
                # by, so a card's name read cut short or a letter off counts at once)
                return {"ok": True, "known_names": self.select_known_names()} if source != "riot" else {"ok": True}
        if isinstance(update, dict) and update.get("source") == "observer" and "timeout" in update:
            # The observer PC's timeout readings (its spectate loop): these
            # are used over this PC's own reader's while they keep coming.
            update = dict(update)
            to = update.pop("timeout")
            self._observer_timeout_at = time.time()
            self._timeout_reading({k: v for k, v in to.items() if k != "attackers"} if isinstance(to, dict) else None,
                                  to.get("attackers") if isinstance(to, dict) else None)
            if "tech_pause" in update:
                self._tech_pause_reading(update.pop("tech_pause"))
            if not update.get("match") and not update.get("players") and "spectating" not in update:
                return {"ok": True}
        if isinstance(update, dict) and isinstance(update.get("spectating"), dict):
            update = dict(update)
            sp = update.pop("spectating")
            self.spectating = (str(sp.get("text") or ""), time.time(), sp.get("agent"), sp.get("side"))
            if not update.get("match") and not update.get("players"):
                self.refresh(fetch=False)
                return self.observed_name()
        if isinstance(update, dict) and update.get("source") == "screen" and isinstance(update.get("match"), dict) \
                and "timeout" in update["match"]:
            update = dict(update, match=dict(update["match"]))
            reading = update["match"].pop("timeout")
            paused = update["match"].pop("tech_pause", None)
            if time.time() - getattr(self, "_observer_timeout_at", 0.0) > self.OBSERVER_TIMEOUTS_FOR:
                self._timeout_reading(reading, update["match"].get("attackers"))
                if paused is not None:
                    self._tech_pause_reading(paused)
        if isinstance(update, dict) and update.get("source") == "screen":
            if self.config.get().get("team_size") == 2:
                update = game.two_a_side(update)
            update = game.round_won(self.feed.state, update)
        self.feed.apply(update)
        self._check_attack_first(update)
        if self.mode == "live":
            self.refresh()
        return self.observed_name()

    # A number on the end-of-match summary is only taken when it's this
    # close to the live reading (the live one's a kill or two out at worst;
    # further off, it's the summary that was misread: "14" read as "1").
    SUMMARY_CLOSE = 3

    def summary_reading(self, rows, now=None):
        """The client's end-of-match SUMMARY scoreboard ([{"name", "kills",
        "deaths", "assists", "first_bloods"}], reader.read_summary): the
        game's own final numbers replace the live reading's for the map's
        stats (owen 2026-12-01: post-game stats were still a kill or two
        out). Each row goes to the seat whose player has that name; a number
        is only taken when it's close to the live one. Returns the seats
        changed."""
        if self.mode != "live":
            return []
        from .teamsides import norm
        import difflib
        raw = self.feed.state
        with self._lock:
            shown = self.state
            stats = self.series.stats
        names = {}
        for state in (shown, raw):
            for p in state.get("players") or []:
                if p.get("name"):
                    names.setdefault((p["team"], p["slot"]), set()).add(norm(p["name"]))
        live = {(p["team"], p["slot"]): p for p in raw.get("players") or []}
        changed, patch, used = [], [], set()
        for row in rows if isinstance(rows, list) else []:
            if not isinstance(row, dict) or not norm(row.get("name")):
                continue
            want = norm(row["name"])
            def close(n):   # (a team tag left on one of them: "flyjazzy" is "jazzy")
                if min(len(n), len(want)) >= 4 and (n in want or want in n):
                    return 0.95
                return difflib.SequenceMatcher(None, want, n).ratio()
            score = {seat: max(close(n) for n in ns) for seat, ns in names.items() if seat not in used}
            ranked = sorted(score.items(), key=lambda kv: -kv[1])
            if not ranked or ranked[0][1] < 0.75 or (len(ranked) > 1 and ranked[1][1] >= ranked[0][1] - 0.1):
                continue
            seat = ranked[0][0]
            used.add(seat)
            p = live.get(seat) or {}
            fix = {}
            for key, field in (("kills", "kills"), ("deaths", "deaths"), ("assists", "assists")):
                value, have = row.get(key), p.get(field)
                if isinstance(value, int) and isinstance(have, int) and value != have \
                        and abs(value - have) <= self.SUMMARY_CLOSE:
                    fix[field] = value
            fb, had = row.get("first_bloods"), self.series.first_kills.get(seat, 0)
            if isinstance(fb, int) and fb != had and abs(fb - had) <= 2:
                self.series.first_kills[seat] = fb
                fix["first_kills"] = fb
            if not fix:
                continue
            changed.append(seat)
            log(f"End-of-match summary: {seat[0]} player {seat[1]} ({row['name']}) "
                + ", ".join(f"{k} {p.get(k, had if k == 'first_kills' else '?')} -> {v}" for k, v in fix.items()))
            patch.append(dict({k: v for k, v in fix.items() if k != "first_kills"}, team=seat[0], slot=seat[1]))
            if stats is not None:
                key = f"{seat[0].upper()} P{seat[1]}"
                for field, short in (("kills", "K"), ("deaths", "D"), ("assists", "A"), ("first_kills", "FK")):
                    if field in fix:
                        stats[f"{key} {short}"] = fix[field]
        if patch:
            self.feed.apply({"source": "summary", "players": [q for q in patch if len(q) > 2]})
            self.refresh()
        return changed

    # The observer PC's timeout readings count over this PC's reader's for
    # this long after the last one (then this PC's reader takes over again).
    OBSERVER_TIMEOUTS_FOR = 10.0

    def _timeout_reading(self, reading, attackers):
        """A full read's timeout banner (None: not on that frame): a timeout
        starting uses up one of the calling team's timeouts and puts its
        timeout card up (as the Control page's "Timeout: <team>" button
        does); when it's over the card comes down again. Config
        "auto_timeouts" (Control > Broadcast) turns this off."""
        if self.mode != "live":
            return
        self._timeout_event(self.timeouts.step(reading, attackers))

    def _tech_pause_reading(self, paused, now=None):
        """The reader's "the game's clock has stopped" (5 s stopped -> True,
        running 2 s -> False; reader.ClockWatch): the Technical pause banner
        goes up and comes down with it (owen, 2026-11-25). Not while a
        tactical timeout is up (that stops the clock too); one put up by hand
        is left alone. Config "auto_tech_pause" turns this off."""
        if self.mode != "live":
            return
        now = time.time() if now is None else now
        self._tech_seen_at = now
        cfg = self.config.get()
        mine = getattr(self, "_auto_tech", False)
        if paused and not mine and not cfg.get("tech_pause"):
            if not cfg.get("auto_tech_pause", True) or cfg.get("timeout_call") or self.timeouts.team:
                return
            self.config.update({"tech_pause": True})
            self._auto_tech = True
            log("Technical pause: the game's clock has stopped for 5 seconds (read off the screen)", "warn")
        elif not paused and mine:
            self._end_auto_tech("the game's clock is running again")

    def _end_auto_tech(self, why):
        self._auto_tech = False
        if self.config.get().get("tech_pause"):
            self.config.update({"tech_pause": False})
            log(f"Technical pause over: {why}")

    def _timeout_event(self, event):
        if not event:
            return
        kind, team = event
        cfg = self.config.get()
        name = cfg[team].get("name") or f"{team} team"
        if not cfg.get("auto_timeouts", True):
            log(f"Timeout {'called by' if kind == 'start' else 'over for'} {name} (read off the screen; "
                f"not put on the HUD: reading timeouts is off in Broadcast)")
            return
        if kind == "start":
            self._auto_tech = False
            change = {"timeout_call": team, "tech_pause": False}
            if cfg.get("timeout_call") != team:   # (not already put up by hand)
                left = int((cfg.get("timeouts") or {}).get(team, 0) or 0)
                if left > 0:
                    change["timeouts"] = {team: left - 1}
            self.config.update(change)
            self._auto_timeout = team
            left = int((self.config.get().get("timeouts") or {}).get(team, 0) or 0)
            log(f"Timeout called by {name} (read off the screen): {left or 'no'} timeout{'' if left == 1 else 's'} left",
                "warn")
        else:
            if cfg.get("timeout_call") == team and getattr(self, "_auto_timeout", "") == team:
                self.config.update({"timeout_call": ""})   # (one put up by hand stays until it's taken off)
            self._auto_timeout = ""
            log(f"Timeout over for {name}")

    def _check_attack_first(self, update):
        """Who attacks first, put right from the top bar (the attacking team
        in rounds 1-12): agent select's sides, the Riot Client's teams and the
        demo go by it."""
        cfg = self.config.get()
        m = update.get("match") if isinstance(update, dict) and update.get("source") == "screen" else None
        if not m or not m.get("attackers") or cfg.get("team_size") == 2 or self.mode != "live":
            return
        side = self._attack_first.seen(m["attackers"], self.feed.state["match"].get("round"))
        if side and side != cfg.get("attack_first"):
            self.config.update({"attack_first": side})
            log(f"Who attacks first set to {cfg[side]['name'] or side} (the top bar shows them attacking in round "
                f"{self.feed.state['match'].get('round')})", "warn")

    SPECTATING_FOR = 3.0   # seconds a reading counts for (the observer sends one a second at least)

    def observed_name(self):
        """{"observed": name of the player the observer is spectating, or None}."""
        with self._lock:
            o = self.state["match"].get("observed")
            p = next((p for p in self.state["players"] if o and (p["team"], p["slot"]) == (o["team"], o["slot"])), None)
        return {"ok": True, "observed": p["name"] if p else None}

    def refresh(self, fetch=True):
        cfg = self.config.get()
        reader_mod.set_pick(cfg.get("capture"))
        raw = self.source.fetch() if fetch else self.source.state
        state = game.with_overrides(raw, cfg)
        # Names not typed or scanned: the ones read in agent select, by agent.
        picks = self.agent_select.view([])["players"]
        roster = self.riot_roster if time.time() - self.riot_at < 30 else None
        if self._auto_sides(raw, roster, state, cfg, fetch):
            cfg = self.config.get()
            state = game.with_overrides(raw, cfg)
        if roster and roster_flipped(roster, state):
            # (its teams come from who attacks first: the top bar's agents
            # say they're the other way round)
            roster = {"left": roster.get("right") or [], "right": roster.get("left") or []}
        typed = cfg.get("player_names") or {}
        from .teamsides import norm
        for p in state["players"]:
            own = list(typed.get(p["team"]) or [""] * 5)
            mine = str(own[p["slot"] - 1]).strip() if p["slot"] <= len(own) else ""
            if mine and roster and p.get("agent"):
                # A typed name that's another seat's player (by the Riot
                # Client: the player on another agent): typed by seat for
                # last map, where other players sit now. That seat shows its
                # own player instead.
                others = {norm(q.get("name")) for q in roster.get(p["team"]) or [] if q.get("agent") != p["agent"]}
                if norm(mine) in others:
                    own[p["slot"] - 1] = ""
                    raw_p = next((q for q in raw["players"] if (q["team"], q["slot"]) == (p["team"], p["slot"])), {})
                    p["name"] = raw_p.get("name") or ""   # (the feed's, not the typed one)
                    if not getattr(self, "_typed_warned", {}).get((p["team"], p["slot"])) == mine:
                        self.__dict__.setdefault("_typed_warned", {})[(p["team"], p["slot"])] = mine
                        log(f"The name typed for {p['team']} player {p['slot']} ({mine}) is another player's in this "
                            f"match: that seat shows its own player (retype the names in Players & Teams)", "warn")
            if p.get("agent") and roster and not (p["slot"] <= len(own) and str(own[p["slot"] - 1]).strip()):
                # The Riot Client's roster: the Riot ID of the player on that
                # agent (exact, so it wins over a name read off the screen;
                # a typed name still wins over it).
                match = [q["name"] for q in roster.get(p["team"]) or [] if q.get("agent") == p["agent"] and q.get("name")]
                if len(match) == 1:
                    p["name"] = match[0]
                    continue
            scan = next((q.get("name") for q in cfg.get("scanned_names") or []
                         if isinstance(q, dict) and q.get("team") == p["team"] and q.get("agent") == p.get("agent")), None)
            if scan and not (p["slot"] <= len(own) and str(own[p["slot"] - 1]).strip()):
                p["name"] = scan   # (Scan names, read carefully off the Tab scoreboard)
            if not p.get("name") and p.get("agent"):
                match = [q["name"] for q in picks.get(p["team"], []) if q.get("agent") == p["agent"] and q.get("name")]
                if len(match) == 1:
                    p["name"] = match[0]
        if self.mode == "live" and fetch and state["connected"]:
            self.rosters.learn(state, cfg)
            self._learn_names(state, cfg)
        text, at, agent, side = self.spectating
        if time.time() - at < self.SPECTATING_FOR:
            # The card's portrait (agent and side) is certain; the name is
            # read text (and the HUD's names can be read wrong too), so it
            # only decides when the agent doesn't (no card, or two players
            # on that agent). A reading that places nobody keeps the player
            # already on air a moment (the cam doesn't pop out and back in).
            who = game.observed_by_agent(state, agent, side) or game.observed_player(state, text)
            state["match"]["observed"] = self._observed.see(who, not text and not agent, at,
                                                            stale=self.SPECTATING_FOR)
        else:
            self._observed.see(None, True, at, stale=self.SPECTATING_FOR)
        self.series.round_kills(state)
        if self.mode == "live" and fetch and getattr(self, "_auto_tech", False) \
                and time.time() - getattr(self, "_tech_seen_at", 0.0) > 15:
            self._end_auto_tech("no clock readings for 15 seconds")
            cfg = self.config.get()
        if self.mode == "live" and fetch and self.timeouts.team:
            self._timeout_event(self.timeouts.check())   # (over when the banner's gone and no reads come)
            cfg = self.config.get()
        state["match"]["timeout"] = self.timeouts.live()
        if fetch:
            # The series' maps follow Map Bans in the demo match too (owen,
            # 2026-11-19: the board's map cards showed the default maps).
            self.series.sync_maps()
        if self.mode == "live" and fetch:
            fields = game.fields(state, cfg)
            shown = self.series.watch(state, fields)
            if shown is not state:   # cleared after the map
                state, fields = shown, game.fields(shown, cfg)
        else:
            fields = game.fields(state, cfg)
        with self._lock:
            self.state, self.fields = state, fields
            self.updated_at = time.time()
        self.changed()
        self.writer.write(fields)
        if fetch:
            self._log_changes(state)
        return state

    def _auto_sides(self, raw, roster, state, cfg, fetch):
        """In the match: the other team's names (the typed in-game name, or
        the GFX Engine roster's) on each side of the screen several reads
        running -> the teams swap sides (logos, series wins, maps, timeouts:
        Swap sides). Returns True when they did."""
        if not (self.mode == "live" and fetch and raw.get("connected") and cfg.get("auto_sides", True)
                and self.role != "observer"):
            return False
        seen = {side: [p.get("name") for p in raw["players"] if p["team"] == side and p.get("name")]
                for side in ("left", "right")}
        if roster:
            # (the Riot Client's names, on the side of the screen their agents are)
            r = roster
            if roster_flipped(roster, state):
                r = {"left": roster.get("right") or [], "right": roster.get("left") or []}
            for side in ("left", "right"):
                seen[side] += [q.get("name") for q in r.get(side) or [] if q.get("name")]
        if not self.autosides.in_match(seen, cfg, time.time()):
            return False
        who = self.autosides.typed(cfg, "left") or f"{cfg['left']['name'] or 'the left team'}'s players"
        self.autosides.status = f"{who} seen on the right side of the game: teams swapped sides"
        log(f"Auto sides: {who} seen on the right side of the game, so the teams swap sides "
            f"({cfg['right']['name'] or 'right team'} on the left)", "warn")
        self.swap_sides()
        return True

    def set_team_ign(self, side, ign):
        """One player's in-game name for the team on `side` (kept by team name)."""
        cfg = self.config.get()
        team = _norm((cfg.get(side) or {}).get("name"))
        if side not in ("left", "right") or not team:
            raise ValueError("Give the team a name first")
        self.config.update({"team_igns": {team: str(ign or "").strip()[:40]}})
        self.autosides._wrong = 0

    def _log_changes(self, state):
        connected = state["connected"]
        if connected != self._was_connected:
            if connected:
                log("Match data coming in" + (f" ({state['match']['map']})" if state["match"]["map"] else ""))
            elif self._was_connected is not None:
                log("No match data - waiting for the feed")
            self._was_connected = connected
        m = state["match"]
        if m["round_winner"] and self._last_round != m["round"]:
            self._last_round = m["round"]
            cfg = self.config.get()
            log(f"Round {m['round']}: {cfg[m['round_winner']]['tricode']} ({m['win_type'] or 'win'}) - "
                f"{m['score']['left']}-{m['score']['right']}")

    def _engine_snapshot(self):
        """What the GFX Engine gets: the HUD's fields and the series."""
        cfg = self.config.get()
        with self._lock:
            # (Once the HUD's cleared after a map, the stats are its last.)
            fields = dict(self.series.stats or self.fields)
        series = {side: {"name": cfg[side]["name"], "short": cfg[side]["tricode"], "score": int(cfg[side].get("wins") or 0),
                         "color": cfg[side]["color"]} for side in ("left", "right")}
        series["best_of"] = int(cfg.get("best_of") or 3)
        # Its own pages, which GFX Engine adds to its graphics to take on air.
        hud = {"port": self.server.port if self.server else cfg["http_port"], "network": bool(cfg.get("allow_network")),
               "graphics": [{"id": "agent-select", "name": "Agent select", "path": "/agent-select", "kind": "board"},
                            {"id": "hud", "name": "In-game HUD", "path": "/overlay", "kind": "overlay"},
                            {"id": "scoreboard", "name": "Scoreboard", "path": "/scoreboard", "kind": "overlay"},
                            {"id": "map-bans-bo1", "name": "Map bans Bo1", "path": "/map-bans?bo=1", "kind": "board", "backdrop": True},
                            {"id": "map-bans-bo3", "name": "Map bans Bo3", "path": "/map-bans?bo=3", "kind": "board", "backdrop": True}]}
        # The map bans set on the Map Bans page, for engine graphics built from
        # them (the "VALORANT map bans" table): both vetoes, each map's picture
        # at this HUD's /map-art/.
        map_bans = {form: mapbans.steps(cfg, form) for form in ("bo1", "bo3")}
        map_bans["team_a"] = mapbans.settings(cfg)[1]
        # (and the series' maps as played: Control > Series & maps)
        map_bans["series"] = [{"name": m.get("name") or "", "winner": m.get("winner") or "",
                               "score": m.get("score") if isinstance(m.get("score"), dict) else None}
                              for m in (cfg.get("maps") or [])[:5] if isinstance(m, dict)]
        map_bans["current"] = int(cfg.get("current_map") or 0) + 1
        return {"fields": fields, "series": series, "hud": hud, "map_bans": map_bans}

    def _engine_apply_global(self, g, fetch):
        """The GFX Engine's teams (names, short names, logos) and sponsors into the HUD."""
        changes, done = {}, []
        for side in ("left", "right"):
            t = g.get(side) or {}
            team = {}
            if t.get("name"):
                team["name"] = t["name"]
            if t.get("short"):
                team["tricode"] = t["short"][:5]
            if t.get("logo_url"):
                try:
                    blob = fetch(t["logo_url"])
                    name = save_logo_bytes(LOGO_DIR, f"engine-{t.get('short') or t.get('name') or side}", blob)
                    team["logo"] = f"assets/logos/{name}"
                except Exception as e:
                    log(f"Couldn't fetch the {side} logo from the GFX Engine: {e}", "warn")
            if str(t.get("score", "")).isdigit():   # (the series score: Global's is the one shown)
                team["wins"] = int(t["score"])
            if isinstance(t.get("players"), list) and t.get("name"):
                self.autosides.set_roster(t["name"], t["players"])   # (its in-game IDs put the team on its side)
            if isinstance(t.get("players"), list):   # (its roster's headshots: the SCC 2027 Ace graphic's photo)
                team["photos"] = self._engine_photos(t["players"], fetch, side)
            if team:
                changes[side] = team
                done.append(f"{side}: {team.get('name') or team.get('tricode') or 'logo'}")
        # The series length: Global's is the one shown (the HUD's series
        # pips and map list follow it).
        try:
            bo = int(g.get("best_of") or 0)
        except (TypeError, ValueError):
            bo = 0
        if bo in (1, 3, 5, 7) and bo != int(self.config.get().get("best_of") or 3):
            changes["best_of"] = bo
            done.append(f"best of {bo}")
        # Its event and stage (the SCC 2027 look's top right strip).
        for key in ("event", "stage"):
            if isinstance(g.get(key), str) and g.get(key) != self.config.get().get(key):
                changes[key] = g[key]
        # Its tournament logo (the SCC 2027 look's drop-down under the top
        # bar). Saved under a name from its address, so a new logo is a new
        # file the overlay loads fresh, not the old one from its cache.
        # (the wide one where the engine has it: it fits the box better)
        tkey = "tournament_logo_wide_url" if "tournament_logo_wide_url" in g else "tournament_logo_url"
        if tkey in g:
            turl, tlogo = str(g.get(tkey) or ""), ""
            if turl and turl == self.__dict__.get("_tlogo_url") and self.config.get().get("tournament_logo"):
                tlogo = self.config.get()["tournament_logo"]
            elif turl:
                try:
                    tag = hashlib.sha1(turl.encode()).hexdigest()[:6]
                    tlogo = "assets/logos/" + save_logo_bytes(LOGO_DIR, f"engine-tournament-{tag}", fetch(turl))
                    self._tlogo_url = turl
                except Exception as e:
                    log(f"Couldn't fetch the tournament logo from the GFX Engine: {e}", "warn")
                    tlogo = self.config.get().get("tournament_logo") or ""
            if tlogo != (self.config.get().get("tournament_logo") or ""):
                changes["tournament_logo"] = tlogo
                done.append("tournament logo" if tlogo else "no tournament logo")
        # Its sponsors, in the HUD's sponsor rotation.
        colour = []
        sponsors, secs = save_sponsors(g, fetch, SPONSOR_DIR, "sponsors/", log, colour)
        if sponsors:
            changes["sponsors"] = sponsors
            changes["sponsor_colour"] = colour   # (kept in their colours, not white)
            if secs:
                changes["sponsor_seconds"] = secs
            done.append(f"{len(sponsors)} sponsor{'s' if len(sponsors) != 1 else ''}")
        if not changes:
            raise ValueError("The engine's Global configuration has no team names, logos or sponsors yet")
        self.config.update(changes)
        self.refresh(fetch=False)
        return ", ".join(done)

    def _engine_photos(self, players, fetch, side):
        """[[in-game ID, "photos/<file>"], ...] for the roster players with a
        headshot, downloaded from the GFX Engine (each address once)."""
        cache = self.__dict__.setdefault("_photo_files", {})
        out = []
        for p in players:
            if not isinstance(p, dict):
                continue
            ign, src = str(p.get("ign") or p.get("name") or "").strip(), str(p.get("photo_url") or "")
            if not ign or not src:
                continue
            name = cache.get(src)
            if not name or not os.path.isfile(os.path.join(PHOTO_DIR, name)):
                try:
                    tag = hashlib.sha1(src.encode()).hexdigest()[:6]   # (one file a headshot, whoever else has that name)
                    name = save_logo_bytes(PHOTO_DIR, f"engine-{ign.split('#')[0]}-{tag}", fetch(src))
                    cache[src] = name
                except Exception as e:
                    log(f"Couldn't fetch {ign}'s headshot from the GFX Engine: {e}", "warn")
                    continue
            out.append([ign, f"photos/{name}"])
        return out

    def set_role(self, role):
        if role not in ("gfx", "observer", None):
            raise ValueError(f"Unknown client: {role}")
        if role != self.role and self.overlay_window and self.overlay_window.window:
            self.overlay_window.close()
        if self.overlay_window:
            self.overlay_window.url = None
        self.role = role
        if role:
            log({"gfx": "GFX Controller", "observer": "Observer Client"}[role] + " started")

    def run_poller(self):
        while not self._stop.is_set():
            if self.role == "observer":  # the GFX PC has the match data, not this one
                self._stop.wait(1)
                continue
            try:
                self.refresh()
            except Exception as e:  # keep the HUD alive whatever the game sends
                log(f"Update failed: {e!r}", "error")
            self._stop.wait(0.25)

    def _builder_snapshot(self):
        """What Custom design reads: what the GFX Engine gets, with the teams' logos."""
        snap = self._engine_snapshot()
        cfg = self.config.get()
        series = snap.get("series") or {}
        for side in ("left", "right"):
            team = cfg.get(side) if isinstance(cfg.get(side), dict) else (cfg.get("match") or {}).get(side) or {}
            # (the HUD's own team when the snapshot leaves the series out, e.g. while it follows the GFX Engine)
            own = {"name": team.get("name") or "", "short": team.get("tricode") or team.get("short") or "",
                   "score": team.get("wins") or 0, "color": team.get("color") or "", "logo": team.get("logo") or ""}
            series[side] = dict(own, **{k: v for k, v in (series.get(side) or {}).items() if v not in (None, "")})
        series.setdefault("best_of", (cfg.get("match") or {}).get("best_of") or cfg.get("best_of") or 3)
        snap["series"] = series
        snap.setdefault("event", cfg.get("event") or "")
        snap.setdefault("stage", cfg.get("stage") or "")
        return snap

    def stop(self):
        if getattr(self, "_browser_watch", None):
            self._browser_watch.set()   # (browser control: stop watching its switch)
        if self.builder:
            self.builder.stop()
        self.riot.stop()
        self._stop.set()
        self.changed()   # (the pages' streams see the app's stopping, and end)
        self.reader.stop()
        self.engine.stop()
        if self.server:
            self.server.stop()

    def app_info(self):
        cfg = self.config.get()
        port = self.server.port if self.server else cfg["http_port"]
        network = bool(cfg.get("allow_network"))
        lan = lan_ip() if network else None
        return {"mode": self.mode, "role": self.role, "demo_speed": self.demo_speed, "network": network, "port": port,
                "feed": self.feed.info(), "reader": self.reader.info(), "recorder": self.recorder.info(),
                "riot": dict(self.riot.info(), received=round(time.time() - max(self.riot_at, self._riot_select_at), 1)
                             if max(self.riot_at, self._riot_select_at) else None), "update": self.updater.info(),
                "scan": getattr(self, "last_scan", None),
                "overlay_window": self.overlay_window.info() if self.overlay_window else {"available": False},
                "lan_url": f"http://{lan}:{port}" if lan else None, "data_dir": DATA_DIR,
                "https_port": self.server.https_port if self.server and self.server.httpsd else None,
                # (Settings > Performance is open: the overlay pages measure their frames)
                "perf_watch": perf.watched()}

    # Every HUD page on air (and each output and monitor showing one, on
    # every PC) asks for the state four times a second: it's made at most
    # once in this long, for all of them (a change from Control clears it).
    STATE_EVERY = 0.1
    _state_cache = None

    def state_json(self):
        return self.state_now()[0]

    def state_now(self):
        """(the state as JSON, what it says): the second is the same while
        nothing the pages show has changed (the time it was made and the
        app's own status, e.g. how long ago the reader read, aside), so a
        stream only sends a state that's new."""
        cache, now = self._state_cache, time.monotonic()
        key = (self.updated_at, self.role, self.mode)
        if cache and 0 <= now - cache[0] < self.STATE_EVERY and cache[1] == key:
            return cache[2], cache[3]
        snap = self.snapshot()
        aside = {k: snap.pop(k) for k in ("updated_at", "app")}
        body = json.dumps(snap)
        text = (body[:-1] + ", " + json.dumps(aside)[1:]).encode("utf-8") if len(body) > 2 else json.dumps(aside).encode("utf-8")
        says = (hashlib.sha1(body.encode("utf-8")).digest(), self.role, self.mode)
        self._state_cache = (now, key, text, says)
        return text, says

    def changed(self):
        """Something the pages show may have changed (the streams look)."""
        with self._changed:
            self._change_n += 1
            self._changed.notify_all()

    def wait_change(self, seen, timeout):
        """Waits up to timeout for a change after number seen; returns the latest number."""
        with self._changed:
            if self._change_n == seen and not self._stop.is_set():
                self._changed.wait(timeout)
            return self._change_n

    STREAM_GAP = 0.25     # (at most four states a second to a page: as often as it used to ask)
    STREAM_AGAIN = 5.0    # the same state is sent again this often (the app's status in it; a page gone is noticed)

    def current_fields(self):
        with self._lock:
            return self.fields

    def snapshot(self):
        with self._lock:
            players = list(self.state["players"])
            snap = {"game": self.state, "fields": self.fields, "updated_at": self.updated_at,
                    "config": self.config.get(), "output_dir": self.config.output_dir(), "app": self.app_info()}
        cc = snap["config"].get("cams") or {}
        snap["cams"] = {"publishers": self.cams.publishers(players), "links": cam_links(cc.get("links"), players, self.cams.seats)}
        # Cams hidden in the control panel (not working): by Riot ID.
        hidden = {str(r).lower() for r in cc.get("hidden") or ()}
        for c in snap["cams"]["publishers"] + snap["cams"]["links"]:
            c["hidden"] = c["riot_id"].lower() in hidden
        snap["agent_select"] = self.agent_select.view(players)
        snap["agent_select"]["demo"] = bool(self._select_demo and self._select_demo.running())
        snap["agent_select"]["agents"] = game.AGENTS
        cfg = snap["config"]
        if not snap["agent_select"].get("map"):
            # (not read yet: the series' current map)
            maps, i = cfg.get("maps") or [], int(cfg.get("current_map") or 0)
            snap["agent_select"]["map"] = (maps[i].get("name") or "") if 0 <= i < len(maps) else ""
        snap["auto_sides"] = {"on": bool(cfg.get("auto_sides", True)), "status": self.autosides.status,
                              **{side: {"ign": self.autosides.typed(cfg, side),
                                        "roster": len(self.autosides.global_igns.get(_norm(cfg[side].get("name"))) or [])}
                                 for side in ("left", "right")}}
        pool, team_a = mapbans.settings(cfg)
        snap["map_bans"] = {"maps": mapbans.ALL_MAPS, "vct_pool": mapbans.VCT_POOL, "pool": pool, "team_a": team_a,
                            "bo1": mapbans.steps(cfg, "bo1"), "bo3": mapbans.steps(cfg, "bo3")}
        return snap

    def cam_post(self, path, body, client=None):
        """Webcam messages (also from other PCs on the network)."""
        if path == "/api/cam/poll":
            result = self.cams.poll(str(body.get("id") or ""), body.get("riot_id"), body.get("label"), body.get("wait", 20))
            if result["riot_id"]:
                with self._lock:
                    players = list(self.state["players"])
                result["player"] = next((p["player"] for p in self.cams.publishers(players)
                                         if p["id"] == body.get("id")), None)
                cfg = self.config.get()
                if result["player"]:
                    result["player"]["team_name"] = cfg[result["player"]["team"]]["name"]
            return result
        if path == "/api/cam/send":
            self.cams.send(str(body.get("to") or ""), str(body.get("from") or ""), body.get("data"), client)
            return {"ok": True}
        if path == "/api/cam/list":
            # The cams connected now, for the GFX Engine's Camera Control Room.
            with self._lock:
                players = list(self.state["players"])
            cfg = self.config.get()
            cams = []
            for p in self.cams.all_cams(players):
                who = p["player"] or {}
                team = cfg.get(who.get("team")) or {} if who.get("team") in ("left", "right") else {}
                cams.append({"id": p["id"], "label": p["label"], "riot_id": p["riot_id"],
                             "team": team.get("tricode") or team.get("name") or "",
                             "name": who.get("name") or p["riot_id"].split("#")[0] or "No Riot ID yet"})
            return {"game": "valorant", "cams": cams}
        return None

    def save_logo(self, side, filename, data_b64):
        name = re.sub(r"[^A-Za-z0-9._-]", "_", os.path.basename(filename or "logo.png"))
        if os.path.splitext(name)[1].lower() not in (".png", ".jpg", ".jpeg", ".webp", ".svg"):
            raise ValueError("Logo must be a PNG, JPG, WEBP or SVG")
        os.makedirs(LOGO_DIR, exist_ok=True)
        with open(os.path.join(LOGO_DIR, name), "wb") as f:
            f.write(base64.b64decode(data_b64))
        self.config.update({side: {"logo": f"assets/logos/{name}"}})
        log(f"Logo uploaded for the {side} team: {name}")
        return f"assets/logos/{name}"

    def save_sponsor(self, filename, data_b64):
        """Store an uploaded sponsor logo; it joins the rotation when the
        sponsors are saved. Returns its path."""
        name = re.sub(r"[^A-Za-z0-9._-]", "_", os.path.basename(filename or "sponsor.png"))
        if os.path.splitext(name)[1].lower() not in (".png", ".jpg", ".jpeg", ".webp", ".svg", ".gif"):
            raise ValueError("Sponsor logos must be PNG, JPG, WEBP, GIF or SVG")
        os.makedirs(SPONSOR_DIR, exist_ok=True)
        base, ext = os.path.splitext(name)
        n = 1
        while os.path.exists(os.path.join(SPONSOR_DIR, name)):   # don't overwrite one in use
            n += 1
            name = f"{base}-{n}{ext}"
        with open(os.path.join(SPONSOR_DIR, name), "wb") as f:
            f.write(base64.b64decode(data_b64))
        return f"sponsors/{name}"

    def list_logos(self):
        names = set()
        for folder in (BUNDLED_LOGO_DIR, LOGO_DIR):
            if os.path.isdir(folder):
                names.update(f for f in os.listdir(folder) if not f.startswith("."))
        return [f"assets/logos/{n}" for n in sorted(names)]

    def edit_maps(self, maps, current_map=None):
        """The series' maps edited by hand on the Control page (Series & maps):
        names, scores and winners, maps added, removed or moved. The series
        score follows the winners."""
        if not isinstance(maps, list):
            raise ValueError("maps must be a list")
        cfg = self.config.get()
        changes = series_mod.edit_maps(cfg, maps, current_map)
        self.config.update(changes)
        shown = ", ".join(f"{m['name'] or '?'}" + (f" {m['score']['left']}-{m['score']['right']}" if m["score"] else "")
                          + (" (by hand)" if m.get("manual") else "") for m in changes["maps"])
        log(f"Maps edited on the Control page: {shown or 'none'}")

    @holds_follow
    def swap_sides(self, engine=True):
        """The teams change sides: their names, logos, colours and series wins,
        the maps they've won, timeouts, typed player names, who attacks first
        and Team A in the map bans."""
        cfg = self.config.get()
        flip = {"left": "right", "right": "left"}
        names = cfg.get("player_names") or {}
        self.config.update({
            "left": cfg["right"], "right": cfg["left"],
            "maps": [dict(m, winner=flip.get(m.get("winner"), m.get("winner") or ""),
                          **({"score": {"left": m["score"].get("right"), "right": m["score"].get("left")}}
                             if isinstance(m.get("score"), dict) else {}))
                     for m in cfg.get("maps") or []],
            "timeouts": {"left": cfg["timeouts"]["right"], "right": cfg["timeouts"]["left"]},
            "timeout_call": flip.get(cfg.get("timeout_call"), ""),
            "player_names": {"left": names.get("right") or [""] * 5, "right": names.get("left") or [""] * 5},
            "scanned_names": [dict(q, team=flip.get(q.get("team"), q.get("team"))) for q in cfg.get("scanned_names") or []
                              if isinstance(q, dict)],
            "attack_first": flip.get(cfg.get("attack_first"), "right"),
            "map_bans": {"team_a": flip.get((cfg.get("map_bans") or {}).get("team_a"), "right")}})
        if self.timeouts.team:   # (a timeout running: still the same team's)
            self.timeouts.team = flip[self.timeouts.team]
        if getattr(self, "_auto_timeout", ""):
            self._auto_timeout = flip[self._auto_timeout]
        log(f"Sides swapped: {cfg['right']['name'] or 'right team'} on the left")
        if engine:   # (connected: the GFX Engine's Global teams swap too, as the HUD follows them)
            self.engine.swap_global()

    def set_network(self, enabled):
        self.config.update({"allow_network": bool(enabled)})
        if self.server:
            self.server.restart(self.host())
        log("Other PCs on your network can now read the HUD" if enabled else "HUD is now only reachable from this PC")

    def host(self):
        cfg = self.config.get()
        return "0.0.0.0" if remoteaccess.wants_network() or cfg.get("allow_network") else cfg["http_host"]

    def problem_report(self):
        """One zip to send in after a show: the frames the reader saved by
        itself when it couldn't read something (frames/auto), the frames saved
        with Save frame, the logs, and what the HUD has now (no config: it
        can hold cam links). Saved in frames/, returns its path."""
        import zipfile
        folder = os.path.join(DATA_DIR, "frames")
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, time.strftime("problem-report-%Y%m%d-%H%M%S.zip"))
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
            for root, _, files in os.walk(folder):
                for name in sorted(files):
                    if name.startswith("problem-report-"):
                        continue
                    full = os.path.join(root, name)
                    z.write(full, os.path.relpath(full, folder))
            with self._lock:
                state = json.loads(json.dumps(self.state, default=str))
            from .version import VERSION
            cfg = self.config.get()
            z.writestr("state-now.json", json.dumps({
                "version": VERSION, "mode": self.mode, "role": self.role, "state": state,
                "agent_select": self.agent_select.view([]), "agent_select_source": self.agent_select.source,
                # (what decides which team is which, and what the Riot Client gave)
                "attack_first": cfg.get("attack_first"), "team_size": cfg.get("team_size"),
                "current_map": cfg.get("current_map"), "maps": cfg.get("maps"),
                "teams": {side: (cfg.get(side) or {}).get("name") for side in ("left", "right")},
                "riot": self.riot.info(), "riot_roster": self.riot_roster, "select_owner": dict(self._sel["owner"]),
                "names_seen": {k: sorted(v) for k, v in self.rosters.names.items()},
                "reader": self.reader.info(), "feed": self.feed.info()}, indent=1, default=str))
            z.writestr("log-recent.txt", "\n".join(f"[{e['time']}] {e['level'].upper():5} {e['message']}" for e in since(0)))
        log(f"Problem report saved: {os.path.basename(path)}")
        return path

    def open_folder(self, which):
        folders = {"output": self.config.output_dir(), "logos": LOGO_DIR, "app": DATA_DIR, "sponsors": SPONSOR_DIR,
                   "frames": os.path.join(DATA_DIR, "frames"),
                   "recordings": os.path.join(DATA_DIR, "recordings")}
        path = folders[which]
        os.makedirs(path, exist_ok=True)
        if sys.platform == "win32":
            os.startfile(path)  # noqa: only exists on Windows
        else:
            subprocess.Popen(["xdg-open" if sys.platform != "darwin" else "open", path])


def parse_range(header, size):
    """'bytes=100-' -> (100, size - 1); None if absent or unusable."""
    m = re.fullmatch(r"bytes=(\d*)-(\d*)", (header or "").strip())
    if not m or size <= 0 or (not m.group(1) and not m.group(2)):
        return None
    if m.group(1):
        start = int(m.group(1))
        end = min(int(m.group(2)), size - 1) if m.group(2) else size - 1
    else:  # last N bytes
        start, end = max(0, size - int(m.group(2))), size - 1
    return (start, end) if start <= end < size else None


DESIGNS = {"scc2027": "SCC 2027", "default2026": "Default 2026"}


def overlay_location(cfg, board, query=""):
    """Where /overlay (board False) or /scoreboard (board True) goes for the
    HUD design picked in Control, or the one asked for with ?design=."""
    asked = (parse_qs(query).get("design") or [""])[0]
    design = asked if asked in DESIGNS else cfg.get("hud_design") or "scc2027"
    if design not in DESIGNS:
        design = "scc2027"
    if design == "scc2027":
        q = "&".join(x for x in [query, "part=board" if board else ""] if x)
        return "/scc2027/index.html" + (f"?{q}" if q else "")
    return f"/{'scoreboard' if board else 'hud'}/Console.html" + (f"?{query}" if query else "")


def check_gfx(text):
    """Observer client: is the GFX PC's HUD reachable at this address?"""
    from .overlay_window import gfx_base_url
    try:
        base = gfx_base_url(text)
    except ValueError as e:
        return {"ok": False, "error": str(e)}
    try:
        # Straight to the GFX PC on the network, never through a web proxy.
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(base + "/api/state", timeout=3) as r:
            ok = "game" in json.loads(r.read())
    except Exception as e:
        reason = getattr(e, "reason", e)
        return {"ok": False, "error": f"Can't reach the HUD at {base} ({reason}). Check the address, that VALORANT HUD is "
                                      "running there, and that \"Let other PCs on the network read the HUD\" is ticked."}
    if not ok:
        return {"ok": False, "error": f"{base} isn't a VALORANT HUD"}
    return {"ok": True, "overlay": base + "/overlay"}


def find_gfx(port):
    """The GFX PCs on this network with the HUD running (and letting other
    PCs read it): [{"ip", "overlay", "teams"}]."""
    from .discover import find_huds

    def is_gfx(state):
        return "game" in state and (state.get("app") or {}).get("role") != "observer"
    out = []
    for hit in find_huds(port, is_gfx):
        cfg = hit["state"].get("config") or {}
        teams = " vs ".join(t for t in ((cfg.get("left") or {}).get("name"), (cfg.get("right") or {}).get("name")) if t)
        out.append({"ip": hit["ip"], "overlay": hit["url"] + "/overlay", "teams": teams})
    log(f"Looked for the HUD on the network: {len(out)} found" + "".join(f", {h['ip']}" for h in out))
    return out


def lan_ip():
    """This PC's address on the local network (no traffic is sent)."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("10.255.255.255", 1))
            return s.getsockname()[0]
    except OSError:
        return None


def _is_local(address):
    return address in ("127.0.0.1", "::1") or address.startswith("127.")


def make_handler(app):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def _send(self, body, ctype="application/json", status=200):
            if isinstance(body, str):
                body = body.encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()
            self.wfile.write(body)

        def _static(self, rel):
            path = web_file(unquote(rel))
            if not path:
                return self._send('{"error":"not found"}', status=404)
            ctype = mimetypes.guess_type(path)[0] or "application/octet-stream"
            try:
                body = recolor.served(path, unquote(rel), recolor.colours(app.config.get()))
            except Exception as e:
                log(f"Couldn't recolour {rel}: {e!r}", "warn")
                body = None
            if body is not None:
                return self._send(body, ctype)
            size = os.path.getsize(path)
            span = parse_range(self.headers.get("Range"), size)
            if span is None and size < 8 * 1024 * 1024:
                with open(path, "rb") as f:
                    return self._send(f.read(), ctype)
            # Big files (background videos) are streamed, with byte ranges so
            # the browser can seek and loop.
            start, end = span or (0, size - 1)
            self.send_response(206 if span else 200)
            self.send_header("Content-Type", ctype)
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Length", str(end - start + 1))
            if span:
                self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            try:
                with open(path, "rb") as f:
                    f.seek(start)
                    left = end - start + 1
                    while left > 0:
                        chunk = f.read(min(256 * 1024, left))
                        if not chunk:
                            break
                        self.wfile.write(chunk)
                        left -= len(chunk)
            except (ConnectionError, OSError):
                pass  # the browser stopped reading (normal while seeking)

        def do_GET(self):
            # A browser on another device: this PC's browser code first (scc_shared/remoteaccess.py).
            if remoteaccess.handle(self, "GET", urlparse(self.path).path, app.config.get().get("allow_network")):
                return
            url = urlparse(self.path)
            path = url.path
            if appearance.handle(self, "GET", path, DATA_DIR):
                return
            if hudedit.handle(self, "GET", path, DATA_DIR):
                return
            if startpick.handle(self, "GET", path, DATA_DIR):
                return
            if path == "/":
                self.send_response(302)
                self.send_header("Location", "/control")
                self.end_headers()
            elif path == "/api/observer/check":
                # Observer client: can this PC reach the GFX PC's HUD?
                if not _is_local(self.client_address[0]):
                    return self._send('{"error":"forbidden"}', status=403)
                self._send(json.dumps(check_gfx((parse_qs(url.query).get("url") or [""])[0])))
            elif path == "/api/reader/windows":
                # Control > Live data > Game window: the open windows to pick from.
                if not _is_local(self.client_address[0]):
                    return self._send('{"error":"forbidden"}', status=403)
                from scc_shared import dpi
                wins = [{k: w[k] for k in ("title", "exe", "width", "height", "screen", "valorant")}
                        for w in reader_mod.game_windows()]
                self._send(json.dumps({"windows": wins, "screens": len(dpi.monitors())}))
            elif path == "/api/observer/find":
                # Observer client: the GFX PCs running the HUD on this network.
                if not _is_local(self.client_address[0]):
                    return self._send('{"error":"forbidden"}', status=403)
                self._send(json.dumps({"huds": find_gfx(app.config.get()["http_port"])}))
            elif path in ("/overlay", "/scoreboard", "/hud", "/hud/", "/scoreboard/"):
                # The HUD design picked in Control (?design= to see another):
                # SCC 2027 is one page (web/scc2027; /scoreboard is its buy-phase
                # board alone); Default 2026 is the templates in web/hud and
                # web/scoreboard (their images load relative to their own folder).
                board = path.startswith("/scoreboard")
                self.send_response(302)
                self.send_header("Location", overlay_location(app.config.get(), board, url.query))
                self.end_headers()
            elif path in ("/agent-select", "/agent-select/"):
                # The chosen look (?look= to see another).
                look = (parse_qs(url.query).get("look") or [(app.config.get().get("agent_select") or {}).get("look")])[0]
                page = "/select/Console.html" if look != "champions" else "/agent-select-champions.html"
                self.send_response(302)
                self.send_header("Location", page + (f"?{url.query}" if url.query else ""))
                self.end_headers()
            elif path in ("/map-bans", "/map-bans/"):
                # The map bans graphic (?bo=1 or ?bo=3).
                self.send_response(302)
                self.send_header("Location", "/mapbans/index.html" + (f"?{url.query}" if url.query else ""))
                self.end_headers()
            elif path == "/api/map-bans":
                bo = (parse_qs(url.query).get("bo") or [str(app.config.get().get("best_of") or 3)])[0]
                self._send(json.dumps(mapbans.view(app.config.get(), bo)))
            elif path.startswith("/map-art/"):
                art = app.map_art.path(unquote(path[len("/map-art/"):]))
                if not art:
                    return self._send('{"error":"not found"}', status=404)
                with open(art, "rb") as f:
                    self._send(f.read(), mimetypes.guess_type(art)[0] or "image/png")
            elif path in ("/control", "/start", "/observer"):
                self._static(path[1:] + ".html")
            elif path == "/api/state":
                self._send(app.state_json())
            elif path == "/api/engine":
                self._send(json.dumps(app.engine.status()))
            elif path == "/api/log":
                after = int((parse_qs(url.query).get("after") or ["0"])[0])
                self._send(json.dumps(since(after)))
            elif path == "/api/state/stream":
                self._stream()
            elif path == "/api/perf":
                # SCC Broadcast Engine's Settings > Performance (this process's timings, and the pages')
                if not _is_local(self.client_address[0]):
                    return self._send('{"error":"forbidden"}', status=403)
                self._send(json.dumps(perf.report("val")))
            elif path == "/hud.json":
                self._send(json.dumps([app.current_fields()]))
            elif path == "/hud.csv":
                self._send(outputs.to_csv(app.current_fields()), "text/csv; charset=utf-8")
            elif path == "/hud.xml":
                self._send(outputs.to_xml(app.current_fields()), "application/xml; charset=utf-8")
            elif path == "/api/fonts":
                from . import fonts
                self._send(json.dumps({"fonts": fonts.families()}))
            elif path.startswith("/fonts/local/"):
                # An installed font, for the player cam's name and K / D / A.
                from . import fonts
                file = fonts.path_of(unquote(path[len("/fonts/local/"):]))
                if not file:
                    return self._send('{"error":"not found"}', status=404)
                with open(file, "rb") as f:
                    body = f.read()
                self.send_response(200)
                self.send_header("Content-Type", "font/otf" if file.lower().endswith(".otf") else "font/ttf")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "max-age=3600")
                self.send_header("Access-Control-Allow-Origin", "*")
                self.end_headers()
                self.wfile.write(body)
            elif path == "/api/logos":
                self._send(json.dumps(app.list_logos()))
            else:
                self._static(path.lstrip("/"))

        def _stream(self):
            """The state pushed to a page whenever what it says changes (at
            most every STREAM_GAP; again every STREAM_AGAIN regardless), as
            server-sent events. The pages fall back to asking /api/state
            when they can't have it. Ends when the page goes, or the app stops."""
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Connection", "close")
            self.end_headers()
            self.close_connection = True
            seen, says, sent = -1, None, 0.0
            try:
                self.wfile.write(b"retry: 1000\n\n")
                self.wfile.flush()
                while not app._stop.is_set():
                    text, now_says = app.state_now()
                    now = time.monotonic()
                    if now_says != says or now - sent >= app.STREAM_AGAIN:
                        self.wfile.write(b"data: " + text + b"\n\n")
                        self.wfile.flush()
                        says, sent = now_says, now
                    seen = app.wait_change(seen, 1.0)
                    if not app._stop.is_set():
                        app._stop.wait(max(0.0, app.STREAM_GAP - (time.monotonic() - now)))
            except (ConnectionError, OSError, ValueError):
                pass   # (the page went)

        def do_OPTIONS(self):
            # Player cams post here from the Player Cam app's own page.
            self.send_response(204)
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type")
            self.send_header("Access-Control-Allow-Private-Network", "true")
            self.send_header("Content-Length", "0")
            self.end_headers()

        def do_POST(self):
            # A browser on another device: this PC's browser code first (scc_shared/remoteaccess.py).
            if remoteaccess.handle(self, "POST", urlparse(self.path).path, app.config.get().get("allow_network")):
                return
            if urlparse(self.path).path == "/api/perf/frame":
                # An overlay page's frame rate (Settings > Performance), from any PC showing it.
                try:
                    n = min(int(self.headers.get("Content-Length") or 0), 4096)
                    body = json.loads(self.rfile.read(n) or b"{}")
                    return self._send(json.dumps(perf.frame_report("val", body, self.client_address[0])))
                except (ValueError, TypeError) as e:
                    return self._send(json.dumps({"error": str(e)}), status=400)
            try:
                self._do_post()
            finally:
                app._state_cache = None   # (the next look at the state sees the change)
                app.changed()

        def _do_post(self):
            # Other PCs may read the HUD (when allowed), but only this PC can
            # change it.
            url = urlparse(self.path)
            path = url.path
            if appearance.handle(self, "POST", path, DATA_DIR):
                return
            if hudedit.handle(self, "POST", path, DATA_DIR):
                return
            if startpick.handle(self, "POST", path, DATA_DIR):
                return
            if path in ("/api/cam/poll", "/api/cam/send", "/api/cam/list"):
                length = int(self.headers.get("Content-Length") or 0)
                try:
                    body = json.loads(self.rfile.read(length) or b"{}")
                    return self._send(json.dumps(app.cam_post(path, body, self.client_address[0])))
                except (ValueError, TypeError, AttributeError) as e:
                    return self._send(json.dumps({"error": str(e)}), status=400)
            # An observer PC's screen reader sends its readings here.
            lan_feed = path == "/api/ingest" and app.config.get().get("allow_network")
            if not _is_local(self.client_address[0]) and not lan_feed:
                return self._send('{"error":"Changes can only be made on the HUD PC"}', status=403)
            length = int(self.headers.get("Content-Length") or 0)
            if path == "/api/custom-design":
                # Custom design: HUD Builder, built in (hudbuilder/embed.py).
                try:
                    return self._send(json.dumps({"url": hud_builder.open_window(app.builder, "Custom design · VALORANT HUD")}))
                except ValueError as e:
                    return self._send(json.dumps({"error": str(e)}), status=400)
            if path.startswith("/api/engine/"):
                # Connect to GFX Engine (see enginelink.py).
                try:
                    body = json.loads(self.rfile.read(length) or b"{}")
                    reply = app.engine.handle("POST", path, body)
                    if reply is None:
                        return self._send('{"error":"not found"}', status=404)
                    return self._send(json.dumps(reply))
                except (ValueError, TypeError, KeyError, OSError) as e:
                    return self._send(json.dumps({"error": str(e)}), status=400)
            try:
                body = json.loads(self.rfile.read(length) or b"{}")
                if path == "/api/config":
                    was = app.config.get().get("team_size")
                    app.config.update(body)
                    if app.mode == "demo" and app.config.get().get("team_size") != was:
                        app.set_mode("demo")   # the demo match again, with the new team size
                elif path == "/api/maps":
                    app.edit_maps(body.get("maps"), body.get("current_map"))
                elif path == "/api/swap":
                    app.swap_sides()
                elif path == "/api/team-ign":
                    app.set_team_ign(body.get("side"), body.get("ign"))
                elif path == "/api/sponsor":
                    saved = app.save_sponsor(body.get("filename"), body["data"])
                    return self._send(json.dumps({"path": saved}))
                elif path == "/api/sponsors":
                    sponsors = [str(p) for p in body.get("sponsors", []) if web_file(str(p))]
                    seconds = max(1.0, min(60.0, float(body.get("seconds") or 4)))
                    app.config.update({"sponsors": sponsors, "sponsor_seconds": seconds})
                    log(f"Sponsors saved: {len(sponsors)} logo(s), {seconds:g} s each" if sponsors
                        else "Sponsors saved: none (no sponsor logos on the HUD)")
                elif path == "/api/logo":
                    app.save_logo(body["side"], body.get("filename"), body["data"])
                elif path == "/api/mode":
                    app.set_mode(body["mode"], body.get("speed"))
                elif path == "/api/network":
                    app.set_network(body["enabled"])
                elif path == "/api/open":
                    app.open_folder(body["folder"])
                elif path == "/api/ingest":
                    # Live match data (partial updates, see valhud/game.py).
                    return self._send(json.dumps(app.ingest(body)))
                elif path == "/api/update/check":
                    app.updater.check()
                elif path == "/api/update/install":
                    app.updater.install_in_background()
                elif path == "/api/update/rollback":
                    app.updater.rollback_in_background()
                elif path == "/api/overlay-window":
                    if not app.overlay_window:
                        raise ValueError("The HUD window is only available in the desktop app")
                    if body.get("url") is not None:
                        app.config.update({"observer_url": body["url"]})
                    app.overlay_window.set(None if body.get("open") is None else bool(body.get("open")),
                                           body.get("screen"), body.get("url"), body.get("show"))
                elif path == "/api/reader/names":
                    names, missed = app.reader.scan_names()
                    if app.config.get().get("team_size") == 2:
                        names = {side: {game.SEATS_2V2[(side, seat)]: name for seat, name in seats.items()
                                        if (side, seat) in game.SEATS_2V2} for side, seats in names.items()}
                    # Kept by agent, not seat (they used to go in as typed names
                    # by seat, and stayed on those seats the next map, where
                    # other players sit): until the next agent select.
                    with app._lock:
                        agents = {(p["team"], p["slot"]): p.get("agent") for p in app.state["players"]}
                    # (a list: the config's dicts merge, a list replaces)
                    scanned = [{"team": side, "agent": agents[(side, seat)], "name": name}
                               for side, seats in names.items() for seat, name in seats.items() if agents.get((side, seat))]
                    app.config.update({"scanned_names": scanned})
                    found = len(scanned)
                    log(f"Scanned names: {found} of {2 * (app.config.get().get('team_size') or 5)} placed"
                        + (f"; couldn't tell whose: {', '.join(missed)}" if missed else ""))
                    app.last_scan = {"found": found, "missed": missed}
                elif path == "/api/report":
                    app.problem_report()
                    app.open_folder("frames")
                elif path == "/api/reader/save":
                    saved = app.reader.save_frame(os.path.join(DATA_DIR, "frames"))
                    log(f"Saved the screen and what was read from it: {saved}")
                    app.open_folder("frames")
                elif path == "/api/reader/spectate":
                    app.reader.set_spectate(body.get("enabled"))
                elif path == "/api/reader":
                    app.set_reader(body.get("enabled"))
                elif path == "/api/agent-select":
                    app.agent_select_update(body, "control panel")
                elif path == "/api/agent-select/demo":
                    app.agent_select_demo(bool(body.get("on")))
                elif path == "/api/role":
                    # (a browser on another device never switches this PC's client: it opens the one this PC is on)
                    if not (getattr(self, "remote_ip", None) and app.role and body.get("role") != app.role):
                        app.set_role(body.get("role"))
                else:
                    return self._send('{"error":"not found"}', status=404)
                app.refresh(fetch=False)
                self._send(json.dumps(app.snapshot()))
            except (ValueError, KeyError, OSError) as e:
                self._send(json.dumps({"error": str(e)}), status=400)

    return Handler


class TlsServer(ThreadingHTTPServer):
    """The same server over https (for VDO.Ninja cam links on another PC's
    HUD window). The handshake happens in each connection's own thread, so a
    slow one holds nothing up."""

    daemon_threads = True

    def __init__(self, address, handler, context):
        self.context = context
        super().__init__(address, handler)

    def finish_request(self, request, client_address):
        try:
            request = self.context.wrap_socket(request, server_side=True)
        except (ssl.SSLError, OSError):
            return  # e.g. a browser turning down the certificate
        super().finish_request(request, client_address)


class Server:
    """The HTTP server (and its https twin) in background threads; can be
    restarted on a new host."""

    def __init__(self, app, host, port, https_port=None):
        self.app, self.port, self.https_port = app, port, https_port
        self.httpd = self.httpsd = None
        self._start(host)

    def _start(self, host):
        self.httpd = ThreadingHTTPServer((host, self.port), make_handler(self.app))
        self.httpd.daemon_threads = True
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.host = host
        self.httpsd = None
        if self.https_port:
            try:
                from .tls import server_context
                context = server_context(os.path.join(DATA_DIR, "certs"), ["localhost", "127.0.0.1", lan_ip()])
                if context:
                    self.httpsd = TlsServer((host, self.https_port), make_handler(self.app), context)
                    threading.Thread(target=self.httpsd.serve_forever, daemon=True).start()
            except Exception as e:  # the HUD works without it; only cam links on other PCs need it
                log(f"Couldn't start https on port {self.https_port} ({e}); cam links won't show on other PCs", "warn")

    def restart(self, host):
        if host == self.host:
            return
        self.stop()
        self._start(host)

    def stop(self):
        for server in (self.httpd, self.httpsd):
            if server:
                server.shutdown()
                server.server_close()


def start(app):
    """Start the web server and the game poller. Raises OSError if the port is taken."""
    cfg = app.config.get()
    port = cfg["http_port"]
    app.server = Server(app, app.host(), port, cfg.get("https_port") or port + 10)
    # (browser control switched on or off in SCC Broadcast Engine: listen on the network, or stop)
    app._browser_watch = remoteaccess.watch(lambda: app.server and app.server.restart(app.host()))
    if app.config.get().get("screen_reader"):
        app.reader.set_enabled(True)
    clean_up_old_update()
    app.updater.check_in_background()
    from . import fonts
    threading.Thread(target=fonts.installed, daemon=True).start()   # (the font list, ready for the panel)
    threading.Thread(target=app.run_poller, daemon=True).start()
    # Custom design: design your own HUD (or bring in a .psd / .fig / .sccgfx) on this HUD's data.
    app.builder = hud_builder.start("valorant", "VALORANT HUD", app._builder_snapshot, DATA_DIR,
                                    host_url=lambda: f"http://127.0.0.1:{port}")
    log(f"VALORANT HUD {app.updater.current} running - control panel http://localhost:{port}/control")
    log(f"Overlay (browser source, 1920x1080): http://localhost:{port}/overlay")
    log(f"vMix data source: http://localhost:{port}/hud.csv  - file: {app.config.output_dir()}")
    return app.server
