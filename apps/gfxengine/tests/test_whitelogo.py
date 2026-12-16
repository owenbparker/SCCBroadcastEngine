"""Sponsor logos drawn white key out a badge's background (no white blobs):
the same code in every place that draws them white, and the engine tells
game HUDs which keep their colours (Global's "White logos in footers")."""

import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
APPS = os.path.dirname(os.path.dirname(HERE))
START = "  // --- white logo ---"
END = "  // --- end white logo ---"
PLACES = [("gfxengine", "web", "runtime.js"), ("hudbuilder", "web", "runtime.js"),
          ("valhud", "web", "scc2027", "scc2027.js"), ("lolhud", "web", "overlay_sponsor.js")]


def read(*parts):
    with open(os.path.join(APPS, *parts), encoding="utf-8") as f:
        return f.read()


def block(text):
    a = text.index(START)
    return text[a:text.index(END, a) + len(END)]


class WhiteLogoTest(unittest.TestCase):
    def test_same_code_everywhere(self):
        first = block(read(*PLACES[0]))
        for place in PLACES[1:]:
            self.assertEqual(block(read(*place)), first, "/".join(place))

    def test_no_plain_white_filter_left_on_sponsors(self):
        # (every white sponsor goes through paintWhite / whiteBadge)
        for place in PLACES:
            text = read(*place).replace(block(read(*place)), "")
            self.assertNotIn('"brightness(0) invert(1)"', text, "/".join(place))

    def test_hud_gets_which_keep_colours(self):
        sys.path.insert(0, os.path.dirname(APPS))
        from scc_shared.enginelink import save_sponsors
        g = {"sponsors": [{"logo_url": "http://e/a.png", "white": True}, {"logo_url": "http://e/b.png", "white": False},
                          {"logo_url": "http://e/c.png"}]}
        png = b"\x89PNG\r\n\x1a\n"
        with tempfile.TemporaryDirectory() as d:
            colour = []
            paths, _ = save_sponsors(g, lambda u: png, d, "sponsors/", None, colour)
            self.assertEqual(len(paths), 3)
            self.assertEqual(colour, [paths[1]])
            self.assertEqual(save_sponsors(g, lambda u: png, d, "sponsors/")[0], paths)   # (old callers unchanged)


if __name__ == "__main__":
    unittest.main()
