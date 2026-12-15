"""The VALORANT map bans, as a data source for any graphic: the vetoes set
on the VALORANT HUD's Map Bans page (Control > VALORANT), sent here with the
HUD's data, become the "VALORANT map bans" table, so a board made in Composer
(not only the HUD's own Map bans page) can show them:

    {{VALORANT map bans!Step 1 map}}       each step of the veto, in order (1-7)
    {{VALORANT map bans!Ban 2 team logo}}  the bans only, in order
    {{VALORANT map bans!Pick 1 picture}}   the picks only, in order
    {{VALORANT map bans!Decider map}}      the last map left
    {{VALORANT map bans!Map 3 side}}       the maps played: picks, then the decider
    {{VALORANT map bans!Series map 1 score}}  the series' maps as played (Control >
        Series & maps): name, caps, picture, score ("13 - 11"), score left/right,
        winner (short), winner name, winner logo, won, next, label ("RUIN WIN" / "NEXT")

Each has: map, map caps, action (BAN / PICK / DECIDER), label ("BAN SCC",
"SCC PICK" or "DECIDER", with the team's short name), team, team short,
team logo, team colour (the team that banned or picked it), side (ATTACK /
DEFENCE), side team, side team short, side team logo (the team that chose
that side), picture (the map's art, from the HUD), and "1" or "" for shown
(a map's been chosen), ban, pick and decider - for a layer's visibility.

The veto shown is the one for Global's "Best of": Bo1 for a best of one,
Bo3 otherwise. Teams' names and logos are Global's (HUDs follow Global).
"""

import re
from urllib.parse import quote

TABLE = "VALORANT map bans"
FORMS = ("bo1", "bo3")
ACTIONS = ("ban", "pick", "decider")
SIDES = ("left", "right")
STEPS = 7
SUFFIXES = ("map", "map caps", "action", "label", "team", "team short", "team logo", "team colour", "side", "side team",
            "side team short", "side team logo", "picture", "shown", "ban", "pick", "decider")


def clean(raw):
    """What a HUD sent -> {"bo1": [step...], "bo3": [...], "team_a"}, or None."""
    if not isinstance(raw, dict):
        return None
    out = {"team_a": "right" if raw.get("team_a") == "right" else "left"}
    for form in FORMS:
        steps = []
        for s in (raw.get(form) or [])[:STEPS]:
            s = s if isinstance(s, dict) else {}
            steps.append({
                "action": s.get("action") if s.get("action") in ACTIONS else "ban",
                "team": s.get("team") if s.get("team") in SIDES else "",
                "map": re.sub(r"[^\w '\-]", "", str(s.get("map") or ""))[:30],
                "side": s.get("side") if s.get("side") in ("attack", "defence") else "",
                "side_team": s.get("side_team") if s.get("side_team") in SIDES else "",
            })
        out[form] = steps
    series = []
    for m in (raw.get("series") or [])[:5]:
        m = m if isinstance(m, dict) else {}
        sc = m.get("score") if isinstance(m.get("score"), dict) else {}
        series.append({"name": re.sub(r"[^\w '\-]", "", str(m.get("name") or ""))[:30],
                       "winner": m.get("winner") if m.get("winner") in SIDES else "",
                       "score": [_num(sc.get("left")), _num(sc.get("right"))]})
    out["series"] = series
    try:
        out["current"] = max(1, min(5, int(raw.get("current") or 1)))
    except (TypeError, ValueError):
        out["current"] = 1
    return out


def _num(v):
    return str(v) if isinstance(v, int) or (isinstance(v, str) and v.isdigit()) else ""


def art_url(base, name):
    return f"{base}/map-art/{quote(name)}" if base and name else ""


