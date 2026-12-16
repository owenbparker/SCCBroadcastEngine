"""Rocket League's Stats API: the game's own feed of the match.

With it turned on (PacketSendRate > 0 in TAGame\\Config\\DefaultStatsAPI.ini,
and TAStatsAPI.ini in Documents\\My Games where the game keeps one), the
game opens a socket on this PC and sends JSON messages:
{"Event": "UpdateState", "Data": {...}} many times a second, and an event
({"Event": "GoalScored", ...}) as things happen. It listens as a plain TCP
stream on Port (49123) and, since the 2026 builds, as a WebSocket on
WebPort (49124); either can be set to 0. This tries both, so whichever the
game has on is read. It's read-only, from the game itself, so Easy
Anti-Cheat has no part in it.

Which settings file the game reads: TAStatsAPI.ini (in the install's
TAGame\\Config, and the user copy in Documents\\My Games) wins over
DefaultStatsAPI.ini, so PacketSendRate=0 left in a TAStatsAPI.ini keeps the
API off however DefaultStatsAPI.ini is set; game patches have also reset
them to 0. enable() sets every one, ini_status() shows what each says.
"""

import base64
import json
import os
import re
import socket
import threading
import time

from .log import log

DEFAULT_PORT = 49123
DEFAULT_WEB_PORT = 49124
SECTION = "[TAGame.MatchStatsExporter_TA]"


def messages(buffer):
    """The complete JSON messages at the start of buffer (however they're
    run together: back to back, or one per line), and what's left over."""
    decoder = json.JSONDecoder()
    out = []
    i, n = 0, len(buffer)
    while i < n:
        while i < n and buffer[i] in " \t\r\n\x00,":
            i += 1
        if i >= n:
            break
        if buffer[i] != "{":
            # Not JSON here (a stray byte): skip to the next message.
            nxt = buffer.find("{", i + 1)
            if nxt < 0:
                return out, ""
            i = nxt
            continue
        try:
            obj, end = decoder.raw_decode(buffer, i)
        except json.JSONDecodeError:
            break   # not all here yet
        out.append(obj)
        i = end
    return out, buffer[i:]


def unwrap(msg):
    """(event, data) of a message. Data may come as a JSON string."""
    event = msg.get("Event") or msg.get("event") or ""
    data = msg.get("Data", msg.get("data"))
    if isinstance(data, str):
        try:
            data = json.loads(data)
        except ValueError:
            data = {}
    return event, data if isinstance(data, dict) else {}


