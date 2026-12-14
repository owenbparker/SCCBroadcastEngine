"""The workspace: every graphic (composition), the transitions, the data
sources, and the asset files they use.

    workspace/project.json   compositions, transitions, data sources
    workspace/assets/...     images, video, fonts, Lottie files (served as assets/...)

A composition is a 1920x1080 graphic made of layers, bottom to top:

    {"id", "name", "layer": 0 (stacking on the output: higher is in front),
     "kind": "board" | "lower third" | "overlay" (one board and one lower third on air at a time),
     "layers": [{"id", "name", "type": "image" | "video" | "text" | "rect" | "lottie",
                 "x", "y", "w", "h", "opacity", "rotation", "visible", "blend",
                 "field": "" (the name it's edited by in Control; "" = fixed),
                 "anim": {"in": {"type", "dur", "delay"}, "out": {...}},
                 ...type's own: src, fit, loop (media); text, font, size, color,
                 align, valign, tracking, caps, lineHeight, fit, scroll (text);
                 fill, radius, stroke, strokeWidth (rect)}]}
"""

import copy
import json
import math
import os
import re
import secrets
import shutil
import threading

from . import safefile
from .log import log

TRANSITION_TYPES = ("cut", "fade", "dip", "wipe", "animate", "stinger")

DEFAULT_TRANSITIONS = [
    {"id": "cut", "name": "Cut", "type": "cut", "enabled": True},
    {"id": "fade", "name": "Fade", "type": "fade", "dur": 500, "enabled": True},
    {"id": "animate", "name": "Animate", "type": "animate", "enabled": True},
    {"id": "dip", "name": "Dip to black", "type": "dip", "dur": 800, "color": "#000000", "enabled": False},
    {"id": "wipe", "name": "Wipe", "type": "wipe", "dur": 600, "direction": "left", "enabled": False},
]

ANIM_NONE = {"type": "fade", "dur": 300, "delay": 0}


def new_id(prefix=""):
    return prefix + secrets.token_hex(4)


def tidy_groups(layers, keep_order=False):
    """Layer groups (a layer's "group" id and "groupName", as in the Composer
    and HUD Builder): a group of one, or one holding every layer, is no group;
    and a group's layers sit together in the stack (where its top one is).
    keep_order: a group with other layers between its own is no group
    instead (an import: what's drawn over what mustn't change)."""
    count, first, last = {}, {}, {}
    for i, l in enumerate(layers):
        g = l.get("group")
        if g:
            count[g] = count.get(g, 0) + 1
            first.setdefault(g, i)
            last[g] = i
    for l in layers:
        g = l.get("group")
        if g and (count[g] < 2 or count[g] == len(layers) or (keep_order and last[g] - first[g] + 1 != count[g])):
            l.pop("group", None)
            l.pop("groupName", None)
    top = {}
    for i, l in enumerate(layers):
        if l.get("group"):
            top[l["group"]] = i
    out = []
    for i, l in enumerate(layers):
        g = l.get("group")
        if not g:
            out.append(l)
        elif top[g] == i:
            out.extend(m for m in layers if m.get("group") == g)
    layers[:] = out
    return layers


CASTER_GAP = 20
# "Name Plate Solo" -> "Name Plate Duo" / "Name Plate Trio".
_SOLO = re.compile(r"\b(solo|single|1x|1 caster|one caster)\b", re.I)
_CASTER_WORDS = {2: ("Duo", "2x", "2 casters"), 3: ("Trio", "3x", "3 casters")}


def _caster_name(name, n):
    m = _SOLO.search(name)
    if m:
        word = m.group(1).lower()
        new = {"solo": _CASTER_WORDS[n][0] if n in _CASTER_WORDS else f"{n}x", "single": f"{n} casters",
               "1x": f"{n}x", "1 caster": f"{n} casters", "one caster": f"{n} casters"}[word]
        if m.group(1).isupper():
            new = new.upper()
        return name[:m.start()] + new + name[m.end():]
    return f"{name} ({n} casters)"


def _caster_field(field, k):
    """Caster k's own name for a field (or token) of caster 1's plate:
    "Caster 1 handle" -> "Caster 2 handle", "Name" -> "Name 2"."""
    if k == 1 or not field:
        return field
    if re.search(r"\b1\b", field):
        return re.sub(r"\b1\b", str(k), field, count=1)
    return f"{field} {k}"


def _caster_tokens(text, k):
    # ({{Global!Caster 1}} in a text: caster k's)
    if k == 1 or not isinstance(text, str) or "{{" not in text:
        return text
    swap = lambda m: re.sub(r"\b(caster ?)1\b", lambda c: c.group(1) + str(k), m.group(0), flags=re.I)
    return re.sub(r"\{\{[^{}]*\}\}", swap, text)


