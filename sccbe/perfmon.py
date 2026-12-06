"""Settings > Performance: where this PC's CPU and memory go while a match is on.

Asked for only while the panel is open (it asks every couple of seconds) or a
recording runs (every second for 2 minutes): nothing here runs otherwise.

  - Programs: this app, its game HUDs running as programs of their own, the
    app window's WebView2 processes, and OBS (with its browser sources'
    processes) and vMix (with its browser processes) when they're running:
    CPU (% of one core, and of the whole PC) and memory each. Needs psutil;
    without it the panel says so and shows the rest.
  - Threads: this app's (and each HUD program's) Python threads by name with
    their CPU, so a reader loop can be told from the web servers.
  - Stalls: how late a 20 ms sleep wakes in each program (Python runs one
    thread at a time: a long wait means something held it).
  - Timings: the VALORANT reader's stages (capture, agent select, the frame
    read, text recognition, kill feed, its loops), from its /api/perf.
  - Pages: the overlay pages' own frame rates and long frames (the VALORANT
    HUD's and the GFX Engine's outputs, wherever they're shown).

A recording is saved as data/shell/perf/perf-YYYYMMDD-HHMMSS.json.
"""

import json
import os
import socket
import sys
import threading
import time
import urllib.request

from scc_shared import perf

from .log import log
from .version import VERSION

try:
    import psutil
except Exception:   # (the panel says what's missing)
    psutil = None

OBS = {"obs64.exe", "obs32.exe", "obs.exe", "obs"}
VMIX = {"vmix64.exe", "vmix.exe", "vmix"}
WEBVIEW = {"msedgewebview2.exe", "msedgewebview2"}
RECORD_SECONDS = 120
FIND_EVERY = 10.0        # seconds between looks for OBS and vMix among every program
PARTS_WITH_PERF = ("val", "engine")   # parts whose server answers /api/perf