class StatsClient:
    """Keeps a connection to the Stats API, calling on_message(event, data)
    for each message. Reconnects by itself."""

    def __init__(self, on_message, host="127.0.0.1", port=DEFAULT_PORT, web_port=DEFAULT_WEB_PORT):
        self.on_message = on_message
        self.host, self.port = host, int(port)
        self.web_port = int(web_port or 0)
        self.at = None            # (host, port) connected to
        self.connected = False
        self.mode = None          # "tcp" or "websocket"
        self.last_message = 0.0
        self.messages = 0
        self.error = None
        self._stop = threading.Event()
        self._thread = None
        self._sock = None

    def start(self):
        self._thread = threading.Thread(target=self._run, daemon=True, name="statsapi")
        self._thread.start()
        return self

    def stop(self):
        self._stop.set()
        self._close()

    def set_address(self, host, port, web_port=None):
        web_port = self.web_port if web_port is None else int(web_port or 0)
        if (host, int(port), web_port) != (self.host, self.port, self.web_port):
            self.host, self.port, self.web_port = host, int(port), web_port
            self._close()   # reconnects to the new address

    def info(self):
        age = round(time.time() - self.last_message, 1) if self.last_message else None
        return {"connected": self.connected, "mode": self.mode, "host": self.host, "port": self.port,
                "web_port": self.web_port, "at": "%s:%s" % self.at if self.at else None,
                "messages": self.messages, "age": age, "error": self.error}

    def targets(self):
        """Where to look, in turn: the WebSocket WebPort (it answers at once,
        even between matches), then the TCP Port,
        on the host (and on IPv6 localhost too when it's this PC)."""
        hosts = [self.host]
        if self.host in ("127.0.0.1", "localhost"):
            hosts = ["127.0.0.1", "::1"]
        out = []
        for port, ws in ((self.web_port, True), (self.port, False)):
            if port:
                for h in hosts:
                    if (h, port, ws) not in out:
                        out.append((h, port, ws))
        return out

    def _close(self):
        s, self._sock = self._sock, None
        if s:
            try:
                s.close()
            except OSError:
                pass

    def _run(self):
        logged = None
        while not self._stop.is_set():
            errors = []
            for host, port, ws in self.targets():
                if self._stop.is_set():
                    break
                try:
                    self._connect_and_read(host, port, ws)
                except (OSError, ValueError) as e:
                    errors.append((host, port, e))
                if self.connected:
                    log("Lost the connection to Rocket League's Stats API", "warn")
                    errors = []
                self.connected, self.mode, self.at = False, None, None
                self._close()
            if errors:
                self.error = describe(errors, self.port, self.web_port)
            if self.error != logged:
                logged = self.error
                if self.error:
                    log(f"Waiting for Rocket League's Stats API: {self.error}")
            self._stop.wait(2)

    def _connect_and_read(self, host, port, websocket=False):
        sock = socket.create_connection((host, port), timeout=3)
        self._sock = sock
        self.at = (host, port)
        if websocket:
            self._websocket(sock, host, port)
            return
        # A plain TCP feed starts talking by itself; a WebSocket waits to be asked.
        sock.settimeout(1.5)
        try:
            first = sock.recv(65536)
        except socket.timeout:
            first = None
        if first is None:
            self._websocket(sock, host, port)
            return
        if not first:
            raise ConnectionError("closed")
        self._mark("tcp")
        sock.settimeout(5)
        buffer = first.decode("utf-8", "replace")
        while not self._stop.is_set():
            msgs, buffer = messages(buffer)
            for m in msgs:
                self._deliver(m)
            if len(buffer) > 4_000_000:
                buffer = ""
            try:
                chunk = sock.recv(65536)
            except socket.timeout:
                continue   # quiet between matches
            if not chunk:
                raise ConnectionError("Rocket League closed the connection")
            buffer += chunk.decode("utf-8", "replace")

    def _websocket(self, sock, host, port):
        key = base64.b64encode(os.urandom(16)).decode()
        hostname = f"[{host}]" if ":" in host else host
        sock.sendall((f"GET / HTTP/1.1\r\nHost: {hostname}:{port}\r\nUpgrade: websocket\r\n"
                      f"Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n").encode())
        sock.settimeout(5)
        head = b""
        while b"\r\n\r\n" not in head:
            chunk = sock.recv(4096)
            if not chunk:
                raise ConnectionError("closed during the WebSocket handshake")
            head += chunk
        head, rest = head.split(b"\r\n\r\n", 1)
        if not re.match(rb"HTTP/1\.[01] 101", head):
            raise ConnectionError("not the Stats API (no WebSocket upgrade)")
        self._mark("websocket")
        data, parts = rest, []
        while not self._stop.is_set():
            frame, data = _ws_frame(data)
            if frame is None:
                try:
                    chunk = sock.recv(65536)
                except socket.timeout:
                    continue
                if not chunk:
                    raise ConnectionError("Rocket League closed the connection")
                data += chunk
                continue
            fin, opcode, payload = frame
            if opcode == 8:
                raise ConnectionError("Rocket League closed the connection")
            if opcode == 9:   # ping -> pong (masked, as a client must)
                sock.sendall(_ws_encode(10, payload))
                continue
            if opcode in (0, 1, 2):
                parts.append(payload)
                if fin:
                    text = b"".join(parts).decode("utf-8", "replace")
                    parts = []
                    msgs, _ = messages(text)
                    for m in msgs:
                        self._deliver(m)

    def _mark(self, mode):
        self.connected, self.mode, self.error = True, mode, None
        where = "%s:%s" % self.at if self.at else f"{self.host}:{self.port}"
        log(f"Connected to Rocket League's Stats API ({mode}, {where})")

    def _deliver(self, msg):
        self.messages += 1
        self.last_message = time.time()
        try:
            self.on_message(*unwrap(msg))
        except Exception as e:   # a bad message mustn't drop the connection
            log(f"Couldn't use a Stats API message: {e!r}", "warn")


def _refused(e):
    return isinstance(e, ConnectionRefusedError) or getattr(e, "winerror", None) == 10061 or getattr(e, "errno", None) in (61, 111, 10061)


