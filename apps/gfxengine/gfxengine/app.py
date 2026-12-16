"""The running engine: the workspace, what's on air, the data sources, and
the web server for the control panel and the outputs.

    /control              the control panel (Control, Composer, Assets, Data, Transitions, Outputs)
    /output               Program, 1920x1080, see-through (OBS / vMix browser source)
    /output?bus=preview   Preview
    /output?comp=<id>     one graphic as it is on Program (its own browser source)

Game HUDs connect to it: they POST /api/ingest (their stats and the series
score) and GET /api/global (the teams' names, short names and logos).
Bitfocus Companion uses /api/companion (see companion.py).
"""

import copy
import hmac
import ipaddress
import secrets
import json
import mimetypes
import os
import platform
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, quote, unquote, urlparse

from . import adobefonts, appearance, sysfonts, companion, discover, export, globalcfg, mapbans, media, pack, share, wsshare
from scc_shared import perf
from scc_shared.enginelink import PROTOCOL as LINK_PROTOCOL
from .assets import Assets
from .config import DATA_DIR, WEB_DIR, Settings, safe_join
from .data import Sources
from .live import Live
from .log import log, since
from .media import Jobs, LoopBaker, ffmpeg_path, stinger_cut
from .project import Workspace, blank_comp, blank_layer, copy_animations, new_id
from .gameflow import GameFlow
from .stats import GAMES, Stats, read as read_stats, rows as stats_rows
from .teams import Teams, flag, ign_key, player_named, roster_rows
from .teams import mains as team_mains
from . import data as data_mod, matchstats, matchup, results, schedule, standings, tournament, tournaments
from .updater import Updater, clean_up_old_update
from .workspaces import Workspaces

for ext, kind in ((".ttf", "font/ttf"), (".otf", "font/otf"), (".woff", "font/woff"), (".woff2", "font/woff2"), (".ttc", "font/collection"),
                  (".svg", "image/svg+xml"), (".webm", "video/webm"), (".mp4", "video/mp4"), (".json", "application/json"),
                  (".webp", "image/webp"), (".mjs", "text/javascript"), (".js", "text/javascript")):
    mimetypes.add_type(kind, ext)

PAGES = {"/": "/control", "/control": "control.html", "/output": "output.html"}

# SCC Broadcast Engine's own pages (its top bar and run of show), for a browser
# on the network: /sccbe/... on this port is passed on to the app on this PC
# (SCCBE_SHELL, set by the app). Opened in a browser, /control goes there.
SHELL_PREFIX = "/sccbe"
_HOST_RE = re.compile(r"^[A-Za-z0-9.\-]+(:\d{1,5})?$|^\[[0-9A-Fa-f:.]+\](:\d{1,5})?$")


def shell_url():
    return os.environ.get("SCCBE_SHELL") or ""


# How long a HUD keeps its place on the engine after it last sent (another
# copy of the same HUD is turned away meanwhile).
FEED_HOLD = 12
FEED_QUIET = 6   # (a HUD sends at least every 4 s: one quiet this long has stopped)
# The game HUDs a Composer graphic can be added to (as their overlay): game -> the HUD's name.
HUD_LOOK_GAMES = {"rl": "Rocket League HUD"}
EAFC_FEED = "EA FC HUD"   # (its source name: see apps/eafchud)


class Paired(ValueError):
    """A HUD talking to an engine it isn't paired with (code "wrong_engine"),
    or a second copy of a HUD the engine already has (code "taken")."""

    def __init__(self, msg, code):
        super().__init__(msg)
        self.code = code


def _is_local(ip):
    return ip in ("127.0.0.1", "::1", "::ffff:127.0.0.1")


def new_key():
    """A fresh 6-digit pairing code."""
    return f"{secrets.randbelow(10 ** 6):06d}"


KEY_NEEDED = "This engine needs its pairing code (on the engine's PC: Outputs > Network)"


def key_check(client_ip, origin, host, given, key, require):
    """Whether a request that changes something may: None if it may, else why not.

    - On this PC, from a program (a HUD, Companion, no Origin) or from a page
      this PC serves (the control panel, a HUD's page): yes.
    - On this PC, from some other web page (a site open in a browser here): only
      with the code, so a web page can't drive the engine.
    - From another PC: with the code when require_key is on; as before when off.
    """
    if key and given and hmac.compare_digest(str(given).strip().encode(), str(key).encode()):
        return None
    if _is_local(client_ip):
        if not origin or _own_origin(origin, host):
            return None
        return KEY_NEEDED
    if not require:
        if origin and origin != "null" and not _own_origin(origin, host) and not _lan_origin(origin):
            return KEY_NEEDED   # (a web page on the internet, through a browser on the network)
        return None
    return KEY_NEEDED


def _origin_host(origin):
    try:
        return (urlparse(origin).hostname or "").lower()
    except ValueError:
        return ""


def _own_origin(origin, host):
    """A page served by this PC (any of its apps' ports) or by this engine."""
    o = _origin_host(origin)
    if not o:
        return False
    if o in ("localhost", "127.0.0.1", "::1"):
        return True
    if host and o == (host.rsplit(":", 1)[0] if not host.startswith("[") else host[1:host.find("]")]).lower():
        return True
    return o in discover.own_addresses()


def _lan_origin(origin):
    o = _origin_host(origin)
    try:
        ip = ipaddress.ip_address(o)
    except ValueError:
        return o.endswith(".local") or "." not in o   # (a PC's name on the network)
    return ip.is_private


