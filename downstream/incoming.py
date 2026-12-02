"""Downloads that come by themselves: from feeds (RSS and Atom, as podcasts have), and from links put in a folder.

A feed's first look only notes what's in it already; what's new after that is added to a queue, or told of. What was seen is
kept, encrypted for this Windows user, in feeds.json. The XML is read with Python's own parser, which doesn't fetch external
entities and limits entity expansion.

A watched folder's .url, .txt and Metalink files are read, their links go in the queue, and the files move to its "Added" folder.
"""

from __future__ import annotations

import calendar
import email.utils
import hashlib
import json
import logging
import os
import re
import threading
import time
import urllib.parse
import uuid
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path

from . import categories, metalink
from .config import PRIVATE_USER_AGENT, atomic_write_json
from .engine import http
from .engine.errors import DownloadError
from .engine.streams import is_local_for
from .util import sanitize_filename, split_ext, url_extension
from .winapi import protect_secret, unprotect_secret

log = logging.getLogger(__name__)

EVERY = {15: "Every 15 minutes", 30: "Every half an hour", 60: "Every hour", 180: "Every 3 hours", 720: "Twice a day",
         1440: "Once a day"}
MOST_FEEDS = 100
MOST_ITEMS = 500  # in one feed
MOST_SEEN = 3000  # remembered of one
MOST_AT_ONCE = 25  # downloads a feed adds by itself in one look
MAX_BYTES = 8 * 1024 ** 2
DONE_FOLDER = "Added"
WATCHED = (".url", ".txt", ".metalink", ".meta4")
MOST_LINKS = 1000  # in a watched file
LOOK_EVERY = 5.0  # seconds between looks at the folder
STEADY = 2.0  # seconds a file must have stayed the same


class FeedError(Exception):
    pass


# --------------------------------------------------------------------------- feeds

@dataclass
class Item:
    id: str
    title: str
    url: str
    when: float = 0.0
    image: str = ""  # its picture (an episode's artwork, or else its show's)

    def name(self) -> str:
        """A file name made from its title ("" if that says nothing)."""
        stem = sanitize_filename(self.title)[:150].strip(" .")
        ext = url_extension(self.url)
        return f"{stem}.{ext}" if stem and ext else ""


def new_feed(url: str) -> dict:
    return clean({"id": uuid.uuid4().hex[:12], "url": url})


def clean(f) -> dict | None:
    """A feed as it's kept in the settings (None if that makes no sense)."""
    if not isinstance(f, dict) or not isinstance(f.get("url"), str) or \
            not f["url"].strip().lower().startswith(("http://", "https://")):
        return None
    text = lambda k: f[k].strip() if isinstance(f.get(k), str) else ""  # noqa: E731
    every = f.get("every")
    return {"id": text("id")[:40] or uuid.uuid4().hex[:12], "url": f["url"].strip(), "name": text("name")[:100],
            "every": every if every in EVERY else 60, "match": text("match")[:300], "folder": text("folder"), "queue": text("queue"),
            "add": bool(f.get("add", True)), "titles": bool(f.get("titles", False)), "on": bool(f.get("on", True))}


def _local(tag) -> str:
    return tag.rsplit("}", 1)[-1].lower() if isinstance(tag, str) else ""


def _text(node, *names: str) -> str:
    for name in names:
        for c in node:
            if _local(c.tag) == name and (c.text or "").strip():
                return " ".join(c.text.split())
    return ""


def _when(text: str) -> float:
    if not text:
        return 0.0
    try:
        return email.utils.mktime_tz(email.utils.parsedate_tz(text))
    except (TypeError, ValueError, OverflowError):
        pass
    m = re.match(r"(\d{4})-(\d\d)-(\d\d)(?:[T ](\d\d):(\d\d)(?::(\d\d))?(?:\.\d+)?\s*(Z|[+-]\d\d:?\d\d)?)?", text)
    if not m:
        return 0.0
    try:
        t = calendar.timegm((*(int(x or 0) for x in m.groups()[:6]), 0, 0, 0))
    except (ValueError, OverflowError):
        return 0.0
    if m[7] and m[7] != "Z":
        t -= (1 if m[7][0] == "+" else -1) * (int(m[7][1:3]) * 3600 + int(m[7][-2:]) * 60)
    return float(t)


