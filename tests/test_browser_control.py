"""Browser control (scc_shared/remoteaccess.py): a browser on another device
controls a game HUD with this PC's browser code; without it, it can't change
anything. And the PC's page on port 8771 (sccbe/rosnet.py)."""

import json
import os
import shutil
import socket
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from urllib.parse import urlparse

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
for _d in ("owhud", "hudbuilder"):
    sys.path.insert(0, os.path.join(ROOT, "apps", _d))

from scc_shared import remoteaccess as ra  # noqa: E402


def lan_address():
    """This PC's address on its network (not 127.0.0.1), or None."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("10.255.255.255", 1))
            ip = s.getsockname()[0]
    except OSError:
        return None
    return None if ip.startswith("127.") else ip


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


OPEN = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())


def call(url, body=None, headers=None, form=False):
    """(status, headers, body bytes): every status, no redirects followed, never a proxy."""
    data = None
    hdrs = dict(headers or {})
    if body is not None:
        if form:
            from urllib.parse import urlencode
            data = urlencode(body).encode()
            hdrs.setdefault("Content-Type", "application/x-www-form-urlencoded")
        else:
            data = json.dumps(body).encode()
            hdrs.setdefault("Content-Type", "application/json")
    req = urllib.request.Request(url, data=data, headers=hdrs, method="POST" if body is not None else "GET")
    try:
        with OPEN.open(req, timeout=5) as r:
            return r.status, r.headers, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.headers, e.read()


class CodeTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.file = os.path.join(self.dir, "shell", ra.FILE)
        ra._fails.clear()

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)
        ra._fails.clear()

    def test_codes_are_long_random_and_easy_to_read(self):
        codes = {ra.new_code() for _ in range(200)}
        self.assertEqual(len(codes), 200)
        for c in codes:
            self.assertEqual(len(c), 8)
            self.assertFalse(set(c) & set("01OI"))
        self.assertEqual(ra.norm(" abcd-efgh "), "ABCDEFGH")
        self.assertEqual(ra.pretty("ABCDEFGH"), "ABCD-EFGH")

    def test_off_until_switched_on_and_a_new_code_signs_out(self):
        self.assertEqual(ra.load(self.file), {"on": False, "code": ""})
        s = ra.save(on=True, where=self.file)
        self.assertTrue(s["on"])
        self.assertEqual(len(s["code"]), 8)
        again = ra.save(on=True, where=self.file)
        self.assertEqual(again["code"], s["code"])          # (switching on again keeps it)
        new = ra.save(renew=True, where=self.file)
        self.assertNotEqual(new["code"], s["code"])
        self.assertNotEqual(ra.token(new["code"]), ra.token(s["code"]))
        self.assertNotIn(new["code"], ra.token(new["code"]))  # (the cookie isn't the code)

    def test_wrong_codes_lock_that_device_out(self):
        s = {"on": True, "code": "ABCDEFGH"}
        for _ in range(ra.TRIES):
            self.assertEqual(ra.try_code("10.0.0.9", "WRONGCDE", s), "wrong")
        self.assertEqual(ra.try_code("10.0.0.9", "ABCD-EFGH", s), "wait")   # (even the right one, for now)
        self.assertEqual(ra.try_code("10.0.0.10", "abcd-efgh", s), "ok")    # (another device isn't)
        self.assertEqual(ra.try_code("10.0.0.10", "ABCDEFGH", {"on": False, "code": "ABCDEFGH"}), "off")

    def test_next_stays_on_this_server(self):
        self.assertEqual(ra.safe_next("/control?x=1"), "/control?x=1")
        for bad in ("//evil.example/", "http://evil.example/", "/\\evil", "javascript:alert(1)", "", None):
            self.assertEqual(ra.safe_next(bad), "/")


@unittest.skipUnless(lan_address(), "needs a network address besides 127.0.0.1")
class HudTests(unittest.TestCase):
    """The Overwatch HUD, reached at this PC's network address (another PC, as far as it can tell)."""
    PORT = 8793

    @classmethod
    def setUpClass(cls):
        cls.dir = tempfile.mkdtemp()
        ra.OVERRIDE = os.path.join(cls.dir, "shell", ra.FILE)
        cls.settings = ra.save(on=True)
        from owhud.app import HudApp, start
        from owhud.config import Config
        config = Config(os.path.join(cls.dir, "config.json"))
        config.update({"http_port": cls.PORT})
        cls.app = HudApp(config)
        cls.app.updater.check_in_background = lambda: None
        cls.app.heroes.fetch_missing = lambda: None
        start(cls.app)
        cls.lan = f"http://{lan_address()}:{cls.PORT}"
        cls.local = f"http://127.0.0.1:{cls.PORT}"

    @classmethod
    def tearDownClass(cls):
        cls.app.stop()
        ra.OVERRIDE = None
        shutil.rmtree(cls.dir, ignore_errors=True)

    def setUp(self):
        ra._fails.clear()
        self.settings = ra.save(on=True)

    def login(self):
        status, headers, _ = call(self.lan + ra.LOGIN, {"code": ra.pretty(self.settings["code"]).lower(), "next": "/control"}, form=True)
        self.assertEqual(status, 303)
        self.assertEqual(headers["Location"], "/control")
        cookie = headers["Set-Cookie"]
        self.assertIn("HttpOnly", cookie)
        self.assertIn("SameSite=Strict", cookie)
        return {"Cookie": cookie.split(";")[0]}

    def test_without_the_code_nothing_changes(self):
        status, headers, _ = call(self.lan + "/control")
        self.assertEqual(status, 302)
        self.assertTrue(headers["Location"].startswith(ra.LOGIN + "?next=%2Fcontrol"))
        status, _, body = call(self.lan + ra.LOGIN + "?next=/control")
        self.assertEqual(status, 200)
        self.assertIn(b"Browser code", body)
        # ("Let other PCs on the network read the HUD" is off: nothing else either)
        self.assertEqual(call(self.lan + "/api/state")[0], 403)
        self.assertEqual(call(self.lan + "/api/config", {"left": {"name": "HACKED"}})[0], 403)
        self.assertEqual(call(self.lan + ra.LOGIN, {"code": "WRONG-CODE", "next": "/control"}, form=True)[0], 401)
        self.assertEqual(call(self.lan + "/api/state", headers={"Cookie": f"{ra.COOKIE}=forged"})[0], 403)
        self.assertNotEqual(self.app.config.get()["left"]["name"], "HACKED")
        # This PC itself: as always.
        self.assertEqual(call(self.local + "/control")[0], 200)

    def test_with_the_code_the_browser_controls_the_hud(self):
        cookie = self.login()
        status, _, body = call(self.lan + "/control", headers=cookie)
        self.assertEqual(status, 200)
        self.assertIn(b"Overwatch HUD", body)
        status, _, body = call(self.lan + "/api/config", {"left": {"name": "From the tablet"}},
                               headers=dict(cookie, Origin=self.lan))
        self.assertEqual(status, 200, body)
        self.assertEqual(self.app.config.get()["left"]["name"], "From the tablet")
        # Another site, in that same browser: no.
        status, _, _ = call(self.lan + "/api/config", {"left": {"name": "evil"}}, headers=dict(cookie, Origin="http://evil.example"))
        self.assertEqual(status, 403)
        self.assertEqual(self.app.config.get()["left"]["name"], "From the tablet")
        # The browser never switches this PC's client (GFX Controller / Observer Client).
        call(self.local + "/api/role", {"role": "gfx"})
        call(self.lan + "/api/role", {"role": None}, headers=cookie)
        self.assertEqual(self.app.role, "gfx")
        # A new code signs it out.
        self.settings = ra.save(renew=True)
        self.assertEqual(call(self.lan + "/control", headers=cookie)[0], 302)
        self.assertEqual(call(self.lan + "/api/config", {"left": {"name": "x"}}, headers=cookie)[0], 403)

    def test_switched_off_the_hud_stops_listening_on_the_network(self):
        ra.save(on=False)
        deadline = time.time() + 8
        refused = False
        while time.time() < deadline and not refused:
            try:
                call(self.lan + "/api/state")
            except (urllib.error.URLError, ConnectionError, OSError):
                refused = True
            time.sleep(0.3)
        self.assertTrue(refused, "still listening on the network")
        self.assertEqual(call(self.local + "/api/state")[0], 200)
        ra.save(on=True)
        deadline = time.time() + 8
        while time.time() < deadline:
            try:
                if call(self.lan + "/control")[0] == 302:
                    break
            except (urllib.error.URLError, OSError):
                time.sleep(0.3)
        self.assertEqual(call(self.lan + "/control")[0], 302)


