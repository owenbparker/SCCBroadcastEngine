"""The shell: the top bar, Home and Settings pages (web/), and the parts
switched on for this PC. Serves http://127.0.0.1:8770/ for the app window.
"""

import json
import mimetypes
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unicodedata
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, quote, urlparse

from . import parts as P
from .config import APP_DIR, DATA_DIR, FROZEN, ROLES, Settings, control_pc_url, web_file
from .log import log, lines
from scc_shared import remoteaccess

from . import health, network, perfmon, rosnet
from .ros import EXT, RunOfShow, clean_template, export_doc, graphic_rows, read_doc
from .companion import Companion
from .updater import Updater, clean_up_old_update
from .version import VERSION

mimetypes.add_type("text/javascript", ".js")
mimetypes.add_type("image/svg+xml", ".svg")
mimetypes.add_type("video/webm", ".webm")



def tournament_of(state, base):
    """The open tournament (for the top bar's tournament chip): its name and logo's address."""
    t = state.get("tournaments") or {}
    cur = next((x for x in t.get("tournaments") or [] if x.get("id") == t.get("active")), None)
    if not cur:
        return None
    logo = cur.get("logo") or ""
    if logo and not logo.startswith(("http:", "https:", "data:")):
        logo = base + "/" + logo.lstrip("/")
    return {"id": cur["id"], "name": cur.get("name") or "", "logo": logo, "count": len(t.get("tournaments") or [])}

