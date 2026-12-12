"""Show health: what the GFX Engine can check before a show goes live
(SCC Broadcast Engine's Show health page asks /api/health).

Each check is {"id", "group", "title", "status", "detail", "fix"}:
  status  "ok", "warn" (it works, but look at it), "bad" (fix before air) or
          "off" (not used tonight)
  fix     {"label", "route"}: where the app's page sends the "Fix it" button
          (a route of the app's top bar, e.g. "engine/global").

Only reads: nothing here changes a workspace, a team or a setting.
"""

import os
import re
import threading
import time

# --- who is watching the outputs (OBS browser sources and the like) ------------
# The /api/stream connections open now: every output page has one. The
# browser source in OBS says "OBS/<version>" in its user agent.

_watchers = {}
_watch_lock = threading.Lock()


def watch_open(handler):
    """A /api/stream connection opened (handler: the engine's request handler)."""
    h = handler.headers
    key = id(handler)
    with _watch_lock:
        _watchers[key] = {"ua": h.get("User-Agent") or "", "page": h.get("Referer") or "",
                          "ip": handler.client_address[0], "since": time.time()}
    return key


def watch_close(key):
    with _watch_lock:
        _watchers.pop(key, None)


def kind_of_watcher(w):
    """'obs', 'vmix', 'monitor' (Control's own Preview/Program), 'control' (a
    control panel) or 'browser' (an output in any other browser)."""
    ua, page = w.get("ua") or "", w.get("page") or ""
    if "/output" not in page:
        return "control"
    if "monitor=1" in page:
        return "monitor"
    if re.search(r"\bOBS/\d", ua):
        return "obs"
    if "vmix" in ua.lower():
        return "vmix"
    return "browser"


def outputs_watching():
    with _watch_lock:
        ws = list(_watchers.values())
    out = {"obs": [], "vmix": [], "browser": []}
    for w in ws:
        k = kind_of_watcher(w)
        if k in out:
            out[k].append({"ip": w["ip"], "since": round(time.time() - w["since"])})
    return out


# --- fonts ---------------------------------------------------------------------
# The same matching as the outputs' runtime.js (GFX.fontFor / GFX.hasFont): a
# font is there when it's an added font, an Adobe font, one installed on this
# PC or one the engine comes with; else it's drawn in a stand-in.

BUILTIN = ["Inter", "Montserrat", "Barlow Condensed", "Bebas Neue", "Anton", "Permanent Marker", "Vazirmatn", "Open Sauce One"]
STANDINS = [
    (r"gotham", "Montserrat"), (r"(trade.?gothic|tradegothic)", "Barlow Condensed"), (r"vazirmatn", "Vazirmatn"),
    (r"open.?sauce", "Open Sauce One"), (r"anton", "Anton"), (r"brick", "Permanent Marker"),
    (r"redzone|carbon|bebas|impact|oswald", "Bebas Neue"), (r"barlow.?condensed", "Barlow Condensed"),
    (r"bio.?sans", "Montserrat"), (r"neographik", "Montserrat"), (r"bourgeois", "Barlow Condensed"),
    (r"dharma.?gothic", "Bebas Neue"), (r"(helvetica|arial|roboto|sf.?pro|segoe).*(black|heavy|bold)", "Inter"),
]


def _key(s):
    return re.sub(r"[^a-z0-9]", "", str(s or "").lower())


def font_names(fonts):
    """(names as typed, lower case; Adobe names, squashed) the outputs can draw."""
    low, adobe = {b.lower() for b in BUILTIN}, set()
    for f in fonts or ():
        names = [f.get("postscript"), f.get("family"), *(f.get("aliases") or [])]
        if f.get("adobe"):
            if (f.get("local") or (f.get("kit") or {}).get("family")):
                adobe.update(_key(n) for n in names if n)
            continue
        low.update(str(n).lower() for n in names if n)
    return low, adobe


def font_state(name, low, adobe):
    """"ok", or the stand-in's name, or None (missing: drawn in Inter)."""
    if not name:
        return "ok"
    if name.lower() in low or _key(name) in adobe or name in BUILTIN:
        return "ok"
    for pat, fam in STANDINS:
        if re.search(pat, name, re.I):
            # (Anton-Regular, OpenSauceOne-Bold...: the engine's own copy of that very font)
            return "ok" if _key(name).startswith(_key(fam)) else fam
    return None