@unittest.skipUnless(lan_address(), "needs a network address besides 127.0.0.1")
class PcPageTests(unittest.TestCase):
    """http://<pc>:8771/ (here another port): the code, then this PC's HUDs."""
    PORT = 8792

    @classmethod
    def setUpClass(cls):
        cls.dir = tempfile.mkdtemp()
        ra.OVERRIDE = os.path.join(cls.dir, "shell", ra.FILE)
        from sccbe import rosnet

        class Ros:
            data = {"templates": []}
        cls.httpd = rosnet.start(Ros(), port=cls.PORT, huds=lambda: [
            {"key": "val", "title": "VALORANT", "port": 8778, "role": "gfx", "path": "/control"},
            {"key": "ow", "title": "Overwatch", "port": 8785, "role": "observer", "path": "/observer"}])
        cls.base = f"http://{lan_address()}:{cls.PORT}"

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        ra.OVERRIDE = None
        shutil.rmtree(cls.dir, ignore_errors=True)

    def test_code_then_the_huds(self):
        ra._fails.clear()
        ra.save(on=False)
        self.assertEqual(call(self.base + "/")[0], 403)
        s = ra.save(on=True)
        status, _, body = call(self.base + "/")
        self.assertEqual(status, 200)
        self.assertIn(b"Browser code", body)
        self.assertNotIn(b"VALORANT", body)
        status, headers, _ = call(self.base + ra.LOGIN, {"code": s["code"], "next": "/"}, form=True)
        self.assertEqual(status, 303)
        cookie = {"Cookie": headers["Set-Cookie"].split(";")[0]}
        status, _, body = call(self.base + "/", headers=cookie)
        host = urlparse(self.base).hostname
        self.assertIn(f"http://{host}:8778/control".encode(), body)
        self.assertIn(f"http://{host}:8785/observer".encode(), body)
        # (run of show templates between PCs: as before)
        self.assertEqual(json.loads(call(self.base + "/api/ros/hello")[2])["app"], "scc-broadcast-engine")


if __name__ == "__main__":
    unittest.main()
