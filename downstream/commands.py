"""What the command line can say about the links it gives, and adding them so.

It's for this PC's own command line only: a link from a web page (downstream://) comes with --link, after which nothing counts as
an option, and the local API takes these only from Downstream itself, with its key (see integration/server.py).
"""

from __future__ import annotations

import datetime
import os
import re
import time

from . import clock, winapi
from .util import parse_size, sanitize_filename

STARTS = ("ask", "now", "queue", "paused")
PRIORITIES = {"high": 1, "normal": 0, "low": -1}


def add_arguments(parser) -> None:
    g = parser.add_argument_group("the links", "With any of these, they're added without the Add window.")
    g.add_argument("--start", choices=STARTS, help="now, in the queue (as it is usually, with these), or paused")
    g.add_argument("--folder", metavar="FOLDER", help="where they're saved")
    g.add_argument("--filename", metavar="NAME", help="what the file is called (for one link)")
    g.add_argument("--queue", metavar="NAME", help="the queue they wait in")
    g.add_argument("--start-at", metavar="TIME", help="start by themselves then: 23:30, or 2026-12-31 23:30")
    g.add_argument("--priority", choices=list(PRIORITIES), help="before or after the others")
    g.add_argument("--connections", type=int, metavar="N", help="connections for each (0: automatic)")
    g.add_argument("--limit", metavar="SPEED", help="speed limit for each, such as 500KB or 2MB")
    g.add_argument("--referer", metavar="URL", help="the page they're from")
    g.add_argument("--checksum", metavar="SHA256", help="the file's SHA-256 (for one link)")
    g.add_argument("--tag", action="append", metavar="TAG", help="a tag (can be given several times)")


def when(text: str, now: datetime.datetime | None = None) -> float:
    """A time, the next one like it (ValueError if it can't be read, or has passed)."""
    now = now or winapi.local_now().replace(tzinfo=None)
    text = text.strip()
    m = re.fullmatch(r"(\d{4}-\d{1,2}-\d{1,2})[ T](.+)", text)
    hhmm = clock.parse(m[2] if m else text)
    if not hhmm:
        raise ValueError(text)
    hours, minutes = map(int, hhmm.split(":"))
    day = datetime.date(*map(int, m[1].split("-"))) if m else now.date()
    at = datetime.datetime.combine(day, datetime.time(hours, minutes))
    if not m and at <= now:
        at += datetime.timedelta(days=1)
    if at <= now:
        raise ValueError(text)
    return at.timestamp()


def given(args) -> tuple[dict | None, str]:
    """(what was said about the links, None if nothing was; what's wrong with it)"""
    raw = {"start": args.start, "folder": args.folder, "filename": args.filename, "queue": args.queue, "at": args.start_at,
           "priority": args.priority, "connections": args.connections, "limit": args.limit, "referer": args.referer,
           "checksum": args.checksum, "tags": args.tag}
    raw = {k: v for k, v in raw.items() if v is not None}
    if not raw or raw == {"start": "ask"}:
        return None, ""
    if not args.urls:
        return None, "These options are for links, and there isn't one."
    if raw.get("start") == "ask":
        return None, "--start ask shows the Add window, which the other options are instead of."
    out: dict = {"start": raw.get("start", "queue")}
    if "folder" in raw:
        out["folder"] = os.path.abspath(os.path.expandvars(raw["folder"]))
    if "filename" in raw or "checksum" in raw:
        if len(args.urls) > 1:
            return None, "--filename and --checksum are for one link."
    if "filename" in raw:
        out["filename"] = sanitize_filename(raw["filename"])
    if "checksum" in raw:
        if not re.fullmatch(r"[0-9a-fA-F]{64}", raw["checksum"].strip()):
            return None, "A SHA-256 is 64 hexadecimal characters."
        out["checksum"] = raw["checksum"].strip().lower()
    if "at" in raw:
        try:
            out["at"] = when(raw["at"])
        except ValueError:
            return None, f"“{raw['at']}” isn't a time to come. Write it like 23:30, or 2026-12-31 23:30."
    if "limit" in raw:
        try:
            out["limit"] = parse_size(raw["limit"].replace("/s", ""))
        except ValueError:
            return None, f"“{raw['limit']}” isn't a speed. Write it like 500KB or 2MB."
    if "priority" in raw:
        out["priority"] = PRIORITIES[raw["priority"]]
    for key in ("queue", "connections", "referer", "tags"):
        if key in raw:
            out[key] = raw[key]
    return clean(out), ""


def clean(raw) -> dict | None:
    """What came over the local API, as it must be (None if it isn't)."""
    if not isinstance(raw, dict) or raw.get("start") not in STARTS[1:]:
        return None
    out: dict = {"start": raw["start"]}
    for key, longest in (("folder", 1000), ("filename", 255), ("queue", 100), ("referer", 8000), ("checksum", 64)):
        if isinstance(raw.get(key), str) and raw[key].strip():
            out[key] = raw[key].strip()[:longest]
    if "folder" in out and not os.path.isabs(out["folder"]):
        del out["folder"]
    if "checksum" in out and not re.fullmatch(r"[0-9a-f]{64}", out["checksum"]):
        del out["checksum"]
    for key, low, high in (("priority", -1, 1), ("connections", 0, 32), ("limit", 0, 10 ** 12)):
        if isinstance(raw.get(key), int) and not isinstance(raw[key], bool):
            out[key] = min(high, max(low, raw[key]))
    if isinstance(raw.get("at"), (int, float)) and not isinstance(raw["at"], bool) and 0 < raw["at"] < 1e11:
        out["at"] = float(raw["at"])
    if isinstance(raw.get("tags"), list):
        out["tags"] = [t for t in raw["tags"] if isinstance(t, str)][:20]
    return out


def add(manager, urls: list[str], opts: dict) -> tuple[list, str]:
    """Add them. (the downloads, what to say if something wasn't as it was asked)"""
    from .ui.library import tags_in

    said, qid = "", ""
    if opts.get("queue"):
        name = opts["queue"].casefold()
        qid = next((q["id"] for q in manager.settings.queues if q["name"].casefold() == name), "")
        if not qid and name not in ("main", "main queue"):
            said = f"There's no queue called “{opts['queue']}”: the main one was used."
    tasks = []
    for url in urls:
        t = manager.create_task(url, folder=opts.get("folder") or None, filename=opts.get("filename") or None,
                                referer=opts.get("referer", ""), connections=opts.get("connections", 0),
                                speed_limit=opts.get("limit", 0), queue=qid, checksum_type="sha256" if opts.get("checksum") else "",
                                checksum_value=opts.get("checksum", ""))
        t.priority = opts.get("priority", 0)
        t.tags = tags_in(", ".join(opts.get("tags", [])))
        at = opts.get("at", 0.0)
        manager.add(t, "paused" if at else opts["start"])
        if at > time.time():
            manager.start_later([t], at)
        t.log("Added from the command line")
        tasks.append(t)
    return tasks, said
