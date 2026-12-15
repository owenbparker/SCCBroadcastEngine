import json
import os
import tempfile
import threading
import unittest
import urllib.request

from valhud import game
from valhud.config import DEFAULTS, Config, web_file
from valhud.demo import DemoGame


class GameTests(unittest.TestCase):
    def test_merge_partial_update(self):
        s = game.merge(game.empty_state(), {
            "match": {"round": 5, "phase": "combat", "score": {"left": 3}},
            "players": [{"team": "right", "slot": 2, "agent": "KAY/O", "health": 140, "weapon": "vandal",
                         "shield": 30, "abilities": {"Q": [1, 2]}}]})
        self.assertEqual(s["match"]["round"], 5)
        self.assertEqual(s["match"]["score"], {"left": 3, "right": 0})
        p = s["players"][6]
        self.assertEqual((p["team"], p["slot"]), ("right", 2))
        self.assertEqual(p["agent"], "Kayo")          # our folder name
        self.assertEqual(p["ult_max"], game.ULT_MAX["Kayo"])
        self.assertEqual(p["health"], 100)           # clamped
        self.assertEqual(p["weapon"], "Vandal")
        self.assertEqual(p["shield"], 25)            # only 0 / 25 / 50
        self.assertEqual(p["abilities"]["Q"], [1, 2])
        self.assertEqual(p["abilities"]["C"], [0, 1])  # untouched

    def test_health_zero_means_dead(self):
        s = game.merge(game.empty_state(), {"players": [{"team": "left", "slot": 1, "health": 0}]})
        self.assertFalse(s["players"][0]["alive"])

    def test_bad_players_ignored(self):
        s = game.merge(game.empty_state(), {"players": [{"team": "blue", "slot": 1, "health": 1},
                                                        {"team": "left", "slot": 9, "health": 1}]})
        self.assertTrue(all(p["health"] == 100 for p in s["players"]))

    def test_typed_names_win(self):
        cfg = json.loads(json.dumps(DEFAULTS))
        cfg["player_names"]["left"][0] = "TenZ"
        s = game.merge(game.empty_state(), {"players": [{"team": "left", "slot": 1, "name": "feedname"},
                                                        {"team": "left", "slot": 2, "name": "other"}]})
        s = game.with_overrides(s, cfg)
        self.assertEqual(s["players"][0]["name"], "TenZ")
        self.assertEqual(s["players"][1]["name"], "other")

    def test_fields(self):
        f = game.fields(game.empty_state(), DEFAULTS)
        for key in ("SCORE LEFT", "TEAM RIGHT", "LEFT P1 HP", "RIGHT P5 CREDITS", "ROUND", "SPIKE"):
            self.assertIn(key, f)


class DemoTests(unittest.TestCase):
    def test_plays_a_whole_match(self):
        d = DemoGame(seed=3)
        winners, seen_plant, sides = set(), False, set()
        for _ in range(20000):
            d.advance(1)
            m = d.state["match"]
            seen_plant |= m["spike"]["state"] == "planted"
            sides.add((m["round"] > 12, m["attackers"]))
            for p in d.state["players"]:
                self.assertTrue(0 <= p["health"] <= 100)
                self.assertTrue(0 <= p["credits"] <= 9000)
                self.assertLessEqual(p["ult_points"], p["ult_max"])
            if max(m["score"].values()) >= 13 and m["phase"] == "end":
                winners.add(max(m["score"], key=m["score"].get))
                break
        self.assertTrue(winners, "the demo match should finish")
        self.assertTrue(seen_plant)
        self.assertIn((False, "left"), sides)
        self.assertIn((True, "right"), sides)   # sides swap at half time
        self.assertEqual(len(m["rounds"]), m["score"]["left"] + m["score"]["right"])

    def test_two_a_side(self):
        d = DemoGame(seed=5, team_size=2)
        playing = set()
        for _ in range(3000):
            d.advance(1)
            o = d.state["match"]["observed"]
            self.assertTrue(o is None or o["slot"] <= 2)
            carrier = d.state["match"]["spike"]["carrier"]
            self.assertTrue(carrier is None or carrier[1] <= 2)
            # (over the whole run: a match ending starts the next from 0-0,
            # which made this fail now and then when it ended near the end)
            playing |= {(p["team"], p["slot"]) for p in d.state["players"] if p["kills"] or p["deaths"]}
        self.assertTrue(playing)
        self.assertTrue(all(slot <= 2 for _, slot in playing))


