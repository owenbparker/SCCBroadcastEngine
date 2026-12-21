"""Connect to GFX Engine: a game HUD sends its game and series score to an SCC
GFX Engine on the network, and follows the engine's global configuration (the
teams' names, short names, logos and colours): Global is where the teams are
set, and the HUD never sends its own teams back.

SCC Broadcast Engine keeps one copy of this file (scc_shared/enginelink.py):
every game HUD's <package>/enginelink.py points here, and the GFX Engine
answers it. A HUD makes one EngineLink with:

    source        its name on the engine, e.g. "League HUD" (the engine's data
                  table of its fields has this name)
    game          "lol", "valorant", "cod", "rl" or "smash"
    snapshot()    -> {"fields": {name: value}, "series": {"left": {"name",
                  "short", "score", "color"}, "right": {...}, "best_of": n},
                  and optionally "hud": {"port", "network" (other PCs can
                  read the HUD), "graphics": [{"id", "name", "path", "kind"
                  ("board" / "overlay")}]}: its own pages, which the engine
                  adds to its graphics (e.g. VALORANT's agent select)},
                  and optionally "map_bans" (VALORANT): its vetoes, which the
                  engine shows as the "VALORANT map bans" table
    apply_global(g, fetch) -> a short summary of what changed: takes the
                  engine's global configuration (g["left"]["name"], "short",
                  "logo_url", "color"..., g["tournament_logo_url"] (the 1:1 logo),
                  g["tournament_logo_wide_url"] (the wide one; each is the other
                  when only one is set; an older engine has only tournament_logo_url:
                  tournament_logo_url(g, "wide") falls back to it),
                  g["sponsors"]: [{"logo_url", "secs", "white"}]); fetch(url)
                  -> bytes for the logos (see save_sponsors())
    load() / save(dict)   where the chosen engine is remembered
    follow        (default True) take the engine's Global teams (and series
                  score, for a HUD whose apply_global takes g[side]["score"]) in by itself:
                  on connecting, whenever they change there, and again when the
                  HUD's own teams have drifted from them. False for a HUD that
                  follows Global its own way (CoD).
    swap()        optional: swaps the HUD's sides here only (teams, wins...).
                  Called when the engine's Global teams were swapped, before
                  they're taken in. A HUD's own Swap sides button calls
                  swap_global() too, so the engine swaps with it.

and serves its routes (see handle()). While connected it sends the snapshot
about once a second (at once when it changes, at least every 4 seconds). Of
the series only the scores and best of are sent: the engine's Global teams are
never overwritten by a HUD's (an old match's teams left in a HUD kept replacing
the ones set in Global).

A HUD is paired with the one engine it connected to: it remembers that
engine's ID and sends it with everything, so another engine on the network
(one that got the old address, or a second engine on the same PC) turns it
away rather than mixing two shows' data. When its engine moves to another
address the HUD finds it again by its ID. The HUD has its own ID too, so an
engine keeps one copy of each HUD and turns a second one away.
"""

import concurrent.futures
import contextlib
import functools
import hashlib
import ipaddress
import json
import socket
import threading
import time
import urllib.error
import urllib.request
import uuid

APP = "scc-gfx-engine"
# The language HUDs and the engine speak. Bump it when a message changes in a
# way the other side can't follow: a HUD on another PC with an older (or newer)
# SCC Broadcast Engine then says so, instead of quietly sending what the
# engine can't use. Apps from before this was added send none (0).
PROTOCOL = 1
PORT = 8782             # the engine's web port
DISCOVERY_PORT = 8783   # where engines announce themselves

_opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))   # (the LAN, never a proxy)


def _get(url, timeout=3):
    with _opener.open(url, timeout=timeout) as r:
        return r.read()


def _post(url, body, timeout=3, key=""):
    headers = {"Content-Type": "application/json"}
    if key:
        headers["X-SCC-Key"] = key   # (the engine's pairing code: an engine on another PC can ask for it)
    req = urllib.request.Request(url, json.dumps(body).encode(), headers)
    try:
        with _opener.open(req, timeout=timeout) as r:
            return json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:   # (the engine's {"error", "code"}, not just "Bad Request")
        try:
            reply = json.loads(e.read() or b"{}")
        except ValueError:
            reply = {}
        if not reply.get("error"):
            raise
        return reply


