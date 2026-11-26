"""The web browsers on this PC, and which of them have the Downstream extension working.

Windows lists installed browsers under Clients\\StartMenuInternet. Whether a browser is set up is
learned from the extension itself: every request it makes comes from the browser's own process,
which the integration server identifies (see winapi.connection_owner) and reports here.
"""

from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from .config import atomic_write_json
from .winapi import IS_WINDOWS

log = logging.getLogger(__name__)

# Where each browser keeps its extensions page. Chromium-based browsers not listed here all
# answer to chrome://extensions as well.
_EXTENSION_PAGES = {
    "chrome.exe": "chrome://extensions",
    "msedge.exe": "edge://extensions",
    "brave.exe": "brave://extensions",
    "opera.exe": "opera://extensions",
    "launcher.exe": "opera://extensions",  # Opera registers its launcher, not opera.exe
    "vivaldi.exe": "vivaldi://extensions",
}
# Firefox and its relatives need a Mozilla-signed extension, which Downstream doesn't include yet.
_FIREFOX_FAMILY = {"firefox.exe", "waterfox.exe", "librewolf.exe", "floorp.exe", "zen.exe", "palemoon.exe"}
_IGNORED = {"iexplore.exe"}  # still registered on Windows 11, but it opens Edge
_PRIVATE_NAMES = {"msedge.exe": "InPrivate", "brave.exe": "Private"}


@dataclass(frozen=True)
class Browser:
    name: str
    exe: str

    @property
    def key(self) -> str:
        return _norm(self.exe)

    @property
    def exe_name(self) -> str:
        return os.path.basename(self.exe).lower()

    @property
    def supported(self) -> bool:
        return self.exe_name not in _FIREFOX_FAMILY

    @property
    def extensions_page(self) -> str:
        return _EXTENSION_PAGES.get(self.exe_name, "chrome://extensions")

    @property
    def developer_mode_hint(self) -> str:
        if self.exe_name == "msedge.exe":
            return "It's a switch in the list on the left side of the page."
        return "It's a switch in the top-right corner of the page."

    @property
    def private_windows(self) -> str:
        return _PRIVATE_NAMES.get(self.exe_name, "Incognito")

    def owns(self, process_exe: str) -> bool:
        """True if a running program belongs to this browser (Opera runs from a versioned subfolder)."""
        key = _norm(process_exe)
        return key == self.key or key.startswith(_norm(os.path.dirname(self.exe)) + os.sep)


def _norm(path: str) -> str:
    return os.path.normcase(os.path.normpath(path))


def exe_from_command(command: str) -> str:
    """The program in a registry command line such as '"C:\\...\\chrome.exe" --flag' or 'C:\\x.exe %1'."""
    command = os.path.expandvars(command.strip())
    if command.startswith('"'):
        return command[1:].split('"', 1)[0]
    m = re.match(r"(.+?\.exe)(?=\s|$)", command, re.IGNORECASE)
    return m.group(1) if m else command.split(" ", 1)[0]


def installed_browsers() -> list[Browser]:
    if not IS_WINDOWS:
        return []
    import winreg

    found: dict[str, Browser] = {}
    places = [(winreg.HKEY_CURRENT_USER, 0), (winreg.HKEY_LOCAL_MACHINE, winreg.KEY_WOW64_64KEY),
              (winreg.HKEY_LOCAL_MACHINE, winreg.KEY_WOW64_32KEY)]
    for hive, view in places:
        access = winreg.KEY_READ | view
        try:
            root = winreg.OpenKey(hive, r"SOFTWARE\Clients\StartMenuInternet", 0, access)
        except OSError:
            continue
        with root:
            i = 0
            while True:
                try:
                    sub = winreg.EnumKey(root, i)
                except OSError:
                    break
                i += 1
                try:
                    with winreg.OpenKey(root, sub, 0, access) as k:
                        try:
                            name = winreg.QueryValueEx(k, "")[0] or sub
                        except OSError:
                            name = sub
                    with winreg.OpenKey(root, sub + r"\shell\open\command", 0, access) as k:
                        command = winreg.QueryValueEx(k, "")[0]
                except OSError:
                    continue
                exe = exe_from_command(str(command))
                if not exe.lower().endswith(".exe") or not os.path.isfile(exe):
                    continue
                if os.path.basename(exe).lower() in _IGNORED:
                    continue
                found.setdefault(_norm(exe), Browser(str(name).strip(), exe))
    return sorted(found.values(), key=lambda b: b.name.lower())


class ContactLog:
    """When each browser's extension last talked to Downstream, kept in browsers.json."""

    SAVE_EVERY = 300.0  # seconds; a brand-new browser is saved at once

    def __init__(self, path: Path):
        self.path = Path(path)
        self._lock = threading.Lock()
        self._seen: dict[str, dict] = {}  # normalised exe path -> {"exe": path, "last": epoch seconds}
        self._saved_at = 0.0
        try:
            with open(self.path, encoding="utf-8-sig") as f:
                raw = json.load(f)
            for entry in raw.get("browsers", []):
                if isinstance(entry.get("exe"), str) and isinstance(entry.get("last"), (int, float)):
                    self._seen[_norm(entry["exe"])] = {"exe": entry["exe"], "last": float(entry["last"])}
        except FileNotFoundError:
            pass
        except (OSError, ValueError, AttributeError) as e:
            log.warning("Ignoring unreadable %s: %s", self.path, e)

    def record(self, exe: str, now: float | None = None) -> bool:
        """Note a contact. Returns True the first time a program is seen."""
        now = time.time() if now is None else now
        with self._lock:
            key = _norm(exe)
            new = key not in self._seen
            self._seen[key] = {"exe": exe, "last": now}
            due = new or now - self._saved_at >= self.SAVE_EVERY
        if due:
            self.save()
        return new

    def last_contact(self, browser: Browser) -> float | None:
        with self._lock:
            times = [e["last"] for e in self._seen.values() if browser.owns(e["exe"])]
        return max(times) if times else None

    def others(self, browsers: list[Browser]) -> list[tuple[str, float]]:
        """Programs that used the extension but aren't in the installed list (portable browsers)."""
        with self._lock:
            entries = list(self._seen.values())
        return [(e["exe"], e["last"]) for e in entries if not any(b.owns(e["exe"]) for b in browsers)]

    def save(self) -> None:
        with self._lock:  # held while writing, so two threads never share the .tmp file
            data = {"browsers": sorted(self._seen.values(), key=lambda e: e["exe"].lower())}
            self._saved_at = time.time()
            try:
                atomic_write_json(self.path, data)
            except OSError as e:
                log.warning("Could not save %s: %s", self.path, e)


def ago(seconds: float) -> str:
    seconds = max(0.0, seconds)
    if seconds < 60:
        return "just now"
    if seconds < 3600:
        n = int(seconds // 60)
        return f"{n} minute{'s' if n != 1 else ''} ago"
    if seconds < 86400:
        n = int(seconds // 3600)
        return f"{n} hour{'s' if n != 1 else ''} ago"
    n = int(seconds // 86400)
    return "yesterday" if n == 1 else f"{n} days ago"
