"""Settings for the VALORANT HUD, saved to config.json next to the project (or
next to ValorantHUD.exe in the desktop build).

Everything here can be changed from the control panel while the app runs.
"""

import copy
import json
import os
import sys
import threading

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FROZEN = getattr(sys, "frozen", False)
# Read-only files shipped with the app (overlay, fonts, images). In the .exe
# build these are unpacked by PyInstaller.
# SCC Broadcast Engine: this part's files are in _internal/apps/valhud in the built app
RESOURCE_DIR = os.path.join(getattr(sys, "_MEIPASS", ROOT), "apps", "valhud") if FROZEN else ROOT
# Things the app writes: settings, uploaded logos, output files.
# SCC Broadcast Engine: settings and data in data/valhud (SCCBE_DATA is set by sccbe/gui.py)
DATA_DIR = (os.path.join(os.environ["SCCBE_DATA"], "valhud") if os.environ.get("SCCBE_DATA") else
            os.path.dirname(os.path.abspath(sys.executable)) if FROZEN else ROOT)
WEB_DIR = os.path.join(RESOURCE_DIR, "web")
LOGO_DIR = os.path.join(DATA_DIR, "logos")
SPONSOR_DIR = os.path.join(DATA_DIR, "sponsors")   # uploaded sponsor logos (served as sponsors/...)
PHOTO_DIR = os.path.join(DATA_DIR, "photos")       # players' headshots from the GFX Engine's Teams tab (photos/...)
CONFIG_PATH = os.path.join(DATA_DIR, "config.json")