class ServerTests(unittest.TestCase):
    def test_ingest_and_state(self):
        from valhud.app import HudApp, start
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Config(os.path.join(tmp, "config.json"))
            cfg.update({"http_port": 8795, "output_dir": os.path.join(tmp, "out")})
            app = HudApp(cfg)
            app.updater.check_in_background = lambda: None
            start(app)
            try:
                def post(path, body):
                    req = urllib.request.Request(f"http://127.0.0.1:8795{path}", json.dumps(body).encode(),
                                                 {"Content-Type": "application/json"})
                    return json.loads(urllib.request.urlopen(req, timeout=5).read())

                post("/api/ingest", {"source": "test", "match": {"map": "Bind", "round": 3},
                                     "players": [{"team": "left", "slot": 1, "agent": "Jett", "credits": 4200}]})
                state = json.loads(urllib.request.urlopen("http://127.0.0.1:8795/api/state", timeout=5).read())
                self.assertTrue(state["game"]["connected"])
                self.assertEqual(state["game"]["match"]["map"], "Bind")
                self.assertEqual(state["game"]["players"][0]["credits"], 4200)
                self.assertIn("test", state["app"]["feed"]["sources"])
                csv = urllib.request.urlopen("http://127.0.0.1:8795/hud.csv", timeout=5).read().decode()
                self.assertIn("LEFT P1 CREDITS", csv)
                # The observer client's reading of who it's spectating.
                names = {"left": ["Ace", "Bolt", "", "", ""], "right": ["", "Grit", "", "", ""]}
                cfg.update({"player_names": names})
                reply = post("/api/ingest", {"source": "observer", "spectating": {"text": "SCC Grit 100 50"}})
                self.assertEqual(reply["observed"], "Grit")
                state = json.loads(urllib.request.urlopen("http://127.0.0.1:8795/api/state", timeout=5).read())
                self.assertEqual(state["game"]["match"]["observed"], {"team": "right", "slot": 2})
                self.assertIsNone(post("/api/ingest", {"spectating": {"text": ""}})["observed"])
                # Swap sides: the teams, their maps won, timeouts, names, attackers and Team A.
                post("/api/config", {"left": {"name": "Saints", "wins": 1}, "right": {"name": "Hounds"},
                                     "maps": [{"name": "Bind", "winner": "left"}, {"name": "Haven", "winner": ""}],
                                     "timeouts": {"left": 0, "right": 2}})
                c = post("/api/swap", {})["config"]
                self.assertEqual((c["left"]["name"], c["right"]["name"], c["right"]["wins"]), ("Hounds", "Saints", 1))
                self.assertEqual([m["winner"] for m in c["maps"]], ["right", ""])
                self.assertEqual((c["timeouts"], c["attack_first"], c["map_bans"]["team_a"]),
                                 ({"left": 2, "right": 0}, "right", "right"))
                self.assertEqual(c["player_names"]["right"][:2], ["Ace", "Bolt"])
                # Side colours: the template is served recoloured.
                css = lambda: urllib.request.urlopen("http://127.0.0.1:8795/hud/Extra.js", timeout=5).read().decode()
                self.assertIn("'#00ffcc'", css())
                post("/api/config", {"defense_color": "#3a7bff"})
                self.assertIn("'#3a7bff'", css())
                self.assertIn("#ff4e5d", css())   # the other colour untouched
                # HUD design: SCC 2027 by default; Default 2026 is the templates.
                page = urllib.request.urlopen("http://127.0.0.1:8795/overlay?fit=1", timeout=5)
                self.assertTrue(page.geturl().endswith("/scc2027/index.html?fit=1"))
                body = page.read()
                self.assertIn(b"scc2027.js", body)
                self.assertIn(b"/cams.js", body)
                page = urllib.request.urlopen("http://127.0.0.1:8795/scoreboard", timeout=5)
                self.assertTrue(page.geturl().endswith("/scc2027/index.html?part=board"))
                for name in ("scc2027.js", "scc2027.css", "fonts/Rubik.woff2", "assets/nace-ace.png", "assets/listen-bg.jpg"):
                    self.assertTrue(urllib.request.urlopen(f"http://127.0.0.1:8795/scc2027/{name}", timeout=5).read())
                self.assertIn("/Console.html", urllib.request.urlopen(
                    "http://127.0.0.1:8795/overlay?design=default2026", timeout=5).geturl())
                post("/api/config", {"hud_design": "default2026"})
                for path in ("/overlay", "/scoreboard"):
                    page = urllib.request.urlopen(f"http://127.0.0.1:8795{path}", timeout=5)
                    self.assertIn("/Console.html", page.geturl())
                    self.assertIn(b"/driver.js", page.read())
                self.assertIn("/scc2027/", urllib.request.urlopen(
                    "http://127.0.0.1:8795/overlay?design=scc2027", timeout=5).geturl())
            finally:
                app.stop()


