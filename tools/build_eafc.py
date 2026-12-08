"""Builds the "EAFC Overlay" graphic into the engine's SCC graphics
(apps/gfxengine/starter), from owen's Figma file (eafc overlay.fig).

The Figma frame goes through the Composer's own .fig import, then its
placeholders are made live:

  - "Player One" / "Player Two": each side's one player, {{Spotlight!Left solo}}
    and {{Spotlight!Right solo}} (player 1 of the team's roster in the Teams
    tab, else the team's name in Global)
  - the two school logos: Global's Left / Right logo
  - "ECAC QUARTERFINALS": Global's Event and Stage
  - the camera border's "PLAYER NAME": {{Spotlight!Cam name}}, the left or
    right player as picked with Control's Camera player switch

The frame's hidden reference screenshot (image 212) is left out.

    python tools/build_eafc.py path/to/eafc_overlay.fig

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
            layer.update(name="Camera player", text="{{Spotlight!Cam name}}", field="", x=96, w=330, align="center",
                         caps=True)
        elif name == "image 213":
            layer["name"] = "Camera border"
        layers.append(layer)
    comp.update(id="ceafcov1", name=NAME, layer=0, width=W, height=H, kind="overlay", layers=layers)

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
    print(f"{NAME}: {len(layers)} layers, fonts {fonts}, signature {signature(comp)}")


if __name__ == "__main__":
    build(sys.argv[1])
