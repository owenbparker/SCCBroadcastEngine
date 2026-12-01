"""The R6 HUD: sides and overtime, the BLAST veto, the stats from match
replays, EPS, a won map going into the series, and the pages it serves."""

import json
import os
import tempfile
import unittest
import urllib.request

from r6hud import mapbans, reader, stats
from r6hud.config import Config


class SidesTests(unittest.TestCase):
    def test_swap_after_six_rounds(self):
        self.assertEqual(reader.sides("attack", 0, 0), "attack")
        self.assertEqual(reader.sides("attack", 3, 2), "attack")      # round 6
        self.assertEqual(reader.sides("attack", 4, 2), "defence")     # round 7
        self.assertEqual(reader.sides("defence", 5, 6), "attack")     # round 12

    def test_overtime_swaps_every_round(self):
        self.assertEqual(reader.sides("attack", 6, 6), "attack")
        self.assertEqual(reader.sides("attack", 7, 6), "defence")
        self.assertEqual(reader.sides("attack", 7, 7), "attack")
        self.assertEqual(reader.sides("attack", 6, 6, ot_left_side="defence"), "defence")
        self.assertEqual(reader.sides("attack", 7, 6, ot_left_side="defence"), "attack")

    def test_map_over(self):
        self.assertTrue(reader.map_over(7, 3))
        self.assertTrue(reader.map_over(4, 7))
        self.assertFalse(reader.map_over(6, 6))
        self.assertFalse(reader.map_over(7, 6))   # overtime: first to 8
        self.assertTrue(reader.map_over(8, 6))
        self.assertTrue(reader.map_over(7, 8))

    def test_parse(self):
        self.assertEqual(reader.parse_score(" 4 "), 4)
        self.assertEqual(reader.parse_score("O"), 0)
        self.assertIsNone(reader.parse_score("abc"))
        self.assertEqual(reader.parse_timer("1:19"), "1:19")
        self.assertEqual(reader.parse_timer("0.07"), "0:07")
        self.assertEqual(reader.parse_timer("45"), "0:45")
        self.assertEqual(reader.parse_timer(""), "")


def veto(cfg, bo, maps, sides=None):
    sides = sides or {}
    cfg["map_bans"][f"bo{bo}"] = {"steps": [{"map": m, "side": sides.get(i, "")} for i, m in enumerate(maps)]}
    return cfg