DEFAULTS = {
    # A different port from the League HUD (8777), so both can run at once.
    "http_host": "127.0.0.1",
    "http_port": 8778,
    # The same over https (0: http_port + 10, i.e. 8788), so VDO.Ninja cam
    # links play in the Observer Client's HUD window on another PC.
    "https_port": 0,
    # Let other PCs on your network read the overlay and data (changes can
    # still only be made on this PC).
    "allow_network": False,
    "output_dir": "output",
    # Read the match off the VALORANT spectator screen on this PC.
    "screen_reader": False,
    # Which window the reader reads (Control > Live data > Game window): no
    # title = find VALORANT by itself; a title (and its program) = that
    # window; screen n (1, 2, ...) = that whole screen.
    "capture": {"title": "", "exe": "", "screen": 0},
    # How long live data (from /api/ingest) counts as current, in seconds.
    "live_timeout": 10,

    "left": {"name": "Team Left", "tricode": "SCC", "logo": "assets/logos/scc.png", "wins": 0, "color": "#2fc7a6"},
    "right": {"name": "Team Right", "tricode": "OPP", "logo": "assets/logo_right.png", "wins": 0, "color": "#e3475a"},
    "best_of": 3,
    # Players a team: 5, or 2 for skirmish streams (two player tabs a side,
    # each with that player's 16:9 webcam under it).
    "team_size": 5,
    # 2v2 skirmish: each player's cam under their tab (False: no cams, the
    # two tabs a side sit at the bottom like 5v5's last two).
    "duo_cams": True,
    # The HUD's two side colours (the templates' teal and red); they still
    # swap at half time. See valhud/recolor.py.
    "defense_color": "#00ffcc",
    "attack_color": "#ff4e5d",
    # Which team attacks in the first half: "left" or "right".
    "attack_first": "left",
    # The maps of the series, in order; "winner" is "left", "right" or "".
    "maps": [{"name": "Ascent", "winner": ""}, {"name": "Bind", "winner": ""}, {"name": "Haven", "winner": ""}],
    "current_map": 0,
    "timeouts": {"left": 2, "right": 2},
    # A timeout card on screen: "", "left" or "right".
    "timeout_call": "",
    "tech_pause": False,
    # Tactical timeouts read off the screen (the game's TIMEOUT banner): one
    # used up and the calling team's timeout card shown, taken off when it ends.
    "auto_timeouts": True,
    # The Technical pause banner when the game's clock stops for 5 s (down
    # again once it's run for 2 s).
    "auto_tech_pause": True,
    # Player names to show, per team, in slot order (overrides the feed).
    "player_names": {"left": ["", "", "", "", ""], "right": ["", "", "", "", ""]},
    # One player's in-game name a team, by team name (normalised): seen in
    # agent select or the match on the other side, the teams swap sides by
    # themselves (auto_sides).
    "team_igns": {},
    "auto_sides": True,
    # Names from Scan names (the Tab scoreboard, read carefully), by team and
    # agent, until the next agent select: [{"team", "agent", "name"}].
    "scanned_names": [],
    # The HUD's look (Control > HUD design): "scc2027" (SCC 2027, from
    # owen's Figma files, 2026-11-18) or "default2026" (the HUD as it was:
    # the templates in web/hud and web/scoreboard).
    "hud_design": "scc2027",
    # SCC 2027 (and its HUD Builder copies): the round win bug (Control >
    # Round win bug, owen 2026-11-25): "own" (the HUD's own look), "scc2027"
    # or "cen"; intro / outro: the colour wipe in and out as #RRGGBB ("" =
    # the bug's own: none on the way out for SCC 2027, a plain fade);
    # test: bumped by the Test button to play it once.
    "round_win": {"bug": "own", "intro": "", "outro": "", "test": 0},
    # SCC 2027: the text in the top right strip ("" = the GFX Engine's
    # event and stage, e.g. "AURORA SERIES | PLAYOFFS").
    "event_text": "",
    # SCC 2027: the GFX Engine's Global tournament logo (assets/logos/...),
    # under the text in the drop-down box below the top bar.
    "tournament_logo": "",
    # Timeout diamonds under the score; keep the scoreboard overlay on screen.
    # SCC 2027: listen_in "left" / "right" puts that team's cams up
    # (Listen In); ace: the Ace graphic plays when a player gets all five.
    "show": {"timeouts": True, "scoreboard": False, "listen_in": "", "ace": True},
    # SCC 2027: the Ace graphic's picture of each team's player: "photo" (their
    # headshot from the GFX Engine's Teams tab, the agent when they have none)
    # or "agent".
    "ace_pictures": {"left": "photo", "right": "photo"},
    # Player webcams (SCC Player Cam): the spectated player's cam pops up
    # above the bottom of the screen.
    "cams": {"enabled": True,
             # The name and K / D / A under the cam: a font installed on this
             # PC ("" = the HUD's own) and its size in pixels.
             "name_font": "", "name_size": 18, "kda_font": "", "kda_size": 18,
             # Cam links (VDO.Ninja view links etc.), each beside the player's
             # Riot ID, which finds them in the match: [{"riot_id", "link"}].
             "links": [],
             # Riot IDs whose cam (link or Player Cam) is hidden, e.g. not working.
             "hidden": []},
    # The agent select overlay (/agent-select): "pro" (the PRO Selector
    # template) or "champions" (in the Champions 2025 HUD's style).
    "agent_select": {"look": "pro"},
    # Map bans (see valhud/mapbans.py): the map pool (None: the current VCT
    # pool, as of this release), Team A (bans first) and each veto's steps.
    "map_bans": {"pool": None, "team_a": "left",
                 "bo1": {"steps": []}, "bo3": {"steps": []}},

    # Which screen the "HUD on the game" window covers (0 = main screen).
    "overlay_screen": 0,
    # Sponsor logos rotating in the top right of the HUD, in order (paths
    # like "sponsors/x.png"); empty: none shown. Seconds each.
    "sponsors": [],
    # Those of them the GFX Engine says keep their colours where the design draws them white.
    "sponsor_colour": [],
    "sponsor_seconds": 4,
    # Observer client: the GFX PC whose HUD to show.
    "observer_url": "",
    # Observer client: the parts of the HUD this PC's "HUD on the game"
    # window shows. This PC's own choice: the GFX PC's HUD, the stream and
    # every other observer PC are unchanged.
    "observer_show": {"cams": True, "sides": True, "board": True},
    # The SCC GFX Engine this HUD sends its game and series to (see valhud/enginelink.py).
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


class Config:
    def __init__(self, path=CONFIG_PATH):
        self.path = path
        self.data = copy.deepcopy(DEFAULTS)
        if os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                self.data = _merge(DEFAULTS, json.load(f))

    def get(self):
        with _lock:
            return copy.deepcopy(self.data)

    def update(self, changes):
        with _lock:
            self.data = _merge(self.data, changes)
            snapshot = copy.deepcopy(self.data)
        self.save(snapshot)
        return snapshot

    def save(self, snapshot=None):
        snapshot = snapshot if snapshot is not None else self.get()
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(snapshot, f, indent=2)
        os.replace(tmp, self.path)

    def output_dir(self):
        out = self.get()["output_dir"]
        return out if os.path.isabs(out) else os.path.join(DATA_DIR, out)


def web_file(rel):
    """Path on disk for a URL path like "assets/logos/x.png", or None.

    Uploaded logos live in LOGO_DIR (served as assets/logos/...); everything
    else comes from WEB_DIR. Paths that try to climb out are refused.
    """
    rel = rel.replace("\\", "/").lstrip("/")
    candidates = []
    if rel.startswith("assets/logos/"):
        candidates.append((LOGO_DIR, rel[len("assets/logos/"):]))
    if rel.startswith("sponsors/"):
        candidates.append((SPONSOR_DIR, rel[len("sponsors/"):]))
    if rel.startswith("photos/"):
        candidates.append((PHOTO_DIR, rel[len("photos/"):]))
    candidates.append((WEB_DIR, rel))
    # The scoreboard shares the HUD's agent, weapon and shield images.
    if rel.startswith("scoreboard/Resources/"):
        candidates.append((WEB_DIR, "hud/Resources/" + rel[len("scoreboard/Resources/"):]))
    # So does the agent select template, for maps and weapons.
    if rel.lower().startswith(("select/resources/maps/", "select/resources/armas/")):
        candidates.append((WEB_DIR, "hud/Resources/" + rel[len("select/Resources/"):]))
    for base, sub in candidates:
        path = os.path.normpath(os.path.join(base, sub))
        if not path.startswith(os.path.normpath(base) + os.sep):
            continue
        if os.path.isfile(path):
            return path
        # The HUD templates spell folders both "Resources" and "resources"
        # (fine on Windows); match case-insensitively everywhere.
        found = _find_nocase(base, sub)
        if found:
            return found
    return None


def _find_nocase(base, sub):
    path = os.path.normpath(base)
    for part in sub.split("/"):
        if not part or part in (".", ".."):
            return None
        try:
            names = os.listdir(path)
        except OSError:
            return None
        match = next((n for n in names if n.lower() == part.lower()), None)
        if match is None:
            return None
        path = os.path.join(path, match)
    return path if os.path.isfile(path) else None
