"""The running app: the scanner reading the spectator HUD, the cam links,
the map veto, the post-game stats, the link to the GFX Engine, and the web
server for the overlay (a browser source in vMix / OBS) and the control panel."""

import base64
import io
import json
import re
import mimetypes
import os
import socket
import ssl
import sys
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlparse

from scc_shared import remoteaccess   # (browser control from another device)
from scc_shared.boardwatch import BoardWatch
from . import startpick
from . import appearance, detect, fonts, mapbans, reader, scoreboard, stats
from .cams import cam_links
from .config import DATA_DIR, DEFAULTS, LOGO_DIR, WEB_DIR
from hudbuilder import embed as hud_builder
from hudbuilder import hudedit   # (HUD Builder > Game HUDs: changes saved over this HUD's pages)
from .enginelink import EngineLink, _get, _post, for_hud, save_logo_bytes
from .log import log, since
from .names import same_player
from .scanner import Hub, Scanner
from .updater import Updater, clean_up_old_update

mimetypes.add_type("font/ttf", ".ttf")

PAGES = {"/start": "start.html", "/observer": "observer.html", "/control": "control.html", "/overlay": "overlay.html"}
SIDES = ("left", "right")


class HudApp:
    def __init__(self, config, demo=False):
        self.config = config
        self.hub = Hub()
        self.scanner = Scanner(config, self.hub, demo=demo)
        self.scanner.reader.on_score = self.read_score
        self.stats = stats.Stats()
        self.stats.on_change = lambda: (self.hub.touch(), self.engine.send_now())
        self.board = None            # reads Siege's scoreboard off the game's picture (scc_shared/boardwatch.py)
        self.overlay_window = None   # the desktop app's "Show HUD on screen" window
        self.role = None             # "gfx", "observer" (shows the GFX PC's HUD over the game) or None (the start screen)
        self.updater = Updater()
        self.server = None
        self.builder = None         # Custom design: HUD Builder, built in (hudbuilder/embed.py)
        self.roster = {}           # side -> the GFX Engine's roster of the side's team ({"team", "found", "members"})
        self._applied = {}         # what of the engine's Global information is in the HUD (logo addresses...)
        self._local_change = 0.0   # when the match was last changed here (Global waits a moment before overriding it)
        self._synced = None        # the engine whose Global information the HUD has taken in (while following)
        self._stop = threading.Event()
        self._lock = threading.Lock()
        # The SCC GFX Engine: the match and series go to it; its teams can come here.
        self.engine = EngineLink("R6 HUD", "r6", self._engine_snapshot, self._engine_apply_global,
                                 load=lambda: self.config.get().get("gfx_engine"),
                                 save=lambda d: self.config.update({"gfx_engine": d}), log=log,
                                 follow=False)   # (follows Global its own way: _follow)

    # --- the scoreboard read off the game's picture ---------------------------------

    def board_map(self, cfg=None):
        """Which map a scoreboard on screen is for, and its rounds so far: the
        map being played; once it's over (its score recorded), that one."""
        cfg = cfg or self.config.get()
        g = self.game_state(cfg)
        rounds = g["left"] + g["right"]
        if cfg["game"].get("recorded") or g["over"]:
            done = [m for m in mapbans.maps(cfg, cfg["match"].get("best_of") or 3) if m["done"]]
            if done:
                return done[-1]["n"], rounds
        return g["map_n"] or 1, rounds

    def board_enabled(self):
        cfg = self.config.get()
        return bool(sys.platform == "win32" and cfg["postgame"].get("screen", True)
                    and not self.scanner.demo and not self.scanner.paused)

    def board_grab(self):
        frame = self.scanner.frame
        if frame is None:
            return None, self.scanner.status
        from PIL import Image
        return Image.fromarray(frame), ""

    def board_read(self, image):
        return scoreboard.read_screen(image, scoreboard.order_of(self.config.get()["postgame"].get("board_cols")))

    def take_board(self, teams):
        n, rounds = self.board_map()
        return self.stats.read_board(teams, self.rosters(), n, rounds)

    def _builder_snapshot(self):
        """What Custom design reads: what the GFX Engine gets, with the teams' logos."""
        snap = self._engine_snapshot()
        cfg = self.config.get()
        series = snap.get("series") or {}
        for side in SIDES:
            team = cfg["match"][side]
            own = {"name": team.get("name") or "", "short": team.get("tricode") or "",
                   "score": team.get("wins") or 0, "color": team.get("color") or "", "logo": team.get("logo") or ""}
            series[side] = dict(own, **{k: v for k, v in (series.get(side) or {}).items() if v not in (None, "")})
        series.setdefault("best_of", cfg["match"].get("best_of") or 3)
        snap["series"] = series
        snap.setdefault("event", cfg.get("event") or "")
        return snap

    def stop(self):
        if getattr(self, "_browser_watch", None):
            self._browser_watch.set()   # (browser control: stop watching its switch)
        if self.builder:
            self.builder.stop()
        self._stop.set()
        self.scanner.stop()
        if self.board:
            self.board.stop()
        self.stats.stop()
        self.engine.stop()
        if self.server:
            self.server.stop()

    def host(self):
        cfg = self.config.get()
        return "0.0.0.0" if remoteaccess.wants_network() or cfg.get("allow_network") else cfg["http_host"]

    def set_network(self, enabled):
        self.config.update({"allow_network": bool(enabled)})
        if self.server:
            self.server.restart(self.host())
        log("Other PCs on your network can now load the overlay" if enabled
            else "The overlay is now only reachable from this PC")

    # --- the match ---------------------------------------------------------------

    def changed_match(self, changes):
        """The match changed here (wins, a name...): it goes to the engine at once,
        and the engine's Global information doesn't undo it meanwhile."""
        self._local_change = time.time()
        self.config.update({"match": changes})
        self.changed_config()
        self.engine.send_now()

    def swap_sides(self):
        """The teams change sides: their names, short names, logos, colours and
        series scores (in the GFX Engine's Global information too, when it's
        connected), the round score, and the map veto's Team A and results."""
        cfg = self.config.get()
        m = cfg["match"]
        if self.engine.connected and self.engine.url:
            try:
                g = json.loads(_get(self.engine.url + "/api/global", 5)).get("global") or {}
                keys = ("name", "short", "logo", "color", "score", "game")
                left, right = ({k: (g.get(s) or {}).get(k) for k in keys if k in (g.get(s) or {})} for s in SIDES)
                _post(self.engine.url + "/api/global", {"global": {"left": right, "right": left}}, 5)
                log(f"Swapped the sides in {self.engine.name}'s Global information too")
            except Exception as e:
                log(f"Couldn't swap the sides on the GFX Engine: {getattr(e, 'reason', e)}", "warn")
        self._applied = {"left_logo_url": self._applied.get("right_logo_url"),
                         "right_logo_url": self._applied.get("left_logo_url"),
                         "sponsors": self._applied.get("sponsors"),
                         "tournament_logo_url": self._applied.get("tournament_logo_url")}
        self.roster = {"left": self.roster.get("right"), "right": self.roster.get("left")}
        self.changed_match({"left": m["right"], "right": m["left"]})
        g = cfg["game"]
        self.config.update({"game": {"left": g["right"], "right": g["left"], "left_side": reader.other(g["left_side"]),
                                     "ot_left_side": reader.other(g["ot_left_side"]) if g.get("ot_left_side") else ""}})
        self.scanner.reader.reset(g["right"], g["left"])
        mb = cfg.get("map_bans") or {}
        flip = {"left": "right", "right": "left"}
        results = {}
        for k, r in (mb.get("results") or {}).items():
            r = dict(r or {})
            r["left"], r["right"] = r.get("right"), r.get("left")
            if r.get("winner") in flip:
                r["winner"] = flip[r["winner"]]
            results[k] = r
        self.config.set("map_bans.results", results)
        picks = {}
        for k, p in (mb.get("picks") or {}).items():
            p = dict(p or {})
            if p.get("by") in flip:
                p["by"] = flip[p["by"]]
            picks[k] = p
        self.config.set("map_bans.picks", picks)
        self.config.set("map_bans.team_a", flip.get(mb.get("team_a"), "right"))
        self.changed_config()
        log(f"Sides swapped: {m['right']['name'] or 'right team'} on the left")

    def changed_config(self):
        """Settings changed: the overlay pages pick up the new look."""
        self.hub.touch()

    # --- the round score ---------------------------------------------------------------

    def set_rounds(self, left, right, by_hand=True):
        """The map's round score (typed on the page, or read off the game). A
        map that's been won goes into Maps played and the series score."""
        left, right = max(0, int(left)), max(0, int(right))
        with self._lock:
            cfg = self.config.get()
            g = cfg["game"]
            if (left, right) == (g["left"], g["right"]):
                return
            changes = {"left": left, "right": right}
            if left == 0 and right == 0:
                changes["recorded"] = False
                changes["ot_left_side"] = ""
            self.config.update({"game": changes})
            if by_hand:
                self.scanner.reader.reset(left, right)
            win = int(g.get("win") or reader.WIN)
            if reader.map_over(left, right, win) and not g.get("recorded"):
                self._record_map(cfg, left, right)
        self.changed_config()
        self.engine.send_now()

    def read_score(self, left, right):
        """A new round score read off the spectator HUD."""
        if not self.config.get()["reader"].get("scores", True):
            return
        log(f"Round score read: {left}-{right}")
        self.set_rounds(left, right, by_hand=False)

    def _record_map(self, cfg, left, right):
        """The map is over: its score into Maps played, a map to the winner's series score."""
        bo = cfg["match"].get("best_of") or 3
        cur = mapbans.current(cfg, bo)
        winner = "left" if left > right else "right"
        self.config.update({"game": {"recorded": True}})
        if cur:
            self.config.set(f"map_bans.results.{cur['n']}", {"left": left, "right": right, "winner": winner})
        wins = int(cfg["match"][winner].get("wins") or 0)
        need = (int(bo) + 1) // 2
        if wins < need:
            self.changed_match({winner: {"wins": wins + 1}})
        log(f"Map {cur['n'] if cur else ''} won by {cfg['match'][winner]['name'] or winner}, {left}-{right}")

    def game_state(self, cfg=None):
        """The map being played: its name and number, the round, each team's
        side, and the round score."""
        cfg = cfg or self.config.get()
        g = cfg["game"]
        bo = cfg["match"].get("best_of") or 3
        cur = mapbans.current(cfg, bo)
        start = (cur or {}).get("start") or {}
        left_start = start.get("left") or g.get("left_side") or "attack"
        left_side = reader.sides(left_start, g["left"], g["right"], g.get("swap_after") or reader.SWAP_AFTER,
                                 g.get("win") or reader.WIN, g.get("ot_left_side") or "")
        played = int(g["left"]) + int(g["right"])
        ot = played >= 2 * (int(g.get("win") or reader.WIN) - 1)
        return {"left": int(g["left"]), "right": int(g["right"]), "round": played + 1, "overtime": ot,
                "left_side": left_side, "right_side": reader.other(left_side), "left_start": left_start,
                "map": g.get("map") or (cur or {}).get("map") or "", "map_n": (cur or {}).get("n") or 0,
                "over": reader.map_over(g["left"], g["right"], g.get("win") or reader.WIN),
                "planted": bool(g.get("planted"))}

    # --- the players and their cams ---------------------------------------------------

    def players(self):
        """Who's playing, for matching cams and stats: each side's roster
        players from the GFX Engine (their in-game names), else the names on
        the cam links."""
        out = []
        for side in SIDES:
            members = (self.roster.get(side) or {}).get("members") or []
            for i, mem in enumerate(members[:5]):
                ign = mem.get("ign") or mem.get("name") or ""
                if ign:
                    out.append({"team": side, "slot": i + 1, "name": ign,
                                "also": [x for x in (mem.get("name"),) if x]})
        return out

    def links(self):
        """The cam links (VDO.Ninja etc.) typed on the Webcams page."""
        cc = self.config.get()["cams"]
        return cam_links(cc.get("links"), self.players(), cc.get("assign"), cc.get("hidden"))

    def live_cam(self):
        """Whose cam is on air: the one picked by hand, else the spectated
        player's (as read off the spectator HUD); "" for none."""
        cc = self.config.get()["cams"]
        if cc.get("live"):
            return cc["live"]
        spec = self.hub.state.get("spec_name") or ""
        if not spec:
            return ""
        names = [l["riot_id"] for l in self.links() if l["link"]]
        hit = next((n for n in names if n.lower() == spec.lower()), None) or \
            next((n for n in names if same_player(n, spec)), None)
        if not hit:   # (a roster player's name read: their in-game name's link)
            p = next((p for p in self.players() if same_player(spec, p["name"]) or any(same_player(spec, a) for a in p["also"])), None)
            if p:
                hit = next((n for n in names if same_player(n, p["name"])), None)
        return hit or ""

    def live_side(self, links=None, live=None):
        """The team ("left"/"right") of the player whose cam is on air, else
        of the spectated player (from the rosters); "" when it isn't known."""
        links = self.links() if links is None else links
        live = self.live_cam() if live is None else live
        if live:
            team = next(((l.get("player") or {}).get("team") for l in links if l["riot_id"] == live), None)
            if team:
                return team
        spec = self.hub.state.get("spec_name") or ""
        if spec:
            p = next((p for p in self.players() if same_player(spec, p["name"]) or any(same_player(spec, a) for a in p["also"])), None)
            if p:
                return p["team"]
        return ""

    def refresh_roster(self):
        """The two teams' rosters from the GFX Engine (for matching names)."""
        try:
            reply = self.engine.roster()
        except ValueError:
            return self.roster
        self.roster = {side: {k: s.get(k) for k in ("team", "found", "members")}
                       for side, s in (reply.get("sides") or {}).items()}
        return self.roster

    def rosters(self):
        return {side: [x for p in self.players() if p["team"] == side for x in [p["name"]] + p["also"]] +
                [l["riot_id"] for l in self.links() if (l.get("player") or {}).get("team") == side] for side in SIDES}

    def fill_cam_names(self):
        """The cam link rows' names from the GFX Engine's rosters (left team's
        five, then the right's), keeping every link typed so far."""
        if self.engine.connected:
            self.refresh_roster()
        names = [p["name"] for p in self.players()]
        if not names:
            raise ValueError("No team rosters from a GFX Engine yet: connect one (GFX Engine page), "
                             "and add the players' in-game names in its Teams")
        links = list(self.config.get()["cams"].get("links") or [])
        have = {str(l.get("name") or "").lower() for l in links}
        for n in names:
            if n.lower() not in have:
                links.append({"name": n, "link": ""})
        links = [l for l in links if l.get("name") or l.get("link")][:12]
        self.config.set("cams.links", links)
        self.changed_config()

    # --- the overlay and control panel ------------------------------------------------

    # --- GFX Controller or Observer Client --------------------------------------------

    def set_role(self, role):
        """"gfx" runs the HUD here; "observer" only shows the GFX PC's HUD over
        the game on this PC (Show HUD on game); None is the start screen."""
        if role not in ("gfx", "observer", None):
            raise ValueError(f"Unknown client: {role}")
        if role != self.role and self.overlay_window and self.overlay_window.window:
            self.overlay_window.close()
        if self.overlay_window:
            self.overlay_window.url = None
        self.role = role
        self.scanner.paused = role == "observer"   # (the GFX PC reads the game, not this one)
        if role:
            log({"gfx": "GFX Controller", "observer": "Observer Client"}[role] + " started")

    def info(self):
        cfg = self.config.get()
        port = self.server.port if self.server else cfg["http_port"]
        lan = lan_ip() if cfg.get("allow_network") else None
        return {"config": cfg, "defaults": DEFAULTS, "scanner": self.scanner.info(), "update": self.updater.info(),
                "game": self.game_state(cfg), "links": self.links(), "live_cam": self.live_cam(),
                "players": self.players(), "stats": self.stats_view(), "stats_status": self.stats.status,
                "board": self.board.info() if self.board else {"status": "Off", "taken_at": 0},
                "ops": sorted(os.path.splitext(f)[0] for f in os.listdir(os.path.join(WEB_DIR, "ops")) if f.endswith(".png")),
                "dissect": bool(stats.dissect_exe()), "replay_folders": stats.replay_folders(),
                "https_port": self.server.https_port if self.server and self.server.httpsd else None,
                "overlay_window": self.overlay_window.info() if self.overlay_window else {"available": False},
                "role": self.role, "port": port, "lan_url": f"http://{lan}:{port}" if lan else None,
                "lan_https_url": f"https://{lan}:{self.server.https_port}" if lan and self.server and self.server.httpsd else None,
                "data_dir": DATA_DIR, "engine_connected": bool(self.engine.connected), "map_bans": mapbans.panel(cfg)}

    def map_bans_view(self, bo=None):
        """What the map bans graphic shows."""
        cfg = self.config.get()
        return mapbans.view(cfg, bo or cfg["match"].get("best_of") or 3, primary_colour(cfg), secondary_colour(cfg))

    def look(self):
        """What the overlay needs of the settings."""
        cfg = self.config.get()
        bo = cfg["match"].get("best_of") or 3
        return {"match": cfg["match"], "overlay": cfg["overlay"], "fonts": cfg["fonts"],
                "sponsors": cfg["sponsors"]["logos"], "cams": cfg["cams"]["enabled"],
                "primary": primary_colour(cfg), "secondary": secondary_colour(cfg),
                "event": cfg.get("event") or "", "timer_on": bool(cfg["reader"].get("timer_on")),
                "game": self.game_state(cfg), "maps": mapbans.maps(cfg, bo) if cfg["overlay"].get("maps", True) else [],
                "art": {m["map"]: mapbans.art_url(m["map"]) for m in mapbans.maps(cfg, bo) if m["map"]},
                "tournament_logo": (cfg.get("map_bans") or {}).get("tournament_logo") or ""}

    def stats_view(self):
        """The stats, map by map and over the series, with each player's EPS,
        K/D, Entry, KOST, KPR and operators worked out; the MVP is the
        series' best EPS."""
        data = self.stats.get()
        cfg = self.config.get()
        bo = cfg["match"].get("best_of") or 3
        names = {m["n"]: m["map"] for m in mapbans.maps(cfg, bo)}
        results = {m["n"]: m for m in mapbans.maps(cfg, bo)}

        def finish(rows):
            for side in SIDES:
                for p in rows[side]:
                    p.update(kd=stats.kd(p), entry_text=stats.entry(p), kost=stats.kost(p), kpr=stats.kpr(p),
                             eps_value=stats.eps(p) if p.get("rounds") or p.get("eps") not in (None, "") else "",
                             eps_typed=p.get("eps") not in (None, ""),
                             op_names=[o[0] if isinstance(o, (list, tuple)) else o for o in p.get("ops") or []])
            return rows

        maps = {}
        for k, m in data["maps"].items():
            maps[k] = finish(m)
            maps[k]["map"] = m.get("map") or names.get(int(k), "")
        total = finish(stats.series(data))
        best = None
        for side in SIDES:
            for i, p in enumerate(total[side]):
                if p["name"] and p["eps_value"] != "" and (best is None or p["eps_value"] > best[0]):
                    best = (p["eps_value"], side, i)
        total["mvp"] = {"side": best[1], "i": best[2]} if best else None
        return {"maps": maps, "series": total, "count": int(bo),
                "scores": {str(n): r["score"] for n, r in results.items() if r["done"]},
                "ops_secs": max(1, int(cfg["postgame"].get("ops_secs") or 5))}

    def summary_view(self):
        """What the series summary board shows: the teams and series score,
        each map played with its score and winner, and the series' stats."""
        cfg = self.config.get()
        bo = cfg["match"].get("best_of") or 3
        v = self.stats_view()
        for side in SIDES:
            for p in v["series"][side]:
                p["op_icons"] = [i for i in (op_icon(o) for o in p["op_names"]) if i]
        maps = [dict(m, art=mapbans.art_url(m["map"]) if m["map"] else "") for m in mapbans.maps(cfg, bo) if m["done"]]
        return {"teams": {side: {k: cfg["match"][side].get(k) or "" for k in ("name", "tricode", "logo", "color", "wins")}
                          for side in SIDES},
                "maps": maps, "series": v["series"], "ops_secs": v["ops_secs"], "event": cfg.get("event") or "",
                "primary": primary_colour(cfg), "secondary": secondary_colour(cfg),
                "tournament_logo": (cfg.get("map_bans") or {}).get("tournament_logo") or ""}

    def logos(self):
        """The team logos to pick from: the bundled ones and those added here."""
        found = []
        for folder, prefix in ((os.path.join(WEB_DIR, "assets", "logos"), "assets/logos/"), (LOGO_DIR, "logos/")):
            if os.path.isdir(folder):
                found += [prefix + n for n in sorted(os.listdir(folder)) if n.lower().endswith((".png", ".jpg", ".jpeg", ".webp", ".svg", ".gif"))]
        return found

    def add_logo(self, name, data_url):
        """Saves an uploaded logo; returns its path for the settings."""
        m = re.fullmatch(r"data:image/(png|jpeg|webp|svg\+xml);base64,(.+)", data_url or "", re.S)
        if not m:
            raise ValueError("send the logo as a PNG, JPG, WebP or SVG image")
        ext = {"png": ".png", "jpeg": ".jpg", "webp": ".webp", "svg+xml": ".svg"}[m.group(1)]
        stem = re.sub(r"[^A-Za-z0-9 _.-]+", "", os.path.splitext(os.path.basename(name or "logo"))[0]).strip() or "logo"
        os.makedirs(LOGO_DIR, exist_ok=True)
        with open(os.path.join(LOGO_DIR, stem + ext), "wb") as f:
            f.write(base64.b64decode(m.group(2)))
        log(f"Added the logo {stem}{ext}")
        return "logos/" + stem + ext

    # --- the GFX Engine -------------------------------------------------------------

    def stats_fields(self):
        """The series' stats as the GFX Engine's fields ({} when there are none)."""
        view = self.stats_view()
        total = view["series"]
        if not any(p["name"] for side in SIDES for p in total[side]):
            return {}
        fields = {"postgame": 1, "stats_final": 1, "ops_secs": view["ops_secs"]}
        if total.get("mvp"):
            fields["mvp_side"], fields["mvp_player"] = total["mvp"]["side"], total["mvp"]["i"] + 1
        for side in SIDES:
            for n, p in enumerate(total[side][:5], 1):
                key = f"{side}_p{n}"
                fields[f"{key}_ign"] = p["name"]
                for k in ("kills", "deaths", "assists", "entry_kills", "entry_deaths", "kost_rounds", "rounds", "plants", "score"):
                    fields[f"{key}_{k}"] = p.get(k) or 0
                fields.update({f"{key}_eps": p["eps_value"], f"{key}_kd": p["kd"], f"{key}_entry": p["entry_text"],
                               f"{key}_kost": p["kost"], f"{key}_kpr": p["kpr"], f"{key}_ops": ", ".join(p["op_names"]),
                               f"{key}_op1": op_icon(p["op_names"][0]) if p["op_names"] else "",
                               f"{key}_op2": op_icon(p["op_names"][1]) if len(p["op_names"]) > 1 else ""})
        return fields

    def _engine_snapshot(self):
        """What the GFX Engine gets: the match, the map being played and the
        post-game stats as flat fields, and the series."""
        cfg = self.config.get()
        match = cfg["match"]
        fields = {}
        for side in SIDES:
            t = match[side]
            fields.update({f"{side}_name": t.get("name") or "", f"{side}_short": t.get("tricode") or "",
                           f"{side}_wins": int(t.get("wins") or 0), f"{side}_logo": t.get("logo") or "",
                           f"{side}_color": t.get("color") or ""})
        fields["best_of"] = int(match.get("best_of") or 0)
        g = self.game_state(cfg)
        fields.update({"left_rounds": g["left"], "right_rounds": g["right"], "round": g["round"],
                       "left_side": g["left_side"], "right_side": g["right_side"], "overtime": 1 if g["overtime"] else "",
                       "map": g["map"], "map_number": g["map_n"], "timer": self.hub.state.get("timer") or "",
                       "spectated_name": self.hub.state.get("spec_name") or "", "event": cfg.get("event") or ""})
        fields.update(self.stats_fields())
        series = {side: {"name": match[side].get("name") or "", "short": match[side].get("tricode") or "",
                         "score": int(match[side].get("wins") or 0), "color": match[side].get("color") or ""}
                  for side in SIDES}
        series["best_of"] = int(match.get("best_of") or 0)
        port = self.server.port if self.server else cfg["http_port"]
        if cfg["global"].get("follow", True) and self._synced != self.engine.url:
            series = {}   # (following: the engine's series first, so connecting doesn't overwrite it with the HUD's)
        return {"fields": fields, "series": series,
                "hud": {"port": port, "network": bool(cfg.get("allow_network")),
                        # The top bar and the map bans board: added to the engine's graphics (Game HUD)
                        "graphics": [{"id": "r6-top-bar", "name": "R6 top bar", "path": "/overlay", "kind": "overlay"},
                                     {"id": "map-bans", "name": "Map bans", "path": "/map-bans",
                                      "kind": "board", "backdrop": True},
                                     {"id": "series-summary", "name": "Series summary", "path": "/series-summary",
                                      "kind": "board", "backdrop": True}]}}

    def _engine_apply_global(self, g, fetch, force=True):
        """The GFX Engine's Global information into the HUD: the teams' names,
        short names, colours, logos and series scores, how many it's best of,
        the primary and secondary colours, the tournament logo and
        the sponsors. force: logos fetched again even when unchanged. Returns
        a short summary of what changed ("" for nothing)."""
        cfg = self.config.get()
        changes, done = {}, []
        for side in SIDES:
            t, have = g.get(side) or {}, cfg["match"][side]
            team = {}
            for ours, theirs in (("name", "name"), ("tricode", "short"), ("color", "color")):
                value = str(t.get(theirs) or "")[:6 if ours == "tricode" else 60]
                if value and value != have.get(ours):
                    team[ours] = value
            if "score" in t and int(t.get("score") or 0) != int(have.get("wins") or 0):
                team["wins"] = int(t.get("score") or 0)
            url = t.get("logo_url") or ""
            if url and (force or url != self._applied.get(f"{side}_logo_url")):
                try:
                    name = save_logo_bytes(LOGO_DIR, f"engine-{t.get('short') or t.get('name') or side}", fetch(url))
                    self._applied[f"{side}_logo_url"] = url
                    if f"logos/{name}" != have.get("logo"):
                        team["logo"] = f"logos/{name}"
                except Exception as e:
                    log(f"Couldn't fetch the {side} logo from the GFX Engine: {e}", "warn")
            elif not url and t.get("name") and have.get("logo") and (self._applied.get(f"{side}_logo_url") or "name" in team):
                team["logo"] = ""      # (the engine's team has no logo)
                self._applied[f"{side}_logo_url"] = ""
            if team:
                changes[side] = team
                done.append(f"{side}: " + ", ".join(f"{k} {v}" if k in ("name", "wins") else k for k, v in team.items()))
        if g.get("best_of") and int(g["best_of"]) != int(cfg["match"]["best_of"]):
            changes["best_of"] = int(g["best_of"])
            done.append(f"best of {changes['best_of']}")
        # (the event text in the top bar is typed on Match & Teams only: never Global's)
        for key, ours in (("accent", "global_accent"), ("accent2", "global_accent2")):
            c = str(g.get(key) or "").lower()
            if re.fullmatch(r"#[0-9a-f]{6}", c) and c != (cfg["overlay"].get(ours) or "").lower():
                self.config.set(f"overlay.{ours}", c)
                done.append(f"{'primary' if key == 'accent' else 'secondary'} colour {c}")
        # The tournament logo: the top bar's left end, and the map bans board's.
        turl = g.get("tournament_logo_url") or ""
        if turl and (force or turl != self._applied.get("tournament_logo_url")):
            try:
                name = save_logo_bytes(LOGO_DIR, "engine-tournament", fetch(turl))
                self._applied["tournament_logo_url"] = turl
                if f"logos/{name}" != (cfg.get("map_bans") or {}).get("tournament_logo"):
                    self.config.set("map_bans.tournament_logo", f"logos/{name}")
                    done.append("tournament logo")
            except Exception as e:
                log(f"Couldn't fetch the tournament logo from the GFX Engine: {e}", "warn")
        sponsors = [sp for sp in g.get("sponsors") or [] if sp.get("logo_url")]
        key = json.dumps([[sp["logo_url"], sp.get("secs")] for sp in sponsors])
        if force or key != self._applied.get("sponsors"):
            logos = []
            for i, sp in enumerate(sponsors, 1):
                base = os.path.splitext(os.path.basename(unquote(sp["logo_url"].split("?")[0])))[0]
                try:
                    logos.append({"src": "logos/" + save_logo_bytes(LOGO_DIR, f"sponsor-{i}-{base}", fetch(sp["logo_url"])),
                                  "secs": max(2, int(float(sp.get("secs") or 10)))})
                except Exception as e:
                    log(f"Couldn't fetch the sponsor {base} from the GFX Engine: {e}", "warn")
            self._applied["sponsors"] = key
            if logos != cfg["sponsors"]["logos"]:
                self.config.set("sponsors.logos", logos)
                done.append(f"{len(logos)} sponsor{'s' if len(logos) != 1 else ''}")
        if changes:
            self.config.update({"match": changes})
        self._synced = self.engine.url
        if changes or done:
            self.changed_config()
        if force and not done:
            if not any((g.get(s) or {}).get("name") for s in SIDES):
                raise ValueError("The engine's Global configuration has no team names or logos yet")
            return "already up to date"
        return ", ".join(done)

    def _follow(self):
        """While connected and following: the engine's Global information is
        checked every few seconds and taken in when it changes; the rosters
        (for matching names) every 10 seconds."""
        roster_at = 0.0
        while not self._stop.wait(1.5):
            e = self.engine
            if not (e.connected and e.url):
                continue
            if time.time() - roster_at > 10:
                roster_at = time.time()
                self.refresh_roster()
            if not self.config.get()["global"].get("follow", True) or time.time() - self._local_change < 4:
                continue
            try:
                g = for_hud(json.loads(_get(e.url + "/api/global", 5)).get("global") or {})
                summary = self._engine_apply_global(g, lambda u: _get(u, 10), force=False)
            except Exception:
                continue   # (the engine's away: the link's status says so)
            if summary:
                log(f"From {e.name}'s Global information: {summary}")

    def start_following(self):
        threading.Thread(target=self._follow, daemon=True, name="follow-global").start()

    def frame_jpeg(self, width=960):
        frame = self.scanner.frame
        if frame is None:
            return None
        from PIL import Image
        img = Image.fromarray(frame)
        img = img.resize((width, width * 9 // 16), Image.BILINEAR)
        buf = io.BytesIO()
        img.save(buf, "JPEG", quality=80)
        return buf.getvalue()

    def pixel(self, x, y):
        frame = self.scanner.frame
        rgb = detect.pixel(frame, x, y) if frame is not None else None
        return {"x": x, "y": y, "hex": detect.rgb_hex(rgb) if rgb else None}


def op_icon(name):
    """An operator's picture on this HUD (ops/<name>.png), "" when it has none."""
    s = re.sub(r"[^a-z0-9]", "", str(name or "").lower().replace("ä", "a").replace("ã", "a"))
    return f"ops/{s}.png" if s and os.path.isfile(os.path.join(WEB_DIR, "ops", s + ".png")) else ""


def _hex(c):
    return c.upper() if re.fullmatch(r"#[0-9a-fA-F]{6}", c or "") else ""


def primary_colour(cfg):
    """The HUD's primary colour (the top bar's accents): the GFX Engine's
    Global primary colour when set to follow it."""
    o = cfg.get("overlay") or {}
    return (o.get("global_colour") and _hex(o.get("global_accent"))) or _hex(o.get("colour")) or DEFAULTS["overlay"]["colour"]


def secondary_colour(cfg):
    """The HUD's secondary colour (the top bar's background)."""
    o = cfg.get("overlay") or {}
    return (o.get("global_colour") and _hex(o.get("global_accent2"))) or _hex(o.get("colour2")) or DEFAULTS["overlay"]["colour2"]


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


def web_file(rel):
    """Path on disk for a URL path; uploaded logos are served as logos/...,
    everything else comes from the web folder. Paths that climb out are refused."""
    rel = rel.replace("\\", "/").lstrip("/")
    base = WEB_DIR
    if rel.startswith("logos/"):
        base, rel = LOGO_DIR, rel[len("logos/"):]
    path = os.path.normpath(os.path.join(base, rel))
    if not path.startswith(os.path.normpath(base) + os.sep) or not os.path.isfile(path):
        return None
    return path


def check_gfx(text):
    """Observer Client: can this PC reach the GFX PC's HUD at text?"""
    from .overlay_window import gfx_base_url
    try:
        base = gfx_base_url(text)
    except ValueError as e:
        return {"ok": False, "error": str(e)}
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(base + "/api/state", timeout=3) as r:
            ok = is_gfx(json.loads(r.read()))
    except Exception as e:
        return {"ok": False, "error": f"Can't reach the HUD at {base} ({getattr(e, 'reason', e)}). Check the address, that "
                                      "R6 HUD is running there, and that \"Let other PCs on the network read the HUD\" is ticked."}
    return {"ok": True, "overlay": base + "/overlay"} if ok else {"ok": False, "error": f"{base} isn't a R6 HUD (or it's an Observer Client)"}


def is_gfx(state):
    """A GFX Controller's /api/state (not another Observer Client's)."""
    return isinstance(state, dict) and "config" in state and "scanner" in state and state.get("role") != "observer"


def find_gfx(port):
    from .discover import find_huds
    out = []
    for hit in find_huds(port, is_gfx):
        out.append({"ip": hit["ip"], "overlay": hit["url"] + "/overlay", "teams": " vs ".join(t for t in (((hit["state"].get("config") or {}).get("match") or {}).get(sd, {}).get("name") for sd in ("left", "right")) if t)})
    log(f"Looked for the HUD on the network: {len(out)} found" + "".join(f", {h['ip']}" for h in out))
    return out


def make_handler(app):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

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

        def _json(self, data, status=200):
            self._send(json.dumps(data), status=status)

        def _file(self, rel, path=None):
            path = path or (web_file(rel) if rel else None)
            if not path:
                return self._json({"error": "not found"}, 404)
            with open(path, "rb") as f:
                self._send(f.read(), mimetypes.guess_type(path)[0] or "application/octet-stream")

        def _stream(self):
            """Server-sent events: the reading every time it changes, the cams
            connected (checked every second), and the look when the settings change."""
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Connection", "close")
            self.end_headers()
            self.close_connection = True
            self.wfile.write(b"retry: 1000\n\n")
            version, config_version, sent, quiet = -1, None, None, 0.0
            try:
                while True:
                    new, state = app.hub.wait(version, timeout=1)
                    all_links, live = app.links(), app.live_cam()
                    links = [l for l in all_links if l["link"]]
                    msg = dict(state, links=links, live=live, live_side=app.live_side(all_links, live), demo=app.scanner.demo)
                    if app.config.version != config_version:
                        config_version = app.config.version
                        msg["look"] = app.look()
                    elif new == version and msg == sent:
                        quiet += 1
                        if quiet >= 15:
                            quiet = 0
                            self.wfile.write(b": keep-alive\n\n")
                            self.wfile.flush()
                        continue
                    version, sent, quiet = new, {k: v for k, v in msg.items() if k != "look"}, 0
                    self.wfile.write(b"data: " + json.dumps(msg).encode("utf-8") + b"\n\n")
                    self.wfile.flush()
            except (ConnectionError, OSError):
                pass

        def do_OPTIONS(self):
            self.send_response(204)
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type")
            # (player cams post here from the Player Cam app's own page)
            self.send_header("Access-Control-Allow-Private-Network", "true")
            self.send_header("Content-Length", "0")
            self.end_headers()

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
            if path in ("/api/observer/check", "/api/observer/find"):
                # Observer Client: finding the GFX PC's HUD (from this PC only).
                if not _is_local(self.client_address[0]):
                    return self._json({"error": "forbidden"}, 403)
                if path.endswith("check"):
                    return self._json(check_gfx((parse_qs(urlparse(self.path).query).get("url") or [""])[0]))
                return self._json({"huds": find_gfx(app.config.get()["http_port"])})
            query = parse_qs(url.query)
            if path == "/":
                self.send_response(302)
                self.send_header("Location", "/start")
                self.send_header("Content-Length", "0")
                self.end_headers()
            elif path in PAGES:
                self._file(PAGES[path])
            elif path == "/api/stream":
                self._stream()
            elif path == "/api/state":
                self._json(app.info())
            elif path == "/api/engine":
                self._json(app.engine.status())
            elif path == "/api/log":
                self._json({"lines": since(int((query.get("after") or ["0"])[0]))})
            elif path == "/api/frame.jpg":
                body = app.frame_jpeg(min(1920, int((query.get("width") or ["960"])[0])))
                if body is None:
                    return self._json({"error": "no picture yet"}, 404)
                self._send(body, "image/jpeg")
            elif path == "/api/fonts":
                self._json({"fonts": fonts.families()})
            elif path.startswith("/fonts/local/"):
                # An installed font, for the title's text on any PC.
                self._file(None, fonts.path_of(unquote(path[len("/fonts/local/"):])))
            elif path == "/api/logos":
                self._json({"logos": app.logos()})
            elif path in ("/map-bans", "/map-bans/"):
                # The map bans graphic (?bo=1 / 3 / 5).
                self.send_response(302)
                self.send_header("Location", "/mapbans/index.html" + (f"?{url.query}" if url.query else ""))
                self.send_header("Content-Length", "0")
                self.end_headers()
            elif path in ("/series-summary", "/series-summary/"):
                self._file("summary.html")
            elif path == "/api/summary":
                self._json(app.summary_view())
            elif path == "/api/map-bans":
                self._json(app.map_bans_view((query.get("bo") or [None])[0]))
            elif path.startswith("/map-art/"):
                self._file(None, mapbans.art_by_slug(unquote(path[len("/map-art/"):])))
            elif path == "/api/pixel":
                self._json(app.pixel(int(query["x"][0]), int(query["y"][0])))
            else:
                self._file(unquote(path))

        def do_POST(self):
            # A browser on another device: this PC's browser code first (scc_shared/remoteaccess.py).
            if remoteaccess.handle(self, "POST", urlparse(self.path).path, app.config.get().get("allow_network")):
                return
            path = urlparse(self.path).path
            if appearance.handle(self, "POST", path, DATA_DIR):
                return
            if hudedit.handle(self, "POST", path, DATA_DIR):
                return
            if startpick.handle(self, "POST", path, DATA_DIR):
                return
            length = int(self.headers.get("Content-Length") or 0)
            if not _is_local(self.client_address[0]):
                return self._json({"error": "settings can only be changed on the HUD's own PC"}, 403)
            try:
                body = json.loads(self.rfile.read(length) or b"{}")
                if path == "/api/custom-design":
                    # Custom design: HUD Builder, built in (hudbuilder/embed.py).
                    try:
                        return self._send(json.dumps({"url": hud_builder.open_window(app.builder, "Custom design · R6 HUD")}))
                    except ValueError as e:
                        return self._send(json.dumps({"error": str(e)}), status=400)
                if path.startswith("/api/engine/"):
                    # Connect to GFX Engine (see enginelink.py).
                    reply = app.engine.handle("POST", path, body)
                    if reply is None:
                        return self._json({"error": "not found"}, 404)
                    return self._json(reply)
                if path == "/api/config":
                    # {"path": "overlay.cam", "value": false} or {"changes": {...}}
                    if "path" in body:
                        app.config.set(body["path"], body["value"])
                    else:
                        app.config.update(body.get("changes") or {})
                    app.changed_config()
                elif path == "/api/match":
                    # {"left": {"wins": 2}, ...}: the match, changed here
                    app.changed_match(body.get("changes") or {})
                elif path == "/api/swap":
                    app.swap_sides()
                elif path == "/api/rounds":
                    # {"left": n, "right": n}: the map's round score, set by hand
                    app.set_rounds(body.get("left", 0), body.get("right", 0))
                elif path == "/api/game":
                    # {"left_side", "ot_left_side", "map", "planted"...}: the map being played
                    allowed = {k: body[k] for k in ("left_side", "ot_left_side", "map", "planted", "swap_after", "win") if k in body}
                    app.config.update({"game": allowed})
                    app.changed_config()
                    app.engine.send_now()
                elif path == "/api/stats/player":
                    # {"map", "side", "i", "changes": {"name", "kills", "ops"...}}: typed in
                    app.stats.set_player(int(body.get("map") or 1), body.get("side"), body.get("i", 0), body.get("changes") or {})
                elif path == "/api/stats/clear":
                    app.stats.clear(body.get("map"))
                    if app.engine.connected and app.engine.url:
                        try:
                            _post(app.engine.url + "/api/stats/clear", {}, 5)
                        except Exception as e:
                            log(f"Couldn't clear the stats on the GFX Engine: {getattr(e, 'reason', e)}", "warn")
                elif path == "/api/stats/swap":
                    app.stats.swap()
                elif path == "/api/stats/replays":
                    # {"folder"}: the newest match's replays read in
                    folder = str(body.get("folder") or app.config.get()["postgame"].get("replay_dir") or
                                 next(iter(stats.replay_folders()), ""))
                    app.stats.read_replays(folder, app.rosters(), int(body.get("map") or app.game_state()["map_n"] or 1))
                elif path == "/api/cams/fill":
                    app.fill_cam_names()
                elif path == "/api/cams/assign":
                    # {"name": in-game name, "cam": cam's name, or "" for automatic}
                    assign = dict(app.config.get()["cams"].get("assign") or {})
                    name = str(body.get("name") or "")
                    if body.get("cam"):
                        assign[name] = str(body["cam"])
                    else:
                        assign.pop(name, None)
                    app.config.set("cams.assign", assign)
                    app.changed_config()
                elif path == "/api/reset":
                    section = str(body.get("section") or "")   # ("overlay.layout": a part of one)
                    default = DEFAULTS
                    for k in section.split("."):
                        default = default.get(k) if isinstance(default, dict) else None
                    if not isinstance(default, dict):
                        raise ValueError(f"no settings called {section!r}")
                    app.config.set(section, default)
                    app.changed_config()
                    log(f"Reset the {section} settings")
                elif path == "/api/logo":
                    logo = app.add_logo(body.get("name"), body.get("data"))
                    if body.get("team") in ("left", "right"):
                        app.changed_match({body["team"]: {"logo": logo}})
                elif path == "/api/map-art":
                    # {"map", "data": a data: URL, or "" to take the picture added here away}
                    mapbans.save_art(body.get("map"), body.get("data") or "")
                    log(f"Map bans: {'new' if body.get('data') else 'removed the'} picture for {body.get('map')}")
                    app.changed_config()
                elif path == "/api/map-bans/custom":
                    # {"add": name} / {"remove": name}: maps added by hand
                    custom = list((app.config.get().get("map_bans") or {}).get("custom") or [])
                    if body.get("add"):
                        name = mapbans.clean_name(body["add"])
                        if not name:
                            raise ValueError("type the map's name")
                        if name.lower() not in {m.lower() for m in mapbans.all_maps(app.config.get())}:
                            custom.append(name)
                    if body.get("remove"):
                        custom = [m for m in custom if m != body["remove"]]
                    app.config.set("map_bans.custom", custom)
                    app.changed_config()
                elif path == "/api/demo":
                    app.scanner.set_demo(bool(body.get("on")))
                elif path == "/api/overlay-window":
                    if not app.overlay_window:
                        raise ValueError("Show HUD on screen needs the Windows desktop app")
                    app.overlay_window.set(bool(body.get("open")), body.get("screen"), body.get("url"))
                elif path == "/api/role":
                    # (a browser on another device never switches this PC's client: it opens the one this PC is on)
                    if not (getattr(self, "remote_ip", None) and app.role and body.get("role") != app.role):
                        app.set_role(body.get("role"))
                elif path == "/api/network":
                    app.set_network(bool(body.get("on")))
                elif path == "/api/update/check":
                    app.updater.check()
                elif path == "/api/update/install":
                    app.updater.install_in_background()
                elif path == "/api/update/rollback":
                    app.updater.rollback_in_background()
                else:
                    return self._json({"error": "not found"}, 404)
                self._json(app.info())
            except (ValueError, KeyError, IndexError, TypeError, OSError) as e:
                self._json({"error": str(e)}, 400)

    return Handler


class TlsServer(ThreadingHTTPServer):
    """The same server over https (for VDO.Ninja cam links when the overlay
    is loaded from another PC). The handshake happens in each connection's
    own thread, so a slow one holds nothing up."""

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
    """Start the web server and the scanner. Raises OSError if the port is taken."""
    cfg = app.config.get()
    port = cfg["http_port"]
    app.server = Server(app, app.host(), port, cfg.get("https_port") or port + 10)
    # (browser control switched on or off in SCC Broadcast Engine: listen on the network, or stop)
    app._browser_watch = remoteaccess.watch(lambda: app.server and app.server.restart(app.host()))
    app.scanner.start()
    app.start_following()
    app.stats.watch(app.config, app.rosters, lambda: app.game_state()["map_n"] or 1)
    app.board = BoardWatch(app.board_grab, app.board_read, app.take_board, app.board_enabled, log=log).start()
    threading.Thread(target=fonts.installed, daemon=True).start()   # (the font list, ready for the panel)
    clean_up_old_update()
    app.updater.check_in_background()
    # Custom design: design your own HUD (or bring in a .psd / .fig / .sccgfx) on this HUD's data.
    app.builder = hud_builder.start("r6", "R6 HUD", app._builder_snapshot, DATA_DIR,
                                    host_url=lambda: f"http://127.0.0.1:{port}")
    log(f"R6 HUD {app.updater.current} running - control panel http://localhost:{port}/control")
    log(f"Overlay (browser source, 1920x1080): http://localhost:{port}/overlay")
    return app.server
