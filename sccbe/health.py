"""Show health (the top bar's Show health page): one list of what to check
before going live, each green, amber or red with a "Fix it" that opens the
right page.

  - The GFX Engine's own checks (/api/health on the engine this PC uses, its
    own or the Control PC's): teams, logos, event, tournament, the fonts the
    graphics use, sponsor logos, OBS browser sources, the HUDs sending data.
  - Each game HUD switched on here: running, its client picked, its reader
    reading (VALORANT/CoD/R6 off the screen, RL's Stats API, League's Live
    Client API, Overwatch's scoreboard), linked to the GFX Engine, cam links.
  - OBS open on this PC, Multistream's relay (OBS's stream coming in, keys).

Only asks: nothing here changes a setting. The page asks every few seconds
while it's open, and never otherwise.
"""

import json
import time
import urllib.request

from . import parts as P

try:
    import psutil
except Exception:
    psutil = None

OBS = {"obs64.exe", "obs32.exe", "obs.exe", "obs"}
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))
STALE = 20          # a reader that read nothing for this long is looked at


def check(status, cid, group, title, detail="", fix=None, **extra):
    out = {"id": cid, "group": group, "title": title, "status": status, "detail": detail, **extra}
    if fix:
        out["fix"] = {"label": fix[0], "route": fix[1]}
    return out


