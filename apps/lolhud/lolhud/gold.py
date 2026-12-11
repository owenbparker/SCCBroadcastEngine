"""Team gold.

Riot's Live Client Data API does not report other players' gold, so the
HUD works it out one of three ways (set "gold_mode" in the control panel):

- "estimate": models gold earned from game time, CS, kills, assists and
  objectives, never going below the value of the items a player holds.
  Usually lands within about 10% of the real figure.
- "items": the value of the items each player is holding (gold spent).
  Always lower than the real figure, but never wrong in the other direction.
- "manual": numbers typed into the control panel.
"""

import json
import os
import re
import threading
import urllib.request

DDRAGON = "https://ddragon.leagueoflegends.com"
CDRAGON = "https://raw.communitydragon.org/latest"
CD_SPELLS = f"{CDRAGON}/game/data/spells/icons2d"
CD_ITEMS = f"{CDRAGON}/plugins/rcp-be-lol-game-data/global/default"
# noxelisdev/LoL_DDragon: a Data Dragon mirror with extra summoner spell pictures.
NOX_SPELLS = "https://raw.githubusercontent.com/noxelisdev/LoL_DDragon/master/extras/summonerspells"

# Summoner spells the live game can report that Data Dragon has no picture
# for (upgraded forms): their picture on the LoL_DDragon mirror, or on
# CommunityDragon where the mirror has none (Unleashed Teleport).
SPECIAL_SPELLS = {
    "summonerteleportupgrade": f"{CD_SPELLS}/unleashed_teleport_new.png",    # Unleashed Teleport (14:00)
    "summonersmiteavataroffensive": f"{NOX_SPELLS}/1101_smite.png",          # Primal Smite, Scorchclaw
    "summonersmiteavatarutility": f"{NOX_SPELLS}/1102_smite.png",            # Primal Smite, Gustwalker
    "summonersmiteavatardefensive": f"{NOX_SPELLS}/1103_smite.png",          # Primal Smite, Mosstomper
    # Unleashed Smite (the first upgrade, once the jungle pet has grown).
    "summonersmiteupgrade": f"{CD_SPELLS}/avatarsmite_firstupgrade.png",
}
SPECIAL_SPELL_NAMES = {"unleashed teleport": "summonerteleportupgrade", "unleashed smite": "summonersmiteupgrade"}
# Any other upgraded Smite the game reports under a name not listed above.
UPGRADED_SMITE = SPECIAL_SPELLS["summonersmiteupgrade"]
# Champions whose picture changes with a form the screen shows (see cooldowns.py).
FORM_ICONS = {("Gnar", "mega"): f"{CDRAGON}/game/assets/characters/gnarbig/hud/gnarbig_square.png"}

# Rough per-unit gold values used by the estimate.
START_GOLD = 500
PASSIVE_PER_SEC = 2.04
PASSIVE_START = 35  # 2026 season (was 1:05); see passive_gold_start in config
GOLD_PER_CS = 21
GOLD_PER_KILL = 300
GOLD_PER_ASSIST = 75
TEAM_GOLD_PER_TURRET = 400
TEAM_GOLD_PER_BARON = 1500