def _cells(step, g, base):
    team = g.get(step["team"]) or {} if step["team"] else {}
    side_team = g.get(step["side_team"]) or {} if step["side_team"] and step["side"] else {}
    chosen = bool(step["map"])
    return {
        "map": step["map"], "map caps": step["map"].upper(), "action": step["action"].upper(),
        "label": ("DECIDER" if step["action"] == "decider" else
                  f"{step['action'].upper()} {team.get('short', '')}".strip() if step["action"] == "ban" else
                  f"{team.get('short', '')} {step['action'].upper()}".strip()),
        "team": team.get("name", ""), "team short": team.get("short", ""), "team logo": team.get("logo", ""),
        "team colour": team.get("color", ""),
        "side": step["side"].upper(), "side team": side_team.get("name", ""),
        "side team short": side_team.get("short", ""), "side team logo": side_team.get("logo", ""),
        "picture": art_url(base, step["map"]), "shown": "1" if chosen else "",
        "ban": "1" if step["action"] == "ban" else "", "pick": "1" if step["action"] == "pick" else "",
        "decider": "1" if step["action"] == "decider" else "",
    }


def rows(feed, g):
    """The table: Field | Value. feed = {"map_bans": clean(), "base": the HUD's
    address} (or None: every field there, empty); g = Global's config."""
    data = (feed or {}).get("map_bans") or {}
    base = (feed or {}).get("base") or ""
    form = "bo1" if int(g.get("best_of") or 3) == 1 else "bo3"
    steps = list(data.get(form) or [])
    blank = {"action": "", "team": "", "map": "", "side": "", "side_team": ""}
    team_a = data.get("team_a") or "left"
    team_b = "right" if team_a == "left" else "left"
    out = [["Field", "Value"], ["Format", form.title()],
           ["Team A", (g.get(team_a) or {}).get("name", "")], ["Team A short", (g.get(team_a) or {}).get("short", "")],
           ["Team B", (g.get(team_b) or {}).get("name", "")], ["Team B short", (g.get(team_b) or {}).get("short", "")]]

    def add(label, step):
        cells = _cells(step, g, base) if step["action"] else {k: "" for k in SUFFIXES}
        out.extend([f"{label} {k}", cells[k]] for k in SUFFIXES)

    for i in range(STEPS):
        add(f"Step {i + 1}", steps[i] if i < len(steps) else blank)
    bans = [s for s in steps if s["action"] == "ban"]
    picks = [s for s in steps if s["action"] == "pick"]
    decider = next((s for s in steps if s["action"] == "decider"), blank)
    for i in range(6):
        add(f"Ban {i + 1}", bans[i] if i < len(bans) else blank)
    for i in range(2):
        add(f"Pick {i + 1}", picks[i] if i < len(picks) else blank)
    add("Decider", decider)
    played = picks + [decider]
    for i in range(3):
        add(f"Map {i + 1}", played[i] if i < len(played) else blank)
    # The series' maps as played (Control > Series & maps on the VALORANT HUD;
    # the veto's maps until they're set there).
    series = data.get("series") or []
    for i in range(5):
        m = series[i] if i < len(series) else {}
        name = m.get("name") or (played[i]["map"] if i < len(played) else "")
        won = m.get("winner") or ""
        team = g.get(won) or {} if won else {}
        score = m.get("score") or ["", ""]
        nxt = not won and bool(name) and i + 1 == data.get("current", 1)
        k = f"Series map {i + 1}"
        out.extend([[k, name], [f"{k} caps", name.upper()], [f"{k} picture", art_url(base, name)],
                    [f"{k} score", f"{score[0]} - {score[1]}" if score[0] and score[1] else ""],
                    [f"{k} score left", score[0]], [f"{k} score right", score[1]],
                    [f"{k} winner", team.get("short", "")], [f"{k} winner name", team.get("name", "")],
                    [f"{k} winner logo", team.get("logo", "")], [f"{k} won", "1" if won else ""],
                    [f"{k} next", "1" if nxt else ""],
                    [f"{k} label", f"{team.get('short', '')} WIN".strip() if won else ("NEXT" if nxt else "")]])
    return out
