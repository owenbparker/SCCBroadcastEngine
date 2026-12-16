"""The EA FC HUD: the player cams on the EAFC overlay.

EA SPORTS FC has no data to read, so this "HUD" is the match's two teams (as
the GFX Engine's Global has them: it follows Global), the players' cams and
their names, and HALF TIME. It sends them to the GFX Engine as the "EA FC
HUD" table, which the EAFC Overlay graphic reads:

    {{EA FC HUD!cam_left}} / cam_right          the cam pages (web page layers)
    {{EA FC HUD!cam_left_has}} / cam_right_has  "1" when a cam is there (the
                                                cam box and its border show)
    left_typed / right_typed                    a team's player's name, typed in
                                                their Player Cam or here (by
                                                Global side; the engine's
                                                {{Spotlight!Left solo}} uses it)
    half                                        "1" after HALF TIME

The bottom cam boxes are the two ends of the pitch: the team on top of the
score bug (Global left) starts on the left, and after HALF TIME it's on the
right; the bug never changes. Its pages:

    /control              the control panel
    /overlay              the game HUD: the whole EAFC overlay (the score bug and
                          both cam boxes, with the players' cams), a 1920x1080
                          browser source like the other game HUDs' overlays; the
                          GFX Engine adds it as "In-game HUD (EA FC HUD)"
    /cam?box=left|right   one cam box's cam, filling the page (transparent with
                          none), for the EAFC Overlay graphic's web page layers
"""

import json
import mimetypes
import os
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlparse

from scc_shared import remoteaccess   # (browser control from another device)
from . import appearance
from .cams import CamHub, clean_name, team_key
from .config import DATA_DIR, LOGO_DIR, web_file
from .enginelink import EngineLink, save_logo_bytes
from .log import log, since
from .updater import Updater

mimetypes.add_type("font/ttf", ".ttf")
mimetypes.add_type("image/svg+xml", ".svg")

SOURCE = "EA FC HUD"
SIDES = ("left", "right")
PAGES = {"/": "/control", "/start": "/control", "/control": "control.html", "/cam": "cam.html",
         "/overlay": "overlay.html"}
CAM_PATHS = ("/api/cam/poll", "/api/cam/send", "/api/cam/list", "/api/cam/report")


