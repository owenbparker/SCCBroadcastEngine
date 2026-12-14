"""Map bans and picks for Rainbow Six Siege: the BLAST R6 veto for a best of
1, 3 or 5, and what the map bans graphic (/map-bans) and the top bar's map
strip show.

The veto is BLAST R6's (Global Rulebook, Season 2026, 5.1.3.2), with one
change of ours: the best of 5 opens with four bans before the first pick,
like the best of 3.

    Bo1   A ban, B ban, A ban, B ban, A ban, B ban, A ban, B pick
    Bo3   A ban, B ban, A ban, B ban, A pick, B pick, A ban, B ban, decider
    Bo5   A ban, B ban, A ban, B ban, A pick, B pick, A pick, B pick, decider
          (BLAST's single elimination Bo5 is A ban, B ban, A pick, B pick,
          A ban, B ban, A pick, B pick, decider)

Side selection: the team that didn't pick a map picks the side on it; the
team that picked it picks the side for overtime. The decider's side goes to
the team with the better round difference in the series (set on the page).

The pool is Ubisoft's Pro maps since the Operation Split Fire mid-season
update (October 15th, 2026), the maps played at the BLAST R6 Major Osaka.
Map art: Ubisoft's own pictures (web/mapbans/maps), or one added on the Map
bans page (data/r6hud/maps).

The control panel keeps it in config["map_bans"]:
    pool        the maps that can be banned or picked (None: the current pool)
    custom      maps added by hand (any name)
    team_a      "left" or "right": Team A, who bans first
    bo1, bo3, bo5   {"steps": [{"map", "side"}], "decider_side_team": "A"/"B"}
                each step's map in order; "side" ("attack" / "defence") on
                the picks and the decider: the side the team choosing it
                starts on
    results     {"<map n>": {"left": rounds, "right": rounds, "winner": side}}
    picks       {"<map n>": {"map": name, "by": "left"/"right"/"decider"}}: set
                by hand on the Maps played list (the top bar's maps); either
                one left out (or "") follows the veto
    tournament_logo   the GFX Engine's Global tournament logo (logos/...)
"""

import base64
import os
import re

from .config import DATA_DIR, WEB_DIR
from .enginelink import tournament_logo_of

# Every 5v5 map a pool can have (Ubisoft's maps page).
ALL_MAPS = ["Bank", "Border", "Calypso Casino", "Chalet", "Clubhouse", "Coastline", "Consulate", "Fortress",
            "Kafe Dostoyevsky", "Kanal", "Lair", "Nighthaven Labs", "Oregon", "Outback", "Villa"]
# The Pro maps since October 15th, 2026 (the BLAST R6 competitive pool).
CURRENT_POOL = ["Bank", "Border", "Chalet", "Clubhouse", "Fortress", "Kafe Dostoyevsky", "Lair", "Nighthaven Labs", "Villa"]
SHORT = {"Kafe Dostoyevsky": "Kafe", "Nighthaven Labs": "Nighthaven", "Calypso Casino": "Casino"}

FORMATS = (1, 3, 5)
# (action, whose turn, the map number it decides)
ORDER = {
    1: [("ban", "A", None), ("ban", "B", None), ("ban", "A", None), ("ban", "B", None), ("ban", "A", None),
        ("ban", "B", None), ("ban", "A", None), ("pick", "B", 1)],
    3: [("ban", "A", None), ("ban", "B", None), ("ban", "A", None), ("ban", "B", None), ("pick", "A", 1),
        ("pick", "B", 2), ("ban", "A", None), ("ban", "B", None), ("decider", None, 3)],
    5: [("ban", "A", None), ("ban", "B", None), ("ban", "A", None), ("ban", "B", None), ("pick", "A", 1),
        ("pick", "B", 2), ("pick", "A", 3), ("pick", "B", 4), ("decider", None, 5)],
}

ART_DIR = os.path.join(DATA_DIR, "maps")                 # added on the Map bans page
BUILTIN_ART_DIR = os.path.join(WEB_DIR, "mapbans", "maps")
ART_EXTS = (".png", ".jpg", ".jpeg", ".webp")


def fmt(bo):
    """1, 3 or 5 (a best of 2 or 7 has no BLAST veto of its own: the nearest)."""
    try:
        n = int(str(bo).lower().lstrip("bo") or 3)
    except ValueError:
        n = 3
    return 1 if n <= 1 else 3 if n <= 3 else 5