class Engine:
    def __init__(self, settings=None, workspaces_dir=None, starter=None, library_dir=None, legacy_dir=None):
        from . import config
        self.settings = settings or Settings()
        self.workspaces = Workspaces(workspaces_dir or config.WORKSPACES_DIR,
                                     config.STARTER_DIR if starter is None else starter,
                                     legacy=config.LEGACY_WORKSPACE_DIR if legacy_dir is None else legacy_dir)
        self.library_dir = library_dir or config.LIBRARY_DIR
        self.teams = Teams(self.library_dir)
        self.adobe_kit = adobefonts.Kit(self.library_dir)
        self.system_fonts = sysfonts.shared(self.library_dir)
        threading.Thread(target=self.system_fonts.fonts, daemon=True).start()   # (read once, in the background)
        self.jobs = Jobs()
        # (saved match stats: this PC's, every workspace's - see matchstats.py)
        self.matches = matchstats.MatchStore(os.path.join(DATA_DIR, "match-stats"))
        self.updater = Updater()
        self.server = None
        self.assets_rev = 0
        self.version = 0
        # Data sent by game HUDs ("League HUD" -> its fields), kept while the engine runs.
        self.feeds = {}
        self.feeds_rev = 0
        # (when it came, its table) - see set_run_of_show
        self.run_of_show = (0.0, [["Field", "Value"]])
        if not self.settings.get().get("network_key"):
            self.settings.update({"network_key": new_key()})
        if not self.settings.get().get("engine_id") or self.settings.get().get("engine_id_pc") != socket.gethostname():
            self.settings.update({"engine_id": uuid.uuid4().hex[:16], "engine_id_pc": socket.gethostname()})
        self.id = self.settings.get()["engine_id"]
        self._turned_away = {}  # (HUD, address) -> when it was last logged
        self.ws = self.live = self.assets = self.sources = self.stats = None
        self._cond = threading.Condition()
        self._parts_lock = threading.Lock()
        self._parts = None      # (version, made at, {key: JSON}): the state, made once for every output
        self._json_memo = {}    # key -> (the object, its JSON): parts that didn't change aren't made again
        self._pcache = (None, {})   # (the project snapshot, what's worked out from it): see _from_project
        self._fonts_cache = (None, 0, [])
        self._ffmpeg_cache = (0, False)
        # (background loops in their colour, made once: see media.LoopBaker)
        self.loops = LoopBaker(os.path.join(DATA_DIR, "cache", "loops"))
        self._loop_wanted = None
        threading.Thread(target=self._trim_photos, daemon=True).start()
        self._open_lock = threading.Lock()
        self.jobs.listeners.append(self.changed)
        self.jobs.listeners.append(self._job_changed)
        wid = self.settings.get().get("workspace")
        if not self.workspaces.path(wid):
            listed = self.workspaces.list()
            wid = listed[0]["id"] if listed else self.workspaces.create("SCC Broadcast", "scc")
        self.open(wid)
        self.beacon = discover.Beacon(self._beacon_info)
        threading.Thread(target=self._watch_stats, daemon=True).start()

    def _watch_stats(self):
        """The stats go from LIVE to FINAL when the HUD stops sending: tell the pages."""
        was = None
        while True:
            time.sleep(2)
            now = self.stats.live() if self.stats else False
            if was is not None and now != was:
                self.feeds_rev += 1
                self.changed()
            was = now

    def open(self, wid):
        """Opens a workspace: its graphics go on the control panel and the outputs."""
        folder = self.workspaces.path(wid)
        if not folder:
            raise KeyError("No such workspace")
        with self._open_lock:
            old = (self.ws, self.sources)
            ws = Workspace(folder, starter=None)
            updated = pack.upgrade(ws, self.workspaces.starter)
            live = Live(ws)
            assets = Assets(ws, self.jobs, self.library_dir)
            sources = Sources(ws)
            for thing in (ws, live, sources):
                thing.listeners.append(self.changed)
            self.ws, self.live, self.assets, self.sources = ws, live, assets, sources
            self.stats = Stats(folder)
            self.gameflow = GameFlow(folder)
            if old[1]:
                old[1].stop()
            if old[0]:
                old[0].close()
            if self.settings.get().get("workspace") != wid:
                self.settings.update({"workspace": wid})
            self.workspace_id = wid
            self._ensure_tournaments()
        self.assets_rev += 1
        threading.Thread(target=sources.refresh, daemon=True).start()
        log(f"Opened the workspace {ws.get()['name']}")
        if updated:
            log(f"Updated the SCC graphics: {', '.join(updated)}")
        self.changed()

    def _beacon_info(self):
        s = self.settings.get()
        return {"name": self.name(), "port": s["http_port"], "network": s["allow_network"], "version": self.updater.current,
                "address": s.get("network_address") or "", "id": self.id}

    def name(self):
        return self.settings.get().get("name") or socket.gethostname()

    def _job_changed(self):
        if any(j["status"] != "running" for j in self.jobs.list()):
            self.assets_rev += 1

    def changed(self):
        with self._cond:
            self.version += 1
            self._cond.notify_all()

    def wait(self, timeout, version=None):
        """Waits for a change (or, given the version last seen, returns at once if it's already changed)."""
        with self._cond:
            if version is None or self.version == version:
                self._cond.wait(timeout)

    def _from_project(self, name, make):
        """make(project), worked out once for each version of the project
        (the snapshot is the same object until the project changes). Read
        only: callers that change it copy it first."""
        project = self.ws.snapshot()
        cache = self._pcache
        if cache[0] is not project:
            cache = self._pcache = (project, {})
        if name not in cache[1]:
            cache[1][name] = make(project)
        return cache[1][name]

    def _clean_global(self):
        return self._from_project("global", lambda p: globalcfg.clean(copy.deepcopy(p.get("global"))))

    def global_config(self):
        # (worked out once per project change: each data change asked for it
        # several times, each a deep copy and a clean of the whole of Global)
        return copy.deepcopy(self._clean_global())

    def hud_global(self):
        """Global as the game HUDs take it: with each side's roster (name,
        in-game ID, headshot) from the Teams tab, for their player photos
        (the VALORANT HUD's Ace graphic)."""
        g = self.global_config()
        for side in ("left", "right"):
            team = self.teams.find(g[side]["name"], g[side]["game"]) or {}
            g[side]["players"] = [{"name": p.get("name", ""), "ign": p.get("ign", ""), "photo": p.get("photo", "")}
                                  for p in team.get("players") or []]
            # (the name the HUDs show on air: the team list's overlay name, else
            # the name; and the team's secondary colour, else its colour)
            g[side]["overlay"] = team.get("overlay") or g[side]["name"]
            g[side]["color2"] = team.get("color2") or g[side]["color"]
        return g

    def live_game(self):
        """The game of the game HUD that sent last ("" if none is connected)."""
        feeds = [f for f in list(self.feeds.values()) if f.get("game")]
        return max(feeds, key=lambda f: f.get("at", 0))["game"] if feeds else ""

    def data_snapshot(self):
        """The tables graphics read: the data sources, "Global", and what game HUDs send."""
        snap = self.sources.snapshot()
        g = self.global_config()
        snap["tables"]["Global"] = globalcfg.rows(g, self.live_game(), self.teams.find)
        self._colour_global_loop(snap["tables"]["Global"])
        snap["tables"]["Global"].append(["Tournament name", tournaments.active_name(self.ws.snapshot().get("tournaments"))])
        snap["tables"]["Sponsors"] = globalcfg.sponsor_rows(g)
        snap["tables"]["Team colours"] = globalcfg.team_colour_rows(g)
        try:
            snap["tables"]["Stats"] = self.stats.rows(
                {side: g[side]["name"] for side in ("left", "right")}, g["player_stats"],
                lambda side, name: player_named(self.teams.find(g[side]["name"], g[side]["game"]), name), g["pictures"])
        except Exception as e:   # (the game's stats can't take the whole engine down)
            if not getattr(self, "_stats_failed", False):
                log(f"Couldn't read the game's stats: {e!r}")
            self._stats_failed = True
            snap["tables"]["Stats"] = stats_rows(None, False)
        snap["tables"]["Tournament"] = tournament.rows(g["tournament"], self.teams.find)
        snap["tables"]["Teams"] = self.teams.rows()
        snap["tables"]["Schedule"] = schedule.rows(g["schedule"], self.teams.find)
        snap["tables"]["Standings"] = standings.rows(g["standings"], self.teams.find, g["event"])
        snap["tables"]["Desk"] = globalcfg.desk_rows(g, self.teams.find, self.live_game())
        side = g["roster"]
        stats_names = dict(r[:2] for r in snap["tables"]["Stats"][1:] if len(r) >= 2)
        names = lambda s_: [stats_names.get(f"{s_.title()} player {i}", "") for i in range(1, 6)]   # noqa: E731
        # "Roster" is the team the player graphics show; "Opponent" is the other
        # team in Global, for the Opponent lineup graphics. A team picked from
        # the Teams tab (not one of Global's) has no game stats; its opponent is
        # the other side if it's one of Global's teams, else Global's right team.
        if side == "team":
            pick = g["roster_team"]
            team = self.teams.find(pick["name"], pick["game"]) or {"name": pick["name"], "game": pick["game"]}
            playing = next((s_ for s_ in ("left", "right") if g[s_]["name"].lower() == team["name"].lower()), "")
            snap["tables"]["Roster"] = roster_rows(team, playing or "team", names(playing) if playing else None)
            opp = "left" if playing == "right" else "right"
            name, game = team["name"], team.get("game", "")
        else:
            snap["tables"]["Roster"] = roster_rows(self.teams.find(g[side]["name"], g[side]["game"]), side, names(side))
            opp = "right" if side == "left" else "left"
            name, game = g[side]["name"], g[side]["game"]
        snap["tables"]["Opponent"] = roster_rows(self.teams.find(g[opp]["name"], g[opp]["game"]), opp, names(opp))
        # The Recent Results graphic: the past results of the team the player graphics show.
        title = " ".join(x for x in (g["event"], "RESULTS") if x)
        saved = self.matches.all()
        past = matchstats.results_list(saved) if g["results_src"] == "recent" else g["results"]
        snap["tables"]["Results"] = results.rows(past, name, lambda n: self.teams.find(n, game), title, g["results_src"])
        team_of = lambda s_: self.teams.find(g[s_]["name"], g[s_]["game"])   # noqa: E731
        # (the EA FC HUD: the names its players typed in their Player Cams, and HALF TIME)
        eafc = dict(r for r in ((self.feeds.get(EAFC_FEED) or {}).get("rows") or [])[1:] if len(r) == 2)
        snap["tables"]["Spotlight"] = matchup.spotlight_rows(g, team_of, flag, eafc)
        try:
            snap["tables"]["Head to head"] = matchup.h2h_rows(g, self.stats.data, team_of, player_named, saved)
        except Exception as e:   # (like the stats: never the whole engine)
            log(f"Couldn't work out the head to head: {e!r}")
            snap["tables"]["Head to head"] = matchup.h2h_rows(g, None, team_of, player_named, [])
        # Tonight's run of show (SCC Broadcast Engine's, on the left of Control).
        snap["tables"]["Run of show"] = self.run_of_show[1]
        snap["tables"]["Game flow"] = self.gameflow.rows()
        for name, feed in self.feeds.items():
            snap["tables"][name] = feed["rows"]
        # (always there, empty until the VALORANT HUD connects, so graphics can be built on it)
        bans = next((f["map_bans"] for f in self.feeds.values() if f.get("map_bans")), None)
        snap["tables"][mapbans.TABLE] = mapbans.rows(bans, g)
        snap["tables"]["HUDs"] = self.hud_rows()
        snap["rev"] = f"{snap['rev']}.{self.ws.rev}.{self.feeds_rev}.{int(self.stats.live())}.{self.teams.rev}.{self.matches.rev}"
        snap["now"] = time.time()   # (the outputs line their clocks up with it: the sponsors change together)
        snap["matches"] = {"count": len(saved), "rev": self.matches.rev}
        snap["stats"] = {"live": self.stats.live(), "kept": bool(self.stats.data),
                         "from": (self.stats.data or {}).get("source", ""), "at": (self.stats.data or {}).get("at", 0)}
        snap["feeds"] = {name: {"from": f["from"], "game": f["game"], "age": round(time.time() - f["at"], 1),
                                # (a HUD on another PC must let other PCs read it for its pages to show here)
                                "unreachable": bool(f.get("hud") and f["hud"]["remote"] and not f["hud"]["network"]),
                                # (another PC running a different SCC Broadcast Engine: says so on Home)
                                "other_version": f.get("protocol", LINK_PROTOCOL) != LINK_PROTOCOL}
                         for name, f in self.feeds.items()}
        return snap

    def state(self):
        """Everything the pages show (the outputs only use project, live and data)."""
        s = self.settings.get()
        project = self.ws.snapshot()
        return {
            "app": {"name": self.name(), "version": self.updater.current, "port": s["http_port"],
                    "network": s["allow_network"], "require_key": bool(s.get("require_key")),
                    # (where other PCs reach it: the one network chosen, or every one)
                    "addresses": [s["network_address"]] if s.get("network_address") else discover.own_addresses(),
                    "all_addresses": discover.own_addresses(), "network_address": s.get("network_address") or "",
                    "ffmpeg": self._has_ffmpeg(), "platform": platform.system()},
            "workspace": {"id": self.workspace_id, "name": project.get("name", ""),
                          "picture": bool(project.get("picture"))},
            "rev": self.ws.rev, "assets_rev": self.assets_rev,
            "project": project, "live": self.live.get(), "data": self.data_snapshot(),
            "global": self._clean_global(),
            "tournaments": self._from_project("tournaments", lambda p: tournaments.summary(
                tournaments.clean(copy.deepcopy(p.get("tournaments")), globalcfg.clean(p.get("global"))))),
            "teams": self.teams.list(),
            "games": list(GAMES.values()),   # (the games there are HUDs for)
            "mains": team_mains(),            # (the agents a player's most played can be: Teams tab)
            "camera_looks": s.get("camera_looks") or [],
            "fonts": self._fonts(), "adobe_fonts": self.adobe_info(), "jobs": self.jobs.list(), "update": self.updater.info(),
        }

    def _fonts(self):
        key = (id(self.ws), self.assets_rev)
        if self._fonts_cache[0] != key or time.monotonic() - self._fonts_cache[1] > 5:
            # (the added fonts, then Adobe Fonts: on this PC and the web project,
            # then the fonts installed on this PC: the first one with a name wins)
            self._fonts_cache = (key, time.monotonic(), self.assets.fonts() + adobefonts.all_fonts(self.adobe_kit)
                                 + self.system_fonts.fonts())
        return self._fonts_cache[2]

    def adobe_info(self):
        """The Adobe Fonts web project saved (its ID) and how many Adobe fonts this PC has."""
        kit = self.adobe_kit.get()
        return {"kit": kit.get("id", ""), "kit_fonts": len(kit.get("faces") or []),
                "pc_fonts": len(adobefonts.pc_fonts()), "pc_possible": bool(adobefonts.entitlements_paths())}

    def set_adobe_kit(self, text=None, refresh=False):
        self.adobe_kit.refresh() if refresh else self.adobe_kit.set(text or "")
        self._fonts_cache = (None, 0, [])
        self.changed()
        return self.adobe_info()

    def _has_ffmpeg(self):
        if time.monotonic() - self._ffmpeg_cache[0] > 30:
            self._ffmpeg_cache = (time.monotonic(), bool(ffmpeg_path()))
        return self._ffmpeg_cache[1]

    def state_parts(self):
        """The state as {key: JSON text}, made once per change however many
        pages follow it (the outputs, the monitors, the control panel); the
        data's "now" is left out (state_json puts it back)."""
        with self._parts_lock:
            version = self.version
            p = self._parts
            if not p or p[0] != version or time.monotonic() - p[1] > 1:
                state = self.state()
                data = dict(state["data"])
                data.pop("now", None)
                state["data"] = data
                p = self._parts = (version, time.monotonic(), {k: self._json(k, v) for k, v in state.items()})
            return p[2]

    # (parts whose object is never changed in place: a new one when they change)
    KEPT_PARTS = ("project", "global", "tournaments", "fonts")

    def _json(self, key, value):
        """JSON text of one part of the state: the same object as last time
        (the project, Global, the fonts... until they change) gives the text
        made then. The project alone is hundreds of KB, and was written out
        again for every HUD update."""
        memo = self._json_memo.get(key)
        if memo and memo[0] is value:
            return memo[1]
        text = json.dumps(value)
        if key in self.KEPT_PARTS:
            self._json_memo[key] = (value, text)
        return text

    def state_json(self, parts=None, keys=None):
        """The state (or just `keys` of it) as JSON text."""
        parts = parts or self.state_parts()
        out = []
        for k in (parts if keys is None else keys):
            v = parts[k]
            if k == "data":
                v = v[:-1] + ',"now":%r}' % time.time()
            out.append(json.dumps(k) + ":" + v)
        return "{" + ",".join(out) + "}"

    def stop(self):
        self.sources.stop()
        self.beacon.stop()
        if self.server:
            self.server.stop()
        self.ws.close()

    # --- global configuration, and the game HUDs ----------------------------

    def set_global(self, changes):
        with self.ws.lock:
            old = self.global_config()
            g = json.loads(json.dumps(old))
            for k, v in (changes or {}).items():
                if k == "pictures" and isinstance(v, dict) and not ({"left", "right"} & set(v)):
                    for page, sides in v.items():   # ({"team": {"left": "champion"}}: just that one)
                        if isinstance(sides, dict):
                            g[k].setdefault(page, {}).update(sides)
                elif k == "team_colours" and isinstance(v, dict):
                    for cid, sides in v.items():   # ({"<graphic id>": {"left": "secondary"}}: just that one)
                        if isinstance(sides, dict):
                            g[k].setdefault(cid, {}).update(sides)
                elif k in ("left", "right", "bgloop", "caster", "pictures", "text", "h2h", "desk") and isinstance(v, dict):
                    g[k].update(v)
                else:
                    g[k] = v
            g = globalcfg.sponsors_changed(old, globalcfg.clean(g))
            # (the open tournament keeps its own copy of its brackets, standings...)
            t = self._tournaments()
            self.ws.set_global(g, t if tournaments.sync(t, g) else None)
            return g

    def set_run_of_show(self, rows):
        """Tonight's run of show, from SCC Broadcast Engine (sccbe/app.py pushes
        it every few seconds): the "Run of show" table the Footer reads."""
        if not isinstance(rows, list):
            raise ValueError("rows must be a list")
        table = [["Field", "Value"]] + [[str(r[0])[:80], "" if r[1] is None else str(r[1])[:300]]
                                        for r in rows[:200] if isinstance(r, (list, tuple)) and len(r) >= 2]
        changed = table != self.run_of_show[1]
        self.run_of_show = (time.time(), table)
        if changed:
            self.feeds_rev += 1
            self.changed()

    def import_results(self, filename, blob, replace=False):
        """Past results from a spreadsheet (CSV, Excel...) into the open tournament's."""
        rows, _ = data_mod.parse(filename or "results.csv", blob)
        found = results.from_rows(rows)
        if not found:
            raise ValueError("No matches found in that file: it needs a row for each match, with both teams "
                             "(and their scores), like Date, Label, Team 1, Score 1, Score 2, Team 2")
        with self.ws.lock:
            old = [] if replace else self.global_config()["results"]
            self.set_global({"results": results.merge(old, found)})
        return {"added": len(found), "global": self.global_config()}

    # --- the saved tournaments (see tournaments.py) ---------------------------

    def _tournaments(self):
        return tournaments.clean(copy.deepcopy(self.ws.snapshot().get("tournaments")), self.global_config())

    def _ensure_tournaments(self):
        """A workspace from before tournaments: its brackets and standings become its first one."""
        with self.ws.lock:
            if not isinstance(self.ws.snapshot().get("tournaments"), dict):
                t = self._tournaments()
                self.ws.set_global(self.global_config(), t)
                log(f"Saved this workspace's brackets and standings as the tournament {t['list'][0]['name']}")

    def tournaments_info(self):
        return tournaments.summary(self._tournaments())

    def open_tournament(self, tid, t=None):
        """Puts a saved tournament's brackets, standings, schedule, logo and
        event into Global (the graphics show it); the one open before keeps its own."""
        with self.ws.lock:
            t = t or self._tournaments()
            x = tournaments.find(t, tid)
            if not x:
                raise KeyError("No such tournament")
            g = self.global_config()
            tournaments.sync(t, g)
            t["active"] = tid
            g.update(copy.deepcopy(x["data"]))
            self.ws.set_global(globalcfg.clean(g), t)
        log(f"Opened the tournament {x['name']}")
        return self.tournaments_info()

    def new_tournament(self, name, copy_current=False):
        """A new tournament (blank, or a copy of the open one's brackets,
        standings and logo), opened."""
        with self.ws.lock:
            t = self._tournaments()
            tournaments.sync(t, self.global_config())
            data = copy.deepcopy(tournaments.active(t)["data"]) if copy_current else tournaments.blank_data()
            data["event"] = (name or "").strip()[:80] or "New tournament"
            x = tournaments.add(t, name, data)
            return self.open_tournament(x["id"], t)

    def rename_tournament(self, tid, name):
        name = (name or "").strip()[:80]
        if not name:
            raise ValueError("Give the tournament a name")
        with self.ws.lock:
            t = self._tournaments()
            x = tournaments.find(t, tid)
            if not x:
                raise KeyError("No such tournament")
            linked = x["data"]["event"] == x["name"]   # (the event was its name: it follows)
            x["name"] = name
            if linked:
                x["data"]["event"] = name
            if tid == t["active"]:
                g = self.global_config()
                if linked:
                    g["event"] = name
                self.ws.set_global(g, t)
            else:
                self.ws.set_global(self.global_config(), t)
        return self.tournaments_info()

    def delete_tournament(self, tid):
        with self.ws.lock:
            t = self._tournaments()
            if not tournaments.find(t, tid):
                raise KeyError("No such tournament")
            if len(t["list"]) == 1:
                raise ValueError("This is the only tournament: make another one before deleting it")
            if tid == t["active"]:
                nxt = max((x for x in t["list"] if x["id"] != tid), key=lambda x: x["updated"])
                self.open_tournament(nxt["id"], t)
                t = self._tournaments()
            t["list"] = [x for x in t["list"] if x["id"] != tid]
            self.ws.set_global(self.global_config(), t)
        return self.tournaments_info()

    def tournament_logo(self, tid, filename, blob, wide=False):
        """A saved tournament's 1:1 logo, or its wide one (the open one's are
        Global's tournament logos)."""
        key = "tournament_logo_wide" if wide else "tournament_logo"
        with self.ws.lock:
            t = self._tournaments()
            if not tournaments.find(t, tid):
                raise KeyError("No such tournament")
            if tid == t["active"]:
                self.save_global_logo("tournament_wide" if wide else "tournament", filename, blob)
                return self.tournaments_info()
        ext = os.path.splitext(filename or "")[1].lower()
        if ext not in (".png", ".jpg", ".jpeg", ".webp", ".svg", ".gif"):
            raise ValueError("The logo must be a PNG, JPG, WEBP, SVG or GIF")
        base = re.sub(r"[^\w\- ]+", "_", os.path.splitext(os.path.basename(filename))[0]) or "tournament"
        rel, path = self.ws.unique_asset(base + ext, "logos")
        with open(path, "wb") as f:
            f.write(blob)
        self.assets_rev += 1
        with self.ws.lock:
            t = self._tournaments()
            x = tournaments.find(t, tid)
            if x:
                x["data"][key] = rel
                x["updated"] = time.time()
                self.ws.set_global(self.global_config(), t)
        return self.tournaments_info()

    def timer(self, action, secs=None, down=None):
        """Starts, stops, resets or sets the timer ({{timer}}); secs can be "m:ss"."""
        if secs is not None and secs != "":
            secs = globalcfg.parse_secs(secs)
        else:
            secs = None
        t = globalcfg.timer_action(self.global_config()["timer"], action, secs, down)
        return self.set_global({"timer": t})

    def save_global_logo(self, side, filename, blob):
        """A picture for Global: a team's logo ("left", "right"), the tournament's
        1:1 logo ("tournament") or wide logo ("tournament_wide"), the game's logo ("game"), one more sponsor ("sponsor") or the background loop
        ("bgloop", a video)."""
        if side not in ("left", "right", "tournament", "tournament_wide", "game", "sponsor", "bgloop"):
            raise ValueError("left, right, tournament, tournament_wide, game, sponsor or bgloop")
        ext = os.path.splitext(filename or "")[1].lower()
        if side == "bgloop":
            if ext not in (".mp4", ".webm", ".mov", ".m4v", ".avi", ".mkv", ".mxf"):
                raise ValueError("The loop must be an MP4, WEBM or MOV video")
        elif ext not in (".png", ".jpg", ".jpeg", ".webp", ".svg", ".gif"):
            raise ValueError("The logo must be a PNG, JPG, WEBP, SVG or GIF")
        base = re.sub(r"[^\w\- ]+", "_", os.path.splitext(os.path.basename(filename))[0]) or side
        rel, path = self.ws.unique_asset(base + ext, {"sponsor": "sponsors", "bgloop": "loops"}.get(side, "logos"))
        with open(path, "wb") as f:
            f.write(blob)
        if side == "bgloop" and not media.playable(path):
            # QuickTime from After Effects (ProRes, Animation...) and the like: made
            # web-ready in the background, and used as the loop once it is.
            info = media.probe(path)
            dest_base = os.path.splitext(path)[0]
            src_rel = rel

            def run(progress):
                try:
                    out = media.convert(path, dest_base, alpha=info["alpha"], progress=progress)
                finally:
                    os.remove(path)
                new_rel = src_rel[:-len(ext)] + os.path.splitext(out)[1]
                self.ws.touch_assets()
                self.assets_rev += 1
                if (self.global_config()["bgloop"].get("src") or "") in ("", src_rel):
                    self.set_global({"bgloop": {"src": new_rel, "on": True}})
                log(f"Background loop converted: {new_rel}")
                return {"assets": [new_rel]}
            self.set_global({"bgloop": {"src": rel, "on": True}})
            g = self.global_config()
            g["job"] = self.jobs.start(f"Converting {filename}", run)
            return g
        self.assets_rev += 1
        if side == "tournament":
            return self.set_global({"tournament_logo": rel})
        if side == "tournament_wide":
            return self.set_global({"tournament_logo_wide": rel})
        if side == "game":
            return self.set_global({"game_logo": rel})
        if side == "sponsor":
            g = self.global_config()
            secs = g["sponsors"][-1]["secs"] if g["sponsors"] else 10
            return self.set_global({"sponsors": g["sponsors"] + [{"logo": rel, "secs": secs}]})
        if side == "bgloop":
            return self.set_global({"bgloop": {"src": rel, "on": True}})
        return self.set_global({side: {"logo": rel}})

    def save_teams(self, teams):
        out = self.teams.save(teams)
        self.changed()
        return out

    def import_teams(self, text):
        n = self.teams.import_csv(text)
        self.assets_rev += 1
        self.changed()
        return n

    def roster_links(self, game=None, fields=None):
        """For a HUD's "Save IGN to player": each side's team (from Global), its
        roster, and the game's players, each with the roster player it's linked
        to by in-game ID (or None). The players are the HUD's own fields when it
        sends them, else the last stats the engine got."""
        g = self.global_config()
        st = read_stats(game, fields) if fields else self.stats.data
        out = {}
        for side in ("left", "right"):
            team = self.teams.find(g[side]["name"], g[side]["game"])
            members = (team or {}).get("players") or []
            keys = [ign_key(m["ign"]) for m in members]
            players = []
            for p in ((st or {}).get(side) or {}).get("players") or []:
                if p["name"]:
                    k = ign_key(p["name"])
                    players.append({"ign": p["name"], "linked": keys.index(k) if k in keys else None})
            out[side] = {"team": (team or {}).get("name") or g[side]["name"], "found": bool(team),
                         "members": [{"index": i, "name": m["name"], "ign": m["ign"]} for i, m in enumerate(members)],
                         "players": players}
        return {"sides": out}

    def link_player(self, side, index, ign):
        """Saves a game's in-game name to a roster player of a side's team."""
        g = self.global_config()
        if side not in ("left", "right"):
            raise ValueError("Unknown side")
        team = self.teams.link(g[side]["name"], g[side]["game"], int(index), ign)
        self.changed()
        return team

    def _trim_photos(self):
        """Headshots kept before they were trimmed on upload: trimmed now."""
        n = self.teams.trim_photos()
        if n:
            log(f"Trimmed the empty space around {n} headshot(s), so they line up on the player graphics")
            self.assets_rev += 1
            self.changed()

    def save_team_photo(self, name, filename, blob):
        photo = self.teams.save_photo(name, filename, blob)
        self.assets_rev += 1
        return photo

    def save_team_logo(self, name, filename, blob, game=""):
        logo = self.teams.save_logo(name, filename, blob, game)
        self.assets_rev += 1
        self.changed()
        return logo

    def check_paired(self, wanted):
        """A HUD says which engine it's paired with (its ID): turn it away if
        that isn't this one (another engine has its old address now...)."""
        if wanted and str(wanted) != self.id:
            raise Paired(f"This is a different GFX Engine ({self.name()}), not the one this HUD is paired with",
                         "wrong_engine")

    def ingest(self, body, client):
        """A game HUD's data: its fields (a table named after the HUD) and the
        series score (into Global)."""
        name = re.sub(r"[!{}#|]", "", str(body.get("source") or "Game")).strip()[:40] or "Game"
        fields = body.get("fields") or {}
        if not isinstance(fields, dict):
            raise ValueError("fields must be an object")
        rows = [["Field", "Value"]] + [[str(k)[:80], "" if v is None else str(v)[:500]] for k, v in fields.items()]
        old = self.feeds.get(name)
        hud_id = str(body.get("hud_id") or "")[:40]
        run = str(body.get("run") or "")[:40]   # (this copy of the HUD, while it runs)
        if old and run and old.get("run") and old.get("hud_id") == hud_id and old["run"] != run:
            # Two copies of the same HUD (the same settings, so the same ID: a
            # second SCC Broadcast Engine opened, or one left running): each
            # sending its own series score, Global's flipped between the two
            # several times a second. The first keeps the engine; a HUD that was
            # restarted takes over once the old copy has gone quiet.
            other = time.time() - old["at"] < FEED_QUIET
        elif old:
            other = time.time() - old["at"] < FEED_HOLD and (
                (old.get("hud_id") != hud_id) if (hud_id and old.get("hud_id")) else (old["from"] != client))
        else:
            other = False
        if other:
            # Another copy of this HUD is sending here: the first one keeps the engine.
            if time.time() - self._turned_away.get((name, client), 0) > 60:
                self._turned_away[(name, client)] = time.time()
                log(f"Turned away a second {name} from {client}: the one on {old['from']} is connected", "warn")
            twin = run and old.get("run") and old.get("hud_id") == hud_id
            raise Paired(f"This GFX Engine ({self.name()}) already has a {name} connected, from {old['from']}"
                         + (" (another copy of this same HUD: is SCC Broadcast Engine open twice on that PC? "
                            "Close the extra one)." if twin else ". Disconnect that one first."), "taken")
        try:
            protocol = int(body.get("protocol") or 0)
        except (TypeError, ValueError):
            protocol = 0
        if protocol != LINK_PROTOCOL and (old or {}).get("protocol") != protocol:
            log(f"{name} on {client} runs {'an older' if protocol < LINK_PROTOCOL else 'a newer'} version than this "
                f"engine (link version {protocol}, here {LINK_PROTOCOL}): update SCC Broadcast Engine on both PCs", "warn")
        was_live = self.stats.live()
        self.feeds[name] = {"rows": rows, "from": client, "game": str(body.get("game") or ""), "at": time.time(),
                            "hud": self._hud_pages(name, body.get("hud"), client), "hud_id": hud_id,
                            "look_rev": fields.get("look_rev"), "protocol": protocol, "run": run}
        # (VALORANT's map bans: the "VALORANT map bans" table, its map art at the HUD)
        bans = mapbans.clean(body.get("map_bans"))
        if bans:
            hud = body.get("hud") if isinstance(body.get("hud"), dict) else {}
            host = "localhost" if _is_local(client) else client
            base = f"http://{host}:{int(hud['port'])}" if str(hud.get("port") or "").isdigit() else ""
            self.feeds[name]["map_bans"] = {"map_bans": bans, "base": base}
            if bans != ((old or {}).get("map_bans") or {}).get("map_bans") or base != ((old or {}).get("map_bans") or {}).get("base"):
                self.feeds_rev += 1
        if self.feeds[name]["hud"] != (old or {}).get("hud"):
            self.feeds_rev += 1
            self._add_hud_graphics(name, self.feeds[name]["hud"])
        if not old or old["rows"] != rows:
            self.feeds_rev += 1
            if not old:
                log(f"{name} connected from {client}")
        if self.stats.update(name, str(body.get("game") or ""), fields) or was_live != self.stats.live():
            self.feeds_rev += 1
        # (CoD: Hardpoint / Hijack's score over time, for the Game flow graphic)
        if "gameflow" in body and self.gameflow.update(body.get("gameflow")):
            self.feeds_rev += 1
        # The series score into Global: only a score the HUD changed while
        # connected (a map won there) - so connecting a HUD, or restarting
        # this engine, never puts an old score back over the one set here. Never
        # the HUD's team names, short names or colours: Global is where the teams
        # are set, and HUDs follow it (an old match's teams left in a HUD kept
        # replacing them).
        series = body.get("series") or {}
        prev = (old or {}).get("series") or {}
        self.feeds[name]["series"] = series
        if series:
            g = self.global_config()
            changes = {}
            for side in ("left", "right"):
                team, before = series.get(side) or {}, prev.get(side) or {}
                if not isinstance(team, dict) or team.get("score") in (None, ""):
                    continue
                try:
                    value = int(team["score"])
                except (TypeError, ValueError):
                    continue
                moved = "score" in before and before.get("score") != team["score"]
                if moved and value != g[side]["score"]:
                    changes.setdefault(side, {})["score"] = value
            bo = series.get("best_of")
            if bo and int(bo) != g["best_of"] and "best_of" in prev and prev.get("best_of") != bo:
                changes["best_of"] = int(bo)
            if changes:
                self.set_global(changes)
        self.changed()

    # --- a game HUD's own graphics (VALORANT's agent select...) -------------------

    def _hud_pages(self, name, hud, client):
        """What a HUD says it can show ({"port", "network", "graphics": [{"id",
        "name", "path", "kind"}]}) -> its pages' addresses, as outputs reach them:
        a HUD on this PC at localhost, one on another PC at its address."""
        if not isinstance(hud, dict) or not hud.get("port"):
            return None
        host = "localhost" if _is_local(client) else client
        pages = []
        for g in hud.get("graphics") or []:
            if isinstance(g, dict) and g.get("id") and g.get("path"):
                pages.append({"id": re.sub(r"[^\w-]", "", str(g["id"]))[:30], "name": str(g.get("name") or g["id"])[:40],
                              "kind": g.get("kind") if g.get("kind") in ("board", "lower third", "overlay") else "overlay",
                              "url": f"http://{host}:{int(hud['port'])}/{str(g['path']).lstrip('/')}",
                              "backdrop": bool(g.get("backdrop"))})
        return {"pages": pages, "remote": not _is_local(client), "network": bool(hud.get("network"))}

    def _add_hud_graphics(self, name, hud):
        """Adds a graphic for each of a HUD's pages the first time the HUD
        offers it (deleting one keeps it gone)."""
        if not hud:
            return
        with self.ws.lock:
            added = self.ws.data.setdefault("hud_graphics", [])
            for p in hud["pages"]:
                key = f"{name}/{p['id']}"
                if key in added:
                    # (one added before the HUD asked for the boards' backdrop: given it now)
                    comp = next((c for c in self.ws.data["compositions"] if c.get("hud") == key), None)
                    if comp and p.get("backdrop") and not any(l.get("name") == "Background loop" for l in comp["layers"]):
                        comp["layers"][0:0] = self._board_backdrop()
                        self.ws.changed()
                    continue
                added.append(key)
                comp = blank_comp(f"{p['name']} ({name})")
                comp.update(kind=p["kind"], hud=key)
                comp["layers"] = (self._board_backdrop() if p.get("backdrop") else []) + [
                    blank_layer("web", name=p["name"], x=0, y=0, w=1920, h=1080, src=f"{{{{HUDs!{name} {p['name']}}}}}")]
                self.ws.add_comp(comp)
                log(f"Added the {name}'s {p['name']} to the graphics")

    def _board_backdrop(self):
        """The boards' backdrop and background loop (as on Team stats), for a
        HUD's full-screen page that goes over them (VALORANT's map bans)."""
        out = []
        for cname in ("Team stats", "Player stats", "Schedule"):
            comp = next((c for c in self.ws.data["compositions"] if c["name"] == cname), None)
            layers = {l.get("name"): l for l in (comp or {}).get("layers") or []}
            if "Background loop" in layers:
                out = [layers[n] for n in ("Layer 1", "Background loop") if n in layers]
                break
        out = [dict(copy.deepcopy(l), id=new_id("l")) for l in out]
        if not any(l["name"] == "Background loop" for l in out):
            out.append(blank_layer("video", name="Background loop", x=0, y=0, w=1920, h=1080, blend="screen", fit="cover",
                                   audio=False, src="{{Global!BG loop}}", tint="{{Global!BG loop colour}}",
                                   brightness="{{Global!BG loop brightness}}", speed="{{Global!BG loop speed}}"))
        return out

    # --- a graphic added to a game HUD ("Add to a HUD") ----------------------
    # The graphic, its files and fonts, as the HTML export, kept for the game:
    # that game's HUD, connected here, sees the new version and plays it as its
    # own overlay with its own live data (see the Rocket League HUD's look.py).

    def _looks_dir(self):
        return os.path.join(self.ws.folder, "hud_looks")

    def hud_look(self, game):
        """What's kept for that game's HUD: {"game", "name", "comp", "at", "rev", "size"} or None."""
        if game not in HUD_LOOK_GAMES:
            return None
        try:
            with open(os.path.join(self._looks_dir(), game + ".json"), encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError):
            return None

    def hud_look_file(self, game):
        meta = self.hud_look(game)
        path = os.path.join(self._looks_dir(), game + ".zip")
        if not meta or not os.path.isfile(path):
            raise KeyError("Nothing has been added to that HUD yet")
        with open(path, "rb") as f:
            return f.read()

    def paste_layers(self, from_wid, layers):
        """Composer's paste: layers copied in another workspace bring their files
        here. Returns {"layers", "assets": [files added]}."""
        if not isinstance(layers, list):
            raise ValueError("Nothing to paste")
        folder = self.workspaces.path(from_wid) if from_wid and from_wid != self.workspace_id else None
        if not folder:
            return {"layers": layers, "assets": []}
        layers, added = share.bring_layers(folder, self.ws, self.assets, layers)
        if added:
            self.assets_rev += 1
            self.changed()
        return {"layers": layers, "assets": added}

    def add_to_hud(self, comp_id, game):
        """Makes the graphic that game's HUD's overlay."""
        if game not in HUD_LOOK_GAMES:
            raise ValueError(f"The {GAMES.get(game, game)} HUD can't take a graphic yet")
        comp = next((c for c in self.ws.get()["compositions"] if c["id"] == comp_id), None)
        if not comp:
            raise KeyError("No such graphic")
        tables = self.data_snapshot()["tables"]
        # (only the data the graphic reads: the whole of Teams would bring every team's logo)
        used = {m.strip().lower() for m in re.findall(r"\{\{\s*([^!{}|]+)!", json.dumps(comp))}
        if re.search(r"\{\{\s*sponsors", json.dumps(comp), re.I):
            used.add("sponsors")
        keep = {k: v for k, v in tables.items() if k.lower() in used or k in ("Global", "Sponsors")}
        blob = export.build(self.ws, self.assets, [comp_id], {}, keep)
        os.makedirs(self._looks_dir(), exist_ok=True)
        old = self.hud_look(game) or {}
        meta = {"game": game, "hud": HUD_LOOK_GAMES[game], "name": comp["name"], "comp": comp_id,
                "at": time.time(), "rev": int(old.get("rev") or 0) + 1, "size": len(blob)}
        tmp = os.path.join(self._looks_dir(), game + ".zip.tmp")
        with open(tmp, "wb") as f:
            f.write(blob)
        os.replace(tmp, os.path.join(self._looks_dir(), game + ".zip"))
        with open(os.path.join(self._looks_dir(), game + ".json"), "w", encoding="utf-8") as f:
            json.dump(meta, f)
        log(f'Added "{comp["name"]}" to the {HUD_LOOK_GAMES[game]} ({len(blob) // 1024} KB): it picks it up in a few seconds')
        self.changed()
        return meta

    def hud_looks(self):
        """For Composer: each game a HUD can take a graphic for, what it has, and whether that HUD is connected."""
        out = []
        for game, hud in HUD_LOOK_GAMES.items():
            feed = self.feeds.get(hud)
            out.append({"game": game, "name": GAMES[game], "hud": hud, "look": self.hud_look(game),
                        "connected": bool(feed and time.time() - feed["at"] < 15),
                        "from": feed["from"] if feed else "", "took": (feed or {}).get("look_rev")})
        return out

    def hud_rows(self):
        """The "HUDs" data table: each connected HUD's pages' addresses."""
        out = [["Field", "Value"]]
        for name, f in self.feeds.items():
            for p in (f.get("hud") or {}).get("pages") or []:
                out.append([f"{name} {p['name']}", p["url"]])
        return out

    # --- workspaces ------------------------------------------------------

    def workspaces_info(self):
        return {"workspaces": self.workspaces.list(), "current": self.workspace_id,
                "deleted": self.workspaces.deleted()}

    def create_workspace(self, name, template="scc", open_it=True):
        wid = self.workspaces.create(name, template)
        if open_it:
            self.open(wid)
        return wid

    def rename_workspace(self, wid, name):
        if wid == self.workspace_id:
            self.ws.rename(name)
        else:
            self.workspaces.rename(wid, name)
        self.changed()

    def set_workspace_picture(self, wid, filename, blob):
        pic = self.workspaces.set_picture(wid, filename, blob)
        if wid == self.workspace_id:
            self.ws.set_picture(pic)
        else:
            self.workspaces.set_field(wid, "picture", pic)
        self.changed()
        return pic

    def delete_workspace(self, wid):
        if wid == self.workspace_id:
            raise ValueError("Open another workspace before deleting this one")
        self.workspaces.delete(wid)
        self.changed()

    def restore_workspace(self, key):
        wid = self.workspaces.restore(key)
        self.changed()
        return wid

    def export_workspace(self, wid):
        """A .sccws of the workspace (the open one as it is now). Returns (temp file path, name):
        the caller removes the file."""
        if wid == self.workspace_id:
            folder, project = self.ws.folder, self.ws.get()
        else:
            folder = self.workspaces.path(wid)
            if not folder:
                raise KeyError("No such workspace")
            project = self.workspaces._read(folder)
        fd, out = tempfile.mkstemp(suffix=wsshare.EXT)
        os.close(fd)
        try:
            # (the fonts are found from the open workspace's Assets: they're shared)
            wsshare.build(folder, project, self.library_dir, self.teams.list(), self.assets.fonts(), out)
        except BaseException:
            os.remove(out)
            raise
        log(f"Exported the workspace {project.get('name') or wid}")
        return out, project.get("name") or wid

    def import_workspace(self, name, rfile, length):
        """Brings in a .sccws as a NEW workspace. Never opens it, never changes one that's here."""
        tmp_dir = os.path.join(self.workspaces.root, ".uploads")
        os.makedirs(tmp_dir, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=tmp_dir, suffix=wsshare.EXT)
        try:
            with os.fdopen(fd, "wb") as f:
                left = length
                while left > 0:
                    chunk = rfile.read(min(1 << 20, left))
                    if not chunk:
                        break
                    f.write(chunk)
                    left -= len(chunk)
            if left > 0:
                raise ValueError("The upload was cut short")
            if not wsshare.is_package(tmp):
                raise ValueError("That isn't a workspace file (.sccws): export one from Home on the other PC")
            result = wsshare.import_package(tmp, self.workspaces, self.library_dir, self.teams)
        finally:
            try:
                os.remove(tmp)
            except OSError:
                pass
        self.assets_rev += 1
        self.changed()
        return result

    def send_workspace(self, wid, url, key=""):
        path, name = self.export_workspace(wid)
        try:
            got = wsshare.send(path, url, name, key)
        finally:
            os.remove(path)
        log(f"Sent the workspace {name} to {url}")
        return got

    def pack(self):
        """The SCC graphics that come with the engine, and which this workspace has."""
        have = {c["name"] for c in self.ws.get()["compositions"]}
        return [{"id": c["id"], "name": c["name"], "have": c["name"] in have,
                 "w": c.get("width", 1920), "h": c.get("height", 1080)}
                for c in self.workspaces.starter_project().get("compositions", [])]

    def import_pack(self, ids=None):
        """Copies graphics from the SCC pack (all this workspace doesn't have, or ids) with their files."""
        starter = self.workspaces.starter
        project = self.workspaces.starter_project()
        have = {c["name"] for c in self.ws.get()["compositions"]}
        comps = [c for c in project.get("compositions", [])
                 if (c["id"] in ids if ids else c["name"] not in have)]
        for comp in comps:
            used = set()
            export._walk_assets(comp, used)
            for rel in used:
                src = os.path.join(starter, rel)
                dest = self.ws.asset_path(rel)
                if dest and os.path.isfile(src) and not os.path.exists(dest):
                    os.makedirs(os.path.dirname(dest), exist_ok=True)
                    shutil.copy2(src, dest)
            comp = json.loads(json.dumps(comp))
            comp["id"] = new_id("c")
            self.ws.add_comp(comp)
        if comps:
            self.assets_rev += 1
            log(f"Added {len(comps)} graphic(s) from the SCC pack")
        self.changed()
        return [c["name"] for c in comps]

    # --- changes that touch several parts ----------------------------------

    def save_match(self):
        """ "Save stats and export data": the match as it is now, kept on this PC."""
        g = self.global_config()
        feeds = {name: {"game": f.get("game", ""), "rows": f.get("rows") or []} for name, f in list(self.feeds.items())}
        if not self.stats.data and not feeds and not (g["left"]["name"] or g["right"]["name"]):
            raise ValueError("Nothing to save yet: set the teams on Global, or connect a game HUD for its stats")
        rec = self.matches.save(g, copy.deepcopy(self.stats.data), feeds, self.ws.get().get("name", ""),
                                tournaments.active_name(self.ws.snapshot().get("tournaments")))
        log(f"Saved the match stats: {rec['left']['name']} vs {rec['right']['name']} (map {rec['map']})")
        self.feeds_rev += 1
        self.changed()
        return matchstats.summary(rec)

    def delete_match(self, rid):
        self.matches.delete(rid)
        self.feeds_rev += 1
        self.changed()

    def clear_stats(self):
        self.stats.clear()
        self.feeds_rev += 1
        self.changed()

    def delete_comp(self, cid):
        self.ws.delete_comp(cid)
        self.live.forget(cid)

    def set_sources(self, sources):
        clean, names = [], set()
        for s in sources:
            s = {k: v for k, v in s.items() if k in ("id", "name", "type", "url", "path", "sheet", "refresh")}
            s.setdefault("id", new_id("s"))
            s["name"] = re.sub(r"[!{}#|]", "", str(s.get("name") or "Data")).strip() or "Data"
            base, n = s["name"], 2
            while s["name"].lower() in names:
                s["name"], n = f"{base} {n}", n + 1
            names.add(s["name"].lower())
            if s.get("type") not in ("gsheet", "file", "url"):
                raise ValueError("A data source is a Google Sheet, a file or a web address")
            s["refresh"] = max(1, min(3600, float(s.get("refresh") or 5)))
            clean.append(s)
        gone = {s["id"] for s in self.ws.get()["sources"]} - {s["id"] for s in clean}
        self.ws.set_sources(clean)
        for sid in gone:
            self.sources.forget(sid)
        threading.Thread(target=self.sources.refresh, daemon=True).start()

    def add_sources(self, new):
        if new:
            self.set_sources(self.ws.get()["sources"] + new)

    def upload(self, name, rfile, length, fps=None, graphic=False, comp=None):
        name = os.path.basename(name.replace("\\", "/"))
        if not name:
            raise ValueError("No file name")
        tmp_dir = os.path.join(self.ws.folder, ".uploads")
        os.makedirs(tmp_dir, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=tmp_dir, suffix=os.path.splitext(name)[1])
        with os.fdopen(fd, "wb") as f:
            left = length
            while left > 0:
                chunk = rfile.read(min(1 << 20, left))
                if not chunk:
                    break
                f.write(chunk)
                left -= len(chunk)
        if left > 0:
            os.remove(tmp)
            raise ValueError("The upload was cut short")
        result = self.assets.add(name, tmp, fps=fps, graphic=graphic, comp=comp)
        self.add_sources(result.get("sources"))
        self.assets_rev += 1
        self.changed()
        log(f"Added {name}")
        return result

    def loop_path(self, src):
        """The file of a background loop ("assets/...", "library/..." or one in web/)."""
        src = (src or "").split("?")[0]
        if not src or re.match(r"^[a-z]+:", src):
            return None
        path = self.assets.path_of(src) if src.startswith(("assets/", "library/")) else safe_join(WEB_DIR, src)
        return path if path and os.path.isfile(path) else None

    def coloured_loop(self, src, colour, brightness):
        """{"url"} of src in that colour, once it's made (see media.LoopBaker)."""
        try:
            brightness = float(brightness)
        except (TypeError, ValueError):
            brightness = 1.6
        got = self.loops.get(self.loop_path(src), colour or "", brightness)
        return {"url": "loops-coloured/" + got["file"]} if "file" in got else got

    def _colour_global_loop(self, rows):
        """Starts making Global's background loop in its colour when that changes,
        so it's ready before a board with it goes on air."""
        d = dict(r[:2] for r in rows[1:] if len(r) >= 2)
        want = (d.get("BG loop") or "", d.get("BG loop colour") or "", d.get("BG loop brightness") or "1.6")
        if want == self._loop_wanted or not want[0]:
            return
        self._loop_wanted = want
        threading.Thread(target=self.coloured_loop, args=want, daemon=True).start()

    def stinger_cut(self, src):
        path = self.assets.path_of(src)
        if not path or not os.path.isfile(path):
            raise ValueError("No such video")
        return stinger_cut(path)


