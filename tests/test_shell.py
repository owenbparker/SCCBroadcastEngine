"""SCC Broadcast Engine's own parts: the copies of each app in apps/, the
settings, and every part running together in one process."""

import json
import os
import shutil
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
DATA = tempfile.mkdtemp(prefix="sccbe-test-")
os.environ["SCCBE_DATA"] = DATA

from sccbe import config, parts as P  # noqa: E402

P.add_to_path()


def get(url, timeout=8):
    with urllib.request.urlopen(url, timeout=timeout) as r:
        return r.status, r.read()


def post(url, body):
    req = urllib.request.Request(url, data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=8) as r:
        return json.loads(r.read())


class CopiesTests(unittest.TestCase):
    def test_every_part_is_in_apps(self):
        with open(os.path.join(ROOT, "apps", "SOURCES.json"), encoding="utf-8") as f:
            sources = json.load(f)
        for part in P.PARTS:
            self.assertIn(part.folder, sources)
            self.assertTrue(os.path.isdir(os.path.join(ROOT, "apps", part.folder, part.package)), part.folder)
            self.assertTrue(os.path.isdir(os.path.join(ROOT, "apps", part.folder, "web")), part.folder)

    def test_copies_keep_data_in_the_data_folder(self):
        for part in P.PARTS:
            path = os.path.join(ROOT, "apps", part.folder, part.package, "config.py")
            with open(path, encoding="utf-8") as f:
                text = f.read()
            self.assertIn(f'os.path.join(os.environ["SCCBE_DATA"], "{part.folder}")', text, part.folder)
            self.assertIn(f'"apps", "{part.folder}") if FROZEN', text, part.folder)

    def test_copies_dont_update_themselves(self):
        for part in P.PARTS:
            path = os.path.join(ROOT, "apps", part.folder, part.package, "updater.py")
            with open(path, encoding="utf-8") as f:
                text = f.read()
            self.assertRegex(text, r"def check\(self\):\n        return", part.folder)
            self.assertIn("self.can_install = False", text, part.folder)

    def test_data_folder_follows_the_app(self):
        import gfxengine.config
        self.assertEqual(gfxengine.config.DATA_DIR, os.path.join(DATA, "gfxengine"))

    def test_spec_lists_every_part(self):
        with open(os.path.join(ROOT, "SCCBroadcastEngine.spec"), encoding="utf-8") as f:
            spec = f.read()
        for part in P.PARTS:
            self.assertIn(f'("{part.folder}", "{part.package}"', spec)


class SettingsTests(unittest.TestCase):
    def test_control_pc_address(self):
        self.assertEqual(config.control_pc_url("192.168.2.40"), "http://192.168.2.40:8782")
        self.assertEqual(config.control_pc_url("192.168.2.40:9000"), "http://192.168.2.40:9000")
        self.assertEqual(config.control_pc_url("http://gfx-pc:8782/control#home"), "http://gfx-pc:8782")
        self.assertEqual(config.control_pc_url(""), "")
        with self.assertRaises(ValueError):
            config.control_pc_url("ftp://x")

    def test_settings_save_and_merge(self):
        path = os.path.join(DATA, "s", "settings.json")
        s = config.Settings(path)
        self.assertFalse(s.get()["setup_done"])
        s.update({"parts": {"lol": True}, "name": "SCC"})
        again = config.Settings(path).get()
        self.assertTrue(again["parts"]["lol"])
        self.assertTrue(again["parts"]["engine"])   # (the rest stay)
        self.assertEqual(again["name"], "SCC")

    def test_roles(self):
        from sccbe.app import Shell
        shell = Shell(config.Settings(os.path.join(DATA, "roles", "settings.json")))
        shell.windows = None
        for p in shell.parts:   # (nothing actually starts here)
            p.start = lambda windows=None, separate=False, p=p: setattr(p, "status", "on")
            p.stop = lambda p=p: setattr(p, "status", "off")
        try:
            shell.setup({"role": "hud", "parts": {"val": True}, "control_pc": "10.0.0.5"})
            s = shell.settings.get()
            self.assertTrue(s["setup_done"])
            self.assertFalse(s["parts"]["engine"])
            self.assertTrue(s["parts"]["val"])
            self.assertEqual(s["control_pc"], "http://10.0.0.5:8782")
            self.assertEqual(shell.engine_base(), ("http://10.0.0.5:8782", True))
        finally:
            for p in shell.parts:
                del p.start, p.stop
                p.status = "off"