def clean_name(name):
    return re.sub(r"[^\w .'&-]+", "", str(name or "")).strip()[:40]


def all_maps(cfg):
    """Every map that can go in the pool: Siege's and the ones added by hand."""
    out = list(ALL_MAPS)
    for m in (cfg.get("map_bans") or {}).get("custom") or []:
        m = clean_name(m)
        if m and m.lower() not in {x.lower() for x in out}:
            out.append(m)
    return out


def pool(cfg):
    saved = (cfg.get("map_bans") or {}).get("pool")
    known = all_maps(cfg)
    if isinstance(saved, list):
        return [m for m in known if m in saved]
    return list(CURRENT_POOL)


def team_a(cfg):
    return "right" if (cfg.get("map_bans") or {}).get("team_a") == "right" else "left"


def other(side):
    return "right" if side == "left" else "left"


def steps(cfg, bo):
    """The veto's steps, filled in: who, what, the map, the map number it
    decides, who picks the side on it (and the side they picked), who picks
    the overtime side. The decider is the one map left in the pool once the
    others are banned and picked (or the one set by hand)."""
    n = fmt(bo)
    a = team_a(cfg)
    who = {"A": a, "B": other(a)}
    saved_fmt = (cfg.get("map_bans") or {}).get(f"bo{n}") or {}
    saved = saved_fmt.get("steps") or []
    decider_side = who["B" if saved_fmt.get("decider_side_team") == "B" else "A"]
    known = set(all_maps(cfg))
    out = []
    for i, (action, turn, map_n) in enumerate(ORDER[n]):
        s = saved[i] if i < len(saved) and isinstance(saved[i], dict) else {}
        team = who[turn] if turn else None
        side_team = other(team) if action == "pick" else decider_side if action == "decider" else None
        side = s.get("side") if s.get("side") in ("attack", "defence") and side_team else ""
        out.append({"n": i + 1, "action": action, "team": team, "map": s.get("map") if s.get("map") in known else "",
                    "map_n": map_n, "side_team": side_team, "side": side,
                    "ot_team": other(side_team) if side_team else None})
    last = out[-1]
    if last["action"] in ("decider", "pick") and not last["map"]:
        used = {s["map"] for s in out[:-1] if s["map"]}
        left = [m for m in pool(cfg) if m not in used]
        if len(left) == 1 and (last["action"] == "decider" or n == 1):
            last["map"] = left[0]
            last["auto"] = True
    return out


def _score(v):
    if v in (None, ""):
        return None
    try:
        return max(0, int(v))
    except (TypeError, ValueError):
        return None


def maps(cfg, bo):
    """The series, map by map: the map, who picked it, its result, and who
    starts on which side ({"left": "attack"...} once the side is picked)."""
    n = fmt(bo)
    results = (cfg.get("map_bans") or {}).get("results") or {}
    picks = (cfg.get("map_bans") or {}).get("picks") or {}
    known = set(all_maps(cfg))
    by_map = {s["map_n"]: s for s in steps(cfg, n) if s["map_n"]}
    out = []
    for i in range(1, n + 1):
        st = by_map.get(i) or {}
        r = results.get(str(i)) or {}
        score = {side: _score(r.get(side)) for side in ("left", "right")}
        winner = r.get("winner") if r.get("winner") in ("left", "right") else None
        if not winner and score["left"] is not None and score["right"] is not None and score["left"] != score["right"]:
            winner = "left" if score["left"] > score["right"] else "right"
        start = None
        if st.get("side") and st.get("side_team"):
            start = {st["side_team"]: st["side"], other(st["side_team"]): "defence" if st["side"] == "attack" else "attack"}
        # Set by hand (Maps played): the map, and who picked it (or the decider).
        p = picks.get(str(i)) if isinstance(picks.get(str(i)), dict) else {}
        name = p.get("map") if p.get("map") in known else st.get("map") or ""
        picked_by = st.get("team") if st.get("action") == "pick" else None
        decider = st.get("action") == "decider"
        if p.get("by") in ("left", "right"):
            picked_by, decider = p["by"], False
        elif p.get("by") == "decider":
            picked_by, decider = None, True
        out.append({"n": i, "map": name, "short": SHORT.get(name, name),
                    "picked_by": picked_by, "decider": decider, "score": score, "winner": winner, "done": bool(winner),
                    "start": start, "side_team": st.get("side_team"), "ot_team": st.get("ot_team"),
                    "set_map": name if p.get("map") in known else "", "set_by": p.get("by") or "",
                    "veto_map": st.get("map") or "",
                    "veto_by": st.get("team") if st.get("action") == "pick" else "decider" if st.get("action") == "decider" else ""})
    return out