def fonts_used(project):
    """{font name: [graphic names]} for every text layer of every graphic."""
    used = {}
    for comp in (project or {}).get("compositions") or []:
        for layer in comp.get("layers") or []:
            if not isinstance(layer, dict) or not layer.get("visible", True):
                continue
            f = layer.get("font")
            if isinstance(f, str) and f.strip() and layer.get("type", "text") == "text":
                names = used.setdefault(f.strip(), [])
                if comp.get("name") not in names:
                    names.append(comp.get("name") or "Untitled")
    return used


def _list(names, n=3):
    names = [x for x in names if x]
    return ", ".join(names[:n]) + (f" and {len(names) - n} more" if len(names) > n else "")


GAME_NAMES = {"valorant": "VALORANT", "val": "VALORANT", "lol": "League", "league": "League", "cod": "Call of Duty",
              "rl": "Rocket League", "rocketleague": "Rocket League", "r6": "R6 Siege", "ow": "Overwatch",
              "overwatch": "Overwatch", "smash": "Smash"}


# --- the checks ----------------------------------------------------------------

def check(status, cid, group, title, detail="", fix=None):
    out = {"id": cid, "group": group, "title": title, "status": status, "detail": detail}
    if fix:
        out["fix"] = {"label": fix[0], "route": fix[1]}
    return out


def file_there(engine, rel, web_dir):
    """Does a logo's address lead to a file (assets/, library/, the engine's own)?"""
    rel = str(rel or "").strip()
    if not rel:
        return False
    if rel.startswith(("http:", "https:", "data:")):
        return True
    rel = rel.lstrip("/")
    try:
        if rel.startswith(("assets/", "library/")):
            full = engine.assets.path_of(rel)
            return bool(full and os.path.isfile(full))
    except Exception:
        return False
    full = os.path.normpath(os.path.join(web_dir, rel))
    return full.startswith(os.path.normpath(web_dir) + os.sep) and os.path.isfile(full)


