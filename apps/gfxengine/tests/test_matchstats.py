"""Saved match stats: Save stats and export data, Recent Results and Head to Head from them."""
import io
import json
import os
import shutil
import tempfile
import unittest
import zipfile

from gfxengine import globalcfg, matchstats, matchup, results


def g_with(left, right, ls=0, rs=0, stage="Week 1", game="VALORANT", **extra):
    g = globalcfg.clean({"left": {"name": left, "score": ls, "game": game}, "right": {"name": right, "score": rs, "game": game},
                         "stage": stage, "event": "NACE", **extra})
    return g


def val_stats(lp, rp, ls=13, rs=7):
    def side(players, score):
        return {"score": score, "players": [{"name": n, "character": "Jett", "icon": "", "stats": list(kda), "extra": "",
                                             "values": {"acs": acs, "fk": 1, "adr": None}} for n, kda, acs in players]}
    return {"game": "valorant", "titles": ["KILLS", "DEATHS", "ASSISTS"], "left": side(lp, ls), "right": side(rp, rs)}


SAINTS = {"name": "St. Clair Saints", "game": "VALORANT", "players": [{"name": "Jazii", "ign": "jazii#NA1", "photo": ""}, {"name": "Bo", "ign": "bo", "photo": ""}]}
FUEL = {"name": "Fuel", "game": "VALORANT", "players": [{"name": "Kale", "ign": "kale", "photo": ""}]}


class MatchStatsTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.store = matchstats.MatchStore(self.dir)

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def save(self, ls, rs, lp, rp, left="St. Clair Saints", right="Fuel", stage="Week 1"):
        return self.store.save(g_with(left, right, ls, rs, stage), val_stats(lp, rp), {"VAL": {"game": "valorant", "rows": [["Field", "Value"], ["MAP 1", "Ascent"]]}}, "SCC", "Fall")

    def test_save_series_and_results(self):
        a = self.save(1, 0, [("jazii", (20, 10, 5), 250), ("bo", (10, 12, 3), 180)], [("kale", (15, 14, 2), 230)])
        b = self.save(2, 0, [("jazii", (30, 10, 5), 300), ("bo", (12, 12, 3), 190)], [("kale", (9, 14, 2), 150)])
        self.assertEqual(a["series_id"], b["series_id"])
        self.assertEqual(b["map"], 2)
        self.assertEqual(a["hud"]["VAL"]["fields"]["MAP 1"], "Ascent")
        # kept on disk, read back
        again = matchstats.MatchStore(self.dir)
        self.assertEqual(len(again.all()), 2)
        rs = matchstats.results_list(again.all())
        self.assertEqual(len(rs), 1)
        self.assertEqual((rs[0]["score1"], rs[0]["score2"]), ("2", "0"))
        t = dict(results.rows(rs, "Fuel", title="X", source="recent")[1:])
        self.assertEqual(t["Match 1 score"], "0-2")
        self.assertEqual(t["Match 1 result"], "L")
        self.assertEqual(t["Source"], "recent")

    def test_h2h_recent_last_n(self):
        self.save(2, 0, [("jazii", (20, 10, 5), 250)], [("kale", (10, 10, 0), 200)], stage="Week 1")
        self.save(0, 2, [("jazii", (10, 10, 5), 150)], [("kale", (30, 10, 0), 300)], stage="Week 2")
        g = g_with("St. Clair Saints", "Fuel", game="VALORANT", h2h={"mode": "recent", "count": 1})
        find = lambda side: SAINTS if side == "left" else FUEL   # noqa: E731
        named = lambda team, n: next((p for p in team["players"] if p["ign"].split("#")[0] == n.lower()), None)   # noqa: E731
        t = dict(matchup.h2h_rows(g, None, find, named, self.store.all())[1:])
        self.assertEqual(t["Status"], "RECENT")
        self.assertEqual(t["Source"], "LAST 1 MATCH")
        self.assertEqual(t["Left name"], "Jazii")
        self.assertEqual(t["Left row 1"], "10/10/5")      # only the latest match
        self.assertEqual(t["Right row 4"], "300")
        g["h2h"]["count"] = -1
        t = dict(matchup.h2h_rows(g, None, find, named, self.store.all())[1:])
        self.assertEqual(t["Left row 1"], "15/10/5")      # averaged over both
        self.assertEqual(t["Left games"], "2")
        self.assertEqual(t["Left row 4"], "200")
        self.assertEqual(t["Record"], "1-1")
        # this game (live) = as before
        g["h2h"]["count"] = 0
        t = dict(matchup.h2h_rows(g, val_stats([("jazii", (3, 1, 0), 99)], [("kale", (1, 3, 0), 50)]), find, named, self.store.all())[1:])
        self.assertEqual(t["Status"], "LIVE")
        self.assertEqual(t["Left row 1"], "3/1/0")

    def test_h2h_manual(self):
        g = g_with("St. Clair Saints", "Fuel", h2h={"mode": "manual", "left": "2",
                                                     "manual": {"titles": ["RATING", "", "", ""], "left": ["1.2", "", "", "250"], "right": ["0.9"]}})
        t = dict(matchup.h2h_rows(g, None, lambda s: SAINTS if s == "left" else FUEL, lambda *a: None, [])[1:])
        self.assertEqual(t["Status"], "MANUAL")
        self.assertEqual(t["Left name"], "Bo")
        self.assertEqual(t["Row 1 title"], "RATING")
        self.assertEqual(t["Row 2 title"], "FK")
        self.assertEqual((t["Left row 1"], t["Left row 4"], t["Right row 1"]), ("1.2", "250", "0.9"))

    def test_delete_keeps_file_and_export(self):
        a = self.save(1, 0, [("jazii", (20, 10, 5), 250)], [("kale", (15, 14, 2), 230)])
        z = zipfile.ZipFile(io.BytesIO(matchstats.export_zip(self.store.all())))
        self.assertEqual(sorted(z.namelist()), ["matches.csv", "matches.json", "players.csv"])
        self.assertIn("jazii", z.read("players.csv").decode("utf-8-sig"))
        self.assertEqual(json.loads(z.read("matches.json"))[0]["id"], a["id"])
        self.store.delete(a["id"])
        self.assertEqual(self.store.all(), [])
        self.assertTrue(os.path.isfile(os.path.join(self.dir, ".deleted", a["id"] + ".json")))
        self.assertEqual(self.store.restore_all(), 1)
        self.assertEqual(len(self.store.all()), 1)

    def test_old_global_still_cleans(self):
        g = globalcfg.clean({"h2h": {"left": "3", "right": "auto"}})
        self.assertEqual(g["h2h"]["mode"], "recent")
        self.assertEqual(g["h2h"]["count"], 0)
        self.assertEqual(g["h2h"]["left"], "3")
        self.assertEqual(g["results_src"], "manual")


if __name__ == "__main__":
    unittest.main()
