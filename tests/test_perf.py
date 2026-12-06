"""Settings > Performance (sccbe/perfmon.py, scc_shared/perf.py) and
VALORANT as its own program by default (Settings: "Own program")."""

import json
import os
import shutil
import tempfile
import threading
import time
import unittest
from unittest import mock

from scc_shared import perf
from sccbe import config
from sccbe import parts as P


class StatsTests(unittest.TestCase):
    def test_rolling_numbers(self):
        st = perf.Stats(window=10)
        for i, ms in enumerate([1, 2, 3, 4, 100]):
            st.add(ms, now=100 + i)
        s = st.summary(now=105)
        self.assertEqual((s["count"], s["max"], s["p50"]), (5, 100.0, 3.0))
        self.assertAlmostEqual(s["avg"], 22.0)
        # (older than the window: gone)
        self.assertEqual(st.summary(now=200)["count"], 0)

    def test_timers(self):
        t = perf.timers("test.group")
        with t.time("stage"):
            time.sleep(0.01)
        t.add("stage", 5)
        s = t.summary()["stage"]
        self.assertEqual(s["count"], 2)
        self.assertGreaterEqual(s["max"], 9)
        self.assertIn("test.group", perf.report(looking=False)["timers"])

    def test_probe_only_while_looked_at(self):
        probe = perf.StallProbe()
        self.assertFalse(probe.running)
        with mock.patch.object(perf, "WATCH_FOR", 0.3):
            probe.keep_running()
            time.sleep(0.15)
            self.assertTrue(probe.running)
            self.assertGreater(probe.summary()["count"], 2)
            time.sleep(0.5)
        self.assertFalse(probe.running)   # (stopped by itself)

    def test_probe_sees_the_lock_held(self):
        probe = perf.StallProbe()
        probe.keep_running()

        def hog():
            end = time.perf_counter() + 0.25
            x = 0
            while time.perf_counter() < end:   # (pure Python: holds the GIL in long slices)
                x += 1
        sw = __import__("sys").getswitchinterval()
        __import__("sys").setswitchinterval(0.1)
        try:
            th = threading.Thread(target=hog)
            th.start()
            th.join()
        finally:
            __import__("sys").setswitchinterval(sw)
        time.sleep(0.05)
        self.assertGreater(probe.summary()["max"], 30)

    def test_frame_reports(self):
        r = perf.frame_report("val", {"page": "/scc2027/index.html", "fps": "59.9", "long_frames": 3, "worst_ms": 70,
                                      "seconds": 5, "hidden": False, "width": 1920, "height": 1080}, "10.0.0.9")
        self.assertIn("watch", r)
        mine = [f for f in perf.frames("val") if f["client"] == "10.0.0.9"]
        self.assertEqual(mine[0]["fps"], 59.9)
        self.assertEqual(mine[0]["long_frames"], 3)
        self.assertEqual(perf.frames("nobody"), [])
        with self.assertRaises(ValueError):
            perf.frame_report("val", ["no"])

    def test_threads_by_name(self):
        ev = threading.Event()
        th = threading.Thread(target=ev.wait, name="named-for-the-test", daemon=True)
        th.start()
        try:
            self.assertIn("named-for-the-test", [t["name"] for t in perf.threads()])
        finally:
            ev.set()


class Shellish:
    def __init__(self, parts):
        self.parts = parts


class MonitorTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_sample(self):
        from sccbe import perfmon
        m = perfmon.Monitor(Shellish([]), self.tmp)
        s = m.sample()
        for key in ("programs", "threads", "stalls", "timers", "pages", "recording", "psutil", "cpus"):
            self.assertIn(key, s)
        self.assertEqual(s["stalls"][0]["program"], "SCC Broadcast Engine")
        self.assertTrue(perf.probe.running)
        if s["psutil"]:
            self.assertEqual(s["programs"][0]["label"], "SCC Broadcast Engine")
            time.sleep(0.6)
            again = m.sample()
            self.assertIsNotNone(again["programs"][0]["cpu"])   # (since the last look)
        json.dumps(s)   # (all of it goes to the page)

    def test_without_psutil(self):
        from sccbe import perfmon
        with mock.patch.object(perfmon, "psutil", None):
            s = perfmon.Monitor(Shellish([]), self.tmp).sample()
        self.assertFalse(s["psutil"])
        self.assertEqual(s["programs"], [])
        self.assertTrue(s["stalls"])   # (the rest still shows)

    def test_recording_saved(self):
        from sccbe import perfmon
        m = perfmon.Monitor(Shellish([]), os.path.join(self.tmp, "shell", "perf"))
        info = m.record(seconds=2)
        self.assertTrue(info["on"])
        self.assertTrue(m.record()["on"])   # (one at a time)
        end = time.monotonic() + 10
        while m.recording and time.monotonic() < end:
            time.sleep(0.1)
        self.assertIsNone(m.recording)
        self.assertTrue(os.path.basename(m.last_file).startswith("perf-"))
        with open(m.last_file, encoding="utf-8") as f:
            doc = json.load(f)
        self.assertGreaterEqual(len(doc["samples"]), 2)
        self.assertIn("summary", doc)

    def test_summary(self):
        from sccbe import perfmon
        s = perfmon.summarise([{"programs": [{"label": "A", "cpu": 10, "ram_mb": 100}], "stalls": [{"program": "A", "max": 5}]},
                               {"programs": [{"label": "A", "cpu": 30, "ram_mb": 120}], "stalls": [{"program": "A", "max": 80}]}])
        self.assertEqual(s["programs"]["A"], {"cpu_avg": 20.0, "cpu_max": 30, "ram_avg_mb": 110.0, "ram_max_mb": 120})
        self.assertEqual(s["worst_stall_ms"], {"A": 80})


class OwnProgramTests(unittest.TestCase):
    """VALORANT runs as its own program by default, new installs and old ones
    (whose settings file has no such setting), and can be switched back."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def shell(self, saved=None):
        from sccbe.app import Shell
        path = os.path.join(self.tmp, "settings.json")
        if saved is not None:
            with open(path, "w", encoding="utf-8") as f:
                json.dump(saved, f)
        sh = Shell.__new__(Shell)   # (only its settings: a whole Shell hooks itself into the GFX Engine's workspace sharing)
        sh.settings = config.Settings(path)
        sh.windows = None
        return sh

    def test_new_install(self):
        sh = self.shell()
        self.assertTrue(sh._separate(P.BY_KEY["val"]))
        self.assertFalse(sh._separate(P.BY_KEY["lol"]))
        self.assertFalse(sh._separate(P.BY_KEY["engine"]))

    def test_existing_settings_keep_everything(self):
        saved = {"setup_done": True, "role": "hud", "name": "Owen", "separate_huds": False,
                 "parts": {"engine": False, "val": True, "lol": True}, "control_pc": "http://10.0.0.5:8782",
                 "other_networks": ["10.230.2.0/24"], "something_newer": {"kept": 1}}
        sh = self.shell(saved)
        s = sh.settings.get()
        for k, v in saved.items():
            if k == "parts":
                for pk, pv in v.items():
                    self.assertEqual(s["parts"][pk], pv)
            else:
                self.assertEqual(s[k], v)
        self.assertTrue(sh._separate(P.BY_KEY["val"]))    # (on for an existing install too)
        self.assertFalse(sh._separate(P.BY_KEY["lol"]))

    def test_switched_off_stays_off(self):
        sh = self.shell({"setup_done": True, "own_program": {"val": False}})
        self.assertFalse(sh._separate(P.BY_KEY["val"]))
        sh = self.shell({"setup_done": True, "separate_huds": True, "own_program": {"val": False}})
        self.assertTrue(sh._separate(P.BY_KEY["val"]))    # (every game HUD on its own wins)
        self.assertTrue(sh._separate(P.BY_KEY["lol"]))

    def test_part_started_as_settings_say(self):
        sh = self.shell()
        seen = {}
        for key in ("val", "lol"):
            part = P.BY_KEY[key]
            part.start = lambda windows=None, separate=False, part=part: seen.__setitem__(part.key, separate)
        try:
            with mock.patch("sccbe.network.open_once"):
                sh._start_part(P.BY_KEY["val"])
                sh._start_part(P.BY_KEY["lol"])
        finally:
            for key in ("val", "lol"):
                del P.BY_KEY[key].start
        self.assertEqual(seen, {"val": True, "lol": False})


if __name__ == "__main__":
    unittest.main()