def report(engine, web_dir, protocol=None):
    """Every check, in the order the page shows them."""
    project = engine.ws.snapshot()
    g = engine._clean_global()
    out = []

    # Match and teams
    left, right = g.get("left") or {}, g.get("right") or {}
    names = [t.get("name", "").strip() for t in (left, right)]
    if all(names):
        out.append(check("ok", "teams", "Match", "Teams", f"{names[0]} vs {names[1]}", ("Global", "engine/global")))
    else:
        side = "Both teams have" if not any(names) else ("The left team has" if not names[0] else "The right team has")
        out.append(check("bad", "teams", "Match", "Teams", f"{side} no name", ("Fill in Global", "engine/global")))
    missing = [t.get("name") or ("Left" if i == 0 else "Right") for i, t in enumerate((left, right))
               if not file_there(engine, t.get("logo"), web_dir)]
    out.append(check("warn" if missing else "ok", "logos", "Match", "Team logos",
                     f"No logo for {' and '.join(missing)}" if missing else "Both logos found",
                     ("Pick logos", "engine/global")))
    if g.get("event") or g.get("stage"):
        out.append(check("ok", "event", "Match", "Event and stage",
                         " · ".join(x for x in (g.get("event"), g.get("stage"), f"Best of {g.get('best_of')}") if x),
                         ("Global", "engine/global")))
    else:
        out.append(check("warn", "event", "Match", "Event and stage", "Not filled in (graphics show it blank)",
                         ("Fill in Global", "engine/global")))

    t = _tournaments(engine, project)
    cur = next((x for x in t.get("tournaments") or [] if x.get("id") == t.get("active")), None)
    if cur and cur.get("name"):
        out.append(check("ok", "tournament", "Match", "Tournament", cur["name"], ("Tournament", "engine/tournament")))
    else:
        out.append(check("warn", "tournament", "Match", "Tournament", "None picked (brackets and standings are empty)",
                         ("Pick a tournament", "engine/tournament")))

    # Graphics: fonts and sponsors
    try:
        low, adobe = font_names(engine._fonts())
    except Exception:
        low, adobe = {b.lower() for b in BUILTIN}, set()
    used = fonts_used(project)
    lost, stand = [], []
    for name, comps in sorted(used.items()):
        st = font_state(name, low, adobe)
        if st is None:
            lost.append((name, comps))
        elif st != "ok":
            stand.append((name, st, comps))
    if lost:
        out.append(check("bad", "fonts", "Graphics", "Fonts",
                         "Missing: " + "; ".join(f"{n} ({_list(c, 2)})" for n, c in lost[:4]) +
                         (f"; {len(lost) - 4} more" if len(lost) > 4 else "") + ". Install on this PC or add in Assets.",
                         ("Add fonts", "engine/assets")))
        out[-1]["items"] = [{"name": n, "graphics": c} for n, c in lost]
    if stand:
        out.append(check("warn", "fonts_standin", "Graphics", "Fonts with a stand-in",
                         "; ".join(f"{n} shows as {s}" for n, s, _ in stand[:3]) +
                         (f"; {len(stand) - 3} more" if len(stand) > 3 else "") + ". Install the real fonts for the exact look.",
                         ("Add fonts", "engine/assets")))
        out[-1]["items"] = [{"name": n, "standin": s, "graphics": c} for n, s, c in stand]
    if not lost and not stand:
        out.append(check("ok", "fonts", "Graphics", "Fonts", f"All {len(used)} fonts the graphics use are installed",
                         ("Assets", "engine/assets")))

    sponsors = [s for s in g.get("sponsors") or [] if isinstance(s, dict)]
    gone = [os.path.basename(str(s.get("logo") or "")) or "(empty)" for s in sponsors
            if not file_there(engine, s.get("logo"), web_dir)]
    if not sponsors:
        out.append(check("warn", "sponsors", "Graphics", "Sponsor logos", "None added (sponsor spots stay empty)",
                         ("Add sponsors", "engine/global")))
    elif gone:
        out.append(check("bad", "sponsors", "Graphics", "Sponsor logos",
                         f"{len(gone)} of {len(sponsors)} can't be found: {_list(gone)}", ("Sponsors", "engine/global")))
    else:
        out.append(check("ok", "sponsors", "Graphics", "Sponsor logos", f"{len(sponsors)} loaded", ("Sponsors", "engine/global")))

    # Outputs: who shows the engine's graphics
    w = outputs_watching()
    if w["obs"]:
        ips = sorted({x["ip"] for x in w["obs"]})
        out.append(check("ok", "obs", "Outputs", "OBS browser sources",
                         f"{len(w['obs'])} connected" + (f" from {', '.join(ips)}" if ips != ["127.0.0.1"] else ""),
                         ("Outputs", "engine/outputs")))
    elif w["vmix"] or w["browser"]:
        n = len(w["vmix"]) + len(w["browser"])
        out.append(check("ok", "obs", "Outputs", "Outputs", f"{n} output page{'s' if n != 1 else ''} open (vMix or a browser), none in OBS",
                         ("Outputs", "engine/outputs")))
    else:
        out.append(check("bad", "obs", "Outputs", "OBS browser sources",
                         "No OBS browser source is showing the engine's output (OBS closed, or its source points elsewhere)",
                         ("Copy the OBS links", "engine/outputs")))

    # The game HUDs sending this engine data (on this PC or others)
    feeds = getattr(engine, "feeds", {}) or {}
    now = time.time()
    for name, f in sorted(feeds.items()):
        age = now - f.get("at", 0)
        game = f.get("game") or name
        where = f.get("from") or ""
        if age > 600:
            continue    # (a HUD from an earlier show)
        if protocol is not None and f.get("protocol", protocol) != protocol:
            st, detail = "warn", "runs a different SCC Broadcast Engine version"
        elif f.get("hud") and f["hud"].get("remote") and not f["hud"].get("network"):
            st, detail = "bad", "its PC doesn't let other PCs read it (Settings > Network there)"
        elif age > 15:
            st, detail = "warn", f"last sent {int(age)} s ago"
        else:
            st, detail = "ok", "Sending" + (f" from {where}" if where and where != "127.0.0.1" else " (this PC)")
        title = GAME_NAMES.get(str(game).lower(), str(game).title() or name)
        out.append(check(st, "feed:" + name, "HUDs sending data", f"{title} HUD", detail, ("Data sources", "engine/data")))
    return out


def _tournaments(engine, project):
    from . import globalcfg, tournaments
    import copy
    try:
        return tournaments.summary(tournaments.clean(copy.deepcopy(project.get("tournaments")),
                                                     globalcfg.clean(project.get("global"))))
    except Exception:
        return {}
