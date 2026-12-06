"""Self-update for SCC Broadcast Engine, from GitHub releases: one updater
for the engine, every game HUD, HUD Builder and Multistream.

On launch the app asks GitHub for the latest release of this repository.
If it's newer than the running copy, the control panel offers it. Installing
downloads the release zip (checking its SHA-256 when GitHub provides one),
unpacks it next to the app, then hands over to a small script that waits
for the app to close, copies the new files in (leaving the data folder, where
every part keeps its settings and graphics, alone) and starts the new version.
"""

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import zipfile

from .config import APP_DIR, FROZEN
from .log import log
from .version import VERSION

REPO = "owenbparker/SCCBroadcastEngine"
LATEST_URL = f"https://api.github.com/repos/{REPO}/releases/latest"
ASSET_NAME = "SCCBroadcastEngine-windows.zip"
EXE_NAME = "SCCBroadcastEngine.exe"
UPDATE_DIR = os.path.join(APP_DIR, "_update")

# The version the last update replaced, kept so the app can go back to it.
PREVIOUS_DIR = os.path.join(os.path.dirname(UPDATE_DIR), "_previous")
PREVIOUS_MARK = "scc-previous-version.txt"
# The update channel: Stable = normal releases (from main); Nightly = the
# newest build, test builds (GitHub pre-releases, from other branches)
# included. A file of this name next to the app picks Nightly (Settings >
# Updates writes and deletes it; it was the old "test builds" opt-in, so a PC
# that had opted in stays on Nightly).
TEST_CHANNEL_FILE = os.path.join(os.path.dirname(UPDATE_DIR), "test-channel.txt")
CHANNELS = ("stable", "nightly")
RELEASES_URL = f"https://api.github.com/repos/{REPO}/releases"


def previous_version():
    """The version kept by the last update (what "Go back" restores), or None."""
    try:
        with open(os.path.join(PREVIOUS_DIR, PREVIOUS_MARK), encoding="utf-8") as f:
            version = f.read().strip()
    except OSError:
        return None
    return version if version and os.path.isdir(os.path.join(PREVIOUS_DIR, "_internal")) else None


def test_channel():
    return os.path.isfile(TEST_CHANNEL_FILE)


def channel():
    """"nightly" or "stable"."""
    return "nightly" if test_channel() else "stable"


def set_channel(name):
    """Pick the update channel (kept next to the app, so it survives updates)."""
    if name not in CHANNELS:
        raise ValueError(f"No update channel called {name!r}: pick stable or nightly")
    if name == "nightly":
        with open(TEST_CHANNEL_FILE, "w", encoding="utf-8") as f:
            f.write("Nightly: this PC updates to the newest build, test builds included. "
                    "Delete this file (or pick Stable in Settings > Updates) for normal releases only.\n")
    elif os.path.isfile(TEST_CHANNEL_FILE):
        os.remove(TEST_CHANNEL_FILE)
    log(f"Update channel: {name}")


def parse_version(text):
    """"v1.0.12" -> (1, 0, 12). Anything unnumbered (a dev build) -> (0,)."""
    numbers = re.findall(r"\d+", text or "")
    return tuple(int(n) for n in numbers) if numbers and re.match(r"v?\d", text or "") else (0,)


def is_newer(latest, current):
    return parse_version(latest) > parse_version(current)