class Shell:
    def __init__(self, settings=None):
        self.settings = settings or Settings()
        self.updater = Updater()
        self.parts = P.PARTS
        # No updating or going back while a part says a match is on (e.g. the
        # VALORANT HUD reading one): updating restarts everything.
        self.updater.busy = self._busy
        self.windows = None     # the GUI (sccbe/gui.py), once the window is up
        self.httpd = None
        self._engine = {"t": 0, "data": None}
        self._engine_lock = threading.Lock()
        self.ros = RunOfShow(os.path.join(DATA_DIR, "shell", "run-of-show.json"))
        self.companion = Companion(self)
        self.perf = perfmon.Monitor(self, os.path.join(DATA_DIR, "shell", "perf"))   # (Settings > Performance)
        self._share_ros_with_workspaces()

    def _share_ros_with_workspaces(self):
        """A workspace exported from the GFX Engine (Home > Export) takes this
        PC's run of show templates along; importing one adds the templates
        this PC hasn't got (one with a name that's here but different comes
        in as "Name 2"; nothing here is replaced)."""
        try:
            from gfxengine import wsshare
        except ImportError:
            return
        ros = self.ros

        def export():
            ts = ros.state().get("templates") or []
            return export_doc(ts, rosnet.pc_name()) if ts else None

        def bring(data):
            templates = read_doc(data)
            # (the same template, maybe kept as "Name 2" by an earlier import: not again)
            strip = lambda t: json.dumps({k: v for k, v in clean_template(t).items() if k not in ("id", "name")},   # noqa: E731
                                         sort_keys=True)
            have = {strip(t) for t in ros.state().get("templates") or []}
            new = [t for t in templates if strip(t) not in have]
            return ros.import_templates(new, "keep") if new else {"added": [], "replaced": []}

        wsshare.EXTRAS["run_of_show"] = (export, bring)

    def _busy(self):
        for part in self.parts:
            reason = part.busy()
            if reason:
                return f"{part.title}: {reason}"
        return None

    def _separate(self, part=None):
        """Does this game HUD run as a program of its own (Settings)? Every
        game HUD with "Run game HUDs as separate programs"; else the ones
        switched to their own program (VALORANT, unless switched off)."""
        s = self.settings.get()
        if part is not None and part.kind != "game":
            return False
        if s.get("separate_huds"):
            return True
        return part is not None and bool((s.get("own_program") or {}).get(part.key))

    # --- parts ---------------------------------------------------------------

    def _start_part(self, part):
        try:
            network.open_once(self.settings, part)   # (a game HUD: other PCs can reach it, the first time)
        except Exception as e:
            log(f"Network: {e}", "warn")
        part.start(self.windows, self._separate(part))

    def start_parts(self):
        """Start every part switched on in Settings (in the background)."""
        if not self.settings.get()["setup_done"]:
            return   # first start: "What does this PC do?" decides
        on = self.settings.get()["parts"]
        for part in self.parts:
            if on.get(part.key):
                self._start_part(part)

    def set_part(self, key, on):
        part = P.BY_KEY.get(key)
        if not part:
            raise ValueError(f"No part called {key}")
        self.settings.update({"parts": {key: bool(on)}})
        if on:
            self._start_part(part)
        else:
            threading.Thread(target=part.stop, daemon=True).start()

    def restart_part(self, key):
        part = P.BY_KEY.get(key)
        if not part:
            raise ValueError(f"No part called {key}")

        def go():
            part.stop()
            self._start_part(part)
        threading.Thread(target=go, daemon=True).start()

    def import_old(self, folder=""):
        """Settings > Folders: brings in the old GFX Engine / HUDs' data again
        (or from folder). The parts that use it stop while it's copied."""
        from . import migrate
        on = [p for p in self.parts if p.status in ("on", "starting")]
        for p in on:
            p.stop()
        try:
            return migrate.run(DATA_DIR, [folder] if folder else (), again=True)
        finally:
            for p in on:
                self._start_part(p)

    def restart_games(self, keys=None):
        """The game HUDs that are running (or just these), started again (in
        or out of this program, as Settings now says)."""
        for part in self.parts:
            if part.kind == "game" and part.status in ("on", "starting", "error") and (keys is None or part.key in keys):
                self.restart_part(part.key)

    def setup(self, body):
        """First start (or Settings > This PC's role): what the PC does."""
        role = body.get("role") or "control"
        if role not in ROLES and role != "custom":
            raise ValueError(f"Unknown role {role}")
        want = dict(self.settings.get()["parts"])
        want.update(ROLES.get(role, {}))
        for key, on in (body.get("parts") or {}).items():
            if key in P.BY_KEY:
                want[key] = bool(on)
        changes = {"role": role, "parts": want, "setup_done": True}
        if "name" in body:
            changes["name"] = str(body.get("name") or "")[:40]
        if "control_pc" in body:
            changes["control_pc"] = control_pc_url(body.get("control_pc"))
        self.settings.update(changes)
        for part in self.parts:
            if want.get(part.key):
                self._start_part(part)
            elif part.status != "off":
                threading.Thread(target=part.stop, daemon=True).start()

    def stop(self):
        for part in reversed(self.parts):
            if part.status != "off":
                part.stop()
        net = getattr(self, "ros_net", None)
        if net:
            net.shutdown()
            net.server_close()
        if self.httpd:
            self.httpd.shutdown()
            self.httpd.server_close()

    # --- the GFX Engine this PC uses (its own, or the Control PC's) ------------

    def engine_base(self):
        """(address the window uses, is_remote)."""
        s = self.settings.get()
        engine = P.BY_KEY["engine"]
        if s["parts"].get("engine") or engine.status != "off":
            return f"http://127.0.0.1:{engine.port}", False
        return (s.get("control_pc") or ""), True

    def engine_summary(self):
        """Tonight's match and what's on air, from the engine (cached 2 s)."""
        base, remote = self.engine_base()
        with self._engine_lock:
            if self._engine["data"] is not None and time.monotonic() - self._engine["t"] < 2 and self._engine["base"] == base:
                return self._engine["data"]
        out = {"base": base, "remote": remote, "ok": False}
        if base:
            try:
                with urllib.request.urlopen(base + "/api/state", timeout=1.5) as r:
                    s = json.loads(r.read().decode("utf-8"))
                names = {c.get("id"): c.get("name") for c in (s.get("project") or {}).get("compositions", [])}
                live = s.get("live") or {}
                g = s.get("global") or {}

                def team(side):
                    t = g.get(side) or {}
                    logo = t.get("logo") or ""
                    if logo and not logo.startswith(("http:", "https:", "data:")):
                        logo = base + "/" + logo.lstrip("/")
                    return {"name": t.get("name") or "", "short": t.get("short") or "", "score": t.get("score") or 0,
                            "color": t.get("color") or "", "logo": logo}
                sched = g.get("schedule") or {}
                out.update(ok=True, version=(s.get("app") or {}).get("version", ""),
                           schedule=[m for m in sched.get("matches") or [] if isinstance(m, dict)],
                           graphics=[{"id": c.get("id"), "name": c.get("name")} for c in (s.get("project") or {}).get("compositions", [])],
                           workspace=(s.get("workspace") or {}).get("name", ""),
                           tournament=tournament_of(s, base),
                           match={"event": g.get("event") or "", "stage": g.get("stage") or "",
                                  "best_of": g.get("best_of") or 0, "left": team("left"), "right": team("right")},
                           program=[names.get(i, i) for i in (live.get("program") or {}).get("on", [])],
                           preview=[names.get(i, i) for i in (live.get("preview") or {}).get("on", [])])
            except Exception as e:
                out["error"] = str(getattr(e, "reason", e))
        with self._engine_lock:
            self._engine = {"t": time.monotonic(), "data": out, "base": base}
        return out

    def engine_open(self, path, body=None, timeout=4, raw=None, filename=""):
        """Ask the GFX Engine this PC uses (its own or the Control PC's): its answer, open.
        raw: body is a file of that many bytes (sent as it is)."""
        base, _ = self.engine_base()
        if not base:
            raise ValueError("No GFX Engine: switch it on, or set the Control PC in Settings")
        if raw is not None:
            data, headers = body, {"Content-Type": "application/octet-stream", "Content-Length": str(raw),
                                   "X-Filename": filename}
        else:
            data = None if body is None else json.dumps(body).encode("utf-8")
            headers = {"Content-Type": "application/json"}
        key = self.settings.get().get("control_pc_key") or ""
        if key:
            headers["X-SCC-Key"] = key   # (the Control PC's engine can ask for its pairing code)
        req = urllib.request.Request(base + path, data=data, headers=headers, method="POST" if data is not None else "GET")
        try:
            return urllib.request.urlopen(req, timeout=timeout)
        except urllib.error.HTTPError as e:
            try:
                msg = json.loads(e.read().decode("utf-8")).get("error")
            except Exception:
                msg = None
            raise ValueError(msg or f"The GFX Engine said {e.code}")
        except (urllib.error.URLError, OSError) as e:
            raise ValueError(f"Can't reach the GFX Engine at {base} ({getattr(e, 'reason', e)})")

    def engine_call(self, path, body=None, timeout=4, raw=None, filename=""):
        """Ask the GFX Engine this PC uses (its own or the Control PC's)."""
        if raw is not None:
            with self.engine_open(path, body, timeout, raw, filename) as r:
                return json.loads(r.read().decode("utf-8") or "{}")
        base, _ = self.engine_base()
        if not base:
            raise ValueError("No GFX Engine: switch it on, or set the Control PC in Settings")
        data = None if body is None else json.dumps(body).encode("utf-8")
        headers = {"Content-Type": "application/json"}
        key = self.settings.get().get("control_pc_key") or ""
        if key:
            headers["X-SCC-Key"] = key   # (the Control PC's engine can ask for its pairing code)
        req = urllib.request.Request(base + path, data=data, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read().decode("utf-8") or "{}")
        except urllib.error.HTTPError as e:
            try:
                msg = json.loads(e.read().decode("utf-8")).get("error")
            except Exception:
                msg = None
            raise ValueError(msg or f"The GFX Engine said {e.code}")
        except (urllib.error.URLError, OSError) as e:
            raise ValueError(f"Can't reach the GFX Engine at {base} ({getattr(e, 'reason', e)})")

    def ros_state(self):
        e = self.engine_summary()
        if e.get("ok"):
            try:
                self.ros.auto_apply(e.get("schedule") or [], (e.get("match") or {}).get("best_of"))
            except Exception as err:
                log(f"Run of show: couldn't follow the Schedule ({err})", "warn")
        out = self.ros.state()
        out["engine"] = {"ok": e.get("ok", False), "graphics": e.get("graphics") or [],
                         "schedule": e.get("schedule") or [], "match": e.get("match")}
        return out

    def feed_run_of_show(self, every=3):
        """Keeps this PC's GFX Engine's "Run of show" table (the Footer's now /
        next / later and its countdown) up to date. A HUD PC using the Control
        PC's engine leaves it to the Control PC's own run of show."""
        last, sent_at = None, 0.0
        while True:
            time.sleep(every)
            try:
                base, remote = self.engine_base()
                if remote or not base or P.BY_KEY["engine"].status == "off":
                    continue
                rows = graphic_rows(self.ros.state().get("show"))
                # (the times move while a segment runs long: sent again every 30 s)
                if rows != last or time.monotonic() - sent_at > 30:
                    self.engine_call("/api/runofshow", {"rows": rows}, timeout=2)
                    last, sent_at = rows, time.monotonic()
            except Exception:
                last = None   # (the engine isn't up yet: next time)

    def ros_post(self, path, body):
        r = self.ros
        if path == "/api/ros/template":
            return {"template": r.save_template(body.get("template") or {})}
        if path == "/api/ros/template/delete":
            r.delete_template(body.get("id"))
        elif path == "/api/ros/template/new":
            from .ros import starter_template
            return {"template": r.save_template(starter_template(body.get("game") or "val", int(body.get("best_of") or 3)))}
        elif path == "/api/ros/apply":
            e = self.engine_summary()
            from .ros import pick_match
            match = body.get("match") or pick_match(e.get("schedule") or []) or {}
            if not match.get("best_of") and (e.get("match") or {}).get("best_of"):
                match["best_of"] = e["match"]["best_of"]
            r.apply(match, body.get("template_id"), body.get("best_of"))
        elif path in ("/api/ros/next", "/api/ros/go"):
            show = r.data.get("show")
            if not show:
                raise ValueError("No run of show yet")
            e = self.engine_summary()
            m = e.get("match") if e.get("ok") else None
            scores = [m["left"]["score"], m["right"]["score"]] if m else None
            index = show.get("current", -1) + 1 if path == "/api/ros/next" else int(body.get("index", -1))
            r.go(index, scores if path == "/api/ros/next" else None)
        elif path == "/api/ros/reset":
            r.reset()
        elif path == "/api/ros/show":
            r.edit_show(body.get("segments"), body.get("start"))
        elif path == "/api/ros/auto":
            r.set_auto(body.get("on"))
        elif path == "/api/ros/import":
            # An .sccros file's text. With no mode and a name taken, nothing
            # is added yet: the page asks "replace or keep both?" first.
            templates = read_doc(body.get("text") or "")
            mode = body.get("mode")
            clashes = r.clashes(templates)
            if not mode and clashes:
                return {"clashes": clashes, "names": [t["name"] for t in templates]}
            result = r.import_templates(templates, mode or "keep")
            return {**self.ros_state(), "imported": result}
        elif path == "/api/ros/send":
            doc = r.export(body.get("ids") or None, rosnet.pc_name())
            result = rosnet.send(body.get("to"), doc, body.get("mode") or "replace")
            return {**self.ros_state(), "sent": result}
        else:
            raise KeyError(path)
        return self.ros_state()

    # --- state -----------------------------------------------------------------

    def state(self):
        return {"app": {"name": "SCC Broadcast Engine", "version": VERSION, "frozen": FROZEN,
                        "app_dir": APP_DIR, "data_dir": DATA_DIR, "platform": sys.platform},
                "settings": self.settings.get(),
                "parts": [p.info() for p in self.parts],
                "engine": self.engine_summary(),
                "update": self.updater.info(),
                "imported": self._imported(),
                "browser": self.browser_control()}

    def browser_control(self):
        """Browser control (Settings > Network): its switch, this PC's code and
        the addresses a browser on another device opens."""
        s = remoteaccess.load()
        return {"on": s["on"], "code": remoteaccess.pretty(s["code"]),
                "urls": [f"http://{ip}:{rosnet.NET_PORT}/" for ip in rosnet.own_addresses()],
                "listening": getattr(self, "ros_net", None) is not None}

    def browser_huds(self):
        """The game HUDs on this PC a browser can open (the page on port 8771)."""
        out = []
        for p in self.parts:
            if p.kind != "game" or p.status != "on":
                continue
            role = None
            try:
                with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(
                        f"http://127.0.0.1:{p.port}/api/state", timeout=1.5) as r:
                    st = json.loads(r.read())
                role = st.get("role") if "role" in st else (st.get("app") or {}).get("role")
            except Exception:
                pass
            out.append({"key": p.key, "title": p.title, "port": p.port, "role": role,
                        "path": "/observer" if role == "observer" else "/control"})
        return out

    def _imported(self):
        from . import migrate
        try:
            from . import backup
            return {**migrate.last(DATA_DIR), "backups": backup.listing(DATA_DIR)["backups"][:10]}
        except Exception:
            return {}


