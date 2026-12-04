"""User settings, stored as JSON in %APPDATA%\\Downstream."""

from __future__ import annotations

import json
import logging
import os
import re
import threading
import urllib.parse
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path

from .categories import DEFAULT_MONITORED_EXTS
from .winapi import downloads_folder, protect_secret, unprotect_secret

_SECRET_PREFIXES = ("dpapi:", "b64:")

DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
# What private requests say they are: Tor Browser's, which says the same for everyone who uses it.
PRIVATE_USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:140.0) Gecko/20100101 Firefox/140.0"

DEFAULT_PORT = 7311
SETTINGS_VERSION = 2  # (1: a file from before this was saved in it)

# The modern look (gradients and glow, the light drifting behind the downloads page, the startup animation) is retired
# for now: Downstream has Modernized (its layout, without the effects, in the EG apps' colours) and the legacy look, and
# a saved "modern" becomes Modernized. Its code is kept, and kept working (the tests have it on: tests/__init__.py), so
# that it can come back by setting this to True.
MODERN_LOOK = False


def looks() -> tuple[str, ...]:
    """The looks Downstream can have, the one it starts with first."""
    return ("modernized", "modern", "legacy") if MODERN_LOOK else ("modernized", "legacy")


def data_dir() -> Path:
    base = os.environ.get("DOWNSTREAM_HOME")
    if not base:
        base = os.path.join(os.environ.get("APPDATA") or str(Path.home()), "Downstream")
    path = Path(base)
    path.mkdir(parents=True, exist_ok=True)
    return path


def atomic_write_json(path: Path, data) -> None:
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=1, ensure_ascii=False)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