def parse(data: bytes, base: str) -> tuple[str, list[Item]]:
    """(the feed's title, what it has to download, as it lists it)"""
    try:
        root = ET.fromstring(data)
    except (ET.ParseError, ValueError, LookupError):
        raise FeedError("It isn't a feed that can be read") from None
    kind = _local(root.tag)
    if kind not in ("rss", "rdf", "feed"):
        raise FeedError("It isn't a feed")
    channel = next((c for c in root if _local(c.tag) == "channel"), root)
    show = _picture(channel, base, deep=False)
    entries = [n for n in root.iter() if _local(n.tag) in ("item", "entry")]
    items: list[Item] = []
    for node in entries[:MOST_ITEMS]:
        found: list[str] = []
        page = ""
        for c in node.iter():
            tag = _local(c.tag)
            if tag == "enclosure":
                found.append(c.get("url", ""))
            elif tag == "link" and (c.get("rel") or "").lower() == "enclosure":
                found.append(c.get("href", ""))
            elif tag == "content" and c.get("url"):  # (Media RSS)
                found.append(c.get("url", ""))
            elif tag == "link" and not page and (c.get("rel") or "alternate").lower() == "alternate":
                page = c.get("href") or (c.text or "").strip()
        if not found and url_extension(page) and categories.category_for("x." + url_extension(page)) != categories.OTHER:
            found.append(page)  # (some feeds' items are links to the files themselves)
        urls = [u for u in dict.fromkeys(urllib.parse.urljoin(base, u.strip()) for u in found if u.strip())
                if u.lower().startswith(("http://", "https://")) and not any(ord(c) < 33 for c in u)]
        title = _text(node, "title")[:300]
        image = _picture(node, base) or show
        when = _when(_text(node, "pubdate", "published", "updated", "date"))
        own = _text(node, "guid", "id")
        for n, url in enumerate(urls[:20]):
            key = hashlib.sha256((own + f"#{n}" if own and n else own or url).encode("utf-8", "replace")).hexdigest()[:20]
            items.append(Item(key, title or url.rsplit("/", 1)[-1], url, when, image))
    return _text(channel, "title")[:100], items


def _picture(node, base: str, deep: bool = True) -> str:
    """The artwork a feed gives (itunes:image, media:thumbnail, an RSS image or an Atom logo)."""
    for c in (node.iter() if deep else list(node)):
        tag = _local(c.tag)
        url = ""
        if tag == "image" and c.get("href"):
            url = c.get("href")
        elif tag == "thumbnail" and c.get("url"):
            url = c.get("url")
        elif tag == "image" and not deep:
            url = _text(c, "url")
        elif tag in ("logo", "icon") and not deep:
            url = (c.text or "").strip()
        url = urllib.parse.urljoin(base, url.strip()) if url else ""
        if url.lower().startswith(("http://", "https://")) and len(url) < 4000 and not any(ord(ch) < 33 for ch in url):
            return url
    return ""


def wanted(title: str, match: str) -> bool:
    """match: "word word, word -not": any of the choices, each of whose words must be in it (or not be)."""
    title = title.casefold()
    choices = [c.split() for c in match.casefold().split(",") if c.strip()]
    if not choices:
        return True

    def fits(words: list[str]) -> bool:
        return all(w[1:] not in title if len(w) > 1 and w[0] == "-" else w in title for w in words)

    return any(fits(words) for words in choices)


