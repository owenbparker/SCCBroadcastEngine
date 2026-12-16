"""Teams tab "Overlay name" (a shorter name for the broadcast overlays) and
"Secondary colour", and each graphic's Primary/Secondary team colour pick."""

import os
import tempfile
import unittest

from gfxengine import globalcfg
from gfxengine.teams import Teams, colour2, overlay_name, roster_rows
from scc_shared.enginelink import _global_key, for_hud


class OverlayNameTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.teams = Teams(self.dir)

    def test_saved_and_read_back(self):
        self.teams.save([{"name": "The University of Mississippi", "short": "UM", "overlay": " Ole Miss ",
                          "color": "#14213d", "color2": "ce1126", "game": "VALORANT"},
                         {"name": "Winthrop University", "game": "VALORANT"}])
        again = Teams(self.dir).list()
        self.assertEqual((again[0]["overlay"], again[0]["color2"]), ("Ole Miss", "#ce1126"))
        self.assertEqual((again[1]["overlay"], again[1]["color2"]), ("", ""))
        # (blank: the name, the colour)
        self.assertEqual(overlay_name(again[1]), "Winthrop University")
        self.assertEqual(colour2(again[0]), "#ce1126")
        self.assertEqual(colour2({"color": "#111111"}), "#111111")
        with open(os.path.join(self.dir, "teams.csv"), encoding="utf-8") as f:
            head = f.readline()
        self.assertIn("Overlay name,Secondary colour", head)

    def test_old_csv_keeps_working_and_import_adds(self):
        # A teams.csv from before: no overlay name, nothing lost.
        with open(os.path.join(self.dir, "teams.csv"), "w", encoding="utf-8") as f:
            f.write("Name,Short name,Logo,Colour,Game,Player 1,Player 1 ID\nSt. Clair College,SCC,,#0b6b3a,VALORANT,Jazii,jazii#NA1\n")
        t = Teams(self.dir)
        self.assertEqual(t.list()[0]["overlay"], "")
        self.assertEqual(t.list()[0]["players"][0]["ign"], "jazii#NA1")
        t.import_csv("Team,Overlay,Secondary color,Game\nSt. Clair College,St Clair,#ffc52a,VALORANT\n")
        got = t.list()[0]
        self.assertEqual((got["overlay"], got["color2"], got["short"], got["color"]), ("St Clair", "#ffc52a", "SCC", "#0b6b3a"))
        self.assertEqual(got["players"][0]["name"], "Jazii")
        # (an import without the column keeps it)
        t.import_csv("Name,Short name\nSt. Clair College,SAINTS\n")
        self.assertEqual(t.list()[0]["overlay"], "St Clair")
        self.assertEqual(t.find("st clair")["name"], "St. Clair College")

    def test_global_rows(self):
        self.teams.save([{"name": "The University of Mississippi", "overlay": "Ole Miss", "color2": "#ce1126",
                          "game": "VALORANT"}])
        g = {"left": {"name": "The University of Mississippi", "color": "#14213d", "game": "VALORANT"},
             "right": {"name": "Not In The List", "color": "#b8191c"}}
        rows = dict(globalcfg.rows(g, "", self.teams.find)[1:])
        self.assertEqual(rows["Left name"], "The University of Mississippi")
        self.assertEqual(rows["Left overlay name"], "Ole Miss")
        self.assertEqual(rows["Left secondary color"], "#ce1126")
        self.assertEqual(rows["Right overlay name"], "Not In The List")
        self.assertEqual(rows["Right secondary color"], "#b8191c")
        # (no team list: still there)
        self.assertEqual(dict(globalcfg.rows(g)[1:])["Left overlay name"], "The University of Mississippi")
        rr = dict(roster_rows(self.teams.find("The University of Mississippi"), "left"))
        self.assertEqual(rr["Team overlay name"], "Ole Miss")

    def test_team_colour_picks(self):
        g = globalcfg.clean({"team_colours": {"c1": {"left": "secondary", "right": "primary"}, "c2": {"left": "bad"}, "": {"left": "secondary"}}})
        self.assertEqual(g["team_colours"], {"c1": {"left": "secondary"}})
        self.assertEqual(globalcfg.team_colour_rows(g), [["Graphic", "Left", "Right"], ["c1", "secondary", "primary"]])
        self.assertEqual(globalcfg.clean({})["team_colours"], {})

    def test_huds_show_the_overlay_name(self):
        g = {"left": {"name": "The University of Mississippi", "overlay": "Ole Miss", "short": "UM"},
             "right": {"name": "Winthrop University", "overlay": "Winthrop University"}}
        h = for_hud(g)
        self.assertEqual((h["left"]["name"], h["left"]["full_name"]), ("Ole Miss", "The University of Mississippi"))
        self.assertEqual(h["right"]["name"], "Winthrop University")
        self.assertEqual(for_hud(h), h)                    # (twice: the same)
        self.assertEqual(g["left"]["name"], "The University of Mississippi")   # (Global itself untouched)
        self.assertNotEqual(_global_key(for_hud(g)), _global_key(for_hud(dict(g, left=dict(g["left"], overlay="Rebels")))))
        old = {"left": {"name": "St. Clair College"}}      # (an older engine: no overlay name)
        self.assertEqual(for_hud(old)["left"]["name"], "St. Clair College")


if __name__ == "__main__":
    unittest.main()
