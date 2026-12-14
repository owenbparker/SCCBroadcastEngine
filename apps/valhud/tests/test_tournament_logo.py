"""The GFX Engine's Global tournament logo comes into the VAL HUD (the SCC
2027 drop-down box under the top bar shows it under the event text)."""
import os
import tempfile
import unittest
from unittest import mock

from valhud.config import Config

PNG = b"\x89PNG\r\n\x1a\n" + b"\0" * 32


def make_app(tmp):
    from valhud.app import HudApp
    c = Config(os.path.join(tmp, "config.json"))
    c.update({"output_dir": os.path.join(tmp, "out")})
    app = HudApp(c)
    app.riot.stop()
    return app


class TournamentLogoTests(unittest.TestCase):
    def test_logo_saved_kept_and_cleared(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch("valhud.app.LOGO_DIR", tmp):
            app = make_app(tmp)
            fetched = []

            def fetch(u):
                fetched.append(u)
                return PNG
            g = {"left": {"name": "Saints"}, "tournament_logo_url": "http://pc/assets/t.png"}
            app._engine_apply_global(g, fetch)
            logo = app.config.get()["tournament_logo"]
            self.assertTrue(logo.startswith("assets/logos/engine-tournament-") and logo.endswith(".png"))
            self.assertTrue(os.path.isfile(os.path.join(tmp, logo.rsplit("/", 1)[1])))
            app._engine_apply_global(g, fetch)   # (same logo: not fetched again)
            self.assertEqual(len(fetched), 1)
            app._engine_apply_global(dict(g, tournament_logo_url="http://pc/assets/u.png"), fetch)
            self.assertNotEqual(app.config.get()["tournament_logo"], logo)   # (a new file: no stale cached picture)
            app._engine_apply_global(dict(g, tournament_logo_url=""), fetch)
            self.assertEqual(app.config.get()["tournament_logo"], "")

    def test_wide_logo_preferred(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch("valhud.app.LOGO_DIR", tmp):
            app = make_app(tmp)
            fetched = []
            app._engine_apply_global({"left": {"name": "Saints"}, "tournament_logo_url": "http://pc/sq.png",
                                      "tournament_logo_wide_url": "http://pc/wide.png"}, lambda u: fetched.append(u) or PNG)
            self.assertEqual(fetched, ["http://pc/wide.png"])

    def test_older_engine_leaves_it(self):
        with tempfile.TemporaryDirectory() as tmp:
            app = make_app(tmp)
            app.config.update({"tournament_logo": "assets/logos/x.png"})
            app._engine_apply_global({"left": {"name": "Saints"}}, lambda u: PNG)
            self.assertEqual(app.config.get()["tournament_logo"], "assets/logos/x.png")


if __name__ == "__main__":
    unittest.main()