class MapBansTests(unittest.TestCase):
    def setUp(self):
        self.cfg = {"match": {"best_of": 3}, "map_bans": {"pool": None, "custom": [], "team_a": "left", "results": {}}}

    def test_four_bans_before_the_first_pick(self):
        for bo in (1, 3, 5):
            acts = [a for a, _, _ in mapbans.ORDER[bo]]
            self.assertEqual(acts[:4], ["ban"] * 4, bo)
            self.assertEqual(len(acts), 8 if bo == 1 else 9)
        self.assertEqual([a for a, _, _ in mapbans.ORDER[3]],
                         ["ban", "ban", "ban", "ban", "pick", "pick", "ban", "ban", "decider"])
        self.assertEqual([a for a, _, _ in mapbans.ORDER[5]],
                         ["ban", "ban", "ban", "ban", "pick", "pick", "pick", "pick", "decider"])

    def test_current_pool(self):
        self.assertEqual(len(mapbans.pool(self.cfg)), 9)
        for m in mapbans.CURRENT_POOL:
            self.assertTrue(mapbans.art_path(m), f"no picture of {m}")

    def test_decider_is_the_map_left_and_sides(self):
        p = mapbans.CURRENT_POOL
        veto(self.cfg, 3, p[:8], {4: "defence"})
        st = mapbans.steps(self.cfg, 3)
        self.assertEqual(st[8]["map"], p[8])
        self.assertTrue(st[8].get("auto"))
        # A's pick: B (right) picks the side; A gets the overtime side.
        self.assertEqual(st[4]["team"], "left")
        self.assertEqual(st[4]["side_team"], "right")
        self.assertEqual(st[4]["ot_team"], "left")
        ms = mapbans.maps(self.cfg, 3)
        self.assertEqual([m["map"] for m in ms], [p[4], p[5], p[8]])
        self.assertEqual(ms[0]["start"], {"right": "defence", "left": "attack"})
        self.assertTrue(ms[2]["decider"])
        self.assertEqual(ms[2]["side_team"], "left")   # (Team A unless set)

    def test_results_and_current_map(self):
        p = mapbans.CURRENT_POOL
        veto(self.cfg, 3, p[:8])
        self.cfg["map_bans"]["results"] = {"1": {"left": 7, "right": 4}}
        ms = mapbans.maps(self.cfg, 3)
        self.assertEqual(ms[0]["winner"], "left")
        self.assertEqual(mapbans.current(self.cfg, 3)["n"], 2)

    def test_maps_and_picks_set_by_hand(self):
        """The top bar's maps: the map and who picked it set on Maps (top bar) win over the veto."""
        p = mapbans.CURRENT_POOL
        veto(self.cfg, 3, p[:8])
        self.cfg["map_bans"]["picks"] = {"1": {"map": "Oregon", "by": "right"}, "2": {"by": "decider"},
                                         "3": {"map": "Not a map", "by": "left"}}
        ms = mapbans.maps(self.cfg, 3)
        self.assertEqual((ms[0]["map"], ms[0]["picked_by"], ms[0]["decider"]), ("Oregon", "right", False))
        self.assertEqual((ms[0]["veto_map"], ms[0]["veto_by"]), (p[4], "left"))
        self.assertEqual((ms[1]["map"], ms[1]["picked_by"], ms[1]["decider"]), (p[5], None, True))
        self.assertEqual((ms[2]["map"], ms[2]["picked_by"], ms[2]["decider"]), (p[8], "left", False))   # (unknown map: the veto's)
        self.cfg["map_bans"]["picks"] = {"1": {"map": "", "by": ""}}
        self.assertEqual((mapbans.maps(self.cfg, 3)[0]["map"], mapbans.maps(self.cfg, 3)[0]["picked_by"]), (p[4], "left"))


class ConfigUpgradeTests(unittest.TestCase):
    def test_cam_moves_down_only_if_never_moved(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "config.json")
            with open(path, "w") as f:
                json.dump({"overlay": {"layout": {"v": 1, "bar_y": 58, "cam_x": 812, "cam_y": 856, "cam_w": 296, "cam_h": 166}}}, f)
            lay = Config(path).get()["overlay"]["layout"]
            self.assertEqual((lay["cam_y"], lay["v"], lay["names_y"]), (878, 2, 56))
            with open(path, "w") as f:
                json.dump({"overlay": {"layout": {"v": 1, "cam_x": 700, "cam_y": 900, "cam_w": 296, "cam_h": 166}}}, f)
            lay = Config(path).get()["overlay"]["layout"]
            self.assertEqual((lay["cam_x"], lay["cam_y"]), (700, 900))

    def test_reading_boxes_move_only_if_never_moved(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "config.json")
            with open(path, "w") as f:
                json.dump({"reader": {"score_left": {"x": 812, "y": 14, "w": 70, "h": 52, "enabled": True},
                                      "score_right": {"x": 1000, "y": 30, "w": 70, "h": 52, "enabled": True}}}, f)
            rd = Config(path).get()["reader"]
            self.assertEqual((rd["score_left"]["x"], rd["score_left"]["y"]), (846, 62))
            self.assertEqual((rd["score_right"]["x"], rd["score_right"]["y"]), (1000, 30))


def rnd(kills, plants=(), team=None):
    """A round in r6-dissect's shape: kills [(killer, victim, time)]."""
    names = ["a1", "a2", "a3", "a4", "a5", "b1", "b2", "b3", "b4", "b5"]
    team = team or {n: 0 if n[0] == "a" else 1 for n in names}
    feed = [{"type": "Kill", "username": k, "target": v, "timeInSeconds": t, "headshot": False} for k, v, t in kills]
    feed += [{"type": "DefuserPlantComplete", "username": u, "timeInSeconds": 10} for u in plants]
    return {"players": [{"username": n, "teamIndex": team[n], "operator": "Ash" if n[0] == "a" else "Mute"} for n in names],
            "stats": [{"username": n, "score": 100, "assists": 0} for n in names], "matchFeedback": feed}