class Feeds:
    """Looks at the feeds when it's time, and remembers what they had. (Each look is made in its own thread's time.)"""

    def __init__(self, manager, path: Path):
        self.manager, self.path = manager, path
        self.lock = threading.RLock()
        self.state: dict[str, dict] = {}  # id -> {"seen": [...], "checked": time, "error": "", "title": ""}
        self.items: dict[str, list[Item]] = {}  # (what each had at its last look)
        self.fresh: dict[str, set[str]] = {}  # (what was new then)
        self.busy: set[str] = set()
        self.version = 0  # goes up with every change, for the window
        self._load()

    def _load(self) -> None:
        try:
            with open(self.path, encoding="utf-8") as f:
                raw = json.loads(unprotect_secret(json.load(f)["state"]) or "{}")
        except (OSError, ValueError, KeyError, TypeError):
            return
        for key, s in raw.items() if isinstance(raw, dict) else ():
            if isinstance(s, dict) and isinstance(s.get("seen"), list):
                self.state[key] = {"seen": [x for x in s["seen"] if isinstance(x, str)][-MOST_SEEN:],
                                   "checked": float(s.get("checked") or 0), "error": str(s.get("error") or ""),
                                   "title": str(s.get("title") or ""), "looked": bool(s.get("looked"))}

    def save(self) -> None:
        with self.lock:
            known = {f["id"] for f in self.manager.settings.feeds}
            self.state = {k: v for k, v in self.state.items() if k in known}
            data = {"state": protect_secret(json.dumps(self.state))}
        try:
            atomic_write_json(self.path, data)
        except OSError as e:
            log.warning("Couldn't save what the feeds had: %s", e)

    def title(self, feed: dict) -> str:
        return feed["name"] or self.state.get(feed["id"], {}).get("title") or urllib.parse.urlsplit(feed["url"]).hostname or feed["url"]

    def _of(self, feed: dict) -> dict:
        return self.state.setdefault(feed["id"], {"seen": [], "checked": 0.0, "error": "", "title": "", "looked": False})

    def due(self, feed: dict, now: float) -> bool:
        if not feed["on"] or feed["id"] in self.busy:
            return False
        return not 0 <= now - self.state.get(feed["id"], {}).get("checked", 0.0) < feed["every"] * 60

    def fetch(self, url: str) -> tuple[bytes, str]:
        """(the feed, the address it came from)"""
        s = self.manager.settings
        login = None if s.private_requests else s.login_for(url)
        headers = {"User-Agent": PRIVATE_USER_AGENT if s.private_requests else s.user_agent, "Accept": "*/*"}
        creds = http.Credentials.build(url, "", None, login["user"] if login else "",
                                       unprotect_secret(login["secret"]) if login and login["secret"] else "", {})
        opts = self.manager.transport_options()
        opts.timeout = min(opts.timeout, 30)
        try:
            stream = http.open_stream(url, headers, opts, creds=creds)
            try:
                data = b""
                while True:
                    piece = stream.read(256 * 1024)
                    if not piece:
                        return data, stream.url
                    data += piece
                    if len(data) > MAX_BYTES:
                        raise FeedError("It's too long to be a feed")
            finally:
                stream.close()
        except DownloadError as e:
            raise FeedError(str(e)) from None

    def check(self, feed: dict) -> list[Item]:
        """Look at one. What's new in it and wanted is added to its queue, or told of."""
        key = feed["id"]
        with self.lock:
            if key in self.busy:
                return []
            self.busy.add(key)
            self.version += 1
        new: list[Item] = []
        try:
            data, base = self.fetch(feed["url"])
            title, items = parse(data, base)
            if self.manager.settings.guard_local:  # (as for a page's links: a site doesn't get at this network)
                items = [i for i in items if not is_local_for(base, i.url)]
            with self.lock:
                s = self._of(feed)
                seen = set(s["seen"])
                fresh = [i for i in items if i.id not in seen]
                if s["looked"]:
                    new = [i for i in fresh if wanted(i.title, feed["match"])]
                s.update(title=title, error="", checked=time.time(), looked=True,
                         seen=(s["seen"] + [i.id for i in reversed(fresh)])[-MOST_SEEN:])
                self.items[key] = items
                self.fresh[key] = {i.id for i in new}
        except FeedError as e:
            with self.lock:
                self._of(feed).update(error=str(e), checked=time.time())
        finally:
            with self.lock:
                self.busy.discard(key)
                self.version += 1
        if new and feed["add"]:
            self.take(feed, list(reversed(new))[:MOST_AT_ONCE])  # (the oldest first; feeds have the newest first)
        elif new:
            self.manager.emit("feed", (self.title(feed), new, feed, False))
        self.save()
        return new

    def take(self, feed: dict, items: list[Item], tell: bool = True) -> list:
        """Add some of its items to its queue."""
        m = self.manager
        tasks = []
        for i in items:
            if m.find_by_url(i.url):
                continue
            t = m.create_task(i.url, filename=(i.name() or None) if feed["titles"] else None, folder=feed["folder"] or None,
                              queue=feed["queue"] if m.queue_settings(feed["queue"]) else "")
            t.picture_url = i.image
            m.add(t, "queue")
            tasks.append(t)
        if tasks and tell:
            m.emit("feed", (self.title(feed), items, feed, True))
        return tasks

    def tick(self) -> None:
        now = time.time()
        for feed in list(self.manager.settings.feeds):
            if self.due(feed, now):
                self.check(feed)