def open_folder(path):
    if sys.platform == "win32":
        os.startfile(path)
    elif sys.platform == "darwin":
        subprocess.Popen(["open", path])
    else:
        subprocess.Popen(["xdg-open", path])


def parse_range(header, size):
    m = re.match(r"bytes=(\d*)-(\d*)$", header or "")
    if not m or (not m.group(1) and not m.group(2)):
        return None
    if m.group(1):
        start = int(m.group(1))
        end = int(m.group(2)) if m.group(2) else size - 1
    else:
        start, end = max(0, size - int(m.group(2))), size - 1
    if start >= size or start > end:
        return None
    return start, min(end, size - 1)


def make_handler(engine):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *args):
            pass

        def _allowed(self):
            return _is_local(self.client_address[0]) or engine.settings.get()["allow_network"]

        def _key_problem(self):
            s = engine.settings.get()
            given = self.headers.get("X-SCC-Key") or (parse_qs(urlparse(self.path).query).get("key") or [""])[0]
            return key_check(self.client_address[0], self.headers.get("Origin"), self.headers.get("Host"),
                             given, s.get("network_key"), s.get("require_key"))

        def _send(self, body, ctype="application/json", status=200, headers=None):
            if isinstance(body, str):
                body = body.encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Access-Control-Allow-Origin", "*")
            for k, v in (headers or {}).items():
                self.send_header(k, v)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def _json(self, data, status=200):
            self._send(json.dumps(data), status=status)

        def _file(self, path, cache=False):
            size = os.path.getsize(path)
            ctype = mimetypes.guess_type(path)[0] or "application/octet-stream"
            span = parse_range(self.headers.get("Range"), size)
            start, end = span if span else (0, size - 1)
            self.send_response(206 if span else 200)
            self.send_header("Content-Type", ctype)
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Length", str(end - start + 1))
            if span:
                self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
            self.send_header("Cache-Control", "max-age=3600" if cache else "no-cache")
            self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()
            if self.command == "HEAD":
                return
            with open(path, "rb") as f:
                f.seek(start)
                left = end - start + 1
                while left > 0:
                    chunk = f.read(min(1 << 20, left))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    left -= len(chunk)

        def _stream(self):
            """Server-sent events: the whole state whenever it changes (at most 30 a second)."""
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Connection", "close")
            self.end_headers()
            self.close_connection = True
            last, sent, had = None, 0.0, {}
            try:
                self.wfile.write(b"retry: 1000\n\n")
                while True:
                    if last is not None:
                        engine.wait(1.0, last)
                    now = time.monotonic()
                    if engine.version == last:
                        if now - sent > 10:   # keep the connection alive
                            self.wfile.write(b": ping\n\n")
                            self.wfile.flush()
                            sent = now
                        continue
                    if now - sent < 1 / 30:
                        time.sleep(1 / 30 - (now - sent))
                    last, sent = engine.version, time.monotonic()
                    # Only what changed since the last message (a take is a few hundred
                    # bytes, not the whole project): the pages keep the rest.
                    parts = engine.state_parts()
                    keys = [k for k, v in parts.items() if had.get(k) != v]
                    had = dict(parts)
                    self.wfile.write(b"data: " + engine.state_json(parts, keys).encode() + b"\n\n")
                    self.wfile.flush()
            except (ConnectionError, OSError):
                pass

        def do_OPTIONS(self):
            self.send_response(204)
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type, X-Filename, X-SCC-Key")
            self.send_header("Content-Length", "0")
            self.end_headers()

        def do_HEAD(self):
            self.do_GET()

        def _shell(self, path, body=None):
            """Pass /sccbe/... on to SCC Broadcast Engine's own pages on this PC.
            They answer as for a browser on another PC: only Control's run of
            show, workspaces and tournaments, never the app's settings."""
            import urllib.error
            import urllib.request
            base = shell_url()
            if not base:
                return self._json({"error": "Only in SCC Broadcast Engine"}, 404)
            host = (self.headers.get("Host") or "").strip()
            if not _HOST_RE.match(host):
                host = f"127.0.0.1:{engine.settings.get()['http_port']}"
            rest = path[len(SHELL_PREFIX):] or "/"
            query = urlparse(self.path).query
            headers = {"X-SCCBE-Remote": "http://" + host}
            if body is not None:
                headers["Content-Type"] = "application/json"
            req = urllib.request.Request(base + rest + ("?" + query if query else ""), data=body, headers=headers,
                                         method="POST" if body is not None else "GET")
            try:
                with urllib.request.urlopen(req, timeout=20) as r:
                    status, got, blob = r.status, r.headers, r.read()
            except urllib.error.HTTPError as e:
                status, got, blob = e.code, e.headers, e.read()
            except (urllib.error.URLError, OSError) as e:
                return self._json({"error": f"SCC Broadcast Engine's pages aren't answering ({getattr(e, 'reason', e)})"}, 502)
            extra = {}
            if got.get("Content-Disposition"):
                extra["Content-Disposition"] = got["Content-Disposition"]
            return self._send(blob, got.get("Content-Type") or "application/octet-stream", status, extra)

        def do_GET(self):
            if not self._allowed():
                return self._json({"error": "This engine doesn't allow other PCs (Outputs > Network)"}, 403)
            url = urlparse(self.path)
            path, q = url.path, parse_qs(url.query)
            if path == SHELL_PREFIX:
                self.send_response(302)
                self.send_header("Location", SHELL_PREFIX + "/")
                self.send_header("Content-Length", "0")
                return self.end_headers()
            if path.startswith(SHELL_PREFIX + "/"):
                return self._shell(path)
            if path == "/control" and shell_url() and "classic" not in q:
                # In SCC Broadcast Engine: opened in a browser tab (not in the
                # app's window, where it's a frame), Control goes to the app's
                # top bar and run of show around it, as in the app. The #tab
                # and ?key= carry over; ?classic=1 keeps the old panel. (Decided
                # in the page: browsers only say "frame or tab" to https sites.)
                with open(os.path.join(WEB_DIR, "control.html"), encoding="utf-8") as f:
                    page = f.read()
                go = ("<script>if(window.top===window){var k=new URLSearchParams(location.search).get('key');"
                      f"location.replace('{SHELL_PREFIX}/'+(k?'?key='+encodeURIComponent(k):'')"
                      "+(location.hash||'#engine/control'))}</script>")
                return self._send(page.replace("<head>", "<head>" + go, 1), "text/html; charset=utf-8")
            if appearance.handle(self, "GET", path, DATA_DIR):
                return
            if path in PAGES:
                target = PAGES[path]
                if target.startswith("/"):
                    self.send_response(302)
                    self.send_header("Location", target)
                    self.send_header("Content-Length", "0")
                    return self.end_headers()
                path = "/" + target
            if path == "/api/hello":
                return self._json({"app": discover.APP, "name": engine.name(), "version": engine.updater.current,
                                   "port": engine.settings.get()["http_port"], "id": engine.id,
                                   "protocol": LINK_PROTOCOL})
            if path == "/api/state":
                return self._send(engine.state_json())
            if path == "/api/stream":
                return self._stream()
            if path == "/api/perf":
                # SCC Broadcast Engine's Settings > Performance (this process's timings, the output pages')
                if not _is_local(self.client_address[0]):
                    return self._json({"error": "Only on this PC"}, 403)
                return self._json(perf.report("engine"))
            if path == "/api/perf/watch":
                # (an output page: should it measure its frames? Only while Performance is open)
                return self._json({"watch": perf.watched()})
            if path == "/api/companion":
                return self._json(companion.state(engine))
            if path == "/api/assets":
                return self._json({"assets": engine.assets.list(), "rev": engine.assets_rev})
            if path == "/api/transitions":
                # (just the transitions: game HUDs take the "Replay stinger" from here)
                return self._json({"transitions": engine.ws.snapshot().get("transitions") or [], "id": engine.id})
            if path == "/api/log":
                return self._json({"lines": since(int((q.get("after") or ["0"])[0]))})
            if path == "/api/engines":
                return self._json({"engines": engine.beacon.engines()})
            if path == "/api/scan":
                port = engine.settings.get()["http_port"]
                found = discover.scan(port, only=engine.settings.get().get("network_address") or "")
                for e in found:
                    engine.beacon.add(e["ip"], e["port"], e.get("name", e["ip"]), e.get("version", ""))
                return self._json({"engines": engine.beacon.engines()})
            if path == "/api/workspaces":
                return self._json(engine.workspaces_info())
            if path == "/api/tournaments":
                return self._json(engine.tournaments_info())
            if path.startswith("/api/workspace-picture/"):
                full = engine.workspaces.picture(unquote(path.rsplit("/", 1)[1]))
                return self._file(full) if full else self._json({"error": "not found"}, 404)
            if path == "/api/roster/links":
                return self._json(engine.roster_links())
            if path == "/api/global":
                # For game HUDs ("Use Global Information"): logos as addresses on this engine.
                try:
                    engine.check_paired((q.get("engine") or [""])[0])
                except Paired as e:
                    return self._json({"error": str(e), "code": e.code, "id": engine.id}, 409)
                g = engine.hud_global()
                host = self.headers.get("Host") or f"localhost:{engine.settings.get()['http_port']}"
                for side in ("left", "right"):
                    logo = g[side]["logo"]
                    g[side]["logo_url"] = (f"http://{host}/{quote(logo)}" if logo and not re.match(r"https?://", logo)
                                           else logo)
                    for p in g[side]["players"]:
                        p["photo_url"] = (f"http://{host}/{quote(p['photo'])}" if p["photo"] and not re.match(r"https?://", p["photo"])
                                          else p["photo"])
                # (the 1:1 and the wide logo, each the other when only one is set;
                # each HUD shows the one its "Tournament logo" choice says)
                square, wide = globalcfg.tournament_logos(g)
                for key, logo in (("tournament_logo_url", square), ("tournament_logo_wide_url", wide)):
                    g[key] = (f"http://{host}/{quote(logo)}" if logo and not re.match(r"https?://", logo) else logo)
                for sp in g["sponsors"]:
                    # (white in HUDs' sponsor boxes too: the sponsor's own tick and Global's "White logos in footers")
                    sp["white"] = sp.get("white", True) is not False and g.get("footer_white", True) is not False
                    sp["logo_url"] = sp["logo"] if re.match(r"https?://", sp["logo"]) else f"http://{host}/{quote(sp['logo'])}"
                return self._json({"global": g, "workspace": engine.ws.get()["name"], "engine": engine.name(), "id": engine.id})
            if path == "/api/pack":
                return self._json({"graphics": engine.pack()})
            if path.startswith("/api/source/"):
                return self._json(engine.sources.table(path.rsplit("/", 1)[1]))
            if path == "/api/coloured-loop":
                g1 = lambda k, d="": (q.get(k) or [d])[0]   # noqa: E731
                return self._json(engine.coloured_loop(g1("src"), g1("color"), g1("brightness", "1.6")))
            if path.startswith("/loops-coloured/"):
                full = engine.loops.file(path.rsplit("/", 1)[1])
                return self._file(full, cache=True) if full else self._json({"error": "not found"}, 404)
            if path == "/api/stinger-cut":
                return self._json({"cut": engine.stinger_cut((q.get("src") or [""])[0])})
            if path == "/api/hud-look":
                # A game HUD asking what graphic it should play (see add_to_hud).
                game = (q.get("game") or [""])[0]
                if (q.get("file") or [""])[0] == "1":
                    try:
                        return self._send(engine.hud_look_file(game), "application/zip")
                    except KeyError as e:
                        return self._json({"error": e.args[0]}, 404)
                return self._json({"look": engine.hud_look(game), "id": engine.id})
            if path == "/api/matches":
                return self._json({"matches": [matchstats.summary(r) for r in reversed(engine.matches.all())],
                                   "folder": engine.matches.folder})
            if path == "/api/matches/export":
                # One saved match (id=...) or many (ids=a,b / all): matches.csv, players.csv, matches.json in a zip.
                ids = [i for i in ",".join(q.get("ids") or q.get("id") or []).split(",") if i]
                recs = [r for r in engine.matches.all() if not ids or r["id"] in ids]
                if not recs:
                    return self._json({"error": "No saved match stats yet"}, 404)
                name = matchstats.export_name(recs)
                plain = name.encode("ascii", "ignore").decode().strip() or "match stats"
                return self._send(matchstats.export_zip(recs), "application/zip", headers={
                    "Content-Disposition": f"attachment; filename=\"{plain}.zip\"; filename*=UTF-8''{quote(name)}.zip"})
            if path == "/api/hud-looks":
                return self._json({"huds": engine.hud_looks()})
            if path == "/api/export":
                ids = [i for i in (q.get("comps") or [""])[0].split(",") if i]
                bus = (q.get("bus") or ["preview"])[0]
                values = engine.live.get().get(bus, {}).get("values", {})
                blob = export.build(engine.ws, engine.assets, ids, values, engine.data_snapshot()["tables"])
                name = re.sub(r"[^\w\- ]+", "", (q.get("name") or [engine.ws.get()["name"]])[0]).strip() or "graphics"
                return self._send(blob, "application/zip", headers={
                    "Content-Disposition": f"attachment; filename=\"{name}.zip\"; filename*=UTF-8''{quote(name)}.zip"})
            if path == "/api/workspaces/export":
                # A whole workspace as one file, for Home > Import on another PC.
                try:
                    full, name = engine.export_workspace((q.get("id") or [engine.workspace_id])[0])
                except KeyError as e:
                    return self._json({"error": e.args[0]}, 404)
                try:
                    size = os.path.getsize(full)
                    self.send_response(200)
                    self.send_header("Content-Type", "application/octet-stream")
                    self.send_header("Content-Length", str(size))
                    self.send_header("Cache-Control", "no-store")
                    self.send_header("Access-Control-Allow-Origin", "*")
                    self.send_header("Content-Disposition", f"attachment; filename=\"{wsshare.safe_name(name)}{wsshare.EXT}\"")
                    self.end_headers()
                    with open(full, "rb") as f:
                        shutil.copyfileobj(f, self.wfile, 1 << 20)
                finally:
                    os.remove(full)
                return
            if path == "/api/share":
                # Graphics with their files, as one file for another GFX Engine's Import.
                ids = [i for i in (q.get("comps") or [""])[0].split(",") if i]
                try:
                    blob = share.build(engine.ws, engine.assets, ids)
                except KeyError as e:
                    return self._json({"error": e.args[0]}, 404)
                comps = {c["id"]: c["name"] for c in engine.ws.get()["compositions"]}
                name = comps.get(ids[0]) if len(ids) == 1 else engine.ws.get()["name"]
                name = re.sub(r'[^\w\- ()&]+', "", (q.get("name") or [name or ""])[0]).strip() or "graphics"
                plain = name.encode("ascii", "ignore").decode().strip() or "graphics"
                return self._send(blob, "application/zip", headers={
                    "Content-Disposition": f"attachment; filename=\"{plain}{share.EXT}\"; "
                                           f"filename*=UTF-8''{quote(name)}{share.EXT}"})
            if path == "/api/backup":
                engine.ws.save()
                tmp = tempfile.mkdtemp()
                try:
                    zip_path = shutil.make_archive(os.path.join(tmp, "workspace"), "zip", engine.ws.folder)
                    with open(zip_path, "rb") as f:
                        blob = f.read()
                finally:
                    shutil.rmtree(tmp, ignore_errors=True)
                return self._send(blob, "application/zip", headers={
                    "Content-Disposition": f"attachment; filename=\"GFX workspace {time.strftime('%Y-%m-%d')}.zip\""})
            if path.startswith("/sysfonts/"):
                # (a font installed on this PC: only files in its font folders)
                full = engine.system_fonts.file(unquote(path[1:]))
                return self._file(full, cache=True) if full else self._json({"error": "not found"}, 404)
            if path.startswith(("/assets/", "/library/")):
                full = engine.assets.path_of(unquote(path[1:]))
                if not full or not os.path.isfile(full):
                    return self._json({"error": "not found"}, 404)
                return self._file(full)
            full = safe_join(WEB_DIR, unquote(path))
            if not full:
                return self._json({"error": "not found"}, 404)
            return self._file(full, cache="/vendor/" in path or "/fonts/" in path)

        def do_POST(self):
            if not self._allowed():
                return self._json({"error": "This engine doesn't allow other PCs (Outputs > Network)"}, 403)
            if urlparse(self.path).path == "/api/perf/frame":
                # An output page's frame rate (Settings > Performance), from any PC showing it.
                try:
                    n = int(self.headers.get("Content-Length") or 0)
                    if n > 4096:
                        self.close_connection = True   # (the rest isn't read)
                        raise ValueError("Too big")
                    body = json.loads(self.rfile.read(n) or b"{}")
                    return self._json(perf.frame_report("engine", body, self.client_address[0]))
                except (ValueError, TypeError) as e:
                    return self._json({"error": str(e)}, 400)
            problem = self._key_problem()
            if problem:
                self.close_connection = True   # (its body isn't read)
                return self._json({"error": problem, "code": "key_needed"}, 401)
            path = urlparse(self.path).path
            if path.startswith(SHELL_PREFIX + "/"):
                n = int(self.headers.get("Content-Length") or 0)
                if n > 4 << 20:
                    return self._json({"error": "Too big"}, 413)
                return self._shell(path, self.rfile.read(n) if n else b"{}")
            if appearance.handle(self, "POST", path, DATA_DIR):
                return
            q = parse_qs(urlparse(self.path).query)
            local = _is_local(self.client_address[0])
            try:
                length = int(self.headers.get("Content-Length") or 0)
                if path == "/api/upload":
                    name = unquote(self.headers.get("X-Filename") or (q.get("name") or [""])[0])
                    fps = float((q.get("fps") or ["0"])[0]) or None
                    return self._json(engine.upload(name, self.rfile, length, fps, graphic=(q.get("graphic") or [""])[0] == "1",
                                                    comp=(q.get("comp") or [None])[0]))
                if path == "/api/workspaces/import":
                    # (the .sccws file's bytes are the body)
                    name = unquote(self.headers.get("X-Filename") or (q.get("name") or [""])[0])
                    return self._json(engine.import_workspace(name, self.rfile, length))
                if path in ("/api/teams/import", "/api/teams/logo", "/api/teams/photo"):
                    if length > 30 << 20:
                        raise ValueError("That file is too big (30 MB at most)")
                    blob = self.rfile.read(length)
                    if path == "/api/teams/import":
                        n = engine.import_teams(blob.decode("utf-8-sig", "replace"))
                        return self._json({"added": n, "teams": engine.teams.list()})
                    name = unquote(self.headers.get("X-Filename") or (q.get("name") or [""])[0])
                    if path == "/api/teams/photo":
                        return self._json({"photo": engine.save_team_photo((q.get("player") or [""])[0], name, blob)})
                    logo = engine.save_team_logo((q.get("team") or [""])[0], name, blob, (q.get("game") or [""])[0])
                    return self._json({"logo": logo, "teams": engine.teams.list()})
                if path == "/api/results/import":
                    if length > 30 << 20:
                        raise ValueError("That file is too big (30 MB at most)")
                    name = unquote(self.headers.get("X-Filename") or (q.get("name") or [""])[0])
                    return self._json(engine.import_results(name, self.rfile.read(length),
                                                            (q.get("mode") or [""])[0] == "replace"))
                if path == "/api/tournaments/logo":
                    if length > 30 << 20:
                        raise ValueError("That file is too big (30 MB at most)")
                    name = unquote(self.headers.get("X-Filename") or (q.get("name") or [""])[0])
                    return self._json(engine.tournament_logo((q.get("id") or [""])[0], name, self.rfile.read(length),
                                                             (q.get("kind") or [""])[0] == "wide"))
                if path in ("/api/workspaces/picture", "/api/global/logo"):
                    # (the picture's bytes are the body)
                    name = unquote(self.headers.get("X-Filename") or (q.get("name") or [""])[0])
                    video = path == "/api/global/logo" and (q.get("side") or [""])[0] == "bgloop"
                    if length > (400 << 20 if video else 30 << 20):
                        raise ValueError("That file is too big (" + ("400" if video else "30") + " MB at most)")
                    blob = self.rfile.read(length)
                    if path == "/api/global/logo":
                        return self._json({"global": engine.save_global_logo((q.get("side") or [""])[0], name, blob)})
                    return self._json({"picture": engine.set_workspace_picture((q.get("id") or [""])[0], name, blob)})
                body = json.loads(self.rfile.read(length) or b"{}")
                result = {"ok": True}
                ws, live = engine.ws, engine.live
                # --- graphics ---
                if path == "/api/aep/render":
                    # (an After Effects project with several compositions: the one picked)
                    result = engine.assets.render_aep(body.get("file"), body.get("comp") or None, bool(body.get("graphic")))
                elif path == "/api/comp/new":
                    comp = body.get("comp") or blank_comp(body.get("name") or "New graphic")
                    result = {"comp": ws.add_comp(comp, after=body.get("after"))}
                elif path == "/api/comp/save":
                    result = {"comp": ws.put_comp(body["comp"])}
                elif path == "/api/comp/tlogo":
                    # (Control's "Tournament logo" choice: the graphic's tournament logos 1:1 or wide)
                    result = {"comp": ws.set_tournament_logo(body["id"], body.get("kind") == "wide")}
                elif path == "/api/comp/duplicate":
                    result = {"comp": ws.duplicate_comp(body["id"])}
                elif path == "/api/comp/casters":
                    # (the 2 and 3 caster versions of a one-caster name plate)
                    counts = [int(n) for n in body.get("counts") or (2, 3) if 2 <= int(n) <= 6]
                    result = {"comps": ws.caster_versions(body["id"], counts or (2, 3))}
                elif path == "/api/comp/copyanims":
                    # (this graphic's layers animate like another's: a new design of it)
                    # (with "comp": the Composer's copy, given back changed, not saved: it saves it)
                    if body.get("comp"):
                        comp, source = body["comp"], ws.comp(body["from"])
                        if not source:
                            raise KeyError("No such graphic")
                        if not copy_animations(comp, source):
                            raise ValueError(f"{source['name']} has no animated layers to copy")
                        comp["animFrom"] = source["name"]
                        result = {"comp": comp}
                    else:
                        result = {"comp": ws.copy_animations(body["id"], body["from"])}
                elif path == "/api/comp/delete":
                    engine.delete_comp(body["id"])
                elif path == "/api/comp/order":
                    ws.order_comps(body["ids"])
                elif path == "/api/share/send":
                    # (straight to another engine on the network: its Import takes it)
                    ids = [i for i in body.get("comps") or [] if i]
                    blob = share.build(ws, engine.assets, ids)
                    names = {c["id"]: c["name"] for c in ws.get()["compositions"]}
                    name = names.get(ids[0], "graphic") if len(ids) == 1 else ws.get()["name"]
                    got = share.send(blob, str(body.get("url") or ""), name, body.get("key") or "")
                    log(f"Sent {len(got.get('comps') or [])} graphic(s) to {body.get('url')}")
                    result = {"comps": [c.get("name") for c in got.get("comps") or []]}
                elif path == "/api/hud-look":
                    result = {"look": engine.add_to_hud(body.get("comp") or "", body.get("game") or ""),
                              "huds": engine.hud_looks()}
                elif path == "/api/layer/paste":
                    result = engine.paste_layers(str(body.get("workspace") or ""), body.get("layers"))
                elif path == "/api/layer/blank":
                    result = {"layer": blank_layer(body.get("type", "text"))}
                elif path == "/api/project":
                    if "name" in body:
                        ws.rename(body.get("name", ""))
                    if "stinger_anim_delay" in body:
                        ws.set_stinger_delay(body["stinger_anim_delay"])
                # --- workspaces ---
                elif path == "/api/workspaces/create":
                    result = {"id": engine.create_workspace(body.get("name", ""), body.get("template", "scc"),
                                                            body.get("open", True))}
                elif path == "/api/workspaces/open":
                    engine.open(body["id"])
                elif path == "/api/workspaces/rename":
                    engine.rename_workspace(body["id"], body.get("name", ""))
                elif path == "/api/workspaces/send":
                    result = engine.send_workspace(str(body.get("id") or ""), str(body.get("url") or ""), body.get("key") or "")
                elif path == "/api/workspaces/delete":
                    engine.delete_workspace(body["id"])
                elif path == "/api/workspaces/restore":
                    result = {"id": engine.restore_workspace(str(body.get("key") or ""))}
                elif path == "/api/pack/import":
                    result = {"added": engine.import_pack(body.get("ids"))}
                # --- the saved tournaments ---
                elif path == "/api/tournaments/open":
                    result = engine.open_tournament(body.get("id"))
                elif path == "/api/tournaments/new":
                    result = engine.new_tournament(body.get("name", ""), bool(body.get("copy")))
                elif path == "/api/tournaments/rename":
                    result = engine.rename_tournament(body.get("id"), body.get("name", ""))
                elif path == "/api/tournaments/delete":
                    result = engine.delete_tournament(body.get("id"))
                # --- global configuration, game HUDs ---
                elif path == "/api/global":
                    result = {"global": engine.set_global(body.get("global") or {})}
                elif path == "/api/runofshow":
                    engine.set_run_of_show(body.get("rows"))
                elif path == "/api/timer":
                    result = {"global": engine.timer(body.get("action") or "", body.get("secs"), body.get("down"))}
                elif path == "/api/teams":
                    result = {"teams": engine.save_teams(body.get("teams") or [])}
                elif path == "/api/roster/links":
                    engine.check_paired(body.get("engine"))
                    result = engine.roster_links(body.get("game"), body.get("fields"))
                elif path == "/api/roster/link":
                    engine.check_paired(body.get("engine"))
                    engine.link_player(body.get("side"), body.get("player", -1), body.get("ign", ""))
                    result = engine.roster_links(body.get("game"), body.get("fields"))
                elif path == "/api/stats/clear":
                    engine.clear_stats()
                elif path == "/api/matches/save":
                    result = {"saved": engine.save_match()}
                elif path == "/api/matches/delete":
                    engine.delete_match(str(body.get("id") or ""))
                elif path == "/api/matches/restore":
                    result = {"restored": engine.matches.restore_all()}
                    engine.feeds_rev += 1
                    engine.changed()
                elif path == "/api/gameflow/clear":
                    engine.gameflow.clear()
                    engine.feeds_rev += 1
                    engine.changed()
                elif path == "/api/ingest":
                    engine.check_paired(body.get("engine"))
                    engine.ingest(body, self.client_address[0])
                    result = {"ok": True, "global": engine.hud_global(), "id": engine.id, "name": engine.name(),
                              "protocol": LINK_PROTOCOL}
                # --- on air ---
                elif path == "/api/companion":
                    result = companion.act(engine, body)
                elif path == "/api/cue":
                    live.cue(body["id"], bool(body.get("on", True)))
                elif path == "/api/values":
                    live.set_values(body["id"], body.get("values") or {}, body.get("bus", "preview"))
                elif path == "/api/send":
                    live.send_values(body["id"])
                elif path == "/api/take":
                    result = {"transition": live.take(body.get("transition"))}
                elif path == "/api/program":
                    live.program(body["id"], bool(body.get("on")), body.get("transition") or "animate")
                elif path == "/api/clear":
                    live.clear(body.get("bus", "program"), body.get("transition") or "animate")
                elif path == "/api/stinger-played":
                    # (an output says how smoothly a stinger played: in the log, to find a laggy output)
                    total, dropped = int(body.get("total") or 0), int(body.get("dropped") or 0)
                    if total > 0:
                        pct = round(100 * dropped / total)
                        log(f"Stinger {str(body.get('name') or '')[:60]} on an output ({self.client_address[0]}): "
                            f"{dropped} of {total} frames dropped ({pct}%)", "warn" if pct >= 10 else "info")
                # --- transitions, data ---
                elif path == "/api/transitions":
                    ws.set_transitions(body["transitions"], body.get("default"))
                elif path == "/api/sources":
                    engine.set_sources(body["sources"])
                elif path == "/api/source/refresh":
                    engine.sources.refresh(body.get("id"))
                # --- files ---
                elif path == "/api/asset/delete":
                    engine.assets.delete(body["path"])
                    ws.touch_assets()
                    engine.assets_rev += 1
                    engine.changed()
                elif path == "/api/open":
                    if not local:
                        raise ValueError("Folders can only be opened on the engine's own PC")
                    open_folder(ws.assets_dir if body.get("what") == "assets" else ws.folder)
                # --- the app ---
                elif path == "/api/settings":
                    if not local:
                        raise ValueError("Settings can only be changed on the engine's own PC")
                    if body.get("network_address"):
                        ipaddress.IPv4Address(str(body["network_address"]))   # (ValueError: not an address)
                    body = {k: v for k, v in body.items() if k != "network_key"}
                    engine.settings.update(body)
                    if "network_address" in body and engine.server:
                        engine.server.rebind(engine.settings.get()["network_address"] or "")
                    engine.changed()
                elif path == "/api/network/key":
                    # The pairing code (only to this PC, or a PC that already has it).
                    s = engine.settings.get()
                    given = self.headers.get("X-SCC-Key") or ""
                    if not local and not (given and hmac.compare_digest(given.strip().encode(), s["network_key"].encode())):
                        raise ValueError("The pairing code is shown on the engine's own PC")
                    if body.get("new"):
                        if not local:
                            raise ValueError("A new pairing code can only be made on the engine's own PC")
                        engine.settings.update({"network_key": new_key()})
                        log("Made a new pairing code: other PCs need the new one")
                    s = engine.settings.get()
                    return self._json({"key": s["network_key"], "require": bool(s.get("require_key"))})
                elif path == "/api/camera-looks":
                    looks = body.get("looks")
                    if not isinstance(looks, list) or len(json.dumps(looks)) > 512 * 1024:
                        raise ValueError("Bad camera looks")
                    engine.settings.update({"camera_looks": [lk for lk in looks if isinstance(lk, dict) and lk.get("name")
                                                             and isinstance(lk.get("cams"), dict)]})
                    engine.changed()
                elif path == "/api/adobe-fonts":
                    # The Adobe Fonts web project (its ID or embed code; "" removes it).
                    result = {"adobe_fonts": engine.set_adobe_kit(body.get("kit"), refresh=bool(body.get("refresh")))}
                elif path == "/api/update/check":
                    engine.updater.check()
                    engine.changed()
                elif path == "/api/update/install":
                    if not local:
                        raise ValueError("Updates can only be installed on the engine's own PC")
                    engine.updater.install_in_background()
                elif path == "/api/update/rollback":
                    if not local:
                        raise ValueError("Going back can only be done on the engine's own PC")
                    engine.updater.rollback_in_background()
                else:
                    return self._json({"error": "not found"}, 404)
                self._json(result)
            except KeyError as e:
                self._json({"error": f"Missing or unknown: {e}"}, 400)
            except Paired as e:
                self._json({"error": str(e), "code": e.code, "id": engine.id}, 409)
            except share.KeyNeeded as e:
                self._json({"error": str(e), "code": "key_needed"}, 400)
            except (ValueError, TypeError, OSError) as e:
                self._json({"error": str(e)}, 400)

    return Handler


