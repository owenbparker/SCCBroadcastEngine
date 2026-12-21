import copy
import io
import json
import os
import shutil
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import unittest
from unittest import mock
import urllib.request
import zipfile

from PIL import Image

from gfxengine import data, fonts, media
from gfxengine.config import ROOT, Settings
from gfxengine.live import Live
from gfxengine.project import Workspace, blank_comp, blank_layer


class DataTests(unittest.TestCase):
    def test_google_links(self):
        base = "https://docs.google.com/spreadsheets/d/ABC123/edit#gid=42"
        self.assertEqual(data.gsheet_csv_url(base), "https://docs.google.com/spreadsheets/d/ABC123/export?format=csv&gid=42")
        self.assertIn("gviz/tq?tqx=out:csv&sheet=Scores%201", data.gsheet_csv_url(base, "Scores 1"))
        pub = "https://docs.google.com/spreadsheets/d/e/2PACX-xyz/pubhtml?gid=7"
        self.assertEqual(data.gsheet_csv_url(pub), "https://docs.google.com/spreadsheets/d/e/2PACX-xyz/pub?output=csv&gid=7")
        with self.assertRaises(ValueError):
            data.gsheet_csv_url("https://example.com/nope")

    def test_parsing_and_references(self):
        rows, _ = data.parse("x.csv", b"Team,Score\nSCC,3\nGMU,1\n")
        self.assertEqual(data.lookup(rows, "B2"), "3")
        self.assertEqual(data.lookup(rows, "Score#2"), "1")
        self.assertEqual(data.lookup(rows, "SCC"), "3")       # label | value
        self.assertEqual(data.lookup(rows, "Z9"), "")
        rows, _ = data.parse("x.json", json.dumps([{"a": 1, "b": "x"}, {"a": 2}]).encode())
        self.assertEqual(rows, [["a", "b"], ["1", "x"], ["2", ""]])
        rows, _ = data.parse("x.json", b'{"Score": 4, "Team": "SCC"}')
        self.assertEqual(data.lookup(rows, "Team"), "SCC")
        rows, _ = data.parse("x.txt", b"one\ntwo\n")
        self.assertEqual(data.lookup(rows, "A2"), "two")
        self.assertEqual(data.col_letters(27), "AB")
        self.assertEqual(data.col_index("AB"), 27)

    def test_excel(self):
        from openpyxl import Workbook
        wb = Workbook()
        wb.active.title = "First"
        wb.active.append(["Team", "Score"])
        wb.active.append(["SCC", 3.0])
        wb.create_sheet("Second").append(["x"])
        buf = io.BytesIO()
        wb.save(buf)
        rows, sheets = data.parse("t.xlsx", buf.getvalue())
        self.assertEqual(rows, [["Team", "Score"], ["SCC", "3"]])
        self.assertEqual(sheets, ["First", "Second"])
        rows, _ = data.parse("t.xlsx", buf.getvalue(), "Second")
        self.assertEqual(rows, [["x"]])


class FontTests(unittest.TestCase):
    def test_names(self):
        n = fonts.names(os.path.join(ROOT, "web", "fonts", "Inter.ttf"))
        self.assertTrue(n["postscript"].startswith("Inter"), n)
        self.assertEqual(n["family"], "Inter")
        self.assertEqual(fonts.names(os.path.join(ROOT, "web", "fonts", "Montserrat-700.woff2"))["postscript"], "Montserrat-700")


class LiveTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.ws = Workspace(self.dir, starter="")
        self.a = self.ws.add_comp(blank_comp("A"))
        self.b = self.ws.add_comp(blank_comp("B"))
        self.live = Live(self.ws)

    def tearDown(self):
        self.ws.close()
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_preview_take_program(self):
        live = self.live
        live.cue(self.b["id"])
        live.cue(self.a["id"])
        self.assertEqual(live.get()["preview"]["on"], [self.a["id"], self.b["id"]])   # project order
        live.set_values(self.a["id"], {"Name": "Owen"})
        t = live.take("fade")
        state = live.get()
        self.assertEqual(t["type"], "fade")
        self.assertEqual(state["program"]["on"], [self.a["id"], self.b["id"]])
        self.assertEqual(state["program"]["values"][self.a["id"]], {"Name": "Owen"})
        self.assertEqual(state["take"]["seq"], 1)
        self.assertEqual(state["preview"]["on"], [])          # taken: off Preview
        # New values on Preview stay off air until sent.
        live.set_values(self.a["id"], {"Name": "Sam"})
        self.assertEqual(live.get()["program"]["values"][self.a["id"]]["Name"], "Owen")
        live.send_values(self.a["id"])
        self.assertEqual(live.get()["program"]["values"][self.a["id"]]["Name"], "Sam")
        self.assertEqual(live.get()["take"]["seq"], 1)      # no transition for that
        live.program(self.b["id"], False)
        state = live.get()
        self.assertEqual(state["program"]["on"], [self.a["id"]])
        self.assertEqual(state["take"]["comps"], [self.b["id"]])
        live.take("cut")                                      # always there (nothing on Preview: nothing changes)
        self.assertEqual(live.get()["program"]["on"], [self.a["id"]])
        live.clear()
        self.assertEqual(live.get()["program"]["on"], [])
        with self.assertRaises(KeyError):
            live.take("nope")
        with self.assertRaises(KeyError):
            live.cue("nope")
        # Saved, and read back.
        live.cue(self.b["id"])
        self.assertEqual(Live(self.ws).get()["preview"]["on"], [self.b["id"]])

    def test_one_board_and_one_lower_third(self):
        live, ws = self.live, self.ws
        board2 = ws.add_comp(dict(blank_comp("Board 2"), kind="board"))
        lt1 = ws.add_comp(dict(blank_comp("LT 1"), kind="lower third"))
        lt2 = ws.add_comp(dict(blank_comp("LT 2"), kind="lower third"))
        for c in (self.a,):
            ws.put_comp(dict(ws.comp(c["id"]), kind="board"))
        # (b is an overlay)
        live.cue(self.a["id"]); live.cue(board2["id"])
        self.assertEqual(live.get()["preview"]["on"], [board2["id"]])        # the other board went
        live.cue(lt1["id"]); live.cue(self.b["id"])
        live.take("cut")
        self.assertEqual(set(live.get()["program"]["on"]), {board2["id"], lt1["id"], self.b["id"]})
        live.cue(lt2["id"])
        live.take("cut")                                      # replaces the lower third only
        self.assertEqual(set(live.get()["program"]["on"]), {board2["id"], lt2["id"], self.b["id"]})
        live.cue(self.a["id"])
        live.program(self.a["id"], True)                      # IN: the board swaps, and it's off Preview
        state = live.get()
        self.assertEqual(set(state["program"]["on"]), {self.a["id"], lt2["id"], self.b["id"]})
        self.assertEqual(state["preview"]["on"], [])

    def test_delete_takes_it_off(self):
        self.live.cue(self.a["id"])
        self.live.take("cut")
        self.ws.delete_comp(self.a["id"])
        self.live.forget(self.a["id"])
        self.assertEqual(self.live.get()["program"]["on"], [])


class PsdTests(unittest.TestCase):
    def test_import(self):
        from psd_tools import PSDImage
        from gfxengine.psdimport import import_psd
        tmp = tempfile.mkdtemp()
        try:
            img = Image.new("RGBA", (1920, 1080), (0, 0, 0, 0))
            img.paste((10, 120, 60, 255), (100, 800, 900, 980))
            psd = PSDImage.frompil(img)
            path = os.path.join(tmp, "Lower third.psd")
            psd.save(path)
            ws = Workspace(os.path.join(tmp, "ws"), starter="")
            comp, used_fonts = import_psd(path, ws)
            ws.close()
            self.assertEqual(comp["name"], "Lower third")
            self.assertGreaterEqual(len(comp["layers"]), 1)
            layer = comp["layers"][0]
            self.assertEqual(layer["type"], "image")
            self.assertTrue(os.path.isfile(ws.asset_path(layer["src"])))
            self.assertIn("in", layer["anim"])
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_import_button(self):
        # Composer's Import: PSB, OpenRaster, a picture; Affinity says how to export.
        import zipfile
        from psd_tools import PSDImage
        from gfxengine.assets import Assets
        tmp = tempfile.mkdtemp()
        try:
            ws = Workspace(os.path.join(tmp, "ws"), starter="")
            assets = Assets(ws, None)

            def add(name, write):
                src = os.path.join(tmp, "up-" + name)
                write(src)
                return assets.add(name, src, graphic=True)
            img = Image.new("RGBA", (1920, 1080), (0, 0, 0, 0))
            img.paste((10, 120, 60, 255), (100, 800, 900, 980))

            def psb(p):
                psd = PSDImage.frompil(img)
                psd._record.header.version = 2
                psd.save(p)
            comp = add("Big.psb", psb)["comps"][0]
            self.assertEqual(comp["name"], "Big")
            self.assertTrue(comp["layers"])

            def ora(p):
                with zipfile.ZipFile(p, "w") as z:
                    z.writestr("mimetype", "image/openraster")
                    z.writestr("stack.xml", '<image w="1920" h="1080"><stack>'
                               '<layer name="Bar" src="data/bar.png" x="50" y="700" opacity="0.5"/>'
                               '<stack name="G" x="10" y="0"><layer name="Back" src="data/back.png" x="0" y="0"/></stack>'
                               '</stack></image>')
                    for n, im in (("bar", Image.new("RGBA", (400, 80), (255, 0, 0, 255))),
                                  ("back", Image.new("RGBA", (1920, 1080), (0, 0, 40, 255)))):
                        import io
                        b = io.BytesIO()
                        im.save(b, "PNG")
                        z.writestr(f"data/{n}.png", b.getvalue())
            r = add("Lower.ora", ora)
            layers = r["comps"][0]["layers"]
            self.assertEqual([l["name"] for l in layers], ["Back", "Bar"])
            self.assertEqual((layers[0]["x"], layers[1]["x"], layers[1]["y"], layers[1]["opacity"]), (10, 50, 700, 0.5))
            self.assertTrue(os.path.isfile(ws.asset_path(layers[1]["src"])))

            r = add("Logo.png", lambda p: Image.new("RGBA", (400, 200), (1, 2, 3, 255)).save(p))
            layer = r["comps"][0]["layers"][0]
            self.assertEqual((layer["x"], layer["y"], layer["w"], layer["h"]), (760, 440, 400, 200))
            self.assertTrue(os.path.isfile(ws.asset_path(layer["src"])))

            src = os.path.join(tmp, "x.afdesign")
            with open(src, "wb") as f:
                f.write(b"\x00\xffKA")
            with self.assertRaisesRegex(ValueError, "Preserve Editability"):
                assets.add("Scorebug.afdesign", src, graphic=True)
            self.assertFalse(os.path.exists(src))
            self.assertEqual(len(ws.data["compositions"]), 3)
            ws.close()
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


@unittest.skipUnless(media.ffmpeg_path(), "needs FFmpeg")
class GtzipTests(unittest.TestCase):
    def test_import(self):
        # A vMix GT title: a group scaled into its box, a picture, solid colour, text, a spin.
        from gfxengine.assets import Assets
        tmp = tempfile.mkdtemp()
        try:
            ws = Workspace(os.path.join(tmp, "ws"), starter="")
            assets = Assets(ws, None)
            pic = io.BytesIO()
            Image.new("RGBA", (40, 20), (200, 0, 0, 255)).save(pic, "PNG")
            doc = ('<?xml version="1.0" encoding="utf-16"?>\r\n<Composition Width="1920" Height="1080">'
                   '<Layer Name="Group" Dimensions="960,540,0" Location="100,50,0"><Layer.Composition>'
                   '<Composition Width="1920" Height="1080">'
                   '<Rectangle Name="Logo" Dimensions="400,200,0" Location="200,100,0"><Rectangle.Fill>'
                   '<Brush Type="Bitmap" Color="#FFFF0000"><Brush.Bitmap><Bitmap Source="g1\\Logo.png" /></Brush.Bitmap></Brush>'
                   '</Rectangle.Fill></Rectangle>'
                   '<TextBlock Name="Team" Dimensions="300,60,0" Location="10,20,0" Text="Savage Steaks" FontFamily="Bauhaus 93" FontSize="48">'
                   '<TextBlock.Fill><Brush Color="#FF112233" /></TextBlock.Fill></TextBlock>'
                   '</Composition></Layer.Composition></Layer>'
                   '<Ellipse Name="Dot" Dimensions="50,50,0" Location="5,5,0" Opacity="0.5"><Ellipse.Fill><Brush Color="#80FFFFFF" /></Ellipse.Fill></Ellipse>'
                   '<Storyboard Type="Continuous"><Storyboard.Animations><RotateContinuous Object="Logo" Speed="0.2" Direction="Right" />'
                   '</Storyboard.Animations></Storyboard></Composition>')
            path = os.path.join(tmp, "upload")
            with zipfile.ZipFile(path, "w") as z:
                z.writestr("document.xml", doc)
                z.writestr("resources.xml", '<resources><resource filename="g1\\Logo.png"><source guid="abc-1">g1\\Logo.png</source></resource></resources>')
                z.writestr("abc-1", pic.getvalue())
            result = assets.add("Bracket.gtzip", path)        # (Assets drop too, not only Composer's Import)
            ws.close()
            comp = result["comps"][0]
            self.assertEqual(comp["name"], "Bracket")
            by = {l["name"]: l for l in comp["layers"]}
            logo = by["Logo"]
            self.assertEqual((logo["x"], logo["y"], logo["w"], logo["h"]), (200, 100, 200, 100))
            self.assertEqual(logo["spin"], 0.2)
            self.assertTrue(os.path.isfile(ws.asset_path(logo["src"])))
            team = by["Team"]
            self.assertEqual((team["type"], team["text"], team["field"], team["color"], team["size"]),
                             ("text", "Savage Steaks", "Team", "#112233", 24))
            self.assertEqual((team["x"], team["y"]), (105, 60))
            dot = by["Dot"]
            self.assertEqual((dot["type"], dot["radius"]), ("rect", 25))
            self.assertAlmostEqual(dot["opacity"], 0.25, places=2)
            self.assertEqual(result["missing_fonts"], ["Bauhaus 93"])
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class MediaTests(unittest.TestCase):
    def test_png_sequence_to_see_through_video_and_stinger_cut(self):
        tmp = tempfile.mkdtemp()
        try:
            # 12 frames: see-through, then covering everything from frame 6.
            for i in range(12):
                im = Image.new("RGBA", (64, 36), (0, 0, 0, 0))
                if i >= 6:
                    im.paste((0, 100, 50, 255), (0, 0, 64, 36))
                else:
                    im.paste((250, 200, 20, 255), (0, 0, 10 * i + 1, 36))
                im.save(os.path.join(tmp, f"f{i:06d}.png"))
            out = media.convert(os.path.join(tmp, "f%06d.png"), os.path.join(tmp, "out"), alpha=True, fps=12, sequence=True)
            self.assertTrue(out.endswith(".webm"))
            info = media.probe(out)
            self.assertTrue(info["alpha"], info)
            self.assertTrue(media.playable(out, info))
            cut = media.stinger_cut(out, info)
            self.assertIsNotNone(cut)
            self.assertGreater(cut, 300)
            self.assertLess(cut, 700)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class StatsTests(unittest.TestCase):
    def test_games_to_one_table(self):
        from gfxengine import stats
        f = {"LEFT P1 NAME": "Owen", "LEFT P1 AGENT": "Jett", "LEFT P1 K": "12", "LEFT P1 D": "4", "LEFT P1 A": "3", "LEFT P1 FK": "2",
             "RIGHT P1 NAME": "Sam", "RIGHT P1 K": "5", "RIGHT P1 D": "9", "SCORE LEFT": "7"}
        t = dict(stats.rows(stats.read("valorant", f), True, {"left": "SCC"})[1:])
        self.assertEqual((t["Status"], t["Left score"], t["Left player 1"], t["Left player 1 stat 2"]), ("LIVE", "7", "Owen", "4"))
        self.assertEqual((t["MVP"], t["MVP team"], t["MVP K/D"], t["Stat 1 title"]), ("Owen", "SCC", "3.00", "KILLS"))
        # VALORANT: kills, deaths, assists (+ first kills on Player stats); the big number is rounds won; agent icons.
        self.assertEqual((t["Left player 1 stat 1"], t["Left stat 3"], t["Row 4 title"], t["MVP row 4"], t["Left kills"],
                          t["Left total kills"]), ("12", "3", "FIRST KILLS", "2", "7", "12"))
        pics = dict(stats.rows(stats.read("valorant", f), True, {}, "auto", None, {"team": {"left": "champion"}, "player": {"left": "headshot"}})[1:])
        # (headshots picked, but no headshot for this player: their agent instead of an empty box)
        self.assertEqual((pics["Left player 1 champion"], pics["MVP champion"]), ("agents/Jett.png", "agents/Jett.png"))
        look = lambda side, name: {"name": name, "photo": "photos/owen.png"}
        pics = dict(stats.rows(stats.read("valorant", f), True, {}, "auto", look, {"team": {"left": "headshot"}, "player": {"left": "headshot"}})[1:])
        self.assertEqual((pics["Left player 1 headshot"], pics["Left player 1 champion"], pics["MVP champion"]),
                         ("photos/owen.png", "", ""))
        pics = dict(stats.rows(stats.read("valorant", f), True, {})[1:])
        self.assertEqual((pics["Left player 1 headshot"], pics["Left player 1 champion"]), ("", "agents/Jett.png"))
        # Stats saved with no agent picture (by v1.0.249 and older) get it when shown.
        old = stats.read("valorant", f)
        old["left"]["players"][0]["icon"] = ""
        pics = dict(stats.rows(old, False, {})[1:])
        self.assertEqual((pics["Left player 1 champion"], pics["MVP champion"]), ("agents/Jett.png", "agents/Jett.png"))
        lol = stats.read("lol", {"P1 NAME": "A", "P1 KDA": "3/1/7", "KILLS LEFT": 3})
        self.assertEqual((lol["left"]["players"][0]["stats"], lol["left"]["score"]), ([3, 1, 7], 3))
        rl = dict(stats.rows(stats.read("rl", {"left_p1_name": "B", "left_p1_goals": 2}), False)[1:])
        self.assertEqual((rl["Status"], rl["Stat 1 title"], rl["Left player 1 stat 1"]), ("FINAL", "GOALS", "2"))
        self.assertIsNone(stats.read("valorant", {"SCORE LEFT": 3}))      # no players: no game going
        self.assertIsNone(stats.read("cod", f))
        # League: K/D/A, CS, DMG (damage once the game is over), GOLD; each team's kills.
        lf = {"P1 NAME": "A", "P1 KDA": "3/1/7", "P1 CS": "210", "P1 GOLD RAW": "9800", "P6 NAME": "B", "P6 KDA": "1/3/0"}
        t = dict(stats.rows(stats.read("lol", lf), True)[1:])
        self.assertEqual((t["Stat 1 title"], t["Row 4 title"], t["Left player 1 stat 1"], t["Left player 1 stat 3"],
                          t["MVP row 4"], t["Left kills"], t["Right kills"]), ("K/D/A", "GOLD", "3/1/7", "–", "9.8K", "3", "1"))
        # (stats kept by the version before: no "values")
        old = stats.read("lol", lf)
        for side in ("left", "right"):
            for p in old[side]["players"]:
                p.pop("values")
        self.assertEqual(dict(stats.rows(old, False)[1:])["MVP row 3"], "–")
        lf["P1 DMG"] = "23456"
        self.assertEqual(dict(stats.rows(stats.read("lol", lf), False)[1:])["MVP row 3"], "23,456")
        # Overwatch: DMG, kills, deaths (+ healing on Player stats); the MVP has the most damage; hero pictures.
        of = {"left_p1_name": "Ana", "left_p1_hero": "Ana", "left_p1_hero_icon": "http://localhost:8785/heroes/ana",
              "left_p1_kills": 4, "left_p1_deaths": 2, "left_p1_damage": 3000, "left_p1_healing": 12345,
              "left_p2_name": "Rein", "left_p2_kills": 20, "left_p2_damage": 15000, "left_score": 1}
        t = dict(stats.rows(stats.read("overwatch", of), False, {}, "auto", None, {"left": "champion"})[1:])
        self.assertEqual((t["Stat 1 title"], t["Stat 2 title"], t["Stat 3 title"], t["Row 4 title"]), ("DMG", "KILLS", "DEATHS", "HEALING"))
        self.assertEqual((t["Left stat 1"], t["Left player 1 stat 1"], t["Left player 1 character"], t["Left player 1 champion"]),
                         ("18,000", "3,000", "Ana", "http://localhost:8785/heroes/ana"))
        self.assertEqual((t["MVP"], t["MVP row 1"], t["Game"]), ("Rein", "15,000", "Overwatch"))
        t = dict(stats.rows(stats.read("overwatch", of), False, {}, "left 1")[1:])
        self.assertEqual(t["MVP row 4"], "12,345")
        # Call of Duty: nothing until the HUD reads the end-of-game scoreboard
        # (its names come all game); then K/D/A, DMG, K/D and kills, deaths, assists, damage.
        cf = {"left_p1_ign": "JayK", "left_p1_name": "Jay K", "right_p1_ign": "IceDagger"}
        self.assertIsNone(stats.read("cod", cf))
        cf.update({"postgame": 1, "stats_final": 1, "left_p1_kills": 17, "left_p1_deaths": 10, "left_p1_assists": 6,
                   "left_p1_damage": 1866, "left_p2_ign": "A47", "left_p2_kills": 23, "left_p2_deaths": 4,
                   "left_p2_assists": 4, "left_p2_damage": 2188, "right_p1_kills": 10, "right_p1_deaths": 18,
                   "right_p1_assists": 1, "right_p1_damage": 1038})
        t = dict(stats.rows(stats.read("cod", cf), False)[1:])
        self.assertEqual((t["Stat 1 title"], t["Stat 2 title"], t["Stat 3 title"]), ("K/D/A", "DMG", "K/D"))
        self.assertEqual([t[f"Row {i} title"] for i in range(1, 5)], ["KILLS", "DEATHS", "ASSISTS", "DMG"])
        self.assertEqual((t["Left player 1"], t["Left player 1 stat 1"], t["Left player 1 stat 2"], t["Left stat 1"], t["Left stat 2"]),
                         ("JayK", "17/10/6", "1,866", "40/14/10", "4,054"))
        self.assertEqual((t["MVP"], t["MVP row 1"], t["MVP row 4"], t["Game"]), ("A47", "23", "2,188", "Call of Duty"))
        s = stats.Stats(tempfile.mkdtemp())
        self.assertTrue(s.update("CoD HUD", "cod", cf))
        self.assertFalse(s.live())     # (read after the game: FINAL)

    def test_player_stats_pick_and_roster(self):
        from gfxengine import stats
        from gfxengine.teams import player_named
        team = {"players": [{"name": "Owen Parker", "ign": "Owen", "country": "ca", "photo": "library/teams/players/o.png"},
                            {"name": "Sam Lee", "ign": "Sammy", "country": "", "photo": ""}]}
        f = {"LEFT P1 NAME": "owen#NA1", "LEFT P1 K": "12", "LEFT P2 NAME": "Sammy", "LEFT P2 K": "20",
             "RIGHT P1 NAME": "Zed", "RIGHT P1 K": "15"}
        look = lambda side, name: player_named(team, name) if side == "left" else None
        auto = dict(stats.rows(stats.read("valorant", f), True, {}, "auto", look)[1:])
        self.assertEqual((auto["MVP"], auto["MVP name"], auto["MVP picked"], auto["MVP headshot shown"]), ("Sammy", "Sam Lee", "auto", ""))
        mine = dict(stats.rows(stats.read("valorant", f), True, {}, "left 1", look)[1:])
        self.assertEqual((mine["MVP name"], mine["MVP flag"], mine["MVP headshot"], mine["MVP stat 1"]),
                         ("Owen Parker", "flags/ca.svg", "library/teams/players/o.png", "12"))
        other = dict(stats.rows(stats.read("valorant", f), True, {}, "right 1", look)[1:])
        self.assertEqual((other["MVP name"], other["MVP flag shown"]), ("Zed", ""))
        self.assertEqual((mine["Left player 1"], mine["Left player 1 ID"], mine["Left player 2"]), ("Owen Parker", "owen#NA1", "Sam Lee"))
        self.assertIsNone(player_named(team, "Sam Lee"))              # (only the in-game ID links a player)
        gone = dict(stats.rows(stats.read("valorant", f), True, {}, "right 4", look)[1:])
        self.assertEqual(gone["MVP"], "Sammy")                        # (picked one not in the game: the top one)
        self.assertEqual(dict(stats.rows(None, False)[1:])["MVP headshot shown"], "1")

    def test_agent_pictures_in_installed_app(self):
        """The built app keeps the packages in _internal/ and the engine's web
        files in _internal/apps/gfxengine/web: agent pictures are found there
        (they came out empty on every post-game graphic, owen 2026-11-26)."""
        import subprocess
        import sys
        here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        tmp = tempfile.mkdtemp()
        try:
            internal = os.path.join(tmp, "_internal")
            shutil.copytree(os.path.join(here, "gfxengine"), os.path.join(internal, "gfxengine"),
                            ignore=shutil.ignore_patterns("__pycache__"))
            agents = os.path.join(internal, "apps", "gfxengine", "web", "agents")
            os.makedirs(agents)
            shutil.copy(os.path.join(here, "web", "agents", "Jett.png"), agents)
            os.makedirs(os.path.join(internal, "web"))   # (the app's own web/, no agents)
            code = ("import sys; sys.frozen = True; sys._MEIPASS = sys.argv[1]; sys.path.insert(0, sys.argv[1]); "
                    "from gfxengine import stats; print(stats._agent_icon('Jett'))")
            out = subprocess.run([sys.executable, "-c", code, internal], capture_output=True, text=True, cwd=tmp,
                                 env=dict(os.environ, PYTHONPATH="", SCCBE_DATA=tmp))
            self.assertEqual(out.stdout.strip(), "agents/Jett.png", out.stderr)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_champion_or_headshot(self):
        from gfxengine import stats
        from gfxengine.teams import player_named
        team = {"players": [{"name": "Owen Parker", "ign": "Owen", "country": "ca", "photo": "library/teams/players/o.png"}]}
        icon = "https://ddragon.leagueoflegends.com/cdn/15.20.1/img/champion/Ahri.png"
        f = {"P1 NAME": "Owen", "P1 KDA": "5/1/2", "P1 CHAMPION ICON": icon, "P6 NAME": "Zed", "P6 KDA": "1/5/0"}
        look = lambda side, name: player_named(team, name) if side == "left" else None
        heads = dict(stats.rows(stats.read("lol", f), True, {}, "auto", look, {"left": "headshot"})[1:])
        self.assertEqual((heads["Left player 1 headshot"], heads["Left player 1 champion"], heads["MVP headshot shown"]),
                         ("library/teams/players/o.png", "", "1"))
        champs = dict(stats.rows(stats.read("lol", f), True, {}, "auto", look, {"left": "champion"})[1:])
        self.assertEqual((champs["Left player 1 headshot"], champs["Left player 1 champion"], champs["MVP headshot"]), ("", icon, ""))
        self.assertEqual(champs["MVP champion"], "https://ddragon.leagueoflegends.com/cdn/img/champion/tiles/Ahri_0.jpg")

    def test_kept_after_the_game(self):
        from gfxengine.stats import Stats
        tmp = tempfile.mkdtemp()
        try:
            s = Stats(tmp)
            self.assertTrue(s.update("VAL HUD", "valorant", {"LEFT P1 NAME": "Owen", "LEFT P1 K": 3}))
            self.assertFalse(s.update("VAL HUD", "valorant", {"LEFT P1 NAME": "Owen", "LEFT P1 K": 3}))
            self.assertFalse(s.update("VAL HUD", "valorant", {}))           # nothing: the stats stay
            again = Stats(tmp)                                               # (an engine restart)
            self.assertFalse(again.live())
            t = dict(again.rows()[1:])
            self.assertEqual((t["Status"], t["Left player 1"]), ("FINAL", "Owen"))
            again.clear()
            self.assertEqual(dict(Stats(tmp).rows()[1:])["Status"], "")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class RosterLinkTests(unittest.TestCase):
    def test_save_ign_to_player(self):
        from gfxengine.teams import Teams
        d = tempfile.mkdtemp()
        try:
            t = Teams(d)
            t.save([{"name": "Saints", "game": "League of Legends", "players": [
                {"name": "Topablo", "ign": "Old"}, {"name": "Matty", "ign": "Pablo"}]}])
            team = t.link("saints", "League of Legends", 0, "Pablo")
            self.assertEqual([p["ign"] for p in team["players"]], ["Pablo", ""])   # (one player per in-game ID)
            with self.assertRaises(ValueError):
                t.link("Saints", "", 5, "x")
        finally:
            shutil.rmtree(d)