class StatsTests(unittest.TestCase):
    def test_round_entry_kost_trade(self):
        # a1 kills b1 (entry), b2 kills a1 (a trade), a2 trades b2 within 10 s;
        # a3 kills b4 much later (not traded); a5 plants.
        s = stats.round_stats(rnd([("a1", "b1", 150), ("b2", "a1", 140), ("a2", "b2", 135), ("a3", "b4", 60)], plants=["a5"]))
        self.assertEqual(s["a1"]["entry_kills"], 1)
        self.assertEqual(s["b1"]["entry_deaths"], 1)
        self.assertEqual(s["a1"]["kost"], 1)       # a kill (and traded)
        self.assertEqual(s["b1"]["kost"], 1)       # died, traded by b2
        self.assertEqual(s["b4"]["kost"], 0)       # died, not traded
        self.assertEqual(s["b3"]["kost"], 1)       # survived
        self.assertEqual(s["a5"]["plants"], 1)
        self.assertEqual(s["a1"]["op"], "Ash")

    def test_match_and_eps(self):
        total = stats.match_stats([rnd([("a1", "b1", 150)]), rnd([("a1", "b2", 150), ("b3", "a1", 100)])])
        a1 = total["a1"]
        self.assertEqual((a1["kills"], a1["deaths"], a1["rounds"], a1["entry_kills"]), (2, 1, 2, 2))
        self.assertEqual(stats.kd(a1), "2-1")
        self.assertEqual(stats.entry(a1), "2/0")
        self.assertEqual(stats.kost(a1), "100%")
        self.assertEqual(stats.kpr(a1), "1.00")
        self.assertGreater(stats.eps(a1), 100)
        a1["eps"] = 77
        self.assertEqual(stats.eps(a1), 77)       # typed in wins

    def test_series_adds_maps_up(self):
        def p(name, k, r, eps=""):
            return dict(stats.blank_player(name), kills=k, rounds=r, kost_rounds=r, eps=eps, ops=[["Ash", 1]])
        m1, m2 = stats.blank_map(), stats.blank_map()
        m1["left"][0] = p("Rexen", 9, 10, 100)
        m2["left"][0] = p("rexen", 3, 10, 50)
        s = stats.series({"maps": {"1": m1, "2": m2}})
        self.assertEqual(s["left"][0]["kills"], 12)
        self.assertEqual(s["left"][0]["eps"], 75)
        self.assertEqual(s["left"][0]["ops"], [["Ash", 2]])

    def test_typed_in(self):
        with tempfile.TemporaryDirectory() as tmp:
            st = stats.Stats(os.path.join(tmp, "stats.json"))
            st.set_player(1, "left", 0, {"name": "Rexen", "kills": "5", "ops": "Ash, Thermite", "eps": ""})
            self.assertEqual(st.get()["maps"]["1"]["left"][0]["ops"], [["Ash", 1], ["Thermite", 1]])


class AppTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from r6hud.app import HudApp, start
        cls.tmp = tempfile.TemporaryDirectory()
        cfg = Config(os.path.join(cls.tmp.name, "config.json"))
        cfg.update({"http_port": 8799, "https_port": 0})
        cls.app = HudApp(cfg, demo=False)
        cls.app.updater.check_in_background = lambda: None
        start(cls.app)
        cls.base = "http://127.0.0.1:" + str(cls.app.server.port)

    @classmethod
    def tearDownClass(cls):
        cls.app.stop()
        cls.tmp.cleanup()

    def post(self, path, body=None):
        req = urllib.request.Request(self.base + path, json.dumps(body or {}).encode(), {"Content-Type": "application/json"})
        return json.loads(urllib.request.urlopen(req, timeout=5).read())

    def test_observer_client(self):
        """GFX Controller or Observer Client (shows the GFX PC's HUD over the game; reads nothing here)."""
        for path in ("/start", "/observer"):
            self.assertIn(b"Observer", urllib.request.urlopen(self.base + path, timeout=5).read())
        port = self.app.server.port
        try:
            state = self.post("/api/role", {"role": "observer"})
            self.assertEqual(state["role"], "observer")
            self.assertTrue(self.app.scanner.paused)
            self.post("/api/config", {"changes": {"observer_url": "10.0.0.5"}})
            self.assertEqual(self.app.config.get()["observer_url"], "10.0.0.5")
            check = json.loads(urllib.request.urlopen(f"{self.base}/api/observer/check?url=127.0.0.1:{port}", timeout=5).read())
            self.assertFalse(check["ok"])
            state = self.post("/api/role", {"role": "gfx"})
            self.assertFalse(self.app.scanner.paused)
            check = json.loads(urllib.request.urlopen(f"{self.base}/api/observer/check?url=127.0.0.1:{port}", timeout=5).read())
            self.assertTrue(check["ok"], check)
            from r6hud.overlay_window import gfx_base_url
            self.assertEqual(gfx_base_url("10.0.0.5"), "http://10.0.0.5:8786")
        finally:
            self.post("/api/role", {"role": None})

    def test_pages(self):
        for path in ("/control", "/overlay", "/map-bans?bo=3", "/series-summary", "/api/summary", "/api/map-bans?bo=5",
                     "/cams.js", "/camlinks.js", "/ops/ash.png", "/mapbans/maps/" + mapbans.slug("Bank") + ".jpg"):
            r = urllib.request.urlopen(self.base + path, timeout=5)
            self.assertEqual(r.status, 200, path)
            self.assertGreater(len(r.read()), 100, path)
        v = json.loads(urllib.request.urlopen(self.base + "/api/map-bans?bo=5", timeout=5).read())
        self.assertEqual(v["format"], 5)
        self.assertEqual(len(v["steps"]), 9)

    def test_a_won_map_goes_into_the_series(self):
        app = self.app
        p = mapbans.CURRENT_POOL
        self.post("/api/match", {"changes": {"best_of": 3, "left": {"wins": 0}, "right": {"wins": 0}}})
        self.post("/api/config", {"changes": {"map_bans": {"bo3": {"steps": [{"map": m, "side": "attack" if i == 4 else ""}
                                                                             for i, m in enumerate(p[:8])]}}}})
        self.post("/api/rounds", {"left": 0, "right": 0})
        d = self.post("/api/rounds", {"left": 3, "right": 4})
        self.assertEqual(d["game"]["map"], p[4])
        self.assertEqual(d["game"]["left_start"], "defence")   # (B, the right team, picked attack)
        self.assertEqual(d["game"]["left_side"], "attack")     # round 8: swapped
        d = self.post("/api/rounds", {"left": 3, "right": 7})
        self.assertEqual(d["config"]["match"]["right"]["wins"], 1)
        self.assertEqual(d["config"]["map_bans"]["results"]["1"]["right"], 7)
        d = self.post("/api/rounds", {"left": 3, "right": 8})   # (a correction: not counted twice)
        self.assertEqual(d["config"]["match"]["right"]["wins"], 1)
        d = self.post("/api/rounds", {"left": 0, "right": 0})
        self.assertEqual(d["game"]["map_n"], 2)
        self.assertEqual(d["game"]["map"], p[5])

    def test_swap_sides_flips_picks(self):
        self.post("/api/config", {"changes": {"map_bans": {"picks": {"1": {"map": "Bank", "by": "left"}, "2": {"by": "decider"}}}}})
        self.app.swap_sides()
        picks = self.app.config.get()["map_bans"]["picks"]
        self.assertEqual(picks["1"], {"map": "Bank", "by": "right"})
        self.assertEqual(picks["2"], {"by": "decider"})
        self.app.swap_sides()
        self.post("/api/config", {"path": "map_bans.picks", "value": {}})

    def test_live_side_follows_the_spectated_player(self):
        old_roster, old_spec = self.app.roster, self.app.hub.state.get("spec_name")
        try:
            self.app.roster = {"left": {"members": [{"ign": "Nuers"}]}, "right": {"members": [{"ign": "Spoit"}]}}
            self.app.hub.state["spec_name"] = "Spoit"
            self.assertEqual(self.app.live_side(), "right")
            self.app.hub.state["spec_name"] = "nuers"
            self.assertEqual(self.app.live_side(), "left")
            self.app.hub.state["spec_name"] = "nobody"
            self.assertEqual(self.app.live_side(), "")
        finally:
            self.app.roster = old_roster
            self.app.hub.state["spec_name"] = old_spec

    def test_event_text_never_taken_from_global(self):
        self.post("/api/config", {"path": "event", "value": "Grand Finals"})
        self.app._engine_apply_global({"event": "VALORANT", "best_of": 3, "left": {"name": self.app.config.get()["match"]["left"]["name"] or "A"}}, fetch=lambda url: b"")
        self.assertEqual(self.app.config.get()["event"], "Grand Finals")
        self.post("/api/config", {"path": "event", "value": ""})

    def test_engine_fields(self):
        snap = self.app._engine_snapshot()
        f = snap["fields"] if "fields" in snap else snap
        self.assertIn("left_rounds", json.dumps(f))