class DataDragon:
    """Item prices and the patch version for champion icons.

    Downloaded in the background once at start-up and cached on disk, so the
    HUD keeps working offline after the first run.
    """

    def __init__(self, cache_dir):
        self.version = "15.20.1"
        self.item_totals = {}
        self.champions = {}   # numeric key -> {"id": "MonkeyKing", "name": "Wukong"}
        self.spells = {}      # numeric key -> image file name (SummonerFlash.png)
        self.runes = {}       # rune id -> icon path (perk-images/...)
        self.ults = {}        # champion id (MonkeyKing) -> its R's image file name
        self.extra_items = {} # item id -> picture on CommunityDragon, for items Data Dragon lacks
        self._ult_fetching = set()
        self.cache_path = os.path.join(cache_dir, "ddragon_cache.json")
        self._load_cache()
        threading.Thread(target=self._refresh, daemon=True).start()

    def _load_cache(self):
        try:
            with open(self.cache_path, encoding="utf-8") as f:
                cached = json.load(f)
            self.version = cached["version"]
            self.item_totals = {int(k): v for k, v in cached["items"].items()}
            self.champions = {int(k): v for k, v in cached.get("champions", {}).items()}
            self.spells = {int(k): v for k, v in cached.get("spells", {}).items()}
            self.runes = {int(k): v for k, v in cached.get("runes", {}).items()}
            self.ults = dict(cached.get("ults", {}))
            self.extra_items = {int(k): v for k, v in cached.get("extra_items", {}).items()}
        except (OSError, ValueError, KeyError):
            pass

    def _get(self, url):
        with urllib.request.urlopen(url, timeout=10) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def _refresh(self):
        try:
            version = self._get(f"{DDRAGON}/api/versions.json")[0]
            items = self._get(f"{DDRAGON}/cdn/{version}/data/en_US/item.json")["data"]
            totals = {int(k): v["gold"]["total"] for k, v in items.items() if k.isdigit()}
            champs = self._get(f"{DDRAGON}/cdn/{version}/data/en_US/champion.json")["data"]
            champions = {int(c["key"]): {"id": c["id"], "name": c["name"]} for c in champs.values()}
            spells = self._get(f"{DDRAGON}/cdn/{version}/data/en_US/summoner.json")["data"]
            spells = {int(sp["key"]): sp["image"]["full"] for sp in spells.values() if str(sp.get("key", "")).isdigit()}
            runes = {}
            for tree in self._get(f"{DDRAGON}/cdn/{version}/data/en_US/runesReforged.json"):
                runes[int(tree["id"])] = tree["icon"]
                for slot in tree.get("slots", []):
                    for r in slot.get("runes", []):
                        runes[int(r["id"])] = r["icon"]
        except Exception:
            return
        extra = {}
        try:   # items the live game has that Data Dragon doesn't (yet)
            for it in self._get(f"{CD_ITEMS}/v1/items.json"):
                path = (it.get("iconPath") or "").lower()
                if it.get("id") not in totals and "/assets/" in path:
                    extra[int(it["id"])] = f"{CD_ITEMS}/assets/" + path.split("/assets/", 1)[1]
        except Exception:
            extra = self.extra_items
        self.extra_items = extra
        if version != self.version:
            self.ults = {}   # (a new patch can change an ult's picture)
        self.version, self.item_totals, self.champions, self.spells, self.runes = version, totals, champions, spells, runes
        self._save()

    def _save(self):
        try:
            os.makedirs(os.path.dirname(self.cache_path), exist_ok=True)
            with open(self.cache_path, "w", encoding="utf-8") as f:
                json.dump({"version": self.version, "items": self.item_totals, "champions": self.champions,
                           "spells": self.spells, "runes": self.runes, "ults": self.ults,
                           "extra_items": self.extra_items}, f)
        except OSError:
            pass

    def champion(self, key):
        """Name and images of a champion by its numeric id (as champion select
        reports it), or None."""
        c = self.champions.get(int(key or 0))
        if not c:
            return None
        cdn = f"{DDRAGON}/cdn"
        return {"key": int(key), "name": c["name"], "id": c["id"],
                "square": f"{cdn}/{self.version}/img/champion/{c['id']}.png",
                "loading": f"{cdn}/img/champion/loading/{c['id']}_0.jpg",
                "splash": f"{cdn}/img/champion/splash/{c['id']}_0.jpg"}

    def spell_icon(self, key):
        name = self.spells.get(int(key or 0))
        return f"{DDRAGON}/cdn/{self.version}/img/spell/{name}" if name else ""

    def item_icon(self, item_id):
        if not item_id:
            return ""
        item_id = int(item_id)
        if self.item_totals and item_id not in self.item_totals and item_id in self.extra_items:
            return self.extra_items[item_id]
        return f"{DDRAGON}/cdn/{self.version}/img/item/{item_id}.png"

    def spell_icon_by_name(self, raw, display_name=""):
        """A summoner spell's icon from the live game's name for it
        ("GeneratedTip_SummonerSpell_SummonerFlash_DisplayName",
        "GeneratedTip_SummonerSpell_S12_SummonerTeleportUpgrade_DisplayName")."""
        m = re.search(r"(Summoner[A-Za-z0-9]+)_(?:DisplayName|Description)", raw or "")
        shown = (display_name or "").strip().lower()
        if shown in SPECIAL_SPELL_NAMES:
            return SPECIAL_SPELLS[SPECIAL_SPELL_NAMES[shown]]
        name = m.group(1) if m else ""
        if not name:
            return ""
        low = name.lower()
        if low in SPECIAL_SPELLS:
            return SPECIAL_SPELLS[low]
        if "smite" in low and ("avatar" in low or "upgrade" in low or "unleashed" in shown or "primal" in shown):
            return UPGRADED_SMITE
        known = {os.path.splitext(f)[0].lower(): f for f in self.spells.values()}
        if not known:
            # Data Dragon not loaded yet: the base spell's usual file name.
            for base in ("Teleport", "Smite", "Flash", "Heal", "Barrier", "Exhaust", "Dot", "Haste", "Boost", "Mana"):
                if base.lower() in low:
                    return f"{DDRAGON}/cdn/{self.version}/img/spell/Summoner{base}.png"
        if known and low not in known:
            # An upgraded / renamed form: the base spell's picture.
            for base in ("Teleport", "Smite", "Flash", "Heal", "Barrier", "Exhaust", "Dot", "Haste", "Boost", "Mana"):
                if base.lower() in low and f"summoner{base.lower()}" in known:
                    return f"{DDRAGON}/cdn/{self.version}/img/spell/{known['summoner' + base.lower()]}"
        f = known.get(low, f"{name}.png")
        return f"{DDRAGON}/cdn/{self.version}/img/spell/{f}"

    def rune_icon(self, rune_id):
        icon = self.runes.get(int(rune_id or 0))
        return f"{DDRAGON}/cdn/img/{icon}" if icon else ""

    def ult_icon(self, champ_key):
        """The champion's ultimate's icon; looked up in the background the
        first time ("" until then)."""
        if not champ_key:
            return ""
        name = self.ults.get(champ_key)
        if name:
            return f"{DDRAGON}/cdn/{self.version}/img/spell/{name}"
        if champ_key not in self._ult_fetching:
            self._ult_fetching.add(champ_key)
            threading.Thread(target=self._fetch_ult, args=(champ_key,), daemon=True).start()
        return ""

    def _fetch_ult(self, champ_key):
        try:
            data = self._get(f"{DDRAGON}/cdn/{self.version}/data/en_US/champion/{champ_key}.json")["data"]
            self.ults[champ_key] = next(iter(data.values()))["spells"][3]["image"]["full"]
            self._save()
        except Exception:
            pass
        finally:
            self._ult_fetching.discard(champ_key)

    def champion_key(self, player):
        """Data Dragon's id for a live player's champion (MonkeyKing for
        Wukong). rawChampionName ends in the game's internal key, which Data
        Dragon names its pictures after, but not always in the same case
        (FiddleSticks / Fiddlesticks), and picture names are case-sensitive."""
        key = (player.get("rawChampionName") or "").rsplit("_", 1)[-1] or player.get("championName", "")
        key = re.sub(r"[^A-Za-z0-9]", "", key)
        if self.champions:
            ids = {c["id"].lower(): c["id"] for c in self.champions.values()}
            name = re.sub(r"[^a-z0-9]", "", (player.get("championName") or "").lower())
            names = {re.sub(r"[^a-z0-9]", "", c["name"].lower()): c["id"] for c in self.champions.values()}
            key = ids.get(key.lower()) or names.get(name) or key
        return key

    def champion_icon(self, player, form=None):
        key = self.champion_key(player)
        if form and (key, form) in FORM_ICONS:
            return FORM_ICONS[(key, form)]
        return f"{DDRAGON}/cdn/{self.version}/img/champion/{key}.png"


