"""Builds the "EAFC Overlay" graphic into the engine's SCC graphics
(apps/gfxengine/starter), from owen's Figma file (eafc overlay.fig).

The Figma frame goes through the Composer's own .fig import, then its
placeholders are made live:

  - "Player One" / "Player Two": each side's one player, {{Spotlight!Left solo}}
    and {{Spotlight!Right solo}} (player 1 of the team's roster in the Teams
    tab, else the team's name in Global)
  - the two school logos: Global's Left / Right logo
  - "ECAC QUARTERFINALS": Global's Event and Stage
  - the player cams (the EA FC HUD, apps/eafchud): the camera border is the
    left cam box, and a copy of it mirrored on the right is the right one.
    Each box is the HUD's cam page for that end of the pitch (a web page
    layer, {{EA FC HUD!cam_left}}), under its border and its player's name
    ({{Spotlight!Pitch left name}}), and all three only show while that
    end's team has a Player Cam connected ({{EA FC HUD!cam_left_has}}): no
    cams, no borders. HALF TIME in the HUD swaps the two ends; the score bug
    stays as it is.

The frame's hidden reference screenshot (image 212) is left out.

    python tools/build_eafc.py path/to/eafc_overlay.fig
    python tools/build_eafc.py --cams      (just the cam boxes, on the graphic as it is)

Run again after a change: the graphic is replaced, its older signature kept
in pack_history (so workspaces with the untouched older copy get the new one)
and it is in pack_new (so every workspace made from the pack gets it once).
"""

import json
import os
import shutil
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STARTER = os.path.join(ROOT, "apps", "gfxengine", "starter")
sys.path.insert(0, os.path.join(ROOT, "apps", "gfxengine"))
from gfxengine.figimport import import_fig  # noqa: E402
from gfxengine.pack import signature  # noqa: E402

NAME = "EAFC Overlay"
W, H = 1920, 1080


class _Starter:
    """Just enough of a workspace for the importer: its pictures go to starter/assets/EAFC Overlay."""

    def unique_asset(self, name, sub=""):
        return f"assets/{name}", os.path.join(STARTER, "assets", name)


def build(fig):
    folder = os.path.join(STARTER, "assets", NAME)
    shutil.rmtree(folder, ignore_errors=True)
    comps, fonts, _ = import_fig(fig, _Starter(), NAME)
    comp = comps[0]
    layers = []
    for layer in comp["layers"]:
        name = layer["name"]
        if name == "image 212":     # (the screenshot the design was laid over)
            os.remove(os.path.join(STARTER, layer["src"]))
            continue
        if name in ("Player One", "Player Two"):
            side = "Left" if name == "Player One" else "Right"
            layer.update(name=f"{side} player", text=f"{{{{Spotlight!{side} solo}}}}", field="")
        elif name in ("St. Clair College", "Maryville University 1"):
            side = "Left" if name.startswith("St.") else "Right"
            # (the logo boxes, made square around the design's logo so any school's fits)
            cx, cy = layer["x"] + layer["w"] / 2, layer["y"] + layer["h"] / 2
            os.remove(os.path.join(STARTER, layer["src"]))
            layer.update(name=f"{side} school logo", src=f"{{{{Global!{side} logo}}}}", field="", fit="contain",
                         x=cx - 11, y=cy - 11, w=22, h=22)
        elif name == "ECAC QUARTERFINALS":
            layer.update(name="Tournament", text="{{Global!Event}} {{Global!Stage}}", field="", w=262, caps=True)
        elif name == "PLAYER NAME":
            # (centred in the border's bar: x 96..426)
            layer.update(name="Camera player", text="{{Spotlight!Pitch left name}}", field="", x=96, w=330, align="center",
                         caps=True)
        elif name == "image 213":
            layer["name"] = "Camera border"
        layers.append(layer)
    comp.update(id="ceafcov1", name=NAME, layer=0, width=W, height=H, kind="overlay", layers=layers)
    add_cams(comp)
    save(comp, fonts)


# The camera border as drawn: its picture is 430 x 242 at (46, 726), the
# border itself (masked) x 96..426, y 726..968; the hole for the cam x 100..422,
# y 730..928, with the name bar under it. The right box mirrors it.
HOLE = (100, 730, 322, 198)
RIGHT_DX = (W - 426) - 96


def add_cams(comp):
    """The two cam boxes, each showing only while its end's team has a cam (see the top)."""
    border = next(l for l in comp["layers"] if l["name"] in ("Camera border", "Left cam border"))
    name = next(l for l in comp["layers"] if l["name"] in ("Camera player", "Left cam player"))
    layers = [l for l in comp["layers"] if l["name"] not in ("Camera border", "Camera player")
              and not l["name"].startswith(("Left cam", "Right cam"))]
    out = []
    for box, dx in (("left", 0), ("right", RIGHT_DX)):
        Box = box.title()
        when = [{"value": f"{{{{EA FC HUD!cam_{box}_has}}}}", "op": "has"}]
        b = json.loads(json.dumps(border))
        b.update(id=f"leafc{box[0]}b", name=f"{Box} cam border", x=border["x"] + dx, when=when)
        n = json.loads(json.dumps(name))
        n.update(id=f"leafc{box[0]}n", name=f"{Box} cam player", x=name["x"] + dx,
                 text=f"{{{{Spotlight!Pitch {box} name}}}}", when=when)
        x, y, w, h = HOLE
        cam = {"id": f"leafc{box[0]}v", "name": f"{Box} cam", "type": "web", "opacity": 1.0, "visible": True,
               "blend": "normal", "field": "", "anim": json.loads(json.dumps(border["anim"])),
               "x": x + dx, "y": y, "w": w, "h": h, "rotation": 0, "src": f"{{{{EA FC HUD!cam_{box}}}}}", "when": when}
        out += [cam, b, n]
    comp["layers"] = layers + out
    return comp


def save(comp, fonts=()):
    path = os.path.join(STARTER, "project.json")
    with open(path, encoding="utf-8") as f:
        project = json.load(f)
    comps = project["compositions"]
    old = next((c for c in comps if c["name"] == NAME), None)
    if old:
        comps[comps.index(old)] = comp
    else:
        comps.append(comp)
    hist = project.setdefault("pack_history", {}).setdefault(NAME, [])
    if signature(comp) not in hist:
        hist.append(signature(comp))
    if NAME not in project.setdefault("pack_new", []):
        project["pack_new"].append(NAME)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(project, f, indent=1, ensure_ascii=False)
    print(f"{NAME}: {len(comp['layers'])} layers, fonts {list(fonts)}, signature {signature(comp)}")


def cams_only():
    with open(os.path.join(STARTER, "project.json"), encoding="utf-8") as f:
        comp = next(c for c in json.load(f)["compositions"] if c["name"] == NAME)
    save(add_cams(comp))


if __name__ == "__main__":
    cams_only() if sys.argv[1] == "--cams" else build(sys.argv[1])
