"""Observer client: each PC turns the player cams, side bars and scoreboard
on or off in its own HUD-on-the-game window (saved on that PC only)."""

import unittest

from valhud.overlay_window import OverlayWindow, hide_query


class FakeConfig:
    def __init__(self, data=None):
        self.data = dict(data or {})

    def get(self):
        return dict(self.data)

    def update(self, changes):
        for k, v in changes.items():
            if isinstance(v, dict) and isinstance(self.data.get(k), dict):
                self.data[k] = {**self.data[k], **v}
            else:
                self.data[k] = v


class FakeWindow:
    def __init__(self):
        self.loaded = []

    def load_url(self, url):
        self.loaded.append(url)


class ObserverPartsTest(unittest.TestCase):
    def test_all_shown_by_default(self):
        ow = OverlayWindow(FakeConfig(), 8788)
        self.assertEqual(ow.shown(), {"cams": True, "sides": True, "board": True})
        self.assertNotIn("hide=", ow._target())

    def test_hide_query(self):
        self.assertEqual(hide_query({"cams": True, "sides": True, "board": True}), "")
        self.assertEqual(hide_query({"cams": False, "sides": True, "board": False}), "&hide=cams,board")

    def test_toggle_saves_and_reloads_only_this_window(self):
        cfg = FakeConfig({"observer_url": "http://10.0.0.5:8778", "observer_show": {"cams": True, "sides": True, "board": True}})
        ow = OverlayWindow(cfg, 8788)
        ow.available = True
        ow.window = FakeWindow()
        ow.url, ow.secure_url = "http://10.0.0.5:8778", "https://10.0.0.5:8788"
        ow.set(None, show={"sides": False})
        self.assertEqual(cfg.data["observer_show"], {"cams": True, "sides": False, "board": True})
        self.assertEqual(ow.window.loaded, ["https://10.0.0.5:8788/overlay?fit=1&hide=sides"])
        ow.set(None, show={"sides": False})   # no change: no reload
        self.assertEqual(len(ow.window.loaded), 1)
        ow.set(None, show={"board": False, "cams": False, "junk": False})
        self.assertNotIn("junk", cfg.data["observer_show"])
        self.assertTrue(ow.window.loaded[-1].endswith("&hide=cams,sides,board"))
        self.assertIsNotNone(ow.window)   # (open=None leaves the window as it is)

    def test_saved_without_the_desktop_app(self):
        cfg = FakeConfig()
        ow = OverlayWindow(cfg, 8788)
        ow.available = False
        ow.set(None, show={"cams": False})
        self.assertEqual(ow.shown()["cams"], False)
        with self.assertRaises(ValueError):
            ow.set(True)


if __name__ == "__main__":
    unittest.main()