def get(port, path, timeout=1.5):
    with _OPENER.open(f"http://127.0.0.1:{port}{path}", timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8") or "{}")


# --- each game's reader --------------------------------------------------------
# (status, what it says) from the HUD's /api/state. Before a show the game may
# not be open yet: a reader waiting for it is amber, not red.

def _role(state):
    return state.get("role") if "role" in state else (state.get("app") or {}).get("role")


def reader_val(s):
    app = s.get("app") or {}
    r = app.get("reader") or {}
    if app.get("mode") == "demo":
        return "warn", "Playing the demo match, not the game"
    if not r.get("available", True):
        return "bad", r.get("status") or "The screen reader can't run on this PC"
    if not r.get("enabled"):
        return "bad", "The screen reader is switched off"
    st = r.get("status") or ""
    if st != "reading":
        return "warn", st[:1].upper() + st[1:] if st else "Waiting for VALORANT"
    hl = r.get("health") or {}
    if hl.get("warn"):
        return "warn", hl.get("line") or "Reading, with problems"
    age = r.get("age")
    if age is not None and age > STALE:
        return "warn", f"Nothing read for {int(age)} s"
    return "ok", "Reading the spectator screen" + (f" (full read {hl['read_s']} s)" if hl.get("read_s") else "")


def _scanner(sc, game):
    if sc.get("demo"):
        return "warn", "Playing the demo, not the game"
    st = sc.get("status") or ""
    low = st.lower()
    if not st:
        return "warn", f"Waiting for {game}"
    if "needs windows" in low or "error" in low or "failed" in low:
        return "bad", st
    if "looking for" in low or "minimised" in low or "no screens" in low:
        return "warn", st
    fps = sc.get("fps")
    return "ok", st + (f" · {fps:g} reads/s" if isinstance(fps, (int, float)) and fps else "")


def reader_cod(s):
    return _scanner(s.get("scanner") or {}, "Call of Duty")


def reader_r6(s):
    return _scanner(s.get("scanner") or {}, "Rainbow Six Siege")


def reader_rl(s):
    app = s.get("app") or {}
    src = app.get("source")
    stats = app.get("stats") or {}
    if src == "demo":
        return "warn", "Playing the demo, not the game"
    if src == "observer":
        return "ok", "Getting the match from the Observer PC"
    if src == "game":
        age = stats.get("age")
        return "ok", "Connected to Rocket League's Stats API" + (f" (last message {age:g} s ago)" if age is not None and age > 5 else "")
    err = stats.get("error") or ""
    return "warn", "Not connected to Rocket League's Stats API" + (f": {err}" if err else " (is the game open with the Stats API on?)")


def reader_lol(s):
    app = s.get("app") or {}
    if app.get("mode") == "demo":
        return "warn", "Playing the demo game, not the live one"
    if (s.get("detail") or {}).get("connected"):
        return "ok", "Reading the live game (Live Client API)"
    return "warn", "No live game yet (the League client isn't spectating a game)"


def reader_ow(s):
    sr = s.get("screen_read") or {}
    st = sr.get("status") or "Off"
    if st.lower() == "off":
        return "warn", "The scoreboard reader is off (scores are typed in)"
    age = sr.get("age")
    return "ok", st + (f" (read {int(age)} s ago)" if age else "")


READERS = {"val": reader_val, "cod": reader_cod, "r6": reader_r6, "rl": reader_rl, "lol": reader_lol, "ow": reader_ow}


def cams_check(key, s):
    """Cam links typed for the players (VAL, CoD, R6): (status, text) or None."""
    if key == "val":
        cfg, cams = s.get("config") or {}, s.get("cams") or {}
        links, pubs = cams.get("links") or [], cams.get("publishers") or []
    elif key in ("cod", "r6"):
        cfg, links, pubs = s.get("config") or {}, s.get("links") or [], s.get("cams") or []
    else:
        return None
    if not (cfg.get("cams") or {}).get("enabled", True):
        return "off", "Cams are switched off"
    links = [c for c in links if isinstance(c, dict) and not c.get("hidden")]
    good = [c for c in links if c.get("link")]
    broken = [c.get("riot_id") or c.get("name") or "?" for c in links if not c.get("link")]
    live = [c for c in pubs if isinstance(c, dict) and not c.get("hidden")]
    if not good and not live:
        return "warn", "No cam links yet: paste each player's VDO.Ninja link"
    if broken:
        return "warn", f"{len(good)} linked; not a web address for {', '.join(broken[:3])}"
    unmatched = [c for c in good if not c.get("player")]
    text = f"{len(good)} cam link{'s' if len(good) != 1 else ''}" + (f", {len(live)} player cam{'s' if len(live) != 1 else ''} connected" if live else "")
    if unmatched and any(c.get("player") for c in good):
        text += f" ({len(unmatched)} not matched to a player in this match)"
    return "ok", text


def game_checks(p):
    """The checks for one game HUD switched on here."""
    group, short = p.title, p.title
    route = p.key
    if p.status == "error":
        return [check("bad", p.key + ":run", group, "Running", p.error or "Didn't start", ("Try again", route))]
    if p.status in ("starting", "stopping", "off"):
        return [check("warn", p.key + ":run", group, "Running", {"starting": "Starting…", "stopping": "Stopping…"}.get(p.status, "Off"),
                      ("Open", route))]
    out = []
    try:
        s = get(p.port, "/api/state")
    except Exception as e:
        return [check("bad", p.key + ":run", group, "Running", f"Not answering on port {p.port} ({getattr(e, 'reason', e)})",
                      ("Open", route))]
    role = _role(s)
    if role is None and p.key != "smash":
        # (nothing reads or links until a client is picked)
        return [check("bad", p.key + ":role", group, "Client picked", "Still on the start screen: pick GFX Controller or Observer Client",
                      ("Pick one", route))]
    elif role == "observer":
        out.append(check("ok", p.key + ":role", group, "Client picked", "Observer Client (the GFX PC reads the game)", ("Open", route)))
    fn = READERS.get(p.key)
    if fn and role != "observer":
        try:
            st, text = fn(s)
        except Exception as e:
            st, text = "warn", f"Couldn't tell ({e})"
        out.append(check(st, p.key + ":reader", group, "Reader", text, ("Open " + short, route)))
    try:
        e = get(p.port, "/api/engine")
    except Exception:
        e = None
    if e is not None:
        if e.get("connected"):
            out.append(check("ok", p.key + ":engine", group, "Linked to the GFX Engine", e.get("name") or e.get("url") or "", ("Open", route)))
        elif e.get("key_needed"):
            out.append(check("bad", p.key + ":engine", group, "Linked to the GFX Engine", "The engine wants its pairing code", ("Enter it", route)))
        else:
            why = e.get("warning") or e.get("error") or ("Looking for it…" if e.get("scanning") else
                                                          "Not connected: press Connect on the HUD's GFX Engine card")
            out.append(check("bad" if role != "observer" else "warn", p.key + ":engine", group, "Linked to the GFX Engine", why,
                             ("Connect", route)))
    cams = cams_check(p.key, s) if role != "observer" else None
    if cams:
        out.append(check(cams[0], p.key + ":cams", group, "Cams", cams[1], ("Cam links", route)))
    return out


# --- OBS and Multistream on this PC --------------------------------------------

_obs_seen = [0.0, None]


def obs_running():
    """True/False, or None without psutil (looked for at most every 10 s)."""
    if psutil is None:
        return None
    if time.monotonic() - _obs_seen[0] > 10:
        found = False
        try:
            for proc in psutil.process_iter(["name"]):
                if (proc.info.get("name") or "").lower() in OBS:
                    found = True
                    break
        except Exception:
            pass
        _obs_seen[:] = [time.monotonic(), found]
    return _obs_seen[1]


def stream_checks(p):
    group = "Multistream"
    if p.status != "on":
        return [check("bad" if p.status == "error" else "warn", "stream:run", group, "Running", p.error or p.status.title(), ("Open", "stream"))]
    try:
        s = get(p.port, "/api/state")
    except Exception as e:
        return [check("bad", "stream:run", group, "Running", f"Not answering ({getattr(e, 'reason', e)})", ("Open", "stream"))]
    out = []
    ing = (s.get("relay") or {}).get("ingest") or {}
    st = ing.get("status")
    if st == "live":
        out.append(check("ok", "stream:ingest", group, "OBS stream coming in", f"{round((ing.get('kbps') or 0) / 1000, 1)} Mbps",
                         ("Open", "stream")))
    elif st == "error":
        out.append(check("bad", "stream:ingest", group, "Relay", ing.get("error") or "The relay stopped", ("Open", "stream")))
    else:
        out.append(check("warn", "stream:ingest", group, "OBS stream coming in",
                         f"Waiting: in OBS, stream to {ing.get('server') or 'the relay'} (key {ing.get('key') or 'main'})", ("Open", "stream")))
    dests = [d for d in s.get("destinations") or [] if d.get("enabled")]
    missing = [d.get("name") or d.get("platform") for d in dests if d.get("missing")]
    if not dests:
        out.append(check("warn", "stream:dest", group, "Platforms", "None switched on", ("Add stream keys", "stream")))
    elif missing:
        out.append(check("bad", "stream:dest", group, "Platforms", f"Missing a stream key or server: {', '.join(missing)}", ("Add stream keys", "stream")))
    else:
        out.append(check("ok", "stream:dest", group, "Platforms", ", ".join(d.get("name") or d.get("platform") for d in dests), ("Open", "stream")))
    return out


# --- everything ----------------------------------------------------------------

def report(shell):
    settings = shell.settings.get()
    on = settings.get("parts") or {}
    out = []

    # The GFX Engine (this PC's or the Control PC's)
    base, remote = shell.engine_base()
    where = "the Control PC's" if remote else "this PC's"
    if not base:
        out.append(check("bad", "engine", "GFX Engine", "GFX Engine", "None: switch it on here, or set the Control PC in Settings",
                         ("Settings", "settings")))
    else:
        try:
            reply = shell.engine_call("/api/health", timeout=4)
            out.append(check("ok", "engine", "GFX Engine", "GFX Engine", f"Answering ({where}, {base.split('//')[-1]})",
                             ("Open Control", "engine/control")))
            for c in reply.get("checks") or []:
                c = dict(c)
                c["group"] = {"Match": "Match & teams"}.get(c.get("group"), c.get("group"))
                out.append(c)
        except ValueError as e:
            msg = str(e)
            if "404" in msg or msg.lower() == "not found":
                out.append(check("warn", "engine", "GFX Engine", "GFX Engine", f"{where.capitalize()} engine is an older version "
                                 "without Show health: update SCC Broadcast Engine there", ("Updates", "settings/updates")))
            else:
                out.append(check("bad", "engine", "GFX Engine", "GFX Engine", msg, ("Settings", "settings")))

    # OBS on this PC (the Control or Stream PC)
    if on.get("engine") or on.get("stream"):
        running = obs_running()
        if running is not None:
            out.append(check("ok" if running else "warn", "obs:pc", "Outputs", "OBS on this PC",
                             "Open" if running else "Not open on this PC (fine if OBS runs on another PC)"))

    # Each game HUD switched on here
    for p in shell.parts:
        if p.kind == "game" and (on.get(p.key) or p.status not in ("off",)):
            out.extend(game_checks(p))
    stream = P.BY_KEY.get("stream")
    if stream and (on.get("stream") or stream.status != "off"):
        out.extend(stream_checks(stream))

    counts = {k: sum(1 for c in out if c.get("status") == k) for k in ("ok", "warn", "bad", "off")}
    return {"checks": out, "counts": counts, "at": time.time(),
            "ready": counts["bad"] == 0}