def describe(errors, port, web_port):
    """One plain line for why nothing connected."""
    if errors and all(_refused(e) for _, _, e in errors):
        ports = " or ".join(str(p) for p in (port, web_port) if p)
        return (f"nothing is listening on port {ports}: Rocket League isn't running, or its Stats API is off "
                f"(PacketSendRate is 0 in the settings file the game reads; see the files listed below)")
    host, p, e = errors[-1]
    return f"{host}:{p}: {e}"


def _ws_frame(data):
    """((fin, opcode, payload), rest) for the first whole frame, or (None, data)."""
    if len(data) < 2:
        return None, data
    b0, b1 = data[0], data[1]
    n, i = b1 & 0x7F, 2
    if n == 126:
        if len(data) < 4:
            return None, data
        n, i = int.from_bytes(data[2:4], "big"), 4
    elif n == 127:
        if len(data) < 10:
            return None, data
        n, i = int.from_bytes(data[2:10], "big"), 10
    mask = None
    if b1 & 0x80:
        if len(data) < i + 4:
            return None, data
        mask, i = data[i:i + 4], i + 4
    if len(data) < i + n:
        return None, data
    payload = data[i:i + n]
    if mask:
        payload = bytes(b ^ mask[k % 4] for k, b in enumerate(payload))
    return (bool(b0 & 0x80), b0 & 0x0F, payload), data[i + n:]


def _ws_encode(opcode, payload):
    mask = os.urandom(4)
    n = len(payload)
    head = bytes([0x80 | opcode])
    if n < 126:
        head += bytes([0x80 | n])
    elif n < 65536:
        head += bytes([0x80 | 126]) + n.to_bytes(2, "big")
    else:
        head += bytes([0x80 | 127]) + n.to_bytes(8, "big")
    return head + mask + bytes(b ^ mask[k % 4] for k, b in enumerate(payload))


# --- turning it on ---------------------------------------------------------------

def config_files(fresh=False):
    """The Stats API settings files on this PC (that exist, or whose folder does).
    The game reads TAStatsAPI.ini over DefaultStatsAPI.ini, so all of them count."""
    found = []
    docs = os.path.join(os.path.expanduser("~"), "Documents", "My Games", "Rocket League", "TAGame", "Config")
    found.append(os.path.join(docs, "TAStatsAPI.ini"))
    onedrive = os.environ.get("OneDrive")
    if onedrive:   # (Documents moved into OneDrive)
        found.append(os.path.join(onedrive, "Documents", "My Games", "Rocket League", "TAGame", "Config", "TAStatsAPI.ini"))
    for root in install_dirs(fresh):
        cfg = os.path.join(root, "TAGame", "Config")
        found.append(os.path.join(cfg, "TAStatsAPI.ini"))
        found.append(os.path.join(cfg, "DefaultStatsAPI.ini"))
    seen, out = set(), []
    for p in found:
        key = os.path.normcase(os.path.normpath(p))
        if key in seen or not os.path.isdir(os.path.dirname(p)):
            continue
        seen.add(key)
        # (an install's TAStatsAPI.ini only counts when it's there; the Documents one is made)
        if os.path.basename(p).lower() == "tastatsapi.ini" and "my games" not in key and not os.path.isfile(p):
            continue
        out.append(p)
    return out


def read_ini(path):
    """(text, encoding) of a settings file: Unreal writes them as UTF-16 or UTF-8."""
    with open(path, "rb") as f:
        raw = f.read()
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16"), "utf-16"
    if len(raw) > 3 and raw[1:2] == b"\x00" and raw[3:4] == b"\x00":   # UTF-16 LE without a BOM
        return raw.decode("utf-16-le", "replace"), "utf-16-le"
    return raw.decode("utf-8-sig", "replace"), "utf-8"


def ini_values(text):
    """PacketSendRate, Port and WebPort in the Stats API section (None where not set)."""
    out = {"PacketSendRate": None, "Port": None, "WebPort": None}
    inside = False
    for line in text.splitlines():
        t = line.strip()
        if t.startswith("["):
            inside = t.lower() == SECTION.lower()
            continue
        if inside and "=" in t and not t.startswith(";"):
            k, v = (x.strip() for x in t.split("=", 1))
            for key in out:
                if k.lower() == key.lower():
                    try:
                        out[key] = float(v.split(";")[0]) if key == "PacketSendRate" else int(float(v.split(";")[0]))
                    except ValueError:
                        out[key] = v
    return out


