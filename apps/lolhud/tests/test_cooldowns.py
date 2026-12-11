import math
import os
import unittest

from lolhud.cooldowns import CooldownTracker
from lolhud.gold import DataDragon, SPECIAL_SPELLS
from lolhud.sidebar import BARS, ICONS, read_bars

SIDEBARS = os.path.join(os.path.dirname(__file__), "fixtures", "spectator_sidebars.png")


def cover(img, cx, cy, r, left):
    """Darken the last `left` of a picture clockwise from 12 o'clock, as the game does on cooldown."""
    img = img.copy()
    px = img.load()
    for y in range(int(cy - r - 1), int(cy + r + 2)):
        for x in range(int(cx - r - 1), int(cx + r + 2)):
            a = math.degrees(math.atan2(x + .5 - cx, -(y + .5 - cy))) % 360
            if a >= 360 * (1 - left):
                px[x, y] = tuple(int(v * 0.3) for v in px[x, y])
    return img


class SpellIcons(unittest.TestCase):
    def setUp(self):
        self.dd = DataDragon.__new__(DataDragon)
        self.dd.version, self.dd.spells, self.dd.extra_items, self.dd.item_totals = "16.24.1", {
            4: "SummonerFlash.png", 12: "SummonerTeleport.png", 11: "SummonerSmite.png"}, {}, {}
        self.dd.champions = {9: {"id": "Fiddlesticks", "name": "Fiddlesticks"}, 62: {"id": "MonkeyKing", "name": "Wukong"},
                             150: {"id": "Gnar", "name": "Gnar"}}

    def test_unleashed_teleport(self):
        url = self.dd.spell_icon_by_name("GeneratedTip_SummonerSpell_S12_SummonerTeleportUpgrade_DisplayName")
        self.assertEqual(url, SPECIAL_SPELLS["summonerteleportupgrade"])
        self.assertEqual(self.dd.spell_icon_by_name("", "Unleashed Teleport"), url)

    def test_plain_and_upgraded_smite(self):
        self.assertTrue(self.dd.spell_icon_by_name("GeneratedTip_SummonerSpell_SummonerFlash_DisplayName")
                        .endswith("/16.24.1/img/spell/SummonerFlash.png"))
        self.assertIn("1101_smite", self.dd.spell_icon_by_name(
            "GeneratedTip_SummonerSpell_SummonerSmiteAvatarOffensive_DisplayName"))
        self.assertTrue(self.dd.spell_icon_by_name("GeneratedTip_SummonerSpell_S5_SummonerSmiteDuel_DisplayName")
                        .endswith("/SummonerSmite.png"))

    def test_unleashed_smite_and_unknown_upgrades(self):
        self.assertIn("avatarsmite_firstupgrade", self.dd.spell_icon_by_name("", "Unleashed Smite"))
        self.assertIn("avatarsmite_firstupgrade", self.dd.spell_icon_by_name(
            "GeneratedTip_SummonerSpell_SummonerSmiteAvatarNewKind_DisplayName"))
        # Data Dragon not loaded yet: still a real picture, never "SummonerX.png" guesses for upgrades.
        self.dd.spells = {}
        self.assertTrue(self.dd.spell_icon_by_name("GeneratedTip_SummonerSpell_S12_SummonerTeleportUpgrade_DisplayName")
                        .endswith("unleashed_teleport_new.png"))
        self.assertTrue(self.dd.spell_icon_by_name("GeneratedTip_SummonerSpell_SummonerFlashPerk_DisplayName")
                        .endswith("/SummonerFlash.png"))

    def test_champion_key_case(self):
        p = {"rawChampionName": "game_character_displayname_FiddleSticks", "championName": "Fiddlesticks"}
        self.assertTrue(self.dd.champion_icon(p).endswith("/champion/Fiddlesticks.png"))
        self.assertEqual(self.dd.champion_key({"rawChampionName": "game_character_displayname_MonkeyKing"}), "MonkeyKing")

    def test_mega_gnar_picture(self):
        p = {"rawChampionName": "game_character_displayname_Gnar", "championName": "Gnar"}
        self.assertIn("gnarbig", self.dd.champion_icon(p, "mega"))
        self.assertTrue(self.dd.champion_icon(p).endswith("/champion/Gnar.png"))


class Cooldowns(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PIL import Image
        cls.base = Image.open(SIDEBARS).convert("RGB")

    def read(self, team, i, slot, left, digits=False):
        if slot < 2:
            (cx, cy), r = ICONS["spells"][slot], ICONS["spell_r"] + 1
        else:
            (cx, cy), r = ICONS["ult"], ICONS["ult_r"] + 1
        cy += i * BARS["step"]
        x = cx if team == "blue" else 1920 - cx
        img = cover(self.base, x, cy, r, left) if left else self.base
        if digits and left:
            # The game writes the seconds left in white across the middle.
            from PIL import ImageDraw
            img = img.copy()
            d = ImageDraw.Draw(img)
            d.text((x, cy), "45", fill=(245, 245, 245), anchor="mm")
        icons = read_bars(img, 1080)[team][i]["icons"]
        return icons["spells"][slot] if slot < 2 else icons["ult"]

    def test_sweep(self):
        for team, i, slot in [("blue", 0, 0), ("blue", 1, 1), ("red", 4, 1), ("blue", 1, 2), ("red", 3, 2)]:
            t = CooldownTracker()
            t.refs.get = lambda url: None
            got = [t.cooldown((team, i), slot, "icon", self.read(team, i, slot, left), at, slot == 2)
                   for at, left in [(0, 0), (1, 1.0), (3, 0.8), (7, 0.4), (11, 0)]]
            self.assertIsNone(got[0])
            self.assertEqual(got[1]["left"], 1.0)
            self.assertAlmostEqual(got[2]["left"], 0.8, delta=0.06)
            self.assertAlmostEqual(got[3]["left"], 0.4, delta=0.06)
            self.assertAlmostEqual(got[3]["secs"], 4, delta=1)
            self.assertIsNone(got[4])

    def test_sweep_with_seconds_written_on_it(self):
        for team, i, slot in [("blue", 0, 0), ("red", 2, 1), ("blue", 3, 2)]:
            t = CooldownTracker()
            t.refs.get = lambda url: None
            got = [t.cooldown((team, i), slot, "icon", self.read(team, i, slot, left, digits=True), at, slot == 2)
                   for at, left in [(0, 0), (1, 1.0), (5, 0.6), (9, 0.2), (12, 0)]]
            self.assertIsNone(got[0])
            self.assertGreater(got[1]["left"], 0.9)
            self.assertAlmostEqual(got[2]["left"], 0.6, delta=0.07)
            self.assertAlmostEqual(got[3]["left"], 0.2, delta=0.07)
            self.assertIsNotNone(got[3]["secs"])
            self.assertIsNone(got[4])


if __name__ == "__main__":
    unittest.main()