class HeadshotTests(unittest.TestCase):
    def test_trimmed_to_the_player(self):
        from gfxengine.teams import trim_photo
        d = tempfile.mkdtemp()
        try:
            path = os.path.join(d, "p.png")
            im = Image.new("RGBA", (400, 600), (0, 0, 0, 0))
            im.paste((200, 50, 50, 255), (100, 200, 300, 600))
            im.save(path)
            self.assertTrue(trim_photo(path))
            self.assertEqual(Image.open(path).size, (204, 402))     # (the player, and 2px around)
            self.assertFalse(trim_photo(path))                       # (once is enough)
        finally:
            shutil.rmtree(d)


class PicturesTests(unittest.TestCase):
    def test_team_and_player_stats_each_have_their_own(self):
        from gfxengine import globalcfg
        old = globalcfg.clean({"pictures": {"left": "champion", "right": "headshot"}})["pictures"]   # (v1.0.20-23)
        self.assertEqual(old["team"], old["player"])
        self.assertEqual(old["player"], {"left": "champion", "right": "headshot"})


class UpdaterTests(unittest.TestCase):
    def test_update_leaves_the_users_files(self):
        from gfxengine.updater import Updater
        u = Updater()
        u.work_dir = tempfile.mkdtemp()
        try:
            with open(u._write_script(os.path.join(u.work_dir, "new")), encoding="utf-8") as f:
                text = f.read()
        finally:
            shutil.rmtree(u.work_dir)
        copy = [l for l in text.splitlines() if "/XD _internal" in l][0]
        for kept in ("workspaces", "workspace", "library", "settings.json"):
            self.assertIn(" " + kept, copy)


class GlobalTests(unittest.TestCase):
    def test_sponsors_rotate(self):
        from gfxengine import globalcfg
        g = globalcfg.clean({"sponsors": [{"logo": "a.png", "secs": 5}, {"logo": "b.png", "secs": 0}, {"secs": 3}],
                             "sponsor_epoch": 100})
        self.assertEqual([s["secs"] for s in g["sponsors"]], [5, 1])       # at least a second; no logo, no sponsor
        self.assertEqual(globalcfg.sponsor_now(g, 102), (0, 3))
        self.assertEqual(globalcfg.sponsor_now(g, 105.5)[0], 1)
        self.assertEqual(globalcfg.sponsor_now(g, 106)[0], 0)              # and round again
        new = globalcfg.sponsors_changed(g, globalcfg.clean(dict(g, sponsors=[{"logo": "b.png", "secs": 4}])))
        self.assertGreater(new["sponsor_epoch"], 100)
        rows = dict(globalcfg.rows(new)[1:])
        self.assertEqual((rows["Sponsor logo"], rows["Sponsors"]), ("b.png", "1"))
        self.assertEqual(rows["BG loop"], globalcfg.DEFAULT_LOOP)
        self.assertEqual(dict(globalcfg.rows(dict(new, bgloop={"on": False}))[1:])["BG loop"], "")

    def test_footer_logos_white_switch(self):
        from gfxengine import globalcfg
        sp = [{"logo": "a.png", "secs": 5}, {"logo": "b.png", "secs": 5, "white": False}]
        g = globalcfg.clean({"sponsors": sp})
        self.assertTrue(g["footer_white"])                                 # white by default, as before
        self.assertEqual([r[3] for r in globalcfg.sponsor_rows(g)[1:]], ["1", ""])
        off = globalcfg.clean(dict(g, footer_white=False))
        self.assertFalse(off["footer_white"])
        self.assertEqual([r[3] for r in globalcfg.sponsor_rows(off)[1:]], ["", ""])   # every logo in its colours
        self.assertEqual([s["white"] for s in off["sponsors"]], [True, False])         # each sponsor's own tick kept


class TimerTests(unittest.TestCase):
    def test_start_pause_reset_and_count_down(self):
        from gfxengine import globalcfg as gc
        t = gc.clean({})["timer"]
        t = gc.timer_action(t, "start", now=100)
        self.assertEqual(gc.timer_now(t, 165), 65)
        t = gc.timer_action(t, "toggle", now=165)                          # pause
        self.assertEqual((t["started"], gc.timer_now(t, 999)), (0, 65))
        t = gc.timer_action(t, "reset", now=170)
        self.assertEqual(t["secs"], 0)
        t = gc.timer_action(t, "set", secs=gc.parse_secs("5:00"), down=True, now=200)
        t = gc.timer_action(t, "start", now=200)
        self.assertEqual(gc.timer_now(t, 230), 270)
        self.assertEqual(gc.timer_now(t, 900), 0)                          # stops at 0
        self.assertFalse(gc.timer_running(t, 900))
        t = gc.timer_action(t, "toggle", now=900)                           # ran out: starts again from 5:00
        self.assertEqual(gc.timer_now(t, 910), 290)
        self.assertEqual(gc.parse_secs("1:02:03"), 3723)
        rows = dict(gc.rows({"timer": t})[1:])
        self.assertEqual((rows["Timer down"], float(rows["Timer secs"])), ("1", 300))


class PackTests(unittest.TestCase):
    def test_untouched_graphics_are_brought_up_to_date(self):
        from gfxengine import pack
        tmp = tempfile.mkdtemp()
        try:
            starter = os.path.join(tmp, "starter")
            os.makedirs(os.path.join(starter, "assets"))
            Image.new("RGB", (4, 4)).save(os.path.join(starter, "assets", "new.png"))
            old = blank_comp("Board")
            old["layers"].append(blank_layer("text", text="v1"))
            kept = blank_comp("Mine")
            new = json.loads(json.dumps(old))
            new["layers"][0]["text"] = "v2"
            new["layers"].append(dict(blank_layer("image"), src="assets/new.png"))
            mine_new = dict(kept, w=10)
            with open(os.path.join(starter, "project.json"), "w") as f:
                json.dump({"compositions": [new, mine_new], "global": {"sponsors": [{"logo": "assets/new.png", "secs": 5}]},
                           "pack_history": {"Board": [pack.signature(old)], "Mine": [pack.signature(kept)]}}, f)
            ws = Workspace(os.path.join(tmp, "ws"))
            changed = json.loads(json.dumps(kept))
            changed["layers"].append(blank_layer("text"))                  # changed in Composer: left alone
            ws.data["compositions"] = [json.loads(json.dumps(old)), changed]
            ws.data["colours_linked"] = 1     # (that's its own test)
            self.assertEqual(pack.upgrade(ws, starter), ["Board"])
            board = ws.data["compositions"][0]
            self.assertEqual((board["id"], board["layers"][0]["text"]), (old["id"], "v2"))
            self.assertTrue(os.path.isfile(os.path.join(ws.folder, "assets", "new.png")))
            self.assertEqual(ws.data["compositions"][1], changed)
            self.assertEqual(ws.data["global"]["sponsors"][0]["logo"], "assets/new.png")
            self.assertEqual(pack.upgrade(ws, starter), [])
            ws.close()
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_text_colours_and_the_backdrop_follow_global(self):
        from gfxengine import globalcfg, pack
        g = globalcfg.clean({})
        self.assertEqual(g["text"], {"primary": "#ffffff", "secondary": "#ffc52a"})
        g = globalcfg.clean({"text": {"primary": "#112233", "secondary": "nope"}})
        self.assertEqual(g["text"], {"primary": "#112233", "secondary": "#ffc52a"})
        rows = dict(globalcfg.rows(g)[1:])
        self.assertEqual((rows["Text primary"], rows["Text secondary"]), ("#112233", "#ffc52a"))
        tmp = tempfile.mkdtemp()
        try:
            ws = Workspace(os.path.join(tmp, "ws"))
            comp = blank_comp("Board")
            back = dict(blank_layer("image"), x=0, y=0, w=1920, h=1080, src="assets/bg.png")
            small = dict(blank_layer("image"), x=10, y=10, w=100, h=100, src="assets/x.png")
            loop = dict(blank_layer("video"), x=0, y=0, w=1920, h=1080, src="{{Global!BG loop}}", tint="{{Global!BG loop colour}}")
            comp["layers"] = [back, loop, small,
                              dict(blank_layer("text"), color="#FFFFFF"), dict(blank_layer("text"), color="#ffc52a"),
                              dict(blank_layer("text"), color="#123456")]
            ws.data["compositions"] = [comp]
            self.assertEqual(pack.upgrade(ws, None), ["Board"])
            ls = ws.data["compositions"][0]["layers"]
            self.assertEqual(ls[0].get("tint"), "{{Global!BG loop colour}}")
            self.assertNotIn("tint", ls[2])
            self.assertEqual([l["color"] for l in ls[3:]], ["{{Global!Text primary}}", "{{Global!Text secondary}}", "#123456"])
            # (once: a colour set back by hand afterwards stays)
            ls[3]["color"] = "#ffffff"
            self.assertEqual(pack.upgrade(ws, None), [])
            self.assertEqual(ws.data["compositions"][0]["layers"][3]["color"], "#ffffff")
            ws.close()
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_primary_colour_recolours_the_gold(self):
        from gfxengine import globalcfg
        g = globalcfg.clean({})
        self.assertEqual(g["accent"], "#ffc52a")
        rows = dict(globalcfg.rows(g)[1:])
        # (as designed until it's changed)
        self.assertEqual((rows["Primary colour"], rows["Text secondary"]), ("#ffc52a", "#ffc52a"))
        self.assertEqual(globalcfg.clean({"accent": "nope"})["accent"], "#ffc52a")
        self.assertEqual((globalcfg.clean({})["accent2"], dict(globalcfg.rows({})[1:])["Secondary colour"]), ("#000b05", "#000b05"))
        self.assertEqual(globalcfg.clean({"accent2": "#06142E"})["accent2"], "#06142e")
        g = globalcfg.clean({"accent": "#2A7FFF"})
        rows = dict(globalcfg.rows(g)[1:])
        self.assertEqual((rows["Primary colour"], rows["Text secondary"]), ("#2a7fff", "#2a7fff"))
        # a secondary that isn't gold stays as it was set
        rows = dict(globalcfg.rows(dict(g, text={"primary": "#ffffff", "secondary": "#00ff00"}))[1:])
        self.assertEqual(rows["Text secondary"], "#00ff00")
        ac = globalcfg.accent_colour
        self.assertEqual(ac("#ffc52a", "#e0181b"), "#e0181b")
        self.assertEqual(ac("#ffffff", "#e0181b"), "#ffffff")
        self.assertEqual(ac("#7200ff", "#e0181b"), "#7200ff")
        self.assertEqual(ac("#b28a1d", "#ffc52a"), "#b28a1d")
        dark = ac("#b28a1d", "#2a7fff")   # a darker gold: a darker blue
        r, gg, b = (int(dark[i:i + 2], 16) for i in (1, 3, 5))
        self.assertTrue(b > r and b < 0x2a7fff & 255 or b <= 255)
        self.assertTrue(b > gg > r)

    def test_team_stats_bars_take_the_team_colours(self):
        from gfxengine import pack
        tmp = tempfile.mkdtemp()
        try:
            ws = Workspace(os.path.join(tmp, "ws"))
            comp = blank_comp("Team stats")
            left = dict(blank_layer("image"), src="assets/Team stats/Rectangle 4.png")
            right = dict(blank_layer("image"), src="assets/Team stats/Rectangle 5 copy 2.png")
            mid = dict(blank_layer("image"), src="assets/Team stats/Line 1.png")
            other = dict(blank_layer("image"), src="assets/Team stats/Layer 1.png")
            comp["layers"] = [left, right, mid, other]
            ws.data["compositions"] = [comp]
            ws.data["colours_linked"] = 1
            self.assertEqual(pack.upgrade(ws, None), ["Team stats"])
            ls = ws.data["compositions"][0]["layers"]
            self.assertEqual([l.get("recolor") for l in ls], ["{{Global!Left color}}", "{{Global!Right color}}", "#ffffff", None])
            # (once: one set back by hand stays)
            del ls[0]["recolor"]
            self.assertEqual(pack.upgrade(ws, None), [])
            self.assertNotIn("recolor", ws.data["compositions"][0]["layers"][0])
            ws.close()
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_starter_is_linked(self):
        with open(os.path.join(ROOT, "starter", "project.json"), encoding="utf-8") as f:
            data = json.load(f)
        comps = {c["name"]: c for c in data["compositions"]}
        for name in ("Schedule", "Team stats", "Player stats"):
            self.assertTrue(any(l["name"] == "Background loop" for l in comps[name]["layers"]), name)
        srcs = {l.get("src") for l in comps["Scorebug & footer"]["layers"]}
        self.assertTrue({"{{Global!Left logo}}", "{{Global!Right logo}}", "{{Sponsors}}"} <= srcs)
        self.assertTrue(data["global"]["sponsors"])
        for sp in data["global"]["sponsors"]:
            self.assertTrue(os.path.isfile(os.path.join(ROOT, "starter", sp["logo"])), sp)
        self.assertTrue(data["pack_history"])
        kinds = {c["name"]: c.get("kind") for c in data["compositions"]}
        self.assertEqual((kinds["Schedule"], kinds["Caster lower third"], kinds["Scorebug & footer"]), ("board", "lower third", "overlay"))
        self.assertTrue(any(l["type"] == "bracket" for l in comps["Top 8 bracket"]["layers"]))
        self.assertTrue(any("{{Tournament!Group A 1st}}" == l.get("text") for l in comps["Group bracket"]["layers"]))
        self.assertTrue(data["global"]["ticker"])
        self.assertFalse({"Title screen", "Starting soon", "Team graphic", "Sponsor footer"} & set(comps))
        self.assertEqual(len(data["global"]["sponsors"]), 8)
        self.assertTrue(any(l.get("src") == "{{Sponsors all}}" for l in comps["Team stats"]["layers"]))
        sch = comps["Schedule"]["layers"]
        self.assertEqual(len([l for l in sch if l.get("show") == "{{Schedule!Match 3 show}}"]), 6)
        self.assertTrue(any(l.get("src") == "{{Global!Left logo}}" for l in sch))
        self.assertTrue(all(l.get("divider") for l in sch if l.get("scroll")))
        self.assertEqual(len(data["global"]["schedule"]["matches"]), 3)
        self.assertEqual([l["text"] for l in sch if l["name"].startswith("Clock")], ["{{clock}}", "{{Global!Clock label}}"])
        bug = comps["Timer bug"]
        self.assertEqual([l.get("text") for l in bug["layers"]], [None, "HIGHLIGHTS", "{{timer}}"])
        self.assertTrue(os.path.isfile(os.path.join(ROOT, "starter", bug["layers"][0]["src"])))
        self.assertIn("Timer bug", data["pack_new"])