class Paired(ValueError):
    """The engine at the address isn't the one this HUD is paired with
    (code "wrong_engine"), or already has another copy of this HUD ("taken")."""

    def __init__(self, msg, code):
        super().__init__(msg)
        self.code = code


def own_addresses():
    found = set()
    try:
        found.update(socket.gethostbyname_ex(socket.gethostname())[2])
    except OSError:
        pass
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("10.255.255.255", 1))   # (no traffic is sent)
            found.add(s.getsockname()[0])
    except OSError:
        pass
    out = []
    for a in found:
        try:
            ip = ipaddress.IPv4Address(a)
        except ValueError:
            continue
        if ip.is_private and not ip.is_loopback and not ip.is_link_local:
            out.append(str(ip))
    return sorted(out)


def normalise(url):
    """"192.168.1.20", "pc:8782" or "http://pc:8782/control" -> "http://192.168.1.20:8782"."""
    url = (url or "").strip().rstrip("/")
    if not url:
        raise ValueError("Enter the engine's address")
    if "://" not in url:
        url = "http://" + url
    scheme, rest = url.split("://", 1)
    host = rest.split("/", 1)[0]
    if ":" not in host.rsplit("]", 1)[-1]:
        host += f":{PORT}"
    return f"{scheme}://{host}"


def hello(url, timeout=2):
    """The engine's {"app", "name", "version", "id"} at url, or None."""
    try:
        info = json.loads(_get(url + "/api/hello", timeout))
        return info if info.get("app") == APP else None
    except Exception:
        return None


def _listen(seconds):
    """Engines announcing themselves (UDP broadcast) in the next few seconds."""
    found = {}
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.bind(("", DISCOVERY_PORT))
    except OSError:
        return found   # (an engine on this PC has the port; the scan finds it)
    s.settimeout(0.5)
    end = time.time() + seconds
    while time.time() < end:
        try:
            data, (ip, _) = s.recvfrom(2048)
            msg = json.loads(data)
        except (socket.timeout, ValueError, OSError):
            continue
        if msg.get("app") == APP:
            port = int(msg.get("port") or PORT)
            found[f"http://{ip}:{port}"] = {"name": str(msg.get("name") or ip)[:60], "version": str(msg.get("version") or ""),
                                            "id": str(msg.get("id") or "")}
    s.close()
    return found


def scan(port=PORT):
    """Every engine this PC can find: on this PC, announcing itself, or
    answering on port anywhere on this PC's networks (each /24) or the other
    networks and PCs saved in Settings > Network."""
    listening = concurrent.futures.ThreadPoolExecutor(1).submit(_listen, 3.5)
    from . import netpeers
    mine = own_addresses()
    # (this PC, its networks, then Settings > Network's other networks and PCs: other VLANs)
    candidates = ["127.0.0.1"] + mine + netpeers.candidates(mine)

    def is_open(ip):
        try:
            with socket.create_connection((ip, port), timeout=0.35):
                return True
        except OSError:
            return False
    with concurrent.futures.ThreadPoolExecutor(max_workers=128) as pool:
        open_ips = [ip for ip, ok in zip(candidates, pool.map(is_open, candidates)) if ok]
        hits = {f"http://{ip}:{port}": h for ip, h in zip(open_ips, pool.map(lambda ip: hello(f"http://{ip}:{port}"), open_ips)) if h}
    hits.update({u: h for u, h in listening.result().items() if u not in hits})
    out, seen_local, seen_ids = [], False, set()
    for url, h in sorted(hits.items(), key=lambda kv: not kv[0].startswith("http://127.0.0.1:")):
        ip = url.split("://", 1)[1].rsplit(":", 1)[0]
        local = ip == "127.0.0.1" or ip in mine
        if (local and seen_local) or (h.get("id") and h["id"] in seen_ids):
            continue   # the same engine, found by two addresses
        seen_local = seen_local or local
        seen_ids.add(h.get("id") or url)
        out.append({"url": url, "name": h.get("name") or ip, "version": h.get("version", ""), "ip": ip,
                    "this_pc": local, "id": h.get("id") or ""})
    out.sort(key=lambda e: (not e["this_pc"], e["name"].lower()))
    return out


