import copy
import csv
import os
import tempfile
import time
import unittest

from rlhud import csvexport
from rlhud.config import Config
from rlhud.csvexport import CsvExport
from rlhud.game import GameState


def update(guid="G1", blue=0, orange=0, a=None, b=None, c=None):
    """An UpdateState: DRALII (blue), ATOMIC (orange) and maybe a third player."""
    players = [dict({"Name": "DRALII", "PrimaryId": "Epic|1", "Shortcut": 1, "TeamNum": 0, "Score": 100, "Goals": blue,
                     "Shots": 2, "Assists": 0, "Saves": 1, "Touches": 10, "Demos": 1}, **(a or {})),
               dict({"Name": "ATOMIC", "PrimaryId": "Steam|2", "Shortcut": 4, "TeamNum": 1, "Score": 80, "Goals": orange,
                     "Shots": 1, "Assists": 0, "Saves": 2, "Touches": 8, "Demos": 0}, **(b or {}))]
    if c:
        players.append(c)
    return {"MatchGuid": guid, "Players": players,
            "Game": {"Teams": [{"Name": "BLUE", "TeamNum": 0, "Score": blue}, {"Name": "ORANGE", "TeamNum": 1, "Score": orange}],
                     "TimeSeconds": 120, "bOvertime": False, "Arena": "Stadium_P"}}


