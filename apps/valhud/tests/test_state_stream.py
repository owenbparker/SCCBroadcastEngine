"""The overlay pages follow the state pushed by the app (/api/state/stream)
instead of asking for it four times a second; /api/state stays as it was
(vMix and other users). Streams end when the page goes and when the app
stops. Also GET /api/perf and POST /api/perf/frame (Settings > Performance)."""

import json
import os
import tempfile
import threading
import time
import unittest
import urllib.request

from valhud.config import Config

PORT = 8797


def read_event(resp, timeout=5):
    """The next data: line of a server-sent event stream, as JSON."""
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        line = resp.readline()
        if not line:
            raise EOFError("stream ended")
        if line.startswith(b"data: "):
            return json.loads(line[6:])
    raise TimeoutError


class StreamTests(unittest.TestCase):
    def setUp(self):
        from valhud.app import HudApp, start
        self.tmp = tempfile.TemporaryDirectory()
        cfg = Config(os.path.join(self.tmp.name, "config.json"))
        cfg.update({"http_port": PORT, "https_port": 0, "output_dir": os.path.join(self.tmp.name, "out")})
        self.app = HudApp(cfg)
        self.app.updater.check_in_background = lambda: None
        start(self.app)
        self.stopped = False

    def tearDown(self):
        if not self.stopped:
            self.app.stop()
        self.tmp.cleanup()

    def post(self, path, body):
        req = urllib.request.Request(f"http://127.0.0.1:{PORT}{path}", json.dumps(body).encode(),
                                     {"Content-Type": "application/json"})
        return json.loads(urllib.request.urlopen(req, timeout=5).read())

    def test_stream_sends_the_state_and_its_changes(self):
        resp = urllib.request.urlopen(f"http://127.0.0.1:{PORT}/api/state/stream", timeout=10)
        self.assertEqual(resp.headers["Content-Type"], "text/event-stream")
        first = read_event(resp)
        plain = json.loads(urllib.request.urlopen(f"http://127.0.0.1:{PORT}/api/state", timeout=5).read())
        # (the same state as /api/state, which keeps every key it had)
        self.assertEqual(set(first), set(plain))
        for key in ("game", "fields", "updated_at", "config", "output_dir", "app", "cams", "agent_select",
                    "auto_sides", "map_bans"):
            self.assertIn(key, plain)
        self.post("/api/ingest", {"source": "test", "match": {"map": "Bind", "round": 3},
                                  "players": [{"team": "left", "slot": 1, "agent": "Jett", "credits": 4200}]})
        t0 = time.monotonic()
        for _ in range(20):
            s = read_event(resp)
            if s["game"]["match"].get("map") == "Bind":
                break
        else:
            self.fail("the change never came")
        self.assertLess(time.monotonic() - t0, 2.0)
        resp.close()

    def test_unchanged_state_is_not_sent_again_and_again(self):
        resp = urllib.request.urlopen(f"http://127.0.0.1:{PORT}/api/state/stream", timeout=10)
        read_event(resp)
        # (the state's made again four times a second; nothing in it changes)
        got = []

        def count():
            try:
                for line in resp:
                    if line.startswith(b"data: "):
                        got.append(time.monotonic())
            except (OSError, ValueError):
                pass
        threading.Thread(target=count, daemon=True).start()
        time.sleep(2.0)
        self.assertLessEqual(len(got), 1)
        resp.close()

    def test_stream_ends_when_the_app_stops(self):
        resp = urllib.request.urlopen(f"http://127.0.0.1:{PORT}/api/state/stream", timeout=10)
        read_event(resp)
        before = threading.active_count()
        self.app.stop()
        self.stopped = True
        t0 = time.monotonic()
        while time.monotonic() - t0 < 5:
            try:
                if not resp.readline():
                    break
            except OSError:
                break
        self.assertLess(time.monotonic() - t0, 3.0)
        time.sleep(0.3)
        self.assertLessEqual(threading.active_count(), before)

    def test_stream_thread_ends_when_the_page_goes(self):
        resp = urllib.request.urlopen(f"http://127.0.0.1:{PORT}/api/state/stream", timeout=10)
        read_event(resp)
        before = threading.active_count()
        resp.close()
        self.app.STREAM_AGAIN = 0.2   # (a page that's gone is noticed at the next send)
        t0 = time.monotonic()
        while threading.active_count() >= before and time.monotonic() - t0 < 5:
            time.sleep(0.1)
        self.assertLess(threading.active_count(), before)

    def test_perf(self):
        r = self.post("/api/perf/frame", {"page": "/scc2027/index.html", "fps": 59.6, "long_frames": 2, "worst_ms": 80})
        self.assertIn("watch", r)
        perf = json.loads(urllib.request.urlopen(f"http://127.0.0.1:{PORT}/api/perf", timeout=5).read())
        self.assertEqual(perf["pid"], os.getpid())
        self.assertTrue(any(f["page"] == "/scc2027/index.html" and f["long_frames"] == 2 for f in perf["frames"]))
        self.assertIn("stall", perf)
        self.assertTrue(perf["stall"]["running"])   # (asked for: the probe's on)
        self.assertTrue(any(t["name"] for t in perf["threads"]))
        state = json.loads(urllib.request.urlopen(f"http://127.0.0.1:{PORT}/api/state", timeout=5).read())
        self.assertTrue(state["app"]["perf_watch"])
        with self.assertRaises(urllib.error.HTTPError):
            self.post("/api/perf/frame", ["not", "an", "object"])

    def test_pages_use_the_stream(self):
        for page in ("/scc2027/index.html", "/hud/Console.html", "/scoreboard/Console.html", "/select/Console.html",
                     "/agent-select-champions.html"):
            body = urllib.request.urlopen(f"http://127.0.0.1:{PORT}{page}", timeout=5).read()
            self.assertIn(b"/statefeed.js", body, page)
        js = urllib.request.urlopen(f"http://127.0.0.1:{PORT}/statefeed.js", timeout=5).read()
        self.assertIn(b"/api/state/stream", js)
        self.assertIn(b"/api/state\"", js)   # (the fallback)


if __name__ == "__main__":
    unittest.main()
