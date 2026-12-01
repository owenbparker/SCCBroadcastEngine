"""Reading a table of players off a picture of a game's scoreboard, with
Windows' built-in text recognition (Windows.Media.Ocr, nothing extra to
install). Shared by the Overwatch HUD (owhud/scoreboard.py) and the R6 HUD
(r6hud/scoreboard.py); each game's own layout (which number is which
column, which table is which team) is worked out there.

The text recognition finds the players' rows by their names, but it skips
short numbers standing on their own ("0", "5"), so each row's numbers are
then cut out of the picture one by one and read again in a made-up line of
words ("max 5 max 0 max 11,234 ..."), where they're read well.
"""

import asyncio
import re
import statistics

# The font the made-up lines are written in (a part sets it: its Inter.ttf).
FONT = None

# Letters the text recognition sometimes returns for digits.
_DIGITS = str.maketrans({"O": "0", "o": "0", "Q": "0", "l": "1", "I": "1", "|": "1", "i": "1", "S": "5",
                         "B": "8", "Z": "2", "z": "2", "g": "9"})
MAX_SIDE = 2600   # (the most Windows' text recognition takes)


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
        """[(text, x, y, w, h), ...] in the image's pixels."""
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
                out.append((word.text, r.x, r.y, r.width, r.height))
        return out


_ocr = None


def ocr_words(image):
    """The screenshot's words, [(text, x, y, w, h)] in its own pixels. It's read
    twice (as it is, and as dark text on white, enlarged as far as Windows
    allows); the reading with more player rows is kept."""
    global _ocr
    from PIL import ImageOps
    if _ocr is None:
        _ocr = WindowsOcr()
    scale = min(2.0, MAX_SIDE / max(image.width, image.height))
    big = image.convert("L").resize((int(image.width * scale), int(image.height * scale)))
    best = []
    for variant in (big, ImageOps.invert(ImageOps.autocontrast(big))):
        words = [(t, x / scale, y / scale, w / scale, h / scale) for t, x, y, w, h in _ocr.words(variant)]
        if len(_candidates(words)) > len(_candidates(best)):
            best = words
    return best


def quick_words(image, width=1920):
    """One quick reading of the whole picture (no second try): enough to tell
    whether a scoreboard is on it."""
    global _ocr
    if _ocr is None:
        _ocr = WindowsOcr()
    scale = min(1.0, width / image.width)
    small = image.convert("L")
    if scale < 1:
        small = small.resize((int(image.width * scale), int(image.height * scale)))
    return [(t, x / scale, y / scale, w / scale, h / scale) for t, x, y, w, h in _ocr.words(small)]


def board_rows(words, numbers=2):
    """How many lines look like a player's row on a scoreboard: a name and
    at least numbers numbers after it."""
    if not words:
        return 0
    tall = statistics.median(w[4] for w in words) or 1
    n = 0
    for line in _lines(words):
        for part in _split_rows(line, tall):
            toks = _tokens(part)
            while toks and _junk(toks[0]):
                toks = toks[1:]
            first = next((i for i, t in enumerate(toks) if number(t[0]) is not None), None)
            if first and sum(number(t[0]) is not None for t in toks[first:]) >= numbers:
                n += 1
    return n


def _junk(t):
    """Not part of a name: a number (the ultimate charge), or one or two
    stray letters (the recognition reading an icon; BattleTags have 3+)."""
    return number(t[0]) is not None or len(t[0].strip()) <= 2


def _candidates(words, any_line=False):
    """The lines that could be a player's: a name, then at least one number
    (any_line: or no number read at all, since lone digits are often missed).
    "numbers_only": a line of numbers whose name wasn't read with them."""
    out = []
    if not words:
        return out
    tall = statistics.median(w[4] for w in words) or 1
    for line in _lines(words):
        for part in _split_rows(line, tall):
            toks = all_toks = _tokens(part)
            while toks and _junk(toks[0]):
                toks = toks[1:]       # (the ultimate charge, an icon: before the name)
            first = next((i for i, t in enumerate(toks) if number(t[0]) is not None), None)
            name = [t for t in (toks if first is None and any_line else toks[:first or 0]) if not t[0].endswith("%")]
            if name:
                h = statistics.median(t[4] for t in name)
                out.append({"name": " ".join(t[0] for t in name), "y": line["y"], "h": h, "x": name[0][1],
                            "name_end": name[-1][1] + name[-1][3], "numbers": first is not None})
            elif any_line and sum(number(t[0]) is not None for t in all_toks) >= 2:
                nums = [t for t in all_toks if number(t[0]) is not None]
                out.append({"name": "", "y": line["y"], "h": statistics.median(t[4] for t in nums),
                            "x": nums[0][1], "numbers_only": True, "numbers": True})
    return out


# --- each row's numbers, cut out and read again ------------------------------

LABEL = "max"     # (letters the recognition doesn't take for digits)


def _ink(strip):
    """The strip's text as a mask (255 = text): whatever differs a lot from
    the strip's background, lighter or darker."""
    bg = _background(strip)
    return strip.convert("L").point(lambda v: 255 if abs(v - bg) > 70 else 0)


