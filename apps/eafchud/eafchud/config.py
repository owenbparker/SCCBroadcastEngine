"""Settings for the EA FC HUD, saved to config.json in data/eafchud. Everything
here can be changed from the control panel while the app runs."""

import copy
import json
import os
import sys
import threading

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FROZEN = getattr(sys, "frozen", False)
# SCC Broadcast Engine: this part's files are in _internal/apps/eafchud in the built app
RESOURCE_DIR = os.path.join(getattr(sys, "_MEIPASS", ROOT), "apps", "eafchud") if FROZEN else ROOT
# SCC Broadcast Engine: settings and data in data/eafchud (SCCBE_DATA is set by sccbe/gui.py)
DATA_DIR = (os.path.join(os.environ["SCCBE_DATA"], "eafchud") if os.environ.get("SCCBE_DATA") else
            os.path.dirname(os.path.abspath(sys.executable)) if FROZEN else ROOT)
WEB_DIR = os.path.join(RESOURCE_DIR, "web")
LOGO_DIR = os.path.join(DATA_DIR, "logos")         # the teams' logos, from the GFX Engine (served as logos/...)
CONFIG_PATH = os.path.join(DATA_DIR, "config.json")

DEFAULTS = {
    # Not another HUD's port: League 8777 (8787 https), VALORANT 8778 (8788),
    # CoD 8780 (8790), Rocket League 8781 (8791), Smash 8784, Overwatch 8785,
    # Rainbow Six 8786 (8796), the GFX Engine 8782/8783.
    "http_host": "127.0.0.1",
    "http_port": 8789,
    # Players' Player Cams connect from their own PCs, and the GFX Engine's
    # outputs show the cams from theirs: on from the start.
    "allow_network": True,
    # The match's two teams, as the GFX Engine's Global has them (the HUD
    # follows Global; set there). "left" is the team on top of the score bug.
    "left": {"name": "", "short": "", "logo": "", "color": "", "player": ""},
    "right": {"name": "", "short": "", "logo": "", "color": "", "player": ""},
    # The tournament and its stage (Global's Event and Stage): the bug's top line.
    "event": "",
    "stage": "",
    # HALF TIME: the teams have changed ends. The cams and the names under
    # them swap sides on the overlay; the score bug stays as it is.
    "half": False,
    # A name typed here for a team's player (by team name, lower case): wins
    # over the one typed in their Player Cam.
    "names": {},
    # The cams: "on" shows them at all; "hidden": teams (lower case) whose cam is kept off air.
    "cams": {"on": True, "hidden": []},
    # The SCC GFX Engine this HUD sends to (see scc_shared/enginelink.py).
    "gfx_engine": {"url": "", "name": "", "connected": False},
}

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
            try:
                with open(path, encoding="utf-8") as f:
                    self.data = _merge(DEFAULTS, json.load(f))
            except (OSError, ValueError):
                # (a broken file is set aside, never thrown away)
                os.replace(path, path + ".broken")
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

    def save(self, snapshot=None):
        snapshot = snapshot if snapshot is not None else self.get()
        os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(snapshot, f, indent=2)
        os.replace(tmp, self.path)


def web_file(rel):
    """Path on disk for a URL path: the teams' logos (logos/...), else the web
    folder. Paths that climb out are refused."""
    rel = rel.replace("\\", "/").lstrip("/")
    base = WEB_DIR
    if rel.startswith("logos/"):
        base, rel = LOGO_DIR, rel[len("logos/"):]
    path = os.path.normpath(os.path.join(base, rel))
    if not path.startswith(os.path.normpath(base) + os.sep) or not os.path.isfile(path):
        return None
    return path
