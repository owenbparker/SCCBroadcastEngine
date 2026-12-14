"""Settings for the Rainbow Six Siege HUD, saved to config.json in its data
folder (data/r6hud in SCC Broadcast Engine).

Every position is in 1920x1080 screen pixels: the game's picture is scaled
to that size before it's read, whatever resolution it runs at.
"""

import copy
import json
import os
import sys
import threading

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FROZEN = getattr(sys, "frozen", False)
# Read-only files shipped with the app (overlay, control panel, fonts).
# SCC Broadcast Engine: this part's files are in _internal/apps/r6hud in the built app
RESOURCE_DIR = os.path.join(getattr(sys, "_MEIPASS", ROOT), "apps", "r6hud") if FROZEN else ROOT
# Things the app writes: settings, logos, map pictures, the match replays read.
# SCC Broadcast Engine: settings and data in data/r6hud (SCCBE_DATA is set by sccbe/gui.py)
DATA_DIR = (os.path.join(os.environ["SCCBE_DATA"], "r6hud") if os.environ.get("SCCBE_DATA") else
            os.path.dirname(os.path.abspath(sys.executable)) if FROZEN else ROOT)
WEB_DIR = os.path.join(RESOURCE_DIR, "web")
CONFIG_PATH = os.path.join(DATA_DIR, "config.json")
# Team logos added from the control panel (served as logos/...).
LOGO_DIR = os.path.join(DATA_DIR, "logos")


def _box(x, y, w, h, enabled=True):
    return {"x": x, "y": y, "w": w, "h": h, "enabled": enabled}


DEFAULTS = {
    # Not another game HUD's port (League 8777/8779, VALORANT 8778, CoD 8780,
    # RL 8781, GFX Engine 8782, Smash 8784, Overwatch 8785), so they can all run.
    "http_host": "127.0.0.1",
    "http_port": 8786,
    # The same over https (0: http_port + 10, i.e. 8796), so VDO.Ninja cam
    # links play when the overlay is loaded from another PC (vMix / OBS
    # there): over plain http from another address the page isn't "secure".
    "https_port": 0,
    # Let other PCs on the network load the overlay (vMix / OBS on another PC).
    # Settings can still only be changed on this PC.
    "allow_network": False,
    # Which screen "Show HUD on screen" covers (0 = the main one).
    "overlay_screen": 0,
    # Observer Client: the GFX PC's HUD address, shown over the game on this PC.
    "observer_url": "",

    # Where the game's picture comes from. "window": the Rainbow Six Siege
    # window itself (read even while other windows cover it); "screen": a
    # whole screen, for when the window can't be read.
    "capture": {"mode": "window", "window_title": "Rainbow Six", "screen": 0,
                # How often the picture is grabbed, in milliseconds.
                "poll_ms": 100},

    # Reading the spectator HUD (Windows text recognition, see r6hud/reader.py):
    # each box is where Siege's own spectator HUD shows it, in 1920x1080
    # pixels. Set them on the Calibration page (drag them over the preview).
    "reader": {"enabled": True,
               "every_ms": 250,
               # (measured on a 1080p spectator frame, BLAST R6 Osaka Major:
               # the rounds either side of the timer, under the broadcast's top bar)
               "score_left": _box(846, 62, 58, 52),
               "score_right": _box(1014, 62, 56, 52),
               "timer": _box(912, 62, 94, 52),
               "spectated": _box(760, 1000, 400, 50),
               # The game's round wins replace the HUD's ones (off: typed by hand).
               "scores": True,
               "timer_on": False,
               "names": True},

    # The match: each team's name, short name, logo, colour and maps won.
    # With global.follow, these follow the GFX Engine's Global information.
    "match": {
        "left": {"name": "FUEL ESPORTS", "tricode": "FUEL", "logo": "", "wins": 0, "color": "#2C8DC4"},
        "right": {"name": "ST. CLAIR SAINTS", "tricode": "SCC", "logo": "assets/logos/st-clair-saints.png",
                  "wins": 0, "color": "#E8702A"},
        "best_of": 3,
    },
    "global": {"follow": True},
    # The series information in the top bar's left end, typed on Match & Teams
    # (never taken from the GFX Engine's Global event).
    "event": "",

    # The map being played: the rounds each team has won, which side the left
    # team started on (the map veto's side pick sets it), and how many rounds
    # are played before the teams swap sides (6: first to 7, BLAST / Ubisoft).
    # Overtime (6-6): the side picked for it (ot_left_side), then a swap each
    # round after the first. map: the map's name ("" = the veto's next map).
    "game": {"left": 0, "right": 0, "left_side": "attack", "swap_after": 6, "win": 7,
             "ot_left_side": "", "map": "", "planted": False, "recorded": False},

    # What the overlay shows (the top bar and the webcam; Siege draws the names and round score).
    # (scorebar, round, timer and layout.bar_y: the old score bar, gone; kept as saved; names and layout.names_y: the team names bar, gone too)
    "overlay": {"topbar": True, "names": True, "scorebar": True, "maps": True, "round": True, "timer": True, "cam": True,
                "sponsor": True,
                # The HUD's primary colour (the top bar's accents) and secondary
                # (its background); global_colour: the GFX Engine's Global primary
                # and secondary colours instead (global_* are the last seen).
                "colour": "#E4002B", "colour2": "#120C0F", "global_colour": True,
                "global_accent": "", "global_accent2": "",
                # The webcam: bottom middle (1920x1080 pixels).
                "layout": {"v": 2, "bar_y": 58, "names_y": 56, "cam_x": 812, "cam_y": 878, "cam_w": 296, "cam_h": 166,
                           "cam_name": True}},
    # The team names' font (installed on this PC, sent to the overlay so it
    # shows on any PC; the built-in condensed font when it isn't installed).
    "fonts": {"name": ""},

    # The sponsors, one after another (each for its seconds); from the GFX
    # Engine's Global information.
    "sponsors": {"logos": []},

    # Player webcams: links (VDO.Ninja view links etc.), each beside a
    # player's in-game name: [{"name", "link"}]. The spectated player's (read
    # off the spectator HUD, or picked on the Webcams page) shows. hidden:
    # names (lowercase) whose cam isn't shown, e.g. when it isn't working.
    # live: a player picked by hand ("" = whoever is spectated).
    "cams": {"enabled": True, "assign": {}, "links": [], "hidden": [], "live": ""},

    # Post-game stats (see r6hud/stats.py): read from the game's Match Replay
    # files (replay_dir: the MatchReplay folder; auto: each round as it's
    # written) and/or typed in. ops_secs: how long each operator a player
    # played shows before the next fades in (the GFX Engine's stats pages and
    # the series summary).
    # screen: read the players' kills, assists, deaths and points off Siege's
    # scoreboard whenever it's on the game's picture (Tab, or the end of the
    # match); board_cols: the order of the scoreboard's numbers (see
    # r6hud/scoreboard.py).
    "postgame": {"replay_dir": "", "auto": False, "ops_secs": 5,
                 "screen": True, "board_cols": "score,kills,assists,deaths"},

    # Map bans and picks (see r6hud/mapbans.py): the pool, Team A, each
    # format's steps and the maps' results.
    "map_bans": {"pool": None, "custom": [], "team_a": "left",
                 "bo1": {"steps": []}, "bo3": {"steps": []}, "bo5": {"steps": []},
                 "results": {}, "picks": {}, "tournament_logo": "", "tournament_logo_wide": ""},

    # Which of the GFX Engine's tournament logos each graphic shows: "square"
    # (the 1:1 one) or "wide" (the dynamic one; the 1:1 one if there's none).
    "tournament_logo_kinds": {"topbar": "square"},

    # The SCC GFX Engine this HUD sends its match and series to (see r6hud/enginelink.py).
    "gfx_engine": {"url": "", "name": "", "connected": False},
}

