"""Windows' own text recognition (Windows.Media.Ocr, the winrt packages) and
the helpers for reading text off the game's picture and comparing players'
in-game names.

The text can be light on dark or dark on light, so each box is turned into
black text on white by how far each pixel is from the box's own background
colour, then enlarged: what Windows reads best.
"""

import asyncio
import difflib
import re
import unicodedata

import numpy as np

from .detect import crop


class WindowsOcr:
    """Windows.Media.Ocr through the winrt packages."""

    def __init__(self):
        from winrt.windows.globalization import Language
        from winrt.windows.media.ocr import OcrEngine
        engine = OcrEngine.try_create_from_language(Language("en-US"))
        if engine is None:
            engine = OcrEngine.try_create_from_user_profile_languages()
        if engine is None:
            raise RuntimeError("Windows text recognition isn't installed for any of your languages")
        self.engine = engine

    def words(self, image):
        """[(text, x_centre, y_centre), ...] in the image's pixels."""
        from winrt.windows.graphics.imaging import BitmapAlphaMode, BitmapPixelFormat, SoftwareBitmap
        from winrt.windows.storage.streams import DataWriter
        rgba = image.convert("RGBA")
        writer = DataWriter()
        writer.write_bytes(rgba.tobytes("raw", "BGRA"))
        buffer = writer.detach_buffer()
        try:
            bitmap = SoftwareBitmap.create_copy_from_buffer(buffer, BitmapPixelFormat.BGRA8, rgba.width, rgba.height)
        except TypeError:
            bitmap = SoftwareBitmap(BitmapPixelFormat.BGRA8, rgba.width, rgba.height, BitmapAlphaMode.PREMULTIPLIED)
            bitmap.copy_from_buffer(buffer)

        async def run():
            return await self.engine.recognize_async(bitmap)

        result = asyncio.run(run())
        out = []
        for line in result.lines:
            for word in line.words:
                r = word.bounding_rect
                out.append((word.text, r.x + r.width / 2, r.y + r.height / 2))
        return out


def ink(cell, scale=3, level=90):
    """A cell of the picture as black text on white, enlarged: a pixel is ink
    when it's far (any channel by level or more) from the cell's background
    (its most common colour, roughly)."""
    from PIL import Image
    px = cell.astype(np.int16)
    flat = (px // 16).reshape(-1, 3)
    keys, counts = np.unique(flat[:, 0] * 256 + flat[:, 1] * 16 + flat[:, 2], return_counts=True)
    k = int(keys[counts.argmax()])
    sel = (flat[:, 0] * 256 + flat[:, 1] * 16 + flat[:, 2]) == k
    bg = px.reshape(-1, 3)[sel].mean(axis=0)
    far = np.abs(px - bg).max(axis=-1) >= level
    img = Image.fromarray(np.where(far, 0, 255).astype(np.uint8), "L")
    # (a margin round the text helps the recognition)
    out = Image.new("L", (img.width + 16, img.height + 16), 255)
    out.paste(img, (8, 8))
    return out.resize((out.width * scale, out.height * scale), Image.LANCZOS)


def clean_name(text):
    """What was read -> an in-game name: no row number in front, nothing but
    the characters names have."""
    text = unicodedata.normalize("NFKC", str(text or "")).strip()
    text = re.sub(r"^\d{1,2}\s+(?=\S)", "", text)      # the row number ("6 SHOTZZY")
    text = re.sub(r"[^\w.\-\[\]#|]+", "", text)
    return text[:24]


def read_cell(frame, box, ocr):
    if not box.get("enabled", True):
        return ""
    cell = crop(frame, box["x"], box["y"], box["w"], box["h"])
    words = sorted(ocr.words(ink(cell)), key=lambda w: w[1])
    return clean_name(" ".join(t for t, _, _ in words))


def key(name):
    """A name as it's compared: case, accents and look-alike characters aside."""
    text = unicodedata.normalize("NFKD", str(name or "")).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]", "", text).translate(str.maketrans({"0": "o", "1": "l", "i": "l", "|": "l", "5": "s", "8": "b"}))


def same_player(a, b):
    """Is name a the player named b? Names are read off the screen, so allow a
    misread letter in longer names, and a clan tag in front."""
    a, b = key(a), key(b)
    if not a or not b:
        return False
    if a == b or (len(a) >= 3 and (b.endswith(a) or a.endswith(b)) and abs(len(b) - len(a)) <= 5):
        return True
    return min(len(a), len(b)) >= 5 and difflib.SequenceMatcher(None, a, b).ratio() >= 0.8


def best_match(name, names):
    """The index in names of the one that's name (best match), or None."""
    if not key(name):
        return None
    best, score = None, 0.0
    for i, n in enumerate(names):
        if not n:
            continue
        if key(n) == key(name):
            return i
        if same_player(name, n):
            s = difflib.SequenceMatcher(None, key(name), key(n)).ratio()
            if s > score:
                best, score = i, s
    return best