@dataclass
class Settings:
    # General
    download_dir: str = ""
    category_subfolders: bool = True
    on_exists: str = "rename"  # rename | overwrite
    theme: str = "dark"  # dark | light | system (as Windows' own apps)
    look: str = field(default_factory=lambda: looks()[0])  # modernized | legacy (the original flat look) | modern (retired: MODERN_LOOK)
    dark_shade: str = "dark"  # Modernized's dark windows: dark (near-black) | black | grey (soft grey)
    animations: bool = True  # the modern look's moving gradients and effects
    # Accessibility (see ui/access.py)
    text_size: int = 100  # percent: everything's size
    contrast: str = "system"  # system | normal | high
    safe_colors: bool = False  # blue and orange rather than green and red
    underline_links: bool = False
    reduce_motion: str = "system"  # system | on | off
    strong_focus: bool = False  # a thick outline around what has the keyboard
    notify_seconds: int = 0  # how long notifications stay: 0 as usual, -1 until closed
    speak: bool = False  # read notifications aloud
    read_focus: bool = False  # and what the keyboard is on
    screen_reader: str = "auto"  # tell screen readers of the controls: auto (while one runs) | on | off
    startup_animation: bool = True  # the modern look's animation when Downstream opens
    page_light: bool = True  # the modern look's light drifting behind the downloads page
    language: str = "auto"  # "auto" (Windows' own, if there's a table for it) or a code such as "de" (see i18n)
    confirm_exit: bool = True
    confirm_delete: bool = True
    launch_at_startup: bool = False
    tray_icon: bool = True  # show an icon in the notification area
    close_to_tray: bool = True  # the window's X hides Downstream there instead of quitting
    tray_hint_shown: bool = False  # the "still running" note was shown once
    notify_complete: bool = True
    notify_failed: bool = True
    sound: bool = True
    prevent_sleep: bool = True
    preserve_timestamp: bool = True
    clipboard_monitor: bool = False  # offer to download links that are copied
    clipboard_exts: str = DEFAULT_MONITORED_EXTS
    delete_to_bin: bool = True  # deleted files go to the Recycle Bin
    folder_by: str = "none"  # more folders inside those: none | site | month
    # Categories of one's own, or changed ones: [{"name", "exts": "mp4 mkv …", "folder": "" for its name}] (see categories.py)
    categories: list = field(default_factory=list)
    auto_extract: bool = False  # extract zip and tar archives when they finish
    extract_delete: bool = False  # ...and then delete the archive
    find_checksums: bool = True  # use the checksum a site publishes beside a file
    test_archives: bool = False  # read finished archives through, to see whether they're damaged
    # What comes by itself (see incoming.py)
    feeds: list = field(default_factory=list)  # [{"id", "url", "name", "every": minutes, "match", "folder", "queue", "add", …}]
    watch_folder: bool = False  # links put in a folder go in the queue
    watch_dir: str = ""
    fetch_pictures: bool = True  # a picture of each download from the page it came from (or its feed: see pictures.py)
    keep_history: bool = True  # what finished is remembered, after it's left the list (see history.py)
    # Updates, from Downstream's GitHub releases (see updates.py)
    check_updates: bool = True  # look for a new version once a day
    update_checked: float = 0.0  # when it last looked (time.time())
    update_seen: str = ""  # the newest version already announced, so each is announced once

    # Connection
    max_concurrent: int = 3
    queue_at_start: bool = False  # queues that were running go on when Downstream opens (else they're stopped)
    connections: int = 0  # for each download: 0 = automatic (see engine/tuner.py)
    settings_version: int = SETTINGS_VERSION
    min_segment_kb: int = 1024
    global_speed_limit: int = 0  # bytes per second, 0 = unlimited
    max_retries: int = 8
    retry_delay: float = 3.0
    timeout: float = 30.0
    user_agent: str = DEFAULT_USER_AGENT
    proxy_mode: str = "system"  # system | none | custom
    proxy: str = ""
    # Privacy and security
    hide_with: str = "none"  # what hides this PC's address from sites: none | tor | proxy | vpn (engine/route.py)
    vpn_adapter: str = ""  # the network connection to download over, for "vpn"
    private_requests: bool = False  # no cookies, saved logins or referring pages, and a common browser's name
    https_first: bool = True  # try http links over https
    guard_local: bool = True  # sites can't lead a download to a device on this network
    mark_source: bool = True  # say where a file came from in its Mark of the Web
    encrypt_names: bool = True  # file names and folders in the saved list too, not only addresses
    notify_names: bool = True  # name the file in notifications
    # Saved logins, used for a download from that site (or one of its subdomains) unless the download has
    # its own: [{"site": "example.com", "user": "…", "secret": password encrypted for this Windows user, "plain": it
    # may be sent unencrypted}]
    site_logins: list = field(default_factory=list)
    # What's different for downloads from a site (or one of its subdomains), unless they're given something else:
    # [{"site", "folder": "" as usual, "connections": 0 as usual, -1 automatic, "limit": bytes/s, 0 none, "queue": its
    # id, "at_once": at most so many of its downloads at once, 0 any}]
    site_rules: list = field(default_factory=list)
    # Speed limits by time of day: [{"days": [0-6], "start": "HH:MM", "end": "HH:MM", "limit": bytes/s}].
    # The first that covers the time wins over global_speed_limit; an end before the start runs past midnight.
    speed_rules: list = field(default_factory=list)
    # A data cap: once this much has been downloaded today (or this month), the queue waits for the next.
    cap_enabled: bool = False
    cap_bytes: int = 50 * 1024 ** 3
    cap_period: str = "month"  # day | month
    pause_metered: bool = False  # the queues wait while the internet connection is metered...
    pause_battery: bool = False  # ...or this PC runs on a battery that's down to battery_level percent
    battery_level: int = 20
    yield_screen: bool = False  # go no faster than yield_speed while something is full screen (a game, a film)...
    yield_others: bool = False  # ...or while other programs download
    yield_speed: int = 1024 ** 2
    retry_later: int = 0  # minutes after which a failed download is tried again by itself (0: it isn't)

    # Browser integration
    browser_integration: bool = True
    browser_show_dialog: bool = True
    aria2_enabled: bool = False  # take downloads from browser extensions made for aria2 (see integration/aria2.py)
    aria2_salt: str = ""  # what their secret is made from, with the pairing key
    server_port: int = DEFAULT_PORT

    # Scheduler
    sched_enabled: bool = False
    sched_start: str = "02:00"
    sched_stop: str = ""
    sched_days: list = field(default_factory=lambda: [0, 1, 2, 3, 4, 5, 6])
    clock: str = "system"  # the scheduler's times: "system" (as Windows shows them), "12" or "24" hour
    on_queue_complete: str = "none"  # none | exit | sleep | shutdown
    # Queues besides the main one (whose settings are the ones above): [{"id", "name", "max": downloads at
    # once (0: only the overall limit), "sched_enabled", "start", "stop" ("HH:MM" or ""), "days"}]
    queues: list = field(default_factory=list)

    # How the window is laid out, and what it does (Settings > Window)
    accent: str = "default"  # a set of colours (see ui/accents.py)
    accent_icon: bool = True  # the app's icon in those colours too
    icon_file: str = ""  # the icon its shortcuts have now ("": the program's own)
    density: str = "normal"  # how tall the list's rows are: compact | normal | roomy
    layout: str = "sections"  # the downloads as a page of sections (ui/shelf.py) | a list with columns
    columns: list = field(default_factory=list)  # the list's, in order (none: the usual ones)
    toolbar: list = field(default_factory=list)  # its buttons (none: the usual ones)
    toolbar_text: bool = True  # with their captions
    show_sidebar: bool = True
    sidebar_folded: bool = False  # collapsed to a strip of its icons
    sidebar_categories: bool = True
    sidebar_counts: bool = True
    show_statusbar: bool = True
    status_items: list = field(default_factory=lambda: ["graph", "limit", "queue", "version"])
    title_progress: bool = False  # how far the downloads are, in the window's title
    open_done: str = "open"  # double-clicking a finished download: open | folder | properties
    open_other: str = "properties"  # and another: properties | toggle (pause or resume) | folder
    start_view: str = "all"  # what's shown first: all | active | queued | paused | completed | failed | last
    last_view: str = "all"
    minimize_to_tray: bool = False
    drop_window: bool = False  # a small window to drop links on, above the others
    drop_at: str = ""  # where it is: "x,y"
    tray_click: str = "show"  # show | add | toggle (pause or resume all)
    toast_corner: str = "br"  # where notifications appear: br | bl | tr | tl
    quiet_fullscreen: bool = False  # none while a full-screen program, or a presentation, is in front
    sound_done: str = ""  # "" Windows' own, "none", or a .wav file
    sound_failed: str = ""
    speed_units: str = "bytes"  # bytes | bits
    size_units: str = "1024"  # 1024 | 1000
    keys: dict = field(default_factory=dict)  # changed keyboard shortcuts (see ui/keys.py)

    # Window state
    geometry: str = ""
    show_details: bool = True
    column_widths: dict = field(default_factory=dict)

    def __post_init__(self):
        if not self.download_dir:
            self.download_dir = str(downloads_folder())

    # ------------------------------------------------------------------ persistence

    @classmethod
    def load(cls, path: Path) -> "Settings":
        settings = cls()
        try:
            # utf-8-sig: Notepad and PowerShell can put a byte-order mark at the start of the file.
            with open(path, encoding="utf-8-sig") as f:
                raw = json.load(f)
        except FileNotFoundError:
            return settings
        except (OSError, ValueError) as e:
            _set_aside(path, e)
            return settings
        if not isinstance(raw, dict):
            _set_aside(path, "not a JSON object")
            return settings
        if isinstance(raw.get("proxy"), str) and raw["proxy"].startswith(_SECRET_PREFIXES):
            raw["proxy"] = unprotect_secret(raw["proxy"])  # saved encrypted: it holds a password
        for name in ("site_logins", "feeds"):  # (since 1.25 the sites and names are encrypted too; feeds' addresses as well)
            if isinstance(raw.get(name), str):
                try:
                    raw[name] = json.loads(unprotect_secret(raw[name]) or "[]")
                except ValueError:
                    raw[name] = []
        for f_ in fields(cls):
            if f_.name not in raw:
                continue
            default = getattr(settings, f_.name)
            value = raw[f_.name]
            if isinstance(default, bool):
                if isinstance(value, bool):
                    setattr(settings, f_.name, value)
            elif isinstance(default, (int, float)) and not isinstance(default, bool):
                if isinstance(value, (int, float)) and not isinstance(value, bool):
                    setattr(settings, f_.name, type(default)(value))
            elif isinstance(default, type(value)):
                setattr(settings, f_.name, value)
        if raw.get("settings_version", 1) == 1:  # (before 1.24 there was always a number: it's automatic from now on)
            settings.connections = 0
        settings.settings_version = SETTINGS_VERSION
        settings.validate()
        return settings

    def validate(self) -> None:
        self.max_concurrent = min(max(1, self.max_concurrent), 50)
        self.connections = min(max(0, self.connections), 32)
        self.min_segment_kb = min(max(64, self.min_segment_kb), 1024 * 1024)
        self.global_speed_limit = max(0, self.global_speed_limit)
        self.max_retries = min(max(0, self.max_retries), 100)
        self.retry_delay = min(max(0.5, self.retry_delay), 600.0)
        self.timeout = min(max(5.0, self.timeout), 600.0)
        if self.on_exists not in ("rename", "overwrite"):
            self.on_exists = "rename"
        if self.theme not in ("dark", "light", "system"):
            self.theme = "dark"
        self.text_size = min(max(100, self.text_size), 150)
        if self.contrast not in ("system", "normal", "high"):
            self.contrast = "system"
        if self.reduce_motion not in ("system", "on", "off"):
            self.reduce_motion = "system"
        if self.notify_seconds != -1:
            self.notify_seconds = min(max(0, self.notify_seconds), 600)
        if not re.fullmatch(r"[0-9a-f]{32}", self.aria2_salt):
            self.aria2_salt = ""
        if self.look not in looks():
            self.look = looks()[0]
        if self.dark_shade not in ("dark", "black", "grey"):
            self.dark_shade = "dark"
        if self.clock not in ("system", "12", "24"):
            self.clock = "system"
        if not re.fullmatch(r"auto|pseudo|[A-Za-z]{2,3}(-[A-Za-z0-9]{2,8})*", self.language):
            self.language = "auto"
        if self.proxy_mode not in ("system", "none", "custom"):
            self.proxy_mode = "system"
        if self.on_queue_complete not in ("none", "exit", "sleep", "shutdown"):
            self.on_queue_complete = "none"
        if not 1024 <= self.server_port <= 65535:
            self.server_port = DEFAULT_PORT
        self.sched_days = sorted({int(d) for d in self.sched_days if isinstance(d, int) and 0 <= d <= 6})
        if self.hide_with not in ("none", "tor", "proxy", "vpn"):
            self.hide_with = "none"
        self.site_logins = [e for e in self.site_logins if isinstance(e, dict) and e.get("site")
                            and all(isinstance(e.get(k), str) for k in ("site", "user", "secret"))]
        self.speed_rules = [r for r in self.speed_rules if _valid_rule(r)]
        self.queues = [_clean_queue(q) for q in self.queues if isinstance(q, dict) and isinstance(q.get("id"), str)
                       and q["id"] and isinstance(q.get("name"), str) and q["name"].strip()]
        self.cap_bytes = max(1024 ** 2, int(self.cap_bytes))
        if self.cap_period not in ("day", "month"):
            self.cap_period = "month"
        if not self.download_dir:
            self.download_dir = str(downloads_folder())
        self.battery_level = min(max(5, self.battery_level), 95)
        self.yield_speed = max(16 * 1024, int(self.yield_speed))
        if self.retry_later not in RETRY_LATER:
            self.retry_later = 0
        if not re.fullmatch(r"[a-z]{1,20}|#[0-9a-f]{6}", self.accent):
            self.accent = "default"
        for name, allowed in CHOICES.items():
            if getattr(self, name) not in allowed:
                setattr(self, name, allowed[0])
        for name in ("columns", "toolbar", "status_items"):
            setattr(self, name, list(dict.fromkeys(x for x in getattr(self, name) if isinstance(x, str))))
        self.keys = {k: v for k, v in self.keys.items() if isinstance(k, str) and isinstance(v, str)}
        from . import incoming  # (which needs the settings)

        self.feeds = [f for f in map(incoming.clean, self.feeds) if f][:incoming.MOST_FEEDS]
        self.site_rules = [r for r in map(_clean_site_rule, self.site_rules) if r]
        self.categories = [c for c in map(_clean_category, self.categories) if c]

    # ------------------------------------------------------------------ rules for sites

    def rule_for(self, url: str) -> dict | None:
        """The rule for this address: its site's, or the closest parent domain's."""
        host = site_of(url)
        found = [r for r in self.site_rules if host == r["site"] or host.endswith("." + r["site"])]
        return max(found, key=lambda r: len(r["site"]), default=None)

    # ------------------------------------------------------------------ saved logins

    def login_for(self, url: str, withheld: bool = False) -> dict | None:
        """The saved login for this address: its site's, or the closest parent domain's. Not for an unencrypted
        address (http, ftp), where others on the way could read it, unless that login is allowed to: withheld=True
        gives the one kept back because of that."""
        host = site_of(url)
        best = None
        for entry in self.site_logins:
            site = entry["site"]
            if host == site or host.endswith("." + site):
                if best is None or len(site) > len(best["site"]):
                    best = entry
        kept_back = best is not None and not best.get("plain") and not is_encrypted(url)
        return best if kept_back == withheld else None

    def remember_login(self, site: str, user: str, password: str, plain: bool | None = None) -> None:
        """plain: it may be sent unencrypted (None: if it's for an address that isn't encrypted)."""
        if plain is None:
            plain = "://" in site and not is_encrypted(site)
        site = site_of(site)
        if not site or not user:
            return
        self.site_logins = [e for e in self.site_logins if e["site"] != site]
        self.site_logins.append({"site": site, "user": user, "secret": protect_secret(password) if password else "",
                                 "plain": bool(plain)})
        self.site_logins.sort(key=lambda e: e["site"])

    def forget_login(self, site: str) -> None:
        self.site_logins = [e for e in self.site_logins if e["site"] != site_of(site)]

    # ------------------------------------------------------------------ speed by time of day

    def speed_rule_at(self, now) -> dict | None:
        """The speed rule covering this moment (a datetime), if any: the first in the list that does."""
        minute, weekday = now.hour * 60 + now.minute, now.weekday()
        for rule in self.speed_rules:
            start, end, days = _minutes(rule["start"]), _minutes(rule["end"]), rule["days"]
            if start < end:
                covered = start <= minute < end and weekday in days
            elif start > end:  # through midnight: the evening of a chosen day, and the next morning
                covered = (minute >= start and weekday in days) or (minute < end and (weekday - 1) % 7 in days)
            else:
                covered = weekday in days  # from a time to the same time: all day
            if covered:
                return rule
        return None

    def save(self, path: Path) -> None:
        data = asdict(self)
        if "@" in data["proxy"]:  # user:password@host - encrypt it for this Windows user
            data["proxy"] = protect_secret(data["proxy"])
        for name in ("site_logins", "feeds"):
            if data[name]:
                data[name] = protect_secret(json.dumps(data[name]))
        with _save_lock:
            atomic_write_json(path, data)

    def copy(self) -> "Settings":
        return Settings(**json.loads(json.dumps(asdict(self))))

    def monitored_extensions(self) -> set[str]:
        return {e.strip(" .").lower() for e in self.clipboard_exts.replace(",", " ").split() if e.strip(" .")}