if __name__ == "__main__":
    unittest.main()


class ScoreboardTests(unittest.TestCase):
    """Siege's scoreboard read off the screen: which number is which, which
    table is which team, and into the map's stats."""

    @staticmethod
    def rows(teams, top=300, gap=340, x0=600, cols=(1080, 1190, 1270, 1350, 1450)):
        out = []
        for t, team in enumerate(teams):
            for i, (name, *nums) in enumerate(team):
                out.append({"name": name, "y": top + t * gap + i * 54, "x": x0,
                            "nums": [(v, x) for v, x in zip(nums, cols)]})
        return out

    def test_columns_from_where_they_stand(self):
        from r6hud import scoreboard
        teams = scoreboard.parse(self.rows(scoreboard.SAMPLE), 1920)["teams"]
        self.assertEqual(len(teams[0]), 5)
        self.assertEqual(len(teams[1]), 5)
        self.assertEqual(teams[0][0], {"name": "Rexen", "score": 3120, "kills": 14, "assists": 3, "deaths": 6})
        self.assertEqual(teams[1][4], {"name": "P9", "score": 860, "kills": 4, "assists": 0, "deaths": 11})

    def test_a_number_not_read_and_an_icon_before(self):
        from r6hud import scoreboard
        rows = self.rows(scoreboard.SAMPLE)
        rows[2]["nums"][2] = (None, 1270)              # (Canadian's assists not read)
        rows[3]["nums"].insert(0, (1, 1000))           # (an icon read as a 1, in one row only)
        teams = scoreboard.parse(rows, 1920)["teams"]
        self.assertIsNone(teams[0][2]["assists"])
        self.assertEqual(teams[0][2]["kills"], 7)
        self.assertEqual(teams[0][3]["score"], 1500)

    def test_other_order_and_side_by_side(self):
        from r6hud import scoreboard
        order = scoreboard.order_of("kills, assists, deaths, score")
        self.assertEqual(order, ("kills", "assists", "deaths", "score"))
        self.assertEqual(scoreboard.order_of("nonsense"), scoreboard.ORDER)
        a = [(n, k, as_, d, sc) for n, sc, k, as_, d, _ in scoreboard.SAMPLE[0]]
        b = [(n, k, as_, d, sc) for n, sc, k, as_, d, _ in scoreboard.SAMPLE[1]]
        rows = self.rows([a], cols=(300, 360, 420, 520), x0=100)
        rows += [dict(r, y=300 + i * 54) for i, r in enumerate(self.rows([b], cols=(1260, 1320, 1380, 1480), x0=1000))]
        teams = scoreboard.parse(rows, 1920, order)["teams"]
        self.assertEqual(teams[0][0], {"name": "Rexen", "score": 3120, "kills": 14, "assists": 3, "deaths": 6})
        self.assertEqual(teams[1][0], {"name": "Guardz", "score": 2890, "kills": 12, "assists": 4, "deaths": 7})

    def test_into_the_maps_stats(self):
        from r6hud import scoreboard
        teams = scoreboard.parse(self.rows(scoreboard.SAMPLE), 1920)["teams"]
        with tempfile.TemporaryDirectory() as tmp:
            st = stats.Stats(os.path.join(tmp, "stats.json"))
            st.set_player(2, "left", 0, {"name": "Guardz", "kost_rounds": 8, "ops": "Ash"})
            # (the top table's players are the right team's)
            st.read_board(teams, {"left": ["guardz", "hashom-7"], "right": ["Rexen"]}, 2, rounds=12)
            m = st.map(2)
            self.assertEqual(m["source"], "scoreboard on screen")
            g = next(p for p in m["left"] if p["name"] == "Guardz")
            self.assertEqual((g["kills"], g["assists"], g["deaths"], g["score"], g["rounds"]), (12, 4, 7, 2890, 12))
            self.assertEqual(g["kost_rounds"], 8)                  # (typed: kept)
            self.assertEqual(g["ops"], [["Ash", 1]])
            self.assertTrue(stats.kost_known(g))
            r = m["right"][0]
            self.assertEqual((r["name"], r["kills"]), ("Rexen", 14))
            self.assertFalse(stats.kost_known(r))
            self.assertEqual(stats.kost(r), "-")
            # EPS without KOST: kills and survival, same scale
            self.assertEqual(stats.eps(r), round(100 * (0.45 * (14 / 12 / 0.75) + 0.20 * (6 / 12 / 0.40)) / 0.65))
            self.assertIn("scoreboard", st.status)
            # The same read again changes nothing; a new map starts empty.
            st.read_board(teams, {"left": ["guardz"]}, 2, rounds=12)
            self.assertEqual(sum(1 for p in st.map(2)["left"] if p["name"]), 5)
            ser = stats.series(st.get())
            self.assertFalse(stats.kost_known(next(p for p in ser["right"] if p["name"] == "Rexen")))

    def test_watch_takes_two_equal_reads(self):
        from scc_shared.boardwatch import BoardWatch
        taken, reads = [], iter([{"teams": [[1, 2, 3], [4, 5, 6]]}, {"teams": [[1, 2, 3], [4, 5, 7]]},
                                 {"teams": [[1, 2, 3], [4, 5, 7]]}, {"teams": [[1, 2, 3], [4, 5, 7]]},
                                 {"teams": [[], []]}, {"teams": [[1, 2]]}])
        w = BoardWatch(lambda: ("pic", ""), lambda p: next(reads), lambda t: taken.append(t) or "took", lambda: True)
        self.assertEqual([w.step() for _ in range(6)], [False, False, True, False, False, False])
        self.assertEqual(taken, [[[1, 2, 3], [4, 5, 7]]])
        self.assertIn("Watching", w.status)
        w2 = BoardWatch(lambda: (None, "No game window"), lambda p: 1 / 0, None, lambda: True)
        self.assertFalse(w2.step())
        self.assertEqual(w2.status, "No game window")