class DesignTests(unittest.TestCase):
    def test_overlay_location(self):
        from valhud.app import overlay_location
        self.assertEqual(overlay_location({}, False), "/scc2027/index.html")
        self.assertEqual(overlay_location({"hud_design": "scc2027"}, True, "fit=1"), "/scc2027/index.html?fit=1&part=board")
        self.assertEqual(overlay_location({"hud_design": "default2026"}, False, "fit=1"), "/hud/Console.html?fit=1")
        self.assertEqual(overlay_location({"hud_design": "default2026"}, True), "/scoreboard/Console.html")
        self.assertEqual(overlay_location({"hud_design": "nonsense"}, False), "/scc2027/index.html")
        self.assertEqual(overlay_location({}, False, "design=default2026"), "/hud/Console.html?design=default2026")

    def test_settings_kept(self):
        # An existing config (from before SCC 2027) keeps everything it had.
        import json
        import tempfile
        from valhud.config import Config
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "config.json")
            with open(path, "w", encoding="utf-8") as f:
                json.dump({"left": {"name": "Saints"}, "show": {"timeouts": False}, "sponsors": ["sponsors/a.png"]}, f)
            c = Config(path).get()
            self.assertEqual((c["left"]["name"], c["show"]["timeouts"], c["sponsors"]), ("Saints", False, ["sponsors/a.png"]))
            self.assertEqual((c["hud_design"], c["show"]["listen_in"], c["show"]["ace"]), ("scc2027", "", True))


    def test_engine_photos(self):
        # The roster's headshots from the GFX Engine: downloaded once each, kept
        # by in-game ID; a player without one, or one that won't download, left out.
        import tempfile
        from unittest import mock
        from valhud import app as appmod
        png = b"\x89PNG\r\n\x1a\nfake"
        fetched = []

        def fetch(u):
            fetched.append(u)
            if "bad" in u:
                raise OSError("gone")
            return png

        class Stub:
            pass
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(appmod, "PHOTO_DIR", tmp):
            players = [{"ign": "Ace#NA1", "photo_url": "http://e/ana.png"}, {"ign": "Bo", "photo_url": ""},
                       {"ign": "Cy", "photo_url": "http://e/bad.png"}]
            stub = Stub()
            out = appmod.HudApp._engine_photos(stub, players, fetch, "left")
            self.assertEqual([r[0] for r in out], ["Ace#NA1"])
            self.assertTrue(out[0][1].startswith("photos/engine-Ace-") and out[0][1].endswith(".png"))
            self.assertTrue(os.path.isfile(os.path.join(tmp, out[0][1][len("photos/"):])))
            appmod.HudApp._engine_photos(stub, players, fetch, "left")
            self.assertEqual(fetched.count("http://e/ana.png"), 1)   # (not again)
        self.assertEqual(Config_default("ace_pictures"), {"left": "photo", "right": "photo"})


def Config_default(key):
    from valhud.config import DEFAULTS
    return DEFAULTS[key]

class ColourTests(unittest.TestCase):
    def test_recolour(self):
        from valhud import recolor
        plan = recolor._plan({"defense_color": "#3a7bff", "attack_color": "#ffb020"})
        self.assertEqual(recolor.recolour_text("a: #00ffcc; b: rgb(0, 95, 75); c: #c3c3c3; d: #d6ca97ff", plan),
                         "a: #3a7bff; b: rgb(22, 47, 95); c: #c3c3c3; d: #d6ca97ff")   # greys and gold stay
        self.assertEqual(recolor.recolour_text("#ff4e5d", plan), "#ffb020")
        self.assertTrue(recolor.applies("hud/styles.css"))
        self.assertTrue(recolor.applies("scoreboard/Resources/HUD-1.png"))
        self.assertFalse(recolor.applies("hud/Resources/Agentes/Jett/icon.png"))
        self.assertFalse(recolor.applies("control.html"))
        self.assertEqual(recolor.colours({"defense_color": "#00ffcc", "attack_color": "#FFB020"}),
                         {"attack_color": "#ffb020"})