def read(path):
    with open(path, encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


class Harness:
    def __init__(self, tmp, now):
        self.tmp, self.clock = tmp, now
        self.config = Config(os.path.join(tmp, "config.json"))
        self.config.update({"csv_export": {"folder": os.path.join(tmp, "out")},
                            "left": {"name": "SAINTS"}, "right": {"name": "FUEL / X"}})
        self.state = GameState()
        self.csv = CsvExport(self.config, tmp, clock=lambda: self.clock[0])

    def send(self, event, data=None):
        data = data or {}
        self.state.apply(event, copy.deepcopy(data))
        self.csv.feed(event, data, self.state)
        self.clock[0] += 1   # (past the quarter-second write limit)


class CsvExportTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.tmp = self.dir.name
        self.out = os.path.join(self.tmp, "out")
        self.now = [time.mktime((2026, 12, 16, 20, 47, 0, 0, 0, -1))]
        self.h = Harness(self.tmp, self.now)

    def tearDown(self):
        for t in (self.h.csv._timer, self.h.csv._retry_timer):
            if t:
                t.cancel()
        self.dir.cleanup()

    def match_file(self):
        files = os.listdir(os.path.join(self.out, "Matches"))
        self.assertEqual(len(files), 1, files)
        return os.path.join(self.out, "Matches", files[0])

    def test_live_and_match_files_update_as_the_game_sends(self):
        h = self.h
        h.send("MatchCreated")
        h.send("UpdateState", update())
        live = read(os.path.join(self.out, csvexport.LIVE_FILE))
        self.assertEqual([r["Player"] for r in live], ["DRALII", "ATOMIC"])
        self.assertEqual(live[0]["Team"], "SAINTS")
        self.assertEqual(live[1]["Team"], "FUEL / X")
        self.assertEqual(live[0]["Status"], "Live")
        self.assertEqual(live[0]["Shooting %"], "0.0")
        name = os.path.basename(self.match_file())
        self.assertIn("SAINTS vs FUEL  X", name)   # (no slash in a file name)
        self.assertTrue(name.startswith("2026-12-16 2047"))
        h.send("GoalScored", {"Scorer": {"Name": "DRALII", "TeamNum": 0}, "GoalSpeed": 101.4})
        h.send("UpdateState", update(blue=1))
        live = read(self.match_file())
        self.assertEqual(live[0]["Goals"], "1")
        self.assertEqual(live[0]["Shooting %"], "50.0")
        self.assertEqual(live[0]["Blue goals"], "1")
        goals = read(os.path.join(self.out, csvexport.ALL_GOALS))
        self.assertEqual(len(goals), 1)
        self.assertEqual((goals[0]["Scorer"], goals[0]["Team"], goals[0]["Goal #"], goals[0]["Clock"]), ("DRALII", "SAINTS", "1", "2:00"))
        self.assertFalse(os.path.exists(os.path.join(self.out, csvexport.ALL_MATCHES)))   # (only finished matches)

    def test_match_end_is_final_and_added_once(self):
        h = self.h
        h.send("MatchCreated")
        h.send("UpdateState", update(blue=2, orange=1))
        h.send("MatchEnded", {"WinnerTeamNum": 0})
        h.send("UpdateState", update(blue=2, orange=1))
        h.send("PodiumStart")
        h.send("MatchDestroyed")
        rows = read(self.match_file())
        self.assertEqual([r["Status"] for r in rows], ["Final", "Final"])
        self.assertEqual([r["Result"] for r in rows], ["Win", "Loss"])
        matches = read(os.path.join(self.out, csvexport.ALL_MATCHES))
        self.assertEqual(len(matches), 1)
        self.assertEqual((matches[0]["Winner"], matches[0]["Blue goals"], matches[0]["Orange goals"]), ("SAINTS", "2", "1"))
        self.assertEqual(matches[0]["Blue shots"], "2")
        self.assertEqual(len(read(os.path.join(self.out, csvexport.ALL_PLAYERS))), 2)
        # a restart on the end screen: nothing added twice
        h2 = Harness(self.tmp, self.now)
        h2.send("UpdateState", update(blue=2, orange=1))
        h2.send("MatchEnded", {"WinnerTeamNum": 0})
        self.assertEqual(len(read(os.path.join(self.out, csvexport.ALL_MATCHES))), 1)
        self.assertEqual(len(read(os.path.join(self.out, csvexport.ALL_PLAYERS))), 2)
        # the next match: a new file, added under the first
        h2.send("MatchCreated")
        h2.send("UpdateState", update(guid="G2", blue=0, orange=3))
        h2.send("MatchEnded", {"WinnerTeamNum": 1})
        self.assertEqual(len(os.listdir(os.path.join(self.out, "Matches"))), 2)
        matches = read(os.path.join(self.out, csvexport.ALL_MATCHES))
        self.assertEqual([m["Winner"] for m in matches], ["SAINTS", "FUEL / X"])
        self.assertEqual(len(read(os.path.join(self.out, csvexport.ALL_PLAYERS))), 4)

    def test_restart_mid_match_carries_on_and_keeps_players_who_left(self):
        h = self.h
        h.send("MatchCreated")
        third = {"Name": "ZEN", "PrimaryId": "Epic|3", "TeamNum": 1, "Score": 300, "Goals": 2, "Shots": 3, "Touches": 20}
        h.send("UpdateState", update(orange=2, c=third))
        h.send("GoalScored", {"Scorer": {"Name": "ZEN", "TeamNum": 1}})
        first = self.match_file()
        # the HUD restarts: ZEN has left meanwhile, and the same match carries on
        h2 = Harness(self.tmp, self.now)
        h2.send("UpdateState", update(orange=2))
        self.assertEqual(self.match_file(), first)
        rows = {r["Player"]: r for r in read(first)}
        self.assertEqual(set(rows), {"DRALII", "ATOMIC", "ZEN"})
        self.assertEqual((rows["ZEN"]["Goals"], rows["ZEN"]["Left early"]), ("2", "Yes"))
        # the next goal after the restart is numbered on
        h2.send("GoalScored", {"Scorer": {"Name": "ATOMIC", "TeamNum": 1}})
        goals = read(os.path.join(self.out, csvexport.ALL_GOALS))
        self.assertEqual([g["Goal #"] for g in goals], ["1", "2"])

    def test_file_open_in_excel_is_written_later_and_nothing_dropped(self):
        h = self.h
        h.send("MatchCreated")
        h.send("UpdateState", update())
        real = os.replace
        blocked = os.path.join(self.out, csvexport.LIVE_FILE)

        def locked(src, dst):
            if dst == blocked:
                raise PermissionError(13, "Permission denied")
            return real(src, dst)
        csvexport.os.replace = locked
        try:
            h.send("UpdateState", update(blue=1))
            self.assertIn(csvexport.LIVE_FILE, h.csv.info()["waiting"])
            self.assertIn("open in another program", h.csv.info()["error"])
            self.assertEqual(read(self.match_file())[0]["Goals"], "1")   # (the other files still written)
        finally:
            csvexport.os.replace = real
        h.csv._retry()
        self.assertEqual(read(blocked)[0]["Goals"], "1")
        self.assertEqual(h.csv.info()["error"], "")

    def test_off_and_demo_never_write(self):
        h = self.h
        h.config.update({"csv_export": {"on": False}})
        h.send("UpdateState", update())
        self.assertFalse(os.path.exists(self.out))

    def test_old_file_with_other_columns_is_kept(self):
        os.makedirs(self.out)
        old = os.path.join(self.out, csvexport.ALL_MATCHES)
        with open(old, "w", encoding="utf-8") as f:
            f.write("Something,Else\n1,2\n")
        h = self.h
        h.send("UpdateState", update(blue=1))
        h.send("MatchEnded", {"WinnerTeamNum": 0})
        kept = [n for n in os.listdir(self.out) if n.startswith("All matches (before")]
        self.assertEqual(len(kept), 1)
        self.assertEqual(len(read(old)), 1)

    def test_no_match_guid_offline(self):
        h = self.h
        h.send("MatchCreated")
        h.send("UpdateState", update(guid=""))
        h.send("UpdateState", update(guid="", blue=1))
        rows = read(self.match_file())
        self.assertTrue(rows[0]["Match ID"].startswith("local-"))
        self.assertEqual(rows[0]["Goals"], "1")


if __name__ == "__main__":
    unittest.main()