def _extent(l):
    """(left, top, right, bottom) of a layer as drawn: a turned layer (a
    line at 90 degrees) by its turned corners, about its centre."""
    x, y = float(l.get("x", 0)), float(l.get("y", 0))
    w, h = float(l.get("w", 0)), float(l.get("h", 0))
    turn = float(l.get("rotation") or 0) % 360
    if not turn:
        return x, y, x + w, y + h
    a = math.radians(turn)
    hw = (abs(w * math.cos(a)) + abs(h * math.sin(a))) / 2
    hh = (abs(w * math.sin(a)) + abs(h * math.cos(a))) / 2
    cx, cy = x + w / 2, y + h / 2
    return cx - hw, cy - hh, cx + hw, cy + hh


def caster_version(comp, n, gap=CASTER_GAP):
    """A copy of a one-caster graphic with n plates side by side, gap px
    apart, the row centred where the plate was (as far in from the canvas
    edge as the plate was). Each
    plate is the original's layers in the same order, with the same
    animations (in, out, delays, durations); plate k's fields are caster k's
    ("Caster 1" -> "Caster 2", "Name" -> "Name 2") so each is typed in
    Control on its own. A plate is a layer group ("Caster k") unless the
    design has groups of its own (those are kept, one set per plate)."""
    comp = copy.deepcopy(comp)
    layers = comp.get("layers") or []
    shown = [l for l in layers if l.get("visible", True)] or layers
    if not shown:
        raise ValueError("This graphic has no layers")
    left = min(_extent(l)[0] for l in shown)
    right = max(_extent(l)[2] for l in shown)
    plate = right - left
    step = plate + gap
    row = plate * n + gap * (n - 1)
    width = float(comp.get("width") or 1920)
    start = (left + right) / 2 - row / 2
    # (kept as far in from the canvas edge as the plate was: one in the
    # bottom left corner stays there and the others go to its right)
    margin = max(0.0, min(left, width - right))
    if row > width - 2 * margin:
        margin = 0.0 if row <= width else (width - row) / 2
    start = max(margin, min(start, width - margin - row))
    own_groups = any(l.get("group") for l in layers)
    out = []
    for k in range(1, n + 1):
        dx = round(start - left) + (k - 1) * step
        dx = int(dx) if float(dx).is_integer() else round(dx, 2)
        regroup = {}
        gid = new_id("g")
        for l in layers:
            c = copy.deepcopy(l)
            c["id"] = new_id("l")
            c["x"] = l.get("x", 0) + dx
            if isinstance(c.get("origin"), list) and len(c["origin"]) == 2:
                c["origin"] = [c["origin"][0] + dx, c["origin"][1]]
            if c.get("field"):
                c["field"] = _caster_field(c["field"], k)
            for key in ("text", "src", "fill"):
                if key in c:
                    c[key] = _caster_tokens(c[key], k)
            if k > 1 and re.search(r"\bcaster ?1\b", c.get("name") or "", re.I):
                c["name"] = re.sub(r"\b(caster ?)1\b", lambda m: m.group(1) + str(k), c["name"], flags=re.I)
            if own_groups:
                if c.get("group"):
                    g = c["group"]
                    c["group"] = regroup.setdefault(g, new_id("g"))
                    c["groupName"] = f"{l.get('groupName') or 'Group'} ({k})"
            else:
                c["group"], c["groupName"] = gid, f"Caster {k}"
            out.append(c)
    comp["layers"] = tidy_groups(out)
    comp["id"] = new_id("c")
    comp["name"] = _caster_name(comp.get("name") or "Graphic", n)
    return comp


# --- copying one graphic's animations onto another ----------------------
#
# A new design of a graphic (a name plate from Figma) animates like the one
# it replaces: each layer takes the In / Out (type, duration, delay, easing)
# of the old graphic's layer that does the same job in the same place.

def _plate_box(layers):
    shown = [l for l in layers if l.get("visible", True)] or layers
    left, top, right, bottom = (f(_extent(l)[i] for l in shown) for i, f in enumerate((min, min, max, max)))
    return left, top, max(1.0, right - left), max(1.0, bottom - top)


