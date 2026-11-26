"""How much was downloaded each day, and how many downloads finished: for the data cap and the statistics.
Kept in usage.json beside the download list, by the day as Windows' clock gives it."""

from __future__ import annotations

import datetime as _dt
import json
import logging
import threading
from pathlib import Path

from ..config import atomic_write_json

log = logging.getLogger(__name__)


class Usage:
    KEEP_DAYS = 400  # about 13 months: enough for a year's statistics and any monthly cap

    def __init__(self, path: Path):
        self.path = Path(path)
        self._lock = threading.Lock()
        self._days: dict[str, list[int]] = {}  # "YYYY-MM-DD" -> [bytes, files]
        self._dirty = False
        try:
            with open(self.path, encoding="utf-8-sig") as f:
                raw = json.load(f)
            for day, value in (raw.get("days") or {}).items():
                _dt.date.fromisoformat(day)
                if isinstance(value, list) and len(value) == 2 and all(isinstance(v, int) for v in value):
                    self._days[day] = [max(0, value[0]), max(0, value[1])]
        except FileNotFoundError:
            pass
        except (OSError, ValueError, AttributeError, TypeError) as e:
            log.warning("Ignoring unreadable %s: %s", self.path, e)

    def add(self, day: _dt.date, nbytes: int = 0, files: int = 0) -> None:
        if nbytes <= 0 and files <= 0:
            return
        with self._lock:
            entry = self._days.setdefault(day.isoformat(), [0, 0])
            entry[0] += max(0, nbytes)
            entry[1] += max(0, files)
            self._dirty = True

    def on(self, day: _dt.date) -> tuple[int, int]:
        """(bytes, finished downloads) on a day."""
        with self._lock:
            entry = self._days.get(day.isoformat(), [0, 0])
            return entry[0], entry[1]

    def between(self, first: _dt.date, last: _dt.date) -> tuple[int, int]:
        """Totals from `first` to `last`, both included."""
        a, b = first.isoformat(), last.isoformat()
        with self._lock:
            picked = [v for day, v in self._days.items() if a <= day <= b]
        return sum(v[0] for v in picked), sum(v[1] for v in picked)

    def days(self, last: _dt.date, count: int) -> list[tuple[_dt.date, int, int]]:
        """The `count` days up to `last`, oldest first: [(day, bytes, files)]."""
        out = []
        for i in range(count - 1, -1, -1):
            day = last - _dt.timedelta(days=i)
            out.append((day, *self.on(day)))
        return out

    def first_day(self) -> _dt.date | None:
        with self._lock:
            return _dt.date.fromisoformat(min(self._days)) if self._days else None

    def save(self, today: _dt.date | None = None) -> None:
        with self._lock:
            if not self._dirty:
                return
            if today is not None:
                oldest = (today - _dt.timedelta(days=self.KEEP_DAYS)).isoformat()
                self._days = {d: v for d, v in self._days.items() if d >= oldest}
            data = {"days": dict(sorted(self._days.items()))}
            self._dirty = False
        try:
            atomic_write_json(self.path, data)
        except OSError as e:
            log.warning("Could not save %s: %s", self.path, e)
            self._dirty = True


def period_start(today: _dt.date, period: str) -> _dt.date:
    """The first day of the day or month `today` is in."""
    return today.replace(day=1) if period == "month" else today


def next_period(today: _dt.date, period: str) -> _dt.date:
    """The first day of the next day or month: when a cap for this one stops applying."""
    if period == "month":
        return (today.replace(day=1) + _dt.timedelta(days=32)).replace(day=1)
    return today + _dt.timedelta(days=1)