class PackUpgradeTests(unittest.TestCase):
    def test_removed_graphics_and_new_sponsors(self):
        from gfxengine import pack
        tmp = tempfile.mkdtemp()
        try:
            old = dict(blank_comp("Title screen"), id="c1")
            edited = dict(blank_comp("Starting soon"), id="c2", width=1280)
            kept = dict(blank_comp("Schedule"), id="c3")
            starter = os.path.join(tmp, "starter")
            os.makedirs(os.path.join(starter, "assets", "sponsors"))
            with open(os.path.join(starter, "assets", "sponsors", "Intel logo.png"), "wb") as f:
                f.write(b"png")
            with open(os.path.join(starter, "project.json"), "w") as f:
                json.dump({"compositions": [kept], "pack_removed": ["Title screen", "Starting soon"],
                           "pack_history": {"Title screen": [pack.signature(old)], "Starting soon": [pack.signature(blank_comp("Starting soon"))]},
                           "global": {"sponsor_set": 2, "sponsors": [{"logo": "assets/sponsors/Intel logo.png", "secs": 10}]}}, f)
            ws = Workspace(os.path.join(tmp, "ws"), starter="")
            ws.data["compositions"] = [old, edited, kept]
            ws.data["global"] = {"sponsors": [{"logo": "assets/sponsors/Subway.png", "secs": 10}]}
            pack.upgrade(ws, starter)
            # The untouched graphic goes, the edited one stays; the old sponsors are replaced.
            self.assertEqual([c["name"] for c in ws.data["compositions"]], ["Starting soon", "Schedule"])
            self.assertEqual([sp["logo"] for sp in ws.data["global"]["sponsors"]], ["assets/sponsors/Intel logo.png"])
            self.assertTrue(os.path.isfile(os.path.join(tmp, "ws", "assets", "sponsors", "Intel logo.png")))
            # Sponsors someone chose themselves stay.
            ws.data["global"]["sponsors"] = [{"logo": "assets/sponsors/Mine.png", "secs": 5}]
            pack.upgrade(ws, starter)
            self.assertEqual(ws.data["global"]["sponsors"][0]["logo"], "assets/sponsors/Mine.png")
            # A graphic new to the pack: added once, and stays deleted if deleted.
            with open(os.path.join(starter, "project.json")) as f:
                project = json.load(f)
            project["compositions"].append(dict(blank_comp("Timer bug"), id="c9"))
            project["pack_new"] = ["Timer bug"]
            with open(os.path.join(starter, "project.json"), "w") as f:
                json.dump(project, f)
            self.assertEqual(pack.upgrade(ws, starter), ["Timer bug"])
            ws.data["compositions"] = [c for c in ws.data["compositions"] if c["name"] != "Timer bug"]
            self.assertEqual(pack.upgrade(ws, starter), [])
            self.assertNotIn("Timer bug", [c["name"] for c in ws.data["compositions"]])
            ws.close()
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class ScheduleTests(unittest.TestCase):
    def test_rows(self):
        from gfxengine import schedule
        s = {"count": 2, "matches": [{"tournament": "NACE", "game": "ROCKET LEAGUE", "type": "PLAYOFFS", "team1": "A", "team2": "B",
                                      "date": "2026-11-11", "time": "09:05"}, {"game": "VALORANT", "date": "bad"},
                                     {"tournament": "Third"}]}
        r = dict(schedule.rows(s)[1:])
        self.assertEqual((r["Count"], r["Match 1 game"], r["Match 1 teams"], r["Match 1 when"]), ("2", "ROCKET LEAGUE | PLAYOFFS", "A vs. B", "WED 11/11  |  9:05 AM"))
        self.assertEqual((r["Match 2 show"], r["Match 2 when"], r["Match 3 show"]), ("1", "", ""))
        self.assertEqual(schedule.clean({"count": 7})["count"], 3)
        self.assertEqual(dict(schedule.rows({})[1:])["Match 1 show"], "")


class StandingsTests(unittest.TestCase):
    def test_rows(self):
        from gfxengine import standings
        s = standings.clean({"count": 8, "stat": "record", "stat2": "winpct", "subtitle": "STANDINGS",
                             "teams": [{"name": "A", "w": "6", "l": "1"}, {"name": "B", "w": 2, "l": "5", "diff": "3"}, {"name": "", "w": "x"}]})
        rows = dict(standings.rows(s, lambda n: {"logo": f"library/teams/{n}.png"} if n == "A" else None, "NACE")[1:])
        self.assertEqual((rows["Title"], rows["Subtitle"]), ("NACE", "STANDINGS"))
        self.assertEqual((rows["Team 1"], rows["Team 1 logo"], rows["Team 1 stat 1"], rows["Team 1 stat 2"]),
                         ("A", "library/teams/A.png", "6-1", "86%"))
        self.assertEqual((rows["Team 2 diff"], rows["Team 3 shown"], rows["Team 3 wins"]), ("+3", "", ""))
        self.assertEqual((rows["Stat 2 shown"], rows["One stat"], rows["Team 2 stat 2 shown"]), ("1", "", "1"))
        self.assertNotIn("Team 9", rows)
        self.assertIn("Team 16", dict(standings.rows(dict(s, count=16))[1:]))
        self.assertEqual(standings.clean({"count": 12, "stat": "x", "stat2": "wins"})["count"], 8)
        self.assertEqual(standings.clean({"stat": "wins", "stat2": "wins"})["stat2"], "")
        # (the Global configuration keeps them)
        from gfxengine import globalcfg
        self.assertEqual(globalcfg.clean({"standings": {"count": 16}})["standings"]["count"], 16)


class MapBansTableTests(unittest.TestCase):
    """The VALORANT HUD's map bans as the "VALORANT map bans" table (a board
    made in Composer reads them; the HUD's own Map bans page is untouched)."""

    BO3 = [{"action": "ban", "team": "left", "map": "Summit"}, {"action": "ban", "team": "right", "map": "Lotus"},
           {"action": "pick", "team": "left", "map": "Corrode", "side": "attack", "side_team": "right"},
           {"action": "pick", "team": "right", "map": "Sunset", "side": "defence", "side_team": "left"},
           {"action": "ban", "team": "left", "map": "Abyss"}, {"action": "ban", "team": "right", "map": ""},
           {"action": "decider", "team": None, "map": "Bind", "side": "attack", "side_team": "left"}]

    def test_rows(self):
        from gfxengine import mapbans
        g = {"best_of": 3, "left": {"name": "Team Ruin", "short": "RUIN", "logo": "assets/ruin.png", "color": "#f00"},
             "right": {"name": "Team Bar", "short": "BAR", "logo": "", "color": "#00f"}}
        feed = {"map_bans": mapbans.clean({"team_a": "left", "bo3": self.BO3, "bo1": []}), "base": "http://localhost:8788"}
        r = dict(mapbans.rows(feed, g)[1:])
        self.assertEqual((r["Format"], r["Team A"], r["Team B short"]), ("Bo3", "Team Ruin", "BAR"))
        self.assertEqual((r["Step 1 map caps"], r["Step 1 label"], r["Step 1 team logo"]), ("SUMMIT", "BAN RUIN", "assets/ruin.png"))
        self.assertEqual(r["Step 1 picture"], "http://localhost:8788/map-art/Summit")
        self.assertEqual((r["Step 3 label"], r["Step 3 side"], r["Step 3 side team short"]), ("RUIN PICK", "ATTACK", "BAR"))
        self.assertEqual((r["Step 6 label"], r["Step 6 map"], r["Step 6 shown"], r["Step 6 picture"]), ("BAN BAR", "", "", ""))
        self.assertEqual((r["Decider map"], r["Decider label"], r["Map 3 map"], r["Map 1 map"]), ("Bind", "DECIDER", "Bind", "Corrode"))
        self.assertEqual((r["Pick 2 team"], r["Ban 3 map"], r["Ban 5 map"]), ("Team Bar", "Abyss", ""))
        # (a best of one shows the Bo1 veto: empty here)
        self.assertEqual(dict(mapbans.rows(feed, dict(g, best_of=1))[1:])["Step 1 map"], "")
        # Nothing sent yet: every field there, empty.
        empty = dict(mapbans.rows(None, g)[1:])
        self.assertEqual((empty["Step 7 label"], empty["Decider picture"]), ("", ""))
        self.assertEqual(set(empty), set(r))
        # Junk from the network is dropped.
        junk = mapbans.clean({"bo3": [{"action": "x", "team": "up", "map": "<b>Bind</b>", "side": "?"}] * 9})
        self.assertEqual(len(junk["bo3"]), 7)
        self.assertEqual(junk["bo3"][0], {"action": "ban", "team": "", "map": "bBindb", "side": "", "side_team": ""})
        self.assertIsNone(mapbans.clean("nope"))

    def test_series_maps(self):
        from gfxengine import mapbans
        g = {"best_of": 3, "left": {"name": "Team Ruin", "short": "RUIN", "logo": "assets/ruin.png"},
             "right": {"name": "Team Bar", "short": "BAR", "logo": "assets/bar.png"}}
        raw = {"team_a": "left", "bo3": self.BO3, "current": 3,
               "series": [{"name": "Corrode", "winner": "right", "score": {"left": 0, "right": 13}},
                          {"name": "Sunset", "winner": "left", "score": {"left": 13, "right": 7}},
                          {"name": "", "winner": "", "score": None}]}
        r = dict(mapbans.rows({"map_bans": mapbans.clean(raw), "base": "http://pc:8788"}, g)[1:])
        self.assertEqual((r["Series map 1 score"], r["Series map 1 label"], r["Series map 1 winner logo"]),
                         ("0 - 13", "BAR WIN", "assets/bar.png"))
        self.assertEqual((r["Series map 2 won"], r["Series map 2 next"], r["Series map 2 picture"]),
                         ("1", "", "http://pc:8788/map-art/Sunset"))
        # (not set on Series & maps yet: the veto's decider, up next)
        self.assertEqual((r["Series map 3 caps"], r["Series map 3 label"], r["Series map 3 score"]), ("BIND", "NEXT", ""))
        self.assertEqual((r["Series map 4"], r["Series map 5 label"]), ("", ""))

    def test_from_the_hud(self):
        from gfxengine import mapbans
        from gfxengine.app import Engine
        tmp = tempfile.mkdtemp()
        try:
            engine = Engine(Settings(os.path.join(tmp, "settings.json")), os.path.join(tmp, "workspaces"),
                            starter=os.path.join(ROOT, "starter"), library_dir=os.path.join(tmp, "library"),
                            legacy_dir=os.path.join(tmp, "none"))
            if not engine.ws:
                engine.create_workspace("Test")
            self.assertIn(mapbans.TABLE, engine.data_snapshot()["tables"])
            body = {"source": "VALORANT HUD", "game": "valorant", "fields": {}, "hud": {"port": 8778, "graphics": []},
                    "map_bans": {"team_a": "right", "bo3": self.BO3, "bo1": []}}
            engine.ingest(body, "127.0.0.1")
            rows = dict(engine.data_snapshot()["tables"][mapbans.TABLE][1:])
            self.assertEqual(rows["Step 2 picture"], "http://localhost:8778/map-art/Lotus")
            self.assertEqual(rows["Pick 1 map"], "Corrode")
            # A HUD on another PC: its address.
            engine.feeds.clear()
            engine.ingest(body, "10.230.1.5")
            rows = dict(engine.data_snapshot()["tables"][mapbans.TABLE][1:])
            self.assertEqual(rows["Step 2 picture"], "http://10.230.1.5:8778/map-art/Lotus")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class TournamentTests(unittest.TestCase):
    def test_team_initial(self):
        from gfxengine import tournament
        self.assertEqual([tournament.initial(n) for n in ("Team Shaun", "TEAM hybrid", "Winthrop", "", "  team  ezo")],
                         ["S", "H", "W", "", "E"])
        rows = dict(tournament.rows({"top": {"teams": ["Team Barrett", "", "Team Ruin"]}})[1:])
        self.assertEqual((rows["Top R1 M1 team 1 initial"], rows["Top R1 M1 team 2 initial"], rows["Top R2 M1 team 1 initial"]),
                         ("B", "", "B"))

    def test_knockout_winners_go_through(self):
        from gfxengine import tournament
        t = tournament.clean({"top": {"size": 8, "teams": ["A", "B", "C", "D", "E", "", "G", "H"],
                                      "scores": {"R1 M1": [2, 0], "R1 M2": ["1", "2"], "R1 M4": ["3", "3"], "R2 M1": ["2", "1"]}}})
        rows = dict(tournament.rows(t, lambda n: {"short": n.lower(), "logo": f"library/teams/{n}.png"} if n == "A" else None)[1:])
        self.assertEqual((rows["Top teams"], rows["Top size"]), ("7", "8"))    # (7 teams typed in: "7 COMPETITOR BRACKET")
        self.assertEqual((rows["Top R2 M1 team 1"], rows["Top R2 M1 team 2"]), ("A", "D"))
        self.assertEqual(rows["Top R2 M2 team 1"], "E")                  # nobody against it: through
        self.assertEqual(rows["Top R2 M2 team 2"], "")                   # a draw: not decided
        self.assertEqual((rows["Top R3 M1 team 1"], rows["Top R3 M1 team 1 logo"], rows["Top R3 M1 team 1 short"]),
                         ("A", "library/teams/A.png", "a"))
        self.assertEqual((rows["Top semi 1"], rows["Top semi 1 score"], rows["Top final 1"]), ("A", "2", "A"))
        self.assertEqual(rows["Top champion"], "")
        t["top"]["size"] = 16
        rows16 = dict(tournament.rows(t)[1:])
        self.assertIn("Top R4 M1 team 1", rows16)
        self.assertEqual(rows16["Top R2 M3 team 1"], "")                 # (16: the 9th team on is empty)
        self.assertEqual(tournament.clean({"top": {"size": 12}})["top"]["size"], 8)

    def test_byes_are_left_out_and_their_teams_wait_in_the_next_round(self):
        from gfxengine import tournament
        # owen's 12 teams in the 16 bracket: 4 first round matches with nobody against one team.
        teams = ["SC", "", "WL", "CC", "HP", "", "UW", "OT", "UT", "", "WA", "TM", "YU", "", "DC", "US"]
        t = tournament.clean({"top": {"size": 16, "teams": teams, "scores": {"R1 M2": ["2", "0"]}}})
        rows = dict(tournament.rows(t)[1:])
        self.assertEqual((rows["Top teams"], rows["Top size"]), ("12", "16"))
        kinds = [rows[f"Top R1 M{m} kind"] for m in range(1, 9)]
        self.assertEqual(kinds, ["bye", "match"] * 4)
        self.assertEqual(rows["Top R1 M1 winner"], "SC")
        self.assertEqual((rows["Top R2 M1 team 1"], rows["Top R2 M1 team 2"]), ("SC", "WL"))
        self.assertEqual((rows["Top R2 M2 team 1"], rows["Top R2 M2 team 2"]), ("HP", ""))
        self.assertTrue(all(rows[f"Top R{r} M{m} kind"] == "match" for r, n in ((2, 4), (3, 2), (4, 1)) for m in range(1, n + 1)))
        # Teams only in the top half: the bottom half's matches aren't there, and the semi-final winner is champion.
        half = tournament.clean({"top": {"size": 16, "teams": list("ABCDEFGH"), "scores": {
            "R1 M1": [1, 0], "R1 M2": [1, 0], "R1 M3": [1, 0], "R1 M4": [1, 0], "R2 M1": [1, 0], "R2 M2": [0, 1], "R3 M1": [1, 0]}}})
        hr = dict(tournament.rows(half)[1:])
        self.assertEqual((hr["Top R1 M5 kind"], hr["Top R3 M2 kind"], hr["Top R4 M1 kind"]), ("none", "none", "bye"))
        self.assertEqual((hr["Top teams"], hr["Top champion"]), ("8", "A"))
        # A full bracket, and an empty one: every match is played, as before.
        full = dict(tournament.rows({"top": {"size": 8, "teams": list("ABCDEFGH")}})[1:])
        empty = dict(tournament.rows({"top": {"size": 16}})[1:])
        for rws, n in ((full, 8), (empty, 16)):
            self.assertEqual(rws["Top teams"], str(n))
            self.assertEqual({v for k, v in rws.items() if k.endswith(" kind")}, {"match"})
        # Double elimination: a bye has no loser, so the lower bracket's first round is byes too.
        d = tournament.clean({"top": {"size": 16, "format": "double", "teams": teams, "scores": {}}})
        dr = dict(tournament.rows(d)[1:])
        self.assertEqual([dr[f"Top R1 M{m} kind"] for m in range(1, 9)], ["bye", "match"] * 4)
        self.assertEqual({dr[f"Top L1 M{m} kind"] for m in range(1, 5)}, {"bye"})
        self.assertEqual({dr[f"Top L2 M{m} kind"] for m in range(1, 5)}, {"match"})
        d["top"]["scores"] = {"R1 M2": ["2", "0"]}
        dr = dict(tournament.rows(d)[1:])
        self.assertEqual((dr["Top L1 M1 winner"], dr["Top L2 M1 team 1"]), ("CC", "CC"))    # (the loser goes on, nobody to play)

    def test_double_elimination(self):
        from gfxengine import tournament
        sc = {"R1 M1": [2, 0], "R1 M2": [2, 0], "R1 M3": [2, 0], "R1 M4": [2, 0], "R2 M1": [2, 0], "R2 M2": [0, 2], "R3 M1": [2, 1],
              "L1 M1": [2, 0], "L1 M2": [0, 2], "L2 M1": [2, 0], "L2 M2": [2, 0], "L3 M1": [2, 0], "L4 M1": [0, 2], "GF": [1, 2]}
        t = tournament.clean({"top": {"size": 8, "format": "double", "teams": list("ABCDEFGH"), "scores": sc}})
        rows = dict(tournament.rows(t)[1:])
        self.assertEqual(rows["Top format"], "double")
        self.assertEqual((rows["Top L1 M1 team 1"], rows["Top L1 M1 team 2"]), ("B", "D"))       # first round losers
        self.assertEqual((rows["Top L2 M1 team 1"], rows["Top L2 M1 team 2"]), ("B", "E"))       # upper losers drop in, crossed
        self.assertEqual((rows["Top L2 M2 team 1"], rows["Top L2 M2 team 2"]), ("H", "C"))
        self.assertEqual((rows["Top L4 M1 team 1"], rows["Top L4 M1 team 2"]), ("B", "G"))       # the upper final's loser
        self.assertEqual((rows["Top GF team 1"], rows["Top GF team 2"], rows["Top GF winner"]), ("A", "G", "G"))
        self.assertEqual((rows["Top GF2 team 1"], rows["Top GF2 team 2"]), ("A", "G"))           # the lower team won: reset
        self.assertEqual(rows["Top champion"], "")
        t["top"]["scores"]["GF2"] = ["3", "1"]
        self.assertEqual(dict(tournament.rows(t)[1:])["Top champion"], "A")
        t["top"]["reset"] = False
        self.assertEqual(dict(tournament.rows(t)[1:])["Top champion"], "G")
        # 16 teams, with byes: nobody waits on an empty slot.
        t16 = tournament.clean({"top": {"size": 16, "format": "double", "teams": list("ABCDEFGHIJKLM"), "scores": {}}})
        r16 = dict(tournament.rows(t16)[1:])
        self.assertIn("Top L6 M1 team 1", r16)
        self.assertEqual(r16["Top R2 M4 team 1"], "M")
        self.assertEqual(r16["Top R3 M2 team 2"], "M")     # (nobody against it twice: through)
        self.assertEqual(r16["Top R2 M1 team 1"], "")      # (not played yet)
        self.assertEqual(tournament.clean({"top": {"format": "triple"}})["top"]["format"], "single")
        self.assertEqual(r16["Top short names"], "off")
        self.assertEqual(dict(tournament.rows({"top": {"short": True}})[1:])["Top short names"], "on")

    def test_groups(self):
        from gfxengine import tournament
        g = {"name": "GROUP A", "teams": ["A", "B", "C", "D"],
             "scores": {"Opening 1": ["2", "1"], "Opening 2": ["0", "2"], "Winners": ["1", "2"], "Elimination": ["2", "0"], "Decider": ["0", "2"]}}
        rows = dict(tournament.rows({"groups": [g]})[1:])
        self.assertEqual((rows["Group A Winners team 1"], rows["Group A Winners team 2"]), ("A", "D"))
        self.assertEqual((rows["Group A Elimination team 1"], rows["Group A Elimination team 2"]), ("B", "C"))
        self.assertEqual((rows["Group A Decider team 1"], rows["Group A Decider team 2"]), ("A", "B"))
        self.assertEqual((rows["Group A 1st"], rows["Group A 2nd"]), ("D", "B"))
        self.assertEqual(rows["Group B name"], "GROUP B")

    def test_six_or_eight_groups_and_old_four_group_tournaments(self):
        from gfxengine import tournament
        # A tournament saved before the group count: its four groups come back as they were.
        old = {"groups": [{"name": f"POOL {g}", "teams": [g + "1", g + "2", g + "3", g + "4"], "scores": {"Opening 1": ["2", "0"]}}
                          for g in "ABCD"]}
        t = tournament.clean(old)
        self.assertEqual(t["group_count"], 4)
        self.assertEqual(len(t["groups"]), 8)
        for i, g in enumerate("ABCD"):
            self.assertEqual(t["groups"][i], old["groups"][i])
        self.assertEqual(t["groups"][4]["name"], "GROUP E")
        self.assertEqual(tournament.clean(t), t)
        rows = dict(tournament.rows(old)[1:])
        self.assertEqual((rows["Groups"], rows["Group A Winners team 1"], rows["Group D name"]), ("4", "A1", "POOL D"))
        # Six groups: E and F get the same matches; going back to 4 keeps them.
        t["group_count"] = 6
        t["groups"][5] = {"name": "GROUP F", "teams": ["P", "Q", "R", "S"], "scores": {"Opening 1": ["0", "2"]}}
        t = tournament.clean(t)
        rows = dict(tournament.rows(t)[1:])
        self.assertEqual((rows["Groups"], rows["Group F Winners team 1"]), ("6", "Q"))
        t["group_count"] = 4
        self.assertEqual(tournament.clean(t)["groups"][5]["teams"], ["P", "Q", "R", "S"])
        self.assertEqual(tournament.clean({"group_count": 5})["group_count"], 4)
        self.assertEqual(tournament.clean({"group_count": "8"})["group_count"], 8)
        self.assertEqual(tournament.default()["group_count"], 4)

    def test_group_bracket_e_to_h_graphic(self):
        with open(os.path.join(ROOT, "starter", "project.json"), encoding="utf-8") as f:
            data = json.load(f)
        comps = {c["name"]: c for c in data["compositions"]}
        self.assertIn("Group bracket E-H", data["pack_new"])
        self.assertIn("Group bracket E-H", data["pack_history"])
        text = json.dumps(comps["Group bracket E-H"])
        for g in "EFGH":
            self.assertIn(f"{{{{Tournament!Group {g} 1st}}}}", text)
        for g in "ABCD":
            self.assertNotIn(f"Tournament!Group {g} ", text)
        whens = {l["text"]: l.get("when") for l in comps["Group bracket E-H"]["layers"] if l.get("type") == "text"}
        self.assertIsNone(whens["{{Tournament!Group E 1st}}"])
        self.assertEqual(whens["{{Tournament!Group G 1st}}"][0]["to"], "7")
        self.assertEqual(whens["{{Tournament!Group H name}}"][0]["to"], "8")
        self.assertFalse(any("when" in l for l in comps["Group bracket"]["layers"]))


