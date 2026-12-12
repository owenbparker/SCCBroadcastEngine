"""Show health: the pre-show checks (sccbe/health.py and the GFX Engine's
gfxengine/health.py) say green/amber/red for the right reasons."""

import os
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
if not os.environ.get("SCCBE_DATA"):
    os.environ["SCCBE_DATA"] = tempfile.mkdtemp(prefix="sccbe-health-test-")

from sccbe import parts as P  # noqa: E402

P.add_to_path()

from sccbe import health  # noqa: E402
from gfxengine import health as ehealth  # noqa: E402


class Fonts(unittest.TestCase):
    def test_found_standin_missing(self):
        fonts = [{"postscript": "Gotham-Bold", "family": "Gotham", "aliases": ["Gotham Bold"]},
                 {"postscript": "BioSans-Bold", "adobe": True, "local": ["Bio Sans Bold"]}]
        low, adobe = ehealth.font_names(fonts)
        self.assertEqual(ehealth.font_state("Gotham-Bold", low, adobe), "ok")
        self.assertEqual(ehealth.font_state("BioSans-Bold", low, adobe), "ok")
        self.assertEqual(ehealth.font_state("Inter", low, adobe), "ok")
        # (the engine's own copy of the same font)
        self.assertEqual(ehealth.font_state("OpenSauceOne-Bold", low, adobe), "ok")
        self.assertEqual(ehealth.font_state("Gotham-Medium", set(), set()), "Montserrat")
        self.assertIsNone(ehealth.font_state("DIN2014-Bold", low, adobe))

    def test_fonts_used(self):
        project = {"compositions": [
            {"name": "Footer", "layers": [{"type": "text", "font": "DIN2014-Bold"}, {"type": "rect"}]},
            {"name": "Hidden", "layers": [{"type": "text", "font": "Nope", "visible": False}]}]}
        self.assertEqual(ehealth.fonts_used(project), {"DIN2014-Bold": ["Footer"]})


class Watchers(unittest.TestCase):
    def test_kinds(self):
        obs = "Mozilla/5.0 Chrome/127.0.0.0 Safari/537.36 OBS/31.0.2"
        self.assertEqual(ehealth.kind_of_watcher({"ua": obs, "page": "http://pc:8782/output"}), "obs")
        self.assertEqual(ehealth.kind_of_watcher({"ua": "Edg/1", "page": "http://pc:8782/output?bus=program&monitor=1"}), "monitor")
        self.assertEqual(ehealth.kind_of_watcher({"ua": "Chrome", "page": "http://pc:8782/control"}), "control")
        self.assertEqual(ehealth.kind_of_watcher({"ua": "Chrome", "page": "http://pc:8782/output"}), "browser")


class Readers(unittest.TestCase):
    def test_val(self):
        ok = {"app": {"reader": {"available": True, "enabled": True, "status": "reading", "age": 1, "health": {"warn": False}}}}
        self.assertEqual(health.reader_val(ok)[0], "ok")
        off = {"app": {"reader": {"available": True, "enabled": False}}}
        self.assertEqual(health.reader_val(off)[0], "bad")
        wait = {"app": {"reader": {"available": True, "enabled": True, "status": "VALORANT isn't open"}}}
        self.assertEqual(health.reader_val(wait), ("warn", "VALORANT isn't open"))
        demo = {"app": {"mode": "demo", "reader": {}}}
        self.assertEqual(health.reader_val(demo)[0], "warn")

    def test_cod_rl_lol(self):
        self.assertEqual(health.reader_cod({"scanner": {"status": "Call Of Duty — 1920x1080 (WGC)", "fps": 20}})[0], "ok")
        self.assertEqual(health.reader_cod({"scanner": {"status": "Looking for the “Call of Duty” window"}})[0], "warn")
        self.assertEqual(health.reader_rl({"app": {"source": "game", "stats": {}}})[0], "ok")
        self.assertEqual(health.reader_rl({"app": {"source": None, "stats": {"error": "refused"}}})[0], "warn")
        self.assertEqual(health.reader_lol({"app": {"mode": "live"}, "detail": {"connected": True}})[0], "ok")

    def test_cams(self):
        none = {"config": {"cams": {"enabled": True}}, "cams": {"links": [], "publishers": []}}
        self.assertEqual(health.cams_check("val", none)[0], "warn")
        some = {"config": {"cams": {"enabled": True}}, "cams": {"links": [{"riot_id": "A#1", "link": "https://vdo.ninja/?view=a", "player": {}}],
                                                              "publishers": []}}
        self.assertEqual(health.cams_check("val", some)[0], "ok")
        off = {"config": {"cams": {"enabled": False}}, "links": [], "cams": []}
        self.assertEqual(health.cams_check("cod", off)[0], "off")
        self.assertIsNone(health.cams_check("rl", {}))


if __name__ == "__main__":
    unittest.main()
