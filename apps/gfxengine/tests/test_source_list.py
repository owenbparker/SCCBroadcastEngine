"""Composer's Source / Live data lists: every value the engine has can be
picked or typed, and the Stats table has each player's K/D/A together."""

import os
import re
import unittest

from gfxengine import stats

from test_stats_r6 import fields

WEB = os.path.join(os.path.dirname(__file__), "..", "web")


def read(name):
    with open(os.path.join(WEB, name), encoding="utf-8") as f:
        return f.read()


class KDA(unittest.TestCase):
    def test_player_team_and_mvp(self):
        data = stats.read("r6", fields())
        table = dict((r[0], r[1]) for r in stats.rows(dict(data, source="R6 HUD", at=0), live=False))
        self.assertEqual(table["Left player 1 K/D/A"], "10/6/2")
        self.assertEqual(table["Left player 1 kills"], "10")
        self.assertEqual(table["Right player 5 assists"], "2")
        self.assertEqual(table["Left K/D/A"], "50/30/10")
        self.assertEqual(table["MVP K/D/A"], "10/6/2")

    def test_listed_before_a_game(self):
        keys = [r[0] for r in stats.rows(None, False)]
        for k in ("Left player 1 K/D/A", "Right player 5 headshot", "Left player 3 kills"):
            self.assertIn(k, keys)
        self.assertEqual(len(keys), len(set(keys)))


class Lists(unittest.TestCase):
    def test_source_is_a_box_to_type_in(self):
        js = read("composer.js")
        body = js[js.index("function assetSelect"):js.index("function bind(")]
        self.assertIn("LiveData.combo(", body)
        self.assertNotIn('h("select"', body)

    def test_every_table_listed(self):
        js = read("livedata.js")
        self.assertIn("Object.keys(tables)", js)
        self.assertRegex(js, r"return \{[^}]*\bcombo\b")
        # (the Data page lists the engine's and the games' tables)
        self.assertIn("Games connected", read("pages.js"))


if __name__ == "__main__":
    unittest.main()
