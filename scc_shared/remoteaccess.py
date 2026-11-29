"""Browser control: a browser on another device (a laptop, a tablet, a phone)
controls this PC's game HUDs, with this PC's browser code.

SCC Broadcast Engine keeps the switch and the code (Settings > Network >
Browser control) in data/shell/browser-control.json; every game HUD on the PC
reads that same file (one copy of this code, scc_shared is on every part's
import path). Off until it's switched on.

    http://<pc>:8771/            the PC's page: type the code, then pick a HUD
    http://<pc>:<hud port>/control   straight to a HUD (asks for the code first)

The code is 8 letters and digits (about a trillion of them), made with
secrets, and a browser gets 8 wrong tries in 15 minutes. Typing it right gives
the browser a cookie (HttpOnly, SameSite=Strict, the same for every port of
that PC) made from the code: a new code, or switching browser control off,
signs every browser out. A request with the cookie is treated as one from the
HUD's own PC (it can change settings, take graphics, upload logos), so a page
on another site can't use it: the cookie isn't sent from other sites, and a
request whose Origin is another site is turned away.
"""

import hashlib
import hmac
import html
import ipaddress
import json
import os
import secrets
import threading
import time
from urllib.parse import parse_qs, quote, urlparse

FILE = "browser-control.json"
COOKIE = "scc_bc"
COOKIE_DAYS = 30
# (no 0/O, 1/I: it's read off one screen and typed on another)
ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
CODE_LEN = 8
HUB_PORT = 8771
TRIES = 8                 # wrong codes from one address...
TRIES_WINDOW = 15 * 60    # ...in this long, then it waits
ALL_TRIES = 60            # wrong codes from every address together in that window
LOGIN = "/remote/login"
PAGES = ("/", "/start", "/control", "/observer")   # a HUD's pages a browser opens (the rest are its parts)

_lock = threading.Lock()
_cache = {"mtime": None, "path": None, "data": {"on": False, "code": ""}}
_fails = {}               # address -> [times of wrong codes]


# --- the switch and the code -------------------------------------------------------

OVERRIDE = None           # (tests: another file)


def path():
    """data/shell/browser-control.json, or None outside SCC Broadcast Engine."""
    if OVERRIDE:
        return OVERRIDE
    data = os.environ.get("SCCBE_DATA")
    return os.path.join(data, "shell", FILE) if data else None


def new_code():
    return "".join(secrets.choice(ALPHABET) for _ in range(CODE_LEN))


def norm(text):
    """What was typed, as stored: "abcd-efgh " -> "ABCDEFGH"."""
    return "".join(c for c in str(text or "").upper() if c.isalnum())


def pretty(code):
    return f"{code[:4]}-{code[4:]}" if len(code) == CODE_LEN else code


def load(where=None):
    """{"on": bool, "code": "ABCDEFGH"} (read again whenever the file changes)."""
    p = where or path()
    if not p:
        return {"on": False, "code": ""}
    try:
        mtime = os.path.getmtime(p)
    except OSError:
        return {"on": False, "code": ""}
    with _lock:
        if _cache["path"] == p and _cache["mtime"] == mtime:
            return dict(_cache["data"])
        try:
            with open(p, encoding="utf-8") as f:
                raw = json.load(f)
        except (OSError, ValueError):
            raw = {}
        raw = raw if isinstance(raw, dict) else {}
        code = norm(raw.get("code"))
        data = {"on": raw.get("on") is True and len(code) == CODE_LEN, "code": code if len(code) == CODE_LEN else ""}
        _cache.update(mtime=mtime, path=p, data=data)
        return dict(data)


def save(on=None, renew=False, where=None):
    """SCC Broadcast Engine's switch: on/off, and a new code (renew, or the first time)."""
    p = where or path()
    if not p:
        raise ValueError("Browser control is part of SCC Broadcast Engine")
    s = load(p)
    if on is not None:
        s["on"] = bool(on)
    if renew or not s["code"]:
        s["code"] = new_code()
    os.makedirs(os.path.dirname(p), exist_ok=True)
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(s, f, indent=2)
    os.replace(tmp, p)
    with _lock:
        _cache["mtime"] = None
    return load(p)


def token(code):
    """The cookie for a code (the code itself never goes in a cookie)."""
    return hmac.new(code.encode(), b"scc-browser-control-1", hashlib.sha256).hexdigest()


# --- one request ------------------------------------------------------------------

def is_local(ip):
    try:
        a = ipaddress.ip_address(ip)
    except ValueError:
        return False
    if a.version == 6 and a.ipv4_mapped is not None:
        a = a.ipv4_mapped
    return a.is_loopback


