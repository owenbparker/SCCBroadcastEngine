"""VALORANT data fixes of 2026-12-01 (owen: post-game kills a kill or two
out, ults a point or two short when ready, the round history popping out
for a whole timeout). Fixtures are from owen's recordings of 2026-11-16
(Summit) and 2026-11-19 (Lotus)."""

import os
import tempfile
import unittest

from valhud.config import Config

HERE = os.path.dirname(__file__)


def image(*path):
    from PIL import Image
    return Image.open(os.path.join(HERE, "fixtures", *path))


def make_app(tmp, **cfg):
    from valhud.app import HudApp
    c = Config(os.path.join(tmp, "config.json"))
    c.update(dict({"output_dir": os.path.join(tmp, "out")}, **cfg))
    return HudApp(c)


class NeedsNumpy(unittest.TestCase):
    def setUp(self):
        try:
            import numpy  # noqa: F401
        except ImportError:
            self.skipTest("numpy not installed")


class UltReadyTests(NeedsNumpy):
    def test_ready_on_a_real_board(self):
        from valhud import reader
        f = reader.Frame(image("tab_scoreboard_ult_ready.webp"))
        self.assertTrue(reader.scoreboard_open(f))
        ready = [(side, r) for side in ("left", "right") for r in range(5)
                 if reader.ult_ready(reader.row_cell(f, side, r, "ult", 3))]
        self.assertEqual(ready, [("left", 0)])   # carley's READY; "7 / 8" and the rest aren't

    def test_numbers_are_never_ready(self):
        from valhud import reader
        for name in ("tab_scoreboard.png", "tab_scoreboard_regen.jpg", "tab_scoreboard_rifles.png"):
            f = reader.Frame(image(name))
            reader.scoreboard_open(f)
            for side in ("left", "right"):
                for r in range(5):
                    self.assertFalse(reader.ult_ready(reader.row_cell(f, side, r, "ult", 3)), (name, side, r))

    def test_ready_fills_the_ult(self):
        from valhud import reader
        update = reader.read_frame(image("tab_scoreboard_ult_ready.webp"))
        full = [p for p in update["players"] if p.get("ult_ready")]
        self.assertEqual(len(full), 1)
        p = full[0]
        if p.get("agent"):
            self.assertEqual(p["ult_points"], p["ult_max"])

    def test_merge_fills_it_without_the_agent(self):
        from valhud import game
        state = game.empty_state()
        state["players"][0].update(ult_points=6, ult_max=8)
        out = game.merge(state, {"players": [{"team": "left", "slot": 1, "ult_ready": True}]})
        self.assertEqual((out["players"][0]["ult_points"], out["players"][0]["ult_max"]), (8, 8))

    def test_a_changed_ult_needs_two_reads(self):
        from valhud import reader
        r = object.__new__(reader.ScreenReader)
        r.health = reader.ReadingHealth()

        def offer(**p):
            u = {"players": [dict({"team": "left", "slot": 1}, **p)]}
            r._steady_ults(u)
            return u["players"][0].get("ult_points"), u["players"][0].get("ult_ready")
        self.assertEqual(offer(ult_points=6, ult_max=8), (6, None))   # first reading counts
        self.assertEqual(offer(ult_points=8, ult_max=8), (None, None))  # one misread: held
        self.assertEqual(offer(ult_points=6, ult_max=8), (6, None))
        self.assertEqual(offer(ult_points=7, ult_max=8), (None, None))
        self.assertEqual(offer(ult_points=7, ult_max=8), (7, None))   # read twice: counts
        self.assertEqual(offer(ult_ready=True), (None, None))
        self.assertEqual(offer(ult_ready=True), (None, True))


class TimeoutBoardTests(NeedsNumpy):
    def test_nothing_read_off_a_board_under_the_banner(self):
        from valhud import reader
        # (round 6 of owen's Lotus recording: the board under TIMEOUT ACTIVE,
        # its round history under the countdown bar)
        update = reader.read_frame(image("timeout", "active_tab_open_board_covered.webp"))
        self.assertTrue(update["match"].get("timeout"))
        self.assertTrue(update["match"].get("scoreboard_open"))
        self.assertNotIn("rounds", update["match"])
        for p in update["players"]:
            for k in ("kills", "deaths", "assists", "ult_points", "ult_ready", "credits", "name"):
                self.assertNotIn(k, p)

    def rounds(self, n, kind="Elimination"):
        return [{"winner": "left", "win_type": kind} for _ in range(n)]

    def test_round_history_only_grows(self):
        from valhud import reader
        r = object.__new__(reader.ScreenReader)
        r.health = reader.ReadingHealth()
        r._score = (5, 0)

        def offer(rounds):
            u = {"match": {"rounds": rounds}}
            r._steady_rounds(u)
            return len(u["match"]["rounds"]) if "rounds" in u["match"] else None
        self.assertEqual(offer(self.rounds(5)), 5)
        self.assertEqual(offer(self.rounds(2)), 5)    # half covered (the timeout's bar): the five stay
        self.assertEqual(offer(self.rounds(0)), 5)
        self.assertEqual(r.health.held["rounds"], 2)   # (each different reading counted once)
        r._score = (6, 0)
        self.assertEqual(offer(self.rounds(6)), 6)    # the next round on
        self.assertEqual(offer(self.rounds(9)), 6)    # never more than played

    def test_a_misread_round_is_put_right_on_the_third_read(self):
        from valhud import reader
        r = object.__new__(reader.ScreenReader)
        r.health = reader.ReadingHealth()
        r._score = (3, 0)
        fixed = self.rounds(2) + self.rounds(1, "Deactivation")
        r._steady_rounds({"match": {"rounds": self.rounds(3)}})
        for want in ("Elimination", "Elimination", "Deactivation"):
            u = {"match": {"rounds": [dict(x) for x in fixed]}}
            r._steady_rounds(u)
            self.assertEqual(u["match"]["rounds"][2]["win_type"], want)

    def test_new_map_starts_it_again(self):
        from valhud import reader
        r = object.__new__(reader.ScreenReader)
        r.health = reader.ReadingHealth()
        r._score = (12, 10)
        r._steady_rounds({"match": {"rounds": self.rounds(22)}})
        r._score = (1, 0)
        u = {"match": {"rounds": self.rounds(1)}}
        r._steady_rounds(u)
        self.assertEqual(len(u["match"]["rounds"]), 1)