class EafcApp:
    def __init__(self, config):
        self.config = config
        self.updater = Updater()
        self.server = None
        self.cams = CamHub()
        self.version = 0
        self._cond = threading.Condition()
        self._cams_key = None
        self._reports = {}   # (an overlay page's cam box -> what it last said: playing / why not)
        self.engine = EngineLink(SOURCE, "eafc", self._engine_snapshot, self._engine_apply_global,
                                 load=lambda: self.config.get().get("gfx_engine"),
                                 save=lambda d: self.config.update({"gfx_engine": d}), log=log,
                                 swap=lambda: None)   # (the teams are Global's: nothing of its own to swap)
        self._stop = threading.Event()
        threading.Thread(target=self._watch_cams, daemon=True).start()

    # --- the teams and their cams ---------------------------------------------

    def side_of(self, team, cfg=None):
        """Which Global side a team is ("left" / "right"), or None when it isn't playing."""
        cfg = cfg or self.config.get()
        key = team_key(team)
        return next((s for s in SIDES if key and team_key(cfg[s]["name"]) == key), None)

    def teams(self, cfg=None):
        """The match's two teams, for Player Cam's logo picker: [{"side", "name", "logo"}]."""
        cfg = cfg or self.config.get()
        return [{"side": s, "name": cfg[s]["name"], "short": cfg[s]["short"], "logo": cfg[s]["logo"],
                 "color": cfg[s]["color"]} for s in SIDES if cfg[s]["name"]]

    def match_cams(self, cfg=None):
        """Each Global side's cam and player: {"left": {"cam": {"id", "label"} or
        None, "typed": the name (here, else their Player Cam's), "name": the
        name shown (typed, else the roster's player 1, else the team), "hidden"}}."""
        cfg = cfg or self.config.get()
        pubs = self.cams.publishers()
        hidden = {team_key(t) for t in cfg["cams"].get("hidden") or []}
        out = {}
        for s in SIDES:
            key = team_key(cfg[s]["name"])
            cam = next((p for p in reversed(pubs) if key and team_key(p["team"]) == key), None)
            typed = clean_name((cfg.get("names") or {}).get(key)) or (cam["name"] if cam else "")
            out[s] = {"cam": {"id": cam["id"], "label": cam["label"]} if cam else None, "typed": typed,
                      "name": typed or cfg[s].get("player") or cfg[s]["name"], "hidden": bool(key) and key in hidden,
                      "player_cam_name": cam["name"] if cam else ""}
        return out

    def boxes(self, cfg=None, match=None):
        """The two cam boxes at the bottom (the ends of the pitch): {"left": side
        of the team there, "right": ...}. Global left starts on the left; HALF TIME swaps them."""
        cfg = cfg or self.config.get()
        return {"left": "right", "right": "left"} if cfg.get("half") else {"left": "left", "right": "right"}

    def box_cam(self, box, cfg=None, match=None):
        """The cam showing in a box (left / right): {"id", "side", "name"} or None."""
        cfg = cfg or self.config.get()
        match = match or self.match_cams(cfg)
        side = self.boxes(cfg)[box]
        m = match[side]
        if not cfg["cams"].get("on", True) or m["hidden"] or not m["cam"]:
            return None
        return {"id": m["cam"]["id"], "side": side, "name": m["name"]}

    def half_time(self, on=None):
        """HALF TIME: the cams and their names change ends (pressed again: back)."""
        half = (not self.config.get().get("half")) if on is None else bool(on)
        self.config.update({"half": half})
        log("HALF TIME: the cams and names have changed ends" if half else "First half: the cams and names are back")
        self.changed()

    def set_name(self, side, name):
        """A team's player's name typed here ("" goes back to their Player Cam's)."""
        cfg = self.config.get()
        key = team_key(cfg[side]["name"])
        if not key:
            raise ValueError("That side has no team yet (set the teams in the GFX Engine's Global)")
        names = dict(cfg.get("names") or {})
        name = clean_name(name)
        if name:
            names[key] = name
        else:
            names.pop(key, None)
        self.config.update({"names": names})
        self.changed()

    def set_hidden(self, side, hidden):
        cfg = self.config.get()
        key = team_key(cfg[side]["name"])
        if not key:
            return
        now = [t for t in cfg["cams"].get("hidden") or [] if team_key(t) != key] + ([key] if hidden else [])
        self.config.update({"cams": {"hidden": now}})
        self.changed()

    def _watch_cams(self):
        """A cam connecting or leaving changes the overlay (its box comes up or goes)."""
        while not self._stop.wait(0.5):
            key = json.dumps([[p["id"], p["team"], p["name"]] for p in self.cams.publishers()])
            if key != self._cams_key:
                self._cams_key = key
                self.changed()

    # --- what the pages see ---------------------------------------------------

    def info(self):
        cfg = self.config.get()
        port = self.server.port if self.server else cfg["http_port"]
        lan = lan_ip() if self._network(cfg) else None
        return {"port": port, "lan_url": f"http://{lan}:{port}" if lan else None, "network": bool(cfg.get("allow_network")),
                "update": self.updater.info(), "data_dir": DATA_DIR, "engine": self.engine.status()}

    def state(self):
        cfg = self.config.get()
        match = self.match_cams(cfg)
        return {"config": cfg, "app": self.info(), "teams": self.teams(cfg), "match": match,
                "boxes": {b: self.box_cam(b, cfg, match) for b in SIDES}, "game": "eafc",
                "cams": [dict(c, side=self.side_of(c["team"], cfg)) for c in self.cams.publishers()],
                "now": time.time()}

    def cam_post(self, path, body, client=None):
        """Cam messages (also from other PCs on the network)."""
        if path == "/api/cam/poll":
            team = body.get("team")
            side = self.side_of(team) if team else None
            if side:   # (kept as Global has it)
                team = self.config.get()[side]["name"]
            result = self.cams.poll(str(body.get("id") or ""), team, body.get("name"), body.get("label"), body.get("wait", 20))
            cfg = self.config.get()
            result["teams"] = self.teams(cfg)   # (Player Cam's logo picker)
            if result.get("team"):
                side = self.side_of(result["team"], cfg)
                result["side"] = side
                result["on_air"] = bool(side) and any(b and b["side"] == side for b in (self.box_cam(x, cfg) for x in SIDES))
            return result
        if path == "/api/cam/send":
            self.cams.send(str(body.get("to") or ""), str(body.get("from") or ""), body.get("data"), client)
            return {"ok": True}
        if path == "/api/cam/list":
            # The cams connected now, for the GFX Engine's Camera Control Room.
            cfg = self.config.get()
            names = {c["id"]: c["name"] for c in self.cams.publishers()}
            return {"game": "eafc", "cams": [{"id": c["id"], "label": c["label"], "team": c["team"],
                                              "name": names.get(c["id"], ""), "riot_id": names.get(c["id"], ""),
                                              "player": names.get(c["id"], ""), "side": self.side_of(c["team"], cfg) or ""}
                                             for c in self.cams.all_cams()]}
        if path == "/api/cam/report":
            self.cam_report(body)
            return {"ok": True}
        raise KeyError(path)

    def cam_report(self, body):
        """An overlay page saying how a cam box is doing: "playing", or
        "failed:<why>" when the cam's picture never arrived. Logged once each,
        so the log says whether the players' cams reach the overlay."""
        cam, box, state = str(body.get("cam") or "")[:64], str(body.get("box") or ""), str(body.get("state") or "")[:60]
        if box not in SIDES or not cam or not state:
            raise ValueError("Bad report")
        key = (str(body.get("id") or "")[:64], box)
        if self._reports.get(key) == (cam, state):
            return
        self._reports[key] = (cam, state)
        del_old = list(self._reports)[:-40]
        for k in del_old:
            self._reports.pop(k, None)
        team = next((p["team"] for p in self.cams.all_cams() if p["id"] == cam), "") or "a team"
        if state == "playing":
            log(f"Overlay: {team}'s cam is playing in the {box} box")
        else:
            why = state.split(":", 1)[1] if ":" in state else state
            log(f"Overlay: no picture from {team}'s cam ({why or 'no connection'} after 10 s), trying again. "
                "The player's PC and this PC must reach each other on the network (firewall: allow SCC Player Cam "
                "and SCC Broadcast Engine)", "warn")

    # --- the SCC GFX Engine -----------------------------------------------------

    def _network(self, cfg):
        return remoteaccess.wants_network() or bool(cfg.get("allow_network"))

    def _engine_snapshot(self):
        """What the GFX Engine gets: the cam boxes, the typed names and HALF TIME."""
        cfg = self.config.get()
        match = self.match_cams(cfg)
        port = self.server.port if self.server else cfg["http_port"]
        ip = lan_ip() if self._network(cfg) else None
        base = f"http://{ip or '127.0.0.1'}:{port}"
        f = {"half": "1" if cfg.get("half") else ""}
        for s in SIDES:
            f[f"{s}_typed"] = match[s]["typed"]
            f[f"{s}_team"] = cfg[s]["name"]
        for box, side in self.boxes(cfg).items():
            cam = self.box_cam(box, cfg, match)
            f[f"cam_{box}_has"] = "1" if cam else ""
            f[f"cam_{box}"] = f"{base}/cam?box={box}"
            f[f"cam_{box}_team"] = cfg[side]["name"]
        # The game HUD's overlay (the bug and both cam boxes): added to the engine's graphics.
        hud = {"port": port, "network": bool(ip),
               "graphics": [{"id": "hud", "name": "In-game HUD", "path": "/overlay", "kind": "overlay"}]}
        return {"fields": f, "series": {}, "hud": hud}

    def _engine_apply_global(self, g, fetch):
        """The GFX Engine's teams (names, short names, logos, colours, each one's player 1) into the HUD."""
        changes, done = {}, []
        rosters = {}
        try:   # (each team's players, from the engine's team list: its player 1 is the one on the overlay)
            sides = json.loads(fetch(self.engine.url + "/api/roster/links")).get("sides") or {}
            rosters = {s: [m["name"] or m["ign"] for m in (sides.get(s) or {}).get("members") or [] if m["name"] or m["ign"]]
                       for s in SIDES}
        except Exception as e:
            log(f"Couldn't fetch the teams' players from the GFX Engine: {e}", "warn")
        for side in SIDES:
            t = g.get(side) or {}
            team = {"name": t.get("name") or "", "short": (t.get("short") or "")[:8], "color": t.get("color") or "",
                    "player": (rosters.get(side) or [""])[0], "logo": ""}
            if t.get("logo_url"):
                try:
                    blob = fetch(t["logo_url"])
                    name = save_logo_bytes(LOGO_DIR, f"engine-{side}-{t.get('short') or t.get('name') or side}", blob)
                    team["logo"] = f"logos/{name}"
                except Exception as e:
                    log(f"Couldn't fetch the {side} logo from the GFX Engine: {e}", "warn")
            changes[side] = team
            if team["name"]:
                done.append(f"{side}: {team['name']}")
        # (the bug's top line: the tournament and its stage)
        changes["event"] = str(g.get("event") or "")[:80]
        changes["stage"] = str(g.get("stage") or "")[:80]
        if not done:
            self.config.update({"event": changes["event"], "stage": changes["stage"]})
            raise ValueError("The engine's Global configuration has no teams yet")
        self.config.update(changes)
        self.changed()
        return ", ".join(done)

    # --- changes ----------------------------------------------------------------

    def wait(self, timeout):
        with self._cond:
            self._cond.wait(timeout)

    def changed(self):
        with self._cond:
            self.version += 1
            self._cond.notify_all()
        self.engine.send_now()

    def stop(self):
        self._stop.set()
        if getattr(self, "_browser_watch", None):
            self._browser_watch.set()
        self.engine.stop()
        if self.server:
            self.server.stop()

    def host(self):
        cfg = self.config.get()
        return "0.0.0.0" if self._network(cfg) else cfg["http_host"]

    def set_network(self, on):
        self.config.update({"allow_network": bool(on)})
        if self.server:
            self.server.restart(self.host())
        log("Other PCs on the network can now reach the HUD (Player Cams, the GFX Engine's outputs)" if on
            else "The HUD is now only reachable from this PC: Player Cams on other PCs can't connect")
        self.changed()


