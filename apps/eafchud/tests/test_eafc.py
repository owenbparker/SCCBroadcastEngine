"""The EA FC HUD: cams by team, the cam boxes and HALF TIME, what the engine gets."""

import os
import shutil
import tempfile
import unittest

from eafchud.app import EafcApp
from eafchud.cams import CamHub, team_key
from eafchud.config import Config


class HubTests(unittest.TestCase):
    def test_one_cam_per_team_the_newest_wins(self):
        hub = CamHub()
        hub.poll("a", team="Fuel", name="Kai", wait=0)
        hub.poll("b", team=" fuel ", name="Max", wait=0)
        self.assertEqual([(p["id"], p["name"]) for p in hub.publishers()], [("b", "Max")])
        self.assertEqual(hub.poll("a", wait=0)["messages"][0]["type"], "replaced")

    def test_leaving(self):
        hub = CamHub()
        hub.poll("a", team="Fuel", wait=0)
        hub.poll("a", team="", wait=0)
        self.assertEqual(hub.publishers(), [])

    def test_team_key(self):
        self.assertEqual(team_key("  St.  Clair Saints "), "st. clair saints")


class AppTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.app = EafcApp(Config(os.path.join(self.dir, "config.json")))
        self.app.engine.stop()
        self.app.config.update({"left": {"name": "St. Clair Saints", "player": "Hyper"},
                                "right": {"name": "Fuel", "player": ""}})

    def tearDown(self):
        self.app.stop()
        shutil.rmtree(self.dir, ignore_errors=True)

    def cam(self, peer, team, name=""):
        return self.app.cam_post("/api/cam/poll", {"id": peer, "team": team, "name": name, "label": "Cam", "wait": 0})

    def test_no_cams_no_boxes(self):
        f = self.app._engine_snapshot()["fields"]
        self.assertEqual((f["cam_left_has"], f["cam_right_has"]), ("", ""))

    def test_one_team_joins_only_its_box(self):
        r = self.cam("c1", "fuel", "Max")
        self.assertEqual(r["side"], "right")
        self.assertEqual([t["name"] for t in r["teams"]], ["St. Clair Saints", "Fuel"])
        f = self.app._engine_snapshot()["fields"]
        self.assertEqual((f["cam_left_has"], f["cam_right_has"]), ("", "1"))
        self.assertEqual(f["right_typed"], "Max")
        self.assertEqual(self.app.cams.publishers()[0]["team"], "Fuel")   # (kept as Global has it)

    def test_half_time_swaps_the_cams_not_the_teams(self):
        self.cam("c1", "St. Clair Saints", "Hyper")
        self.app.half_time()
        f = self.app._engine_snapshot()["fields"]
        self.assertEqual((f["cam_left_has"], f["cam_right_has"]), ("", "1"))
        self.assertEqual((f["cam_left_team"], f["cam_right_team"]), ("Fuel", "St. Clair Saints"))
        self.assertEqual(f["left_team"], "St. Clair Saints")   # (the bug's top team is still Global left)
        self.assertEqual(f["half"], "1")
        self.app.half_time()
        f = self.app._engine_snapshot()["fields"]
        self.assertEqual((f["cam_left_has"], f["half"]), ("1", ""))

    def test_cam_follows_its_team_when_global_swaps(self):
        self.cam("c1", "Fuel")
        self.app.config.update({"left": {"name": "Fuel"}, "right": {"name": "St. Clair Saints"}})
        self.assertEqual(self.app.box_cam("left")["id"], "c1")

    def test_name_typed_here_wins_and_hidden_cam(self):
        self.cam("c1", "Fuel", "Max")
        self.app.set_name("right", "Maxwell")
        self.assertEqual(self.app._engine_snapshot()["fields"]["right_typed"], "Maxwell")
        self.app.set_name("right", "")
        self.assertEqual(self.app._engine_snapshot()["fields"]["right_typed"], "Max")
        self.app.set_hidden("right", True)
        self.assertEqual(self.app._engine_snapshot()["fields"]["cam_right_has"], "")
        self.app.set_hidden("right", False)
        self.assertEqual(self.app._engine_snapshot()["fields"]["cam_right_has"], "1")

    def test_a_team_not_playing_shows_nowhere(self):
        r = self.cam("c1", "Someone Else")
        self.assertIsNone(r["side"])
        self.assertIsNone(self.app.box_cam("left"))
        self.assertIsNone(self.app.box_cam("right"))


if __name__ == "__main__":
    unittest.main()


class OverlayTests(unittest.TestCase):
    """The game HUD's own overlay (the bug and both cam boxes)."""

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.app = EafcApp(Config(os.path.join(self.dir, "config.json")))
        self.app.engine.stop()
        self.app.config.update({"left": {"name": "St. Clair Saints"}, "right": {"name": "Fuel"}})

    def tearDown(self):
        self.app.stop()
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_the_engine_is_offered_the_overlay_as_a_game_hud_graphic(self):
        hud = self.app._engine_snapshot()["hud"]
        self.assertEqual(hud["graphics"], [{"id": "hud", "name": "In-game HUD", "path": "/overlay", "kind": "overlay"}])

    def test_overlay_page_is_served(self):
        from eafchud.app import PAGES
        from eafchud.config import web_file
        self.assertEqual(PAGES["/overlay"], "overlay.html")
        for f in ("overlay.html", "assets/cam_border.png", "assets/cam_border_mask.svg"):
            self.assertTrue(web_file(f), f)

    def test_event_and_stage_from_global(self):
        g = {"left": {"name": "St. Clair Saints"}, "right": {"name": "Fuel"}, "event": "NACE", "stage": "Grand Finals"}
        self.app._engine_apply_global(g, lambda url: (_ for _ in ()).throw(OSError("offline")))
        cfg = self.app.config.get()
        self.assertEqual((cfg["event"], cfg["stage"]), ("NACE", "Grand Finals"))

    def test_cam_reports_are_logged_once(self):
        from eafchud import log as logmod
        self.app.cam_post("/api/cam/poll", {"id": "c1", "team": "Fuel", "label": "Cam", "wait": 0})
        before = len(logmod.since(0))
        for _ in range(3):
            self.app.cam_post("/api/cam/report", {"id": "page", "cam": "c1", "box": "right", "state": "playing"})
        lines = logmod.since(0)[before:]
        self.assertEqual(len(lines), 1)
        self.assertIn("Fuel's cam is playing in the right box", lines[0]["message"])
        with self.assertRaises(ValueError):
            self.app.cam_post("/api/cam/report", {"id": "page", "cam": "c1", "box": "middle", "state": "playing"})