def holds_follow(swap):
    """For a HUD's own Swap sides (swap(self, engine=True)): until the engine's
    teams have swapped too, its Global isn't followed. An answer from before
    the swap would undo it, and one from after it would swap twice."""
    @functools.wraps(swap)
    def held(self, *args, **kwargs):
        link = getattr(self, "engine", None)
        if not (args[0] if args else kwargs.get("engine", True)) or not hasattr(link, "swap_hold"):
            return swap(self, *args, **kwargs)   # (the engine's swap, being followed)
        with link.swap_hold():
            return swap(self, *args, **kwargs)
    return held


class EngineLink:
    RECHECK = 15   # seconds between taking the Global teams in again while the HUD's have drifted from them

    def __init__(self, source, game, snapshot, apply_global, load, save, log=None, follow=True, swap=None):
        self.source = source
        self.follow = follow
        self.swap = swap
        self.game = game
        self.snapshot = snapshot
        self.apply_global = apply_global
        self.load = load
        self.save = save
        self.log = log or (lambda msg, level="info": None)
        saved = load() or {}
        self.url = saved.get("url") or ""
        self.name = saved.get("name") or ""
        self.connected = bool(saved.get("connected") and self.url)
        self.engine_id = saved.get("engine_id") or ""   # the engine this HUD is paired with
        self.key = saved.get("key") or ""               # its pairing code (an engine on another PC can ask for it)
        same_pc = saved.get("hud_pc") == socket.gethostname()   # (settings copied from another PC: a new ID)
        self.hud_id = (saved.get("hud_id") if same_pc else "") or uuid.uuid4().hex[:16]   # this HUD, to the engine
        self.run_id = uuid.uuid4().hex[:12]   # this copy of it, while it runs (two copies don't both send)
        self._looked_at = 0.0      # when it last looked for its engine at another address
        self.ok = False            # the last send got through
        self.error = ""
        self.sent_at = 0.0
        self.found = []            # the last scan
        self.scanning = False
        self.engine_global = None  # the engine's global configuration (from its replies)
        self._last_body = None
        self._followed = None      # the Global teams the HUD last took in (_global_key)
        self._followed_at = 0.0
        self._following = False
        self._swap_lock = threading.Lock()
        self._swapping = 0         # the HUD's own sides are being swapped right now (swap_hold) ...
        self._swaps = 0            # ... and how many times they have been
        self._follow_error = ""
        self._wake = threading.Event()
        self._stop = threading.Event()
        self.every = 1.0           # seconds between sends (a HUD can send more often while its game is live)
        if self.hud_id != saved.get("hud_id"):
            self._remember()
        threading.Thread(target=self._run, daemon=True).start()

    # --- what the control panel shows ----------------------------------------

    def status(self):
        return {"url": self.url, "name": self.name, "connected": self.connected, "ok": self.ok, "error": self.error,
                "age": round(time.time() - self.sent_at, 1) if self.sent_at else None,
                "found": self.found, "scanning": self.scanning, "source": self.source, "engine_id": self.engine_id,
                "follow": bool(self.follow), "warning": getattr(self, "warning", ""),
                "key_needed": getattr(self, "key_needed", False), "has_key": bool(self.key)}

    def _remember(self):
        self.save({"url": self.url, "name": self.name, "connected": self.connected, "engine_id": self.engine_id,
                   "hud_id": self.hud_id, "hud_pc": socket.gethostname(), "key": self.key})

    # --- staying with the engine it's paired with ------------------------------

    def _adopt(self, engine_id, name=""):
        """An engine answered as the paired one: remember its ID (a HUD paired
        before engines had IDs takes the one at its address)."""
        changed = False
        if engine_id and not self.engine_id:
            self.engine_id, changed = engine_id, True
        if name and name != self.name:
            self.name, changed = name, True
        if changed:
            self._remember()

    def _find_engine(self, force=False):
        """Looks for the paired engine at another address (its address
        changed); moves there if it's found. Not more than every 30 seconds."""
        if not self.engine_id or (not force and time.time() - self._looked_at < 30):
            return False
        self._looked_at = time.time()
        try:
            found = scan()
        except Exception:
            return False
        for e in found:
            if e.get("id") == self.engine_id and e["url"] != self.url:
                self.log(f"The GFX Engine {self.name} is at {e['url']} now (was {self.url})")
                self.url, self.name, self._last_body = e["url"], e.get("name") or self.name, None
                self._remember()
                return True
        return False

    def _paired_error(self, reply):
        if reply.get("code") == "key_needed":
            self.key_needed = True
            return Paired(f"{self.name or 'The GFX Engine'} asks for its pairing code "
                          f"({'that one is wrong; ' if self.key else ''}on the engine's PC: Outputs > Network)", "key_needed")
        if reply.get("code") == "wrong_engine":
            return Paired(f"The GFX Engine at {self.url} isn't {self.name or 'the one this HUD connected to'} "
                          f"(another engine has that address now). Looking for {self.name or 'it'} on the network; "
                          f"or connect again to choose.", "wrong_engine")
        return Paired(reply.get("error") or "The GFX Engine turned this HUD away", reply.get("code") or "")

    # --- actions ---------------------------------------------------------------

    def do_scan(self):
        self.scanning = True
        try:
            self.found = scan()
        finally:
            self.scanning = False
        return self.found

    def set_key(self, key):
        """The engine's pairing code, typed in on the HUD's control panel."""
        self.key = "".join(ch for ch in str(key or "") if ch.isdigit())[:12]
        self.key_needed, self.error, self._last_body = False, "", None
        self._remember()
        self._wake.set()
        return self.status()

    def connect(self, url, key=None):
        url = normalise(url)
        if key is not None:
            self.key = "".join(ch for ch in str(key) if ch.isdigit())[:12]
        info = hello(url, timeout=4)
        if not info:
            raise ValueError(f"No GFX Engine answered at {url}. Is it running, with 'Let other PCs use this engine' on?")
        self.url, self.name, self.connected = url, info.get("name") or url, True
        self.engine_id = info.get("id") or ""   # paired with this engine (and only this one) from now on
        self.error, self._last_body, self._looked_at = "", None, 0.0
        self._followed = None   # (takes this engine's teams in on its first reply)
        self._remember()
        self.log(f"Connected to the GFX Engine {self.name} ({url})")
        self._wake.set()
        return self.status()

    def _check_protocol(self, theirs):
        """Says (status "warning", and the log) when the engine speaks another
        version of this link: the two PCs run different SCC Broadcast Engines."""
        try:
            theirs = int(theirs or 0)
        except (TypeError, ValueError):
            theirs = 0
        warning = "" if theirs == PROTOCOL else (
            f"{self.name} runs {'an older' if theirs < PROTOCOL else 'a newer'} SCC Broadcast Engine than this PC "
            f"(link version {theirs}, here {PROTOCOL}): update both PCs to the same version")
        if warning != getattr(self, "warning", ""):
            self.warning = warning
            if warning:
                self.log(warning, "warn")

    def disconnect(self):
        self.connected = False
        self.ok = False
        self._remember()
        self.log("Disconnected from the GFX Engine")
        return self.status()

    @contextlib.contextmanager
    def swap_hold(self):
        """Around a swap of the HUD's own sides and the engine's (holds_follow)."""
        with self._swap_lock:
            self._swapping += 1
        try:
            yield
        finally:
            with self._swap_lock:
                self._swapping -= 1
                self._swaps += 1

    def swap_mark(self):
        """Where the swaps are now: Global read after this is only good while
        unswapped_since() it."""
        return self._swaps

    def unswapped_since(self, mark):
        with self._swap_lock:
            return not self._swapping and self._swaps == mark

    def use_global(self, mark=None):
        """Takes the engine's teams (names, short names, logos) into the HUD
        (mark: not when the sides were swapped since then: that's from before it)."""
        if not self.url:
            raise ValueError("Connect to a GFX Engine first")
        reply = self._get_global()
        if reply.get("code") == "wrong_engine" and self._find_engine(force=True):
            reply = self._get_global()
        if reply.get("error"):
            raise self._paired_error(reply) if reply.get("code") else ValueError(reply["error"])
        if self.engine_id and reply.get("id") and reply["id"] != self.engine_id:
            raise self._paired_error({"code": "wrong_engine"})
        self._adopt(reply.get("id"))
        g = for_hud(reply.get("global") or {})
        if mark is not None and not self.unswapped_since(mark):
            return None
        summary = self.apply_global(g, lambda u: _get(u, 10))
        self.log(f"Took the global configuration from {self.name}: {summary}")
        self._last_body = None
        self._wake.set()
        return {"summary": summary, "global": g}

    def _get_global(self):
        url = self.url + "/api/global" + (f"?engine={self.engine_id}" if self.engine_id else "")
        try:
            return json.loads(_get(url, 5))
        except urllib.error.HTTPError as e:
            try:
                reply = json.loads(e.read() or b"{}")
            except ValueError:
                reply = {}
            if reply.get("error"):
                return reply
            raise ValueError(f"Couldn't reach the GFX Engine: {e}")
        except Exception as e:
            raise ValueError(f"Couldn't reach the GFX Engine: {getattr(e, 'reason', e)}")

    def swap_global(self):
        """The HUD's sides were swapped (its Swap sides button): the engine's
        Global teams swap too, so following Global keeps them where the HUD
        put them. Quietly does nothing when not connected."""
        with self.swap_hold():
            return self._swap_global()

    def _swap_global(self):
        if not (self.connected and self.url):
            return False
        try:
            reply = self._get_global()
            g = reply.get("global") or {}
            if reply.get("error") or not g:
                raise ValueError(reply.get("error") or "no Global configuration")
            keys = ("name", "short", "logo", "color", "score")
            left, right = ({k: (g.get(s) or {}).get(k) for k in keys if k in (g.get(s) or {})} for s in ("left", "right"))
            game = lambda s: {"game": g[s]["game"]} if "game" in (g.get(s) or {}) else {}   # (the team's game goes with it)
            done = _post(self.url + "/api/global", {"global": {"left": dict(right, **game("right")), "right": dict(left, **game("left"))},
                                                    "engine": self.engine_id}, 5, key=self.key)
            if done.get("error"):   # (turned away, e.g. without its pairing code: nothing was swapped there)
                raise self._paired_error(done) if done.get("code") else ValueError(done["error"])
            # (the rosters go with the teams: the engine finds them by name)
            # (and the overlay names and second colours, which the engine finds by name too)
            rl, rr = ({"players": (g.get(s) or {}).get("players") or [],
                       **{k: (g.get(s) or {}).get(k) for k in ("overlay", "color2") if k in (g.get(s) or {})}}
                      for s in ("left", "right"))
            swapped = dict(g, left=dict(g.get("left") or {}, **right, **rr), right=dict(g.get("right") or {}, **left, **rl))
            self._followed, self._followed_at = _global_key(for_hud(swapped)), time.time()   # (already swapped here)
            self.log(f"Swapped the sides in {self.name}'s Global configuration too")
            self._last_body = None
            self._wake.set()
            return True
        except Exception as e:
            self.log(f"Couldn't swap the sides on the GFX Engine: {getattr(e, 'reason', e)}", "warn")
            return False

    # --- following the engine's Global teams -------------------------------------

    def _check_follow(self, g, mine, mark):
        """After each send: takes the engine's Global teams in when they've
        changed there (swapping the HUD's sides first when that's what
        changed), or when the HUD's own team names no longer match them (e.g.
        an old match's teams came back), at most every RECHECK seconds for that."""
        if not self.follow or not isinstance(g, dict) or self._following or not self.unswapped_since(mark):
            return
        g = for_hud(g)
        key = _global_key(g)
        names = [str((g.get(s) or {}).get("name") or "") for s in ("left", "right")]
        have = [str((mine.get(s) or {}).get("name") or "") if isinstance(mine.get(s), dict) else None
                for s in ("left", "right")]
        drifted = any(n and h is not None and h != n for n, h in zip(names, have))
        if key == self._followed and not (drifted and time.time() - self._followed_at > self.RECHECK):
            return
        old = self._followed
        swapped = bool(self.swap and old and key != old and _swapped(old, key) and have[0] == old[0][0])
        self._following = True
        threading.Thread(target=self._take_global, args=(key, swapped, mark), daemon=True, name="follow-global").start()

    def _take_global(self, key, swapped, mark):
        try:
            if swapped and self.unswapped_since(mark):
                self.swap()
                self.log(f"{self.name} swapped the sides: swapped them here too")
            self.use_global(mark)
            self._follow_error = ""
        except Exception as e:
            msg = str(e)
            if msg != self._follow_error:
                self.log(f"Couldn't take {self.name}'s Global teams in: {msg}", "warn")
            self._follow_error = msg
        finally:
            with self._swap_lock:
                if not self._swapping and self._swaps == mark:
                    self._followed, self._followed_at = key, time.time()
                self._following = False

    def roster(self, link=None):
        """The engine's rosters for the two teams, with which of the HUD's
        players are linked to a roster player by in-game ID ("Save IGN to
        player"). link={"side", "player" (roster index), "ign"} saves one first."""
        if not self.url or not self.connected:
            raise ValueError("Connect to a GFX Engine first")
        try:
            snap = self.snapshot() or {}
        except Exception:
            snap = {}
        body = {"game": self.game, "fields": snap.get("fields") or {}, "engine": self.engine_id}
        try:
            if link:
                reply = _post(self.url + "/api/roster/link", dict(body, **link), 5, key=self.key)
                if not reply.get("error"):
                    self.log(f"Saved {link.get('ign')} as a player's in-game ID on {self.name}")
            else:
                reply = _post(self.url + "/api/roster/links", body, 5, key=self.key)
        except Exception as e:
            raise ValueError(f"Couldn't reach the GFX Engine: {getattr(e, 'reason', e)}")
        if reply.get("error"):
            raise self._paired_error(reply) if reply.get("code") else ValueError(reply["error"])
        return reply

    def send_now(self):
        self._wake.set()

    def stop(self):
        self._stop.set()
        self._wake.set()

    # --- sending ------------------------------------------------------------------

    def _run(self):
        while not self._stop.is_set():
            self._wake.wait(max(0.1, float(self.every() if callable(self.every) else self.every)))
            self._wake.clear()
            if not self.connected or not self.url:
                continue
            mark = self.swap_mark()   # (before the HUD's teams are read)
            try:
                snap = self.snapshot() or {}
            except Exception as e:
                self.error = f"Couldn't read the HUD: {e!r}"
                continue
            mine = snap.get("series") or {}
            body = {"source": self.source, "game": self.game, "fields": snap.get("fields") or {},
                    "series": _scores_only(mine), "hud": snap.get("hud"),
                    "engine": self.engine_id, "hud_id": self.hud_id, "run": self.run_id, "protocol": PROTOCOL}
            if "gameflow" in snap:      # (CoD: Hardpoint / Hijack's score over time)
                body["gameflow"] = snap["gameflow"]
            if snap.get("map_bans"):    # (VALORANT: the Map Bans page's vetoes)
                body["map_bans"] = snap["map_bans"]
            if body == self._last_body and time.time() - self.sent_at < 4:
                continue
            try:
                reply = _post(self.url + "/api/ingest", body, key=self.key)
                if reply.get("error"):
                    raise self._paired_error(reply) if reply.get("code") else ValueError(reply["error"])
                if self.engine_id and reply.get("id") and reply["id"] != self.engine_id:
                    raise self._paired_error({"code": "wrong_engine"})
                self._adopt(reply.get("id"), reply.get("name") or "")
                self.key_needed = False
                self._check_protocol(reply.get("protocol", 0))
                self.engine_global = reply.get("global")
                self._check_follow(self.engine_global, mine, mark)
                if not self.ok:
                    self.log(f"Sending to the GFX Engine {self.name}")
                self.ok, self.error, self.sent_at, self._last_body = True, "", time.time(), body
            except Exception as e:
                msg = str(getattr(e, "reason", e))
                if self.ok or msg != self.error:
                    self.log(f"Couldn't send to the GFX Engine {self.name}: {msg}", "warn")
                self.ok, self.error = False, msg
                if getattr(e, "code", "") not in ("taken", "key_needed") and self._find_engine():
                    continue   # (found it at its new address: send there now)
                self._stop.wait(2)

    # --- the HUD's web server --------------------------------------------------

    def handle(self, method, path, body=None):
        """The HUD's routes for this: returns a JSON-able reply, or None if path isn't one.

            GET  /api/engine            status
            POST /api/engine/scan       find engines (takes a few seconds)
            POST /api/engine/connect    {"url", "key"?}
            POST /api/engine/key        {"key"}: the engine's pairing code
            POST /api/engine/disconnect
            POST /api/engine/use-global
            POST /api/engine/roster     the teams' rosters, and who's linked
            POST /api/engine/link       {"side", "player", "ign"}: Save IGN to player
        """
        if not path.startswith("/api/engine"):
            return None
        if method == "GET" and path == "/api/engine":
            return self.status()
        if method != "POST":
            return None
        if path == "/api/engine/scan":
            self.do_scan()
            return self.status()
        if path == "/api/engine/connect":
            return self.connect((body or {}).get("url", ""), (body or {}).get("key"))
        if path == "/api/engine/key":
            return self.set_key((body or {}).get("key"))
        if path == "/api/engine/disconnect":
            return self.disconnect()
        if path == "/api/engine/use-global":
            return self.use_global()
        if path == "/api/engine/roster":
            return self.roster()
        if path == "/api/engine/link":
            b = body or {}
            return self.roster({"side": b.get("side"), "player": b.get("player"), "ign": b.get("ign")})
        return None


