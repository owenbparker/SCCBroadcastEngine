"""The eyedropper and colour popup in Composer and HUD Builder (colorpick.js,
sccbe/eyedrop.py, web/winframe.js)."""
import filecmp
import os
import unittest

from sccbe import eyedrop, winframe

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GFX = os.path.join(ROOT, "apps", "gfxengine", "web")
HB = os.path.join(ROOT, "apps", "hudbuilder", "web")


class ColourPickTest(unittest.TestCase):
    def test_copies_match(self):
        self.assertTrue(filecmp.cmp(os.path.join(GFX, "colorpick.js"), os.path.join(HB, "colorpick.js"), shallow=False),
                        "apps/hudbuilder/web/colorpick.js differs from apps/gfxengine/web/colorpick.js: copy it over")

    def test_pages_load_it(self):
        for page in (os.path.join(GFX, "control.html"), os.path.join(HB, "app.html")):
            with open(page, encoding="utf-8") as f:
                self.assertIn("colorpick.js", f.read(), page)

    def test_colorref(self):
        self.assertEqual(eyedrop.colorref_hex(0x00332211), "#112233")
        self.assertEqual(eyedrop.colorref_hex(0), "#000000")
        self.assertEqual(eyedrop.colorref_hex(0x00FFFFFF), "#ffffff")
        self.assertIsNone(eyedrop.colorref_hex(0xFFFFFFFF))
        self.assertIsNone(eyedrop.colorref_hex(None))

    def test_window_api_has_the_eyedropper(self):
        api = winframe.WindowApi()
        for name in ("win_eyedrop", "win_eyedrop_peek", "win_eyedrop_cancel", "win_eyedrop_ok"):
            self.assertTrue(callable(getattr(api, name)), name)
        if not eyedrop.WIN:
            self.assertIsNone(api.win_eyedrop())
            self.assertFalse(api.win_eyedrop_ok())

    def test_top_window_answers_frames(self):
        with open(os.path.join(ROOT, "web", "winframe.js"), encoding="utf-8") as f:
            js = f.read()
        self.assertIn("sccbeEyedrop", js)
        self.assertIn("win_eyedrop", js)


if __name__ == "__main__":
    unittest.main()
