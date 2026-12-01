"""Keeping what's on air steady through the odd misread.

The spectated player is read off the observer's screen several times a
second: the observer card's portrait (the agent and side), else the name by
their health. An ability's flash over the card, the card sliding as the
observer switches, a name half read: any one look can come out as nobody, or
as someone else, and the player cam popped out and back in (owen,
2026-12-01). So:

  - on the observer PC, a new card counts once it's been seen twice running
    (a tenth of a second apart), and the card gone counts only after it's
    stayed gone a moment (Steady);
  - on the GFX PC, a reading that names nobody it knows keeps the player
    already on air a little longer (ObservedKeeper).
"""

import time


class Steady:
    """A value read again and again (None: nothing there). Something new
    over nothing shows straight away; a change from one thing to another
    once it's been read `confirm` times running; nothing, once it's lasted
    `lose_after` seconds."""

    def __init__(self, confirm=2, lose_after=0.8):
        self.confirm, self.lose_after = confirm, lose_after
        self.value = None
        self._pending, self._count, self._gone_at = None, 0, None

    def see(self, value, now=None):
        now = time.time() if now is None else now
        if value is None:
            self._pending, self._count = None, 0
            if self.value is not None:
                if self._gone_at is None:
                    self._gone_at = now
                if now - self._gone_at >= self.lose_after:
                    self.value, self._gone_at = None, None
            return self.value
        self._gone_at = None
        if value == self.value or self.value is None:
            self.value, self._pending, self._count = value, None, 0
            return self.value
        self._count = self._count + 1 if value == self._pending else 1
        self._pending = value
        if self._count >= self.confirm:
            self.value, self._pending, self._count = value, None, 0
        return self.value

    def reset(self):
        self.value, self._pending, self._count, self._gone_at = None, None, 0, None


class ObservedKeeper:
    """Who's on air as spectated, from the observer's readings. A reading
    that says someone the HUD can't place (a name read wrong, a card whose
    agent nobody has) keeps the last player for HOLD seconds; a reading of
    nobody at all (free cam: the observer PC has already waited to be sure)
    clears it, as does no reading for `stale` seconds."""

    HOLD = 2.0

    def __init__(self):
        self.current = None
        self._good_at = 0.0

    def see(self, who, blank, at, now=None, stale=3.0):
        """who: {"team", "slot"} the reading matched, or None. blank: the
        reading had nothing in it. at: when it came."""
        now = time.time() if now is None else now
        if now - at >= stale:
            self.current = None
        elif who:
            self.current, self._good_at = {"team": who["team"], "slot": who["slot"]}, now
        elif blank or now - self._good_at >= self.HOLD:
            self.current = None
        return dict(self.current) if self.current else None
