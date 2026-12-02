"""The series moving on by itself: maps from Map Bans, won maps, clearing."""

import os
import tempfile
import unittest

from valhud import game, series
from valhud.config import Config


def state(left, right):
    s = game.empty_state()
    s["connected"] = True
    s["match"]["score"] = {"left": left, "right": right}
    s["players"][0]["name"] = "Bolt"
    return s


class SeriesTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.cfg = Config(os.path.join(self.tmp.name, "config.json"))
        self.series = series.Series(self.cfg, lambda *a: None)

    def tearDown(self):
        self.tmp.cleanup()

    def test_map_winner(self):
        self.assertIsNone(series.map_winner({"left": 12, "right": 12}))
        self.assertIsNone(series.map_winner({"left": 13, "right": 12}))
        self.assertEqual(series.map_winner({"left": 13, "right": 11}), "left")
        self.assertEqual(series.map_winner({"left": 5, "right": 13}), "right")
        self.assertEqual(series.map_winner({"left": 15, "right": 13}), "left")
        self.assertIsNone(series.map_winner({"left": 14, "right": 13}))

    def test_maps_from_bans(self):
        steps = [{"map": m} for m in ("Abyss", "Bind", "Haven", "Lotus", "Corrode", "Summit", "")]
        self.cfg.update({"best_of": 3, "map_bans": {"team_a": "left", "bo3": {"steps": steps}}})
        self.series.sync_maps()
        maps = self.cfg.get()["maps"]
        self.assertEqual([m["name"] for m in maps], ["Haven", "Lotus", "Sunset"])   # Sunset: the one left
        self.assertEqual([m["picked_by"] for m in maps], ["left", "right", ""])

    def test_demo_match_maps_follow_map_bans(self):
        # (owen, 2026-11-19: in the demo match the board's map cards kept
        # the default Ascent / Bind / Haven)
        from valhud.app import HudApp
        from valhud.demo import DemoGame
        steps = [{"map": m} for m in ("Abyss", "Bind", "Corrode", "Haven", "Lotus", "Summit", "")]
        self.cfg.update({"best_of": 3, "output_dir": os.path.join(self.tmp.name, "out"),
                         "map_bans": {"team_a": "left", "bo3": {"steps": steps}}})
        app = HudApp(self.cfg, DemoGame(seed=1), mode="demo")
        app.refresh()
        maps = self.cfg.get()["maps"]
        self.assertEqual([m["name"] for m in maps], ["Corrode", "Haven", "Sunset"])
        self.assertEqual([m["picked_by"] for m in maps], ["left", "right", ""])

    def test_a_won_map_and_the_next_agent_select(self):
        self.cfg.update({"best_of": 3, "current_map": 0})
        fields = {"LEFT P1 K": 20}
        for score in ((10, 11), (11, 11), (12, 11)):
            self.series.watch(state(*score), fields)
        self.assertEqual(self.cfg.get()["left"]["wins"], 0)
        shown = self.series.watch(state(13, 11), fields)
        cfg = self.cfg.get()
        self.assertEqual(cfg["left"]["wins"], 1)
        self.assertEqual(cfg["maps"][0]["winner"], "left")
        self.assertEqual(cfg["maps"][0]["score"], {"left": 13, "right": 11})
        self.assertEqual(shown["players"][0]["name"], "Bolt")      # not cleared yet
        self.series.watch(state(13, 11), fields)
        self.assertEqual(self.cfg.get()["left"]["wins"], 1)          # counted once
        # A minute later the HUD clears; the stats stay.
        self.series.won_at -= series.CLEAR_AFTER
        shown = self.series.watch(state(13, 11), {"LEFT P1 K": 0})
        self.assertEqual(shown["players"][0]["name"], "")
        self.assertEqual(self.series.stats, fields)
        # The next map's agent select.
        self.assertTrue(self.series.agent_select_started())
        self.assertEqual(self.cfg.get()["current_map"], 1)
        self.assertIsNone(self.series.stats)
        self.assertEqual(self.series.watch(state(0, 0), fields)["players"][0]["name"], "Bolt")

    def test_timeouts_back_to_two_when_a_game_is_over(self):
        # (owen, 2026-12-02: once a game's over, both teams have two again)
        self.cfg.update({"best_of": 3, "current_map": 0, "timeouts": {"left": 0, "right": 1}, "timeout_call": "right"})
        for score in ((12, 11), (13, 11)):
            self.series.watch(state(*score), {})
        cfg = self.cfg.get()
        self.assertEqual((cfg["timeouts"], cfg["timeout_call"]), ({"left": 2, "right": 2}, ""))
        # Used again on map 2, then the series' last map...
        self.series.agent_select_started()
        self.cfg.update({"timeouts": {"left": 1, "right": 0}})
        self.series.watch(state(0, 0), {})
        for score in ((11, 12), (11, 13)):
            self.series.watch(state(*score), {})
        self.assertEqual(self.cfg.get()["timeouts"], {"left": 2, "right": 2})

    def test_timeouts_back_at_a_new_match(self):
        # The last map's over (no next map in the series) and a new match's
        # agent select starts: both teams' timeouts back.
        self.cfg.update({"best_of": 1, "current_map": 0})
        self.series.watch(state(12, 11), {})
        self.series.watch(state(13, 11), {})
        self.cfg.update({"timeouts": {"left": 1, "right": 0}, "tech_pause": True})   # (changed by hand after)
        self.assertTrue(self.series.agent_select_started())
        cfg = self.cfg.get()
        self.assertEqual((cfg["timeouts"], cfg["tech_pause"]), ({"left": 2, "right": 2}, False))

    def test_sudden_death_overtime(self):
        # A custom game with "win by two" off: 13-12 ends it, then agent select.
        self.cfg.update({"best_of": 3, "current_map": 0})
        for score in ((12, 12), (12, 13)):
            self.series.watch(state(*score), {})
        self.assertEqual(self.cfg.get()["right"]["wins"], 0)   # (could be win by two)
        self.series.agent_select_started()
        cfg = self.cfg.get()
        self.assertEqual((cfg["maps"][0]["winner"], cfg["maps"][0]["score"]), ("right", {"left": 12, "right": 13}))
        self.assertEqual((cfg["right"]["wins"], cfg["current_map"]), (1, 1))

    def test_a_misread_score_wins_nothing(self):
        self.series.watch(state(3, 2), {})
        self.series.watch(state(13, 2), {})
        self.assertEqual(self.cfg.get()["left"]["wins"], 0)

    def test_round_kills(self):
        s = state(0, 0)
        s["match"]["phase"] = "combat"
        s["players"][0]["kills"] = 4
        self.series.round_kills(s)
        self.assertEqual(s["players"][0]["round_kills"], 0)
        s["players"][0]["kills"] = 6
        self.series.round_kills(s)
        self.assertEqual(s["players"][0]["round_kills"], 2)
        s["match"]["score"] = {"left": 1, "right": 0}
        s["match"]["round"] = 2
        s["match"]["phase"] = "buy"
        self.series.round_kills(s)
        self.assertEqual(s["players"][0]["round_kills"], 0)

    def test_spent_in_the_buy_phase(self):
        s = state(1, 0)
        s["match"]["phase"] = "buy"
        s["match"]["round"] = 2
        s["players"][0]["credits"] = 3900
        self.series.round_kills(s)
        self.assertEqual(s["players"][0]["spent"], 0)
        s["players"][0]["credits"] = 400
        self.series.round_kills(s)
        self.assertEqual(s["players"][0]["spent"], 3500)
        s["players"][0]["credits"] = 1400   # (sold something back)
        self.series.round_kills(s)
        self.assertEqual(s["players"][0]["spent"], 2500)
        s["match"]["phase"] = "combat"
        self.series.round_kills(s)
        self.assertEqual(s["players"][0]["spent"], 0)

    def test_ace(self):
        s = state(0, 0)
        s["match"]["phase"] = "combat"
        s["match"]["round"] = 1
        s["players"][6]["kills"] = 1   # (not a new map)
        self.series.round_kills(s)
        self.assertNotIn("ace", s["match"])
        s["players"][2]["kills"] = 5
        self.series.round_kills(s)
        self.assertEqual(s["match"]["ace"], {"team": "left", "slot": 3, "round": 1, "n": 1})
        s["match"]["phase"] = "end"
        self.series.round_kills(s)
        self.assertEqual(s["match"]["ace"]["slot"], 3)   # (until the next round)
        s["match"]["round"] = 2
        s["match"]["phase"] = "buy"
        self.series.round_kills(s)
        self.assertNotIn("ace", s["match"])
        # The map's second ace (a 2v2: two kills is everyone).
        self.cfg.update({"team_size": 2})
        s["match"]["phase"] = "combat"
        self.series.round_kills(s)
        s["players"][6]["kills"] = 3
        self.series.round_kills(s)
        self.assertEqual(s["match"]["ace"], {"team": "right", "slot": 2, "round": 2, "n": 2})

    def test_first_kills(self):
        s = state(0, 0)
        p1, p6 = s["players"][0], s["players"][5]

        def step(phase, k1=None, k6=None, rnd=None):
            s["match"]["phase"] = phase
            if rnd is not None:
                s["match"]["round"] = rnd
            if k1 is not None:
                p1["kills"] = k1
            if k6 is not None:
                p6["kills"] = k6
            self.series.round_kills(s)
            return game.fields(s, self.cfg.get())

        step("buy", rnd=1)
        step("combat")
        step("combat", k6=1)                # round 1: right player 1 first
        step("combat", k1=1, k6=2)          # (more kills: not first)
        f = step("buy", rnd=2)
        self.assertEqual((p1["first_kills"], p6["first_kills"]), (0, 1))
        step("combat")
        f = step("combat", k1=2)            # round 2: left player 1 first
        step("combat", k6=3)
        self.assertEqual((f["LEFT P1 FK"], f["RIGHT P1 FK"]), (1, 1))
        step("buy", rnd=3)
        step("combat", k1=3, k6=4)          # two between reads: can't tell, nobody's
        f = step("buy", rnd=4)
        self.assertEqual((f["LEFT P1 FK"], f["RIGHT P1 FK"]), (1, 1))
        f = step("buy", rnd=1, k1=0, k6=0)  # a new map
        self.assertEqual((f["LEFT P1 FK"], f["RIGHT P1 FK"]), (0, 0))