class EverythingTogetherTests(unittest.TestCase):
    """Every part running at once in this process, each on its usual port."""

    @classmethod
    def setUpClass(cls):
        from sccbe.app import Shell, start
        cls.shell = Shell(config.Settings(os.path.join(DATA, "shell", "settings.json")))
        cls.port = start(cls.shell, 8769)
        post(f"http://127.0.0.1:{cls.port}/api/setup",
             {"role": "control", "parts": {k: True for k in P.BY_KEY}, "name": "Test"})
        deadline = time.monotonic() + 90
        while time.monotonic() < deadline and any(p.status == "starting" for p in cls.shell.parts):
            time.sleep(0.2)

    @classmethod
    def tearDownClass(cls):
        cls.shell.stop()
        shutil.rmtree(DATA, ignore_errors=True)

    def test_every_part_runs(self):
        for part in self.shell.parts:
            self.assertEqual(part.status, "on", f"{part.title}: {part.error}")

    def test_every_part_serves_its_pages(self):
        pages = {"engine": ["/control", "/output"], "lol": ["/start", "/overlay"], "val": ["/start", "/overlay"],
                 "cod": ["/control", "/overlay"], "rl": ["/start", "/overlay"], "smash": ["/control"],
                 "ow": ["/control"], "r6": ["/control", "/overlay", "/series-summary"], "eafc": ["/control", "/cam"], "builder": ["/"], "stream": ["/"]}
        for part in self.shell.parts:
            for path in pages[part.key]:
                status, body = get(f"http://127.0.0.1:{part.port}{path}")
                self.assertEqual(status, 200, f"{part.title} {path}")
                self.assertGreater(len(body), 200, f"{part.title} {path}")

    def test_usual_ports(self):
        ports = {p.key: p.port for p in self.shell.parts}
        self.assertEqual(ports, {"engine": 8782, "lol": 8777, "val": 8778, "cod": 8780, "rl": 8781,
                                 "smash": 8784, "ow": 8785, "r6": 8786, "eafc": 8789, "builder": 8800, "stream": 8775})

    def test_each_part_keeps_its_data_in_its_folder(self):
        for part in self.shell.parts:
            self.assertTrue(os.path.isdir(os.path.join(DATA, part.folder)), part.folder)

    def test_shell_pages_and_state(self):
        for path in ("/", "/app.js", "/app.css", "/assets/logo.png", "/assets/games/lol.svg"):
            status, _ = get(f"http://127.0.0.1:{self.port}{path}")
            self.assertEqual(status, 200, path)
        self.shell._engine["data"] = None   # (the last look may be from before the engine started)
        status, body = get(f"http://127.0.0.1:{self.port}/api/state")
        s = json.loads(body)
        self.assertEqual(s["app"]["name"], "SCC Broadcast Engine")
        self.assertTrue(s["engine"]["ok"], s["engine"])
        self.assertEqual(s["engine"]["base"], "http://127.0.0.1:8782")
        self.assertIn("left", s["engine"]["match"])
        with self.assertRaises(urllib.error.HTTPError):
            get(f"http://127.0.0.1:{self.port}/../sccbe/config.py")

    def test_workspace_export_and_import_from_the_top_bar(self):
        from sccbe.ros import starter_template
        t = self.shell.ros.save_template({**starter_template("val"), "name": "Workspace test night"})
        before = json.loads(get(f"http://127.0.0.1:{self.port}/api/engine/workspaces")[1])
        status, blob = get(f"http://127.0.0.1:{self.port}/api/engine/workspace-export?id={before['current']}", timeout=60)
        self.assertEqual(status, 200)
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}/api/engine/workspace-import", data=blob,
                                     headers={"X-Filename": "x.sccws", "Content-Type": "application/octet-stream"})
        with urllib.request.urlopen(req, timeout=60) as r:
            got = json.loads(r.read())
        after = json.loads(get(f"http://127.0.0.1:{self.port}/api/engine/workspaces")[1])
        self.assertEqual(after["current"], before["current"])     # (never opened)
        self.assertEqual(len(after["workspaces"]), len(before["workspaces"]) + 1)
        self.assertIn(got["id"], [w["id"] for w in after["workspaces"]])
        # The run of show templates went along: the same one isn't added twice.
        self.assertEqual(got["extras"]["run_of_show"]["added"], [])
        self.assertEqual([x["name"] for x in self.shell.ros.state()["templates"]].count("Workspace test night"), 1)
        self.shell.ros.delete_template(t["id"])
        with urllib.request.urlopen(urllib.request.Request(
                f"http://127.0.0.1:{self.port}/api/engine/workspace-import", data=blob,
                headers={"X-Filename": "x.sccws", "Content-Type": "application/octet-stream"}), timeout=60) as r:
            got = json.loads(r.read())
        self.assertEqual(got["extras"]["run_of_show"]["added"], ["Workspace test night"])
        with self.assertRaises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(urllib.request.Request(
                f"http://127.0.0.1:{self.port}/api/engine/workspace-import", data=b"junk",
                headers={"X-Filename": "x.sccws"}), timeout=20)
        self.assertEqual(e.exception.code, 400)

    def test_workspace_delete_and_put_back_from_the_top_bar(self):
        base = f"http://127.0.0.1:{self.port}/api/engine/workspace"
        def post(body):
            req = urllib.request.Request(base, data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=20) as r:
                return json.loads(r.read())
        before = json.loads(get(f"http://127.0.0.1:{self.port}/api/engine/workspaces")[1])
        status, blob = get(f"http://127.0.0.1:{self.port}/api/engine/workspace-export?id={before['current']}", timeout=60)
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}/api/engine/workspace-import", data=blob,
                                     headers={"X-Filename": "x.sccws", "Content-Type": "application/octet-stream"})
        with urllib.request.urlopen(req, timeout=60) as r:
            wid = json.loads(r.read())["id"]
        with self.assertRaises(urllib.error.HTTPError):
            post({"delete": before["current"]})                     # never the open one
        after = post({"delete": wid})
        self.assertEqual(after["current"], before["current"])       # the open one doesn't change
        self.assertNotIn(wid, [w["id"] for w in after["workspaces"]])
        gone = next(d for d in after["deleted"] if d["id"] == wid)  # kept, and listed to put back
        back = post({"restore": gone["key"]})
        self.assertIn(wid, [w["id"] for w in back["workspaces"]])
        self.assertNotIn(gone["key"], [d["key"] for d in back["deleted"]])
        with self.assertRaises(urllib.error.HTTPError):
            post({"restore": "../nope-1"})
        post({"delete": wid})

    def test_engine_pages_follow_the_address_tab(self):
        status, body = get("http://127.0.0.1:8782/control.js")
        self.assertIn(b'addEventListener("hashchange"', body)

    def test_browser_control_gets_the_app_pages(self):
        # http://<pc>:8782/control in a browser tab: the app's top bar and run of
        # show (the engine page sends the tab there; in a frame it stays).
        _, body = get("http://127.0.0.1:8782/control")
        self.assertIn(b"location.replace('/sccbe/'", body)
        _, body = get("http://127.0.0.1:8782/control?classic=1")
        self.assertNotIn(b"/sccbe/", body)
        status, body = get("http://127.0.0.1:8782/sccbe/")
        self.assertIn(b"app.js", body)
        # As a browser on another PC sees it: the engine at the address it used,
        # none of this PC's settings.
        req = urllib.request.Request("http://127.0.0.1:8782/sccbe/api/state", headers={"Host": "pc.local:8782"})
        self.shell._engine["data"] = None
        with urllib.request.urlopen(req, timeout=8) as r:
            s = json.loads(r.read())
        self.assertTrue(s["remote"])
        self.assertEqual(s["engine"]["base"], "http://pc.local:8782")
        self.assertNotIn("control_pc_key", s["settings"])
        self.assertNotIn("app_dir", s["app"])
        _, body = get("http://127.0.0.1:8782/sccbe/api/ros")
        self.assertIn("templates", json.loads(body))
        for path in ("/sccbe/api/log",):
            with self.assertRaises(urllib.error.HTTPError) as e:
                get("http://127.0.0.1:8782" + path)
            self.assertEqual(e.exception.code, 403)
        for path in ("/sccbe/api/settings", "/sccbe/api/part", "/sccbe/api/update/install", "/sccbe/api/open-folder"):
            with self.assertRaises(urllib.error.HTTPError) as e:
                post("http://127.0.0.1:8782" + path, {"name": "x"})
            self.assertEqual(e.exception.code, 403, path)
        self.assertEqual(self.shell.settings.get()["name"], "Test")
        # The run of show is the same one the app's window shows.
        r = post("http://127.0.0.1:8782/sccbe/api/ros/auto", {"on": False})
        self.assertFalse(r["auto"])
        self.assertFalse(self.shell.ros.data["auto"])
        post(f"http://127.0.0.1:{self.port}/api/ros/auto", {"on": True})

    def test_companion_reaches_everything(self):
        # Bitfocus Companion: one address for the engine, the run of show, the
        # game HUDs, Multistream and the parts (through the engine's port, as
        # from another PC, and on the app's own port).
        url = "http://127.0.0.1:8782/sccbe/api/companion"
        _, body = get(url)
        s = json.loads(body)
        self.assertEqual(s["engine_error"], "")
        self.assertTrue(s["engine"]["graphics"])
        for cid in ("ros.next", "ros.auto", "val.tech_pause", "val.timeout_left", "cod.demo", "rl.show_boost",
                    "smash.stock_left_down", "ow.map_left", "lol.first_blood", "lol.demo", "stream.restart",
                    "part.val", "part.val.restart"):
            self.assertIn(cid, s["controls"])
        self.assertNotIn("part.engine", s["controls"])   # (Companion can't switch off the engine it talks through)
        self.assertIn("lol.bg_speed", s["values"])
        for name in ("left_name", "series", "ros_current", "val_map", "smash_stocks_left", "part_val"):
            self.assertIn(name, s["variables"])
            self.assertIn(name, s["variable_names"])
        # A game HUD setting, both ways.
        r = post(url, {"do": "control", "id": "val.tech_pause", "mode": "on"})
        self.assertTrue(r["controls"]["val.tech_pause"]["on"])
        r = post(url, {"do": "control", "id": "val.tech_pause"})
        self.assertFalse(r["controls"]["val.tech_pause"]["on"])
        # A command.
        before = int(s["variables"]["smash_stocks_left"])
        r = post(url, {"do": "control", "id": "smash.stock_left_down"})
        self.assertEqual(int(r["variables"]["smash_stocks_left"]), before - 1)
        post(url, {"do": "control", "id": "smash.stocks_reset"})
        # League's own Companion controls, and its sliders.
        r = post(url, {"do": "value", "id": "lol.bg_speed", "how": "set", "value": 1.5})
        self.assertEqual(r["values"]["lol.bg_speed"]["value"], 1.5)
        post(url, {"do": "value", "id": "lol.bg_speed", "how": "set", "value": 1})
        # The engine's own actions, through the app.
        r = post(url, {"do": "engine", "action": "score", "side": "right", "value": 2})
        self.assertEqual(r["variables"]["right_score"], "2")
        post(url, {"do": "engine", "action": "score", "side": "right", "value": 0})
        # The run of show.
        from sccbe.ros import starter_template
        t = self.shell.ros.save_template(starter_template("val", 3))
        self.shell.ros.apply({"team1": "A", "team2": "B", "best_of": 3}, t["id"])
        r = post(url, {"do": "ros_go", "index": 0})
        self.assertEqual(r["ros"]["current"], 0)
        r = post(url, {"do": "control", "id": "ros.next"})
        self.assertEqual(r["ros"]["current"], 1)
        self.assertEqual(r["variables"]["ros_current"], r["ros"]["segments"][1]["title"])
        r = post(url, {"do": "control", "id": "ros.prev"})
        self.assertEqual(r["ros"]["current"], 0)
        post(url, {"do": "control", "id": "ros.reset"})
        self.shell.ros.delete_template(t["id"])
        # Mistakes are refused, with why.
        for bad in ({"do": "control", "id": "val.nope"}, {"do": "control", "id": "part.engine", "mode": "off"},
                    {"do": "nothing"}, {"do": "control", "id": "val.demo", "mode": "maybe"}):
            with self.assertRaises(urllib.error.HTTPError) as e:
                post(url, bad)
            self.assertEqual(e.exception.code, 400, bad)
        self.assertEqual(P.BY_KEY["engine"].status, "on")
        # The app's own port answers the same (Companion on a HUD PC without the engine).
        _, body = get(f"http://127.0.0.1:{self.port}/api/companion")
        self.assertIn("val.tech_pause", json.loads(body)["controls"])

    def test_switch_a_part_off_and_on(self):
        state = post(f"http://127.0.0.1:{self.port}/api/part", {"key": "ow", "on": False})
        self.assertFalse(state["settings"]["parts"]["ow"])
        deadline = time.monotonic() + 15
        while P.BY_KEY["ow"].status != "off" and time.monotonic() < deadline:
            time.sleep(0.1)
        self.assertEqual(P.BY_KEY["ow"].status, "off")
        with self.assertRaises(OSError):
            get("http://127.0.0.1:8785/control", timeout=2)
        post(f"http://127.0.0.1:{self.port}/api/part", {"key": "ow", "on": True})
        deadline = time.monotonic() + 30
        while P.BY_KEY["ow"].status != "on" and time.monotonic() < deadline:
            time.sleep(0.1)
        self.assertEqual(P.BY_KEY["ow"].status, "on", P.BY_KEY["ow"].error)
        status, _ = get("http://127.0.0.1:8785/control")
        self.assertEqual(status, 200)


if __name__ == "__main__":
    unittest.main()
