"""owen, 2026-12-01: player cams popping in and out with the spectated
player tracking; agent select names not all filling in and the hover /
locked highlight flickering."""

import os
import tempfile
import unittest
from unittest import mock

from valhud.cams import match_players
from valhud.config import Config
from valhud.steady import ObservedKeeper, Steady

FIXTURES = os.path.join(os.path.dirname(__file__), "fixtures", "agent_select")


class SteadyTests(unittest.TestCase):
    def test_new_card_needs_two_looks_gone_needs_a_moment(self):
        s = Steady(confirm=2, lose_after=0.8)
        self.assertEqual(s.see(("Jett", "attackers"), 0.0), ("Jett", "attackers"))   # from nothing: at once
        self.assertEqual(s.see(("Sage", "attackers"), 0.1), ("Jett", "attackers"))   # one look: not yet
        self.assertEqual(s.see(("Jett", "attackers"), 0.2), ("Jett", "attackers"))
        self.assertEqual(s.see(("Sage", "attackers"), 0.3), ("Jett", "attackers"))
        self.assertEqual(s.see(("Sage", "attackers"), 0.4), ("Sage", "attackers"))   # twice running
        # The card missed for a few looks (a flash over it): kept.
        for t in (0.5, 0.6, 0.7, 1.0):
            self.assertEqual(s.see(None, t), ("Sage", "attackers"))
        self.assertEqual(s.see(("Sage", "attackers"), 1.1), ("Sage", "attackers"))
        # Gone for good (free cam).
        s.see(None, 2.0)
        self.assertEqual(s.see(None, 2.5), ("Sage", "attackers"))
        self.assertIsNone(s.see(None, 2.9))


class ObservedKeeperTests(unittest.TestCase):
    def test_holds_through_a_reading_that_places_nobody(self):
        k = ObservedKeeper()
        a, b = {"team": "left", "slot": 1}, {"team": "right", "slot": 3}
        self.assertEqual(k.see(a, False, at=10.0, now=10.0), a)
        self.assertEqual(k.see(None, False, at=10.5, now=10.5), a)     # read, but matched nobody: held
        self.assertEqual(k.see(None, False, at=11.5, now=11.5), a)
        self.assertIsNone(k.see(None, False, at=12.5, now=12.5))       # still nobody after HOLD
        self.assertEqual(k.see(b, False, at=13.0, now=13.0), b)        # a straight cut to another
        self.assertIsNone(k.see(None, True, at=13.1, now=13.1))        # free cam: gone at once
        self.assertEqual(k.see(a, False, at=14.0, now=14.0), a)
        self.assertIsNone(k.see(a, False, at=14.0, now=17.5))          # readings stopped coming


class CamSeatTests(unittest.TestCase):
    def test_cam_keeps_its_seat_through_a_misread_name(self):
        mem = {}
        players = [{"team": "left", "slot": 1, "name": "Juwan"}, {"team": "left", "slot": 2, "name": "Bolt"}]
        self.assertEqual(match_players(["Juwan#NA1"], players, mem, now=0)["Juwan#NA1"]["slot"], 1)
        misread = [{"team": "left", "slot": 1, "name": "Jvw"}, {"team": "left", "slot": 2, "name": "Bolt"}]
        self.assertEqual(match_players(["Juwan#NA1"], misread, mem, now=5)["Juwan#NA1"]["slot"], 1)
        # Not another player's seat, and not for ever.
        self.assertEqual(match_players(["Juwan#NA1", "Jvw#EU"], misread, mem, now=6)["Jvw#EU"]["slot"], 1)
        self.assertNotIn("Juwan#NA1", match_players(["Juwan#NA1", "Jvw#EU"], misread, mem, now=6))
        self.assertNotIn("Juwan#NA1", match_players(["Juwan#NA1"], misread, {}, now=5))
        mem2 = {}
        match_players(["Juwan#NA1"], players, mem2, now=0)
        self.assertNotIn("Juwan#NA1", match_players(["Juwan#NA1"], misread, mem2, now=60))

    def test_app_spectating_held_through_a_bad_read(self):
        from valhud.app import HudApp
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Config(os.path.join(tmp, "config.json"))
            cfg.update({"output_dir": os.path.join(tmp, "out"),
                        "player_names": {"left": ["Ace", "Bolt", "", "", ""], "right": ["", "Grit", "", "", ""]}})
            app = HudApp(cfg)
            app.updater.check_in_background = lambda: None
            app.ingest({"source": "test", "players": [{"team": "right", "slot": 2, "agent": "Sage"}]})
            self.assertEqual(app.ingest({"source": "observer", "spectating": {"text": "SCC Grit 100"}})["observed"], "Grit")
            # A look that reads garbage: Grit stays on air.
            self.assertEqual(app.ingest({"source": "observer", "spectating": {"text": "#%! 1OO"}})["observed"], "Grit")
            # Free cam: off.
            self.assertIsNone(app.ingest({"source": "observer", "spectating": {"text": ""}})["observed"])


class FakeOcr:
    """Windows' text recognition stand-in: each name box reads as given."""

    def __init__(self, texts):
        self.texts = list(texts)

    def words(self, img):
        t = self.texts.pop(0) if self.texts else ""
        return [(t, 0, 0)] if t else []


