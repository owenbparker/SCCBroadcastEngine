"""The "Map Pick-Ban (New)" SCC graphic (tools/build_map_pickban.py, from owen's
Map Pick-Ban new.fig): one group per map's pod, each flying in from below the
screen as one piece at its own time; the other map bans graphics untouched."""

import json
import os
import re
import unittest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STARTER = os.path.join(HERE, "starter")


class MapPickBanTests(unittest.TestCase):
    def setUp(self):
        with open(os.path.join(STARTER, "project.json"), encoding="utf-8") as f:
            self.project = json.load(f)
        self.comp = next(c for c in self.project["compositions"] if c["name"] == "Map Pick-Ban (New)")

    def test_pods_fly_in_one_by_one(self):
        pods = {}
        for l in self.comp["layers"]:
            self.assertTrue(l.get("group"), l["name"])
            pods.setdefault(l["group"], []).append(l)
        self.assertEqual(len(pods), 7)
        starts = []
        for g, layers in pods.items():
            ins = {(l["anim"]["in"]["type"], l["anim"]["in"]["dur"], l["anim"]["in"]["delay"]) for l in layers}
            self.assertEqual(len(ins), 1, g)             # (the pod moves as one piece)
            kind, dur, delay = ins.pop()
            self.assertEqual(kind, "fly-up")
            starts.append((min(l["x"] for l in layers), delay))
        starts.sort()
        self.assertEqual([d for _, d in starts], sorted(d for _, d in starts))   # left to right, one after another
        self.assertEqual(len({d for _, d in starts}), 7)

    def test_fields_and_files(self):
        fields = {l["field"] for l in self.comp["layers"] if l.get("field")}
        for n in range(1, 8):
            for f in ("Map {}", "Map {} action", "Map {} picture"):
                self.assertIn(f.format(n), fields)
        self.assertIn("Map 3 side", fields)
        for l in self.comp["layers"]:
            for key in ("src", "mask"):
                if isinstance(l.get(key), str) and l[key].startswith("assets/"):
                    self.assertTrue(os.path.isfile(os.path.join(STARTER, l[key])), l[key])
        self.assertIn("Map Pick-Ban (New)", self.project["pack_new"])
        self.assertEqual(len(self.project["pack_history"]["Map Pick-Ban (New)"]), 1)

    def test_runtime_knows_fly_in(self):
        with open(os.path.join(HERE, "web", "runtime.js"), encoding="utf-8") as f:
            js = f.read()
        for t in ("fly-up", "fly-down", "fly-left", "fly-right"):
            self.assertRegex(js, r'case "%s"' % re.escape(t))
            self.assertIn(f'"{t}"', js.split("GFX.animTypes")[1].split(";")[0])


if __name__ == "__main__":
    unittest.main()