def ini_status():
    """What each settings file says, and which one the game goes by."""
    files = []
    for p in config_files():
        entry = {"path": p, "exists": os.path.isfile(p)}
        if entry["exists"]:
            try:
                entry.update(ini_values(read_ini(p)[0]))
            except OSError as e:
                entry["error"] = str(e)
        files.append(entry)
    # The game: TAStatsAPI.ini over DefaultStatsAPI.ini (the user copy in Documents counts as TAStatsAPI.ini).
    used = [f for f in files if f["exists"] and f["path"].lower().endswith("tastatsapi.ini")] or \
           [f for f in files if f["exists"]]
    off = [f["path"] for f in used if not f.get("PacketSendRate")]
    for f in files:
        f["off"] = f["exists"] and not f.get("PacketSendRate")
    return {"files": files, "off": off, "ok": bool(used) and not off}


_INSTALLS = {"at": 0.0, "dirs": []}


def install_dirs(fresh=False):
    """Rocket League install folders on this PC (Epic, Steam, the running game,
    any launcher's usual folders), looked for at most every 30 s."""
    if not fresh and time.time() - _INSTALLS["at"] < 30:
        return list(_INSTALLS["dirs"])
    dirs = _find_installs()
    _INSTALLS.update(at=time.time(), dirs=dirs)
    return list(dirs)


def _find_installs():
    dirs = []
    program_data = os.environ.get("PROGRAMDATA", r"C:\ProgramData")
    manifests = os.path.join(program_data, "Epic", "EpicGamesLauncher", "Data", "Manifests")
    if os.path.isdir(manifests):
        for name in os.listdir(manifests):
            if name.endswith(".item"):
                try:
                    with open(os.path.join(manifests, name), encoding="utf-8") as f:
                        item = json.load(f)
                except (OSError, ValueError):
                    continue
                if "rocket league" in (item.get("DisplayName") or "").lower() and item.get("InstallLocation"):
                    dirs.append(item["InstallLocation"])
    for steam in (r"C:\Program Files (x86)\Steam", r"C:\Program Files\Steam"):
        libs = [steam]
        try:
            with open(os.path.join(steam, "steamapps", "libraryfolders.vdf"), encoding="utf-8") as f:
                libs += [p.replace("\\\\", "\\") for p in re.findall(r'"path"\s+"([^"]+)"', f.read())]
        except OSError:
            pass
        for lib in libs:
            d = os.path.join(lib, "steamapps", "common", "rocketleague")
            if os.path.isdir(d):
                dirs.append(d)
    # Wherever the running game is (any launcher, any folder): <install>\Binaries\Win64\RocketLeague.exe
    dirs += running_installs()
    # Ones found before (the game needn't be running to turn the API on later).
    dirs += _remembered()
    # The usual folders, on every drive.
    for drive in _drives():
        for sub in (r"Program Files\Epic Games\rocketleague", r"Epic Games\rocketleague",
                    r"Program Files (x86)\Epic Games\rocketleague", r"Games\rocketleague",
                    r"Program Files\Psyonix\rocketleague", r"Psyonix\rocketleague",
                    r"Program Files\Rocket League", r"Rocket League", r"Games\Rocket League",
                    r"SteamLibrary\steamapps\common\rocketleague"):
            d = os.path.join(drive, sub)
            if os.path.isdir(os.path.join(d, "TAGame")):
                dirs.append(d)
    seen, out = set(), []
    for d in dirs:
        key = os.path.normcase(os.path.normpath(d))
        if key not in seen and os.path.isdir(os.path.join(d, "TAGame", "Config")):
            seen.add(key)
            out.append(d)
    _remember(out)
    return out


def running_installs():
    """The install folder of a running Rocket League (whatever launcher started it)."""
    if os.name != "nt":
        return []
    found = []
    try:
        import psutil
        for proc in psutil.process_iter(["name", "exe"]):
            if (proc.info.get("name") or "").lower() == "rocketleague.exe" and proc.info.get("exe"):
                found.append(os.path.dirname(os.path.dirname(os.path.dirname(proc.info["exe"]))))
    except Exception:
        pass
    return found


