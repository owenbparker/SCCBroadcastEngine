"""Builds "Name Plate Solo (New)" into the engine's SCC graphics
(apps/gfxengine/starter), from owen's Figma file New Name Plate.fig.

    python tools/build_name_plate.py "New Name Plate.fig"

The plate as designed (the logo in its gold frame, the name and handle on the
dark marbled box, the gold lines), made live: the name, handle and logo are
caster 1's fields ("Caster 1", "Caster 1 handle", "Caster 1 logo") so the
Composer's "2 + 3 casters" button makes its Duo and Trio like the old plate's.

It animates like the workspace's own "Name Plate Solo" ("animFrom"): when a
workspace gets it (pack_new, once), each layer takes the In / Out of the old
plate's layer doing the same job (project.copy_animations). A workspace
without a Name Plate Solo keeps the starting animation made here.

Run again after a change: the graphic is replaced, its older signature kept
in pack_history and it is in pack_new (every workspace made from the pack
gets it once). Needs zstandard (pip install zstandard).
"""

import json
import os
import shutil
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STARTER = os.path.join(ROOT, "apps", "gfxengine", "starter")
sys.path.insert(0, os.path.join(ROOT, "apps", "gfxengine"))
sys.path.insert(0, ROOT)
from gfxengine.figimport import import_fig  # noqa: E402
from gfxengine.pack import signature  # noqa: E402
from gfxengine.project import Workspace  # noqa: E402

NAME = "Name Plate Solo (New)"
LIKE = "Name Plate Solo"
FOLDER = f"assets/{NAME}"
LOGO = "assets/Caster 1x lower third/SCS_WHITEBORDER.png"   # (shown until a caster's logo is picked)

# The Figma layers on the plate (the file's hidden ones are another design: left out).
NAMES = {
    "Rectangle 901": "Line left", "Rectangle 902": "Line right", "Rectangle 886": "Plate",
    "CHRONO": "Caster 1", "@CHRONOCREATIVE": "Caster 1 handle",
    "Rectangle 889": "Logo frame", "Rectangle 903": "Line top", "Rectangle 905": "Line bottom",
    "Rectangle 897": "Line plate end", "Rectangle 906": "Logo", "image 15": "Logo box",
}
TEXT_X, TEXT_W = 862, 340          # (the names centred on the plate's box, 847-1207, not cut off)


def build(fig):
    tmp = tempfile.mkdtemp()
    try:
        ws = Workspace(os.path.join(tmp, "ws"), starter="")
        comps, fonts, notes = import_fig(fig, ws, "New Name Plate")
        src = comps[0]
        layers, boxes = [], 0
        for l in src["layers"]:
            if l.get("visible") is False:
                continue
            l = dict(l)
            if l["name"] == "Rectangle 888":
                boxes += 1
                l["name"] = "Logo box" if boxes == 1 else "Logo box texture"
            else:
                l["name"] = NAMES.get(l["name"], l["name"])
            if l["type"] == "text":
                # (the frame's clip would cut a long name off: it shrinks to fit the box instead)
                l.pop("mask", None)
            for key in ("src", "mask"):
                if isinstance(l.get(key), str) and l[key].startswith("assets/New Name Plate/"):
                    rel = l[key].replace("assets/New Name Plate/", f"{FOLDER}/", 1)
                    dest = os.path.join(STARTER, rel)
                    os.makedirs(os.path.dirname(dest), exist_ok=True)
                    shutil.copy2(os.path.join(ws.folder, l[key]), dest)
                    l[key] = rel
            if l["type"] == "text":
                l.pop("group", None)
                l.pop("groupName", None)
                l.update(x=TEXT_X, w=TEXT_W, align="center", fit="shrink")
                l["field"] = l["name"]
                l["text"] = "CASTER NAME" if l["name"] == "Caster 1" else "@HANDLE"
            if l["name"] == "Logo":
                # (the grey square stands for the caster's logo)
                for k in ("fill", "radius", "stroke", "strokeWidth"):
                    l.pop(k, None)
                l.update(type="image", src=LOGO, fit="contain", loop=True, field="Caster 1 logo")
            layers.append(l)
        for i, l in enumerate(layers):
            l["id"] = f"lnp{i + 1:02d}"     # (the same every build)
        os.makedirs(os.path.join(STARTER, FOLDER), exist_ok=True)
        comp = {"id": "cnameplate2", "name": NAME, "layer": 0, "width": 1920, "height": 1080,
                "kind": "lower third", "animFrom": LIKE, "layers": layers}
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    path = os.path.join(STARTER, "project.json")
    with open(path, encoding="utf-8") as f:
        project = json.load(f)
    comps = project["compositions"]
    old = next((c for c in comps if c["name"] == NAME), None)
    if old:
        comps[comps.index(old)] = comp
    else:
        after = next((i + 1 for i, c in enumerate(comps) if c["name"] == "Caster 3x lower third"), len(comps))
        comps.insert(after, comp)
    hist = project.setdefault("pack_history", {}).setdefault(NAME, [])
    if signature(comp) not in hist:
        hist.append(signature(comp))
    if NAME not in project.setdefault("pack_new", []):
        project["pack_new"].append(NAME)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(project, f, indent=1, ensure_ascii=False)
    print(f"{NAME}: {len(layers)} layers, fonts {', '.join(fonts)}, signature {signature(comp)}")
    for n in notes:
        print("  note:", n)


if __name__ == "__main__":
    build(sys.argv[1])