class Monitor:
    def __init__(self, shell, folder):
        self.shell = shell
        self.folder = folder
        self._cpu = {}            # (pid, create_time) -> (cpu seconds, at)
        self._threads = {}        # (pid, thread id) -> (cpu seconds, at)
        self._procs = {}          # pid -> psutil.Process (kept: create_time and handles)
        self._found = (0.0, [])   # (when, [(group, root pid)]) OBS and vMix
        self._last = None
        self._lock = threading.Lock()
        self.recording = None     # {"started", "until", "samples": [...]}
        self.last_file = None

    # --- one look ------------------------------------------------------------------

    def sample(self, max_age=0.5):
        """Everything, now (or the look made under max_age seconds ago)."""
        with self._lock:
            if self._last and time.monotonic() - self._last[0] < max_age:
                return self._last[1]
            out = self._sample()
            self._last = (time.monotonic(), out)
            return out

    def _sample(self):
        now = time.time()
        out = {"time": now, "version": VERSION, "pc": socket.gethostname(), "platform": sys.platform,
               "psutil": psutil is not None, "cpus": os.cpu_count() or 1, "programs": [], "threads": {},
               "stalls": [], "timers": {}, "pages": []}
        if psutil is not None:
            try:
                vm = psutil.virtual_memory()
                out["ram"] = {"total_mb": round(vm.total / 1048576), "used_pct": vm.percent}
                out["cpu_total_pct"] = psutil.cpu_percent(None)
            except Exception:
                pass
        reports, out["pages"] = self._reports()
        out["programs"] = self._programs()
        for rep in reports:
            pid = rep.get("pid")
            name = rep.get("_label") or str(pid)
            out["stalls"].append(dict(rep.get("stall") or {}, program=name, pid=pid))
            if rep.get("native") is not None:
                out.setdefault("native", []).append(dict(rep["native"], program=name))
            out["threads"][name] = self._thread_cpu(pid, rep.get("threads") or [])
            for group, timers in (rep.get("timers") or {}).items():
                if timers:
                    out["timers"][group] = timers
        out["recording"] = self.recording_info()
        return out

    def _reports(self):
        """(what each program says about itself (perf.report()), the pages'
        frame reports): this app, each part with an /api/perf (in this app or
        its own program), and the game HUDs running as programs of their own
        (in their status)."""
        own = perf.report("shell")
        own["_label"] = "SCC Broadcast Engine"
        by_pid = {own["pid"]: own}
        frames = []
        for part in self.shell.parts:
            if part.status != "on":
                continue
            if part.proc is not None:
                part.look()
                rep = (part.child or {}).get("perf")
                if rep and rep.get("pid"):
                    rep = dict(rep, _label=f"{part.title} (own program)")
                    by_pid.setdefault(rep["pid"], rep)
            if part.key in PARTS_WITH_PERF:
                try:
                    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
                    with opener.open(f"http://127.0.0.1:{part.port}/api/perf", timeout=2) as r:
                        rep = json.loads(r.read())
                except Exception:
                    continue
                frames += rep.get("frames") or []
                pid = rep.get("pid")
                if pid in by_pid:
                    for group, timers in (rep.get("timers") or {}).items():
                        by_pid[pid].setdefault("timers", {})[group] = timers
                else:
                    by_pid[pid] = dict(rep, _label=f"{part.title} (own program)")
        return list(by_pid.values()), frames

    def _thread_cpu(self, pid, threads):
        """[{name, cpu}] busiest first: % of one core since the last look."""
        now = time.monotonic()
        out = []
        for t in threads:
            if t.get("cpu_s") is None:
                out.append({"name": t.get("name"), "cpu": None})
                continue
            key = (pid, t.get("id"))
            before = self._threads.get(key)
            self._threads[key] = (t["cpu_s"], now)
            cpu = None
            if before and now > before[1]:
                cpu = round(max(0.0, (t["cpu_s"] - before[0]) / (now - before[1]) * 100), 1)
            out.append({"name": t.get("name"), "cpu": cpu, "cpu_s": t["cpu_s"]})
        out.sort(key=lambda t: -(t["cpu"] or 0))
        return out

    # --- programs (psutil) ----------------------------------------------------------------

    def _proc(self, pid):
        p = self._procs.get(pid)
        if p is None:
            p = self._procs[pid] = psutil.Process(pid)
        return p

    def _usage(self, p):
        """(cpu % of one core since the last look, memory MB) of one process."""
        now = time.monotonic()
        with p.oneshot():
            ct = p.cpu_times()
            rss = p.memory_info().rss
            key = (p.pid, p.create_time())
        total = ct.user + ct.system
        before = self._cpu.get(key)
        self._cpu[key] = (total, now)
        cpu = round(max(0.0, (total - before[0]) / (now - before[1]) * 100), 1) if before and now > before[1] else None
        return cpu, round(rss / 1048576, 1)

    def _row(self, group, label, procs):
        """One line of the table: a program (and the processes under it)."""
        each, cpu, ram, known = [], 0.0, 0.0, True
        for p in procs:
            try:
                c, m = self._usage(p)
                name = p.name()
            except Exception:
                continue
            each.append({"pid": p.pid, "name": name, "cpu": c, "ram_mb": m})
            if c is None:
                known = False
            cpu += c or 0
            ram += m
        if not each:
            return None
        return {"group": group, "label": label, "count": len(each), "cpu": round(cpu, 1) if known else None,
                "ram_mb": round(ram, 1), "processes": sorted(each, key=lambda e: -(e["cpu"] or 0))}

    def _family(self, root):
        try:
            return [root] + root.children(recursive=True)
        except Exception:
            return [root]

    def _programs(self):
        if psutil is None:
            return []
        rows = []
        try:
            me = self._proc(os.getpid())
        except Exception:
            return []
        mine = self._family(me)
        child_pids = {}
        for part in self.shell.parts:
            if part.proc is not None:
                child_pids[part.proc.pid] = part
        rows.append(self._row("app", "SCC Broadcast Engine", [me]))
        under_parts = set()
        for pid, part in child_pids.items():
            try:
                fam = self._family(self._proc(pid))
            except Exception:
                continue
            under_parts.update(p.pid for p in fam)
            # (its own program, and the window it opens over the game)
            rows.append(self._row("part", f"{part.title} (own program)", fam))
        rest = [p for p in mine[1:] if p.pid not in under_parts]
        web, other = [], []
        for p in rest:
            try:
                (web if p.name().lower() in WEBVIEW else other).append(p)
            except Exception:
                pass
        rows.append(self._row("webview", "App window (WebView2)", web))
        rows.append(self._row("other", "Tools the app runs (FFmpeg, MediaMTX...)", other))
        for group, label, root in self._find_obs_vmix():
            rows.append(self._row(group, label, self._family(root)))
        # (forget processes that have gone)
        alive = {p["pid"] for r in rows if r for p in r["processes"]}
        for pid in [pid for pid in self._procs if pid not in alive and pid != os.getpid()]:
            self._procs.pop(pid, None)
        return [r for r in rows if r]

    def _find_obs_vmix(self):
        """[(group, label, root process)] for OBS and vMix (looked for every FIND_EVERY s)."""
        when, found = self._found
        if time.monotonic() - when > FIND_EVERY:
            found = []
            try:
                for p in psutil.process_iter(["name", "ppid"]):
                    name = (p.info.get("name") or "").lower()
                    if name in OBS:
                        found.append(("obs", "OBS (with its browser sources)", p.pid))
                    elif name in VMIX:
                        found.append(("vmix", "vMix (with its browser inputs)", p.pid))
            except Exception:
                pass
            self._found = (time.monotonic(), found)
        out = []
        for group, label, pid in found:
            try:
                p = self._proc(pid)
                if p.is_running():
                    out.append((group, label, p))
            except Exception:
                continue
        return out

    # --- recording ----------------------------------------------------------------------------

    def recording_info(self):
        r = self.recording
        return {"on": bool(r), "left": max(0, round(r["until"] - time.time())) if r else 0,
                "seconds": RECORD_SECONDS, "file": self.last_file, "folder": self.folder}

    def record(self, seconds=RECORD_SECONDS):
        """Every second for seconds, then saved. Returns at once."""
        if self.recording:
            return self.recording_info()
        start = time.time()
        self.recording = {"started": start, "until": start + seconds, "samples": []}
        threading.Thread(target=self._record, args=(self.recording,), name="perf-recording", daemon=True).start()
        log(f"Performance: recording {seconds} s")
        return self.recording_info()

    def _record(self, rec):
        try:
            while time.time() < rec["until"] and self.recording is rec:
                t0 = time.monotonic()
                try:
                    rec["samples"].append(self.sample(max_age=0.2))
                except Exception as e:
                    rec["samples"].append({"time": time.time(), "error": repr(e)})
                time.sleep(max(0.0, 1.0 - (time.monotonic() - t0)))
            self.last_file = self.save(rec)
            log(f"Performance: saved {self.last_file}")
        except Exception as e:
            log(f"Performance: couldn't save the recording ({e!r})", "error")
        finally:
            if self.recording is rec:
                self.recording = None

    def save(self, rec):
        os.makedirs(self.folder, exist_ok=True)
        name = time.strftime("perf-%Y%m%d-%H%M%S.json", time.localtime(rec["started"]))
        path = os.path.join(self.folder, name)
        doc = {"what": "SCC Broadcast Engine performance recording", "version": VERSION,
               "pc": socket.gethostname(), "started": rec["started"], "seconds": round(time.time() - rec["started"], 1),
               "samples": rec["samples"], "summary": summarise(rec["samples"])}
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(doc, f, indent=1)
        os.replace(tmp, path)
        return path


def summarise(samples):
    """Per program: average and highest CPU and memory over a recording; the
    worst stall seen in each program."""
    progs, stalls = {}, {}
    for s in samples:
        for r in s.get("programs") or []:
            e = progs.setdefault(r["label"], {"cpu": [], "ram_mb": []})
            if r.get("cpu") is not None:
                e["cpu"].append(r["cpu"])
            e["ram_mb"].append(r.get("ram_mb") or 0)
        for st in s.get("stalls") or []:
            name = st.get("program")
            if st.get("max") is not None:
                stalls[name] = max(stalls.get(name, 0), st["max"])
    out = {}
    for label, e in progs.items():
        c, m = e["cpu"], e["ram_mb"]
        out[label] = {"cpu_avg": round(sum(c) / len(c), 1) if c else None, "cpu_max": max(c) if c else None,
                      "ram_avg_mb": round(sum(m) / len(m), 1) if m else None, "ram_max_mb": max(m) if m else None}
    return {"programs": out, "worst_stall_ms": stalls}
