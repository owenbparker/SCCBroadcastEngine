"""Settings for the Rocket League HUD, saved to config.json next to the
project (or next to RocketLeagueHUD.exe in the desktop build). Everything
here can be changed from the control panel while the app runs."""

import copy
import json
import os
import sys
import threading

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FROZEN = getattr(sys, "frozen", False)
# SCC Broadcast Engine: this part's files are in _internal/apps/rlhud in the built app
RESOURCE_DIR = os.path.join(getattr(sys, "_MEIPASS", ROOT), "apps", "rlhud") if FROZEN else ROOT
# SCC Broadcast Engine: settings and data in data/rlhud (SCCBE_DATA is set by sccbe/gui.py)
DATA_DIR = (os.path.join(os.environ["SCCBE_DATA"], "rlhud") if os.environ.get("SCCBE_DATA") else
            os.path.dirname(os.path.abspath(sys.executable)) if FROZEN else ROOT)
WEB_DIR = os.path.join(RESOURCE_DIR, "web")
LOGO_DIR = os.path.join(DATA_DIR, "logos")         # uploaded team logos (served as logos/...)
SPONSOR_DIR = os.path.join(DATA_DIR, "sponsors")   # uploaded sponsor logos (served as sponsors/...)
STINGER_DIR = os.path.join(DATA_DIR, "stingers")   # the uploaded replay stinger (served as stingers/...)
CONFIG_PATH = os.path.join(DATA_DIR, "config.json")

DEFAULTS = {
    # Not the League (8777, 8779), VALORANT (8778) or CoD (8780) HUD's ports.
    "http_host": "127.0.0.1",
    "http_port": 8781,
    # The same over https (http_port + 10 when not set): VDO.Ninja cam links on another PC.
    "https_port": None,
    "allow_network": False,
    # Rocket League's Stats API: read the game on this PC (GFX), at this address.
    "stats_api": {"read": False, "host": "127.0.0.1", "port": 49123, "web_port": 49124},
    # Observer client: the GFX PC whose HUD to show and send the game to.
    "observer_url": "",
    "overlay_screen": 0,

    # The teams: blue (left) and orange (right), as the game has them. A team
    # on its side's colour (SIDE_COLOURS) shows the colour of whichever side
    # it's on; another colour goes with the team.
    "left": {"name": "TEAM FALCONS", "tricode": "FLCN", "region": "MENA2", "logo": "", "color": "#1BA9F5", "wins": 2},
    "right": {"name": "NRG", "tricode": "NRG", "region": "NA1", "logo": "", "color": "#F26522", "wins": 1},
    # Read from the game (rlhud/series.py): which team is on Blue / Orange
    # (sides), and a game won for the team whose colour won it (wins).
    "auto_series": {"sides": True, "wins": True},
    # The game last given a win ({"match": MatchGuid, "side", "at"}): not counted twice.
    "last_game_won": {},
    # The players seen with each team (by team name), for telling which side it's on.
    "lineups": {},
    "best_of": 7,
    # The scorebug's header: the event (shown with the team names) and the stage.
    "event": "ROCKET LEAGUE 2026 WORLD CHAMPIONSHIP",
    "stage": "PLAYOFFS | QUARTERFINAL",
    # The scorebug: "auto" (team names out around goals, replays and kickoffs),
    # "compact" or "expanded".
    "scorebug": "auto",
    # Player names to show instead of the in-game ones: {"in-game name": "shown name"}.
    "names": {},
    # Sponsor logos under the blue team's boost list, in turn (paths like
    # "sponsors/x.png"), each for this many seconds.
    "sponsors": [],
    # Those of them the GFX Engine says keep their colours where the design draws them white.
    "sponsor_colour": [],
    "sponsor_seconds": 8,
    "show": {"players": True, "sponsors": True, "target": True, "boost": True, "events": True, "goal_cams": True, "replay_cams": True},
    # Player cams: SCC Player Cam (Rocket League, by in-game name), or a link
    # (VDO.Ninja) typed beside a player's in-game name, which wins; "hidden":
    # in-game names whose cam isn't shown.
    "cams": {"on": True, "links": [], "hidden": []},
    # The overlay made in the GFX Engine (Composer > Add to a HUD): shown at
    # /overlay when it's here and "use" is on (/overlay-classic is the built-in one).
    "look": {"use": True},
    # The built-in design at /overlay: "classic" (after the RLCS 2026 broadcast),
    # "gerrit2026" (Gerrit 2026: three player cams a side and the last goal
    # along the bottom) or "newgerrit" (NEW GERRIT: the HUD, and around a goal
    # the cams, the replay stinger and the replay lower third). A picked
    # built-in design other than classic wins over the GFX Engine overlay.
    # NEW GERRIT is the default (owen, 2026-11-16); a design already picked stays.
    "design": "newgerrit",
    # NEW GERRIT's replay stinger, played as the game's replay starts. By
    # default the connected GFX Engine's "Replay stinger" (else the built-in
    # SCC one); "src" is your own instead (uploaded, an optional override),
    # and "cut" when it covers the picture (ms; None = halfway), where the HUD
    # swaps to the replay graphics. See rlhud/replaystinger.py.
    "replay_stinger": {"src": "", "name": "", "cut": None, "on": True},
    # Stats to CSV (rlhud/csvexport.py): the players' stats written as the game
    # sends them, into this folder ("" = Documents\\SCC Rocket League stats).
    "csv_export": {"on": True, "folder": ""},
    # The SCC GFX Engine this HUD sends its game and series to (see rlhud/enginelink.py).
    "gfx_engine": {"url": "", "name": "", "connected": False},
}

