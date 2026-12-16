import base64
import hashlib
import json
import os
import socket
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request

from rlhud import statsapi
from rlhud.config import Config
from rlhud.demo import DemoMatch
from rlhud.game import GameState

UPDATE = {"Event": "UpdateState", "Data": {
    "MatchGuid": "X", "Players": [
        {"Name": "ATOMIC", "Shortcut": 4, "TeamNum": 1, "Goals": 1, "Shots": 2, "Assists": 0, "Saves": 1, "Demos": 0, "Boost": 45},
        {"Name": "DRALII", "Shortcut": 1, "TeamNum": 0, "Goals": 0, "Shots": 1, "Assists": 1, "Saves": 0, "Demos": 2, "Boost": 100}],
    "Game": {"Teams": [{"Name": "BLUE", "TeamNum": 0, "Score": 4, "ColorPrimary": "1873FF"},
                       {"Name": "ORANGE", "TeamNum": 1, "Score": 1, "ColorPrimary": "C26418"}],
             "TimeSeconds": 74, "bOvertime": False, "bReplay": False, "bHasTarget": True,
             "Target": {"Name": "ATOMIC", "Shortcut": 4, "TeamNum": 1}, "Ball": {"Speed": 1000}, "Arena": "Stadium_P"}}}


class FramingTests(unittest.TestCase):
    def test_messages_back_to_back_lines_and_split(self):
        a, b = json.dumps(UPDATE), json.dumps({"Event": "RoundStarted", "Data": {}})
        msgs, rest = statsapi.messages(a + b + "\n" + a[:20])
        self.assertEqual([m["Event"] for m in msgs], ["UpdateState", "RoundStarted"])
        self.assertEqual(rest, a[:20])
        msgs, rest = statsapi.messages(rest + a[20:])
        self.assertEqual(len(msgs), 1)
        self.assertEqual(rest, "")

    def test_data_as_a_string(self):
        event, data = statsapi.unwrap({"Event": "GoalScored", "Data": json.dumps({"GoalSpeed": 100})})
        self.assertEqual((event, data["GoalSpeed"]), ("GoalScored", 100))

    def test_ini(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "DefaultStatsAPI.ini")
            with open(path, "w") as f:
                f.write("[TAGame.MatchStatsExporter_TA]\nPacketSendRate=0\nOther=1\n")
            statsapi.set_ini(path)
            with open(path) as f:
                text = f.read()
            self.assertIn("PacketSendRate=30", text)
            self.assertIn("Port=49123", text)
            self.assertIn("Other=1", text)
            fresh = os.path.join(tmp, "TAStatsAPI.ini")
            statsapi.set_ini(fresh)
            with open(fresh) as f:
                self.assertEqual(f.read().splitlines()[0], "[TAGame.MatchStatsExporter_TA]")


class IniTests(unittest.TestCase):
    def test_utf16_file_keeps_encoding_and_one_section(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "TAStatsAPI.ini")
            text = "[Core.System]\r\nX=1\r\n[TAGame.MatchStatsExporter_TA]\r\nPort=49123\r\nPacketSendRate=0\r\nPacketSendRate=0\r\n"
            with open(path, "wb") as f:
                f.write(b"\xff\xfe" + text.encode("utf-16-le"))
            statsapi.set_ini(path)
            with open(path, "rb") as f:
                raw = f.read()
            self.assertTrue(raw.startswith(b"\xff\xfe"))
            out = raw.decode("utf-16")
            self.assertEqual(out.count("[TAGame.MatchStatsExporter_TA]"), 1)
            self.assertEqual(out.lower().count("packetsendrate"), 1)
            self.assertIn("X=1", out)
            self.assertEqual(statsapi.ini_values(out), {"PacketSendRate": 30.0, "Port": 49123, "WebPort": 49124})

    def test_values_only_from_the_stats_section(self):
        v = statsapi.ini_values("[Other]\nPort=1\n[TAGame.MatchStatsExporter_TA]\nPacketSendRate=0 ; off\n")
        self.assertEqual(v["PacketSendRate"], 0.0)
        self.assertIsNone(v["Port"])

    def test_refused_message(self):
        msg = statsapi.describe([("127.0.0.1", 49124, ConnectionRefusedError()), ("127.0.0.1", 49123, ConnectionRefusedError())], 49123, 49124)
        self.assertIn("PacketSendRate", msg)


def serve_once(handler):
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(1)
    port = srv.getsockname()[1]

    def run():
        conn, _ = srv.accept()
        try:
            handler(conn)
        finally:
            time.sleep(0.5)
            conn.close()
            srv.close()
    threading.Thread(target=run, daemon=True).start()
    return port