def _anim_roles(layers):
    """Each layer's job (by id(layer)): "name" (the biggest text), "text" (other text),
    "line" (a thin bar), "picture" (a logo / photo: a picture with a field,
    or named so) or "box" (backgrounds, frames, the rest)."""
    texts = sorted((l for l in layers if l.get("type") == "text"),
                   key=lambda l: -float(l.get("size") or 0) * (1 if l.get("visible", True) else .5))
    name_id = id(texts[0]) if texts else None
    roles = {}
    for l in layers:
        w, h = float(l.get("w") or 0), float(l.get("h") or 0)
        if l.get("type") == "text":
            role = "name" if id(l) == name_id else "text"
        elif min(w, h) <= 6:
            role = "line"
        elif l.get("type") in ("image", "video", "lottie") and (
                l.get("field") or re.search(r"logo|photo|headshot|avatar|picture|pfp", l.get("name") or "", re.I)):
            role = "picture"
        else:
            role = "box"
        roles[id(l)] = role
    return roles


# (when the old graphic has nothing doing a layer's job: the next best)
_ROLE_FALLBACK = {"name": ("text",), "text": ("name",), "line": ("box",), "picture": ("box",), "box": ("picture", "line")}


def copy_animations(target, source):
    """target's layers animate like source's: for each, the In / Out of the
    source layer with the same job (name, other text, line, logo, box)
    nearest the same place on the plate. Changes target; returns how many
    layers took an animation."""
    src = [l for l in source.get("layers") or [] if isinstance(l.get("anim"), dict)]
    dst = target.get("layers") or []
    if not src or not dst:
        return 0
    sbox, dbox = _plate_box(src), _plate_box(dst)
    srole, drole = _anim_roles(src), _anim_roles(dst)

    def spot(l, box):
        x, y, w, h = box
        cx = (float(l.get("x", 0)) + float(l.get("w", 0)) / 2 - x) / w
        cy = (float(l.get("y", 0)) + float(l.get("h", 0)) / 2 - y) / h
        return cx, cy

    def shape(l):
        return math.log(max(1.0, float(l.get("w") or 1)) / max(1.0, float(l.get("h") or 1)))

    src_shown = [l for l in src if l.get("visible", True)] or src
    done = 0
    for l in dst:
        role = drole[id(l)]
        pool = []
        for r in (role,) + _ROLE_FALLBACK[role]:
            pool = [s for s in src_shown if srole[id(s)] == r]
            if pool:
                break
        pool = pool or src_shown
        cx, cy = spot(l, dbox)
        best = min(pool, key=lambda s: (math.hypot(spot(s, sbox)[0] - cx, spot(s, sbox)[1] - cy)
                                        + .15 * min(3.0, abs(shape(s) - shape(l)))))
        l["anim"] = copy.deepcopy(best["anim"])
        done += 1
    return done


def blank_project():
    return {"name": "My graphics", "compositions": [], "transitions": copy.deepcopy(DEFAULT_TRANSITIONS),
            "default_transition": "fade", "sources": []}


def blank_layer(kind, **extra):
    layer = {"id": new_id("l"), "name": kind.title(), "type": kind, "x": 760, "y": 440, "w": 400, "h": 200,
             "opacity": 1, "rotation": 0, "visible": True, "blend": "normal", "field": "",
             "anim": {"in": dict(ANIM_NONE), "out": dict(ANIM_NONE)}}
    if kind == "text":
        layer.update({"text": "Text", "font": "Inter", "size": 72, "color": "#ffffff", "align": "left",
                      "valign": "top", "tracking": 0, "caps": False, "lineHeight": 1.15, "fit": "shrink",
                      "weight": 700, "italic": False, "scroll": 0, "h": 90})
    elif kind == "rect":
        layer.update({"fill": "#0b6b3a", "radius": 0, "stroke": "#f5c518", "strokeWidth": 0})
    elif kind in ("image", "video", "lottie"):
        layer.update({"src": "", "fit": "contain", "loop": True})
    layer.update(extra)
    return layer


TLOGO_RE = re.compile(r"\{\{\s*Global!Tournament logo(\s+wide)?\s*\}\}", re.I)


def tournament_logo_kind(comp):
    """Which tournament logo a graphic shows: "wide", "square", or None (it shows neither)."""
    kinds = {"wide" if m.group(1) else "square" for l in comp.get("layers") or []
             for m in TLOGO_RE.finditer(str(l.get("src") or ""))}
    return None if not kinds else "wide" if kinds == {"wide"} else "square"


def set_tournament_logo(comp, wide):
    """Every tournament logo in the graphic becomes the wide one or the 1:1 one. True if it changed."""
    tag = "{{Global!Tournament logo wide}}" if wide else "{{Global!Tournament logo}}"
    changed = False
    for l in comp.get("layers") or []:
        src = l.get("src")
        if isinstance(src, str) and TLOGO_RE.search(src):
            new = TLOGO_RE.sub(tag, src)
            if new != src:
                l["src"], changed = new, True
    return changed


