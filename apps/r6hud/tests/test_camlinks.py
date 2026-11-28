"""Cam links (VDO.Ninja etc.) in the R6 HUD, as in the CoD and VALORANT HUDs."""

import json
import os
import ssl
import tempfile
import time
import unittest
import urllib.request

from r6hud.cams import cam_links, clean_link
from r6hud.config import Config

PLAYERS = [{"team": "left" if i < 4 else "right", "slot": i % 4 + 1, "name": n, "also": []}
           for i, n in enumerate(["Shotzzy", "Dashy", "Pred", "BigR3aL", "Simp", "aBeZy", "Cellium", "Kenny"])]


class CamLinkTests(unittest.TestCase):
    def test_clean_link(self):
        self.assertEqual(clean_link("vdo.ninja/?view=abc"), "https://vdo.ninja/?view=abc")
        self.assertEqual(clean_link(" https://vdo.ninja/?view=abc "), "https://vdo.ninja/?view=abc")
        self.assertEqual(clean_link("not a link"), "")
        self.assertEqual(clean_link(""), "")

    def test_matched_by_in_game_name(self):
        rows = cam_links([{"name": "Dashy", "link": "vdo.ninja/?view=d"},
                          {"name": "kenny#1234", "link": "https://vdo.ninja/?view=k"},
                          {"name": "Nobody", "link": "https://vdo.ninja/?view=n"},
                          {"name": "", "link": "https://vdo.ninja/?view=x"},
                          {"name": "Simp", "link": "nope"}], PLAYERS, hidden=["kenny"])
        by = {r["riot_id"]: r for r in rows}
        self.assertEqual(set(by), {"Dashy", "kenny", "Nobody", "Simp"})   # (no name: left out)
        self.assertEqual(by["Dashy"]["player"], {"team": "left", "slot": 2, "name": "Dashy"})
        self.assertEqual(by["Dashy"]["link"], "https://vdo.ninja/?view=d")
        self.assertEqual(by["kenny"]["player"]["slot"], 4)
        self.assertTrue(by["kenny"]["hidden"])
        self.assertFalse(by["Dashy"]["hidden"])
        self.assertIsNone(by["Nobody"]["player"])
        self.assertEqual(by["Simp"]["link"], "")

    def test_picked_by_hand(self):
        rows = cam_links([{"name": "Cam A", "link": "https://vdo.ninja/?view=a"}], PLAYERS, assign={"Pred": "Cam A"})
        self.assertEqual(rows[0]["player"]["name"], "Pred")


class ServerTests(unittest.TestCase):
    def test_links_reach_the_overlay_and_https(self):
        from r6hud.app import HudApp, start
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Config(os.path.join(tmp, "config.json"))
            cfg.update({"http_port": 8797, "https_port": 8798})
            app = HudApp(cfg, demo=True)
            app.updater.check_in_background = lambda: None
            start(app)
            base = "http://127.0.0.1:8797"
            try:
                def post(path, body):
                    req = urllib.request.Request(base + path, json.dumps(body).encode(), {"Content-Type": "application/json"})
                    return json.loads(urllib.request.urlopen(req, timeout=5).read())

                self.assertEqual(urllib.request.urlopen(base + "/camlinks.js", timeout=5).status, 200)
                d = post("/api/config", {"path": "cams.links", "value": [{"name": "BigR3aL", "link": "vdo.ninja/?view=big"}]})
                self.assertEqual(d["links"][0]["link"], "https://vdo.ninja/?view=big")
                # The spectated player's cam is the one on air; one picked by hand wins.
                app.hub.state["spec_name"] = "bigr3al"
                self.assertEqual(app.live_cam(), "BigR3aL")
                app.hub.state["spec_name"] = "Someone"
                self.assertEqual(app.live_cam(), "")
                post("/api/config", {"path": "cams.live", "value": "BigR3aL"})
                self.assertEqual(app.live_cam(), "BigR3aL")
                d = post("/api/config", {"path": "cams.hidden", "value": ["big"]})
                self.assertEqual(d["config"]["cams"]["hidden"], ["big"])
                stream = urllib.request.urlopen(base + "/api/stream", timeout=5)
                line = b""
                while not line.startswith(b"data:"):
                    line = stream.readline()
                msg = json.loads(line[5:])
                stream.close()
                self.assertEqual(msg["links"][0]["link"], "https://vdo.ninja/?view=big")
                self.assertEqual(msg["live"], "BigR3aL")
                # The https twin (for vMix / OBS on another PC).
                if app.server.httpsd:
                    ctx = ssl.create_default_context()
                    ctx.check_hostname = False
                    ctx.verify_mode = ssl.CERT_NONE
                    r = urllib.request.urlopen("https://127.0.0.1:8798/overlay", timeout=5, context=ctx)
                    self.assertEqual(r.status, 200)
            finally:
                app.server.stop()
                app.scanner.stop()


if __name__ == "__main__":
    unittest.main()
