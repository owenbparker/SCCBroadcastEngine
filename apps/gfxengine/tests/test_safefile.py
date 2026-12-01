"""Empty or broken saved files (a power cut while saving) never stop the
engine from starting, and nothing in them is lost: they're set aside and the
newest good copy is put back."""

import json
import os
import shutil
import tempfile
import unittest

from gfxengine import safefile
from gfxengine.config import Settings
from gfxengine.project import Workspace
from gfxengine.teams import Teams
from gfxengine.workspaces import Workspaces


class SafeFileTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self._env = os.environ.pop("SCCBE_DATA", None)

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)
        os.environ.pop("SCCBE_DATA", None)
        if self._env is not None:
            os.environ["SCCBE_DATA"] = self._env

    def ws(self, wid="show"):
        folder = os.path.join(self.dir, "workspaces", wid)
        os.makedirs(folder, exist_ok=True)
        return folder

    def test_empty_project_opens(self):
        folder = self.ws()
        open(os.path.join(folder, "project.json"), "w").close()      # (what a power cut leaves)
        ws = Workspace(folder)
        self.assertEqual(ws.get()["compositions"], [])
        self.assertTrue(any(n.startswith("project.json.broken-") for n in os.listdir(folder)))

    def test_zero_bytes_project_opens(self):
        folder = self.ws()
        with open(os.path.join(folder, "project.json"), "wb") as f:
            f.write(b"\x00" * 4096)
        Workspace(folder)

    def test_put_back_from_bak(self):
        folder = self.ws()
        path = os.path.join(folder, "project.json")
        safefile.write_json(path, {"name": "Finals", "compositions": [{"id": "c1", "name": "Bug", "layers": []}]})
        Workspace(folder)                    # (read fine: project.json.bak kept)
        with open(path, "w") as f:
            f.write("{\"name\": \"Fin")      # (half written)
        ws = Workspace(folder)
        self.assertEqual(ws.get()["name"], "Finals")
        self.assertEqual(ws.get()["compositions"][0]["id"], "c1")
        with open(path) as f:
            self.assertEqual(json.load(f)["name"], "Finals")   # (and back on disk)

    def test_put_back_from_data_backups(self):
        os.environ["SCCBE_DATA"] = self.dir
        folder = self.ws()
        back = os.path.join(self.dir, "_backups", "2026-11-30_120000-before-1.0.300", "workspaces", "show")
        os.makedirs(back)
        safefile.write_json(os.path.join(back, "project.json"), {"name": "Saved", "compositions": []})
        open(os.path.join(folder, "project.json"), "w").close()
        self.assertEqual(Workspace(folder).get()["name"], "Saved")

    def test_settings_and_list(self):
        path = os.path.join(self.dir, "settings.json")
        open(path, "w").close()
        self.assertTrue(Settings(path).get()["http_port"])
        folder = self.ws("broken")
        open(os.path.join(folder, "project.json"), "w").close()
        listed = Workspaces(os.path.join(self.dir, "workspaces")).list()
        self.assertEqual([w["id"] for w in listed], ["broken"])     # (still listed, not hidden)

    def test_broken_workspace_never_written_over(self):
        folder = self.ws("broken")
        with open(os.path.join(folder, "project.json"), "w") as f:
            f.write("{\"compositions\": [ {\"id\"")
        wss = Workspaces(os.path.join(self.dir, "workspaces"))
        with self.assertRaises(ValueError):
            wss.rename("broken", "New name")
        with open(os.path.join(folder, "project.json")) as f:
            self.assertIn("compositions", f.read())

    def test_teams_csv_with_zero_bytes(self):
        lib = os.path.join(self.dir, "library")
        os.makedirs(lib)
        t = Teams(lib)
        t.save([{"name": "Saints", "short": "SNT"}])
        Teams(lib)                                    # (read fine: teams.csv.bak kept)
        with open(os.path.join(lib, "teams.csv"), "wb") as f:
            f.write(b"\x00" * 100)
        self.assertEqual([x["name"] for x in Teams(lib).list()], ["Saints"])


if __name__ == "__main__":
    unittest.main()