def item_value(player, ddragon=None):
    total = 0
    for item in player.get("items") or []:
        price = (ddragon.item_totals.get(item.get("itemID")) if ddragon else None)
        if price is None:
            price = item.get("price") or 0
        total += price * max(1, item.get("count") or 1)
    return total


def estimate_player(player, game_time, passive_start=PASSIVE_START):
    s = player.get("scores") or {}
    return (START_GOLD
            + PASSIVE_PER_SEC * max(0.0, game_time - passive_start)
            + GOLD_PER_CS * (s.get("creepScore") or 0)
            + GOLD_PER_KILL * (s.get("kills") or 0)
            + GOLD_PER_ASSIST * (s.get("assists") or 0))


def team_gold(players, game_time, mode, turrets=0, barons=0, ddragon=None, scale=1.0,
              passive_start=PASSIVE_START):
    held = sum(item_value(p, ddragon) for p in players)
    if mode == "items":
        return held
    per_player = sum(max(estimate_player(p, game_time, passive_start), item_value(p, ddragon)) for p in players)
    team_bonus = TEAM_GOLD_PER_TURRET * turrets + TEAM_GOLD_PER_BARON * barons
    return max(held, (per_player + team_bonus) * scale)


def format_gold(amount, decimals=1, separator="."):
    text = f"{amount / 1000:.{decimals}f}"
    return text.replace(".", separator) + "K"