class BoardMapTests(unittest.TestCase):
    def test_board_goes_to_the_map_just_won(self):
        from r6hud.app import HudApp
        with tempfile.TemporaryDirectory() as tmp:
            app = HudApp(Config(os.path.join(tmp, "config.json")))
            self.assertEqual(app.board_map()[0], 1)
            app.config.update({"game": {"left": 5, "right": 3}})
            self.assertEqual(app.board_map(), (1, 8))
            app.config.set("map_bans.results.1", {"left": 7, "right": 3, "winner": "left"})
            app.config.update({"game": {"left": 7, "right": 3, "recorded": True}})
            self.assertEqual(app.board_map(), (1, 10))     # (not map 2, now the one being played)
            self.assertEqual(app.info()["board"]["status"], "Off")


class NamelessRowTests(unittest.TestCase):
    def test_a_row_whose_name_wasnt_read(self):
        from r6hud import scoreboard
        rows = ScoreboardTests.rows(scoreboard.SAMPLE)
        rows[0]["name"] = ""                       # (Rexen's name not read)
        teams = scoreboard.parse(rows, 1920)["teams"]
        self.assertEqual(teams[0][0], {"name": "", "score": 3120, "kills": 14, "assists": 3, "deaths": 6})
        with tempfile.TemporaryDirectory() as tmp:
            st = stats.Stats(os.path.join(tmp, "stats.json"))
            for i, n in enumerate(["Rexen", "Spoit", "Canadian", "Ambi", "Surf"]):
                st.set_player(1, "left", i, {"name": n})
            st.read_board(teams, {}, 1, rounds=10)
            left = st.map(1)["left"]
            self.assertEqual([p["name"] for p in left], ["Rexen", "Spoit", "Canadian", "Ambi", "Surf"])
            self.assertEqual((left[0]["kills"], left[1]["kills"]), (14, 9))