_MEMO = os.path.join(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"), "SCCBroadcastEngine", "rl-installs.json")


def _remembered():
    try:
        with open(_MEMO, encoding="utf-8") as f:
            return [d for d in json.load(f) if isinstance(d, str)]
    except (OSError, ValueError):
        return []


def _remember(dirs):
    if os.name != "nt" or not dirs:
        return
    try:
        old = _remembered()
        if sorted(old) == sorted(dirs):
            return
        os.makedirs(os.path.dirname(_MEMO), exist_ok=True)
        with open(_MEMO, "w", encoding="utf-8") as f:
            json.dump(sorted(set(old) | set(dirs)), f)
    except OSError:
        pass


def _drives():
    if os.name != "nt":
        return []
    import string
    return [f"{c}:\\" for c in string.ascii_uppercase if os.path.isdir(f"{c}:\\")]


def ini_text(text, rate=30, port=DEFAULT_PORT, web_port=DEFAULT_WEB_PORT):
    """text with PacketSendRate, Port and WebPort set in the Stats API section
    (one section; anything else kept)."""
    lines = text.splitlines()
    start = next((k for k, l in enumerate(lines) if l.strip().lower() == SECTION.lower()), None)
    if start is None:
        if lines and lines[-1].strip():
            lines.append("")
        lines.append(SECTION)
        start = len(lines) - 1
    end = next((k for k in range(start + 1, len(lines)) if lines[k].strip().startswith("[")), len(lines))
    want = {"PacketSendRate": rate, "Port": port, "WebPort": web_port}
    for key, value in want.items():
        hits = [k for k in range(start + 1, end) if re.match(rf"^\s*{key}\s*=", lines[k], re.I)]
        if hits:
            lines[hits[0]] = f"{key}={value}"
            for k in reversed(hits[1:]):   # a second copy of the key could win; drop it
                del lines[k]
                end -= 1
        else:
            lines.insert(start + 1, f"{key}={value}")
            end += 1
    return "\n".join(lines) + "\n"


def set_ini(path, rate=30, port=DEFAULT_PORT, web_port=DEFAULT_WEB_PORT):
    """Writes PacketSendRate, Port and WebPort into a Stats API ini (keeping
    anything else and the file's encoding)."""
    text, enc = "", "utf-8"
    if os.path.isfile(path):
        text, enc = read_ini(path)
    out = ini_text(text, rate, port, web_port).replace("\n", "\r\n")
    data = out.encode("utf-8") if enc == "utf-8" else ("\ufeff" if enc == "utf-16" else "").encode("utf-16-le") + out.encode("utf-16-le")
    try:
        _write(path, data)
    except PermissionError:
        if os.name != "nt":
            raise
        _write_as_admin(path, data)


def _write(path, data):
    if os.path.isfile(path) and os.name == "nt":
        import stat
        try:   # (a read-only file the game can't be told about otherwise)
            os.chmod(path, stat.S_IWRITE | stat.S_IREAD)
        except OSError:
            pass
    with open(path, "wb") as f:
        f.write(data)


def _write_as_admin(path, data):
    """Program Files needs an administrator: Windows asks once (UAC) and the
    file is copied in place."""
    import subprocess
    import tempfile
    fd, tmp = tempfile.mkstemp(suffix=".ini")
    with os.fdopen(fd, "wb") as f:
        f.write(data)
    q = lambda p: p.replace("'", "''")
    inner = f"Copy-Item -LiteralPath '{q(tmp)}' -Destination '{q(path)}' -Force"
    cmd = ["powershell", "-NoProfile", "-Command",
           f"Start-Process powershell -Verb RunAs -Wait -WindowStyle Hidden -ArgumentList "
           f"'-NoProfile','-Command',\"{inner.replace(chr(34), '')}\""]
    try:
        subprocess.run(cmd, timeout=120, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    finally:
        try:
            os.remove(tmp)
        except OSError:
            pass
    text, _ = read_ini(path)
    if ini_values(text).get("PacketSendRate") in (None, 0, 0.0):
        raise PermissionError(f"Couldn't write {path} (Windows needs an administrator for it)")


def enable(rate=30, port=DEFAULT_PORT, web_port=DEFAULT_WEB_PORT):
    """Turns the Stats API on in every settings file found. ([paths written], [problems])"""
    done, failed = [], []
    for path in config_files(fresh=True):
        try:
            set_ini(path, rate, port, web_port)
            done.append(path)
        except OSError as e:
            failed.append(f"{path}: {e}")
    return done, failed
