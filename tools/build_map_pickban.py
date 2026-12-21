"""Builds "Map Pick-Ban (New)" into the engine's SCC graphics
(apps/gfxengine/starter), from owen's Figma file Map Pick-Ban new.fig.

    python tools/build_map_pickban.py "Map Pick-Ban new.fig"

A new graphic next to the map bans graphics there already (the VALORANT /
Siege / CoD HUDs' Map bans pages are not touched). The Figma frame has one
grouped pod per map; here each pod is one layer group, "Map 1" .. "Map 7"
from left to right, and every layer of a pod flies in together from below the
screen ("fly-up") and lands where the file put it. Each pod starts at its own
time after the Take (the Composer's "Timing" list, for the times of the
recorded pick/ban phase), and they all drop back down together on the way out.

Each pod's words and pictures are fields in Control: "Map N" (the map's name,
both the outlined and the solid one), "Map N action" (BAN / PICK / DECIDER),
"Map N picture", "Map N team logo", and on picks and the decider "Map N side"
(ATK / DEF) and "Map N side logo".

Run again after a change: the graphic is replaced, its older signature kept in
pack_history and it is in pack_new (every workspace made from the pack gets it
once). Needs zstandard (pip install zstandard).
"""

import json
import os
import re
import shutil
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STARTER = os.path.join(ROOT, "apps", "gfxengine", "starter")
sys.path.insert(0, os.path.join(ROOT, "apps", "gfxengine"))
sys.path.insert(0, ROOT)
from gfxengine import figimport  # noqa: E402
from gfxengine.figimport import import_fig  # noqa: E402
from gfxengine.pack import signature  # noqa: E402
from gfxengine.project import Workspace  # noqa: E402

NAME = "Map Pick-Ban (New)"
COMP_ID = "cmpbnew1"
FOLDER = f"assets/{NAME}"
# When each pod starts flying in, ms after the Take (owen changes these to the
# times of the recorded pick/ban phase in the Composer's Timing list).
STARTS = [0, 800, 1600, 2400, 3200, 4000, 4800]
FLY = {"type": "fly-up", "dur": 700, "delay": 0}
OUT = {"type": "fly-up", "dur": 450, "delay": 0}
ACTIONS = ("BAN", "PICK", "DECIDER")
SIDES = ("ATK", "DEF")


def pods(fig):
    """The pods' boxes (x0, y0, x1, y1), left to right: the frame's top groups."""
    with open(fig, "rb") as f:
        msg, _ = figimport.read(f.read())
    nodes = msg["nodeChanges"]
    kids = figimport._tree(nodes)
    page = next(n for n in nodes if n.get("type") == "CANVAS" and not n.get("internalOnly"))
    frame = kids[figimport._gid(page["guid"])][0]
    out = []
    for g in kids.get(figimport._gid(frame["guid"]), []):
        t, s = g.get("transform") or {}, g.get("size") or {}
        x, y = t.get("m02", 0), t.get("m12", 0)
        out.append((x, y, x + s.get("x", 0), y + s.get("y", 0)))
    return sorted(out)