if __name__ == "__main__":
    unittest.main()


class ManualMapsTests(unittest.TestCase):
    """Maps set by hand on the Control page (owen 2026-11-29): a backup for a
    map's end the reader didn't catch, and kept over what the reader sees."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.cfg = Config(os.path.join(self.tmp.name, "config.json"))
        self.series = series.Series(self.cfg, lambda *a: None)
        self.cfg.update({"best_of": 3, "current_map": 1, "maps": [
            {"name": "Haven", "picked_by": "left", "winner": "right", "score": {"left": 9, "right": 13}},
            {"name": "Lotus", "picked_by": "right", "winner": "", "score": None},
            {"name": "Sunset", "picked_by": "", "winner": "", "score": None}],
            "right": {"wins": 1}})

    def tearDown(self):
        self.tmp.cleanup()

    def edit(self, maps, current=None):
        self.cfg.update(series.edit_maps(self.cfg.get(), maps, current))
        return self.cfg.get()

    def test_fixing_a_wrong_result_moves_the_series_score(self):
        maps = self.cfg.get()["maps"]
        maps[0].update(score={"left": 14, "right": 12}, winner="left", manual=True)
        cfg = self.edit(maps)
        self.assertEqual(cfg["maps"][0]["score"], {"left": 14, "right": 12})
        self.assertTrue(cfg["maps"][0]["manual"])
        self.assertEqual((cfg["left"]["wins"], cfg["right"]["wins"]), (1, 0))

    def test_a_missed_map_typed_in(self):
        maps = self.cfg.get()["maps"]
        maps[1].update(score={"left": "13", "right": "7"}, winner="left", manual=True)
        cfg = self.edit(maps)
        self.assertEqual(cfg["maps"][1]["score"], {"left": 13, "right": 7})
        self.assertEqual((cfg["left"]["wins"], cfg["right"]["wins"]), (1, 1))
        f = game.fields(game.empty_state(), cfg)
        self.assertEqual((f["MAP 2 NAME"], f["MAP 2 SCORE LEFT"], f["MAP 2 SCORE RIGHT"]), ("Lotus", 13, 7))
        self.assertEqual(f["MAP 2 WINNER"], cfg["left"]["tricode"])
        self.assertEqual(f["MAP 3 SCORE LEFT"], "")

    def test_remove_and_reorder(self):
        maps = self.cfg.get()["maps"]
        cfg = self.edit([maps[1], maps[0]], current=0)   # (Sunset removed, Lotus first)
        self.assertEqual([m["name"] for m in cfg["maps"]], ["Lotus", "Haven"])
        self.assertEqual(cfg["current_map"], 0)
        self.assertEqual(cfg["right"]["wins"], 1)          # (Haven's win still counts)
        cfg = self.edit([cfg["maps"][0]])
        self.assertEqual(cfg["right"]["wins"], 0)          # (its map removed)

    def test_the_reader_leaves_a_manual_map_alone(self):
        maps = self.cfg.get()["maps"]
        maps[1].update(score={"left": 13, "right": 11}, winner="left", manual=True)
        self.edit(maps)
        for score in ((11, 12), (12, 12), (12, 13), (12, 14)):
            self.series.watch(state(*score), {})
        cfg = self.cfg.get()
        self.assertEqual((cfg["maps"][1]["winner"], cfg["maps"][1]["score"]), ("left", {"left": 13, "right": 11}))
        self.assertEqual((cfg["left"]["wins"], cfg["right"]["wins"]), (1, 1))
        self.assertTrue(self.series.won_at)               # (the HUD still clears after it)
        # Back to auto: the reader's next win counts again.
        maps = self.cfg.get()["maps"]
        maps[1].pop("manual")
        maps[1].update(winner="", score=None)
        self.edit(maps)
        self.series = series.Series(self.cfg, lambda *a: None)
        for score in ((12, 12), (12, 13), (12, 14)):
            self.series.watch(state(*score), {})
        cfg = self.cfg.get()
        self.assertEqual((cfg["maps"][1]["winner"], cfg["maps"][1]["score"]), ("right", {"left": 12, "right": 14}))

    def test_map_bans_keep_a_manual_map(self):
        maps = self.cfg.get()["maps"]
        maps[0].update(name="Bind", manual=True)
        self.edit(maps)
        steps = [{"map": m} for m in ("Abyss", "Ascent", "Haven", "Lotus", "Corrode", "Summit", "")]
        self.cfg.update({"map_bans": {"team_a": "left", "bo3": {"steps": steps}}})
        self.series.sync_maps()
        names = [m["name"] for m in self.cfg.get()["maps"]]
        self.assertEqual(names[0], "Bind")
        self.assertEqual(self.cfg.get()["maps"][0]["score"], {"left": 9, "right": 13})

    def test_clean_map(self):
        m = series.clean_map({"name": "Pearl", "winner": "up", "score": {"left": "x"}, "picked_by": 3})
        self.assertEqual(m, {"name": "Pearl", "picked_by": "", "winner": "", "score": None})
        self.assertEqual(series.clean_map({"score": {"left": "", "right": ""}})["score"], None)