def open_folder(path):
    os.makedirs(path, exist_ok=True)
    if sys.platform == "win32":
        os.startfile(path)  # noqa: S606 (a folder, in Explorer)
    elif sys.platform == "darwin":
        subprocess.Popen(["open", path])
    else:
        subprocess.Popen(["xdg-open", path])


# A browser on another PC (or a browser tab on this one) reaches these pages
# through the GFX Engine's port (http://<pc>:8782/sccbe/, see the engine's
# _shell), which adds X-SCCBE-Remote: the address that browser used. It gets
# the top bar, Control with its run of show, and the engine's pages: not this
# PC's settings, parts or updates.
# Bitfocus Companion on another PC comes the same way (/sccbe/api/companion,
# with the engine's pairing code when it asks for one).
REMOTE_GET = {"/api/state", "/api/ros", "/api/ros/export", "/api/ros/pcs", "/api/engine/workspaces", "/api/engine/tournaments",
              "/api/companion"}
REMOTE_POST = ("/api/ros/", "/api/engine/workspace", "/api/engine/tournament", "/api/engine/cue", "/api/companion")
_REMOTE_RE = re.compile(r"^https?://([A-Za-z0-9.\-]+|\[[0-9A-Fa-f:.]+\])(:\d{1,5})?$")


def remote_state(state):
    """/api/state for a browser on the network: what the top bar needs, nothing else."""
    s = state["settings"]
    return {"app": {"name": state["app"]["name"], "version": state["app"]["version"]},
            "remote": True,
            "settings": {"setup_done": True, "background": s.get("background"), "solid_colour": s.get("solid_colour"),
                         "name": s.get("name") or "", "parts": {}},
            "parts": [{k: p.get(k) for k in ("key", "title", "kind", "icon", "status", "port", "entry")} for p in state["parts"]],
            "engine": state["engine"],
            "update": {"available": False}}