def _host_of(value):
    """"192.168.2.40:8780" / "[fe80::1]:80" / "http://pc:8771" -> "192.168.2.40" / "fe80::1" / "pc"."""
    value = (value or "").strip()
    if "://" not in value:
        value = "http://" + value
    try:
        return (urlparse(value).hostname or "").lower()
    except ValueError:
        return ""


def same_site(req):
    """No Origin (a page opened straight), or a page from this same PC (any port)."""
    origin = req.headers.get("Origin")
    if not origin:
        return True
    host = _host_of(req.headers.get("Host"))
    return bool(host) and _host_of(origin) == host


def _cookie(req):
    for part in (req.headers.get("Cookie") or "").split(";"):
        k, _, v = part.strip().partition("=")
        if k == COOKIE:
            return v.strip()
    return ""


def authorized(req, settings=None):
    s = settings or load()
    if not s["on"] or not s["code"] or not same_site(req):
        return False
    got = _cookie(req)
    return bool(got) and hmac.compare_digest(got.encode(), token(s["code"]).encode())


def _prune(now):
    for ip in list(_fails):
        _fails[ip] = [t for t in _fails[ip] if now - t < TRIES_WINDOW]
        if not _fails[ip]:
            del _fails[ip]


def try_code(ip, typed, settings=None):
    """"ok", "wrong", "wait" (too many wrong codes) or "off"."""
    s = settings or load()
    if not s["on"] or not s["code"]:
        return "off"
    now = time.time()
    with _lock:
        _prune(now)
        if len(_fails.get(ip, ())) >= TRIES or sum(len(v) for v in _fails.values()) >= ALL_TRIES:
            return "wait"
        if hmac.compare_digest(norm(typed).encode(), s["code"].encode()):
            _fails.pop(ip, None)
            return "ok"
        _fails.setdefault(ip, []).append(now)
        return "wrong"


def safe_next(text, default="/"):
    """Only a path on this same server: never another site."""
    text = str(text or "")
    if not text.startswith("/") or text.startswith("//") or "\\" in text or any(ord(c) < 32 for c in text):
        return default
    return text


# --- pages ------------------------------------------------------------------------

STYLE = """
:root { color-scheme: dark; --bg: #0e1012; --panel: #171a1d; --line: #2a2f34; --text: #e8eaed; --muted: #8b939b; --accent: #f5c33b; }
* { box-sizing: border-box; }
html, body { margin: 0; min-height: 100%; background: var(--bg); color: var(--text); font: 15px/1.45 "Inter", "Segoe UI", system-ui, sans-serif; }
main { min-height: 100vh; display: grid; place-items: center; padding: 24px 16px; }
.card { width: min(440px, 100%); background: var(--panel); border: 1px solid var(--line); border-radius: 14px; padding: 26px 24px; }
h1 { margin: 0 0 4px; font-size: 20px; }
p { margin: 0 0 18px; color: var(--muted); font-size: 14px; }
label { display: block; font-size: 12px; color: var(--muted); margin: 0 0 6px; }
input { width: 100%; padding: 14px; background: var(--bg); color: var(--text); border: 1px solid var(--line); border-radius: 8px;
        font: 700 22px/1 ui-monospace, "Cascadia Mono", Consolas, monospace; letter-spacing: .18em; text-transform: uppercase; text-align: center; }
input:focus { outline: none; border-color: var(--accent); }
button, .hud { display: block; width: 100%; margin-top: 14px; padding: 14px; border: 0; border-radius: 8px; background: var(--accent);
               color: #1b1500; font: 700 16px "Inter", "Segoe UI", system-ui, sans-serif; cursor: pointer; text-align: center; text-decoration: none; }
.err { color: #ff8b8b; font-size: 13px; margin: 10px 0 0; min-height: 18px; }
.hud { display: flex; align-items: center; gap: 12px; background: #20252a; color: var(--text); border: 1px solid var(--line); text-align: left; }
.hud:hover { border-color: var(--accent); }
.hud small { margin-left: auto; color: var(--muted); font-weight: 500; font-size: 13px; }
.dot { width: 9px; height: 9px; border-radius: 50%; background: #31c392; flex: none; }
.foot { margin: 18px 0 0; font-size: 12px; }
"""


def page(title, body):
    return ("<!doctype html><html lang='en'><head><meta charset='utf-8'>"
            "<meta name='viewport' content='width=device-width, initial-scale=1'>"
            f"<title>{html.escape(title)}</title><style>{STYLE}</style></head><body><main><div class='card'>{body}</div></main></body></html>")