def blank_comp(name="New graphic"):
    return {"id": new_id("c"), "name": name, "layer": 0, "layers": []}


class Workspace:
    def __init__(self, folder, starter=None):
        self.folder = folder
        self.assets_dir = os.path.join(folder, "assets")
        self.path = os.path.join(folder, "project.json")
        self.lock = threading.RLock()
        self.rev = 0
        self.listeners = []
        os.makedirs(self.assets_dir, exist_ok=True)
        if not os.path.exists(self.path) and starter and os.path.isfile(os.path.join(starter, "project.json")):
            # First run: start with the example graphics.
            shutil.copytree(starter, folder, dirs_exist_ok=True)
            log("Created the workspace from the example graphics")
        self.data = blank_project()
        # (an empty or broken project.json - a power cut while saving - is
        # set aside and the newest good copy put back: see safefile)
        self.data.update(safefile.read_json(self.path, {}, keep_copy=True, what="The workspace's project.json",
                                            check=lambda d: isinstance(d.get("compositions", []), list)))
        self._timer = None

    # --- reading -------------------------------------------------------

    def get(self):
        with self.lock:
            return copy.deepcopy(self.data)

    def snapshot(self):
        """Like get(), but the same copy until the project changes: read it,
        never change it (the outputs' state is made from it many times a second)."""
        with self.lock:
            if getattr(self, "_snap_rev", None) != self.rev:
                self._snap, self._snap_rev = copy.deepcopy(self.data), self.rev
            return self._snap

    def comp(self, cid):
        with self.lock:
            c = next((c for c in self.data["compositions"] if c["id"] == cid), None)
            return copy.deepcopy(c) if c else None

    def transition(self, tid):
        with self.lock:
            t = next((t for t in self.data["transitions"] if t["id"] == tid), None)
            return copy.deepcopy(t) if t else None

    # --- changing ------------------------------------------------------

    def changed(self):
        """Call with the lock held after changing self.data."""
        self.rev += 1
        if self._timer:
            self._timer.cancel()
        # Saves are batched: dragging a layer changes it many times a second.
        self._timer = threading.Timer(0.4, self.save)
        self._timer.daemon = True
        self._timer.start()
        for fn in list(self.listeners):
            fn()

    def close(self):
        """Saves now (and not again later)."""
        if self._timer:
            self._timer.cancel()
        self.save()

    def save(self):
        with self.lock:
            text = json.dumps(self.data, indent=1)
        safefile.write_text(self.path, text, sync=True)

    def add_comp(self, comp=None, after=None):
        comp = comp or blank_comp()
        comp.setdefault("id", new_id("c"))
        with self.lock:
            comps = self.data["compositions"]
            if any(c["id"] == comp["id"] for c in comps):
                comp["id"] = new_id("c")
            idx = next((i + 1 for i, c in enumerate(comps) if c["id"] == after), len(comps))
            comps.insert(idx, comp)
            self.changed()
        return comp

    def put_comp(self, comp):
        with self.lock:
            comps = self.data["compositions"]
            for i, c in enumerate(comps):
                if c["id"] == comp.get("id"):
                    comps[i] = comp
                    self.changed()
                    return comp
        raise KeyError("No such graphic")

    def set_tournament_logo(self, cid, wide):
        """Graphic cid's tournament logo layers show the wide logo, or the 1:1 one."""
        with self.lock:
            comp = next((c for c in self.data["compositions"] if c["id"] == cid), None)
            if not comp:
                raise KeyError("No such graphic")
            if set_tournament_logo(comp, wide):
                self.changed()
            return copy.deepcopy(comp)

    def duplicate_comp(self, cid):
        comp = self.comp(cid)
        if not comp:
            raise KeyError("No such graphic")
        comp["id"] = new_id("c")
        comp["name"] += " copy"
        for layer in comp["layers"]:
            layer["id"] = new_id("l")
        return self.add_comp(comp, after=cid)

    def caster_versions(self, cid, counts=(2, 3), gap=CASTER_GAP):
        """The 2 and 3 caster versions of a one-caster graphic (a name plate):
        new graphics next to it, the plate's layers again for each caster,
        side by side with `gap` px between plates, every animation as it is.
        The original isn't changed. Returns the new graphics."""
        comp = self.comp(cid)
        if not comp:
            raise KeyError("No such graphic")
        names = {c["name"].lower() for c in self.get()["compositions"]}
        made, after = [], cid
        for n in counts:
            c = caster_version(comp, n, gap)
            base = c["name"]
            while c["name"].lower() in names:
                c["name"] += " copy"
            names.add(c["name"].lower())
            made.append(self.add_comp(c, after=after))
            after = made[-1]["id"]
        return made

    def copy_animations(self, cid, from_id):
        """Graphic cid's layers animate like graphic from_id's (see
        copy_animations). Only cid changes. Returns it."""
        comp, source = self.comp(cid), self.comp(from_id)
        if not comp or not source:
            raise KeyError("No such graphic")
        if not copy_animations(comp, source):
            raise ValueError(f"{source['name']} has no animated layers to copy")
        comp["animFrom"] = source["name"]
        return self.put_comp(comp)

    def delete_comp(self, cid):
        with self.lock:
            self.data["compositions"] = [c for c in self.data["compositions"] if c["id"] != cid]
            self.changed()

    def order_comps(self, ids):
        with self.lock:
            by_id = {c["id"]: c for c in self.data["compositions"]}
            ordered = [by_id.pop(i) for i in ids if i in by_id]
            self.data["compositions"] = ordered + list(by_id.values())
            self.changed()

    def set_transitions(self, transitions, default=None):
        clean = []
        for t in transitions:
            if t.get("type") not in TRANSITION_TYPES:
                raise ValueError(f"Unknown transition type {t.get('type')!r}")
            t = dict(t)
            t.setdefault("id", new_id("t"))
            t.setdefault("name", t["type"].title())
            clean.append(t)
        if clean and not any(t.get("enabled", True) for t in clean):
            clean[0]["enabled"] = True
        with self.lock:
            self.data["transitions"] = clean
            if default is not None:
                self.data["default_transition"] = default
            if not any(t["id"] == self.data["default_transition"] for t in clean) and clean:
                self.data["default_transition"] = clean[0]["id"]
            self.changed()

    def set_global(self, g, tournaments=None):
        with self.lock:
            self.data["global"] = g
            if tournaments is not None:
                self.data["tournaments"] = tournaments
            self.changed()

    def set_picture(self, name):
        with self.lock:
            self.data["picture"] = name
            self.changed()

    def set_sources(self, sources):
        with self.lock:
            self.data["sources"] = sources
            self.changed()

    def rename(self, name):
        with self.lock:
            self.data["name"] = str(name)[:80]
            self.changed()

    def set_stinger_delay(self, ms):
        """How long after a stinger TAKE the new graphics start their intro
        animations (ms; 0 = they cut in under the stinger, unanimated)."""
        try:
            ms = int(float(ms or 0))
        except (TypeError, ValueError):
            raise ValueError("The delay must be a number of milliseconds")
        with self.lock:
            self.data["stinger_anim_delay"] = max(0, min(ms, 60000))
            self.changed()

    # --- assets --------------------------------------------------------

    def asset_path(self, rel):
        """workspace/assets/... on disk for "assets/...", or None."""
        rel = rel.replace("\\", "/")
        if not rel.startswith("assets/"):
            return None
        path = os.path.normpath(os.path.join(self.folder, rel))
        root = os.path.normpath(self.assets_dir) + os.sep
        return path if path.startswith(root) else None

    def unique_asset(self, name, sub=""):
        """A free "assets/<sub>/<name>" (adds -2, -3 ... if taken) and its path on disk."""
        base, ext = os.path.splitext(os.path.basename(name.replace("\\", "/")))
        base = "".join(ch if ch.isalnum() or ch in " -_.()" else "_" for ch in base).strip() or "file"
        folder = os.path.join(self.assets_dir, sub) if sub else self.assets_dir
        os.makedirs(folder, exist_ok=True)
        n, candidate = 1, base + ext.lower()
        while os.path.exists(os.path.join(folder, candidate)):
            n += 1
            candidate = f"{base}-{n}{ext.lower()}"
        rel = "/".join(p for p in ("assets", sub.replace(os.sep, "/"), candidate) if p)
        return rel, os.path.join(folder, candidate)

    def touch_assets(self):
        """Files were added or changed: tell the pages."""
        with self.lock:
            self.changed()

    def delete_asset(self, rel):
        path = self.asset_path(rel)
        if not path or not os.path.exists(path):
            raise KeyError("No such file")
        if os.path.isdir(path):
            shutil.rmtree(path)
        else:
            os.remove(path)
        with self.lock:
            self.changed()

    def used_assets(self):
        """Every "assets/..." the project refers to."""
        found = set()

        def walk(v):
            if isinstance(v, dict):
                for x in v.values():
                    walk(x)
            elif isinstance(v, list):
                for x in v:
                    walk(x)
            elif isinstance(v, str) and v.startswith("assets/"):
                found.add(v)
        with self.lock:
            walk(self.data)
        return found