def make_handler(shell):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *a):
            pass

        def _remote(self):
            """The address a browser on the network used (None: this PC's own window)."""
            r = (self.headers.get("X-SCCBE-Remote") or "").strip()
            if not r:
                return None
            return r if _REMOTE_RE.match(r) else "http://localhost"

        def _send(self, code, body, ctype):
            remote = self._remote()
            if remote and ctype == "application/json":
                # (the engine's address as that browser reaches it, not 127.0.0.1)
                base, is_remote = shell.engine_base()
                if base and not is_remote:
                    body = body.replace(json.dumps(base)[1:-1].encode(), remote.encode())
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _json(self, data, code=200):
            self._send(code, json.dumps(data).encode("utf-8"), "application/json")

        def _body(self):
            n = int(self.headers.get("Content-Length") or 0)
            if not n:
                return {}
            data = json.loads(self.rfile.read(n).decode("utf-8") or "{}")
            if not isinstance(data, dict):
                raise ValueError("Expected a JSON object")
            return data

        def do_GET(self):
            path = urlparse(self.path).path
            if self._remote() and path.startswith("/api/") and path not in REMOTE_GET:
                return self._json({"error": "Only in the app on that PC"}, 403)
            if path == "/api/state":
                return self._json(remote_state(shell.state()) if self._remote() else shell.state())
            if path == "/api/log":
                return self._json({"lines": lines()})
            if path == "/api/companion":
                return self._json(shell.companion.state())
            if path == "/api/ros":
                return self._json(shell.ros_state())
            if path == "/api/ros/export":
                q = parse_qs(urlparse(self.path).query)
                ids = [i for i in (q.get("ids") or [""])[0].split(",") if i]
                try:
                    doc = shell.ros.export(ids, rosnet.pc_name())
                except ValueError as e:
                    return self._json({"error": str(e)}, 400)
                name = doc["templates"][0]["name"] if len(doc["templates"]) == 1 else "Run of show templates"
                name = unicodedata.normalize("NFKD", name.replace("·", "-")).encode("ascii", "ignore").decode()
                name = re.sub(r'[\\/:*?"<>|;]+', " ", name)
                name = re.sub(r"\s+", " ", name).strip() or "Run of show"
                body = json.dumps(doc, indent=1).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/octet-stream")
                self.send_header("Content-Disposition", f'attachment; filename="{name}{EXT}"')
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)
                return
            if path == "/api/ros/pcs":
                hints = []
                try:
                    hints = [e.get("ip") for e in shell.engine_call("/api/engines", timeout=2).get("engines") or []]
                except ValueError:
                    pass
                hints.append(shell.settings.get().get("control_pc") or "")
                return self._json({"pcs": rosnet.find([h for h in hints if h]), "self": rosnet.pc_name(),
                                   "addresses": rosnet.own_addresses()})
            if path == "/api/perf":
                # Settings > Performance (asked for only while it's open)
                return self._json(shell.perf.sample())
            if path == "/api/health":
                # The Show health page (asked for only while it's open)
                return self._json(health.report(shell))
            if path == "/api/network":
                return self._json(network.status(shell))
            if path == "/api/network/firewall":
                return self._json(network.firewall_status())
            if path == "/api/engine/workspaces":
                try:
                    return self._json(shell.engine_call("/api/workspaces"))
                except ValueError as e:
                    return self._json({"error": str(e)}, 400)
            if path == "/api/engine/tournaments":
                try:
                    return self._json(shell.engine_call("/api/tournaments"))
                except ValueError as e:
                    return self._json({"error": str(e)}, 400)
            if path == "/api/engine/workspace-export":
                # (the top bar's Workspaces menu: Export this workspace, from the engine)
                q = parse_qs(urlparse(self.path).query)
                try:
                    r = shell.engine_open("/api/workspaces/export?id=" + quote((q.get("id") or [""])[0]))
                except ValueError as e:
                    return self._json({"error": str(e)}, 400)
                with r:
                    self.send_response(200)
                    for h in ("Content-Type", "Content-Length", "Content-Disposition"):
                        if r.headers.get(h):
                            self.send_header(h, r.headers[h])
                    self.send_header("Cache-Control", "no-store")
                    self.end_headers()
                    shutil.copyfileobj(r, self.wfile, 1 << 20)
                return
            if path in ("/", "/index.html"):
                path = "/index.html"
            f = web_file(path)
            if not f:
                return self._send(404, b"Not found", "text/plain")
            with open(f, "rb") as fh:
                body = fh.read()
            self._send(200, body, mimetypes.guess_type(f)[0] or "application/octet-stream")

        def _drain(self):
            # A refusal still reads the request's body first: on Windows a
            # socket closed with unread data in it is reset, and the caller
            # (GFX Engine's /sccbe/ pass-through) gets a reset, not the 403.
            try:
                n = min(int(self.headers.get("Content-Length") or 0), 1 << 20)
                if n:
                    self.rfile.read(n)
            except (ValueError, OSError):
                pass

        def do_POST(self):
            path = urlparse(self.path).path
            origin = self.headers.get("Origin")
            if origin and (urlparse(origin).hostname or "").lower() not in ("127.0.0.1", "localhost", "::1"):
                # (a web page open in a browser on this PC can't drive the app)
                self._drain()
                self.close_connection = True
                return self._json({"error": "Only this PC's own pages can change SCC Broadcast Engine"}, 403)
            if self._remote() and not (path.startswith(REMOTE_POST[0]) or path in REMOTE_POST[1:]):
                self._drain()
                self.close_connection = True
                return self._json({"error": "Only in the app on that PC"}, 403)
            if path == "/api/engine/workspace-import":
                # (the top bar's Workspaces menu: Import a workspace file, into the engine)
                try:
                    n = int(self.headers.get("Content-Length") or 0)
                    with tempfile.TemporaryFile() as tmp:
                        left = n
                        while left > 0:
                            chunk = self.rfile.read(min(1 << 20, left))
                            if not chunk:
                                raise ValueError("The upload was cut short")
                            tmp.write(chunk)
                            left -= len(chunk)
                        tmp.seek(0)
                        out = shell.engine_call("/api/workspaces/import", tmp, timeout=600, raw=n,
                                                filename=self.headers.get("X-Filename") or "workspace.sccws")
                    return self._json(out)
                except ValueError as e:
                    return self._json({"error": str(e)}, 400)
            try:
                body = self._body()
                if path.startswith("/api/ros/"):
                    return self._json(shell.ros_post(path, body))
                if path == "/api/companion":
                    try:
                        return self._json(shell.companion.act(body))
                    except (ValueError, KeyError, TypeError) as e:
                        log(f"Companion: {e}", "warn")
                        return self._json({**shell.companion.state(), "error": str(e)}, 400)
                if path == "/api/engine/workspace" and (body.get("delete") or body.get("restore")):
                    # The Workspaces menu's trash button (never the open one: the engine refuses it)
                    # and putting a deleted one back. Deleted ones are kept in workspaces/.deleted.
                    if body.get("delete"):
                        shell.engine_call("/api/workspaces/delete", {"id": body.get("delete")})
                    else:
                        shell.engine_call("/api/workspaces/restore", {"key": body.get("restore")})
                    return self._json(shell.engine_call("/api/workspaces"))
                if path == "/api/engine/workspace":
                    shell.engine_call("/api/workspaces/open", {"id": body.get("id")})
                    with shell._engine_lock:
                        shell._engine["data"] = None
                    return self._json(shell.engine_call("/api/workspaces"))
                if path == "/api/engine/tournament":
                    # The tournament dropdown: open a saved one, or start a new one.
                    if body.get("new") is not None:
                        out = shell.engine_call("/api/tournaments/new", {"name": body.get("new"), "copy": bool(body.get("copy"))})
                    else:
                        out = shell.engine_call("/api/tournaments/open", {"id": body.get("id")})
                    with shell._engine_lock:
                        shell._engine["data"] = None
                    return self._json(out)
                if path == "/api/engine/cue":
                    # A graphic of the run of show onto Preview (by its name).
                    e = shell.engine_summary()
                    name = (body.get("name") or "").strip().lower()
                    comp = next((g for g in e.get("graphics") or [] if (g.get("name") or "").strip().lower() == name), None)
                    if not comp:
                        raise ValueError(f"No graphic called {body.get('name')} in this workspace")
                    shell.engine_call("/api/cue", {"id": comp["id"], "on": True})
                    return self._json({"ok": True, "graphic": comp})
                if path.startswith("/api/network/"):
                    if path == "/api/network/other":
                        if body.get("add") is not None:
                            network.add_other(shell.settings, body["add"])
                        if body.get("remove") is not None:
                            network.remove_other(shell.settings, str(body["remove"]))
                    elif path == "/api/network/check":
                        return self._json(network.check(str(body.get("host") or "")))
                    elif path == "/api/network/share":
                        network.share(str(body.get("key") or ""), bool(body.get("on")))
                    elif path == "/api/network/firewall":
                        return self._json(network.firewall_fix())
                    else:
                        return self._json({"error": "not found"}, 404)
                    return self._json(network.status(shell))
                if path == "/api/setup":
                    shell.setup(body)
                elif path == "/api/part":
                    shell.set_part(body.get("key"), body.get("on"))
                elif path == "/api/part/restart":
                    shell.restart_part(body.get("key"))
                elif path == "/api/browser-control":
                    # Browser control: {"on": bool} and/or {"renew": true} (a new code signs every browser out)
                    remoteaccess.save(on=body["on"] if "on" in body else None, renew=bool(body.get("renew")))
                    log("Browser control: " + ("new code made" if body.get("renew") else
                                               "on" if body.get("on") else "off" if "on" in body else "saved"))
                elif path == "/api/settings":
                    allowed = {"name", "background", "solid_colour", "control_pc", "control_pc_key", "separate_huds", "own_program"}
                    changes = {k: v for k, v in body.items() if k in allowed}
                    if "background" in changes and changes["background"] not in ("solid", "loop"):
                        raise ValueError("Background is solid or loop")
                    if "control_pc" in changes:
                        changes["control_pc"] = control_pc_url(changes["control_pc"])
                    if "control_pc_key" in changes:
                        changes["control_pc_key"] = re.sub(r"\D", "", str(changes["control_pc_key"] or ""))[:12]
                    if "separate_huds" in changes:
                        changes["separate_huds"] = bool(changes["separate_huds"])
                    if "own_program" in changes:
                        # {"val": false}: that game HUD in the app (or on its own again); the others as they were
                        own = changes["own_program"] if isinstance(changes["own_program"], dict) else {}
                        changes["own_program"] = {k: bool(v) for k, v in own.items()
                                                  if k in P.BY_KEY and P.BY_KEY[k].kind == "game"}
                    shell.settings.update(changes)
                    if "separate_huds" in changes:
                        shell.restart_games()
                    elif changes.get("own_program"):
                        shell.restart_games(list(changes["own_program"]))
                elif path == "/api/update/check":
                    shell.updater.check()
                elif path == "/api/update/channel":
                    shell.updater.set_channel(str(body.get("channel") or ""))
                elif path == "/api/update/install":
                    shell.updater.install_in_background()
                elif path == "/api/update/rollback":
                    shell.updater.rollback_in_background()
                elif path == "/api/import-old":
                    result = shell.import_old(str(body.get("folder") or ""))
                    return self._json({**shell.state(), "imported": result})
                elif path == "/api/perf/record":
                    return self._json(shell.perf.record())
                elif path == "/api/open-folder":
                    which = body.get("which")
                    open_folder(APP_DIR if which == "app" else os.path.join(DATA_DIR, "_backups") if which == "backups"
                                else shell.perf.folder if which == "perf" else DATA_DIR)
                else:
                    return self._json({"error": "not found"}, 404)
                self._json(shell.state())
            except (ValueError, KeyError, OSError) as e:
                self._json({"error": str(e)}, 400)

    return Handler


def start(shell, port=None):
    """Serve the shell's pages on 127.0.0.1 and start the parts. Raises
    OSError if the port is taken (the app is already open)."""
    port = port or shell.settings.get()["http_port"]
    shell.httpd = ThreadingHTTPServer(("127.0.0.1", port), make_handler(shell))
    shell.httpd.daemon_threads = True
    # (the GFX Engine passes /sccbe/... from browsers on the network on to here)
    os.environ["SCCBE_SHELL"] = f"http://127.0.0.1:{port}"
    threading.Thread(target=shell.httpd.serve_forever, name="shell-http", daemon=True).start()
    shell.ros_net = rosnet.start(shell.ros, huds=shell.browser_huds)
    threading.Thread(target=shell.feed_run_of_show, name="ros-to-engine", daemon=True).start()
    clean_up_old_update()
    shell.updater.check_in_background()
    log(f"SCC Broadcast Engine {VERSION} at http://127.0.0.1:{port}/ (data in {DATA_DIR})")
    return port