def _background(strip):
    """The strip's commonest brightness (its median)."""
    hist = strip.convert("L").histogram()
    half, acc = sum(hist) / 2, 0
    for v, n in enumerate(hist):
        acc += n
        if acc >= half:
            return v
    return 0


def blobs(strip, tall):
    """The strip's separate words (numbers): [(x0, x1)], left to right. Ink
    columns closer than ~half a letter's height belong together."""
    mask = _ink(strip)
    w, h = mask.size
    px = mask.load()
    cols = [sum(1 for y in range(h) if px[x, y]) for x in range(w)]
    out, start, gap = [], None, 0
    join = max(3, tall * 0.45)
    for x, c in enumerate(cols + [0] * int(join + 2)):
        if c:
            if start is None:
                start = x
            gap, end = 0, x
        elif start is not None:
            gap += 1
            if gap > join:
                ink = sum(cols[start:end + 1])
                # (text, not a block of another colour: not too wide, not solid)
                if ink >= 6 and 2 <= end - start <= tall * 8 and ink < 0.7 * h * (end + 1 - start):
                    out.append((start, end + 1))
                start = None
    return out


def pieces(strip, spans):
    """Each number cut out of the strip: black on white, 48 pixels high."""
    from PIL import ImageOps
    mask, bg = _ink(strip), _background(strip)
    contrast = strip.convert("L").point(lambda v: min(255, abs(v - bg) * 255 // 110))
    out = []
    for x0, x1 in spans:
        box = mask.crop((x0, 0, x1, mask.height)).getbbox() or (0, 0, x1 - x0, mask.height)
        crop = contrast.crop((x0, max(0, box[1] - 2), x1, min(mask.height, box[3] + 2)))
        scale = 48 / max(1, crop.height)
        out.append(ImageOps.invert(crop.resize((max(1, int(crop.width * scale)), 48))))
    return out


TIMES = 3     # (a lone digit is written 3 times: "5" -> "555", read like any number)


def single(piece):
    return piece.width < piece.height * 0.75


# Ways to write a number for the recognition, tried in turn until one reads:
# (written TIMES times?, height, letters thickened?). A lone digit always is.
VARIANTS = [(False, 48, False), (True, 48, False), (True, 34, False), (True, 48, True), (True, 64, False)]


def variant(piece, n):
    """The piece as VARIANTS[n] writes it, and whether it's repeated."""
    from PIL import ImageFilter
    repeat, height, thick = VARIANTS[n]
    repeat = repeat or single(piece)
    if height != piece.height:
        piece = piece.resize((max(1, piece.width * height // piece.height), height))
    if thick:
        piece = piece.filter(ImageFilter.MinFilter(3))
    return piece, repeat


def compose(piece, repeat=None):
    """One number between two label words ("max 5 max"), so it's read as
    part of a line rather than a lone digit. Even so, Windows' text
    recognition won't read a single digit, so one is written TIMES times."""
    from PIL import Image, ImageDraw, ImageFont
    H = piece.height
    if single(piece) if repeat is None else repeat:
        step = piece.width + max(2, H // 10)
        many = Image.new("L", (step * (TIMES - 1) + piece.width, H), 255)
        for i in range(TIMES):
            many.paste(piece, (i * step, 0))
        piece = many
    font = ImageFont.truetype(FONT, int(H * 0.72)) if FONT else ImageFont.load_default(int(H * 0.72))
    lw, gap = int(font.getlength(LABEL)), int(H * 0.6)
    img = Image.new("L", (40 + lw + gap + piece.width + gap + lw + 40, H + 60), 255)
    d = ImageDraw.Draw(img)
    d.text((40, 30 + H), LABEL, font=font, fill=0, anchor="ls")
    img.paste(piece, (40 + lw + gap, 30))
    d.text((40 + lw + gap + piece.width + gap, 30 + H), LABEL, font=font, fill=0, anchor="ls")
    return img


def read_number(words, repeated=False):
    """The number in a composed line's words (None: not read). repeated: it
    was written TIMES times; all the copies have to agree."""
    # (words without a digit go: the labels, and a comma read as a letter
    # that would land in the middle of the number)
    words = [w for w in words if w[0] == LABEL or re.search(r"\d", w[0].translate(_DIGITS))]
    text = "".join(w[0] for w in sorted(words, key=lambda w: w[1])).replace(LABEL, " ").strip()
    text = re.sub(r"^[^\dOoQlI|SBZzg]+|[^\dOoQlI|SBZzg,.]+$", "", text).replace(" ", "")
    if repeated:
        digits = re.sub(r"\D", "", text.translate(_DIGITS))
        n = len(digits) // TIMES
        if not n or len(digits) % TIMES or digits != digits[:n] * TIMES:
            return None
        text = digits[:n]
    return number(text)


debug = []     # (what the last screenshot's numbers were read as)


def _read_name(image, x0, x1, y, h):
    """A name the first reading missed: its part of the row read on its own,
    enlarged (the top line: a player's title can be under it)."""
    crop = image.crop((max(0, int(x0)), max(0, int(y - h * 1.3)), int(x1), min(image.height, int(y + h * 0.6))))
    crop = crop.convert("L").resize((crop.width * 2, crop.height * 2))
    lines = _lines([w for w in _ocr.words(crop) if not _junk(w)])
    return " ".join(w[0] for w in lines[0]["words"]) if lines else ""


def image_rows(image, words):
    """The players' rows, read from the picture: [{"name", "y", "x", "nums"}]."""
    rows, used = [], []
    cands = _candidates(words, any_line=True)
    named = [c for c in cands if c["name"]]
    name_x = statistics.median(c["x"] for c in named) if named else 0
    name_end = statistics.median(c["name_end"] for c in named) if named else 0
    name_h = statistics.median(c["h"] for c in named) if named else 0
    # Names with numbers first, then names alone (top down: a player's title
    # is under their name, part of their row), then numbers whose name wasn't read.
    order = sorted(cands, key=lambda c: (c.get("numbers_only", False), not c["numbers"], c["y"]))
    for c in order:
        if any(abs(c["y"] - y) < c["h"] * 1.2 for y, x in used if abs(x - c["x"]) < 400 or c.get("numbers_only")):
            debug.append(f"skip {c['name']!r}@{c['y']:.0f}: a row already read there")
            continue
        if c.get("numbers_only"):
            if not named or c["x"] < name_end:
                debug.append(f"skip numbers@{c['y']:.0f}: x {c['x']:.0f} < names' end {name_end:.0f}")
                continue
            # (the line's height is the digits'; a row is as tall as its name)
            h = max(c["h"], name_h)
            c = dict(c, x=name_x, name_end=name_end, h=h, name=_read_name(image, name_x - 4, c["x"] - h, c["y"], h))
        top, bottom = int(c["y"] - c["h"] * 0.9), int(c["y"] + c["h"] * 0.9)
        left = int(c["name_end"] + c["h"] * 0.3)
        strip = image.crop((left, max(0, top), image.width, min(image.height, bottom)))
        spans = blobs(strip, c["h"])
        # (the row ends at a gap far wider than between its columns: another table)
        for i in range(1, len(spans)):
            if spans[i][0] - spans[i - 1][1] > c["h"] * 9:
                spans = spans[:i]
                break
        if len(spans) < 4:
            debug.append(f"skip {c['name']!r}@{c['y']:.0f}: {len(spans)} pieces")
            continue
        values = []
        for piece in pieces(strip, spans):
            value = None
            for n in range(len(VARIANTS)):
                p, repeat = variant(piece, n)
                if n and repeat and VARIANTS[n - 1][1:] == VARIANTS[n][1:] and single(piece):
                    continue      # (the same as the last try)
                words = _ocr.words(compose(p, repeat))
                value = read_number(words, repeat)
                debug.append(f"{c['name']}: {' '.join(w[0] for w in words)!r} -> {value}")
                if value is not None:
                    break
            values.append(value)
        if sum(v is not None for v in values) < 4:
            continue      # (not a player's row)
        used.append((c["y"], c["x"]))
        nums = [(v, left + (a + b) / 2) for v, (a, b) in zip(values, spans)]
        rows.append({"name": c["name"], "y": c["y"], "x": c["x"], "nums": nums})
    return rows


def number(text):
    """"12,345" -> 12345; None if it isn't a number."""
    t = (text or "").strip().translate(_DIGITS)
    if not re.fullmatch(r"[\d][\d,.' ]*", t):
        return None
    return int(re.sub(r"\D", "", t))


def _lines(words):
    """Words in lines, top to bottom, each left to right."""
    if not words:
        return []
    tall = statistics.median(w[4] for w in words) or 1
    lines = []
    for w in sorted(words, key=lambda w: w[2] + w[4] / 2):
        yc = w[2] + w[4] / 2
        for line in lines:
            if abs(line["y"] - yc) < tall * 0.6:
                line["words"].append(w)
                break
        else:
            lines.append({"y": yc, "words": [w]})
    for line in lines:
        line["words"].sort(key=lambda w: w[1])
    return lines


def _split_rows(line, tall):
    """A line can be two tables' rows side by side: split it at a big gap
    before a name (words that aren't numbers after numbers)."""
    parts, cur = [], []
    for w in line["words"]:
        if cur and number(w[0]) is None and number(cur[-1][0]) is not None and w[1] - (cur[-1][1] + cur[-1][3]) > tall * 3:
            parts.append(cur)
            cur = []
        cur.append(w)
    return parts + [cur]


def _tokens(words):
    """The line's words with numbers split by the recognition joined up again
    ("12" ",345")."""
    out = []
    for w in words:
        t = w[0]
        if out and number(t) is not None and number(out[-1][0]) is not None and \
                (out[-1][0].endswith((",", ".")) or t.startswith((",", "."))):
            p = out[-1]
            out[-1] = (p[0] + t, p[1], p[2], w[1] + w[3] - p[1], max(p[4], w[4]))
        else:
            out.append(w)
    return out
