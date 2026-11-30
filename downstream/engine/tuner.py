"""Automatic connections: how many a download should have, worked out for it and changed as it goes.

Where it starts (Network.recommend) depends on the file (its size, and whether the server can send parts of
it), on how fast this computer's internet connection has been lately, and on what suited the same server
earlier. From there a Tuner tries a few more, keeps them if everything gets faster, and goes back if not; it
tries again from time to time, and at once when the speed changes a lot. When a server refuses a connection,
it settles for what the server does allow.

What counts is the speed of all the downloads together. Two downloads sharing a connection to the internet
could otherwise each take speed from the other by opening more and more connections, so they also take turns.

Nothing here opens a connection or keeps the time: the download's own thread calls tick() a few times a second.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass
from typing import Hashable

MOST = 32
STEPS = (1, 2, 3, 4, 6, 8, 12, 16, 24, MOST)
FEWEST = 2  # what it goes down to by itself: with one connection, a stall stops everything
MB = 1024 * 1024
# What to start with on a server not met before, by the speed of the internet connection.
BY_SPEED = ((1 * MB, 2), (4 * MB, 4), (20 * MB, 6), (60 * MB, 8))
FAST = 12
UNKNOWN_SPEED = 4


def step_from(n: int, by: int) -> int:
    """The number of connections that many steps up (or down) from n."""
    if by > 0:
        higher = [s for s in STEPS if s > n]
        return higher[min(by, len(higher)) - 1] if higher else MOST
    lower = [s for s in reversed(STEPS) if s < n]
    return lower[min(-by, len(lower)) - 1] if lower else 1


@dataclass
class Host:
    """What's known about a server, while Downstream runs (it isn't saved: it would say what was downloaded)."""

    best: int = 0  # the number that suited it last (0: not known)
    limit: int = MOST  # it refused more than this...
    until: float = 0.0  # ...and isn't asked for more before this
    refusals: int = 0

    def allowed(self, now: float) -> int:
        return self.limit if now < self.until else MOST

    def refused(self, limit: int, now: float) -> None:
        """It turned away more than `limit` connections: ask for no more for a while (longer each time)."""
        self.refusals += 1
        self.limit = max(1, min(limit, MOST))
        self.until = now + min(1800.0, 60.0 * 2 ** (self.refusals - 1))
        if self.best > self.limit:
            self.best = self.limit


class Network:
    """What the downloads have found out about the internet connection and the servers."""

    FORGET = 1800.0  # seconds of slower downloading for an old record to fade
    WINDOW = 1.5  # seconds measured at a time
    MAX_HOSTS = 200

    def __init__(self, speed: float = 0.0):
        self.speed = max(0.0, speed)  # bytes/s: the fastest it has been, lately
        self.hosts: dict[str, Host] = {}
        self._lock = threading.Lock()
        self._turn: Tuner | None = None
        self._turn_until = 0.0
        self._mark: tuple[float, int, Hashable] | None = None

    def host(self, name: str) -> Host:
        with self._lock:
            host = self.hosts.get(name)
            if host is None:
                if len(self.hosts) >= self.MAX_HOSTS:
                    self.hosts.pop(next(iter(self.hosts)))
                host = self.hosts[name] = Host()
            return host

    def observe(self, now: float, received: int, group: Hashable, limited: bool) -> None:
        """received: what the downloads in `group` have received altogether. Called a few times a second."""
        mark = self._mark
        if not group or limited or mark is None or mark[2] != group or received < mark[1]:
            self._mark = (now, received, group) if group and not limited else None
            return
        seconds = now - mark[0]
        if seconds < self.WINDOW:
            return
        speed = (received - mark[1]) / seconds
        if speed >= self.speed:
            self.speed = speed
        elif speed > 0:
            self.speed -= (self.speed - speed) * min(1.0, seconds / self.FORGET)
        self._mark = (now, received, group)

    def recommend(self, host: str, size: int | None, resumable: bool | None, min_piece: int, now: float,
                  speed_limit: int = 0) -> int:
        """How many connections suit a download, before it starts."""
        if not resumable or not size:
            return 1  # the server can't send parts of it
        known = self.hosts.get(host)
        speed = self.speed
        if speed_limit and (not speed or speed_limit < speed):
            speed = float(speed_limit)
        if known is not None and known.best:
            n = known.best
        elif speed:
            n = next((n for below, n in BY_SPEED if speed < below), FAST)
        else:
            n = UNKNOWN_SPEED
        if speed and size / speed < 4:  # over before more connections would be worth opening
            n = min(n, 4)
        if known is not None:
            n = min(n, known.allowed(now))
        return max(1, min(n, size // max(1, min_piece), MOST))

    # ---- one at a time

    def take_turn(self, tuner: "Tuner", now: float) -> bool:
        with self._lock:
            if self._turn is None or self._turn is tuner or now > self._turn_until:
                self._turn, self._turn_until = tuner, now + 15.0
                return True
            return False

    def end_turn(self, tuner: "Tuner") -> None:
        with self._lock:
            if self._turn is tuner:
                self._turn = None


class Tuner:
    SETTLE = 1.0  # seconds for a new number of connections to get going...
    MEASURE = 2.0  # ...and then to see how fast it is
    PATIENCE = 5.0  # seconds to wait for the connections to open
    RECHECK = 30.0  # seconds until it tries again (longer each time, if that doesn't help)
    MAX_RECHECK = 300.0
    CHANGED = 3  # measurements in a row that say the speed has changed

    def __init__(self, network: Network, host: Host, start: int, now: float):
        self.network, self.host = network, host
        self.n = max(1, min(start, MOST))  # how many connections to have
        self.trial = ""  # "", "up" or "down"
        self.settled = False
        self.news: list[str] = []  # what it did, for the download's log
        self._first = True  # nothing tried yet
        self._stride = 1
        self._gained = False  # this round of trying found something better
        self._base_n, self._base = self.n, 0.0  # what a trial is measured against
        self._recheck = self.RECHECK
        self._check_at = 0.0
        self._different = 0
        self._since: float | None = None  # when this number of connections was asked for
        self._open_at: float | None = None  # when they were there
        self._mark: tuple[float, int, Hashable] | None = None
        self._begin(now)

    # ---- called by the download

    def tick(self, now: float, received: int, group: Hashable, connections: int, *, steady: bool) -> None:
        """received: what the running downloads (group) have received altogether; connections: how many this
        one has; steady: its speed says something about its connections (no speed limit, enough left to do)."""
        if not steady:
            if self.trial:
                self._back(now)
            self._restart(now)
            return
        if self._open_at is None:
            if connections != self.n and now - self._since < self.PATIENCE:
                return
            if connections < self.n and self.trial == "up":  # they can't be opened: no use asking for them
                self._back(now)
                self._settle(now)
                return
            self._open_at = now
        if now - self._open_at < self.SETTLE:
            return
        mark = self._mark
        if mark is None or mark[2] != group or received < mark[1]:  # a download came or went: measure again
            self._mark = (now, received, group)
            return
        seconds = now - mark[0]
        if seconds < self.MEASURE:
            return
        self._mark = (now, received, group)
        if received == mark[1]:  # nothing at all is arriving: that says nothing about the connections
            if self.trial:
                self._back(now)
            self._restart(now)
            return
        self._measured(now, (received - mark[1]) / seconds)

    def refused(self, allowed: int, now: float) -> None:
        """The server turned away a connection, with this many open."""
        allowed = max(1, allowed)
        self.host.refused(allowed, now)
        self.n = min(self.n, allowed)
        self.trial = ""
        self._recheck = max(self._recheck, 60.0)
        self._settle(now)

    def finish(self, now: float) -> None:
        """Nearly done: nothing more to find out (more connections than before are kept, as they're open)."""
        if self.trial == "down":
            self._back(now)
        self.trial = ""
        self.network.end_turn(self)

    def stop(self) -> None:
        self.network.end_turn(self)

    # ---- trying

    def _begin(self, now: float) -> None:
        self._since, self._open_at, self._mark = now, None, None

    def _restart(self, now: float) -> None:
        """Wait for a steady spell (with the same connections) before measuring again."""
        self._since, self._open_at, self._mark = now, None, None
        self._different = 0

    def _measured(self, now: float, speed: float) -> None:
        if self.trial == "up":
            self._after_up(now, speed)
        elif self.trial == "down":
            self._after_down(now, speed)
        elif not self.settled:
            self._base_n, self._base = self.n, speed
            self._try_up(now)
        else:
            self._watch(now, speed)

    def _ceiling(self, now: float) -> int:
        return min(MOST, self.host.allowed(now))

    def _try_up(self, now: float) -> None:
        n = min(step_from(self._base_n, self._stride), self._ceiling(now))
        if n <= self._base_n:
            self._after_trying_up(now)
        elif self.network.take_turn(self, now):
            self.trial, self.n = "up", n
            self._begin(now)
        else:  # another download is trying: measure again, and ask again
            self.trial = ""
            self._mark = None

    def _after_up(self, now: float, speed: float) -> None:
        more = self.n / self._base_n - 1  # as a fraction: how much faster it could be at most
        if speed >= self._base * (1 + more / 4):
            self._say(f"{self.n} connections are faster than {self._base_n}", speed)
            strong = self._base > 0 and speed >= self._base * (1 + more * 0.7)
            self._base_n, self._base, self._gained = self.n, speed, True
            self._stride = 2 if strong else 1
            self._try_up(now)
        elif self._stride > 1:  # too far: try the step between
            self._stride = 1
            self._try_up(now)
        else:
            self._after_trying_up(now)

    def _after_trying_up(self, now: float) -> None:
        """More connections aren't faster. Where it began was a guess, so see whether fewer do as well."""
        self._stride = 1
        if self._first and not self._gained and not self.host.best and self._base_n > FEWEST:
            self._try_down(now)
        else:
            self._back(now)
            self._settle(now)

    def _try_down(self, now: float) -> None:
        n = max(FEWEST, step_from(self._base_n, -1))
        if n < self._base_n and self.network.take_turn(self, now):
            self.trial, self.n = "down", n
            self._begin(now)
        else:
            self._back(now)
            self._settle(now)

    def _after_down(self, now: float, speed: float) -> None:
        if speed >= self._base * 0.95:
            self._base_n, self._gained = self.n, True  # (the speed to match stays the first one measured)
            if self.n > FEWEST:
                self._try_down(now)
                return
        self._back(now)
        self._settle(now)

    def _back(self, now: float) -> None:
        self.trial = ""
        if self.n != self._base_n:
            self.n = self._base_n
            self._begin(now)
        self.network.end_turn(self)

    def _settle(self, now: float) -> None:
        """Keep this number for now."""
        if not self.settled or self.host.best != self.n:
            self._say(f"{self.n} connection{'s' if self.n != 1 else ''} will do", 0.0)
        self._recheck = self.RECHECK if self._gained else min(self.MAX_RECHECK, self._recheck * 2)
        self._check_at = now + self._recheck
        self.host.best = self.n
        self.settled, self._first, self._gained, self._stride, self.trial = True, False, False, 1, ""
        self._base_n, self._base, self._different = self.n, 0.0, 0
        self._mark = None
        self.network.end_turn(self)

    def _watch(self, now: float, speed: float) -> None:
        """Settled: until it's time to try again, or the speed has changed."""
        if not self._base:
            self._base = speed
            return
        if speed < self._base * 0.6 or speed > self._base * 1.6:
            self._different += 1
        else:
            self._different = 0
            self._base += (speed - self._base) * 0.2
        if self._different < self.CHANGED and now < self._check_at:
            return
        if self._different >= self.CHANGED:
            slower = speed < self._base
            self._say(f"The connection is {'slower' if slower else 'faster'} now: trying again", speed)
            self._recheck = self.RECHECK
            self._first = slower  # (so that fewer are tried too)
            if slower:
                self.host.best = 0
        self._different = 0
        self._base_n, self._base = self.n, speed
        self._try_up(now)

    def _say(self, text: str, speed: float) -> None:
        self.news.append(f"{text} ({speed / MB:.1f} MB/s)" if speed else text)