class _HTTPServer(ThreadingHTTPServer):
    """On Windows, SO_REUSEADDR lets a second program listen on a port that's
    in use, and the two then share its connections at random (two engines on
    one PC would each get half of every HUD's data). Take the port for this
    engine alone there; a second copy then finds it taken and opens a window
    onto this one."""
    if os.name == "nt":
        allow_reuse_address = False

        def server_bind(self):
            if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            super().server_bind()


class Server:
    """The web server: on every network card, or on this PC (127.0.0.1) and one
    network only (settings "network_address"). Other PCs are turned away unless
    allowed, so allowing them needs no restart; changing the network rebinds."""

    def __init__(self, engine, port, address=""):
        self.engine = engine
        self.port = port
        self.lock = threading.Lock()
        self.httpds = {}      # host -> server
        self.address = None
        self._bind(address, first=True)

    def _serve(self, host):
        httpd = _HTTPServer((host, self.port), make_handler(self.engine))
        httpd.daemon_threads = True
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        self.httpds[host] = httpd

    def _close(self):
        for httpd in self.httpds.values():
            httpd.shutdown()
            httpd.server_close()
        self.httpds = {}

    def _bind(self, address, first=False):
        with self.lock:
            self._close()
            self.address = address
            if not address:
                self._serve("0.0.0.0")
                return
            self._serve("127.0.0.1")
            try:
                self._serve(address)
                if not first:
                    log(f"Other PCs now reach this engine on {address} only")
            except OSError:
                log(f"This PC isn't on {address} right now: only this PC can use the engine until it is", "warn")
                threading.Thread(target=self._retry, args=(address,), daemon=True).start()

    def _retry(self, address):
        """Binds the chosen network once this PC is on it (the cable's back in, the VLAN's up)."""
        while True:
            time.sleep(10)
            with self.lock:
                if self.address != address or address in self.httpds:
                    return
                try:
                    self._serve(address)
                    log(f"On {address} now: other PCs can reach this engine there")
                    return
                except OSError:
                    pass

    def rebind(self, address):
        if address != self.address:
            # (a moment later: the request that asked for it gets its answer first)
            threading.Timer(0.3, self._bind, args=(address,)).start()

    def stop(self):
        with self.lock:
            self.address = None
            self._close()


def start(engine):
    """Starts the web server (raises OSError if the port is taken)."""
    s = engine.settings.get()
    port = s["http_port"]
    engine.server = Server(engine, port, s.get("network_address") or "")
    clean_up_old_update()
    engine.updater.check_in_background()
    threading.Thread(target=engine.sources.refresh, daemon=True).start()
    log(f"GFX Engine {engine.updater.current} running - control panel http://localhost:{port}/control")
    log(f"Program output (browser source, 1920x1080): http://localhost:{port}/output")
    return engine.server