_TEAM_KEYS = ("name", "short", "logo", "color", "score")


def _scores_only(series):
    """The series as sent to the engine: each side's score and the best of,
    never the HUD's team names, short names or colours (Global has those)."""
    out = {}
    for side in ("left", "right"):
        t = series.get(side)
        if isinstance(t, dict) and t.get("score") not in (None, ""):
            out[side] = {"score": t["score"]}
    if series.get("best_of"):
        out["best_of"] = series["best_of"]
    return out


def for_hud(g):
    """The engine's Global configuration as a HUD shows it: each team's name is
    the name for the broadcast overlays (the Teams tab's "Overlay name": "Ole
    Miss" for The University of Mississippi), its full name kept as
    "full_name". A team with no overlay name (or an older engine) keeps its
    name. Taking it in twice changes nothing."""
    if not isinstance(g, dict):
        return g
    out = dict(g)
    for side in ("left", "right"):
        t = g.get(side)
        if isinstance(t, dict) and t.get("overlay"):
            out[side] = dict(t, full_name=t.get("full_name") or t.get("name") or "", name=t["overlay"])
    return out


def _global_key(g):
    """What of the engine's Global configuration a HUD takes in: each team's
    (name, short, logo, colour, series score), the tournament logo, the
    sponsors, the series length and the rosters' headshots."""
    team = lambda s: tuple(str((g.get(s) or {}).get(k) or "") for k in _TEAM_KEYS)
    # (each side's roster headshots: a HUD's player photos)
    photos = lambda s: json.dumps([[p.get("ign"), p.get("photo")] for p in (g.get(s) or {}).get("players") or []
                                   if isinstance(p, dict)])
    return (team("left"), team("right"), str(g.get("tournament_logo") or ""),
            str(g.get("tournament_logo_wide") or ""),
            json.dumps([[sp.get("logo"), sp.get("secs")] for sp in g.get("sponsors") or [] if isinstance(sp, dict)]),
            str(g.get("best_of") or ""), photos("left"), photos("right"))