class SelectNameTests(unittest.TestCase):
    def test_snap_name(self):
        from valhud.selectreader import snap_name
        known = ["Juwan", "snappypikachu", "HelicoptaMonkey", "Bolt", "Boltz"]
        self.assertEqual(snap_name("juwan", known), "Juwan")
        self.assertEqual(snap_name("Juw", known), "Juwan")                  # cut short
        self.assertEqual(snap_name("snappypikachL", known), "snappypikachu")
        self.assertEqual(snap_name("HelicoptaMonl<ey", known), "HelicoptaMonkey")
        self.assertIsNone(snap_name("Bol", known))                         # two names start so
        self.assertIsNone(snap_name("Someone", known))
        self.assertIsNone(snap_name("Juw", []))

    def test_known_name_counts_on_the_first_read(self):
        from PIL import Image
        from valhud import selectreader
        img = Image.open(os.path.join(FIXTURES, "mixed_38.webp"))
        names = {}
        with mock.patch.object(selectreader, "read_name", lambda f, side, row, ocr, layout=None: "Kirimitos"
                               if (side, row) == ("defenders", 2) else ""):
            r = selectreader.read(img, FakeOcr([]), names, known=["KirimitosaOBS", "mimiQ"])
        p = [p for p in r["players"] if (p["team"], p["slot"]) == ("defenders", 3)][0]
        self.assertEqual(p["name"], "KirimitosaOBS")
        # Without the known names, one read isn't enough.
        names = {}
        with mock.patch.object(selectreader, "read_name", lambda f, side, row, ocr, layout=None: "Kirimitos"):
            r = selectreader.read(img, FakeOcr([]), names)
        self.assertNotIn("name", r["players"][2])

    def test_cut_short_name_put_right_once_known(self):
        from PIL import Image
        from valhud import selectreader
        img = Image.open(os.path.join(FIXTURES, "mixed_38.webp"))
        names = {("defenders", 0): "mim", ("checked", "defenders", 0): 0}
        with mock.patch.object(selectreader, "read_name", lambda *a, **k: "mim"):
            r = selectreader.read(img, FakeOcr([]), names, known=["mimiQ"])
        self.assertEqual(r["players"][0]["name"], "mimiQ")

    def test_app_replies_with_known_names(self):
        from valhud.app import HudApp
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Config(os.path.join(tmp, "config.json"))
            cfg.update({"output_dir": os.path.join(tmp, "out"), "left": {"name": "Saints"},
                        "team_igns": {"saints": "Juwan"},
                        "player_names": {"left": ["", "Bolt", "", "", ""], "right": ["", "", "", "", ""]}})
            app = HudApp(cfg)
            app.updater.check_in_background = lambda: None
            reply = app.ingest({"source": "screen", "agent_select": {"active": True}})
            self.assertIn("Juwan", reply["known_names"])
            self.assertIn("Bolt", reply["known_names"])


class SelectLockTests(unittest.TestCase):
    def frame(self, name):
        from PIL import Image
        return Image.open(os.path.join(FIXTURES, name + ".webp"))

    def test_locked_in_squares(self):
        from valhud.reader import Frame
        from valhud.selectreader import locked_count
        counts = {n: locked_count(Frame(self.frame(n))) for n in ("mixed_38", "hover_62", "locked_00",
                                                                  "attackers_higher_69", "loading")}
        self.assertEqual(counts["mixed_38"], {"defenders": 3, "attackers": 3})
        self.assertEqual(counts["hover_62"], {"defenders": 0, "attackers": 0})
        self.assertEqual(counts["locked_00"], {"defenders": 5, "attackers": 5})
        self.assertEqual(counts["attackers_higher_69"], {"defenders": 4, "attackers": 5})
        self.assertEqual(counts["loading"], {})

    def test_squares_say_how_many_cards_are_locked(self):
        from valhud import selectreader
        from valhud.reader import SelectTracker
        sent = []
        t = SelectTracker(lambda u: sent.append(u))
        t.check(self.frame("hover_62"), None)
        # The squares say everyone's locked: shown locked on the first read.
        t.check(self.frame("locked_00"), None)
        last = sent[-1]["agent_select"]["players"]
        self.assertTrue(all(p["locked"] for p in last))
        # A card read locked when the squares say none on that side are: not locked.
        sent.clear()
        t = SelectTracker(lambda u: sent.append(u))
        real = selectreader.locked_count
        with mock.patch.object(selectreader, "locked_count", lambda f: dict(real(f), defenders=2)):
            t.check(self.frame("mixed_38"), None)
            t.check(self.frame("mixed_38"), None)
        d = [p for p in sent[-1]["agent_select"]["players"] if p["team"] == "defenders"]
        self.assertEqual(sum(p["locked"] for p in d), 2)

    def test_hover_kept_while_its_portrait_fades(self):
        from valhud.reader import SelectTracker
        sent = []
        t = SelectTracker(lambda u: sent.append(u))
        t.check(self.frame("hover_62"), None)
        t.check(self.frame("hover_62"), None)
        # hover_80: the defenders' hovered portraits faded out (read as empty).
        t.check(self.frame("hover_80"), None)
        t.check(self.frame("hover_80"), None)
        first = sent[-1]["agent_select"]["players"][0]
        self.assertEqual((first["agent"], first["locked"]), ("Brimstone", False))
        t._blank_since = {k: v - 5 for k, v in t._blank_since.items()}
        t.check(self.frame("hover_80"), None)
        t.check(self.frame("hover_80"), None)
        self.assertEqual(sent[-1]["agent_select"]["players"][0]["agent"], "")


if __name__ == "__main__":
    unittest.main()
