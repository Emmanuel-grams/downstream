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

DEFAULT_PORT = 7311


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
    theme: str = "dark"  # dark | light
    look: str = "modern"  # modern (gradients and animation) | legacy (the original flat look)
    animations: bool = True  # the modern look's moving gradients and effects
    startup_animation: bool = True  # the modern look's animation when Downstream opens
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
    clipboard_monitor: bool = True
    clipboard_exts: str = DEFAULT_MONITORED_EXTS
    auto_extract: bool = False  # extract zip and tar archives when they finish
    extract_delete: bool = False  # ...and then delete the archive
    # Updates, from Downstream's GitHub releases (see updates.py)
    check_updates: bool = True  # look for a new version once a day
    update_checked: float = 0.0  # when it last looked (time.time())
    update_seen: str = ""  # the newest version already announced, so each is announced once

    # Connection
    max_concurrent: int = 3
    connections: int = 8
    min_segment_kb: int = 1024
    global_speed_limit: int = 0  # bytes per second, 0 = unlimited
    max_retries: int = 8
    retry_delay: float = 3.0
    timeout: float = 30.0
    user_agent: str = DEFAULT_USER_AGENT
    proxy_mode: str = "system"  # system | none | custom
    proxy: str = ""
    verify_tls: bool = True
    # Saved logins, used for a download from that site (or one of its subdomains) unless the download has
    # its own: [{"site": "example.com", "user": "…", "secret": password encrypted for this Windows user}]
    site_logins: list = field(default_factory=list)
    # Speed limits by time of day: [{"days": [0-6], "start": "HH:MM", "end": "HH:MM", "limit": bytes/s}].
    # The first that covers the time wins over global_speed_limit; an end before the start runs past midnight.
    speed_rules: list = field(default_factory=list)
    # A data cap: once this much has been downloaded today (or this month), the queue waits for the next.
    cap_enabled: bool = False
    cap_bytes: int = 50 * 1024 ** 3
    cap_period: str = "month"  # day | month

    # Browser integration
    browser_integration: bool = True
    browser_show_dialog: bool = True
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
        settings.validate()
        return settings

    def validate(self) -> None:
        self.max_concurrent = min(max(1, self.max_concurrent), 50)
        self.connections = min(max(1, self.connections), 32)
        self.min_segment_kb = min(max(64, self.min_segment_kb), 1024 * 1024)
        self.global_speed_limit = max(0, self.global_speed_limit)
        self.max_retries = min(max(0, self.max_retries), 100)
        self.retry_delay = min(max(0.5, self.retry_delay), 600.0)
        self.timeout = min(max(5.0, self.timeout), 600.0)
        if self.on_exists not in ("rename", "overwrite"):
            self.on_exists = "rename"
        if self.theme not in ("dark", "light"):
            self.theme = "dark"
        if self.look not in ("modern", "legacy"):
            self.look = "modern"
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

    # ------------------------------------------------------------------ saved logins

    def login_for(self, url: str) -> dict | None:
        """The saved login for this address: its site's, or the closest parent domain's."""
        host = site_of(url)
        best = None
        for entry in self.site_logins:
            site = entry["site"]
            if host == site or host.endswith("." + site):
                if best is None or len(site) > len(best["site"]):
                    best = entry
        return best

    def remember_login(self, site: str, user: str, password: str) -> None:
        site = site_of(site)
        if not site or not user:
            return
        self.site_logins = [e for e in self.site_logins if e["site"] != site]
        self.site_logins.append({"site": site, "user": user, "secret": protect_secret(password) if password else ""})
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

    def reset_on_startup(self) -> list[str]:
        """Undo settings that are only meant to last one session. Returns what was changed."""
        changed = []
        if not self.verify_tls:
            # Turning certificate checks off is a one-off workaround for a broken site, not a lasting
            # choice: leaving it off would expose every later download to tampering.
            self.verify_tls = True
            changed.append("verify_tls")
        return changed

    def save(self, path: Path) -> None:
        data = asdict(self)
        if "@" in data["proxy"]:  # user:password@host - encrypt it for this Windows user
            data["proxy"] = protect_secret(data["proxy"])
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