class ObservedTests(unittest.TestCase):
    def test_observed_player(self):
        s = game.empty_state()
        for p, n in zip(s["players"], ["twitch crunch", "tokyo", "Bearrett", "Instxnct", "dedmos",
                                       "taipei", "shufu", "Weegle", "Twitch Notexxd", "payne"]):
            p["name"] = n
        self.assertEqual(game.observed_player(s, "FAPP | Bearrett 100"), {"team": "left", "slot": 3})
        self.assertEqual(game.observed_player(s, "FTU Twitch Notexxd 50 100"), {"team": "right", "slot": 4})
        self.assertEqual(game.observed_player(s, "Bearet"), {"team": "left", "slot": 3})   # a misread
        self.assertIsNone(game.observed_player(s, "100 50"))
        self.assertIsNone(game.observed_player(s, ""))


class ReaderTests(unittest.TestCase):
    def test_reads_tab_scoreboard_screenshot(self):
        try:
            import numpy  # noqa: F401
        except ImportError:
            self.skipTest("numpy not installed")
        from PIL import Image
        from valhud.reader import TEXT_FIELDS, read_frame
        here = os.path.join(os.path.dirname(__file__), "fixtures")
        with open(os.path.join(here, "tab_scoreboard.json"), encoding="utf-8") as f:
            expected = json.load(f)
        update = read_frame(Image.open(os.path.join(here, "tab_scoreboard.png")))  # no text recognition here
        by_slot = {(p["team"], p["slot"]): p for p in update["players"]}
        for e in expected["players"]:
            p = by_slot[(e["team"], e["slot"])]
            for key, value in e.items():
                if key not in ("team", "slot") and key not in TEXT_FIELDS:
                    self.assertEqual(p.get(key), value, f"{e['team']} {e['slot']} {key}")
        self.assertEqual(update["match"]["spike"]["state"], "")
        self.assertTrue(update["match"]["scoreboard_open"])

    def test_reads_rifles_and_seats_rows_by_agent(self):
        # A real spectator frame (round 3, buy phase): rifles, SMGs and the
        # Bandit; scoreboard rows in score order, not top-bar order.
        try:
            import numpy  # noqa: F401
        except ImportError:
            self.skipTest("numpy not installed")
        from PIL import Image
        from valhud.reader import read_frame
        frame = Image.open(os.path.join(os.path.dirname(__file__), "fixtures", "tab_scoreboard_rifles.png"))
        update = read_frame(frame)
        got = {(p["team"], p["slot"]): (p.get("agent"), p.get("weapon")) for p in update["players"]}
        self.assertEqual(got[("left", 1)], ("Phoenix", "Bulldog"))
        self.assertEqual(got[("left", 2)], ("Neon", "Bandit"))
        self.assertEqual(got[("left", 3)], ("Brimstone", "Ghost"))
        self.assertEqual(got[("left", 4)], ("Cypher", "Stinger"))
        self.assertEqual(got[("left", 5)], ("Fade", "Guardian"))
        self.assertEqual([got[("right", s)][1] for s in range(1, 6)], ["Phantom", "Vandal", "Vandal", "Phantom", "Vandal"])
        self.assertEqual(got[("right", 4)][0], "Chamber")   # from a real portrait (web/reader_refs)
        # The left team's half of the top bar is teal: they defend.
        self.assertEqual(update["match"]["attackers"], "right")
        self.assertEqual(update["match"]["phase"], "buy")   # the BUY PHASE banner is up
        # Wrong agents remembered for a seat are corrected from the top bar.
        update = read_frame(frame, known_agents={("left", 1): "Omen"})
        self.assertIn(("left", 1, "Phoenix"), update["seen_agents"])

    def test_two_a_side_top_bar(self):
        # A real 2v2 (owen's lobby): the top bar's players sit next to the
        # score, in the left team's seats 4-5 and the right team's 1-2; the
        # HUD shows them as each team's players 1 and 2.
        try:
            import numpy  # noqa: F401
        except ImportError:
            self.skipTest("numpy not installed")
        from PIL import Image
        from valhud.reader import Frame, health_bar
        frame = Image.new("RGB", (1920, 1080))
        frame.paste(Image.open(os.path.join(os.path.dirname(__file__), "fixtures", "top_bar_2v2.png")), (598, 49))
        f = Frame(frame)
        players = [{"team": side, "slot": slot, "alive": health_bar(f, side, slot)[0]}
                   for side in ("left", "right") for slot in range(1, 6)]
        update = game.two_a_side({"source": "screen", "players": players,
                                  "match": {"spike": {"state": "carried", "carrier": ["left", 5]}}})
        self.assertEqual([(p["team"], p["slot"], p["alive"]) for p in update["players"]],
                         [("left", 1, True), ("left", 2, False), ("right", 1, True), ("right", 2, True)])
        self.assertEqual(update["match"]["spike"]["carrier"], ["left", 2])

    def test_two_a_side_round_history(self):
        # A 2v2's history isn't read off the scoreboard: each round is added
        # as the score goes up by one.
        s = game.empty_state()
        s["match"]["attackers"] = "left"
        up = game.round_won(s, {"source": "screen", "match": {"score": {"left": 1, "right": 0}}})
        self.assertEqual(up["match"]["rounds"], [{"winner": "left", "win_type": "Elimination"}])
        s = game.merge(s, up)
        s["match"]["spike"]["state"] = "planted"
        up = game.round_won(s, {"match": {"score": {"left": 1, "right": 1}}})
        self.assertEqual(up["match"]["rounds"][-1], {"winner": "right", "win_type": "Deactivation"})
        # Time: the defenders win, no plant, an attacker still standing.
        s = game.merge(s, up)
        s["match"]["spike"]["state"] = ""
        for p in s["players"]:
            p["agent"] = "Jett"
            p["alive"] = not (p["team"] == "right" and p["slot"] == 1) and not (p["team"] == "left" and p["slot"] > 1)
        up = game.round_won(s, {"match": {"score": {"left": 1, "right": 2}}})
        self.assertEqual(up["match"]["rounds"][-1], {"winner": "right", "win_type": "Time"})
        # Every defender down after the plant: an elimination, not a detonation.
        s = game.merge(s, up)
        s["match"]["spike"]["state"] = "planted"
        for p in s["players"]:
            p["alive"] = p["team"] == "left"
        up = game.round_won(s, {"match": {"score": {"left": 2, "right": 2}}})
        self.assertEqual(up["match"]["rounds"][-1], {"winner": "left", "win_type": "Elimination"})
        s = game.merge(s, up)
        s["match"]["spike"]["state"] = "detonated"
        up = game.round_won(s, {"match": {"score": {"left": 3, "right": 2}}})
        self.assertEqual(up["match"]["rounds"][-1], {"winner": "left", "win_type": "Detonation"})
        # The planted icon's gone by the time the score's read (defused):
        # the round's plant still counts.
        s = game.merge(s, up)
        for p in s["players"]:
            p["alive"] = True
        s = game.merge(s, {"match": {"spike": {"state": "planted"}}})
        s = game.merge(s, {"match": {"spike": {"state": "", "carrier": None}}})
        up = game.round_won(s, {"match": {"score": {"left": 3, "right": 3}}})
        self.assertEqual(up["match"]["rounds"][-1], {"winner": "right", "win_type": "Deactivation"})
        # Next round, no plant: defenders running the clock down.
        s = game.merge(s, up)
        s["players"][0]["alive"] = False
        up = game.round_won(s, {"match": {"score": {"left": 3, "right": 4}}})
        self.assertEqual(up["match"]["rounds"][-1], {"winner": "right", "win_type": "Time"})
        # Joined mid-match (no history to add to): left alone.
        s["match"]["score"] = {"left": 7, "right": 4}
        self.assertNotIn("rounds", game.round_won(s, {"match": {"score": {"left": 8, "right": 4}}})["match"])

    def test_two_a_side_scoreboard(self):
        # A 2v2's Tab scoreboard: one block of four rows, left team on top.
        try:
            import numpy  # noqa: F401
        except ImportError:
            self.skipTest("numpy not installed")
        from PIL import Image, ImageDraw
        from valhud.reader import BOARDS, Frame, scoreboard_open
        img = Image.new("RGB", (1920, 1080), (18, 21, 24))
        d = ImageDraw.Draw(img)
        d.rectangle((573, 471, 1294, 538), fill=(39, 93, 84))
        d.rectangle((573, 539, 1294, 606), fill=(74, 34, 34))
        f = Frame(img)
        self.assertTrue(scoreboard_open(f))
        self.assertIs(f.board, BOARDS[2])
        f = Frame(Image.open(os.path.join(os.path.dirname(__file__), "fixtures", "tab_scoreboard_rifles.png")))
        self.assertTrue(scoreboard_open(f))
        self.assertIs(f.board, BOARDS[5])

    def test_round_history(self):
        # Part of a real Tab scoreboard after 11 rounds (DEF 7, ATK 4), placed
        # where it sits on a 1920x1080 screen.
        try:
            import numpy  # noqa: F401
        except ImportError:
            self.skipTest("numpy not installed")
        from PIL import Image
        from valhud.reader import Frame, round_history
        frame = Image.new("RGB", (1920, 1080))
        frame.paste(Image.open(os.path.join(os.path.dirname(__file__), "fixtures", "round_history.png")).convert("RGB"),
                    (514, 442))
        rounds = round_history(Frame(frame))
        self.assertEqual("".join(r["winner"][0] for r in rounds), "rrlllllrlrl")
        self.assertEqual([r["win_type"] for r in rounds[:5]],
                         ["Elimination", "Elimination", "Deactivation", "Deactivation", "Elimination"])

    def test_buy_phase_follows_the_banner(self):
        from valhud.reader import BuyBanner
        b = BuyBanner()
        got = [b.seen(x) for x in (False, True, True, False, True, False, False, False)]
        # On at once; one missed read (a flicker) doesn't end it; two do.
        self.assertEqual(got, ["combat", "buy", "buy", "buy", "buy", "buy", "combat", "combat"])

    def test_history_never_longer_than_rounds_played(self):
        s = game.merge(game.empty_state(), {"match": {"score": {"left": 7, "right": 5},
                                                      "rounds": [{"winner": "left", "win_type": "Elimination"}] * 12}})
        self.assertEqual(len(s["match"]["rounds"]), 12)
        s = game.merge(s, {"match": {"score": {"left": 0, "right": 2}}})   # next game
        self.assertEqual(len(s["match"]["rounds"]), 2)

    def test_player_names_lose_team_tags(self):
        from valhud.reader import player_name
        self.assertEqual(player_name("FIT | Panda Nate"), "Panda Nate")
        self.assertEqual(player_name("HII I Panda Nate"), "Panda Nate")
        self.assertEqual(player_name("woddy"), "woddy")

    def test_feed_turns_into_state(self):
        s = game.merge(game.empty_state(), {"players": [{"team": "left", "slot": 3, "alive": False, "health": 0}]})
        self.assertFalse(s["players"][2]["alive"])