_save_lock = threading.Lock()


def _minutes(hhmm: str) -> int:
    hours, minutes = hhmm.split(":")
    return int(hours) * 60 + int(minutes)


RETRY_LATER = (0, 15, 30, 60, 180, 720)  # minutes

# What these may be set to (the first is the usual).
CHOICES = {
    "density": ("normal", "compact", "roomy"), "open_done": ("open", "folder", "properties"),
    "open_other": ("properties", "toggle", "folder"), "tray_click": ("show", "add", "toggle"),
    "start_view": ("all", "active", "queued", "paused", "completed", "failed", "last"),
    "toast_corner": ("br", "bl", "tr", "tl"), "speed_units": ("bytes", "bits"), "size_units": ("1024", "1000"),
    "folder_by": ("none", "site", "month"), "screen_reader": ("auto", "on", "off"), "layout": ("sections", "list"),
}


def _number(value, low: int, high: int) -> int:
    return min(high, max(low, value)) if isinstance(value, int) and not isinstance(value, bool) else 0


def _clean_site_rule(r) -> dict | None:
    if not isinstance(r, dict) or not isinstance(r.get("site"), str) or not site_of(r["site"]):
        return None
    folder, queue = r.get("folder"), r.get("queue")
    return {"site": site_of(r["site"]), "folder": folder.strip() if isinstance(folder, str) else "",
            "connections": _number(r.get("connections"), -1, 32), "limit": _number(r.get("limit"), 0, 10 ** 12),
            "queue": queue if isinstance(queue, str) else "", "at_once": _number(r.get("at_once"), 0, 50)}