def login_page(next_path="/", error="", what="this PC's HUD", action=LOGIN):
    return page("Browser control", (
        f"<h1>Control {html.escape(what)}</h1>"
        "<p>Type the browser code shown in SCC Broadcast Engine on that PC (Settings &gt; Network &gt; Browser control).</p>"
        f"<form method='post' action='{html.escape(action)}'>"
        "<label for='code'>Browser code</label>"
        "<input id='code' name='code' autocomplete='off' autocapitalize='characters' spellcheck='false' "
        "maxlength='12' placeholder='XXXX-XXXX' autofocus required>"
        f"<input type='hidden' name='next' value='{html.escape(safe_next(next_path))}'>"
        f"<div class='err'>{html.escape(error)}</div>"
        "<button type='submit'>Connect</button></form>"))


def off_page():
    return page("Browser control", "<h1>Browser control is off</h1><p>Switch it on in SCC Broadcast Engine on that PC: "
                                   "Settings &gt; Network &gt; Browser control.</p>")


MESSAGES = {"wrong": "That isn't the code. Check it on the PC and try again.",
            "wait": "Too many wrong codes. Wait 15 minutes, then try again."}


def _write(req, status, body, ctype="text/html; charset=utf-8", headers=()):
    data = body.encode("utf-8") if isinstance(body, str) else body
    req.send_response(status)
    req.send_header("Content-Type", ctype)
    req.send_header("Content-Length", str(len(data)))
    req.send_header("Cache-Control", "no-store")
    req.send_header("X-Frame-Options", "DENY")
    for k, v in headers:
        req.send_header(k, v)
    req.end_headers()
    if req.command != "HEAD":
        req.wfile.write(data)


def redirect(req, to, headers=()):
    req.send_response(303 if req.command == "POST" else 302)
    req.send_header("Location", to)
    req.send_header("Content-Length", "0")
    req.send_header("Cache-Control", "no-store")
    for k, v in headers:
        req.send_header(k, v)
    req.end_headers()


def set_cookie(code):
    return ("Set-Cookie", f"{COOKIE}={token(code)}; Path=/; Max-Age={COOKIE_DAYS * 86400}; HttpOnly; SameSite=Strict")


def read_form(req, limit=4096):
    n = int(req.headers.get("Content-Length") or 0)
    if n <= 0 or n > limit:
        return {}
    raw = req.rfile.read(n).decode("utf-8", "replace")
    return {k: v[0] for k, v in parse_qs(raw).items()}


def login(req, what="this PC's HUD", action=LOGIN, default_next="/"):
    """GET: the code page. POST: check the code; right -> the cookie and on to next."""
    s = load()
    if not s["on"]:
        return _write(req, 403, off_page())
    if req.command == "POST":
        form = read_form(req)
        nxt = safe_next(form.get("next"), default_next)
        result = try_code(req.client_address[0], form.get("code"), s)
        if result == "ok":
            return redirect(req, nxt, [set_cookie(s["code"])])
        return _write(req, 429 if result == "wait" else 401, login_page(nxt, MESSAGES.get(result, ""), what, action))
    nxt = safe_next((parse_qs(urlparse(req.path).query).get("next") or [default_next])[0], default_next)
    return _write(req, 200, login_page(nxt, "", what, action))


def handle(req, method, path, allow_network):
    """For a game HUD's web server, before anything else in do_GET / do_POST /
    do_OPTIONS. True when it answered the request itself.

    - This PC: untouched.
    - A browser with the code: from here on the request counts as this PC's
      (req.remote_ip keeps its real address).
    - The code page (/remote/login), and a HUD page opened without the code:
      the code page first (when browser control is on).
    - Anything else from another PC: as before when "Let other PCs on the
      network read the HUD" is on, refused when it's off (the HUD only
      listens on the network then for browser control).
    """
    ip = req.client_address[0]
    if is_local(ip):
        return False
    s = load()
    if path == LOGIN:
        login(req)
        return True
    if authorized(req, s):
        req.remote_ip = ip
        req.client_address = ("127.0.0.1", req.client_address[1])
        return False
    if s["on"] and method == "GET" and path in PAGES:
        query = urlparse(req.path).query
        redirect(req, f"{LOGIN}?next=" + quote(path + ("?" + query if query else ""), safe=""))
        return True
    if s["on"] and not allow_network:
        _write(req, 403, json.dumps({"error": "Type this PC's browser code first", "code": "browser_code"}), "application/json")
        return True
    return False


def wants_network():
    """Should a game HUD listen on the network for browser control?"""
    return load()["on"]


def watch(on_change, every=2.0):
    """Calls on_change() whenever browser control is switched on or off (a
    game HUD then listens on the network, or stops). Returns an Event: set it
    to stop watching (the HUD stopped)."""
    stop = threading.Event()

    def run():
        last = wants_network()
        while not stop.wait(every):
            now = wants_network()
            if now != last:
                last = now
                try:
                    on_change()
                except Exception:
                    pass
    threading.Thread(target=run, name="browser-control", daemon=True).start()
    return stop