class FileTests(unittest.TestCase):
    def test_template_paths(self):
        # The templates use both "Resources" and "resources".
        self.assertTrue(web_file("hud/resources/Logos/banner1.png"))
        self.assertTrue(web_file("hud/Resources/Agentes/Jett/Jett.png"))
        # The scoreboard borrows the HUD's agent images.
        self.assertTrue(web_file("scoreboard/Resources/Agentes/Kayo/X.png"))
        self.assertTrue(web_file("scoreboard/resources/logos/Elimination.png"))
        self.assertIsNone(web_file("hud/../../valhud/config.py"))

    def test_every_agent_and_weapon_has_images(self):
        for agent in game.AGENTS:
            for f in (agent, "C", "Q", "E", "X"):
                self.assertTrue(web_file(f"hud/Resources/Agentes/{agent}/{f}.png"), f"{agent}/{f}")
        for weapon in game.WEAPONS:
            self.assertTrue(web_file(f"hud/Resources/Armas/{weapon}.png"), weapon)

    def test_gfx_address(self):
        from valhud.overlay_window import gfx_base_url
        self.assertEqual(gfx_base_url("192.168.2.40"), "http://192.168.2.40:8778")
        self.assertEqual(gfx_base_url("http://192.168.2.40:8778/overlay"), "http://192.168.2.40:8778")