def _clean_category(c) -> dict | None:
    if not isinstance(c, dict) or not isinstance(c.get("name"), str) or not c["name"].strip():
        return None
    exts = c.get("exts") if isinstance(c.get("exts"), str) else ""
    folder = c.get("folder") if isinstance(c.get("folder"), str) else ""
    return {"name": c["name"].strip()[:40], "folder": folder.strip(),
            "exts": " ".join(dict.fromkeys(e for e in re.split(r"[\s,;.]+", exts.lower()) if re.fullmatch(r"[a-z0-9_+-]{1,12}", e)))}


def _clean_queue(q: dict) -> dict:
    def hhmm(value):
        try:
            return value if isinstance(value, str) and len(value) == 5 and 0 <= _minutes(value) < 24 * 60 else ""
        except ValueError:
            return ""

    days = q.get("days")
    return {
        "id": q["id"],
        "name": q["name"].strip()[:60],
        "max": min(50, max(0, q["max"])) if isinstance(q.get("max"), int) and not isinstance(q.get("max"), bool) else 0,
        "sched_enabled": q.get("sched_enabled") is True,
        "start": hhmm(q.get("start")),
        "stop": hhmm(q.get("stop")),
        "days": sorted({d for d in days if isinstance(d, int) and 0 <= d <= 6}) if isinstance(days, list)
        else list(range(7)),
    }


