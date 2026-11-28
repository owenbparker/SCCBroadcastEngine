"""Small helpers for the game's picture (a 1920x1080 RGB numpy array):
colours, pixels and boxes."""

import re

import numpy as np


def hex_rgb(text):
    text = (text or "").strip().lstrip("#")
    if len(text) == 3:
        text = "".join(c * 2 for c in text)
    if not re.fullmatch(r"[0-9a-fA-F]{6}", text):
        raise ValueError(f"not a colour: {text!r}")
    return tuple(int(text[i:i + 2], 16) for i in (0, 2, 4))


def hex_list(text):
    out = []
    for token in re.split(r"[,\s;]+", text or ""):
        try:
            out.append(hex_rgb(token))
        except ValueError:
            pass
    return out


def rgb_hex(rgb):
    return "#%02X%02X%02X" % tuple(int(c) for c in rgb[:3])


def pixel(frame, x, y):
    h, w = frame.shape[:2]
    if 0 <= x < w and 0 <= y < h:
        return tuple(int(c) for c in frame[int(y), int(x), :3])
    return None


def matches(rgb, colour, tolerance):
    return rgb is not None and max(abs(a - b) for a, b in zip(rgb, colour)) <= tolerance


def crop(frame, x, y, w, h):
    """frame[y:y+h, x:x+w], padded with black where it runs off the picture."""
    x, y, w, h = int(x), int(y), max(1, int(w)), max(1, int(h))
    out = np.zeros((h, w, 3), dtype=np.uint8)
    fh, fw = frame.shape[:2]
    x0, y0, x1, y1 = max(0, x), max(0, y), min(fw, x + w), min(fh, y + h)
    if x1 > x0 and y1 > y0:
        out[y0 - y:y1 - y, x0 - x:x1 - x] = frame[y0:y1, x0:x1, :3]
    return out