_lock = threading.Lock()


def _merge(base, extra):
    out = copy.deepcopy(base)
    for key, value in (extra or {}).items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _merge(out[key], value)
        else:
            out[key] = value
    return out


def set_path(data, path, value):
    """data with the setting at "a.b.0.c" set to value (a copy)."""
    data = copy.deepcopy(data)
    keys = path.split(".")
    node = data
    for key in keys[:-1]:
        node = node[int(key)] if isinstance(node, list) else node[key]
    last = keys[-1]
    if isinstance(node, list):
        node[int(last)] = value
    elif last in node or isinstance(node, dict):
        node[last] = value
    return data


def _upgrade(data):
    """Saved settings from an older version, brought up to date (only what
    was never changed by hand)."""
    lay = (data.get("overlay") or {}).get("layout")
    if isinstance(lay, dict) and (lay.get("v") or 1) < 2:
        # The webcam moved down a little (as on BLAST R6 broadcasts): only if it's still where it started.
        if (lay.get("cam_x"), lay.get("cam_y"), lay.get("cam_w"), lay.get("cam_h")) == (812, 856, 296, 166):
            lay["cam_y"] = 878
        lay["v"] = 2
    # The reading boxes: the first guesses (y 14) replaced by the measured spots, unless moved by hand.
    rd = data.get("reader") or {}
    old = {"score_left": (812, 14, 70, 52), "score_right": (1038, 14, 70, 52), "timer": (892, 14, 136, 52)}
    for key, xywh in old.items():
        b = rd.get(key)
        if isinstance(b, dict) and (b.get("x"), b.get("y"), b.get("w"), b.get("h")) == xywh:
            b.update({k: DEFAULTS["reader"][key][k] for k in ("x", "y", "w", "h")})


class Config:
    def __init__(self, path=CONFIG_PATH):
        self.path = path
        self.data = copy.deepcopy(DEFAULTS)
        if os.path.exists(path):
            try:
                with open(path, encoding="utf-8") as f:
                    saved = json.load(f)
            except (OSError, ValueError):
                # (never lose it: the unreadable file is kept beside the new one)
                saved = {}
                try:
                    os.replace(path, path + ".unreadable")
                except OSError:
                    pass
            self.data = _merge(DEFAULTS, {k: v for k, v in saved.items() if k in DEFAULTS})
            _upgrade(self.data)
        self.version = 0

    def get(self):
        with _lock:
            return copy.deepcopy(self.data)

    def update(self, changes):
        with _lock:
            self.data = _merge(self.data, changes)
            self.version += 1
            snapshot = copy.deepcopy(self.data)
        self.save(snapshot)
        return snapshot

    def set(self, path, value):
        with _lock:
            self.data = set_path(self.data, path, value)
            self.version += 1
            snapshot = copy.deepcopy(self.data)
        self.save(snapshot)
        return snapshot

    def replace(self, data):
        with _lock:
            self.data = _merge(DEFAULTS, data)
            self.version += 1
            snapshot = copy.deepcopy(self.data)
        self.save(snapshot)
        return snapshot

    def save(self, snapshot=None):
        snapshot = snapshot if snapshot is not None else self.get()
        os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(snapshot, f, indent=2)
        os.replace(tmp, self.path)