# --------------------------------------------------------------------------- a watched folder

def ready(folder: str, now: float | None = None) -> list[str]:
    """The files in it to read, the oldest first. (One that's still being written waits.)"""
    now = time.time() if now is None else now
    found = []
    try:
        with os.scandir(folder) as entries:
            for e in entries:
                if not e.name.lower().endswith(WATCHED) or not e.is_file(follow_symlinks=False):
                    continue
                st = e.stat()
                if st.st_size and st.st_size <= metalink.MAX_BYTES and not 0 <= now - st.st_mtime < STEADY:
                    found.append((st.st_mtime, e.path))
    except OSError:
        return []
    return [path for _, path in sorted(found)][:100]


def read(path: str) -> list[dict]:
    """What a file says to download, as create_task takes it."""
    from .ui.drops import link_in_file, links_in

    ext = os.path.splitext(path)[1].lower()
    if ext in (".metalink", ".meta4"):
        try:
            return [{"url": f.urls[0], "filename": f.name, "mirrors": f.urls[1:], "checksum_type": f.checksum_type,
                     "checksum_value": f.checksum} for f in metalink.read(path)]
        except (metalink.MetalinkError, OSError):
            return []
    if ext == ".url":
        return [{"url": u} for u in links_in(link_in_file(path))]
    try:
        with open(path, encoding="utf-8-sig", errors="replace") as f:
            return [{"url": u} for u in links_in(f.read(metalink.MAX_BYTES))][:MOST_LINKS]
    except OSError:
        return []


def put_away(path: str) -> bool:
    """Move a file that was read into the folder's own "Added" folder."""
    folder = os.path.join(os.path.dirname(path), DONE_FOLDER)
    stem, ext = split_ext(os.path.basename(path))
    try:
        os.makedirs(folder, exist_ok=True)
        to, n = os.path.join(folder, stem + ext), 1
        while os.path.exists(to):
            to, n = os.path.join(folder, f"{stem} ({n}){ext}"), n + 1
        os.rename(path, to)
        return True
    except OSError as e:
        log.info("A file that was read couldn't be put away: %s", e)
        return False


class WatchedFolder:
    def __init__(self, manager):
        self.manager = manager
        self._read: dict[str, float] = {}  # (files that couldn't be put away: path -> its time)

    def tick(self) -> None:
        s = self.manager.settings
        if not s.watch_folder or not s.watch_dir or not os.path.isdir(s.watch_dir):
            return
        for path in ready(s.watch_dir):
            try:
                changed = os.path.getmtime(path)
            except OSError:
                continue
            if self._read.get(path) == changed:
                continue
            tasks = []
            for item in read(path):
                if self.manager.find_by_url(item["url"]):
                    continue
                t = self.manager.create_task(**item)
                self.manager.add(t, "queue")
                tasks.append(t)
            if not put_away(path):
                self._read[path] = changed
            self.manager.emit("watched", (os.path.basename(path), tasks))


class Incoming(threading.Thread):
    """Looks at both, for as long as Downstream runs."""

    def __init__(self, manager, home: Path):
        super().__init__(daemon=True, name="ds-incoming")
        self.manager = manager
        self.feeds = Feeds(manager, home / "feeds.json")
        self.folder = WatchedFolder(manager)
        self._stop_it = threading.Event()
        self._look = threading.Event()

    def run(self) -> None:
        self._look.wait(8.0)  # (a moment, once Downstream has opened)
        while not self._stop_it.is_set():
            self._look.clear()
            for do in (self.folder.tick, self.feeds.tick):
                try:
                    do()
                except Exception:  # noqa: BLE001 - the next look may go better
                    log.exception("Looking for new downloads failed")
            self._look.wait(LOOK_EVERY)

    def wake(self) -> None:
        self._look.set()

    def stop(self) -> None:
        self._stop_it.set()
        self._look.set()