class ClientTests(unittest.TestCase):
    def _collect(self, port, n, web_port=0):
        got = []
        client = statsapi.StatsClient(lambda e, d: got.append((e, d)), "127.0.0.1", port, web_port).start()
        deadline = time.time() + 6
        while len(got) < n and time.time() < deadline:
            time.sleep(0.05)
        mode = client.mode
        client.stop()
        return got, mode

    def test_tcp_stream(self):
        payload = (json.dumps(UPDATE) + json.dumps({"Event": "GoalScored", "Data": {"GoalSpeed": 90}})).encode()
        port = serve_once(lambda c: (c.sendall(payload[:50]), time.sleep(0.1), c.sendall(payload[50:])))
        got, mode = self._collect(port, 2)
        self.assertEqual(mode, "tcp")
        self.assertEqual([e for e, _ in got], ["UpdateState", "GoalScored"])

    def test_websocket(self):
        def ws(conn):
            req = b""
            while b"\r\n\r\n" not in req:
                req += conn.recv(1024)
            key = [l.split(b": ")[1] for l in req.split(b"\r\n") if l.lower().startswith(b"sec-websocket-key")][0]
            accept = base64.b64encode(hashlib.sha1(key + b"258EAFA5-E914-47DA-95CA-C5AB0DC85B11").digest())
            conn.sendall(b"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                         b"Sec-WebSocket-Accept: " + accept + b"\r\n\r\n")
            body = json.dumps(UPDATE).encode()
            conn.sendall(bytes([0x81, 126]) + len(body).to_bytes(2, "big") + body)
        port = serve_once(ws)
        got, mode = self._collect(port, 1)
        self.assertEqual(mode, "websocket")
        self.assertEqual(got[0][0], "UpdateState")
        # TCP Port off (refused), WebSocket on WebPort: still read.
        free = socket.socket()
        free.bind(("127.0.0.1", 0))
        dead = free.getsockname()[1]
        free.close()
        web = serve_once(ws)
        got, mode = self._collect(dead, 1, web_port=web)
        self.assertEqual(mode, "websocket")
        self.assertEqual(got[0][0], "UpdateState")


class GameTests(unittest.TestCase):
    def test_state_and_events(self):
        g = GameState()
        g.apply("UpdateState", UPDATE["Data"], now=100)
        s = g.snapshot(now=100)
        self.assertEqual([p["name"] for p in s["players"]], ["DRALII", "ATOMIC"])   # blue first
        self.assertEqual((s["teams"][0]["score"], s["teams"][1]["score"], s["clock"]), (4, 1, 74))
        self.assertEqual(s["target"]["name"], "ATOMIC")
        self.assertEqual(s["phase"], "live")
        g.apply("StatfeedEvent", {"EventName": "Save", "Type": "Save", "MainTarget": {"Name": "ATOMIC", "TeamNum": 1}}, now=101)
        g.apply("StatfeedEvent", {"EventName": "Unknown", "MainTarget": {"Name": "ATOMIC", "TeamNum": 1}}, now=101)
        self.assertEqual([e["icon"] for e in g.snapshot(now=102)["events"]], ["save"])
        self.assertEqual(g.snapshot(now=110)["events"], [])     # gone after a few seconds
        g.apply("GoalScored", {"GoalSpeed": 2500, "Scorer": {"Name": "DRALII", "TeamNum": 0}}, now=120)
        self.assertEqual(g.snapshot(now=121)["phase"], "goal")
        self.assertEqual(g.snapshot(now=121)["goal"]["speed"], 90.0)   # (uu/s -> km/h)
        # The last goal stays (Gerrit 2026's bottom bar) after the goal itself has gone, until a new match.
        self.assertIsNone(g.snapshot(now=140)["goal"])
        self.assertEqual(g.snapshot(now=140)["last_goal"]["scorer"]["name"], "DRALII")
        g.apply("GoalReplayStart", {}, now=123)
        self.assertEqual(g.snapshot(now=123)["phase"], "replay")
        g.apply("GoalReplayEnd", {}, now=128)
        g.apply("RoundStarted", {}, now=131)
        self.assertEqual(g.snapshot(now=131)["phase"], "live")

    def test_players_who_leave_keep_their_stats(self):
        def upd(players, guid="M1"):
            return {"MatchGuid": guid, "Players": [dict(Name=n, PrimaryId=n, TeamNum=t, Shortcut=i, Goals=g, Score=g * 100, Boost=50)
                                                   for i, (n, t, g) in enumerate(players)],
                    "Game": {"Teams": [{"TeamNum": 0, "Score": 2}, {"TeamNum": 1, "Score": 1}], "TimeSeconds": 100}}
        g = GameState()
        g.apply("MatchCreated", {}, now=1)
        g.apply("UpdateState", upd([("A", 0, 2), ("B", 0, 0), ("C", 1, 1), ("D", 1, 0)]), now=2)
        g.apply("UpdateState", upd([("A", 0, 2), ("C", 1, 1)]), now=3)     # B and D leave the lobby
        s = g.snapshot(now=3)
        self.assertEqual([(p["name"], p["goals"], p["left"]) for p in s["players"]],
                         [("A", 2, False), ("B", 0, True), ("C", 1, False), ("D", 0, True)])
        self.assertEqual(s["players"][1]["boost"], 0)
        # Everyone leaves and the match closes: the last stats and score stay on.
        g.apply("UpdateState", {"MatchGuid": "M1", "Players": []}, now=4)
        g.apply("MatchDestroyed", {}, now=5)
        s = g.snapshot(now=5)
        self.assertEqual([p["name"] for p in s["players"]], ["A", "B", "C", "D"])
        self.assertTrue(all(p["left"] for p in s["players"]))
        self.assertEqual((s["teams"][0]["score"], s["teams"][1]["score"], s["phase"]), (2, 1, "ended"))
        # A substitute takes the slot of the player who left.
        g = GameState()
        g.apply("UpdateState", upd([("A", 0, 1), ("B", 0, 0)]), now=1)
        g.apply("UpdateState", upd([("A", 0, 1), ("E", 0, 0)]), now=2)
        self.assertEqual([p["name"] for p in g.snapshot(now=2)["players"]], ["A", "E"])
        # A new match (by MatchCreated, or a new MatchGuid) or Clear stats starts afresh.
        g.apply("UpdateState", upd([("X", 0, 0)], guid="M2"), now=3)
        self.assertEqual([p["name"] for p in g.snapshot(now=3)["players"]], ["X"])
        g.clear()
        self.assertEqual(g.snapshot(now=4)["players"], [])

    def test_demo_match_plays(self):
        g = GameState()
        demo = DemoMatch(lambda e, d: g.apply(e, d), seed=3, speed=40).start()
        try:
            deadline = time.time() + 8
            while time.time() < deadline and not g.snapshot()["events"]:
                time.sleep(0.05)
        finally:
            demo.stop()
        s = g.snapshot()
        self.assertEqual(len(s["players"]), 6)
        self.assertTrue(s["events"])


class ServerTests(unittest.TestCase):
    def test_pages_stream_and_ingest(self):
        from rlhud.app import HudApp, start
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Config(os.path.join(tmp, "config.json"))
            cfg.update({"http_port": 8794})
            app = HudApp(cfg)
            app.updater.check_in_background = lambda: None
            start(app)
            base = "http://127.0.0.1:8794"
            try:
                def post(path, body):
                    req = urllib.request.Request(base + path, json.dumps(body).encode(), {"Content-Type": "application/json"})
                    return json.loads(urllib.request.urlopen(req, timeout=5).read())

                for path in ("/start", "/control", "/observer", "/overlay", "/overlay-classic", "/spectated-cam", "/look-live.js",
                             "/update.js", "/enginelink.js", "/fonts/Saira-ExtraBoldItalic.ttf", "/overlay-gerrit2026",
                             "/fonts/Barlow-700-italic.woff2", "/designs/gerrit2026/bar.png", "/designs/gerrit2026/goal.png",
                             "/designs/gerrit2026/assist.png", "/designs/gerrit2026/ball.png"):
                    with urllib.request.urlopen(base + path, timeout=5) as r:
                        self.assertEqual(r.status, 200, path)
                        r.read()
                # The HUD design: Gerrit 2026 at /overlay once picked (and the classic one back).
                page = lambda p: urllib.request.urlopen(base + p, timeout=5).read().decode()
                self.assertNotIn("Gerrit 2026", page("/overlay"))
                post("/api/config", {"design": "gerrit2026"})
                self.assertIn("Gerrit 2026", page("/overlay"))
                self.assertIn("Gerrit 2026", page("/overlay-gerrit2026"))
                self.assertNotIn("Gerrit 2026", page("/overlay-classic"))
                post("/api/config", {"design": "classic"})
                self.assertNotIn("Gerrit 2026", page("/overlay"))
                # NEW GERRIT: its page, fonts and replay stinger (upload, cut, preview, remove).
                for path in ("/overlay-newgerrit", "/fonts/Rubik-600.woff2", "/fonts/Rubik-700.woff2",
                             "/fonts/Rubik-600-italic.woff2", "/designs/newgerrit/sponsor-bg.jpg"):
                    with urllib.request.urlopen(base + path, timeout=5) as r:
                        self.assertEqual(r.status, 200, path)
                post("/api/config", {"design": "newgerrit"})
                self.assertIn("NEW GERRIT", page("/overlay"))
                # Player cams during the replay: on by default, a Control toggle.
                self.assertTrue(app.config.get()["show"]["replay_cams"])
                self.assertIn("replay_cams", page("/overlay-newgerrit"))
                self.assertIn('data-show="replay_cams"', page("/control"))
                post("/api/config", {"show": {"replay_cams": False}})
                self.assertFalse(app.config.get()["show"]["replay_cams"])
                self.assertTrue(app.config.get()["show"]["players"])
                post("/api/config", {"show": {"replay_cams": True}})
                # ...and when the goal goes in: both off = no cams on the replay screen.
                self.assertTrue(app.config.get()["show"]["goal_cams"])
                self.assertIn("goal_cams", page("/overlay-newgerrit"))
                self.assertIn('data-show="goal_cams"', page("/control"))
                post("/api/config", {"show": {"goal_cams": False}})
                self.assertFalse(app.config.get()["show"]["goal_cams"])
                self.assertTrue(app.config.get()["show"]["replay_cams"])
                post("/api/config", {"show": {"goal_cams": True}})
                import rlhud.config as config_mod
                import rlhud.replaystinger as rs_mod
                old_dirs = (config_mod.STINGER_DIR, rs_mod.STINGER_DIR)
                config_mod.STINGER_DIR = rs_mod.STINGER_DIR = os.path.join(tmp, "stingers")
                try:
                    # By default: the engine's "Replay stinger", else the built-in SCC one (no engine here).
                    st = app.overlay_state()["config"]["replay_stinger"]
                    self.assertEqual((st["from"], st["src"], st["cut"]), ("builtin", "builtin-stinger/SCC_Replay.webm", 653))
                    with urllib.request.urlopen(base + "/builtin-stinger/SCC_Replay.webm", timeout=5) as r:
                        self.assertEqual(r.status, 200)
                    def upload(name, blob):
                        req = urllib.request.Request(base + "/api/stinger/upload?name=" + urllib.parse.quote(name), blob,
                                                     {"Content-Type": "application/octet-stream"})
                        return json.loads(urllib.request.urlopen(req, timeout=5).read())
                    with self.assertRaises(urllib.error.HTTPError):
                        upload("x.gif", b"GIF89a")
                    # Your own (an optional override).
                    upload("SCC Replay!.webm", b"\x1aE\xdf\xa3 not really a webm")
                    st = app.overlay_state()["config"]["replay_stinger"]
                    self.assertEqual((st["from"], st["src"]), ("upload", "stingers/SCC Replay.webm"))
                    with urllib.request.urlopen(base + "/stingers/SCC%20Replay.webm", timeout=5) as r:
                        self.assertEqual(r.read()[:4], b"\x1aE\xdf\xa3")
                    post("/api/config", {"replay_stinger": {"cut": 600}})
                    self.assertEqual(app.overlay_state()["config"]["replay_stinger"]["cut"], 600)
                    post("/api/stinger/preview", {"team": 1})
                    self.assertEqual(app.overlay_state()["preview"]["team"], 1)
                    post("/api/stinger/remove", {})   # (back to the engine's / the built-in one)
                    self.assertEqual(app.overlay_state()["config"]["replay_stinger"]["from"], "builtin")
                    # The engine's: its transition named "Replay stinger".
                    self.assertEqual(rs_mod.pick_replay([{"type": "stinger", "name": "SCC stinger", "src": "a.webm"},
                                                         {"type": "stinger", "name": "Replay stinger", "src": "b.webm"}])["src"], "b.webm")
                    self.assertEqual(rs_mod.pick_replay([{"type": "stinger", "name": "My replay", "src": "c.webm"}])["src"], "c.webm")
                    self.assertIsNone(rs_mod.pick_replay([{"type": "fade", "name": "Replay stinger"}]))
                finally:
                    config_mod.STINGER_DIR, rs_mod.STINGER_DIR = old_dirs
                post("/api/config", {"design": "classic"})
                # An observer PC sends the game.
                post("/api/ingest", {"messages": [["UpdateState", UPDATE["Data"]]]})
                state = json.loads(urllib.request.urlopen(base + "/api/state", timeout=5).read())
                self.assertEqual(state["game"]["target"]["name"], "ATOMIC")
                self.assertEqual(state["app"]["source"], "observer")
                stream = urllib.request.urlopen(base + "/api/stream", timeout=5)
                line = b""
                while not line.startswith(b"data:"):
                    line = stream.readline()
                msg = json.loads(line[5:])
                self.assertEqual(msg["game"]["clock"], 74)
                self.assertEqual(msg["config"]["best_of"], 7)
                stream.close()
                post("/api/config", {"left": {"name": "SAINTS"}, "names": {"ATOMIC": "Atomic!"}})
                self.assertEqual(cfg.get()["left"]["name"], "SAINTS")
                self.assertEqual(cfg.get()["left"]["tricode"], "FLCN")
                c = post("/api/swap", {})["config"]
                self.assertEqual((c["left"]["name"], c["left"]["wins"], c["right"]["name"], c["right"]["tricode"]),
                                 ("NRG", 1, "SAINTS", "FLCN"))
                self.assertEqual((c["left"]["color"], c["right"]["color"]), ("#1BA9F5", "#F26522"))   # side colours stay with the side
                post("/api/swap", {})
                post("/api/demo", {"on": True})
                time.sleep(0.5)
                state = json.loads(urllib.request.urlopen(base + "/api/state", timeout=5).read())
                self.assertEqual(state["app"]["source"], "demo")
                self.assertEqual(len(state["game"]["players"]), 6)
                with self.assertRaises(urllib.error.HTTPError):
                    post("/api/role", {"role": "nobody"})
                engine = json.loads(urllib.request.urlopen(base + "/api/engine", timeout=5).read())
                self.assertEqual((engine["source"], engine["connected"]), ("Rocket League HUD", False))
                with self.assertRaises(urllib.error.HTTPError) as err:
                    post("/api/engine/nothing", {})
                self.assertEqual(err.exception.code, 404)
                with self.assertRaises(urllib.error.HTTPError) as err:
                    post("/api/engine/use-global", {})
                self.assertEqual(err.exception.code, 400)
            finally:
                app.stop()


class EngineLinkTests(unittest.TestCase):
    def test_sends_to_and_takes_from_a_gfx_engine(self):
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        from unittest import mock
        from rlhud import app as app_module
        from rlhud.app import HudApp

        ingests, global_posts = [], []
        colours = {"left": "#0b6b3a", "right": "#b8191c"}   # (the engine's Global colours)
        logo = b"\x89PNG\r\n\x1a\n" + b"0" * 32
        engine_port = 8798

        class Engine(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def _send(self, body, ctype="application/json"):
                body = body if isinstance(body, bytes) else json.dumps(body).encode()
                self.send_response(200)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                if self.path == "/api/hello":
                    return self._send({"app": "scc-gfx-engine", "name": "Test"})
                if self.path == "/api/global":
                    base = f"http://127.0.0.1:{engine_port}"
                    return self._send({"global": {"left": {"name": "KARMINE CORP", "short": "KC", "logo_url": base + "/logo.png",
                                                           "color": colours["left"]},
                                                  "right": {"name": "VITALITY", "short": "VIT", "color": colours["right"]}}})
                if self.path == "/logo.png":
                    return self._send(logo, "image/png")
                self.send_error(404)

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
                if self.path == "/api/ingest":
                    ingests.append(body)
                    return self._send({"ok": True, "global": {}})
                if self.path == "/api/global":
                    global_posts.append(body["global"])
                    for side, t in body["global"].items():
                        colours[side] = t.get("color") or colours[side]
                    return self._send({"global": {}})
                self.send_error(404)

        server = ThreadingHTTPServer(("127.0.0.1", engine_port), Engine)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        with tempfile.TemporaryDirectory() as tmp:
            logo_dir = os.path.join(tmp, "logos")
            cfg = Config(os.path.join(tmp, "config.json"))
            with mock.patch.object(app_module, "LOGO_DIR", logo_dir):
                app = HudApp(cfg)
                try:
                    app.state.apply("UpdateState", UPDATE["Data"])
                    app.engine.connect(f"http://127.0.0.1:{engine_port}")
                    deadline = time.time() + 8
                    while time.time() < deadline and not any(b.get("series") and b.get("fields") for b in ingests):
                        time.sleep(0.05)
                    sent = [b for b in ingests if b.get("series") and b.get("fields")][0]
                    self.assertEqual((sent["source"], sent["game"]), ("Rocket League HUD", "rl"))
                    self.assertEqual(sent["series"]["left"], {"score": 2})   # (never its teams: Global has those)
                    self.assertEqual(sent["series"]["best_of"], 7)
                    self.assertEqual(sent["fields"]["left_goals"], 4)
                    self.assertEqual(sent["fields"]["right_p1_name"], "ATOMIC")
                    self.assertEqual(sent["fields"]["clock"], "1:14")
                    self.assertTrue(cfg.get()["gfx_engine"]["connected"])

                    reply = app.engine.use_global()
                    self.assertIn("KARMINE CORP", reply["summary"])
                    c = cfg.get()
                    self.assertEqual((c["left"]["name"], c["left"]["tricode"]), ("KARMINE CORP", "KC"))
                    self.assertEqual((c["right"]["name"], c["right"]["tricode"]), ("VITALITY", "VIT"))
                    self.assertEqual(c["left"]["logo"], "logos/engine-KC.png")
                    with open(os.path.join(logo_dir, "engine-KC.png"), "rb") as f:
                        self.assertEqual(f.read(), logo)

                    # Colours: the RL HUD's Colour boxes and Global's team colours are kept
                    # apart. Taking Global in leaves the boxes alone...
                    self.assertEqual((c["left"]["color"], c["right"]["color"]), ("#1BA9F5", "#F26522"))
                    # ...a box changed here never goes to Global...
                    app.config.update({"left": {"color": "#ff0000"}})
                    app.swap_sides()   # (a swap moves Global's teams, colours and all, but sends no RL colour)
                    time.sleep(0.5)
                    self.assertNotIn("#ff0000", json.dumps(global_posts))
                    self.assertNotIn("#1BA9F5", json.dumps(global_posts).upper())
                    self.assertNotIn("#F26522", json.dumps(global_posts).upper())
                    # ...and a colour changed on the engine stays out of the boxes.
                    colours["right"] = "#00ff00"
                    app.engine.use_global()
                    c = cfg.get()
                    self.assertNotIn("#00ff00", (c["left"]["color"], c["right"]["color"]))
                finally:
                    app.stop()
                    server.shutdown()
                    server.server_close()


if __name__ == "__main__":
    unittest.main()


class LookAndCamTests(unittest.TestCase):
    """The GFX Engine overlay (Add to a HUD) and the player cams."""

    def test_install_and_page(self):
        import io
        import zipfile
        from rlhud import look
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("index.html", '<html><head></head><body><script src="gfx-data.js"></script><script src="runtime.js"></script></body></html>')
            z.writestr("gfx-data.js", "window.GFX_EXPORT = {};")
            z.writestr("runtime.js", "")
            z.writestr("assets/a.png", b"png")
            z.writestr("../evil.txt", "no")
        with tempfile.TemporaryDirectory() as tmp:
            self.assertIsNone(look.current(tmp))
            meta = look.install(tmp, buf.getvalue(), {"name": "RL HUD", "rev": 3})
            self.assertEqual((meta["name"], look.current(tmp)["rev"]), ("RL HUD", 3))
            self.assertTrue(os.path.isfile(os.path.join(tmp, "look", "assets", "a.png")))
            self.assertFalse(os.path.exists(os.path.join(tmp, "evil.txt")))
            page = look.page(tmp)
            self.assertIn('<base href="/look/">', page)
            self.assertLess(page.index("/look-live.js"), page.index("gfx-data.js"))
            with self.assertRaises(ValueError):
                look.install(tmp, b"not a zip", {})
            look.remove(tmp)
            self.assertIsNone(look.current(tmp))

    def test_cams_match_by_name(self):
        from rlhud.cams import CamHub, cam_links, match_players
        players = [{"team": 0, "slot": 1, "name": "DRALII", "also": ["Dralii!"]}, {"team": 1, "slot": 1, "name": "ATOMIC", "also": [""]}]
        self.assertEqual(match_players(["dralii!", "atomic", "nobody"], players),
                         {"dralii!": {"team": 0, "slot": 1, "name": "DRALII"}, "atomic": {"team": 1, "slot": 1, "name": "ATOMIC"}})
        links = cam_links([{"name": "ATOMIC", "link": "vdo.ninja/?view=abc"}, {"name": "", "link": "x"}], players)
        self.assertEqual(links, [{"name": "ATOMIC", "link": "https://vdo.ninja/?view=abc", "player": {"team": 1, "slot": 1, "name": "ATOMIC"}}])
        hub = CamHub()
        hub.poll("cam1", "Atomic", "C615", wait=0)
        self.assertEqual(hub.publishers(players)[0]["player"]["name"], "ATOMIC")

    def test_cams_match_by_account_first(self):
        # Player Cam found the player's Epic account: it wins over a name
        # that's spelt differently (or another player's name).
        from rlhud.cams import CamHub, clean_account
        players = [{"team": 0, "slot": 1, "name": "DRALII", "also": [""], "id": "Epic|abc123|0"},
                   {"team": 1, "slot": 1, "name": "ATOMIC", "also": [""], "id": "Steam|76561198000000002|0"}]
        hub = CamHub()
        hub.poll("cam1", "Dralii (old name)", "C615", wait=0, account="Epic|ABC123|0")
        hub.poll("cam2", "Atomic", "C615", wait=0, account="not an account")
        pubs = {p["id"]: p for p in hub.publishers(players)}
        self.assertEqual(pubs["cam1"]["player"]["name"], "DRALII")
        self.assertEqual((pubs["cam2"]["player"]["name"], pubs["cam2"]["account"]), ("ATOMIC", ""))
        self.assertEqual(hub.all_cams(players)[0]["player"]["name"], "DRALII")
        self.assertEqual((clean_account("Steam|76561198000000002|0"), clean_account("x|y")), ("Steam|76561198000000002|0", ""))
        hub.poll("cam1", "", wait=0)   # (leaving)
        self.assertEqual(len(hub.publishers(players)), 1)

    def test_spectated_fields_and_cam(self):
        from rlhud.app import HudApp
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Config(os.path.join(tmp, "config.json"))
            app = HudApp(cfg)
            try:
                app.state.apply("UpdateState", UPDATE["Data"])
                f = app._engine_snapshot()["fields"]
                self.assertEqual((f["target"], f["target_side"], f["target_goals"], f["target_boost"], f["target_has_cam"]),
                                 ("ATOMIC", "right", 1, 45, ""))
                self.assertEqual((f["right_p1_spectated"], f["left_p1_spectated"], f["left_p1_here"], f["left_p2_here"]), (1, "", 1, ""))
                cfg.update({"cams": {"links": [{"name": "atomic", "link": "https://vdo.ninja/?view=x"}]}})
                f = app._engine_snapshot(here=True)["fields"]
                self.assertEqual((f["target_has_cam"], f["target_cam"]), (1, "/spectated-cam"))
                self.assertEqual(app.target_cam(app.state.snapshot())["link"], "https://vdo.ninja/?view=x")
                cfg.update({"cams": {"on": False}})
                self.assertEqual(app._engine_snapshot()["fields"]["target_has_cam"], "")
            finally:
                app.stop()


class ShotSpeedTest(unittest.TestCase):
    """The Stats API sends speeds in km/h; older feeds in uu/s. Both read right."""

    def test_kmh_feed(self):
        from rlhud.game import GameState
        g = GameState()
        g.apply("UpdateState", {"Players": [{"Name": "A", "TeamNum": 0, "Speed": 82}], "Game": {"Ball": {"Speed": 120}}}, now=1)
        g.apply("GoalScored", {"GoalSpeed": 143.2, "Scorer": {"Name": "A", "TeamNum": 0}}, now=2)
        s = g.snapshot(now=3)
        self.assertEqual(s["goal"]["speed"], 143.2)
        self.assertEqual(s["ball_speed"], 120)
        self.assertEqual(s["players"][0]["speed"], 82)

    def test_uu_feed(self):
        from rlhud.game import GameState
        g = GameState()
        g.apply("UpdateState", {"Players": [{"Name": "A", "TeamNum": 0, "Speed": 2300}], "Game": {"Ball": {"Speed": 250}}}, now=1)
        s = g.snapshot(now=1)
        self.assertEqual(s["players"][0]["speed"], 83)
        g.apply("GoalScored", {"GoalSpeed": 250, "Scorer": {"Name": "A", "TeamNum": 0}}, now=2)
        self.assertEqual(g.snapshot(now=3)["goal"]["speed"], 9.0)   # (a slow roller, in uu/s)

    def test_last_touch_when_no_goal_speed(self):
        from rlhud.game import GameState
        g = GameState()
        g.apply("GoalScored", {"Scorer": {"Name": "A", "TeamNum": 0}, "BallLastTouch": {"Speed": 101.5}}, now=2)
        self.assertEqual(g.snapshot(now=3)["goal"]["speed"], 101.5)



class BoostZeroTest(unittest.TestCase):
    """The game leaves Boost out at 0: it reads as 0, so the boost stays on screen."""

    def test_missing_boost_is_zero(self):
        from rlhud.game import GameState
        g = GameState()
        g.apply("UpdateState", {"Players": [{"Name": "A", "TeamNum": 0}, {"Name": "B", "TeamNum": 1, "Boost": 0}]}, now=1)
        self.assertEqual([p["boost"] for p in g.snapshot(now=1)["players"]], [0, 0])


class SeriesFromTheGameTests(unittest.TestCase):
    """owen 2026-12-03: Blue #1BA9F5 / Orange #F26522; which team is on which
    side read from the game; the colour that won a game gives that team a win."""

    def setUp(self):
        from rlhud.series import SeriesWatch
        self.tmp = tempfile.TemporaryDirectory()
        self.cfg = Config(os.path.join(self.tmp.name, "config.json"))
        self.cfg.update({"left": {"name": "SAINTS", "tricode": "SNT", "wins": 0},
                         "right": {"name": "FUEL", "tricode": "FUEL", "wins": 0}, "best_of": 5})
        self.swaps = 0
        self.global_teams = None

        def swap():
            self.swaps += 1
            c = self.cfg.get()
            self.cfg.update({"left": dict(c["right"]), "right": dict(c["left"])})
        self.watch = SeriesWatch(self.cfg, swap, lambda *a: None, global_teams=lambda: self.global_teams)
        self.state = GameState()

    def tearDown(self):
        self.tmp.cleanup()

    def send(self, event, data):
        self.state.apply(event, data)
        self.watch.feed(event, data, self.state)

    def update(self, guid, blue, orange, names=("Blue", "Orange"), winner=False):
        players = [{"Name": n, "TeamNum": 0} for n in blue] + [{"Name": n, "TeamNum": 1} for n in orange]
        self.send("UpdateState", {"MatchGuid": guid, "Players": players, "Game": {
            "Teams": [{"Name": names[0], "TeamNum": 0, "Score": 0}, {"Name": names[1], "TeamNum": 1, "Score": 0}],
            "bHasWinner": winner}})

    def test_default_colours(self):
        c = self.cfg.get()
        self.assertEqual((c["left"]["color"], c["right"]["color"]), ("#1BA9F5", "#F26522"))

    def test_old_default_colours_become_the_side_colours(self):
        path = os.path.join(self.tmp.name, "old.json")
        with open(path, "w") as f:
            json.dump({"left": {"color": "#d1892b"}, "right": {"color": "#1d5fd6"}}, f)
        c = Config(path).get()
        self.assertEqual((c["left"]["color"], c["right"]["color"]), ("#1BA9F5", "#F26522"))
        with open(path, "w") as f:
            json.dump({"left": {"color": "#ff0000"}, "right": {"color": ""}}, f)
        c = Config(path).get()
        self.assertEqual((c["left"]["color"], c["right"]["color"]), ("#ff0000", ""))   # (a picked colour stays)

    def test_win_goes_to_the_winning_colour_once(self):
        self.send("MatchCreated", {"MatchGuid": "G1"})
        self.update("G1", ["a"], ["b"])
        self.send("MatchEnded", {"MatchGuid": "G1", "WinnerTeamNum": 1})
        self.send("MatchEnded", {"MatchGuid": "G1", "WinnerTeamNum": 1})   # (again: not counted twice)
        c = self.cfg.get()
        self.assertEqual((c["left"]["wins"], c["right"]["wins"]), (0, 1))
        # A restart of the app on the end screen: still once (the game is remembered).
        from rlhud.series import SeriesWatch
        again = SeriesWatch(Config(self.cfg.path), lambda: None, lambda *a: None)
        again.feed("MatchEnded", {"MatchGuid": "G1", "WinnerTeamNum": 1}, self.state)
        self.assertEqual(Config(self.cfg.path).get()["right"]["wins"], 1)
        # A fix by hand stands; the next game counts.
        self.cfg.update({"right": {"wins": 0}, "left": {"wins": 1}})
        self.send("MatchCreated", {"MatchGuid": "G2"})
        self.send("MatchEnded", {"MatchGuid": "G2", "WinnerTeamNum": 0})
        c = self.cfg.get()
        self.assertEqual((c["left"]["wins"], c["right"]["wins"]), (2, 0))

    def test_no_win_past_the_series_or_when_off(self):
        self.cfg.update({"left": {"wins": 3}})
        self.send("MatchEnded", {"MatchGuid": "G1", "WinnerTeamNum": 1})
        self.assertEqual(self.cfg.get()["right"]["wins"], 0)
        self.cfg.update({"left": {"wins": 0}, "auto_series": {"wins": False}})
        self.send("MatchEnded", {"MatchGuid": "G2", "WinnerTeamNum": 0})
        self.assertEqual(self.cfg.get()["left"]["wins"], 0)

    def test_sides_from_the_players_seen_last_game(self):
        self.send("MatchCreated", {"MatchGuid": "G1"})
        self.update("G1", ["saint1", "saint2"], ["fuel1", "fuel2"])
        self.assertEqual(self.swaps, 0)   # (nothing known yet)
        self.send("MatchEnded", {"MatchGuid": "G1", "WinnerTeamNum": 0})   # SAINTS on Blue win
        self.assertEqual(self.cfg.get()["left"]["wins"], 1)
        # Game 2: the teams changed colours in the game.
        self.send("MatchCreated", {"MatchGuid": "G2"})
        self.update("G2", ["Fuel1", "fuel2"], ["saint1", "saint2"])
        self.update("G2", ["Fuel1", "fuel2"], ["saint1", "saint2"])
        self.assertEqual(self.swaps, 1)
        c = self.cfg.get()
        self.assertEqual((c["left"]["name"], c["right"]["name"]), ("FUEL", "SAINTS"))
        # Orange (SAINTS now) wins: their second game.
        self.send("MatchEnded", {"MatchGuid": "G2", "WinnerTeamNum": 1})
        c = self.cfg.get()
        self.assertEqual((c["left"]["wins"], c["right"]["wins"]), (0, 2))

    def test_sides_from_team_names_and_global_rosters(self):
        self.send("MatchCreated", {"MatchGuid": "G1"})
        self.update("G1", ["x"], ["y"], names=("FUEL", "Saints"))
        self.assertEqual(self.swaps, 1)
        # Global's rosters: the players on Blue are the left team's -> stays.
        self.global_teams = {"left": {"name": "FUEL", "players": [{"ign": "x"}]},
                             "right": {"name": "SAINTS", "players": [{"ign": "y"}]}}
        self.send("MatchCreated", {"MatchGuid": "G2"})
        self.update("G2", ["x"], ["y"])
        self.assertEqual(self.swaps, 1)
        self.send("MatchCreated", {"MatchGuid": "G3"})
        self.update("G3", ["y"], ["x"])
        self.assertEqual(self.swaps, 2)


class SwapColourTests(unittest.TestCase):
    def test_side_colour_stays_with_side_own_colour_goes_with_team(self):
        from rlhud import app as app_mod
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Config(os.path.join(tmp, "config.json"))
            app = app_mod.HudApp(cfg)
            try:
                app.swap_sides(engine=False)
                c = cfg.get()
                self.assertEqual((c["left"]["color"], c["right"]["color"]), ("#1BA9F5", "#F26522"))
                cfg.update({"left": {"color": "#ff0000"}})
                app.swap_sides(engine=False)
                c = cfg.get()
                self.assertEqual((c["left"]["color"], c["right"]["color"]), ("#1BA9F5", "#ff0000"))
            finally:
                app.stop()