# The sides' own colours (owen, 2026-12-03): Blue #1BA9F5 (left), Orange #F26522 (right).
SIDE_COLOURS = {"left": "#1BA9F5", "right": "#F26522"}
# A Colour box on one of these is "the side's colour", not the team's own:
# the sides' colours, the HUD's first defaults, or empty.
SIDE_LIKE = {"", "#1ba9f5", "#f26522", "#1d5fd6", "#d1892b"}


def is_side_colour(value):
    return str(value or "").strip().lower() in SIDE_LIKE


_lock = threading.Lock()


def _merge(base, extra):
    out = copy.deepcopy(base)
    for key, value in (extra or {}).items():
        if isinstance(value, dict) and isinstance(out.get(key), dict) and key != "names":
            out[key] = _merge(out[key], value)
        else:
            out[key] = value
    return out


class Config:
    def __init__(self, path=CONFIG_PATH):
        self.path = path
        self.data = copy.deepcopy(DEFAULTS)
        if os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                self.data = _merge(DEFAULTS, json.load(f))
            # (a box on the HUD's first defaults, or on the other side's colour
            # from an older swap: the side's own colour now)
            for side in ("left", "right"):
                team = self.data.get(side)
                if isinstance(team, dict) and team.get("color") and is_side_colour(team["color"]):
                    team["color"] = SIDE_COLOURS[side]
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

    def replace(self, key, value):
        """One setting replaced whole (update() merges dicts into what's there)."""
        with _lock:
            self.data[key] = copy.deepcopy(value)
            self.version += 1
            snapshot = copy.deepcopy(self.data)
        self.save(snapshot)
        return snapshot

    def save(self, snapshot=None):
        snapshot = snapshot if snapshot is not None else self.get()
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(snapshot, f, indent=2)
        os.replace(tmp, self.path)


def web_file(rel):
    """Path on disk for a URL path: uploaded logos (logos/...) and sponsors
    (sponsors/...), else the web folder. Paths that climb out are refused."""
    rel = rel.replace("\\", "/").lstrip("/")
    base = WEB_DIR
    builtin = os.path.join(os.path.dirname(RESOURCE_DIR), "gfxengine", "starter", "assets", "stingers")
    for prefix, folder in (("logos/", LOGO_DIR), ("sponsors/", SPONSOR_DIR), ("stingers/", STINGER_DIR),
                           ("builtin-stinger/", builtin)):
        if rel.startswith(prefix):
            base, rel = folder, rel[len(prefix):]
    path = os.path.normpath(os.path.join(base, rel))
    if not path.startswith(os.path.normpath(base) + os.sep) or not os.path.isfile(path):
        return None
    return path