def _valid_rule(rule) -> bool:
    try:
        return (isinstance(rule, dict) and isinstance(rule.get("limit"), int) and rule["limit"] >= 0
                and isinstance(rule.get("days"), list) and all(isinstance(d, int) and 0 <= d <= 6 for d in rule["days"])
                and all(0 <= _minutes(rule[k]) < 24 * 60 and len(rule[k]) == 5 for k in ("start", "end")))
    except (KeyError, ValueError, TypeError, AttributeError):
        return False


def is_encrypted(url: str) -> bool:
    """What's sent there can't be read on the way (or doesn't leave this PC)."""
    return (url.strip().lower().startswith(("https://", "ftps://", "sftp://"))
            or site_of(url) in ("localhost", "127.0.0.1", "::1"))


def portable() -> bool:
    """Downstream's files are kept somewhere chosen (a USB stick, say), which may be opened on another PC."""
    return bool(os.environ.get("DOWNSTREAM_HOME"))


def site_of(text: str) -> str:
    """The site an address (or a typed name like `example.com` or `*.example.com`) belongs to: its host name."""
    text = text.strip().lower()
    if "://" not in text:
        text = "http://" + text
    try:
        host = urllib.parse.urlsplit(text).hostname or ""
    except ValueError:
        return ""
    return host.lstrip("*.").strip(".")


def _set_aside(path: Path, reason) -> None:
    """Keep an unreadable settings file as settings.corrupt.json instead of overwriting it with defaults."""
    logging.getLogger(__name__).warning("Could not read %s (%s); using default settings", path, reason)
    try:
        os.replace(path, Path(path).with_suffix(".corrupt.json"))
    except OSError:
        pass