def take_tournament_logos(g, fetch, folder, applied, have, force=False, log=None):
    """The engine's 1:1 and wide tournament logos downloaded into folder (as
    engine-tournament-<hash>.<ext> and engine-tournament-wide-<hash>.<ext>). applied: what
    was last taken ({url key: url}), changed here; have: the HUD's own
    {"tournament_logo", "tournament_logo_wide"}. Returns {key: "logos/<file>"}
    for those that changed. An older engine sends no wide logo: none is taken
    (the HUD's graphics then show the 1:1 one: tournament_logo_of)."""
    out = {}
    for key, ukey, base in (("tournament_logo", "tournament_logo_url", "engine-tournament"),
                            ("tournament_logo_wide", "tournament_logo_wide_url", "engine-tournament-wide")):
        url = g.get(ukey) or ""
        if not url or not (force or url != applied.get(ukey)):
            continue
        try:
            blob = fetch(url)
            # (named by its bytes: a new logo is a new file, so the pages don't show the old one from their cache)
            rel = "logos/" + save_logo_bytes(folder, f"{base}-{hashlib.sha1(blob).hexdigest()[:6]}", blob)
            applied[ukey] = url
            if rel != (have or {}).get(key):
                out[key] = rel
        except Exception as e:
            if log:
                log(f"Couldn't fetch the tournament logo{' (wide)' if 'wide' in key else ''} from the GFX Engine: {e}", "warn")
    return out


