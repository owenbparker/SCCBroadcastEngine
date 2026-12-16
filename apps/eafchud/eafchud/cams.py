"""Player webcams on the EA FC overlay.

One player a team plays at a time, so a cam belongs to a TEAM: each player
runs SCC Player Cam on their PC, picks EA FC, taps their team's logo and can
type their name (it then takes over their name on the overlay). Their cam
goes straight to the overlay over the local network (WebRTC, peer to peer);
this app only passes the connection messages between the cam and the pages
showing it (/cam?box=left, /cam?box=right), and keeps track of which team
each cam is.

A team is known by its name, as Global has it, so a cam stays with its team
when Global's sides are swapped.
"""

import json
import re
import threading
import time

from .log import log

LONG_POLL = 20          # seconds a poll waits for a message
GONE_AFTER = LONG_POLL + 15


def team_key(name):
    """A team's name as it's matched: lower case, spaces tidied."""
    return re.sub(r"\s+", " ", str(name or "")).strip().casefold()


def clean_name(text):
    """A player's name as typed ("" for none)."""
    name = re.sub(r"\s+", " ", str(text or "")).strip()
    return name[:32]


class CamHub:
    """Passes WebRTC connection messages between player cams (publishers)
    and the pages showing them (viewers), and keeps track of whose cam is whose."""

    def __init__(self):
        self._cond = threading.Condition()
        self._inbox = {}       # peer id -> [messages]
        self._seen = {}        # peer id -> last poll
        self._team = {}        # publisher id -> {"team": the team's name, "name": the player's name}
        self._label = {}       # publisher id -> camera name

    def poll(self, peer, team=None, name=None, label=None, wait=LONG_POLL):
        """A cam or a viewer checking in; waits up to `wait` seconds for
        messages. A cam passes its team's name ("" when it leaves) and the
        name its player typed."""
        if not peer or len(peer) > 64:
            raise ValueError("Bad peer id")
        deadline = time.time() + max(0.0, min(float(wait or 0), LONG_POLL))
        with self._cond:
            self._touch(peer)
            if team is not None:
                key = team_key(team)
                if key:
                    for other, t in list(self._team.items()):
                        if other != peer and team_key(t["team"]) == key:
                            self._team.pop(other)   # one cam per team: the newest wins
                            self._inbox.setdefault(other, []).append({"from": "hub", "type": "replaced"})
                was = self._team.get(peer)
                if key:
                    now = {"team": re.sub(r"\s+", " ", str(team)).strip()[:80], "name": clean_name(name)}
                    if not was or team_key(was["team"]) != key:
                        log(f"Player cam connected: {now['team']}" + (f" ({now['name']})" if now["name"] else "")
                            + (f", {label}" if label else ""))
                    self._team[peer] = now
                else:
                    if was:
                        log(f"Player cam left: {was['team']}")
                    self._team.pop(peer, None)
                if label is not None:
                    self._label[peer] = str(label)[:60]
                elif not key:
                    self._label.pop(peer, None)
            while not self._inbox.get(peer) and time.time() < deadline:
                self._cond.wait(deadline - time.time())
                self._touch(peer)
            return {"team": (self._team.get(peer) or {}).get("team"), "messages": self._inbox.pop(peer, [])}

    def send(self, to, sender, data, ip=None):
        """A message for a peer. ip: where the sender is, as this app sees it
        (WebRTC hides a PC's own address behind a ".local" name that doesn't
        reach across networks: the other end puts this address in its place)."""
        if not isinstance(data, dict) or len(json.dumps(data)) > 64 * 1024:
            raise ValueError("Bad message")
        with self._cond:
            if to not in self._seen:
                raise ValueError("That cam or page isn't connected")
            box = self._inbox.setdefault(to, [])
            box.append({**data, "from": sender, **({"ip": ip} if ip else {})})
            del box[:-50]
            self._cond.notify_all()

    def _touch(self, peer):
        now = time.time()
        self._seen[peer] = now
        for p, t in list(self._seen.items()):
            if now - t > GONE_AFTER:
                for d in (self._seen, self._inbox, self._label):
                    d.pop(p, None)
                gone = self._team.pop(p, None)
                if gone:
                    log(f"Player cam disconnected: {gone['team']}")

    def publishers(self):
        """[{"id", "team", "name", "label"}] of the cams connected now, each with a team."""
        with self._cond:
            now = time.time()
            return [{"id": p, "team": t["team"], "name": t["name"], "label": self._label.get(p, "")}
                    for p, t in self._team.items() if now - self._seen.get(p, 0) < GONE_AFTER]

    def all_cams(self):
        """Every cam connected, with or without a team yet (the GFX Engine's
        Camera Control Room): [{"id", "team", "label"}]."""
        with self._cond:
            now = time.time()
            return [{"id": p, "team": (self._team.get(p) or {}).get("team", ""), "label": label}
                    for p, label in self._label.items() if now - self._seen.get(p, 0) < GONE_AFTER]