if __name__ == "__main__":
    unittest.main()


class EngineLinkTests(unittest.TestCase):
    def test_connect_send_and_use_global(self):
        import time
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        from unittest import mock
        from valhud import app as app_module
        from valhud.app import HudApp, start
        engine_port, hud_port = 8805, 8806
        logo = b"\x89PNG\r\n\x1a\n" + b"fake-logo"
        ingests = []

        class Engine(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def _json(self, data):
                body = json.dumps(data).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                if self.path == "/api/hello":
                    return self._json({"app": "scc-gfx-engine", "name": "Test"})
                if self.path == "/api/global":
                    base = f"http://127.0.0.1:{engine_port}"
                    return self._json({"global": {
                        "left": {"name": "Sentinels", "short": "SEN", "logo_url": base + "/logo.png"},
                        "right": {"name": "Fnatic", "short": "FNC", "logo_url": base + "/logo.png"}, "best_of": 5}})
                if self.path == "/logo.png":
                    self.send_response(200)
                    self.send_header("Content-Length", str(len(logo)))
                    self.end_headers()
                    return self.wfile.write(logo)
                self.send_response(404)
                self.end_headers()

            def do_POST(self):
                length = int(self.headers.get("Content-Length") or 0)
                ingests.append(json.loads(self.rfile.read(length)))
                self._json({"ok": True, "global": {}})

        engine = ThreadingHTTPServer(("127.0.0.1", engine_port), Engine)
        threading.Thread(target=engine.serve_forever, daemon=True).start()
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(app_module, "LOGO_DIR", os.path.join(tmp, "logos")):
            cfg = Config(os.path.join(tmp, "config.json"))
            cfg.update({"http_port": hud_port, "output_dir": os.path.join(tmp, "out")})
            app = HudApp(cfg)
            app.updater.check_in_background = lambda: None
            start(app)
            try:
                def post(path, body=None):
                    req = urllib.request.Request(f"http://127.0.0.1:{hud_port}{path}", json.dumps(body or {}).encode(),
                                                 {"Content-Type": "application/json"})
                    return json.loads(urllib.request.urlopen(req, timeout=10).read())

                status = post("/api/engine/connect", {"url": f"127.0.0.1:{engine_port}"})
                self.assertTrue(status["connected"])
                self.assertEqual(status["name"], "Test")
                self.assertEqual(cfg.get()["gfx_engine"]["url"], f"http://127.0.0.1:{engine_port}")
                deadline = time.time() + 10
                while not ingests and time.time() < deadline:
                    time.sleep(0.1)
                self.assertTrue(ingests, "the HUD never sent to the engine")
                body = ingests[-1]
                self.assertEqual(body["source"], "VALORANT HUD")
                self.assertEqual(body["game"], "valorant")
                self.assertEqual(body["series"]["left"], {"score": 0})   # (never its teams: Global has those)
                self.assertIn(body["series"]["best_of"], (3, 5))   # (5 once it's followed Global)
                self.assertIn("TEAM LEFT", body["fields"])
                self.assertIn("LEFT P1 AGENT", body["fields"])
                # (the Map Bans page's vetoes, for the engine's "VALORANT map bans" table)
                self.assertEqual(len(body["map_bans"]["bo3"]), 7)
                self.assertEqual(body["map_bans"]["bo3"][2]["action"], "pick")
                self.assertEqual(body["map_bans"]["team_a"], "left")
                self.assertEqual(body["map_bans"]["current"], 1)
                self.assertIsInstance(body["map_bans"]["series"], list)
                state = json.loads(urllib.request.urlopen(f"http://127.0.0.1:{hud_port}/api/engine", timeout=5).read())
                self.assertTrue(state["connected"])

                reply = post("/api/engine/use-global")
                self.assertIn("Sentinels", reply["summary"])
                c = cfg.get()
                self.assertEqual((c["left"]["name"], c["left"]["tricode"]), ("Sentinels", "SEN"))
                self.assertEqual((c["right"]["name"], c["right"]["tricode"]), ("Fnatic", "FNC"))
                self.assertEqual(c["best_of"], 5)   # (Global's series length too)
                self.assertEqual(c["left"]["logo"], "assets/logos/engine-SEN.png")
                with open(os.path.join(tmp, "logos", "engine-FNC.png"), "rb") as f:
                    self.assertEqual(f.read(), logo)
                self.assertEqual(urllib.request.urlopen(f"http://127.0.0.1:{hud_port}/enginelink.js",
                                                        timeout=5).status, 200)
                self.assertFalse(post("/api/engine/disconnect")["connected"])
            finally:
                app.stop()
                engine.shutdown()
                engine.server_close()