def build(fig):
    boxes = pods(fig)
    tmp = tempfile.mkdtemp()
    try:
        ws = Workspace(os.path.join(tmp, "ws"), starter="")
        comps, fonts, notes = import_fig(fig, ws, NAME)
        src = comps[0]
        shutil.rmtree(os.path.join(STARTER, FOLDER), ignore_errors=True)
        per_pod = {}
        for l in src["layers"]:
            if l.get("visible") is False:
                continue
            l = dict(l)
            cx, cy = l["x"] + l["w"] / 2, l["y"] + l["h"] / 2
            n = next((i for i, (x0, y0, x1, y1) in enumerate(boxes) if x0 <= cx < x1 and y0 - 2 <= cy <= y1 + 2), None)
            if n is None:
                continue
            for key in ("src", "mask"):
                if isinstance(l.get(key), str) and l[key].startswith(f"{FOLDER}/"):
                    dest = os.path.join(STARTER, l[key])
                    os.makedirs(os.path.dirname(dest), exist_ok=True)
                    shutil.copy2(os.path.join(ws.folder, l[key]), dest)
            per_pod.setdefault(n, []).append(l)
        layers, k = [], 0
        for n in sorted(per_pod):
            pod = per_pod[n]
            label = f"Map {n + 1}"
            words = [l for l in pod if l["type"] == "text"]
            map_name = next((l["text"] for l in words if l["text"].upper() not in ACTIONS + SIDES), "")
            action = next((l["text"] for l in words if l["text"].upper() in ACTIONS), "")
            # The pod's pictures, by where they sit: the map picture is the
            # big one; logos are the small ones beside BAN/PICK and ATK/DEF.
            head_y = min(l["y"] for l in pod)
            foot_y = max(l["y"] + l["h"] for l in pod)
            for l in pod:
                k += 1
                l["id"] = f"lmpb{k:03d}"
                l["group"], l["groupName"] = f"gmpb{n + 1}", f"{label} · {map_name.title()} ({action.lower()})"
                l["anim"] = {"in": dict(FLY, delay=STARTS[n] if n < len(STARTS) else STARTS[-1] + 800 * (n - len(STARTS) + 1)),
                             "out": dict(OUT)}
                if l["type"] == "text":
                    t = l["text"].upper()
                    if t in ACTIONS:
                        l["name"], l["field"] = f"{label} action", f"{label} action"
                    elif t in SIDES:
                        l["name"], l["field"] = f"{label} side", f"{label} side"
                    else:
                        outlined = bool(l.get("outline"))
                        l["name"] = f"{label} name" + (" outline" if outlined else "")
                        l["field"] = label
                    l.pop("mask", None)       # (a longer word isn't cut off: it shrinks to fit instead)
                    l["fit"] = "shrink"
                    continue
                l.pop("field", None)
                l["field"] = ""
                small = l["w"] < 60 and l["h"] < 60
                if small and l["type"] == "image":
                    top = l["y"] < head_y + 70
                    l["name"] = f"{label} team logo" if top else f"{label} side logo"
                    l["field"] = l["name"]
                    l["fit"] = "contain"
                elif l["type"] == "image" and l["src"].endswith(".png") and l["h"] > 150:
                    l["name"] = f"{label} picture"
                    l["field"] = l["name"]
                elif l["name"] == "Vector":
                    l["name"] = f"{label} ban cross"
                elif l["y"] + l["h"] >= foot_y - 40 and l["h"] < 40:
                    l["name"] = f"{label} side bar" + (" outline" if "Outline" in l["name"] else "")
                elif l["h"] < 80:
                    l["name"] = f"{label} header" + (" outline" if "Outline" in l["name"] else "")
                else:
                    l["name"] = f"{label} card" + (" outline" if "Outline" in l["name"] else "")
                layers.append(l)
            layers.extend(l for l in pod if l["type"] == "text")
        # (the layers' order on screen is the file's: bottom first, pod by pod)
        order = {id(l): i for i, l in enumerate(sum((per_pod[n] for n in sorted(per_pod)), []))}
        layers.sort(key=lambda l: order[id(l)])
        comp = {"id": COMP_ID, "name": NAME, "layer": 0, "width": 1920, "height": 1080, "kind": "overlay",
                "layers": layers}
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    path = os.path.join(STARTER, "project.json")
    with open(path, encoding="utf-8") as f:
        project = json.load(f)
    all_comps = project["compositions"]
    old = next((c for c in all_comps if c["name"] == NAME), None)
    if old:
        all_comps[all_comps.index(old)] = comp
    else:
        all_comps.append(comp)
    hist = project.setdefault("pack_history", {}).setdefault(NAME, [])
    if signature(comp) not in hist:
        hist.append(signature(comp))
    if NAME not in project.setdefault("pack_new", []):
        project["pack_new"].append(NAME)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(project, f, indent=1, ensure_ascii=False)
    fields = sorted({l["field"] for l in layers if l.get("field")}, key=lambda s: [int(x) if x.isdigit() else x for x in re.split(r"(\d+)", s)])
    print(f"{NAME}: {len(boxes)} pods, {len(layers)} layers, fonts {fonts}, notes {notes}")
    print("fields:", fields)


if __name__ == "__main__":
    build(sys.argv[1])