def current(cfg, bo):
    """The map being played: the first one without a winner (None once all are)."""
    return next((m for m in maps(cfg, bo) if not m["done"]), None)


def view(cfg, bo, primary="#E4002B", secondary="#120C0F"):
    """What the graphics show."""
    n = fmt(bo)
    match = cfg.get("match") or {}
    teams = {side: {k: (match.get(side) or {}).get(k) or "" for k in ("name", "tricode", "logo", "color")}
             for side in ("left", "right")}
    st = steps(cfg, n)
    ms = maps(cfg, n)
    for x in st + ms:
        x["art"] = art_url(x["map"]) if x["map"] else ""
    cur = next((m["n"] for m in ms if not m["done"]), None)
    return {"format": n, "teams": teams, "team_a": team_a(cfg), "steps": st, "maps": ms, "current": cur,
            "primary": primary, "secondary": secondary, "tournament_logo": tournament_logo_of(cfg.get("map_bans"), "square")}


def panel(cfg):
    """What the control panel's Map bans page needs."""
    return {"maps": all_maps(cfg), "current_pool": CURRENT_POOL, "pool": pool(cfg), "team_a": team_a(cfg),
            "art": {m: art_url(m) for m in all_maps(cfg) if art_path(m)},
            "own_art": [m for m in all_maps(cfg) if _find(ART_DIR, m)],
            "bo1": steps(cfg, 1), "bo3": steps(cfg, 3), "bo5": steps(cfg, 5),
            "maps1": maps(cfg, 1), "maps3": maps(cfg, 3), "maps5": maps(cfg, 5),
            "decider_side_team": {f"bo{n}": ((cfg.get("map_bans") or {}).get(f"bo{n}") or {}).get("decider_side_team") or "A"
                                  for n in FORMATS}}


# --- map art ------------------------------------------------------------------

def slug(name):
    return re.sub(r"[^a-z0-9]+", "-", str(name).lower()).strip("-")


def _find(folder, name):
    s = slug(name)
    if not s or not os.path.isdir(folder):
        return None
    for ext in ART_EXTS:
        p = os.path.join(folder, s + ext)
        if os.path.isfile(p):
            return p
    return None


def art_path(name):
    """The map's picture: one added here, else Ubisoft's that comes with the HUD."""
    return _find(ART_DIR, name) or _find(BUILTIN_ART_DIR, name)


def art_url(name):
    p = art_path(name)
    if not p:
        return ""
    return f"/map-art/{slug(name)}?v={int(os.path.getmtime(p))}"


def art_by_slug(s):
    s = slug(s)
    for folder in (ART_DIR, BUILTIN_ART_DIR):
        p = _find(folder, s)
        if p:
            return p
    return None


def save_art(name, data_url):
    """A picture for a map, from the control panel (a data: URL); "" takes the
    added one away (the HUD's own is used again)."""
    s = slug(clean_name(name))
    if not s:
        raise ValueError("which map?")
    os.makedirs(ART_DIR, exist_ok=True)
    if not data_url:
        for ext in ART_EXTS:
            p = os.path.join(ART_DIR, s + ext)
            if os.path.isfile(p):
                os.remove(p)
        return ""
    m = re.fullmatch(r"data:image/(png|jpeg|webp);base64,(.+)", data_url, re.S)
    if not m:
        raise ValueError("send the picture as a PNG, JPG or WebP image")
    ext = {"png": ".png", "jpeg": ".jpg", "webp": ".webp"}[m.group(1)]
    blob = base64.b64decode(m.group(2))
    tmp = os.path.join(ART_DIR, s + ext + ".tmp")
    with open(tmp, "wb") as f:
        f.write(blob)
    for e in ART_EXTS:   # (the old picture, in another format)
        old = os.path.join(ART_DIR, s + e)
        if e != ext and os.path.isfile(old):
            os.remove(old)
    os.replace(tmp, os.path.join(ART_DIR, s + ext))
    return art_url(name)
