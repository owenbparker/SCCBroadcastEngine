"""R6 stats from the R6 HUD: a scoreboard read off the screen has no KOST
("-"), and the team's KOST total says so too."""

import unittest

from gfxengine import stats


def fields(kost="-"):
    f = {"postgame": 1, "stats_final": 1, "left_wins": 1, "right_wins": 0}
    for side in ("left", "right"):
        for n in range(1, 6):
            k = f"{side}_p{n}"
            f.update({f"{k}_ign": f"{side}{n}", f"{k}_kills": 10, f"{k}_deaths": 6, f"{k}_assists": 2,
                      f"{k}_rounds": 12, f"{k}_eps": 101, f"{k}_kost": kost, f"{k}_kost_rounds": 0})
    return f


class R6Stats(unittest.TestCase):
    def test_scoreboard_without_kost(self):
        data = stats.read("r6", fields())
        self.assertEqual(data["left"]["players"][0]["name"], "left1")
        self.assertEqual(data["left"]["players"][0]["values"]["kost"], "-")
        self.assertEqual(stats._total("kost", data["left"]["players"], "r6"), "-")
        self.assertEqual(stats._total("kdl", data["left"]["players"], "r6"), "50-30")
        table = dict((r[0], r[1]) for r in stats.rows(dict(data, source="R6 HUD", at=0), live=False))
        self.assertEqual(table["Status"], "FINAL")
        self.assertEqual(table["Game"], "Rainbow Six Siege")

    def test_kost_known(self):
        f = fields("75%")
        for side in ("left", "right"):
            for n in range(1, 6):
                f[f"{side}_p{n}_kost_rounds"] = 9
        data = stats.read("r6", f)
        self.assertEqual(stats._total("kost", data["left"]["players"], "r6"), "75%")


if __name__ == "__main__":
    unittest.main()