class SavedTournamentTests(unittest.TestCase):
    """Saved tournaments: each event's brackets, standings, schedule and logo, switched from a dropdown."""

    def _engine(self, tmp, ws=None):
        from gfxengine.app import Engine
        engine = Engine(Settings(os.path.join(tmp, "settings.json")), ws or os.path.join(tmp, "workspaces"),
                        starter=None, library_dir=os.path.join(tmp, "library"), legacy_dir=os.path.join(tmp, "none"))
        self.addCleanup(engine.beacon.stop)
        return engine

    def test_tournament_logos_square_and_wide(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        engine = self._engine(tmp)
        png = io.BytesIO()
        Image.new("RGBA", (40, 10), (255, 0, 0, 255)).save(png, "PNG")
        rows = lambda: dict(r[:2] for r in engine.data_snapshot()["tables"]["Global"])
        # Only a wide logo: both rows show it (the 1:1 one stands in, and the other way round).
        engine.save_global_logo("tournament_wide", "wide.png", png.getvalue())
        wide = engine.global_config()["tournament_logo_wide"]
        self.assertTrue(wide.startswith("assets/logos/"))
        self.assertEqual(engine.global_config()["tournament_logo"], "")
        self.assertEqual((rows()["Tournament logo"], rows()["Tournament logo wide"]), (wide, wide))
        # Both: each its own.
        engine.save_global_logo("tournament", "square.png", png.getvalue())
        square = engine.global_config()["tournament_logo"]
        self.assertEqual((rows()["Tournament logo"], rows()["Tournament logo wide"]), (square, wide))
        # The open tournament keeps both; a new one starts with neither; switching back brings them back.
        first = engine.tournaments_info()["active"]
        t = next(x for x in engine.tournaments_info()["tournaments"] if x["id"] == first)
        self.assertEqual((t["logo_square"], t["logo_wide"]), (square, wide))
        engine.new_tournament("Other")
        g = engine.global_config()
        self.assertEqual((g["tournament_logo"], g["tournament_logo_wide"]), ("", ""))
        # (a logo for a tournament that isn't open: its own data only)
        info = engine.tournament_logo(first, "w2.png", png.getvalue(), wide=True)
        w2 = next(x for x in info["tournaments"] if x["id"] == first)["logo_wide"]
        self.assertNotEqual(w2, wide)
        self.assertEqual(engine.global_config()["tournament_logo_wide"], "")
        engine.open_tournament(first)
        g = engine.global_config()
        self.assertEqual((g["tournament_logo"], g["tournament_logo_wide"]), (square, w2))
        # A graphic's tournament logo: 1:1 <-> wide, the rest of the layer as it was.
        comp = engine.ws.add_comp({"name": "T", "layers": [
            {"id": "a", "type": "image", "src": "{{Global!Tournament logo}}"},
            {"id": "b", "type": "image", "src": "{{Global!Left logo}}"}]})
        from gfxengine.project import tournament_logo_kind
        self.assertEqual(tournament_logo_kind(engine.ws.comp(comp["id"])), "square")
        c = engine.ws.set_tournament_logo(comp["id"], True)
        self.assertEqual([l["src"] for l in c["layers"]], ["{{Global!Tournament logo wide}}", "{{Global!Left logo}}"])
        self.assertEqual(tournament_logo_kind(c), "wide")
        c = engine.ws.set_tournament_logo(comp["id"], False)
        self.assertEqual(c["layers"][0]["src"], "{{Global!Tournament logo}}")
        # Saved with the workspace.
        engine.ws.close()
        g = self._engine(tmp).global_config()
        self.assertEqual((g["tournament_logo"], g["tournament_logo_wide"]), (square, w2))

    def test_old_workspace_becomes_a_tournament_and_switching_swaps_the_data(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        # A workspace from before tournaments, with brackets and standings in Global.
        folder = os.path.join(tmp, "workspaces", "show")
        os.makedirs(os.path.join(folder, "assets"))
        from gfxengine.project import blank_project
        proj = blank_project()
        proj["name"] = "Show"
        proj["global"] = {"event": "NACE Fall", "tournament_logo": "assets/logos/nace.png",
                          "tournament": {"top": {"size": 8, "teams": ["A", "B"], "scores": {"R1 M1": ["2", "0"]}}},
                          "standings": {"teams": [{"name": "A", "w": "3", "l": "1"}]},
                          "left": {"name": "Left team"}}
        with open(os.path.join(folder, "project.json"), "w") as f:
            json.dump(proj, f)
        engine = self._engine(tmp)
        info = engine.tournaments_info()
        self.assertEqual(len(info["tournaments"]), 1)
        first = info["tournaments"][0]
        self.assertEqual((first["name"], first["logo"], first["teams"], first["standings"]),
                         ("NACE Fall", "assets/logos/nace.png", 2, 1))
        self.assertIn("tournaments", engine.ws.get())   # (saved, not made up each time)

        # A new one starts blank, and the graphics show it; the left team (not the tournament's) stays.
        info = engine.new_tournament("Winter Open")
        self.assertEqual(info["active"], "winter-open")
        g = engine.global_config()
        self.assertEqual(g["event"], "Winter Open")
        self.assertEqual(g["tournament"]["top"]["teams"][:2], ["", ""])
        self.assertEqual(g["standings"]["teams"][0]["name"], "")
        self.assertEqual(g["left"]["name"], "Left team")
        # Edits in Global are kept by the open tournament...
        engine.set_global({"standings": {"teams": [{"name": "Z", "w": "1"}]}})
        rows = dict(r[:2] for r in engine.data_snapshot()["tables"]["Global"])
        self.assertEqual(rows["Tournament name"], "Winter Open")
        # ...and switching back brings the first one's data back.
        engine.open_tournament(first["id"])
        g = engine.global_config()
        self.assertEqual((g["event"], g["tournament_logo"]), ("NACE Fall", "assets/logos/nace.png"))
        self.assertEqual(g["tournament"]["top"]["scores"]["R1 M1"], ["2", "0"])
        self.assertEqual(g["standings"]["teams"][0]["name"], "A")
        engine.open_tournament("winter-open")
        self.assertEqual(engine.global_config()["standings"]["teams"][0]["name"], "Z")

        # A copy keeps the brackets; renaming follows into the event; delete opens another.
        engine.open_tournament(first["id"])
        info = engine.new_tournament("NACE Fall Week 2", copy_current=True)
        self.assertEqual(engine.global_config()["tournament"]["top"]["teams"][:2], ["A", "B"])
        engine.rename_tournament(info["active"], "NACE Fall W2")
        self.assertEqual(engine.global_config()["event"], "NACE Fall W2")
        info = engine.delete_tournament(info["active"])
        self.assertEqual(len(info["tournaments"]), 2)
        self.assertIn(info["active"], [x["id"] for x in info["tournaments"]])
        with self.assertRaises(KeyError):
            engine.open_tournament("nope")

        # A logo for one that isn't open goes into its own data only.
        png = io.BytesIO()
        Image.new("RGBA", (4, 4), (255, 0, 0, 255)).save(png, "PNG")
        other = next(x for x in info["tournaments"] if x["id"] != info["active"])
        before = engine.global_config()["tournament_logo"]
        info = engine.tournament_logo(other["id"], "logo.png", png.getvalue())
        self.assertTrue(next(x for x in info["tournaments"] if x["id"] == other["id"])["logo"].startswith("assets/logos/"))
        self.assertEqual(engine.global_config()["tournament_logo"], before)

        # It's all saved with the workspace.
        engine.ws.close()
        engine2 = self._engine(tmp)
        self.assertEqual(engine2.tournaments_info()["active"], info["active"])
        self.assertEqual(len(engine2.tournaments_info()["tournaments"]), 2)

    def test_last_tournament_cant_be_deleted(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        engine = self._engine(tmp)
        if not engine.ws:
            engine.create_workspace("Test")
        only = engine.tournaments_info()["tournaments"]
        self.assertEqual(len(only), 1)
        with self.assertRaises(ValueError):
            engine.delete_tournament(only[0]["id"])


class TeamsTests(unittest.TestCase):
    def test_csv(self):
        from gfxengine.teams import Teams, roster_rows
        tmp = tempfile.mkdtemp()
        try:
            teams = Teams(tmp)
            n = teams.import_csv("Team,Abbreviation,Logo,Color\nSt. Clair Saints,SCC,saints.png,0b6b3a\nGeorge Mason,GMU,https://x/gmu.png,#123456\n,,,\n")
            self.assertEqual(n, 2)
            self.assertEqual(teams.find("scc"), {"name": "St. Clair Saints", "short": "SCC", "logo": "library/teams/saints.png", "color": "#0b6b3a",
                                                  "game": "", "overlay": "", "color2": "", "players": []})
            self.assertEqual(teams.find("george mason")["logo"], "https://x/gmu.png")
            teams.import_csv("Name,Short name\nSt. Clair Saints,SAINTS\n")      # updates, keeps the rest
            again = Teams(tmp)                                                   # (read back from the CSV)
            self.assertEqual((len(again.list()), again.find("St. Clair Saints")["short"], again.find("St. Clair Saints")["color"]),
                             (2, "SAINTS", "#0b6b3a"))
            logo = again.save_logo("Humber Hawks", "hawks.png", b"png")
            self.assertEqual(logo, "library/teams/Humber Hawks.png")
            self.assertTrue(os.path.isfile(os.path.join(tmp, "teams", "Humber Hawks.png")))
            self.assertEqual(again.find("Humber Hawks")["logo"], logo)
            with self.assertRaises(ValueError):
                again.import_csv("Name,Short name\n")
            # The same school in two games, with rosters.
            again.import_csv("Name,Game,Player 1,Player 1 ID,Player 1 country,Player 1 headshot,Player 2 ID,Player 2 country\n"
                             "St. Clair Saints,Rocket League,Jason,Jazii,Germany,jazii.png,Pzy,at\n"
                             "St. Clair Saints,Valorant,,Ace,ca,,,\n")
            rl = again.find("St. Clair Saints", "rocket league")
            self.assertEqual(rl["players"][0], {"name": "Jason", "ign": "Jazii", "country": "de", "photo": "library/teams/jazii.png", "main": ""})
            self.assertEqual(rl["players"][1]["country"], "at")
            self.assertEqual(again.find("St. Clair Saints", "Valorant")["players"][0]["ign"], "Ace")
            self.assertEqual(len(again.list()), 5)
            back = Teams(tmp).find("St. Clair Saints", "Rocket League")
            self.assertEqual((back["short"], back["players"][1]["ign"]), ("", "Pzy"))
            self.assertIn("Player 5 headshot", again.csv_text().splitlines()[0])
            r = dict(roster_rows(rl, "left", ["", "", "Stats3"])[1:])
            self.assertEqual((r["Player 1"], r["Player 1 flag"], r["Player 2"], r["Player 3"], r["No headshots"]),
                             ("Jason", "flags/de.svg", "Pzy", "Stats3", ""))
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


def _riff(cid, body):
    import struct
    return cid + struct.pack(">I", len(body)) + body + (b"\0" if len(body) & 1 else b"")


def _fake_aep(path, comps):
    """An .aep shaped like After Effects writes them: RIFX "Egg!", items in a
    folder, each an "Item" list with idta (type 4 = composition) and Utf8."""
    import struct
    items = b"".join(_riff(b"LIST", b"Item" + _riff(b"idta", struct.pack(">H", kind) + b"\0" * 14)
                           + _riff(b"Utf8", name.encode()) + _riff(b"LIST", b"Layr" + _riff(b"Utf8", b"a layer")))
                     for kind, name in [(1, "Solids")] + [(4, c) for c in comps] + [(7, "footage.png")])
    body = b"Egg!" + _riff(b"head", b"\0" * 20) + _riff(b"LIST", b"Fold" + _riff(b"LIST", b"Item" + _riff(b"idta", b"\0\1" + b"\0" * 14) + _riff(b"Utf8", b"Root") + items))
    with open(path, "wb") as f:
        f.write(b"RIFX" + struct.pack(">I", len(body)) + body)


@unittest.skipUnless(media.ffmpeg_path(), "needs FFmpeg")
class AfterEffectsTests(unittest.TestCase):
    """.mov from After Effects, Lottie and .aep projects: added as files, and
    as graphics of their own (Composer's Import)."""

    def setUp(self):
        from gfxengine.assets import Assets
        self.tmp = tempfile.mkdtemp()
        self.ws = Workspace(os.path.join(self.tmp, "ws"), starter="")
        self.jobs = media.Jobs()
        self.assets = Assets(self.ws, self.jobs)

    def tearDown(self):
        self.ws.close()
        os.environ.pop("GFX_AERENDER", None)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def wait(self, jid):
        deadline = time.time() + 120
        while time.time() < deadline:
            j = next(j for j in self.jobs.list() if j["id"] == jid)
            if j["status"] != "running":
                self.assertEqual(j["status"], "done", j["error"])
                return j["result"]
            time.sleep(0.1)
        self.fail("job didn't finish")

    def prores(self, path, alpha=True, secs=1):
        import subprocess
        src = "color=c=red@0.5:s=600x150:d=%s,format=yuva444p" % secs if alpha else "testsrc=s=1920x1080:d=%s" % secs
        args = [media.ffmpeg_path(), "-y", "-loglevel", "error", "-f", "lavfi", "-i", src]
        args += ["-c:v", "prores_ks", "-profile:v", "4444", "-pix_fmt", "yuva444p10le"] if alpha else ["-c:v", "prores_ks", "-profile:v", "3"]
        subprocess.run(args + [path], check=True)

    def test_mov_with_alpha_imports_as_a_graphic(self):
        src = os.path.join(self.tmp, "up.mov")
        self.prores(src)
        r = self.assets.add("Lower Third.mov", src, graphic=True)
        self.assertIsNotNone(r["job"])
        done = self.wait(r["job"])
        self.assertEqual(done["assets"], ["assets/Lower Third.webm"])
        info = media.probe(self.ws.asset_path(done["assets"][0]))
        self.assertTrue(info["alpha"] and media.playable(self.ws.asset_path(done["assets"][0]), info), info)
        layer = done["comps"][0]["layers"][0]
        self.assertEqual((layer["type"], layer["src"], layer["loop"]), ("video", "assets/Lower Third.webm", False))
        self.assertEqual((layer["x"], layer["y"], layer["w"], layer["h"]), (660, 465, 600, 150))
        self.assertEqual(done["comps"][0]["kind"], "overlay")
        self.assertIn(done["comps"][0]["id"], [c["id"] for c in self.ws.data["compositions"]])

    def test_mov_without_alpha_and_plain_add(self):
        src = os.path.join(self.tmp, "up.mov")
        self.prores(src, alpha=False)
        r = self.assets.add("Background.mov", src)
        done = self.wait(r["job"])
        self.assertEqual((done["assets"], done["comps"]), (["assets/Background.mp4"], []))
        self.assertEqual(self.ws.data["compositions"], [])

    def test_lottie_json_and_dotlottie(self):
        anim = {"v": "5.7.4", "fr": 30, "ip": 0, "op": 60, "w": 800, "h": 200, "layers": [],
                "assets": [{"id": "image_0", "w": 10, "h": 10, "u": "/images/", "p": "img_0.png", "e": 0}]}
        src = os.path.join(self.tmp, "up.json")
        with open(src, "w") as f:
            json.dump(anim, f)
        r = self.assets.add("Bug.json", src, graphic=True)
        layer = r["comps"][0]["layers"][0]
        self.assertEqual((layer["type"], layer["src"], layer["w"], layer["h"], layer["y"]), ("lottie", "assets/Bug.json", 800, 200, 440))
        src = os.path.join(self.tmp, "up.lottie")
        with zipfile.ZipFile(src, "w") as z:
            z.writestr("manifest.json", json.dumps({"animations": [{"id": "intro"}]}))
            z.writestr("animations/intro.json", json.dumps(anim))
            z.writestr("images/img_0.png", b"png")
        r = self.assets.add("Intro.lottie", src)
        self.assertEqual(r["assets"], ["assets/Intro/intro.json"])
        with open(self.ws.asset_path("assets/Intro/intro.json")) as f:
            self.assertEqual(json.load(f)["assets"][0]["u"], "images/")
        self.assertTrue(os.path.isfile(self.ws.asset_path("assets/Intro/images/img_0.png")))
        self.assertFalse(os.path.exists(self.ws.asset_path("assets/Intro/manifest.json")))

    def test_after_effects_project(self):
        import stat
        import sys
        from gfxengine import aerender
        aep = os.path.join(self.tmp, "up.aep")
        _fake_aep(aep, ["Main Comp", "Lower Third"])
        self.assertEqual(aerender.comps(aep), ["Main Comp", "Lower Third"])
        # Without After Effects: says how to export instead.
        os.environ["GFX_AERENDER"] = os.path.join(self.tmp, "none")
        if not aerender.aerender_path():
            with self.assertRaisesRegex(ValueError, "Lottie"):
                self.assets.add("Intro.aep", aep)
            _fake_aep(aep, ["Main Comp", "Lower Third"])
        # A stand-in aerender: writes ProRes 4444 where -output says, and logs progress.
        fake = os.path.join(self.tmp, "aerender.py")
        log = os.path.join(self.tmp, "aerender.log")
        with open(fake, "w") as f:
            f.write(f"""#!{sys.executable}
import subprocess, sys
a = sys.argv[1:]
open({log!r}, "a").write(repr(a) + "\\n")
out = a[a.index("-output") + 1]
print("PROGRESS:  Duration: 0:00:01:00")
print("PROGRESS:  Frame Rate: 30.00 (comp)")
print("PROGRESS:  0:00:00:15 (16): 0 Seconds")
subprocess.run([{media.ffmpeg_path()!r}, "-y", "-loglevel", "error", "-f", "lavfi", "-i", "color=c=blue@0.5:s=1920x1080:d=1,format=yuva444p",
                "-c:v", "prores_ks", "-profile:v", "4444", "-pix_fmt", "yuva444p10le", out], check=True)
""")
        os.chmod(fake, os.stat(fake).st_mode | stat.S_IEXEC)
        if sys.platform == "win32":
            # (Windows runs a script through a .cmd, as aerender.exe would be run)
            cmd = os.path.join(self.tmp, "aerender.cmd")
            with open(cmd, "w") as f:
                f.write(f'@"{sys.executable}" "{fake}" %*\n')
            fake = cmd
        os.environ["GFX_AERENDER"] = fake
        r = self.assets.add("Intro.aep", aep, graphic=True)
        self.assertEqual((r["job"], r["aep"]["comps"]), (None, ["Main Comp", "Lower Third"]))
        r = self.assets.render_aep(r["aep"]["file"], "Lower Third", graphic=True)
        done = self.wait(r["job"])
        self.assertEqual(done["assets"], ["assets/Lower Third.webm"])
        self.assertTrue(media.probe(self.ws.asset_path(done["assets"][0]))["alpha"])
        layer = done["comps"][0]["layers"][0]
        self.assertEqual((layer["type"], layer["w"], layer["h"], layer["loop"]), ("video", 1920, 1080, False))
        with open(log) as f:
            args = f.read()
        self.assertIn("'-comp', 'Lower Third'", args)
        self.assertIn("High Quality with Alpha", args)
        # One composition: rendered straight away.
        _fake_aep(aep, ["Only"])
        r = self.assets.add("One.aep", aep)
        self.assertEqual(self.wait(r["job"])["assets"], ["assets/Only.webm"])


class ServerTests(unittest.TestCase):
    def test_engine(self):
        from gfxengine.app import Engine, start
        tmp = tempfile.mkdtemp()
        settings = Settings(os.path.join(tmp, "settings.json"))
        settings.update({"http_port": 8796})
        engine = Engine(settings, os.path.join(tmp, "workspaces"), starter=os.path.join(ROOT, "starter"),
                        library_dir=os.path.join(tmp, "library"), legacy_dir=os.path.join(tmp, "none"))
        engine.updater.check_in_background = lambda: None
        start(engine)
        base = "http://127.0.0.1:8796"

        def get(path):
            with urllib.request.urlopen(base + path, timeout=10) as r:
                return r.read()

        def post(path, body, headers=None):
            req = urllib.request.Request(base + path, json.dumps(body).encode() if not isinstance(body, bytes) else body,
                                         headers or {"Content-Type": "application/json"})
            return json.loads(urllib.request.urlopen(req, timeout=30).read())
        try:
            for path in ("/control", "/output", "/runtime.js", "/control.js", "/composer.js", "/pages.js",
                         "/control.css", "/vendor/lottie.min.js", "/fonts/Inter.ttf", "/assets-ui/icon.png", "/home.js",
                         "/assets-ui/logo.png", "/assets-ui/badge.png"):
                self.assertTrue(get(path), path)
            state = json.loads(get("/api/state"))
            self.assertGreaterEqual(len(state["project"]["compositions"]), 4)   # the starter graphics
            self.assertEqual(json.loads(get("/api/hello"))["app"], "scc-gfx-engine")
            # SCC Broadcast Engine's Settings > Performance: the output pages' frame reports.
            self.assertIn("perfMeter", get("/output").decode())
            post("/api/perf/frame", {"page": "/output", "fps": 30, "long_frames": 1, "worst_ms": 61},
                 {"Content-Type": "text/plain"})
            perf = json.loads(get("/api/perf"))
            self.assertEqual(perf["pid"], os.getpid())
            self.assertTrue(any(f["page"] == "/output" and f["fps"] == 30 for f in perf["frames"]))
            self.assertTrue(json.loads(get("/api/perf/watch"))["watch"])   # (asked for just now)
            # A new graphic with a text field, cued and taken.
            comp = blank_comp("Test")
            layer = blank_layer("text", field="Name", text="{{Match!Left}}")
            comp["layers"].append(layer)
            cid = post("/api/comp/new", {"comp": comp})["comp"]["id"]
            post("/api/cue", {"id": cid})
            post("/api/values", {"id": cid, "values": {"Name": "Owen"}})
            post("/api/take", {"transition": "cut"})
            live = json.loads(get("/api/state"))["live"]
            self.assertIn(cid, live["program"]["on"])
            self.assertIn("now", json.loads(get("/api/state"))["data"])
            # Animations after a stinger TAKE: delayed by the take bar's setting (saved in the project).
            post("/api/project", {"stinger_anim_delay": "1200"})
            project = json.loads(get("/api/state"))["project"]
            self.assertEqual((project["stinger_anim_delay"], project["name"]), (1200, state["project"]["name"]))
            with self.assertRaises(urllib.error.HTTPError):
                post("/api/project", {"stinger_anim_delay": "soon"})
            # The stream: everything first, then only what changed (a cue: not the project).
            with urllib.request.urlopen(base + "/api/stream", timeout=10) as r:
                def message():
                    while True:
                        line = r.readline().decode()
                        if line.startswith("data: "):
                            return json.loads(line[6:])
                first = message()
                self.assertTrue({"project", "live", "data"} <= set(first))
                post("/api/cue", {"id": cid, "on": False})
                after = message()
                self.assertIn("live", after)
                self.assertNotIn("project", after)
            self.assertEqual(live["program"]["values"][cid]["Name"], "Owen")
            # Bitfocus Companion: Preview, Program, Take and the quick functions.
            comp_state = json.loads(get("/api/companion"))
            mine = next(g for g in comp_state["graphics"] if g["id"] == cid)
            self.assertEqual((mine["name"], mine["program"]), ("Test", True))
            r = post("/api/companion", {"action": "program", "id": "test", "mode": "toggle"})   # (by name)
            self.assertFalse(next(g for g in r["graphics"] if g["id"] == cid)["program"])
            r = post("/api/companion", {"action": "preview", "id": cid, "mode": "on"})
            self.assertEqual((r["variables"]["preview"], r["states"]["preview_any"]), ("Test", True))
            r = post("/api/companion", {"action": "take", "transition": "cut"})
            self.assertIn("Test", r["variables"]["program"])
            for quick in ("score_left_up", "score_left_up", "score_right_up", "score_left_down", "clock_brb", "caster_3"):
                r = post("/api/companion", {"action": "run", "id": quick})
            self.assertEqual((r["variables"]["left_score"], r["variables"]["right_score"]), ("1", "1"))
            self.assertTrue(r["states"]["clock_brb"] and r["states"]["caster_3"])
            r = post("/api/companion", {"action": "clear", "bus": "both"})
            self.assertFalse(r["states"]["program_any"] or r["states"]["preview_any"])
            post("/api/companion", {"action": "run", "id": "score_reset"})
            # (SCC Broadcast Engine's module: swap sides, best of, scores, workspaces, tournaments)
            g0 = r["variables"]["left_name"], r["variables"]["right_name"]
            r = post("/api/companion", {"action": "run", "id": "swap_sides"})
            self.assertEqual((r["variables"]["right_name"], r["variables"]["left_name"]), g0)
            post("/api/companion", {"action": "run", "id": "swap_sides"})
            r = post("/api/companion", {"action": "run", "id": "best_of_5"})
            self.assertTrue(r["states"]["best_of_5"] and not r["states"]["best_of_3"])
            r = post("/api/companion", {"action": "score", "side": "left", "value": 2})
            self.assertEqual((r["variables"]["series"], r["variables"]["game_number"]), ("2-0", "3"))
            r = post("/api/companion", {"action": "best_of", "value": 3})
            post("/api/companion", {"action": "run", "id": "score_reset"})
            self.assertTrue(r["workspaces"] and r["workspace"])
            r = post("/api/companion", {"action": "workspace", "id": r["workspaces"][0]["name"]})   # (by name: already open)
            with self.assertRaises(urllib.error.HTTPError):
                post("/api/companion", {"action": "team", "side": "left", "team": "No such team"})
            with self.assertRaises(urllib.error.HTTPError):
                post("/api/companion", {"action": "preview", "id": "no such graphic"})
            post("/api/cue", {"id": cid})
            post("/api/take", {"transition": "cut"})
            # Files: a picture, and a CSV (which becomes a data source).
            buf = io.BytesIO()
            Image.new("RGB", (40, 20), "red").save(buf, "PNG")
            r = post("/api/upload", buf.getvalue(), {"X-Filename": "logo%20one.png"})
            self.assertEqual(r["assets"], ["assets/logo one.png"])
            self.assertEqual(get("/assets/logo%20one.png"), buf.getvalue())
            r = post("/api/upload", b"Team,Score\nSCC,5\n", {"X-Filename": "scores.csv"})
            self.assertEqual(r["sources"][0]["path"], "assets/scores.csv")
            deadline = time.time() + 10
            while time.time() < deadline and json.loads(get("/api/state"))["data"]["tables"].get("scores") != [["Team", "Score"], ["SCC", "5"]]:
                time.sleep(0.2)
            self.assertEqual(json.loads(get("/api/state"))["data"]["tables"]["scores"], [["Team", "Score"], ["SCC", "5"]])
            # Refused files say what to do instead.
            with self.assertRaises(urllib.error.HTTPError) as err:
                post("/api/upload", b"x", {"X-Filename": "intro.aep"})
            self.assertIn("Lottie", json.loads(err.exception.read())["error"])
            # Video in parts (the outputs seek in it).
            stinger = next(t for t in state["project"]["transitions"] if t["type"] == "stinger")
            req = urllib.request.Request(base + "/" + stinger["src"], headers={"Range": "bytes=0-99"})
            with urllib.request.urlopen(req, timeout=10) as r:
                self.assertEqual(r.status, 206)
                self.assertEqual(len(r.read()), 100)
            # HTML export: the page, the player and the graphic's files.
            first = state["project"]["compositions"][0]
            z = zipfile.ZipFile(io.BytesIO(get("/api/export?comps=" + first["id"])))
            names = set(z.namelist())
            self.assertTrue({"index.html", "gfx-data.js", "runtime.js", "vendor/lottie.min.js"} <= names)
            srcs = {l["src"] for l in first["layers"] if l.get("src") and "{{" not in l["src"]}
            self.assertTrue(srcs and srcs <= names, srcs - names)
            if any(l.get("src") == "{{Global!BG loop}}" for l in first["layers"]):
                self.assertIn("loops/scc-bg-loop.webm", names)     # (from the data)
            self.assertIn('src="gfx-data.js"', z.read("index.html").decode())
            # Transitions are checked.
            with self.assertRaises(urllib.error.HTTPError):
                post("/api/transitions", {"transitions": [{"type": "spin"}]})
            # Fonts go in the library every workspace shares, and are known by their other names.
            with open(os.path.join(ROOT, "web", "fonts", "Inter.ttf"), "rb") as f:
                font = f.read()
            r = post("/api/upload", font, {"X-Filename": "MyFont.ttf"})
            self.assertEqual(r["assets"], ["library/fonts/MyFont.ttf"])
            self.assertEqual(get("/library/fonts/MyFont.ttf"), font)
            fonts = json.loads(get("/api/state"))["fonts"]
            mine = next(f for f in fonts if f["path"] == "library/fonts/MyFont.ttf")
            self.assertIn("MyFont", mine["aliases"])
            # Global configuration: set, a logo, and what HUDs read.
            g = post("/api/global", {"global": {"left": {"name": "St. Clair Saints", "short": "SCC"}, "best_of": 5}})["global"]
            self.assertEqual((g["left"]["short"], g["best_of"]), ("SCC", 5))
            g = post("/api/global/logo?side=right&name=gmu.png", buf.getvalue(), {"X-Filename": "gmu.png"})["global"]
            self.assertTrue(g["right"]["logo"].startswith("assets/logos/"))
            hud_view = json.loads(get("/api/global"))["global"]
            self.assertEqual(hud_view["right"]["logo_url"], base + "/" + g["right"]["logo"])
            tables = json.loads(get("/api/state"))["data"]["tables"]
            self.assertIn(["Left short", "SCC"], tables["Global"])
            # The tournament logo, sponsors and background loop.
            g = post("/api/global/logo?side=tournament&name=t.png", buf.getvalue(), {"X-Filename": "t.png"})["global"]
            self.assertTrue(g["tournament_logo"].startswith("assets/logos/"))
            g = post("/api/global/logo?side=sponsor&name=s.png", buf.getvalue(), {"X-Filename": "s.png"})["global"]
            self.assertEqual(g["sponsors"][-1]["logo"].split("/")[-1][-4:], ".png")
            with self.assertRaises(urllib.error.HTTPError):
                post("/api/global/logo?side=bgloop&name=x.png", buf.getvalue(), {"X-Filename": "x.png"})
            g = post("/api/global", {"global": {"bgloop": {"color": "#ff0000"}}})["global"]
            self.assertEqual((g["bgloop"]["color"], g["bgloop"]["on"]), ("#ff0000", True))
            tables = json.loads(get("/api/state"))["data"]["tables"]
            self.assertIn(["BG loop colour", "#ff0000"], tables["Global"])
            self.assertEqual(tables["Sponsors"][-1][0], g["sponsors"][-1]["logo"])
            # The ticker, the team list and the tournament.
            post("/api/global", {"global": {"ticker": ["Welcome", " ", "Follow us"]}})
            self.assertIn(["Ticker", "Welcome  |  Follow us  |  "], json.loads(get("/api/state"))["data"]["tables"]["Global"])
            r = post("/api/teams/import", b"Name,Short name\nHumber Hawks,HUM\nDurham Lords,DUR\n", {"X-Filename": "teams.csv"})
            self.assertEqual(r["added"], 2)
            r = post("/api/teams/logo?team=Humber%20Hawks&name=h.png", buf.getvalue(), {"X-Filename": "h.png"})
            self.assertEqual(get("/" + urllib.parse.quote(r["logo"])), buf.getvalue())
            self.assertIn("Humber Hawks,HUM", get("/library/teams.csv").decode())
            post("/api/global", {"global": {"tournament": {"top": {"size": 8, "teams": ["Humber Hawks", "Durham Lords"],
                                                                   "scores": {"R1 M1": ["3", "1"]}}}}})
            s2 = json.loads(get("/api/state"))
            tn = dict(s2["data"]["tables"]["Tournament"][1:])
            self.assertEqual((tn["Top R2 M1 team 1"], tn["Top R2 M1 team 1 short"], tn["Top R2 M1 team 1 logo"]), ("Humber Hawks", "HUM", r["logo"]))
            self.assertEqual(len(s2["teams"]), 2)
            post("/api/teams", {"teams": s2["teams"][:1]})
            self.assertEqual([t["name"] for t in json.loads(get("/api/state"))["teams"]], ["Humber Hawks"])
            # The clock: a countdown for Starting Soon.
            post("/api/global", {"global": {"clock": {"mode": "soon", "until": "19:30"}}})
            gl = dict(json.loads(get("/api/state"))["data"]["tables"]["Global"][1:])
            self.assertEqual((gl["Clock mode"], gl["Clock until"], gl["Clock label"], gl["Clock zone"]), ("soon", "19:30", "STARTING SOON", "EST"))
            post("/api/global", {"global": {"clock": {"mode": "nope", "until": "later"}}})
            self.assertEqual(json.loads(get("/api/state"))["global"]["clock"]["mode"], "time")
            # The upcoming schedule.
            post("/api/global", {"global": {"schedule": {"count": 1, "matches": [
                {"tournament": "NACE", "game": "VALORANT", "team1": "Humber Hawks", "team2": "SCC", "date": "2026-10-20", "time": "19:30"},
                {"tournament": "CRL"}]}}})
            sc = dict(json.loads(get("/api/state"))["data"]["tables"]["Schedule"][1:])
            self.assertEqual((sc["Count"], sc["Match 1 when"], sc["Match 1 team 1 logo"], sc["Match 1 show"], sc["Match 2 show"]),
                             ("1", "TUE 10/20  |  7:30 PM", r["logo"], "1", ""))
            # A game HUD's data: its own table, and the series score into Global
            # (a score it changes: the one it connects with stays out).
            post("/api/ingest", {"source": "League HUD", "game": "lol", "fields": {"Blue kills": 7, "Game time": "12:34"},
                                 "series": {"left": {"score": 3}, "right": {"score": 3}, "best_of": 7}})
            self.assertEqual(json.loads(get("/api/state"))["global"]["left"]["score"], 0)
            # Nor the best of it connects with (Global's stays until the HUD's moves).
            bo_before = json.loads(get("/api/state"))["global"]["best_of"]
            self.assertNotEqual(bo_before, 7)
            post("/api/ingest", {"source": "League HUD", "game": "lol", "fields": {"Blue kills": 7, "Game time": "12:34"},
                                 "series": {"left": {"score": 2}, "right": {"score": 1}, "best_of": 7}})
            state2 = json.loads(get("/api/state"))
            self.assertIn(["Blue kills", "7"], state2["data"]["tables"]["League HUD"])
            self.assertEqual((state2["global"]["left"]["score"], state2["global"]["right"]["score"]), (2, 1))
            self.assertEqual(state2["global"]["best_of"], bo_before)
            self.assertIn(["Game", "4"], state2["data"]["tables"]["Global"])
            self.assertIn("League HUD", state2["data"]["feeds"])
            # Never its teams: Global's stay (a HUD's old match's teams kept replacing them).
            before = {s: dict(state2["global"][s]) for s in ("left", "right")}
            for _ in range(2):
                post("/api/ingest", {"source": "League HUD", "game": "lol", "fields": {"Blue kills": 7},
                                     "series": {"left": {"name": "Bearrett + 2019 Kawhi", "short": "BK", "score": 2, "color": "#00ff00"},
                                                "right": {"name": "Vixed + DnD", "short": "VD", "score": 1}}})
            after = json.loads(get("/api/state"))["global"]
            for s in ("left", "right"):
                self.assertEqual({k: after[s][k] for k in ("name", "short", "color")}, {k: before[s][k] for k in ("name", "short", "color")})
            post("/api/ingest", {"source": "League HUD", "game": "lol", "fields": {"P1 NAME": "Faker", "P1 KDA": "5/0/2"}})
            stats = dict(json.loads(get("/api/state"))["data"]["tables"]["Stats"][1:])
            self.assertEqual((stats["Status"], stats["MVP"], stats["MVP team"]), ("LIVE", "Faker", "St. Clair Saints"))
            post("/api/stats/clear", {})
            self.assertEqual(dict(json.loads(get("/api/state"))["data"]["tables"]["Stats"][1:])["Status"], "")
            # Workspaces: a new empty one with a picture, opened; the SCC pack added to it; back again.
            first_id = state2["workspace"]["id"]
            wid = post("/api/workspaces/create", {"name": "NACE Spring", "template": "empty", "open": False})["id"]
            post(f"/api/workspaces/picture?id={wid}&name=cover.png", buf.getvalue(), {"X-Filename": "cover.png"})
            listed = {w["id"]: w for w in json.loads(get("/api/workspaces"))["workspaces"]}
            self.assertTrue(listed[wid]["picture"])
            self.assertEqual(get(f"/api/workspace-picture/{wid}"), buf.getvalue())
            post("/api/workspaces/open", {"id": wid})
            s3 = json.loads(get("/api/state"))
            self.assertEqual((s3["workspace"]["id"], len(s3["project"]["compositions"])), (wid, 0))
            self.assertEqual(s3["global"]["left"]["name"], "")          # its own global configuration
            self.assertTrue(any(f["path"] == "library/fonts/MyFont.ttf" for f in s3["fonts"]))   # the same fonts
            pack = json.loads(get("/api/pack"))["graphics"]
            added = post("/api/pack/import", {})["added"]
            self.assertEqual(len(added), len(pack))
            s3 = json.loads(get("/api/state"))
            comp0 = s3["project"]["compositions"][0]
            src = next(l["src"] for l in comp0["layers"] if l.get("src"))
            self.assertTrue(get("/" + urllib.parse.quote(src)))
            with self.assertRaises(urllib.error.HTTPError):
                post("/api/workspaces/delete", {"id": wid})                # (it's open)
            post("/api/workspaces/open", {"id": first_id})
            post("/api/workspaces/delete", {"id": wid})
            self.assertNotIn(wid, [w["id"] for w in json.loads(get("/api/workspaces"))["workspaces"]])
            self.assertEqual(settings.get()["workspace"], first_id)
            # The stream sends the whole state.
            stream = urllib.request.urlopen(base + "/api/stream", timeout=5)
            line = b""
            while not line.startswith(b"data:"):
                line = stream.readline()
            self.assertIn("live", json.loads(line[5:]))
            stream.close()
        finally:
            engine.stop()
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()


class HudBoardTests(unittest.TestCase):
    def test_hud_board_gets_the_backdrop_and_loop(self):
        from gfxengine.app import Engine
        tmp = tempfile.mkdtemp()
        try:
            engine = Engine(Settings(os.path.join(tmp, "settings.json")), os.path.join(tmp, "workspaces"),
                            starter=os.path.join(ROOT, "starter"), library_dir=os.path.join(tmp, "library"),
                            legacy_dir=os.path.join(tmp, "none"))
            if not engine.ws:
                engine.create_workspace("Test")
            hud = lambda bd: {"port": 8778, "graphics": [
                {"id": "agent-select", "name": "Agent select", "path": "/agent-select", "kind": "board"},
                {"id": "map-bans-bo3", "name": "Map bans Bo3", "path": "/map-bans?bo=3", "kind": "board", "backdrop": bd}]}
            engine.ingest({"source": "VALORANT HUD", "game": "valorant", "hud": hud(False)}, "127.0.0.1")
            comps = {c.get("hud"): c for c in engine.ws.data["compositions"] if c.get("hud")}
            self.assertEqual([l["type"] for l in comps["VALORANT HUD/map-bans-bo3"]["layers"]], ["web"])
            # A HUD that asks for the backdrop later: added to the graphic it made before.
            engine.ingest({"source": "VALORANT HUD", "game": "valorant", "hud": hud(True)}, "127.0.0.1")
            comps = {c.get("hud"): c for c in engine.ws.data["compositions"] if c.get("hud")}
            names = [l["name"] for l in comps["VALORANT HUD/map-bans-bo3"]["layers"]]
            self.assertEqual(names, ["Layer 1", "Background loop", "Map bans Bo3"])
            self.assertEqual(comps["VALORANT HUD/map-bans-bo3"]["layers"][1]["src"], "{{Global!BG loop}}")
            self.assertEqual([l["type"] for l in comps["VALORANT HUD/agent-select"]["layers"]], ["web"])
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class HudLookTests(unittest.TestCase):
    def test_add_a_graphic_to_the_rocket_league_hud(self):
        import io
        import zipfile
        from gfxengine.app import Engine
        tmp = tempfile.mkdtemp()
        try:
            engine = Engine(Settings(os.path.join(tmp, "settings.json")), os.path.join(tmp, "workspaces"),
                            starter=os.path.join(ROOT, "starter"), library_dir=os.path.join(tmp, "library"),
                            legacy_dir=os.path.join(tmp, "none"))
            if not engine.ws:
                engine.create_workspace("Test")
            comp = engine.ws.add_comp({"id": "crl", "name": "RL HUD", "layers": [
                {"id": "l1", "type": "text", "text": "{{Rocket League HUD!target}}", "x": 0, "y": 0, "w": 10, "h": 10},
                {"id": "l2", "type": "rect", "fill": "#fff", "meter": {"value": "{{Rocket League HUD!target_boost}}"},
                 "when": [{"value": "{{Rocket League HUD!target}}", "op": "has"}], "x": 0, "y": 0, "w": 10, "h": 10}]})
            self.assertIsNone(engine.hud_look("rl"))
            with self.assertRaises(ValueError):
                engine.add_to_hud(comp["id"], "lol")
            engine.ingest({"source": "Rocket League HUD", "game": "rl", "fields": {"target": "ATOMIC", "look_rev": ""}}, "127.0.0.1")
            meta = engine.add_to_hud(comp["id"], "rl")
            self.assertEqual((meta["name"], meta["rev"]), ("RL HUD", 1))
            self.assertEqual(engine.add_to_hud(comp["id"], "rl")["rev"], 2)
            z = zipfile.ZipFile(io.BytesIO(engine.hud_look_file("rl")))
            self.assertTrue({"index.html", "gfx-data.js", "runtime.js"} <= set(z.namelist()))
            data = z.read("gfx-data.js").decode()
            self.assertIn("Rocket League HUD", data)     # (the HUD's table, as it was)
            self.assertNotIn('"Teams"', data)            # (not the data the graphic doesn't read)
            huds = engine.hud_looks()
            self.assertEqual((huds[0]["game"], huds[0]["connected"], huds[0]["look"]["rev"]), ("rl", True, 2))
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class ShareTests(unittest.TestCase):
    """A graphic exported as a .sccgfx file and imported into another engine."""

    def _engine(self, tmp):
        from gfxengine.app import Engine
        engine = Engine(Settings(os.path.join(tmp, "settings.json")), os.path.join(tmp, "workspaces"),
                        starter=None, library_dir=os.path.join(tmp, "library"), legacy_dir=os.path.join(tmp, "none"))
        if not engine.ws:
            engine.create_workspace("Test")
        return engine

    def _add(self, engine, name, blob):
        return engine.upload(name, io.BytesIO(blob), len(blob))

    def test_export_and_import_a_graphic_with_its_files(self):
        from gfxengine import share
        a_dir, b_dir = tempfile.mkdtemp(), tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, a_dir, True)
        self.addCleanup(shutil.rmtree, b_dir, True)
        a, b = self._engine(a_dir), self._engine(b_dir)
        png = io.BytesIO()
        Image.new("RGBA", (4, 4), (255, 0, 0, 255)).save(png, "PNG")
        logo = self._add(a, "logo.png", png.getvalue())["assets"][0]
        with open(os.path.join(ROOT, "web", "fonts", "Anton-Regular.ttf"), "rb") as f:
            font = self._add(a, "Anton-Regular.ttf", f.read())["assets"][0]
        self._add(a, "Match.csv", b"Field,Value\nCaster,Owen\n")
        lottie = os.path.join(a.ws.assets_dir, "spin", "spin.json")
        os.makedirs(os.path.join(a.ws.assets_dir, "spin", "images"))
        with open(lottie, "w") as f:
            json.dump({"v": "5.7", "fr": 30, "ip": 0, "op": 30, "w": 10, "h": 10, "layers": [],
                       "assets": [{"id": "i", "u": "images/", "p": "dot.png"}]}, f)
        with open(os.path.join(a.ws.assets_dir, "spin", "images", "dot.png"), "wb") as f:
            f.write(png.getvalue())
        ps = next(x for x in a.assets.fonts() if x["path"] == font)["postscript"]
        comp = a.ws.add_comp({"name": "Caster card", "layers": [
            {"id": "l1", "type": "image", "src": logo, "x": 0, "y": 0, "w": 4, "h": 4},
            {"id": "l2", "type": "text", "text": "{{Match!Caster}}", "font": ps, "x": 0, "y": 0, "w": 9, "h": 9},
            {"id": "l3", "type": "lottie", "src": "assets/spin/spin.json", "x": 0, "y": 0, "w": 9, "h": 9}]})
        a.ws.add_comp({"name": "Other", "layers": []})
        blob = share.build(a.ws, a.assets, [comp["id"]])
        names = set(zipfile.ZipFile(io.BytesIO(blob)).namelist())
        self.assertTrue({"scc-gfx.json", "files/" + logo, "files/" + font, "files/assets/Match.csv",
                         "files/assets/spin/spin.json", "files/assets/spin/images/dot.png"} <= names, names)

        # The other engine already has a different logo.png.
        other = io.BytesIO()
        Image.new("RGBA", (4, 4), (0, 0, 255, 255)).save(other, "PNG")
        self._add(b, "logo.png", other.getvalue())
        r = self._add(b, "Caster card.sccgfx", blob)
        self.assertEqual([c["name"] for c in r["comps"]], ["Caster card"])
        made = b.ws.comp(r["comps"][0]["id"])
        src = made["layers"][0]["src"]
        self.assertEqual(src, "assets/logo-2.png")       # (the one there kept, this one beside it)
        with open(b.assets.path_of(src), "rb") as f:
            self.assertEqual(f.read(), png.getvalue())
        self.assertEqual(made["layers"][2]["src"], "assets/spin/spin.json")
        self.assertTrue(os.path.isfile(os.path.join(b.ws.assets_dir, "spin", "images", "dot.png")))
        self.assertIn(ps, {x["postscript"] for x in b.assets.fonts()})
        self.assertEqual([s["name"] for s in b.ws.get()["sources"]], ["Match"])
        self.assertTrue(os.path.isfile(b.assets.path_of(b.ws.get()["sources"][0]["path"])))

        # Again: a second copy of the graphic, no new files, no second source.
        r = self._add(b, "Caster card.sccgfx", blob)
        self.assertEqual(r["comps"][0]["name"], "Caster card 2")
        self.assertEqual(r["assets"], [])
        self.assertEqual(len(b.ws.get()["sources"]), 1)

        # Everything at once, and an Export HTML zip.
        r = self._add(b, "all.sccgfx", share.build(a.ws, a.assets, []))
        self.assertEqual(len(r["comps"]), len(a.ws.get()["compositions"]))
        self.assertEqual([c["name"] for c in r["comps"]][-2:], ["Caster card 3", "Other"])
        from gfxengine import export
        r = self._add(b, "page.zip", export.build(a.ws, a.assets, [comp["id"]]))
        self.assertEqual(b.ws.comp(r["comps"][0]["id"])["layers"][0]["src"], "assets/logo-2.png")
        with self.assertRaises(ValueError):
            self._add(b, "broken.sccgfx", b"not a zip")

    def test_layers_pasted_from_another_workspace_bring_their_files(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        e = self._engine(tmp)
        a_id = e.workspace_id
        png = io.BytesIO()
        Image.new("RGBA", (4, 4), (255, 0, 0, 255)).save(png, "PNG")
        logo = self._add(e, "logo.png", png.getvalue())["assets"][0]
        os.makedirs(os.path.join(e.ws.assets_dir, "spin"))
        with open(os.path.join(e.ws.assets_dir, "spin", "spin.json"), "w") as f:
            json.dump({"v": "5.7", "layers": []}, f)
        layers = [{"id": "l1", "type": "image", "src": logo, "x": 5, "y": 6, "w": 4, "h": 4},
                  {"id": "l2", "type": "lottie", "src": "assets/spin/spin.json", "x": 0, "y": 0, "w": 9, "h": 9},
                  {"id": "l3", "type": "text", "text": "{{Global!Left name}}", "x": 0, "y": 0, "w": 9, "h": 9}]
        # (the same workspace: nothing to do)
        self.assertEqual(e.paste_layers(a_id, layers), {"layers": layers, "assets": []})
        e.create_workspace("Other")
        self.assertNotEqual(e.workspace_id, a_id)
        other = io.BytesIO()
        Image.new("RGBA", (4, 4), (0, 0, 255, 255)).save(other, "PNG")
        self._add(e, "logo.png", other.getvalue())
        r = e.paste_layers(a_id, layers)
        self.assertEqual(r["layers"][0]["src"], "assets/logo-2.png")
        with open(e.assets.path_of("assets/logo-2.png"), "rb") as f:
            self.assertEqual(f.read(), png.getvalue())
        self.assertEqual(r["layers"][1]["src"], "assets/spin/spin.json")
        self.assertTrue(os.path.isfile(os.path.join(e.ws.assets_dir, "spin", "spin.json")))
        self.assertEqual(r["layers"][2], layers[2])
        self.assertEqual(r["layers"][0]["x"], 5)
        # Again: the files are here now.
        self.assertEqual(e.paste_layers(a_id, layers)["assets"], [])


class EnginePairingTests(unittest.TestCase):
    """Two GFX Engines on one network: a HUD only talks to the engine it
    connected to, and an engine keeps one copy of each HUD."""

    def _engine(self, port):
        from gfxengine.app import Engine, start
        tmp = tempfile.mkdtemp()
        settings = Settings(os.path.join(tmp, "settings.json"))
        settings.update({"http_port": port})
        engine = Engine(settings, os.path.join(tmp, "workspaces"), starter=os.path.join(ROOT, "starter"),
                        library_dir=os.path.join(tmp, "library"), legacy_dir=os.path.join(tmp, "none"))
        engine.updater.check_in_background = lambda: None
        start(engine)
        self.addCleanup(engine.server.stop)
        return engine, f"http://127.0.0.1:{port}"

    def _hud(self, store, link):
        hud = link.EngineLink("League HUD", "lol", lambda: {"fields": {"Blue kills": store["kills"]}},
                              lambda g, fetch: g["left"]["name"], load=lambda: store.get("saved"),
                              save=lambda d: store.update(saved=d))
        self.addCleanup(hud.stop)
        return hud

    def _wait(self, test, secs=8):
        end = time.time() + secs
        while time.time() < end:
            if test():
                return True
            time.sleep(0.1)
        return False

    def _link(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("enginelink", os.path.join(ROOT, "..", "..", "scc_shared", "enginelink.py"))
        link = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(link)
        return link

    def test_huds_follow_global_teams(self):
        """A connected HUD takes the engine's Global teams in by itself, never
        sends its own back, and swaps with the engine."""
        link = self._link()
        link.EngineLink.RECHECK = 0.5
        e, url = self._engine(8799)
        e.set_global({"left": {"name": "St. Clair Saints", "short": "SCC", "score": 0},
                      "right": {"name": "Winthrop University", "short": "WU", "score": 0}})
        cfg = {"left": {"name": "Bearrett + 2019 Kawhi", "short": "BK", "wins": 1},
               "right": {"name": "Vixed + DnD", "short": "VD", "wins": 0}}
        swaps = []

        def snapshot():
            return {"fields": {"Left": cfg["left"]["name"]},
                    "series": {s: {"name": cfg[s]["name"], "short": cfg[s]["short"], "score": cfg[s]["wins"], "color": "#00ff00"}
                               for s in ("left", "right")}}

        def apply_global(g, fetch):
            for s in ("left", "right"):
                cfg[s].update(name=g[s]["name"], short=g[s]["short"], wins=g[s]["score"])
            return "teams"

        def swap():
            swaps.append(1)
            cfg["left"], cfg["right"] = cfg["right"], cfg["left"]

        store = {}
        hud = link.EngineLink("VALORANT HUD", "valorant", snapshot, apply_global, load=lambda: store.get("saved"),
                              save=lambda d: store.update(saved=d), swap=swap)
        self.addCleanup(hud.stop)
        hud.connect(url)
        names = lambda: (cfg["left"]["name"], cfg["right"]["name"])
        self.assertTrue(self._wait(lambda: names() == ("St. Clair Saints", "Winthrop University")), names())
        g = e.global_config()
        self.assertEqual((g["left"]["name"], g["left"]["short"], g["right"]["name"]), ("St. Clair Saints", "SCC", "Winthrop University"))
        self.assertEqual((g["left"]["score"], cfg["left"]["wins"]), (0, 0))   # (its old score didn't go to Global: Global's came here)
        # A map won in the HUD: its score goes to Global.
        cfg["left"]["wins"] = 1
        self.assertTrue(self._wait(lambda: e.global_config()["left"]["score"] == 1))
        # The score changed in Global: followed.
        e.set_global({"right": {"score": 1}})
        self.assertTrue(self._wait(lambda: cfg["right"]["wins"] == 1))
        # (the HUD has sent that score back before Global changes again: on a
        # slow PC a change in between looked like a map won in the HUD)
        sent = lambda: ((e.feeds.get("VALORANT HUD") or {}).get("series") or {}).get("right", {}).get("score")
        self.assertTrue(self._wait(lambda: sent() == 1), sent())
        e.set_global({"right": {"score": 0}})
        self.assertTrue(self._wait(lambda: cfg["right"]["wins"] == 0))
        # The HUD's old teams come back: Global's are taken in again.
        cfg["left"].update(name="Bearrett + 2019 Kawhi", short="BK")
        self.assertTrue(self._wait(lambda: cfg["left"]["name"] == "St. Clair Saints"))
        self.assertEqual(e.global_config()["left"]["name"], "St. Clair Saints")
        # Changed in Global: followed.
        e.set_global({"right": {"name": "Humber Hawks", "short": "HUM"}})
        self.assertTrue(self._wait(lambda: cfg["right"]["name"] == "Humber Hawks"))
        # Swapped in Global: the HUD swaps its sides (wins too) once.
        g = e.global_config()
        e.set_global({"left": g["right"], "right": g["left"]})
        self.assertTrue(self._wait(lambda: names() == ("Humber Hawks", "St. Clair Saints")), names())
        time.sleep(1.5)
        self.assertEqual((len(swaps), cfg["right"]["wins"], cfg["left"]["wins"]), (1, 1, 0))
        self.assertEqual(e.global_config()["right"]["score"], 1)
        # The HUD's own Swap sides: swaps Global too, and isn't swapped back.
        swap()
        self.assertTrue(hud.swap_global())
        time.sleep(1.5)
        g = e.global_config()
        self.assertEqual((g["left"]["name"], g["right"]["name"], g["left"]["score"]), ("St. Clair Saints", "Humber Hawks", 1))
        self.assertEqual((names(), len(swaps)), (("St. Clair Saints", "Humber Hawks"), 2))

    def test_a_swap_survives_an_answer_in_flight(self):
        """The HUD's Swap sides while the engine is slow to answer: an answer
        sent before the swap and back after it must not swap the HUD again;
        and a refused swap isn't said to be done."""
        link = self._link()
        cfg = {"left": {"name": "A", "won": "A"}, "right": {"name": "B", "won": "B"}}
        g = {"left": {"name": "A", "short": "AA"}, "right": {"name": "B", "short": "BB"}}
        refuse = []

        def post(url, body, timeout=3, key=""):
            if url.endswith("/api/ingest"):
                time.sleep(0.03)   # (sent before the swap, answered after it)
                return {"ok": True, "id": "E1", "protocol": link.PROTOCOL, "global": json.loads(json.dumps(g))}
            if refuse:
                return {"error": "This engine needs its pairing code", "code": "key_needed"}
            g.update(body["global"])
            time.sleep(0.2)
            return {"ok": True}

        def apply_global(new, fetch):
            for s in ("left", "right"):
                cfg[s]["name"] = new[s]["name"]
            return "teams"

        def swap():
            cfg["left"], cfg["right"] = cfg["right"], cfg["left"]

        class Hud:
            @link.holds_follow
            def swap_sides(self, engine=True):
                swap()
                return self.engine.swap_global()

        with mock.patch.object(link, "_post", post), \
                mock.patch.object(link, "_get", lambda u, t=5: json.dumps({"id": "E1", "global": g}).encode()), \
                mock.patch.object(link, "hello", lambda u, timeout=1.5: {"name": "Slow", "id": "E1"}):
            hud = Hud()
            hud.engine = link.EngineLink("Test HUD", "eafc", lambda: {"fields": {"t": time.time()}, "series": cfg}, apply_global,
                                         load=lambda: None, save=lambda d: None, swap=swap)
            hud.engine.every = 0.1
            self.addCleanup(hud.engine.stop)
            hud.engine.connect("http://127.0.0.1:1")
            self.assertTrue(self._wait(lambda: hud.engine.ok))
            time.sleep(0.3)
            stop = threading.Event()
            threading.Thread(target=lambda: [hud.engine.send_now() for _ in iter(lambda: stop.wait(0.007), True)], daemon=True).start()
            for i in range(6):
                want = "BA"[i % 2]
                self.assertTrue(hud.swap_sides())
                time.sleep(0.25)
                self.assertEqual((cfg["left"]["name"], cfg["left"]["won"], g["left"]["name"]), (want, want, want), f"swap {i}")
            refuse.append(1)
            self.assertFalse(hud.swap_sides())
            stop.set()

    def test_huds_get_the_rosters_headshots(self):
        """Global as a HUD takes it has each side's roster with its headshots
        (the VALORANT HUD's Ace graphic photo); a new headshot is followed, and
        the rosters go with the teams on a HUD's Swap sides (not swapped back)."""
        link = self._link()
        link.EngineLink.RECHECK = 0.5
        e, url = self._engine(8796)
        e.teams.merge([{"name": "St. Clair Saints", "short": "SCC", "game": "VALORANT",
                        "players": [{"name": "Ana", "ign": "Ace#NA1", "photo": "library/teams/players/ana.png"}]},
                       {"name": "Humber Hawks", "short": "HUM", "game": "VALORANT",
                        "players": [{"name": "Bo", "ign": "Bo", "photo": ""}]}])
        e.set_global({"left": {"name": "St. Clair Saints", "short": "SCC"}, "right": {"name": "Humber Hawks", "short": "HUM"}})
        got, swaps = [], []
        cfg = {"left": {"name": "x"}, "right": {"name": "y"}}

        def apply_global(g, fetch):
            got.append(g)
            for s in ("left", "right"):
                cfg[s] = {"name": g[s]["name"], "players": g[s].get("players")}
            return "teams"

        def swap():
            swaps.append(1)
            cfg["left"], cfg["right"] = cfg["right"], cfg["left"]

        hud = link.EngineLink("VALORANT HUD", "valorant", lambda: {"fields": {}, "series": {}}, apply_global,
                              load=lambda: None, save=lambda d: None, swap=swap)
        self.addCleanup(hud.stop)
        hud.connect(url)
        self.assertTrue(self._wait(lambda: got and got[-1]["left"].get("players")))
        p = got[-1]["left"]["players"][0]
        self.assertEqual((p["ign"], p["photo"]), ("Ace#NA1", "library/teams/players/ana.png"))
        self.assertTrue(p["photo_url"].startswith("http://127.0.0.1:8796/library/teams/players/ana.png"))
        # A new headshot in the Teams tab: taken in.
        e.teams.merge([{"name": "Humber Hawks", "game": "VALORANT", "players": [{"name": "Bo", "ign": "Bo", "photo": "library/teams/players/bo.png"}]}])
        self.assertTrue(self._wait(lambda: got[-1]["right"]["players"][0]["photo"].endswith("bo.png")))
        # The HUD's own Swap sides: the rosters go with the teams, and it isn't swapped back.
        swap()
        self.assertTrue(hud.swap_global())
        time.sleep(1.5)
        self.assertEqual((cfg["left"]["name"], len(swaps)), ("Humber Hawks", 1))
        self.assertEqual(e.hud_global()["left"]["players"][0]["ign"], "Bo")

    def test_huds_stay_with_their_engine(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("enginelink", os.path.join(ROOT, "..", "..", "scc_shared", "enginelink.py"))
        link = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(link)
        e1, url1 = self._engine(8797)
        e2, url2 = self._engine(8798)
        self.assertNotEqual(e1.id, e2.id)
        self.assertEqual(Settings(e1.settings.path).get()["engine_id"], e1.id)   # (kept for next time)
        e1.set_global({"left": {"name": "Show One"}})
        e2.set_global({"left": {"name": "Show Two"}})

        a = self._hud({"kills": 3}, link)
        a.connect(url1)
        self.assertEqual(a.engine_id, e1.id)
        self.assertTrue(self._wait(lambda: a.ok and "League HUD" in e1.feeds))
        self.assertEqual(e1.feeds["League HUD"]["rows"][1], ["Blue kills", "3"])

        # A second League HUD sending to the same engine is turned away (no flip-flopping data).
        b = self._hud({"kills": 9}, link)
        b.connect(url1)
        self.assertTrue(self._wait(lambda: b.error and "already has a League HUD" in b.error), b.error)
        self.assertEqual(e1.feeds["League HUD"]["rows"][1], ["Blue kills", "3"])
        b.disconnect()

        # Its address now reaches the other engine: turned away there, and the HUD finds its own again.
        link.scan = lambda port=8782: [{"url": url1, "id": e1.id, "name": "One"}, {"url": url2, "id": e2.id, "name": "Two"}]
        a.url, a._looked_at = url2, time.time()   # (it looked just now: stays on the wrong address a moment)
        self.assertTrue(self._wait(lambda: not a.ok and "isn't" in a.error), a.error)
        self.assertNotIn("League HUD", e2.feeds)
        a._looked_at = 0
        self.assertTrue(self._wait(lambda: a.ok and a.url == url1))
        self.assertNotIn("League HUD", e2.feeds)

        # Use Global Information: from its own engine, even when its address now reaches another.
        a.url = url2
        self.assertEqual(a.use_global()["summary"], "Show One")
        self.assertEqual(a.url, url1)
        with self.assertRaises(urllib.error.HTTPError) as err:
            urllib.request.urlopen(f"{url2}/api/global?engine={e1.id}", timeout=5)
        self.assertEqual(err.exception.code, 409)
        a.stop()

        # A HUD connected before engines had IDs pairs with the engine at its address.
        store = {"kills": 1, "saved": {"url": url2, "name": "Two", "connected": True}}
        old = self._hud(store, link)
        self.assertTrue(self._wait(lambda: old.ok and store["saved"].get("engine_id") == e2.id))
        self.assertTrue(store["saved"]["hud_id"])
        # Engines and HUDs from before (no IDs sent) still work.
        req = urllib.request.Request(url1 + "/api/ingest", json.dumps({"source": "RL HUD", "fields": {"x": 1}}).encode(),
                                     {"Content-Type": "application/json"})
        self.assertTrue(json.loads(urllib.request.urlopen(req, timeout=5).read())["ok"])


    def test_two_copies_of_one_hud_dont_fight_over_the_score(self):
        """Two copies of one HUD on one PC (the same settings, so the same HUD
        ID: one left running when SCC Broadcast Engine was opened twice...),
        each with its own series score: the first keeps the engine, and Global's
        score doesn't flip between theirs."""
        link = self._link()
        e, url = self._engine(8797)
        e.set_global({"left": {"name": "MU", "score": 0}, "right": {"name": "SCC", "score": 0}})
        store = {"saved": {"url": url, "connected": True, "hud_id": "same", "hud_pc": link.socket.gethostname()}}
        scores = {"a": [0, 0], "b": [1, 2]}
        ticks = {"a": 0, "b": 0}

        def make(k):
            def snapshot():
                ticks[k] += 1   # (live: the fields change every send)
                return {"fields": {"Tick": ticks[k]},
                        "series": {"left": {"score": scores[k][0]}, "right": {"score": scores[k][1]}, "best_of": 5}}

            def apply_global(g, fetch):
                scores[k] = [g["left"]["score"], g["right"]["score"]]
                return "teams"
            hud = link.EngineLink("VALORANT HUD", "valorant", snapshot, apply_global, load=lambda: dict(store["saved"]),
                                  save=lambda d: None)
            hud.every = 0.1
            self.addCleanup(hud.stop)
            return hud

        a = make("a")
        self.assertTrue(self._wait(lambda: a.ok))
        b = make("b")
        self.assertEqual(a.hud_id, b.hud_id)
        seen = set()
        end = time.time() + 3
        while time.time() < end:
            g = e.global_config()
            seen.add((g["left"]["score"], g["right"]["score"]))
            time.sleep(0.02)
        self.assertEqual(seen, {(0, 0)})
        self.assertFalse(b.ok)
        self.assertIn("already has", b.error)
        # The first copy closed: the other one takes over once it's gone quiet.
        a.stop()
        self.assertTrue(self._wait(lambda: b.ok, 20), b.error)


class PairingCodeTests(unittest.TestCase):
    """Other PCs (and other web pages) need the engine's pairing code to change
    anything; outputs and the engine's own PC don't."""

    def test_rules(self):
        from gfxengine.app import key_check
        own = "127.0.0.1:8782"
        # This PC: programs (no Origin) and its own pages may; another web page may not.
        self.assertIsNone(key_check("127.0.0.1", None, own, "", "123456", True))
        self.assertIsNone(key_check("127.0.0.1", "http://127.0.0.1:8782", own, "", "123456", True))
        self.assertIsNone(key_check("127.0.0.1", "http://localhost:8788", own, "", "123456", True))
        self.assertTrue(key_check("127.0.0.1", "https://evil.example", own, "", "123456", True))
        self.assertIsNone(key_check("127.0.0.1", "https://evil.example", own, "123456", "123456", True))
        # Another PC: the code when it's asked for, as before when it isn't.
        self.assertTrue(key_check("192.168.1.30", None, "192.168.1.20:8782", "", "123456", True))
        self.assertTrue(key_check("192.168.1.30", None, "192.168.1.20:8782", "654321", "123456", True))
        self.assertIsNone(key_check("192.168.1.30", None, "192.168.1.20:8782", "123456", "123456", True))
        self.assertIsNone(key_check("192.168.1.30", None, "192.168.1.20:8782", "", "123456", False))
        self.assertIsNone(key_check("192.168.1.30", "http://192.168.1.20:8782", "192.168.1.20:8782", "", "123456", False))
        # (a site on the internet, through a browser on the network: never without the code)
        self.assertTrue(key_check("192.168.1.30", "https://evil.example", "192.168.1.20:8782", "", "123456", False))

    def test_server(self):
        from gfxengine.app import Engine, start
        tmp = tempfile.mkdtemp()
        settings = Settings(os.path.join(tmp, "settings.json"))
        self.assertTrue(settings.get()["require_key"])   # (a new install asks for it)
        settings.update({"http_port": 8795})
        engine = Engine(settings, os.path.join(tmp, "workspaces"), starter=os.path.join(ROOT, "starter"),
                        library_dir=os.path.join(tmp, "library"), legacy_dir=os.path.join(tmp, "none"))
        engine.updater.check_in_background = lambda: None
        start(engine)
        self.addCleanup(engine.server.stop)
        base = "http://127.0.0.1:8795"
        key = settings.get()["network_key"]
        self.assertRegex(key, r"^\d{6}$")

        def post(path, body, **headers):
            req = urllib.request.Request(base + path, json.dumps(body).encode(),
                                         dict({"Content-Type": "application/json"}, **headers))
            try:
                with urllib.request.urlopen(req, timeout=10) as r:
                    return r.status, json.loads(r.read())
            except urllib.error.HTTPError as e:
                return e.code, json.loads(e.read())

        status, r = post("/api/ingest", {"source": "RL HUD", "fields": {}})
        self.assertEqual(status, 200)
        status, r = post("/api/ingest", {"source": "RL HUD", "fields": {}}, Origin="https://evil.example")
        self.assertEqual((status, r["code"]), (401, "key_needed"))
        status, r = post("/api/ingest", {"source": "RL HUD", "fields": {}}, Origin="https://evil.example", **{"X-SCC-Key": key})
        self.assertEqual(status, 200)
        # The code: shown on this PC; a new one replaces it; settings can't set it.
        status, r = post("/api/network/key", {})
        self.assertEqual((r["key"], r["require"]), (key, True))
        status, r = post("/api/network/key", {"new": True})
        self.assertNotEqual(r["key"], key)
        self.assertEqual(settings.get()["network_key"], r["key"])
        post("/api/settings", {"network_key": "111111", "require_key": False})
        self.assertEqual(settings.get()["network_key"], r["key"])
        self.assertFalse(settings.get()["require_key"])
        # Outputs stay open.
        with urllib.request.urlopen(urllib.request.Request(base + "/api/state", headers={"Origin": "https://x.example"}),
                                    timeout=10) as resp:
            self.assertNotIn(key, resp.read().decode())

    def test_old_install_keeps_working(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        path = os.path.join(tmp, "settings.json")
        with open(path, "w") as f:
            json.dump({"name": "Stream PC"}, f)
        self.assertFalse(Settings(path).get()["require_key"])

    def test_hud_sends_the_code(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location(
            "shared_link", os.path.join(ROOT, "..", "..", "scc_shared", "enginelink.py"))
        link = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(link)
        seen = {}
        real = link._opener.open

        def open_(req, timeout=None):
            seen["key"] = req.get_header("X-scc-key") if hasattr(req, "get_header") else None
            raise OSError("offline")
        link._opener.open = open_
        try:
            with self.assertRaises(OSError):
                link._post("http://127.0.0.1:1/api/ingest", {}, 1, key="123456")
        finally:
            link._opener.open = real
        self.assertEqual(seen["key"], "123456")
        store = {}
        hud = link.EngineLink("RL HUD", "rl", lambda: {}, lambda g, f: "", lambda: {"url": "http://x:8782"},
                              lambda d: store.update(saved=d))
        hud.stop()
        hud.set_key("12 34 56")
        self.assertEqual((hud.key, store["saved"]["key"]), ("123456", "123456"))
        err = hud._paired_error({"code": "key_needed", "error": "x"})
        self.assertEqual(err.code, "key_needed")
        self.assertTrue(hud.status()["key_needed"])


class OpponentLineupTests(unittest.TestCase):
    def test_opponent_lineup_shows_the_other_team(self):
        from gfxengine.app import Engine
        tmp = tempfile.mkdtemp()
        try:
            engine = Engine(Settings(os.path.join(tmp, "settings.json")), os.path.join(tmp, "workspaces"),
                            starter=os.path.join(ROOT, "starter"), library_dir=os.path.join(tmp, "library"),
                            legacy_dir=os.path.join(tmp, "none"))
            if not engine.ws:
                engine.create_workspace("Test")
            names = [c["name"] for c in engine.ws.data["compositions"]]
            for n in range(1, 6):
                self.assertIn(f"Opponent lineup ({n})", names)
            opp = next(c for c in engine.ws.data["compositions"] if c["name"] == "Opponent lineup (5)")
            mine = next(c for c in engine.ws.data["compositions"] if c["name"] == "Player graphic (5)")
            text = json.dumps(opp)
            self.assertNotIn("Roster!", text)
            self.assertIn("{{Opponent!Player 5 headshot}}", text)
            self.assertEqual(len(opp["layers"]), len(mine["layers"]))      # (the same design)
            engine.save_teams([
                {"name": "Home", "game": "", "players": [{"name": "Owen", "ign": "o", "country": "ca", "photo": "library/teams/players/o.png"}]},
                {"name": "Away", "game": "", "players": [{"name": "Zed", "ign": "z", "country": "", "photo": "library/teams/players/z.png"}]}])
            engine.set_global({"left": {"name": "Home"}, "right": {"name": "Away"}, "roster": "left"})
            t = engine.data_snapshot()["tables"]
            roster, other = dict(t["Roster"][1:]), dict(t["Opponent"][1:])
            self.assertEqual((roster["Team"], roster["Player 1"]), ("Home", "Owen"))
            self.assertEqual((other["Team"], other["Side"], other["Player 1"], other["Player 1 headshot"]),
                             ("Away", "right", "Zed", "library/teams/players/z.png"))
            engine.set_global({"roster": "right"})
            t = engine.data_snapshot()["tables"]
            self.assertEqual((dict(t["Roster"][1:])["Team"], dict(t["Opponent"][1:])["Team"]), ("Away", "Home"))
            # Any team from the Teams tab instead of Global's.
            engine.save_teams(engine.teams.list() + [
                {"name": "Visitors", "game": "VALORANT", "players": [{"name": "Vee", "ign": "v", "country": "", "photo": ""}]}])
            engine.set_global({"roster": "team", "roster_team": {"name": "Visitors", "game": "VALORANT"}})
            t = engine.data_snapshot()["tables"]
            roster = dict(t["Roster"][1:])
            self.assertEqual((roster["Team"], roster["Player 1"], roster["Side"]), ("Visitors", "Vee", "team"))
            self.assertEqual(dict(t["Opponent"][1:])["Team"], "Away")
            self.assertEqual(dict(t["Results"][1:]).get("Team", "Visitors"), "Visitors")
            # (a Global team picked from the Teams tab: its opponent is the other side)
            engine.set_global({"roster": "team", "roster_team": {"name": "Away", "game": ""}})
            t = engine.data_snapshot()["tables"]
            self.assertEqual((dict(t["Roster"][1:])["Team"], dict(t["Opponent"][1:])["Team"]), ("Away", "Home"))
            # Back to Global's: the team picked is kept, Global's left team shows.
            engine.set_global({"roster": "left"})
            self.assertEqual(engine.global_config()["roster_team"]["name"], "Away")
            self.assertEqual(dict(engine.data_snapshot()["tables"]["Roster"][1:])["Team"], "Home")
            # (no team named: Global's left)
            engine.set_global({"roster": "team", "roster_team": {"name": ""}})
            self.assertEqual(engine.global_config()["roster"], "left")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class PastResultsTests(unittest.TestCase):
    def test_for_a_team_newest_first_team_on_the_left(self):
        from gfxengine import results
        rs = results.clean([
            {"label": "Week 1", "date": "2026-10-01", "team1": "SCC", "score1": "3", "team2": "FAL", "score2": "1"},
            {"label": "Week 2", "date": "2026-10-08", "team1": "HUM", "score1": "2", "team2": "SCC", "score2": "0"},
            {"label": "Week 2", "date": "2026-10-08", "team1": "FAL", "score1": "2", "team2": "HUM", "score2": "1"}])
        rows = dict(results.rows(rs, "scc", lambda n: {"logo": f"{n}.png", "short": n}, "NACE RESULTS")[1:])
        self.assertEqual((rows["Count"], rows["Record"], rows["Title"]), ("2", "1-1", "NACE RESULTS"))
        self.assertEqual((rows["Match 1 label"], rows["Match 1 score"], rows["Match 1 opponent"], rows["Match 1 result"]),
                         ("Week 2", "0-2", "HUM", "L"))
        self.assertEqual((rows["Match 2 score"], rows["Match 2 opponent logo"], rows["Match 2 show"]), ("3-1", "FAL.png", "1"))
        self.assertEqual(rows["Match 3 show"], "")

    def test_import_with_or_without_titles(self):
        from gfxengine import results
        got = results.from_rows([["Date", "Week", "Home", "Score", "Away"], ["10/02/2026", "Week 1 - Game 1", "SCC", "3-1", "FAL"]])
        self.assertEqual({k: got[0][k] for k in results.KEYS},
                         {"label": "Week 1 - Game 1", "date": "2026-10-02", "team1": "SCC", "score1": "3", "team2": "FAL", "score2": "1"})
        got = results.from_rows([["Week 2", "2026-10-09", "SCC", "2", "0", "HUM"]])
        self.assertEqual((got[0]["team1"], got[0]["score1"], got[0]["score2"], got[0]["team2"]), ("SCC", "2", "0", "HUM"))
        got = results.from_rows([["Week 3", "SCC", "1-2", "FAL"]])
        self.assertEqual((got[0]["label"], got[0]["team1"], got[0]["score2"], got[0]["team2"]), ("Week 3", "SCC", "2", "FAL"))
        merged = results.merge(got, results.from_rows([["Week 3", "SCC", "2-2", "FAL"]]))
        self.assertEqual((len(merged), merged[0]["score1"]), (1, "2"))


class MatchupTests(unittest.TestCase):
    def test_eafc_typed_names_and_half_time(self):
        """The EA FC HUD's typed names win over the roster; HALF TIME swaps the pitch ends' names only."""
        from gfxengine import globalcfg, matchup
        g = globalcfg.clean({"left": {"name": "SCC"}, "right": {"name": "FUEL"}})
        teams = {"left": {"name": "SCC", "players": [{"name": "Hyper", "ign": "", "country": "", "photo": ""}]}, "right": {"name": "FUEL", "players": []}}
        rows = lambda eafc: dict(matchup.spotlight_rows(g, teams.get, lambda c: "", eafc)[1:])
        sp = rows(None)
        self.assertEqual((sp["Left solo"], sp["Right solo"], sp["Pitch left name"], sp["Pitch right name"]), ("Hyper", "FUEL", "Hyper", "FUEL"))
        sp = rows({"right_typed": "Max", "half": "1"})
        self.assertEqual((sp["Left solo"], sp["Right solo"]), ("Hyper", "Max"))
        self.assertEqual((sp["Pitch left name"], sp["Pitch right name"]), ("Max", "Hyper"))

    def test_spotlight_and_head_to_head(self):
        from gfxengine import globalcfg, matchup, stats
        g = globalcfg.clean({"left": {"name": "SCC", "short": "SCC"}, "right": {"name": "FAL"}, "spotlight": "right 2",
                             "h2h": {"right": "2"}})
        teams = {"left": {"name": "SCC", "game": "VALORANT", "players": [{"name": "Jazii", "ign": "Jazii#1", "country": "ca", "photo": "j.png"}]},
                 "right": {"name": "FAL", "game": "VALORANT", "players": [{"name": "A", "ign": "A#1", "country": "", "photo": ""},
                                                                          {"name": "Cale", "ign": "Cale#1", "country": "", "photo": "c.png"}]}}
        sp = dict(matchup.spotlight_rows(g, teams.get, lambda c: f"flags/{c}.svg")[1:])
        self.assertEqual((sp["Name"], sp["Headshot"], sp["Line"], sp["Left player 1"]), ("Cale", "c.png", "FAL VALORANT", "Jazii"))
        f = {"SCORE LEFT": 5, "SCORE RIGHT": 3}
        for side, names in (("LEFT", ["Jazii#1", "B#1"]), ("RIGHT", ["A#1", "Cale#1"])):
            for n, nm in enumerate(names, 1):
                f.update({f"{side} P{n} NAME": nm, f"{side} P{n} K": 10 * (3 - n), f"{side} P{n} D": 5, f"{side} P{n} A": 2})
        data = stats.read("valorant", f)
        from gfxengine.teams import player_named
        hh = dict(matchup.h2h_rows(g, data, teams.get, player_named)[1:])
        self.assertEqual((hh["Left name"], hh["Left headshot"], hh["Left row 1"], hh["Row 2 title"]), ("Jazii", "j.png", "20/5/2", "FK"))
        self.assertEqual((hh["Right name"], hh["Right row 1"], hh["Right row 3"]), ("Cale", "10/5/2", "40%"))
        none = dict(matchup.h2h_rows(globalcfg.clean({}), None, lambda s: None, player_named)[1:])
        self.assertEqual((none["Left row 1"], none["Row 1 title"], none["Status"]), ("0/0/0", "K/D/A", ""))


class NewPackGraphicsTests(unittest.TestCase):
    NEW = ["Footer", "Back in bug", "Back soon bug", "Head chicklet", "Caster 1x lower third", "Caster 3x lower third",
           "Recent results", "Head to head"]

    def test_in_the_pack_linked_up_with_their_files(self):
        with open(os.path.join(ROOT, "starter", "project.json"), encoding="utf-8") as f:
            data = json.load(f)
        comps = {c["name"]: c for c in data["compositions"]}
        for name in self.NEW:
            self.assertIn(name, data["pack_new"])
            self.assertIn(name, data["pack_history"])
            for l in comps[name]["layers"]:
                src = l.get("src") or ""
                if src and "{{" not in src:
                    self.assertTrue(os.path.isfile(os.path.join(ROOT, "starter", src)), (name, src))
        text = lambda n: json.dumps(comps[n])   # noqa: E731
        self.assertIn("{{Run of show!Now text}}", text("Footer"))
        self.assertIn("{{countdown:Run of show!Next map at}}", text("Footer"))
        self.assertIn("{{Global!Left logo}}", text("Back in bug"))
        bug = {l["name"]: l for l in comps["Back in bug"]["layers"]}
        self.assertEqual((bug["Left colour"]["fill"], bug["Right colour"]["fill"]), ("{{Global!Left color}}", "{{Global!Right color}}"))
        self.assertEqual(bug["Background loop"]["show"], "{{Global!Bug loop}}")
        self.assertEqual(bug["Background loop"]["zoom"], "{{Global!Bug loop zoom}}")
        from gfxengine import globalcfg
        g = globalcfg.clean({"bug_loop_zoom": 150})
        self.assertEqual(dict(globalcfg.rows(g)[1:])["Bug loop zoom"], "1.5")
        self.assertEqual(globalcfg.clean({"bug_loop_zoom": 9999})["bug_loop_zoom"], 400)
        self.assertEqual(globalcfg.clean({})["bug_loop_zoom"], 100)
        self.assertTrue(os.path.isfile(os.path.join(ROOT, "starter", bug["Background loop"]["mask"])))
        self.assertIn("{{clock}}", text("Back soon bug"))
        self.assertIn("{{Spotlight!Headshot}}", text("Head chicklet"))
        self.assertEqual(len([l for l in comps["Caster 3x lower third"]["layers"] if l.get("field", "").startswith("Caster")]), 6)
        self.assertIn("{{Results!Match 4 score}}", text("Recent results"))
        self.assertIn("{{Head to head!Right row 4}}", text("Head to head"))

    def test_old_workspaces_get_them(self):
        from gfxengine import pack
        tmp = tempfile.mkdtemp()
        try:
            ws = Workspace(tmp, starter="")
            ws.data["compositions"] = [dict(blank_comp("Schedule"), id="c1")]
            added = pack.upgrade(ws, os.path.join(ROOT, "starter"))
            for name in self.NEW:
                self.assertIn(name, added)
            comp = next(c for c in ws.data["compositions"] if c["name"] == "Footer")
            files = [l["src"] for l in comp["layers"] if l.get("src", "").startswith("assets/")]
            self.assertTrue(files and all(os.path.isfile(ws.asset_path(f)) for f in files))
            ws.close()
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class MostPlayedAgentTests(unittest.TestCase):
    """owen 2026-11-29: a player's most played agent (Teams tab) stands in for a
    missing headshot on the lineup graphics; a headshot always wins."""

    def test_agent_stands_in_for_a_missing_headshot(self):
        from gfxengine.teams import Teams, mains, roster_rows
        self.assertIn("Jett", mains()["VALORANT"])
        for agent in mains()["VALORANT"]:
            self.assertTrue(os.path.isfile(os.path.join(ROOT, "web", "agents", "bust", agent + ".png")))
        tmp = tempfile.mkdtemp()
        try:
            teams = Teams(tmp)
            teams.save([{"name": "Saints", "game": "valorant", "players": [
                {"name": "A", "ign": "a", "photo": "library/teams/players/a.png", "main": "Jett"},
                {"name": "B", "ign": "b", "main": "sova"},       # (spelt any way: kept as the agent is)
                {"name": "C", "ign": "c"},
                {"name": "D", "ign": "d", "main": "Someone"}]}])
            again = Teams(tmp)                                    # (kept in teams.csv)
            ps = again.find("Saints", "VALORANT")["players"]
            self.assertEqual([p["main"] for p in ps], ["Jett", "Sova", "", "Someone"])
            self.assertIn("Player 1 agent", open(os.path.join(tmp, "teams.csv"), encoding="utf-8").readline())
            r = dict(roster_rows(again.find("Saints", "VALORANT"), "left")[1:])
            self.assertEqual(r["Player 1 headshot"], "library/teams/players/a.png")   # headshot wins
            self.assertEqual(r["Player 1 agent picture"], "agents/bust/Jett.png")
            self.assertEqual(r["Player 2 headshot"], "agents/bust/Sova.png")
            self.assertEqual((r["Player 3 headshot"], r["Player 4 headshot"]), ("", ""))
            self.assertEqual(r["Player 2 agent"], "Sova")
            # a team with only agents still shows them, not the "no headshots" silhouettes
            teams.save([{"name": "Hawks", "game": "VALORANT", "players": [{"name": "E", "main": "Omen"}]},
                        {"name": "Rockets", "game": "Rocket League", "players": [{"name": "F", "main": "Jett"}]}])
            self.assertEqual(dict(roster_rows(teams.find("Hawks", "VALORANT"), "left")[1:])["No headshots"], "")
            rl = dict(roster_rows(teams.find("Rockets", "Rocket League"), "left")[1:])   # (agents are VALORANT's)
            self.assertEqual((rl["Player 1 headshot"], rl["No headshots"]), ("", "1"))
            # an old teams.csv (no agent columns) reads as before
            with open(os.path.join(tmp, "teams.csv"), "w", encoding="utf-8") as f:
                f.write("Name,Game,Player 1,Player 1 ID,Player 1 country,Player 1 headshot\nSaints,VALORANT,A,a,ca,a.png\n")
            p = Teams(tmp).find("Saints", "VALORANT")["players"][0]
            self.assertEqual((p["name"], p["photo"], p["main"]), ("A", "library/teams/a.png", ""))
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class CasterVersionTests(unittest.TestCase):
    def test_two_and_three_caster_name_plates(self):
        tmp = tempfile.mkdtemp()
        try:
            ws = Workspace(os.path.join(tmp, "ws"), starter="")
            solo = blank_comp("Name Plate Solo")
            anim = {"in": {"type": "wipe-right", "dur": 450, "delay": 60, "ease": "out"}, "out": {"type": "fade", "dur": 250, "delay": 30}}
            solo["layers"] = [
                blank_layer("rect", name="Box", x=726, y=870, w=478, h=124, anim=anim, origin=[965, 932]),
                blank_layer("image", name="Logo", x=726, y=870, w=124, h=124, field="Logo", anim=anim),
                blank_layer("text", name="Caster 1", x=860, y=880, w=330, h=50, field="Caster 1", anim=anim, text="{{Global!Caster 1}}"),
                blank_layer("text", name="Hidden", x=0, y=0, w=1920, h=1080, visible=False),
            ]
            solo = ws.add_comp(solo)
            before = json.dumps(ws.comp(solo["id"]), sort_keys=True)
            duo, trio = ws.caster_versions(solo["id"])
            self.assertEqual((duo["name"], trio["name"]), ("Name Plate Duo", "Name Plate Trio"))
            self.assertEqual(json.dumps(ws.comp(solo["id"]), sort_keys=True), before)   # the solo is as it was
            names = [c["name"] for c in ws.get()["compositions"]]
            self.assertEqual(names, ["Name Plate Solo", "Name Plate Duo", "Name Plate Trio"])
            for comp, n in ((duo, 2), (trio, 3)):
                boxes = [l for l in comp["layers"] if l["name"] == "Box"]
                self.assertEqual(len(comp["layers"]), 4 * n)
                self.assertTrue(all(boxes[i + 1]["x"] - boxes[i]["x"] - 478 == 20 for i in range(n - 1)))   # 20 px gaps
                row = boxes[-1]["x"] + 478 - boxes[0]["x"]
                self.assertEqual(boxes[0]["x"] + row / 2, 965)   # centred where the solo was
                self.assertTrue(all(l["anim"] == anim for l in comp["layers"] if l["name"] != "Hidden"))
                self.assertEqual([b["origin"][0] - b["x"] for b in boxes], [239] * n)
                self.assertEqual([l["field"] for l in comp["layers"] if l["type"] == "image"], ["Logo"] + [f"Logo {k}" for k in range(2, n + 1)])
                self.assertEqual([l["text"] for l in comp["layers"] if l["field"].startswith("Caster")],
                                 ["{{Global!Caster %d}}" % k for k in range(1, n + 1)])
                self.assertEqual([l["groupName"] for l in comp["layers"]][::4], [f"Caster {k}" for k in range(1, n + 1)])
                self.assertEqual(len({l["id"] for l in comp["layers"]}), 4 * n)
            # (made again: new graphics, the first ones kept)
            again = ws.caster_versions(solo["id"], [2])
            self.assertEqual(again[0]["name"], "Name Plate Duo copy")
            ws.close()
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class NewNamePlateTests(unittest.TestCase):
    """Name Plate Solo (New): animates like the workspace's Name Plate Solo,
    and its 2 + 3 caster versions keep 20 px between the plates as drawn."""

    def _solo(self):
        A = lambda t, d, dl, ot="fade": {"in": {"type": t, "dur": d, "delay": dl, "ease": "linear"}, "out": {"type": ot, "dur": 250, "delay": 0}}
        solo = blank_comp("Name Plate Solo")
        solo["layers"] = [
            blank_layer("rect", name="Box", x=700, y=900, w=520, h=120, anim=A("wipe-right", 600, 0, "wipe-left")),
            blank_layer("rect", name="Accent", x=700, y=1018, w=520, h=4, anim=A("grow-x", 500, 250)),
            blank_layer("image", name="Logo", x=710, y=910, w=100, h=100, field="Logo", anim=A("pop", 500, 300, "scale")),
            blank_layer("text", name="Caster 1", x=830, y=915, w=380, h=55, size=48, field="Caster 1", anim=A("slide-left", 450, 420)),
            blank_layer("text", name="Handle", x=830, y=970, w=380, h=35, size=26, field="Handle", anim=A("slide-left", 450, 520)),
        ]
        return solo

    def test_starter_graphic(self):
        with open(os.path.join(ROOT, "starter", "project.json"), encoding="utf-8") as f:
            project = json.load(f)
        comp = next(c for c in project["compositions"] if c["name"] == "Name Plate Solo (New)")
        self.assertIn("Name Plate Solo (New)", project["pack_new"])
        self.assertEqual(comp["animFrom"], "Name Plate Solo")
        fields = {l["field"] for l in comp["layers"] if l.get("field")}
        self.assertEqual(fields, {"Caster 1", "Caster 1 handle", "Caster 1 logo"})
        for l in comp["layers"]:
            for key in ("src", "mask"):
                if l.get(key, "").startswith("assets/"):
                    self.assertTrue(os.path.isfile(os.path.join(ROOT, "starter", l[key])), l[key])

    def test_animations_follow_the_old_plate(self):
        from gfxengine import pack
        from gfxengine.project import copy_animations
        tmp = tempfile.mkdtemp()
        try:
            new = blank_comp("Name Plate Solo (New)")
            new["animFrom"] = "Name Plate Solo"
            new["layers"] = [
                blank_layer("image", name="Plate", x=847, y=899, w=360, h=130),
                blank_layer("image", name="Logo frame", x=715, y=897, w=134, h=134),
                blank_layer("text", name="Caster 1", x=862, y=931, w=340, h=53, size=43, field="Caster 1"),
                blank_layer("text", name="Caster 1 handle", x=862, y=977, w=340, h=34, size=28, field="Caster 1 handle"),
                blank_layer("rect", name="Line top", x=962, y=891, w=130, h=2),
                blank_layer("image", name="Logo", x=740, y=922, w=85, h=85, field="Caster 1 logo"),
            ]
            solo = self._solo()
            by = {l["name"]: l["anim"] for l in solo["layers"]}
            got = copy.deepcopy(new)
            self.assertEqual(copy_animations(got, solo), 6)
            anims = {l["name"]: l["anim"] for l in got["layers"]}
            self.assertEqual(anims["Plate"], by["Box"])
            self.assertEqual(anims["Caster 1"], by["Caster 1"])
            self.assertEqual(anims["Caster 1 handle"], by["Handle"])
            self.assertEqual(anims["Logo"], by["Logo"])
            self.assertEqual(anims["Logo frame"], by["Logo"])
            self.assertEqual(anims["Line top"], by["Accent"])
            # (a workspace with its own Name Plate Solo gets the new one animating like it)
            starter = os.path.join(tmp, "starter")
            os.makedirs(starter)
            with open(os.path.join(starter, "project.json"), "w") as f:
                json.dump({"compositions": [dict(new, id="cn")], "pack_new": [new["name"]],
                           "pack_history": {new["name"]: [pack.signature(new)]}}, f)
            ws = Workspace(os.path.join(tmp, "ws"), starter="")
            # (made from the pack: it has one of the pack's graphics, "Other")
            ws.data["compositions"] = [dict(solo, id="cs"), dict(blank_comp("Other"), id="co")]
            ws.data.update(colours_linked=True, team_bars_linked=True)
            with open(os.path.join(starter, "project.json")) as f:
                p = json.load(f)
            p["compositions"].append(dict(blank_comp("Other"), id="co"))
            with open(os.path.join(starter, "project.json"), "w") as f:
                json.dump(p, f)
            before = json.dumps(ws.comp("cs"), sort_keys=True)
            self.assertEqual(pack.upgrade(ws, starter), ["Name Plate Solo (New)"])
            added = next(c for c in ws.data["compositions"] if c["name"] == "Name Plate Solo (New)")
            self.assertEqual({l["name"]: l["anim"] for l in added["layers"]}, anims)
            self.assertEqual(json.dumps(ws.comp("cs"), sort_keys=True), before)    # the old plate is as it was
            # (and by hand in the Composer: "Animations from…")
            other = ws.add_comp(copy.deepcopy(new))
            self.assertEqual({l["name"]: l["anim"] for l in ws.copy_animations(other["id"], "cs")["layers"]}, anims)
            ws.close()
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_turned_lines_count_as_drawn_for_the_gap(self):
        from gfxengine.project import caster_version
        comp = blank_comp("Name Plate Solo (New)")
        comp["layers"] = [
            blank_layer("rect", name="Box", x=715, y=899, w=492, h=130),
            # (a 65 px line turned upright: 2 px wide where it's drawn, at x 697-699)
            blank_layer("rect", name="Tick", x=665.5, y=962.5, w=65, h=2, rotation=90),
        ]
        duo = caster_version(comp, 2)
        boxes = [l for l in duo["layers"] if l["name"] == "Box"]
        ticks = [l for l in duo["layers"] if l["name"] == "Tick"]
        self.assertEqual(ticks[1]["x"] + 32.5 - 1 - (boxes[0]["x"] + 492), 20)