class Updater:
    def __init__(self):
        self.current = VERSION
        self.latest = None
        self.notes = ""
        self.asset = None
        self.latest_channel = None   # the channel self.latest was found on
        self.current_nightly = None  # is the running version a test build (a pre-release)? None: not known
        self.status = "idle"      # idle, checking, downloading, installing, error
        self.check_error = None   # why the last check for updates failed
        self.progress = 0
        self.error = None
        # Only the packaged app can replace itself.
        self.can_install = FROZEN and sys.platform == "win32"
        self.on_exit = None       # set by the window, to close it for the restart
        self.work_dir = UPDATE_DIR
        self._lock = threading.Lock()
        # Set by the app: says why now is a bad time to restart (a match on),
        # or returns None. Updating and going back wait until it is None.
        self.busy = None

    def info(self):
        previous = previous_version()
        return {"current": self.current, "latest": self.latest, "notes": self.notes,
                "available": self._available(),
                "switch": self._switch(),
                "can_install": self.can_install, "status": self.status,
                "progress": self.progress, "error": self.error, "check_error": self.check_error,
                "previous": previous if previous != self.current else None,
                "channel": channel(), "current_nightly": self.current_nightly, "busy": self._busy()}

    def _switch(self):
        """The latest release isn't newer, but this is a test build and the
        PC is on Stable now: installing the latest release goes back to it."""
        return bool(self.latest and self.asset and channel() == "stable" and self.latest_channel == "stable"
                    and self.current_nightly and self.latest != self.current
                    and not is_newer(self.latest, self.current))

    def _available(self):
        if not (self.latest and self.asset):
            return False
        if self.latest_channel is not None and self.latest_channel != channel():
            return False   # (found on the other channel: checked again when the channel changes)
        return is_newer(self.latest, self.current) or self._switch()

    def set_channel(self, name):
        set_channel(name)
        self.latest, self.asset, self.notes, self.latest_channel = None, None, "", None
        self.check()

    def _busy(self):
        try:
            return (self.busy() if self.busy else None) or None
        except Exception as e:
            log(f"Couldn't tell whether a match is on: {e!r}", "warn")
            return None

    # --- checking --------------------------------------------------------

    def check_in_background(self):
        threading.Thread(target=self.check, daemon=True).start()

    def check(self):
        self.status, self.error, self.check_error = "checking", None, None
        which = channel()
        try:
            release = self._get(LATEST_URL if which == "stable" else RELEASES_URL + "?per_page=1")
            if isinstance(release, list):   # (Nightly: the newest build, test or not)
                release = release[0] if release else {}
            if which == "stable" and self.current_nightly is None and parse_version(self.current) != (0,):
                # (is the running version a test build? then Stable offers the latest release even
                # when its number is lower: test builds and releases count up together)
                try:
                    mine = self._get(f"{RELEASES_URL}/tags/{self.current}")
                    self.current_nightly = bool(mine.get("prerelease"))
                except urllib.error.HTTPError as e:
                    if e.code == 404:
                        self.current_nightly = False
                except Exception:
                    pass
        except urllib.error.HTTPError as e:
            self.status = "idle"
            if e.code == 404:
                log("No releases published on GitHub yet")
            else:
                self.check_error = f"GitHub said {e.code}"
                log(f"Couldn't check for updates (GitHub said {e.code})", "warn")
            return
        except Exception as e:
            self.status = "idle"
            self.check_error = str(getattr(e, "reason", e))
            log(f"Couldn't check for updates ({self.check_error})", "warn")
            return
        self.latest = release.get("tag_name")
        self.latest_channel = which
        self.notes = (release.get("body") or "").strip()
        self.asset = next((a for a in release.get("assets", []) if a.get("name") == ASSET_NAME), None)
        self.status = "idle"
        if self.info()["available"]:
            log(f"Update available: {self.latest} (you have {self.current})")
        else:
            log(f"SCC Broadcast Engine {self.current} is up to date")

    def _get(self, url):
        request = urllib.request.Request(url, headers={
            "Accept": "application/vnd.github+json", "User-Agent": f"SCC-Broadcast-Engine/{self.current}"})
        with urllib.request.urlopen(request, timeout=10) as r:
            return json.loads(r.read().decode("utf-8"))

    # --- installing ------------------------------------------------------

    def install_in_background(self):
        if not self.can_install:
            raise ValueError("Updates can only be installed in the desktop app")
        if not self.info()["available"]:
            raise ValueError("No update available")
        busy = self._busy()
        if busy:
            raise ValueError(f"{busy}. Update once it's over (updating restarts the app).")
        with self._lock:
            if self.status in ("downloading", "installing"):
                return
            self.status, self.progress, self.error = "downloading", 0, None
        threading.Thread(target=self._install, daemon=True).start()

    def _install(self):
        try:
            zip_path = self._download()
            self.status = "installing"
            new_dir = self._unpack(zip_path)
            script = self._write_script(new_dir)
            log(f"Installing {self.latest} - SCC Broadcast Engine will restart")
            # Hidden console, own process group so it outlives the app.
            subprocess.Popen(["cmd", "/c", script], cwd=os.path.dirname(os.path.abspath(sys.executable)),
                             creationflags=0x08000000 | 0x00000200)
            (self.on_exit or (lambda: os._exit(0)))()
        except Exception as e:
            self.status, self.error = "error", f"{type(e).__name__}: {e}"
            log(f"Update failed: {self.error}", "error")

    def _download(self):
        # A fresh folder per attempt: a previous update's files can still be in
        # use (or locked) for a while, and must never block this one.
        os.makedirs(UPDATE_DIR, exist_ok=True)
        for old in os.listdir(UPDATE_DIR):
            shutil.rmtree(os.path.join(UPDATE_DIR, old), ignore_errors=True)
        self.work_dir = os.path.join(UPDATE_DIR, f"{self.latest}-{int(time.time())}")
        os.makedirs(self.work_dir)
        path = os.path.join(self.work_dir, ASSET_NAME)
        total = self.asset.get("size") or 0
        digest = hashlib.sha256()
        request = urllib.request.Request(self.asset["browser_download_url"],
                                         headers={"User-Agent": f"SCC-Broadcast-Engine/{self.current}"})
        with urllib.request.urlopen(request, timeout=30) as r, open(path, "wb") as f:
            done = 0
            while True:
                chunk = r.read(256 * 1024)
                if not chunk:
                    break
                f.write(chunk)
                digest.update(chunk)
                done += len(chunk)
                if total:
                    self.progress = min(99, int(done * 100 / total))
        expected = (self.asset.get("digest") or "").removeprefix("sha256:")
        if expected and digest.hexdigest() != expected:
            raise ValueError("Download didn't match GitHub's checksum; try again")
        self.progress = 100
        return path

    def _unpack(self, zip_path):
        new_dir = os.path.join(self.work_dir, "new")
        with zipfile.ZipFile(zip_path) as z:
            for name in z.namelist():  # refuse paths that climb out of the folder
                target = os.path.normpath(os.path.join(new_dir, name))
                if not target.startswith(os.path.normpath(new_dir) + os.sep):
                    raise ValueError(f"Unexpected file in update: {name}")
            z.extractall(new_dir)
        if not os.path.isfile(os.path.join(new_dir, EXE_NAME)):
            raise ValueError(f"The update doesn't contain {EXE_NAME}")
        return new_dir

    def _write_script(self, new_dir):
        app_dir = APP_DIR
        script = os.path.join(self.work_dir, "apply-update.bat")
        prev = PREVIOUS_DIR
        keep = "".join(f'copy /y "{app_dir}\\{n}" "{prev}\\{n}" >nul\n' for n in sorted(os.listdir(new_dir) if os.path.isdir(new_dir) else [])
                       if os.path.isfile(os.path.join(new_dir, n)))
        with open(script, "w", encoding="utf-8") as f:
            f.write(f"""@echo off
rem SCC Broadcast Engine updater: waits for the app to close, copies in the
rem new version (the data folder is left alone), then restarts it.
:wait
tasklist /FI "PID eq {os.getpid()}" 2>nul | find "{os.getpid()}" >nul && (ping -n 2 127.0.0.1 >nul & goto wait)
rem Keep the running version, so the app can go back to it ("Go back to ...")
if exist "{prev}" rmdir /s /q "{prev}"
robocopy "{app_dir}\\_internal" "{prev}\\_internal" /MIR /R:3 /W:1 /NFL /NDL /NJH /NJS /NP >nul
{keep}echo {self.current}> "{prev}\\{PREVIOUS_MARK}"
robocopy "{new_dir}\\_internal" "{app_dir}\\_internal" /MIR /R:3 /W:1 /NFL /NDL /NJH /NJS /NP >nul
robocopy "{new_dir}" "{app_dir}" /XD _internal data _update /R:3 /W:1 /NFL /NDL /NJH /NJS /NP >nul
start "" "{app_dir}\\{EXE_NAME}"
""")
        return script


    # --- going back ------------------------------------------------------

    def rollback_in_background(self):
        """Put back the version the last update replaced (kept in _previous)
        and restart into it."""
        if not self.can_install:
            raise ValueError("Going back only works in the desktop app")
        previous = previous_version()
        if not previous or previous == self.current:
            raise ValueError("There's no earlier version kept to go back to")
        busy = self._busy()
        if busy:
            raise ValueError(f"{busy}. Go back once it's over (it restarts the app).")
        with self._lock:
            if self.status in ("downloading", "installing"):
                return
            self.status, self.error = "installing", None
        try:
            os.makedirs(UPDATE_DIR, exist_ok=True)
            self.work_dir = os.path.join(UPDATE_DIR, f"go-back-{int(time.time())}")
            os.makedirs(self.work_dir)
            script = self._write_rollback_script()
            log(f"Going back to {previous} - the app will restart")
            subprocess.Popen(["cmd", "/c", script], cwd=os.path.dirname(os.path.abspath(sys.executable)),
                             creationflags=0x08000000 | 0x00000200)
        except Exception as e:
            self.status, self.error = "error", f"{type(e).__name__}: {e}"
            log(f"Going back failed: {self.error}", "error")
            raise
        threading.Thread(target=lambda: (time.sleep(0.5), (self.on_exit or (lambda: os._exit(0)))()), daemon=True).start()

    def _write_rollback_script(self):
        app_dir = APP_DIR
        prev = PREVIOUS_DIR
        script = os.path.join(self.work_dir, "go-back.bat")
        with open(script, "w", encoding="utf-8") as f:
            f.write(f"""@echo off
rem Goes back to the version the last update replaced: waits for the app to
rem close, copies the kept version in (settings and data are left alone),
rem then restarts it.
:wait
tasklist /FI "PID eq {os.getpid()}" 2>nul | find "{os.getpid()}" >nul && (ping -n 2 127.0.0.1 >nul & goto wait)
robocopy "{prev}\\_internal" "{app_dir}\\_internal" /MIR /R:3 /W:1 /NFL /NDL /NJH /NJS /NP >nul
robocopy "{prev}" "{app_dir}" /XD _internal /XF {PREVIOUS_MARK} /R:3 /W:1 /NFL /NDL /NJH /NJS /NP >nul
start "" "{app_dir}\\{EXE_NAME}"
""")
        return script

def clean_up_old_update():
    """Remove the previous update's download once the new version is running.
    Waits a bit first: the script that just installed us may still be finishing."""
    def clean():
        time.sleep(30)
        shutil.rmtree(UPDATE_DIR, ignore_errors=True)
    if FROZEN and os.path.isdir(UPDATE_DIR):
        threading.Thread(target=clean, daemon=True).start()