class SummaryScreenTests(NeedsNumpy):
    def test_found_on_the_summary_only(self):
        from valhud import reader
        for name in ("defeat_lotus.webp", "defeat_summit_hover.webp"):
            f = reader.Frame(image("summary", name))
            self.assertTrue(reader.summary_open(f), name)
            self.assertFalse(reader.in_match(f), name)
        for path in (("tab_scoreboard.png",), ("tab_scoreboard_ult_ready.webp",), ("timeout", "no_timeout_tab.webp"),
                     ("kill_feed_bar.png",)):
            self.assertFalse(reader.summary_open(reader.Frame(image(*path))), path)

    def test_kda_split_at_the_slashes(self):
        from valhud import reader
        # (the widths of each number: one digit or two)
        want = {"defeat_lotus.webp": ["18/11/5", "15/8/3", "13/9/5", "13/14/1", "12/6/5", "11/5/6", "9/14/3",
                                      "8/13/5", "5/14/8", "4/14/3"],
                "defeat_summit_hover.webp": ["22/1/4", "19/7/1", "13/6/5", "10/16/1", "9/7/5", "7/13/5", "5/13/3",
                                             "5/13/2", "4/7/4", "1/13/2"]}
        for name, rows in want.items():
            f = reader.Frame(image("summary", name))
            for i, kda in enumerate(rows):
                y = reader.SUMMARY_ROW0 + reader.SUMMARY_ROW_H * i
                for level in (150, 115):
                    cell = reader.ink(f.crop(reader.SUMMARY_COLS["kda"][0], y + 6, reader.SUMMARY_COLS["kda"][1],
                                             y + reader.SUMMARY_ROW_H - 6), 2, level)
                    nums = reader._kda_numbers(cell)
                    self.assertIsNotNone(nums, (name, i))
                    wide = [n.width > 22 for n in nums]
                    self.assertEqual(wide, [len(x) == 2 for x in kda.split("/")], (name, i, level))


class SummaryAppTests(unittest.TestCase):
    def live(self, app, players):
        app.ingest({"source": "screen", "players": players})

    def test_final_numbers_replace_the_live_ones(self):
        with tempfile.TemporaryDirectory() as tmp:
            app = make_app(tmp)
            self.live(app, [{"team": "left", "slot": 1, "name": "csuf | carley", "kills": 17, "deaths": 11, "assists": 5},
                            {"team": "left", "slot": 2, "name": "korosu", "kills": 15, "deaths": 8, "assists": 2},
                            {"team": "right", "slot": 1, "name": "SCC abruX", "kills": 4, "deaths": 13, "assists": 3}])
            app.series.stats = dict(app.fields)   # (the map's been won: its stats are kept)
            changed = app.summary_reading([
                {"name": "carley", "kills": 18, "deaths": 11, "assists": 5, "first_bloods": 1},
                {"name": "korosu", "kills": 15, "deaths": 8, "assists": 3, "first_bloods": None},
                {"name": "SCC abruX", "kills": 4, "deaths": 1, "assists": 3},     # "14" read as "1": too far off
                {"name": "nobody", "kills": 30, "deaths": 1, "assists": 1}])
            self.assertEqual(sorted(changed), [("left", 1), ("left", 2)])
            s = app.series.stats
            self.assertEqual((s["LEFT P1 K"], s["LEFT P1 FK"], s["LEFT P2 A"], s["RIGHT P1 D"]), (18, 1, 3, 13))
            self.assertEqual((app.fields["LEFT P1 K"], app.fields["LEFT P2 A"]), (18, 3))
            snap = app._engine_snapshot()["fields"]
            self.assertEqual(snap["LEFT P1 K"], 18)

    def test_names_that_could_be_two_players_are_left(self):
        with tempfile.TemporaryDirectory() as tmp:
            app = make_app(tmp)
            self.live(app, [{"team": "left", "slot": 1, "name": "Panda", "kills": 3},
                            {"team": "left", "slot": 2, "name": "Pandb", "kills": 3}])
            self.assertEqual(app.summary_reading([{"name": "Pandc", "kills": 4}]), [])


if __name__ == "__main__":
    unittest.main()