def lan_ip():
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("10.255.255.255", 1))
            return s.getsockname()[0]
    except OSError:
        return None


def _is_local(address):
    return address in ("127.0.0.1", "::1") or address.startswith("127.") or address.startswith("::ffff:127.")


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

        def _stream(self):
            """Server-sent events: the state, whenever it changes (the cam pages)."""
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Connection", "close")
            self.end_headers()
            self.close_connection = True
            last, sent = None, 0.0
            try:
                self.wfile.write(b"retry: 1000\n\n")
                while True:
                    key = (app.version, app.config.version)
                    now = time.monotonic()
                    if key != last or now - sent >= 5.0:
                        last, sent = key, now
                        self.wfile.write(b"data: " + json.dumps(app.state()).encode() + b"\n\n")
                        self.wfile.flush()
                    app.wait(1.0)
            except (ConnectionError, OSError):
                pass

        def do_OPTIONS(self):
            self.send_response(204)
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type")
            self.send_header("Content-Length", "0")
            self.end_headers()

        def do_GET(self):
            if remoteaccess.handle(self, "GET", urlparse(self.path).path, app.config.get().get("allow_network")):
                return
            url = urlparse(self.path)
            path = url.path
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
            if path == "/api/state":
                return self._json(app.state())
            if path == "/api/stream":
                return self._stream()
            if path == "/api/engine":
                return self._json(app.engine.status())
            if path == "/api/log":
                return self._json({"lines": since(int((parse_qs(url.query).get("after") or ["0"])[0]))})
            full = web_file(unquote(path))
            if not full:
                return self._json({"error": "not found"}, 404)
            with open(full, "rb") as f:
                self._send(f.read(), mimetypes.guess_type(full)[0] or "application/octet-stream")

        def _body(self):
            return json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")

        def do_POST(self):
            if remoteaccess.handle(self, "POST", urlparse(self.path).path, app.config.get().get("allow_network")):
                return
            path = urlparse(self.path).path
            if path in CAM_PATHS:
                # (players' Player Cams and the overlay's cam pages, from any PC)
                try:
                    return self._json(app.cam_post(path, self._body(), self.client_address[0]))
                except (ValueError, KeyError, TypeError) as e:
                    return self._json({"error": str(e)}, 400)
            if path == "/api/half":
                # (HALF TIME: also from the GFX Engine's Control on another PC)
                try:
                    app.half_time(self._body().get("on"))
                    return self._json({"ok": True, "half": bool(app.config.get().get("half"))})
                except (ValueError, TypeError) as e:
                    return self._json({"error": str(e)}, 400)
            if appearance.handle(self, "POST", path, DATA_DIR):
                return
            if not _is_local(self.client_address[0]):
                return self._json({"error": "settings can only be changed on the HUD's own PC"}, 403)
            try:
                body = self._body()
                side = body.get("side")
                if side is not None and side not in SIDES:
                    raise ValueError("side must be left or right")
                if path.startswith("/api/engine/"):
                    reply = app.engine.handle("POST", path, body)
                    if reply is None:
                        return self._json({"error": "not found"}, 404)
                    return self._json(reply)
                if path == "/api/name":
                    app.set_name(side, body.get("name"))
                elif path == "/api/cam/hide":
                    app.set_hidden(side, bool(body.get("hidden")))
                elif path == "/api/cams":
                    app.config.update({"cams": {"on": bool(body.get("on"))}})
                    app.changed()
                elif path == "/api/network":
                    app.set_network(bool(body.get("on")))
                elif path == "/api/update/check":
                    app.updater.check()
                else:
                    return self._json({"error": "not found"}, 404)
                self._json(app.state())
            except (ValueError, KeyError, TypeError, OSError) as e:
                self._json({"error": str(e)}, 400)

    return Handler


class Server:
    def __init__(self, app, host, port):
        self.app, self.port = app, port
        self._start(host)

    def _start(self, host):
        self.httpd = ThreadingHTTPServer((host, self.port), make_handler(self.app))
        self.httpd.daemon_threads = True
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.host = host

    def restart(self, host):
        if host != self.host:
            self.httpd.shutdown()
            self.httpd.server_close()
            self._start(host)

    def stop(self):
        self.httpd.shutdown()
        self.httpd.server_close()


def start(app):
    """Start the web server (raises OSError if the port is taken)."""
    port = app.config.get()["http_port"]
    app.server = Server(app, app.host(), port)
    # (browser control switched on or off in SCC Broadcast Engine: listen on the network, or stop)
    app._browser_watch = remoteaccess.watch(lambda: app.server and app.server.restart(app.host()))
    log(f"EA FC HUD {app.updater.current} running - control panel http://localhost:{port}/control")
    log(f"Game HUD overlay (OBS browser source, 1920x1080): http://localhost:{port}/overlay")
    return app.server
