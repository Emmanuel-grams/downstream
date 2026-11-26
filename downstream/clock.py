"""Times of day for the scheduler: shown and typed on a 12- or 24-hour clock, kept as "HH:MM" (24-hour)."""

from __future__ import annotations

import re

from . import winapi

CLOCKS = ("system", "12", "24")  # like Windows, or always one or the other

_TIME = re.compile(
    r"^\s*(?P<h>\d{1,2})(?:[:.](?P<m>\d{2}))?\s*(?P<ampm>[ap]\.?\s*m?\.?)?\s*$", re.IGNORECASE)


def twelve_hour(setting: str) -> bool:
    if setting == "12":
        return True
    if setting == "24":
        return False
    return winapi.clock_is_12_hour()


def split(hhmm: str, twelve: bool) -> tuple[str, str]:
    """ "14:30" -> ("2:30", "PM") on a 12-hour clock, ("14:30", "") on a 24-hour one; "" -> ("", "")."""
    m = re.match(r"^(\d{1,2}):(\d{2})$", hhmm or "")
    if not m:
        return "", ""
    h, minute = int(m.group(1)), m.group(2)
    if not twelve:
        return f"{h:02d}:{minute}", ""
    return f"{(h % 12) or 12}:{minute}", "AM" if h < 12 else "PM"


def show(hhmm: str, twelve: bool) -> str:
    text, ampm = split(hhmm, twelve)
    return f"{text} {ampm}".strip()


def parse(text: str, ampm: str = "") -> str | None:
    """A typed time as "HH:MM", or None if it isn't one; "" stays "" (no time).

    Takes "2:30", "02:30", "14:30", "2:30 pm", "2pm", "2.30 PM". On a 12-hour clock the AM/PM chosen
    beside the box applies when the text doesn't say; a time after 12 is taken as 24-hour.
    """
    text = (text or "").strip()
    if not text:
        return ""
    m = _TIME.match(text)
    if not m:
        return None
    h, minute = int(m.group("h")), int(m.group("m") or 0)
    marker = (m.group("ampm") or ampm or "").strip().lower()[:1]
    if minute > 59:
        return None
    if marker in ("a", "p") and 1 <= h <= 12:
        h = (h % 12) + (12 if marker == "p" else 0)
    elif not 0 <= h <= 23:
        return None
    return f"{h:02d}:{minute:02d}"


def zone_text() -> str:
    """ "Eastern Standard Time (UTC−05:00)" """
    name, offset = winapi.time_zone()
    sign = "+" if offset >= 0 else "−"
    hours, minutes = divmod(abs(offset), 60)
    return f"{name} (UTC{sign}{hours:02d}:{minutes:02d})" if name else f"UTC{sign}{hours:02d}:{minutes:02d}"


def now_text(twelve: bool) -> str:
    now = winapi.local_now()
    if twelve:
        return f"{(now.hour % 12) or 12}:{now.minute:02d}:{now.second:02d} {'AM' if now.hour < 12 else 'PM'}"
    return f"{now.hour:02d}:{now.minute:02d}:{now.second:02d}"