def tournament_logo_of(have, kind):
    """The tournament logo a HUD graphic shows: kind "wide" is the wide logo
    (the 1:1 one if there's none), anything else the 1:1 one."""
    have = have or {}
    return (have.get("tournament_logo_wide") if kind == "wide" else "") or have.get("tournament_logo") or ""


def tournament_logo_url(g, kind):
    """The engine's tournament logo picture a HUD shows: kind "wide" is the
    wide (dynamic) logo, anything else the 1:1 one. An older engine has no
    wide one: its 1:1 one."""
    if kind == "wide" and g.get("tournament_logo_wide_url"):
        return g["tournament_logo_wide_url"]
    return g.get("tournament_logo_url") or ""


def _swapped(old, new):
    """The two teams changed places (the engine's Swap sides)."""
    return old[0] != old[1] and new[0] == old[1] and new[1] == old[0] and any(old[0][:2]) and any(old[1][:2])


def save_sponsors(g, fetch, folder, prefix, log=None, colour=None):
    """The engine's sponsors (g["sponsors"]: {"logo_url", "secs"...}) downloaded
    into folder. Returns their paths (prefix + file name), in order, and the
    seconds each shows (the first one's), or ([], None) when it has none.
    colour (a list): gets the paths of those the engine says keep their own
    colours (its "white": False: the sponsor's own tick, or Global's "White
    logos in footers" off) where a HUD would draw them white."""
    import os
    import urllib.parse
    paths = []
    sponsors = [sp for sp in g.get("sponsors") or [] if sp.get("logo_url")]
    for i, sp in enumerate(sponsors, 1):
        base = os.path.splitext(os.path.basename(urllib.parse.unquote(sp["logo_url"].split("?")[0])))[0]
        try:
            paths.append(prefix + save_logo_bytes(folder, f"engine-{i}-{base}", fetch(sp["logo_url"])))
            if colour is not None and sp.get("white", True) is False:
                colour.append(paths[-1])
        except Exception as e:
            if log:
                log(f"Couldn't fetch the sponsor {base} from the GFX Engine: {e}", "warn")
    return paths, (sponsors[0].get("secs") if sponsors else None)


def save_logo_bytes(folder, name, blob):
    """Writes a downloaded logo into folder as <name>.<ext> (by its bytes) and returns the file name."""
    import os
    import re
    ext = ".png"
    if blob[:3] == b"\xff\xd8\xff":
        ext = ".jpg"
    elif blob[:4] == b"RIFF" and blob[8:12] == b"WEBP":
        ext = ".webp"
    elif blob[:6] in (b"GIF87a", b"GIF89a"):
        ext = ".gif"
    elif b"<svg" in blob[:512]:
        ext = ".svg"
    base = re.sub(r"[^A-Za-z0-9._-]+", "_", name).strip("_") or "logo"
    os.makedirs(folder, exist_ok=True)
    fname = f"{base}{ext}"
    with open(os.path.join(folder, fname), "wb") as f:
        f.write(blob)
    return fname
