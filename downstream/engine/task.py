"""One download: probing, segment planning, parallel connections, pause/resume and finishing.

Threads
-------
* The task's controller thread (_run) probes the server, plans segments and supervises workers.
* One SegmentWorker thread per connection streams a byte range into the shared .dspart file.
  When a worker finishes early the controller splits the largest unfinished segment in two and
  gives the second half to a new connection, so every connection stays busy until the end.

Every write happens under task.lock, which is also what makes the saved segment positions
consistent with the bytes on disk (to_dict flushes the file under the same lock).
"""

from __future__ import annotations

import collections
import dataclasses
import email.utils
import json
import os
import shutil
import threading
import time
import traceback
import urllib.parse
import uuid
from enum import Enum
from typing import TYPE_CHECKING

from ..categories import OTHER, category_for
from ..config import PRIVATE_USER_AGENT, is_encrypted, portable
from ..hashes import Cancelled, compute_hashes
from ..quarantine import Blocked, mark_downloaded
from ..util import (
    PART_SUFFIX,
    existing_ancestor,
    extension_for_type,
    human_duration,
    human_size,
    needs_extension,
    sanitize_filename,
    sniff_extension,
    split_ext,
    with_extension,
)
from ..winapi import hide_file, make_sparse, protect_secret, set_file_size, unprotect_secret
from . import extract, hls, http, route, sftp, streams, sums
from .errors import DownloadError, FatalDownloadError, NeedsRestart, StopRequested
from .ratelimit import RateLimiter
from .tuner import MOST, UNKNOWN_SPEED, Tuner

if TYPE_CHECKING:
    from .manager import DownloadManager


class Status(str, Enum):
    QUEUED = "queued"
    CONNECTING = "connecting"
    DOWNLOADING = "downloading"
    VERIFYING = "verifying"
    PAUSED = "paused"
    COMPLETED = "completed"
    FAILED = "failed"


ACTIVE_STATUSES = frozenset({Status.CONNECTING, Status.DOWNLOADING, Status.VERIFYING})
CHECKSUM_TYPES = ("md5", "sha1", "sha256", "sha512")
DISK_RESERVE = 256 * 1024 * 1024  # stop downloading when less than this is free
PAGE_TYPES = ("text/html", "application/xhtml+xml")
PAGE_EXTENSIONS = (".svg", ".xml", ".txt", ".md")  # (kinds of file a page may well be called)
SPACE_CHECK_EVERY = 32 * 1024 * 1024  # bytes written between free-space checks


class _Cancelled(Exception):
    pass


class Segment:
    """Byte range [start, end] (inclusive). end None = unknown length, read to EOF. pos = next byte to write."""

    __slots__ = ("start", "end", "pos", "worker")

    def __init__(self, start: int, end: int | None, pos: int | None = None):
        self.start = start
        self.end = end
        self.pos = start if pos is None else pos
        self.worker: SegmentWorker | None = None

    @property
    def done(self) -> bool:
        return self.end is not None and self.pos > self.end

    @property
    def remaining(self) -> int | None:
        return None if self.end is None else max(0, self.end - self.pos + 1)

    def to_list(self) -> list:
        return [self.start, self.end, self.pos]

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"Segment({self.start}, {self.end}, pos={self.pos})"


ROUTE_WAIT = 10.0  # seconds between looks for a way out that isn't there (see route.py)


class SegmentWorker(threading.Thread):
    QUICK_RETRIES = 2  # reconnects before the error goes up to the task (which re-probes)

    def __init__(self, task: "DownloadTask", segment: Segment, index: int, stream: http.Stream | None = None):
        super().__init__(daemon=True, name=f"ds-{task.id[:6]}-c{index}")
        self.task = task
        self.segment = segment
        self.index = index
        self.stream = stream
        self.cancelled = False
        self.received = 0
        self._progressed = False
        self.read_since: float | None = None  # set while blocked waiting for data
        self.last_data: float | None = None  # when data last arrived
        self.kicked = False

    def abort(self) -> None:
        self.cancelled = True
        stream = self.stream
        if stream is not None:
            stream.abort()

    def kick(self) -> None:
        """Drop a stalled connection; the worker reconnects and carries on from the same byte."""
        self.read_since = None
        self.kicked = True
        stream = self.stream
        if stream is not None:
            stream.abort()

    def _should_stop(self) -> bool:
        return self.cancelled or self.task._halt.is_set()

    def run(self) -> None:
        t = self.task
        failures = 0
        try:
            while not self._should_stop():
                with t.lock:
                    seg = self.segment
                    if seg.done:
                        return
                    start, end = seg.pos, seg.end
                try:
                    if self.stream is None:
                        self.stream = t._open_segment_stream(start, end)
                    if self._pump():
                        return
                except _Cancelled:
                    return
                except DownloadError as e:
                    if self._should_stop():
                        return
                    if not e.retryable or isinstance(e, NeedsRestart) or e.problem == "route":
                        t._worker_failed(self, e)
                        return
                    if self.kicked:  # we dropped it ourselves for stalling: reconnect straight away
                        self.kicked = False
                        continue
                    if not t.resumable and seg.pos > 0:  # the task starts over (no use in waiting first)
                        t._worker_failed(self, NeedsRestart(f"{e}. The site can't resume, so it starts over",
                                                            problem=e.problem or "cut"))
                        return
                    if self._progressed:
                        failures = 0
                        self._progressed = False
                    failures += 1
                    if failures > self.QUICK_RETRIES:
                        t._worker_failed(self, e)
                        return
                    delay = e.retry_after if e.retry_after is not None else min(30.0, t.settings.retry_delay * failures)
                    if e.problem == "busy" and t.is_one_too_many(self):
                        t._worker_failed(self, e)  # it allows fewer connections: asking again only annoys it
                        return
                    t.log(f"Connection {self.index}: {e}; reconnecting in {delay:.0f}s")
                    until = time.monotonic() + min(delay, 120.0)
                    while (left := until - time.monotonic()) > 0:
                        if t._halt.wait(min(left, 0.25)) or self.cancelled:
                            return
                finally:
                    if self.stream is not None:
                        self.stream.close()
                        self.stream = None
        except Exception as e:  # a bug must not leave the task hanging
            t.log(traceback.format_exc())
            t._worker_failed(self, FatalDownloadError(f"Internal error: {e!r}"))
        finally:
            with t.lock:
                if self.segment.worker is self:
                    self.segment.worker = None
            t._wake.set()

    def _pump(self) -> bool:
        """Copy from the stream into the file. True when the segment is finished."""
        t = self.task
        stream = self.stream
        global_limiter = t.manager.global_limiter
        while True:
            if self._should_stop():
                raise _Cancelled
            size = min(t.limiter.chunk_size(), global_limiter.chunk_size())
            # Pay for the chunk before reading it, so no connection gets a free first chunk.
            t.limiter.consume(size, self._should_stop)
            global_limiter.consume(size, self._should_stop)
            if self._should_stop():
                raise _Cancelled
            self.read_since = time.monotonic()
            try:
                data = stream.read(size)
            finally:
                self.read_since = None
            if data:
                self.last_data = time.monotonic()
            if len(data) < size:
                t.limiter.refund(size - len(data))
                global_limiter.refund(size - len(data))
            if self._should_stop():
                raise _Cancelled
            if not data:
                with t.lock:
                    seg = self.segment
                    if seg.end is None:  # length unknown: EOF is the end
                        seg.end = seg.pos - 1
                        return True
                    if seg.done:
                        return True
                raise DownloadError("Connection closed before the data was complete")
            if t._write(self, data):
                return True
            self._progressed = True


# Request headers that tell one person's browser from another's (what they start with).
IDENTIFYING = ("user-agent", "accept-language", "referer", "origin", "cookie", "sec-", "x-client-data", "dnt", "via",
               "x-forwarded", "forwarded", "x-requested-with", "from")

# A stream's file, which is named by what its pieces are: what counts as that kind already, and what's replaced.
SAME_KIND = ({".ts", ".m2ts", ".mts"}, {".mp4", ".m4v", ".mov"}, {".m4a"}, {".aac"}, {".mp3"}, {".ac3"})
STREAM_ENDINGS = {".m3u8", ".m3u", ".mpd", ".ts", ".mp4", ".mkv", ".webm", ".avi", ".m4v", ".mov", ".aac", ".mp3", ".m4a", ".ac3"}

PREVIEWABLE = ("Video", "Music")  # (only these: nothing to run, and no document to open, before it's marked)

# What a download does once it's finished. "move" and the rest happen as it finishes: the move here, in the
# engine (so the notification already shows where it went), the others in the window.
WHEN_DONE = {
    "none": "Nothing",
    "open": "Open the file",
    "folder": "Show it in its folder",
    "move": "Move it to a folder",
    "run": "Open it with a program",
    "extract": "Extract it",
}


class DownloadTask:
    PERSISTED = (
        "id", "folder", "filename", "category", "auth_user", "auth_secret", "auth_key",
        "connections", "speed_limit", "checksum_type", "checksum_value", "checksum_actual", "checksum_ok",
        "size", "resumable", "etag", "last_modified", "content_type", "created",
        "completed_at", "name_locked", "folder_auto", "file_complete", "active_seconds",
        "when_done", "when_done_target", "queue", "sequential", "problem", "login_saved", "quality", "stream",
        "start_at", "archive_ok", "priority", "sound", "subtitles",
        "tags", "note",
    )
    # (these too, unless it's saved for other PCs to read: see to_dict)
    NAMES = ("folder", "filename", "category", "auth_user", "auth_key", "checksum_value", "checksum_actual", "etag",
             "last_modified", "content_type", "when_done_target", "tags", "note")
    # Saved encrypted for this Windows user: addresses often carry one-time access codes, cookies
    # and headers carry sign-ins, and errors and the log can quote addresses.
    SECRET = ("url", "referer", "final_url", "cookies", "headers", "browser_cookies", "error", "mirrors", "picture_url")

    def __init__(self, url: str, folder: str, filename: str, *, id: str | None = None):
        self.id = id or uuid.uuid4().hex
        self.url = url
        self.folder = folder
        self.filename = filename
        self.category = category_for(filename)
        self.referer = ""
        self.picture_url = ""  # the picture its feed gives for it (see pictures.py)
        self.headers: dict[str, str] = {}
        self.cookies = ""  # Cookie header text, as shown and edited in the dialogs
        # The same cookies as the browser gave them, with domain, path and https-only flags, so each
        # goes only where the browser would send it. Dropped if the user edits the text above.
        self.browser_cookies: list[dict] = []
        self.auth_user = ""
        self.auth_secret = ""  # password, DPAPI-protected
        self.auth_key = ""  # an SSH key file, for SFTP
        self.login_saved = False  # it's the one saved for the site
        self.unchecked = False  # (runtime) its site's certificate isn't checked, until Downstream closes
        self.connections = 0  # 0 = use the global setting, -1 = automatic, else this many
        self.speed_limit = 0  # bytes/s, 0 = unlimited
        self.checksum_type = ""
        self.checksum_value = ""
        self.checksum_actual = ""
        self.checksum_ok: bool | None = None
        self.name_locked = False  # True when the user chose the name; the server's name won't replace it
        self.folder_auto = True  # True when the folder came from the category rules
        # What happens once it's finished (see WHEN_DONE): the target is the folder to move it to, or the
        # program to open it with.
        self.when_done = "none"
        self.when_done_target = ""
        self.extracted_to = ""  # (runtime) where its archive was extracted
        self.archive_ok: bool | None = None  # an archive that was tested: whether it's whole
        self.queue = ""  # the queue it waits in: "" for the main one, else a queue's id (Settings.queues)
        # Downloaded from the start onwards (in small pieces, taken in order) so it can be previewed.
        self.sequential = False
        self.start_at = 0.0  # when it starts by itself (time.time()), 0 if it doesn't
        self.priority = 0  # 1 before the others and with more of the speed, -1 after them and with less
        self.tags: list[str] = []
        self.note = ""
        self.failed_at = 0.0  # (runtime) when it failed, and how often it was tried again later since
        self.later_tries = 0
        self.yield_rate = 0  # (runtime) bytes a second, while ones with a higher priority run (0: no less than usual)
        self.checksum_from = ""  # (runtime) where its checksum was found, if it wasn't given
        self.wanted = False  # (runtime) it starts as soon as there's room, whether or not its queue is running
        # A stream of pieces (see streams.py): which of its qualities (by bits a second, 0 for the best), and how far it is.
        self.quality = 0
        self.stream: dict | None = None
        self.stream_done: set[int] = set()  # (runtime) the pieces that are there
        self.joining = False  # (runtime) they all are, and one file is made of them
        self.sound = ""  # which of its sounds (hls.Track.key; "" for the usual one)
        self.subtitles = ""  # which of its subtitles (their keys, a line each; "all"; "" for none)
        self._text_files: list[tuple[str, str]] = []  # (runtime) (language, where) of those that were saved
        self._sound_file = ""  # (runtime) its sound, where that stays a file of its own
        self.preview_link = ""  # (runtime) the link a player opened it through, while it downloaded
        # Other addresses for the same file (mirrors): new connections are spread over them and the main one.
        # Logins, cookies and custom headers still go only to the main address's site.
        self.mirrors: list[str] = []
        self._bad_mirrors: set[str] = set()  # (runtime) mirrors left out for this run
        self._next_source = 0

        self.status = Status.QUEUED
        self.error = ""
        self.problem = ""  # what kind of error it is (see DownloadError), for advice about it
        self.size: int | None = None
        self.downloaded = 0
        self.resumable: bool | None = None
        self.etag = ""
        self.last_modified = ""
        self.final_url = ""
        self.content_type = ""
        self.created = time.time()
        self.completed_at: float | None = None
        self.file_complete = False
        self.active_seconds = 0.0
        self.segments: list[Segment] = []
        self.log_lines: collections.deque = collections.deque(maxlen=300)

        # runtime only
        self.manager: DownloadManager | None = None
        self.lock = threading.RLock()
        self.limiter = RateLimiter(0)
        self.force_start = False
        self.resume_after_stop = False
        self.speed = 0.0
        self.retry_at: float | None = None
        self.attempt = 0  # which retry it's waiting for
        self._samples: collections.deque = collections.deque()
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._halt = threading.Event()
        self._wake = threading.Event()
        self._stop_status = Status.PAUSED
        self._workers: list[SegmentWorker] = []
        self._file = None
        self._error: DownloadError | None = None
        self._conn_cap = MOST
        self._tuner: Tuner | None = None  # finds the number of connections, when that's automatic
        self._plain = False  # ask for the whole file, as browsers do, instead of for the bytes from 0 on
        self._no_https = False  # its site doesn't have it over https
        self.received = 0  # everything that has arrived since Downstream started (it only goes up)
        self._headers: dict[str, str] = {}
        self._creds: http.Credentials | None = None
        self._transport = http.TransportOptions()
        self._since_space_check = 0

    # ------------------------------------------------------------------ derived state

    @property
    def settings(self):
        return self.manager.settings

    @property
    def path(self) -> str:
        return os.path.join(self.folder, self.filename)

    @property
    def part_path(self) -> str:
        return self.path + PART_SUFFIX

    @property
    def is_running(self) -> bool:
        t = self._thread
        return t is not None and t.is_alive()

    @property
    def stopping(self) -> bool:
        return self.is_running and self._stop.is_set()

    @property
    def lost_if_stopped(self) -> int:
        """How many bytes would have to be downloaded again if it stopped now (none where the site can resume)."""
        if self.status != Status.DOWNLOADING or self.resumable is not False or self.file_complete:
            return 0
        return self.downloaded if self.is_running and not self.stopping else 0

    @property
    def pieces_folder(self) -> str:
        """Where a stream's pieces wait to be joined."""
        return os.path.join(self.folder, f".{sanitize_filename(self.id)[:16]}.pieces")

    def segment_view(self) -> tuple[int | None, list]:
        """(how long the picture of it is, its stretches: (from, to, how far, whether something arrives there))."""
        with self.lock:
            if self.stream and self.status != Status.COMPLETED:
                out, start = [], None  # a stretch for each run of pieces that are there
                total = self.stream.get("total", 0)
                for i in range(total + 1):
                    if i in self.stream_done and i < total:
                        start = i if start is None else start
                    elif start is not None:
                        out.append((start, i - 1, i, False))
                        start = None
                return total or None, out
            return self.size, [(s.start, s.end, s.pos, s.worker is not None) for s in self.segments]

    def add_bytes(self, n: int) -> None:
        """A piece of a stream has got that much more."""
        with self.lock:
            self.downloaded += n
            self.received += n
            self._since_space_check += n
            if self._since_space_check < SPACE_CHECK_EVERY:
                return
            self._since_space_check = 0
        self._check_space_left()

    def take_back(self, n: int) -> None:
        with self.lock:
            self.downloaded = max(0, self.downloaded - n)

    def take_ending(self, ending: str) -> None:
        """Name a stream's file by what it turned out to be (before anything is in it)."""
        stem, ext = split_ext(self.filename)
        if any(ext.lower() in kinds and ending in kinds for kinds in SAME_KIND):
            return
        if ext.lower() not in STREAM_ENDINGS:
            stem = self.filename
        self.filename = self.manager.unique_name(self.folder, stem + ending, exclude=self)
        self.category = category_for(self.filename)

    @property
    def progress(self) -> float | None:
        if self.status == Status.COMPLETED:
            return 1.0
        if self.stream and not self.file_complete:
            total = self.stream.get("total") or 0
            return min(1.0, self.stream.get("done", 0) / total) if total else 0.0
        if self.size:
            return min(1.0, self.downloaded / self.size)
        if self.size == 0:
            return 1.0 if self.file_complete else 0.0
        return None

    @property
    def eta(self) -> float | None:
        if self.stream and self.status == Status.DOWNLOADING:
            p = self.progress
            return self.downloaded * (1 - p) / p / self.speed if p and self.speed > 0 else None
        if self.size and self.speed > 0 and self.status == Status.DOWNLOADING:
            return max(0.0, (self.size - self.downloaded) / self.speed)
        return None

    @property
    def active_connections(self) -> int:
        return sum(1 for w in list(self._workers) if w.is_alive())

    @property
    def host(self) -> str:
        return urllib.parse.urlsplit(self.final_url or self.url).hostname or ""

    @property
    def site(self) -> str:
        """Where its address is (not where that led, which can be another server each time)."""
        return urllib.parse.urlsplit(self.url).hostname or ""

    @property
    def automatic(self) -> bool:
        """The number of connections is found for it (see tuner.py), rather than chosen by the user."""
        return self.connections < 0 or (self.connections == 0 and
                                        (self.manager is None or self.settings.connections == 0))

    def connection_limit(self) -> int:
        if self.automatic:
            tuner = self._tuner
            n = tuner.n if tuner is not None else UNKNOWN_SPEED
        else:
            n = max(1, min(MOST, int(self.connections or self.settings.connections)))
        if self.manager is not None and self.settings.hide_with == "tor":
            n = min(n, route.TOR_MOST)
        if sftp.is_sftp(self.url):
            n = min(n, sftp.MOST)
        return n

    def allowed_connections(self) -> int:
        """The most it may open, when that's automatic: fewer than MOST for a while after the site refused some."""
        host = self.manager.network.hosts.get(self.site)
        return host.allowed(time.monotonic()) if host is not None else MOST

    def set_speed_limit(self, bps: int) -> None:
        self.speed_limit = max(0, int(bps))
        self.apply_rate()

    def apply_rate(self) -> None:
        self.limiter.set_rate(min((r for r in (self.speed_limit, self.yield_rate) if r), default=0))

    def log(self, message: str) -> None:
        self.log_lines.append((time.time(), message))

    def sample(self, now: float) -> None:
        self._samples.append((now, self.downloaded))
        while len(self._samples) > 2 and now - self._samples[0][0] > 4.0:
            self._samples.popleft()
        t0, d0 = self._samples[0]
        if now - t0 >= 0.4:
            self.speed = max(0.0, (self.downloaded - d0) / (now - t0))

    def request_headers(self) -> dict[str, str]:
        """Headers any server may see. Cookies, the password and custom headers are in credentials()."""
        if self.settings.private_requests:
            return {"User-Agent": PRIVATE_USER_AGENT, "Accept": "*/*"}
        h = {"User-Agent": self.settings.user_agent, "Accept": "*/*"}
        if self.referer:
            h["Referer"] = self.referer  # trimmed per request, as browsers do
        return h

    def credentials(self, url: str = "") -> http.Credentials:
        """What only its own site may see. With private requests, just what the user typed for this download: not
        the browser's cookies, a saved login, or headers that tell one person's browser from another's."""
        private = self.settings.private_requests
        user, cookies, browser, headers = self.auth_user, self.cookies, self.browser_cookies, self.headers
        if self.login_saved and (private or self.unchecked):
            user = ""
        if private:
            cookies, browser = ("", []) if browser else (cookies, [])
            headers = {k: v for k, v in headers.items() if not k.lower().startswith(IDENTIFYING)}
        password = unprotect_secret(self.auth_secret) if user else ""
        return http.Credentials.build(url or self.url, cookies, browser or None, user, password, headers,
                                      self.auth_key if user else "")

    @property
    def via(self) -> str:
        """What hides this PC's address from its site, in a word ("" for nothing)."""
        return route.hides(self._transport) if self.is_running else ""

    @property
    def encrypted(self) -> bool:
        """What's downloaded can't be read or altered on the way (or doesn't come over the internet)."""
        address = self.final_url or self.url
        return is_encrypted(address) or route.is_local_name(urllib.parse.urlsplit(address).hostname or "")

    # ------------------------------------------------------------------ control (called by the manager)

    def start(self) -> None:
        if self.is_running:
            return
        self._stop = threading.Event()
        self._halt = threading.Event()
        self._wake = threading.Event()
        self._stop_status = Status.PAUSED
        self.resume_after_stop = False
        self.force_start = self.wanted = False
        self.start_at = 0.0
        self._bad_mirrors = set()  # (each run gives every mirror another chance)
        self.error = self.problem = ""
        self.attempt = 0
        self.retry_at = None
        self.speed = 0.0
        self._samples.clear()
        self.yield_rate = 0
        self.apply_rate()
        self.status = Status.CONNECTING
        self._thread = threading.Thread(target=self._run, daemon=True, name=f"ds-{self.id[:6]}")
        self._thread.start()

    def request_stop(self, status: Status = Status.PAUSED) -> bool:
        if not self.is_running:
            return False
        self._stop_status = status
        self._stop.set()
        self._halt.set()
        with self.lock:
            workers = list(self._workers)
        for w in workers:
            w.abort()
        return True

    def join(self, timeout: float | None = None) -> None:
        t = self._thread
        if t is not None:
            t.join(timeout)

    def reset_progress(self) -> None:
        """Forget all progress (used by Redownload). The task must not be running."""
        with self.lock:
            self.segments = []
            self.downloaded = 0
            self.size = None
            self.resumable = None
            self.etag = self.last_modified = ""
            self.file_complete = False
            self.completed_at = None
            self.checksum_ok = None
            self.checksum_actual = ""
            self.archive_ok = None
            self.error = self.problem = ""
            self.active_seconds = 0.0
            self.stream, self.stream_done = None, set()
        streams.clear(self.pieces_folder)
        for p in (self.part_path,):
            try:
                os.remove(p)
            except OSError:
                pass

    # ------------------------------------------------------------------ the controller thread

    def _run(self) -> None:
        s = self.settings
        attempt = 0
        mark = self.downloaded
        self._plain = self._no_https = False
        waiting = ""
        try:
            if self.file_complete:
                if os.path.exists(self.path):
                    self._verify_and_complete()
                    return
                self.log("The finished file is missing; downloading it again")
                self.reset_progress()
            while True:
                if self._stop.is_set():
                    raise StopRequested
                try:
                    self._download()
                    break
                except DownloadError as e:
                    self._close_file()
                    if self._stop.is_set():
                        raise StopRequested from None
                    if not e.retryable:
                        self._fail(str(e), e.problem)
                        return
                    if e.problem == "route":  # it waits, however long: it's not to go out any other way
                        if waiting != str(e):
                            waiting = str(e)
                            self.log(f"Waiting: {e}")
                        self.error, self.problem, self.status = str(e), e.problem, Status.CONNECTING
                        self.retry_at = time.time() + ROUTE_WAIT
                        if self._stop.wait(ROUTE_WAIT):
                            raise StopRequested from None
                        self.retry_at = None
                        continue
                    waiting = ""
                    if isinstance(e, NeedsRestart):
                        # It can't resume, so there's nothing to lose by asking without a byte range. Some
                        # servers answer "from 0 on" with the size of it all, but send only the first byte.
                        self._plain = True
                    if self.downloaded > mark:  # made progress since last failure: fresh retry budget
                        attempt = 0
                        mark = self.downloaded
                    attempt += 1
                    if attempt > s.max_retries:
                        tries = f"{s.max_retries} retr{'y' if s.max_retries == 1 else 'ies'}"
                        self._fail(f"{e} (gave up after {tries})", e.problem)
                        return
                    delay = e.retry_after if e.retry_after is not None else s.retry_delay * 2 ** (attempt - 1)
                    delay = min(300.0, delay)
                    if self.automatic and e.problem in ("busy", "reset"):
                        self._ease_off(attempt)
                    self.error, self.problem, self.attempt = str(e), e.problem, attempt
                    self.retry_at = time.time() + delay
                    self.status = Status.CONNECTING
                    self.log(f"{e}. Retrying in {delay:.0f}s (attempt {attempt} of {s.max_retries})")
                    if self._stop.wait(delay):
                        raise StopRequested from None
                    self.retry_at = None
            self._finalize()
        except StopRequested:
            self._close_file()
            self.status = self._stop_status
            self.log("Paused" if self._stop_status == Status.PAUSED else "Stopped")
        except Exception as e:  # pragma: no cover - last-resort guard
            self.log(traceback.format_exc())
            self._fail(f"Internal error: {e!r}")
        finally:
            self._close_file()
            self.speed = 0.0
            self.retry_at = None
            self._samples.clear()
            if self.manager is not None:
                self.manager._on_task_finished(self)

    def _download(self) -> None:
        self._headers = self.request_headers()
        self._creds = self.credentials()
        self._transport = dataclasses.replace(self.manager.transport_options(), verify_tls=not self.unchecked)
        self.status = Status.CONNECTING
        self.manager.mark_dirty()
        have_progress = self.downloaded > 0 and bool(self.segments)
        self.log(f"Connecting to {self.host or self.url}")
        result = self._probe()
        try:
            if self._stop.is_set():
                raise StopRequested
            if self._is_stream(result):
                self._download_stream(result)
                return
            if self._is_web_page(result):  # (before anything already downloaded is thrown away for it)
                raise FatalDownloadError("The site sent a web page instead of the file", problem="page")
            self.final_url = result.url
            fresh = not have_progress
            if have_progress:
                problem = ""
                if not os.path.exists(self.part_path):
                    problem = "the partial file is missing"
                elif not result.resumable:
                    problem = "the server does not support resuming"
                elif result.size != self.size:
                    problem = f"the file size changed ({human_size(self.size)} -> {human_size(result.size)})"
                elif self.etag and result.etag and result.etag != self.etag:
                    problem = "the file changed on the server (ETag differs)"
                elif self.last_modified and result.last_modified and result.last_modified != self.last_modified:
                    problem = "the file changed on the server (Last-Modified differs)"
                if problem:
                    self.log(f"Starting over: {problem}")
                    fresh = True
            self.size = result.size
            self.resumable = result.resumable
            self.etag = result.etag
            self.last_modified = result.last_modified
            self.content_type = result.content_type
            self._start_tuner()
            if fresh:
                self._adopt_server_name(result.filename)
                with self.lock:
                    self.downloaded = 0
                    self.segments = self._plan_segments()
                self._open_file(create=True)
            else:
                result.close()  # resuming at saved offsets; the stream from byte 0 is no use
                self._open_file(create=False)
                if self.sequential and self.resumable:
                    with self.lock:
                        self._in_order()
            self._check_disk_space()
            kind = "resumable" if self.resumable else "not resumable"
            self.log(f"Size {human_size(self.size)}, {kind}, from {self.host}")
            self.status = Status.DOWNLOADING
            self.error = self.problem = ""
            self.manager.mark_dirty()
            stream, result.stream = result.stream, None
            self._run_workers(stream)
        finally:
            result.close()
        self._close_file()

    def _is_stream(self, result: http.ProbeResult) -> bool:
        """It's a stream's playlist, to fetch what it lists. (Unless it's the playlist itself that's wanted.)"""
        if result.stream is None or self.quality == streams.PLAYLIST_ITSELF or not result.url.lower().startswith("http"):
            return False
        kind = result.content_type.lower()
        if not (self.stream or hls.may_be_one(kind, result.url, self.url)):
            return False
        start = result.stream.peek(4096)
        if streams.is_one(kind, start):
            return True
        if self.stream or (kind in PAGE_TYPES and start.lstrip(b"\xef\xbb\xbf \t\r\n")[:1] == b"<"):
            raise FatalDownloadError("The site sent something else instead of the stream's playlist", problem="page")
        return False

    def _download_stream(self, result: http.ProbeResult) -> None:
        self.final_url = result.url
        self.content_type, self.etag, self.last_modified = result.content_type, "", ""
        hls.allowed(self.url)
        if self.stream is None:
            listed = self.filename.lower().endswith(hls.LISTS)
            if listed or not self.name_locked:
                self.name_locked = False
                self._adopt_server_name(streams.name_for(result.url, self.filename if listed else result.filename) + ".mp4")
        job = streams.StreamJob(self)
        job.plan(result)
        s = self.stream
        self.log(f"A stream of {s['total']} pieces, {human_duration(s['seconds']) or 'some'} long" +
                 (f", {s['quality']}" if s["quality"] else "") + (f": {s['done']} are here already" if s["done"] else ""))
        self.status = Status.DOWNLOADING
        self.error = self.problem = ""
        self.manager.mark_dirty()
        try:
            job.run()
            job.subtitles()
            self.joining = True
            job.join()
        finally:
            self.joining = False
            job.close()

    def _probe(self) -> http.ProbeResult:
        """Ask its site for it: over https first, where its address says http."""
        s, parts = self.settings, urllib.parse.urlsplit(self.url)
        host = parts.hostname or ""
        if s.guard_local and self.referer and route.is_local_name(host) and \
                not route.is_local_name(urllib.parse.urlsplit(self.referer).hostname or ""):
            raise route.LocalAddress(host)
        if s.https_first and parts.scheme.lower() == "http" and not (self._no_https or parts.port or
                                                                     route.is_local_name(host)):
            secure = urllib.parse.urlunsplit(("https", *parts[1:]))
            creds = self.credentials(secure)
            opts = dataclasses.replace(self._transport, timeout=min(10.0, self._transport.timeout))
            try:
                result = http.probe(secure, self._headers, opts, keep_stream=True, creds=creds, plain=self._plain)
                if not self._is_web_page(result):
                    if result.stream is not None:
                        result.stream.set_timeout(self._transport.timeout)
                    self._creds = creds
                    self._transport.public_only = result.stream is not None and result.stream.public
                    self.log("Using https")
                    return result
                result.close()
                self.log("Over https there's only a web page: using http")
            except DownloadError as e:
                if e.problem in ("route", "busy") or isinstance(e, route.LocalAddress) or self._stop.is_set():
                    raise
                self.log(f"Not available over https ({e}): using http")
            self._no_https = True
        result = http.probe(self.url, self._headers, self._transport, keep_stream=True, creds=self._creds,
                            plain=self._plain)
        self._transport.public_only = result.stream is not None and result.stream.public
        return result

    def _start_tuner(self) -> None:
        network, now = self.manager.network, time.monotonic()
        limits = [r for r in (self.speed_limit, self.manager.global_limiter.rate) if r]
        n = network.recommend(self.site, self.size, self.resumable, self.settings.min_segment_kb * 1024, now,
                              min(limits, default=0))
        self._tuner = Tuner(network, network.host(self.site), n, now)
        if self.automatic:
            self.log(f"Automatic connections: starting with {n}")

    def _tune(self, flow: tuple[int, frozenset], now: float) -> None:
        """Let the tuner see how it's going (call with the lock held)."""
        tuner = self._tuner
        if tuner is None or not self.automatic:
            return
        left = sum(s.remaining or 0 for s in self.segments)
        min_seg = self.settings.min_segment_kb * 1024
        limits = [r for r in (self.speed_limit, self.manager.global_limiter.rate) if r]
        held_back = any(self.manager.total_speed_seen >= r * 0.8 for r in limits)
        if not self.resumable or left < max(self.speed * 5, 2 * min_seg * tuner.n):
            tuner.finish(now)  # it'll be done in a moment
        else:
            tuner.tick(now, flow[0], flow[1], sum(1 for w in self._workers if not w.cancelled),
                       steady=not held_back)
        self._tuner_news()

    def _tuner_news(self) -> None:
        tuner = self._tuner
        while tuner is not None and tuner.news:
            self.log(f"Automatic connections: {tuner.news.pop(0)}")

    def _ease_off(self, attempt: int) -> None:
        """The site turned the whole download away: try again with fewer connections, and then with one."""
        host = self.manager.network.host(self.site)
        n = min(self._tuner.n if self._tuner is not None else UNKNOWN_SPEED, host.allowed(time.monotonic()))
        host.refused(max(1, n // 2) if attempt == 1 else 1, time.monotonic())

    def _is_web_page(self, result: http.ProbeResult) -> bool:
        """A page (asking to sign in, or to wait, say) has come instead of a file that isn't one. Only for names
        of a known kind of file: "www.example.org" and "Python_3.12" are pages that look as if they had one."""
        ext = os.path.splitext(self.filename)[1].lower()
        if result.content_type.lower() not in PAGE_TYPES or ext in PAGE_EXTENSIONS:
            return False
        if category_for(self.filename) == OTHER and ext not in (".bin", ".torrent"):
            return False
        start = result.stream.peek(512) if result.stream is not None else b""
        # (a server can call any file text/html: what's in it decides, where that can be seen)
        return not start or start.lstrip(b"\xef\xbb\xbf \t\r\n")[:1] == b"<"

    def _chunk(self) -> int:
        """The piece size for downloading in order: small enough to stay in order, at most 1,000 pieces."""
        return max(self.settings.min_segment_kb * 1024, 4 * 1024 ** 2, (self.size or 0) // 1000)

    def _in_order(self) -> None:
        """Cut what's left of each piece into small ones taken in order (resuming with sequential set). What's
        already downloaded stays counted (call with the lock held)."""
        chunk, out = self._chunk(), []
        for s in self.segments:
            if s.done or s.end is None or s.end - s.pos + 1 <= chunk * 3 // 2:
                out.append(s)
                continue
            first_end = s.pos + chunk - 1
            out.append(Segment(s.start, first_end, s.pos))
            out += [Segment(a, min(a + chunk - 1, s.end)) for a in range(first_end + 1, s.end + 1, chunk)]
        self.segments = sorted(out, key=lambda s: s.start)

    # ---- preview

    def can_preview(self) -> bool:
        """A video or music file that's still downloading, with its start already here."""
        if self.category not in PREVIEWABLE or self.status == Status.COMPLETED:
            return False
        if self.stream:  # (its pieces are joined in order, as they come)
            return self.stream.get("joined", 0) >= 2 * 1024 ** 2 and os.path.exists(self.part_path)
        if not self.segments:
            return False
        first = self.segments[0]
        enough = min(2 * 1024 ** 2, max(64 * 1024, (self.size or 0) // 50))
        return first.start == 0 and first.pos >= enough and os.path.exists(self.part_path)

    def make_preview(self) -> str:
        """The partial file under its own name, for a player to open while it downloads: a hidden link to the
        same file (so the player sees what arrives as it does). OSError on drives without links (FAT32)."""
        link = os.path.join(self.folder, f".preview {self.filename}")
        if not os.path.exists(link):
            os.link(self.part_path, link)
            hide_file(link)
        self.preview_link = link
        self.manager.previews.add(link)  # (removed once the player lets go of it)
        return link

    def _adopt_server_name(self, server_name: str) -> None:
        if self.name_locked or not server_name or server_name == self.filename:
            return
        server_name = sanitize_filename(server_name)
        new_category = category_for(server_name)
        if self.folder_auto and new_category != self.category:
            self.folder = self.manager.default_folder(new_category)
        self.category = new_category
        new_name = self.manager.unique_name(self.folder, server_name, exclude=self)
        if new_name != self.filename:
            self.log(f"Server named the file {new_name}")
            self.filename = new_name

    def _plan_segments(self) -> list[Segment]:
        if self.size is None:
            return [Segment(0, None)]
        if self.size == 0:
            return []
        if not self.resumable:
            return [Segment(0, self.size - 1)]
        if self.sequential:  # small pieces, which the connections take in order: the start comes first
            chunk = self._chunk()
            return [Segment(a, min(a + chunk, self.size) - 1) for a in range(0, self.size, chunk)]
        min_seg = self.settings.min_segment_kb * 1024
        n = max(1, min(self.connection_limit(), self.size // min_seg))
        step = self.size // n
        segments, start = [], 0
        for i in range(n):
            end = self.size - 1 if i == n - 1 else start + step - 1
            segments.append(Segment(start, end))
            start = end + 1
        return segments

    def _open_file(self, create: bool) -> None:
        try:
            os.makedirs(self.folder, exist_ok=True)
            if create:
                f = open(self.part_path, "w+b")
                if self.size:
                    if make_sparse(f) or not self.resumable:
                        set_file_size(f, self.size)
                    else:  # a FAT drive would fill the gaps with zeros as the connections write: better now
                        f.truncate(self.size)
            else:
                f = open(self.part_path, "r+b")
        except OSError as e:
            raise FatalDownloadError(f"Cannot open {self.part_path}: {e.strerror or e}") from e
        with self.lock:
            self._file = f

    def _close_file(self) -> None:
        with self.lock:
            f, self._file = self._file, None
        if f is not None:
            try:
                f.close()
            except OSError:
                pass

    def _check_disk_space(self) -> None:
        if not self.size:
            return
        need = self.size - self.downloaded
        try:
            free = shutil.disk_usage(existing_ancestor(self.folder)).free
        except OSError:
            return
        if need > free:
            raise FatalDownloadError(f"Not enough disk space: need {human_size(need)}, {human_size(free)} free")

    def _open_segment_stream(self, start: int, end: int | None) -> http.Stream:
        url = main = self.final_url or self.url
        if not self.resumable:
            if start > 0:
                raise NeedsRestart("The connection was lost. The site can't resume, so it starts over",
                                   problem="cut")
            return http.open_stream(url, self._headers, self._transport, creds=self._creds)
        sources = [main] + [m for m in self.mirrors if m not in self._bad_mirrors and m != main]
        with self.lock:  # each new connection takes the next address in turn
            url = sources[self._next_source % len(sources)]
            self._next_source += 1
        try:
            stream = http.open_stream(url, self._headers, self._transport, start=start, end=end, creds=self._creds)
            cr = stream.content_range()
            if stream.status != 206 or cr is None or cr[0] != start or (url != main and cr[2] != self.size):
                stream.close()
                raise DownloadError("The server ignored the byte range request" if url == main else
                                    "it has a different file there (not the same size)")
            return stream
        except DownloadError as e:
            if url == main or e.problem == "route":
                raise
            # A mirror that fails, or serves another file, is left out: the others carry on without it.
            self._bad_mirrors.add(url)
            self.log(f"Mirror {urllib.parse.urlsplit(url).hostname or url} left out: {e}")
            return self._open_segment_stream(start, end)

    def _run_workers(self, first_stream: http.Stream | None) -> None:
        self._halt.clear()
        self._error = None
        self._conn_cap = MOST
        index, chosen, opened, received = 0, 0, time.monotonic(), self.received
        try:
            while True:
                if self._stop.is_set():
                    raise StopRequested
                if self._error is not None:
                    raise self._error
                flow = self.manager.flow()
                with self.lock:
                    self._workers = [w for w in self._workers if w.is_alive()]
                    pending = [s for s in self.segments if not s.done]
                    if not pending and not self._workers:
                        return
                    self._tune(flow, time.monotonic())
                    if not self.automatic and chosen != self.connection_limit():
                        chosen, self._conn_cap = self.connection_limit(), MOST  # (the user changed it: try that)
                    limit = min(self._conn_cap, self.connection_limit())
                    self._retire(limit)
                    # One connection first, and the rest once it receives something (twice as many each time,
                    # when the number's automatic): a server that allows only so many then refuses the ones too
                    # many, not the only one that works. Two seconds of silence, and it's tried anyway.
                    if time.monotonic() - opened < 2.0:
                        if self.received == received:
                            limit = 1
                        elif self.automatic and self._tuner is not None:
                            flowing = sum(1 for w in self._workers if w.received > 0)
                            limit = min(limit, max(1, 2 * flowing, self._tuner.host.best))
                    while len(self._workers) < limit:
                        seg = next((s for s in pending if s.worker is None), None)
                        if seg is None and self.resumable:
                            seg = self._split_largest()
                            if seg is not None:
                                pending.append(seg)
                        if seg is None:
                            break
                        stream = None
                        if first_stream is not None and seg.pos == 0:
                            stream, first_stream = first_stream, None
                        index, opened = index + 1, time.monotonic()
                        worker = SegmentWorker(self, seg, index, stream)
                        seg.worker = worker
                        self._workers.append(worker)
                        worker.start()
                    if first_stream is not None and all(s.pos > 0 for s in pending):
                        first_stream.close()  # nobody can use a stream from byte 0 any more
                        first_stream = None
                    self._kick_stalled()
                self._wake.wait(0.25)
                self._wake.clear()
        finally:
            if first_stream is not None:
                first_stream.close()
            if self._tuner is not None:
                self._tuner.stop()
            self._halt_workers()

    def _retire(self, limit: int) -> None:
        """Close the connections over the limit (call with lock held). What they hadn't got yet is left for the
        others. Not where that would mean starting over."""
        working = [w for w in self._workers if not w.cancelled]
        if len(working) <= limit or not self.resumable:
            return
        working.sort(key=lambda w: (w.last_data is not None, -w.index))  # silent ones, then the newest
        for w in working[:len(working) - limit]:
            w.abort()

    QUICK_STALL = 3.0  # seconds a connection may stay silent while the others are receiving

    def stall_limit(self) -> float:
        return max(4.0, min(self.settings.timeout, 10.0))

    def _kick_stalled(self) -> None:
        """Connections that receive nothing for a while are dropped and reopened (call with lock held).

        A stuck connection would otherwise hold its byte range until the socket timeout. Only for
        resumable downloads: elsewhere a reconnect means starting over, so the timeout decides.
        """
        if not self.resumable:
            return
        now = time.monotonic()
        limit = self.stall_limit()
        for w in self._workers:
            since = w.read_since
            if since is None or now - since <= min(limit, self.QUICK_STALL):
                continue
            # While the other connections are receiving, the server and the network are fine: a silent
            # one is stuck on its own, and is replaced sooner.
            flowing = any(o is not w and o.last_data is not None and now - o.last_data < 1.0 for o in self._workers)
            if now - since > limit or flowing:
                self.log(f"Connection {w.index} received nothing for {int(now - since)}s; reconnecting")
                w.kick()

    def _split_largest(self) -> Segment | None:
        """Give half of the biggest unfinished range to a new connection (call with lock held)."""
        min_seg = self.settings.min_segment_kb * 1024
        best = None
        for s in self.segments:
            if s.worker is None or s.end is None or s.done:
                continue
            if best is None or s.remaining > best.remaining:
                best = s
        if best is None or best.remaining < 2 * min_seg:
            return None
        mid = best.pos + best.remaining // 2
        new = Segment(mid, best.end)
        best.end = mid - 1
        self.segments.insert(self.segments.index(best) + 1, new)
        return new

    def _halt_workers(self) -> None:
        self._halt.set()
        with self.lock:
            workers = list(self._workers)
        for w in workers:
            w.abort()
        deadline = time.monotonic() + 5.0
        for w in workers:
            w.join(max(0.05, deadline - time.monotonic()))
        with self.lock:
            self._workers = []
            for s in self.segments:
                s.worker = None

    def _write(self, worker: SegmentWorker, data: bytes) -> bool:
        with self.lock:
            if worker.cancelled or self._file is None:
                raise _Cancelled
            seg = worker.segment
            if seg.end is not None:
                allowed = seg.end - seg.pos + 1
                if allowed <= 0:
                    return True
                if len(data) > allowed:
                    data = data[:allowed]
            try:
                self._file.seek(seg.pos)
                self._file.write(data)
            except OSError as e:
                raise FatalDownloadError(f"Could not write to disk: {e.strerror or e}") from e
            seg.pos += len(data)
            self.downloaded += len(data)
            self.received += len(data)
            if not worker.received:
                self._wake.set()  # (the other connections can open now: see _run_workers)
            worker.received += len(data)
            self._since_space_check += len(data)
            if self._since_space_check >= SPACE_CHECK_EVERY:
                self._since_space_check = 0
                self._check_space_left()
            return seg.end is not None and seg.pos > seg.end

    def _check_space_left(self) -> None:
        """Stop before the disk fills up. The first check only counts files whose size is known, and
        partial files are sparse, so a file of unknown size or several downloads at once could
        otherwise use the last of the space."""
        try:
            free = shutil.disk_usage(existing_ancestor(self.folder)).free
        except OSError:
            return
        if free < DISK_RESERVE:
            raise FatalDownloadError(f"Stopped with only {human_size(free)} left on the disk. Free some space, "
                                     "then resume.")

    def _others(self, worker: SegmentWorker) -> list[SegmentWorker]:
        return [w for w in self._workers if w is not worker and w.is_alive() and not w.cancelled]

    def is_one_too_many(self, worker: SegmentWorker) -> bool:
        """The server turned this connection away while it serves others: more than it allows, when that's
        automatic. (Not if that many were fine before: then it may only not have noticed yet that the last
        one closed, and it's worth asking again.)"""
        with self.lock:
            others = self._others(worker)
            if not self.automatic or self._tuner is None or not any(w.received > 0 for w in others):
                return False
            known = self._tuner.host.limit
            return known == MOST or len(others) + 1 > known

    def _worker_failed(self, worker: SegmentWorker, err: DownloadError) -> None:
        with self.lock:
            others = self._others(worker)
            network_problem = err.retryable or err.status is not None  # not a disk error
            if err.problem == "route":
                network_problem = False  # the way out has gone, for all of them: it's nothing to do with the site
            if (
                network_problem
                and not isinstance(err, NeedsRestart)
                and others
                and any(w.received > 0 for w in others)
            ):
                # Typical of servers that cap connections per client (503, 429, even 403):
                # the other connections are fine, so keep going with fewer.
                worker.cancelled = True  # (it's on its way out, and no longer counts)
                cap = max(1, len(others))
                if self.automatic and self._tuner is not None:
                    cap = sum(1 for w in others if w.received > 0)  # (the rest may be about to be refused too)
                    if cap < self._tuner.n or self._tuner.trial:
                        self.log(f"Connection {worker.index} failed ({err}); continuing with {cap} connection(s)")
                        self._tuner.refused(cap, time.monotonic())
                        self._tuner.news.clear()
                elif cap < self._conn_cap:
                    self._conn_cap = cap
                    self.log(f"Connection {worker.index} failed ({err}); continuing with {cap} connection(s)")
                return
            if self._error is None:
                self._error = err
        self._wake.set()

    # ------------------------------------------------------------------ finishing

    def _finalize(self) -> None:
        self._close_file()
        with self.lock:
            if self.size is None:
                self.size = self.downloaded
            if self.segments:
                self.downloaded = sum(s.pos - s.start for s in self.segments)
        if not os.path.exists(self.part_path):  # zero-byte file with no segments still needs a file
            self._open_file(create=True)
            self._close_file()
        part = self.part_path  # the name may change below; the data stays here until the rename
        self._add_missing_extension(part)
        target = self.path
        if os.path.exists(target) and self.settings.on_exists != "overwrite":
            self.filename = self.manager.unique_name(self.folder, self.filename, exclude=self)
            self.log(f"A file with that name already exists; saved as {self.filename}")
            target = self.path
        waited = 0
        while True:
            try:
                os.replace(part, target)
                break
            except PermissionError as e:
                # A player previewing it holds it open, and Windows won't rename an open file: wait for it to
                # close (pausing still works; the file is kept, complete, for later). An antivirus program may, too,
                # for a moment.
                if waited >= (600 if self.preview_link else 5):
                    self._fail(f"Could not save the finished file: {e.strerror or e}")
                    return
                if not waited and self.preview_link:
                    self.log("Finished: waiting for the preview to be closed, to save the file under its name")
                if self._stop.wait(1.0):
                    raise StopRequested from None
                waited += 1
            except OSError as e:
                self._fail(f"Could not save the finished file: {e.strerror or e}")
                return
        self.file_complete = True
        if self.stream:
            streams.finish(self)
        # Like a browser: tag the file as downloaded from the internet (SmartScreen and Office's
        # Protected View use the tag) and let the antivirus scan it.
        self.status = Status.VERIFYING
        self.log("Checking the file with Windows security")
        try:
            mark_downloaded(target, self.final_url or self.url, self.referer, self.settings.mark_source)
        except Blocked as e:
            self.file_complete = False
            self._fail(str(e))
            return
        if self.settings.preserve_timestamp and self.last_modified:  # (last: the mark changes a file's date)
            try:
                ts = email.utils.parsedate_to_datetime(self.last_modified).timestamp()
                os.utime(target, (ts, ts))
            except (TypeError, ValueError, OSError, OverflowError):
                pass
        self._verify_and_complete()

    def _add_missing_extension(self, part: str) -> None:
        """A file named 'aiij69viodlj' or 'get.php' is useless in Explorer: name it by what it is."""
        if not needs_extension(self.filename):
            return
        ext = sniff_extension(part) or extension_for_type(self.content_type)
        if not ext:
            return
        new_name = self.manager.unique_name(self.folder, sanitize_filename(with_extension(self.filename, ext)),
                                            exclude=self)
        self.log(f"The server didn't give the file type; the data is a {ext} file, so it is saved as {new_name}")
        self.filename = new_name
        self.category = category_for(new_name)

    def _find_checksum(self) -> None:
        """Use the one its site publishes beside it, if there is one."""
        if self.checksum_value.strip() or not self.settings.find_checksums or self.stream or self._transport is None or \
                (self.size or 0) < sums.SMALLEST:
            return
        opts = dataclasses.replace(self._transport, timeout=min(8.0, self._transport.timeout))
        value, where = self.manager.sums.find(self.url, {self.filename}, self._headers, opts, self._creds)
        if value:
            self.checksum_type, self.checksum_value, self.checksum_from = "sha256", value, where
            self.log(f"The site publishes its SHA-256: {where}")

    def _verify_and_complete(self) -> None:
        self._find_checksum()
        if self.checksum_type and self.checksum_value.strip():
            self.status = Status.VERIFYING
            self.log(f"Verifying {self.checksum_type.upper()} checksum")
            actual = compute_checksum(self.path, self.checksum_type, self._stop)
            expected = self.checksum_value.strip().lower()
            self.checksum_actual = actual
            self.checksum_ok = actual == expected
            if not self.checksum_ok:
                whose = "the one the site publishes" if self.checksum_from else "the one expected"
                self._fail(f"Checksum mismatch: {whose} is {expected[:12]}..., the file's is {actual[:12]}...")
                return
            self.log("Checksum verified")
        self.status = Status.COMPLETED
        self.completed_at = time.time()
        self.error = self.problem = ""
        self.log(f"Download complete: {self.path}")

    def _fail(self, message: str, problem: str = "") -> None:
        self.status = Status.FAILED
        self.error, self.problem = message, problem
        self.log(f"Failed: {message}")

    # ------------------------------------------------------------------ persistence

    def to_dict(self) -> dict:
        with self.lock:
            if self._file is not None:
                try:
                    self._file.flush()  # saved positions must never be ahead of the data
                except OSError:
                    pass
            data = {k: getattr(self, k) for k in self.PERSISTED}
            secret = {k: getattr(self, k) for k in self.SECRET}
            secret["log"] = [list(x) for x in list(self.log_lines)[-150:]]  # log lines mention addresses
            if self.manager is not None and self.settings.encrypt_names and not portable():
                secret["names"] = {k: data.pop(k) for k in self.NAMES}
            data["secrets"] = protect_secret(json.dumps(secret))
            data["status"] = self.status.value
            data["segments"] = [s.to_list() for s in self.segments]
        return data

    def sane(self) -> None:
        """What was read makes sense."""
        for name in ("sound", "subtitles", "note"):
            if not isinstance(getattr(self, name), str):
                setattr(self, name, "")
        self.note = self.note[:10_000]
        self.tags = [t[:30] for t in self.tags if isinstance(t, str) and t.strip() and "," not in t][:12] \
            if isinstance(self.tags, list) else []
        self.priority = self.priority if self.priority in (-1, 0, 1) and not isinstance(self.priority, bool) else 0

    @classmethod
    def from_dict(cls, data: dict) -> "DownloadTask":
        raw = unprotect_secret(data["secrets"]) if data.get("secrets") else ""
        try:
            secrets = json.loads(raw) if raw else None
        except ValueError:
            secrets = None
        names = secrets.get("names") if isinstance(secrets, dict) else None
        if isinstance(names, dict):
            data = {**data, **{k: v for k, v in names.items() if k in cls.NAMES}}
        elif data.get("secrets") and "filename" not in data:  # another Windows account's: there's nothing to show
            raise ValueError("its name is encrypted for another Windows account")
        # Lists saved by Downstream 1.2 and older keep the addresses in the clear.
        task = cls(str(data.get("url") or ""), data["folder"], data["filename"], id=data.get("id"))
        task.referer = str(data.get("referer") or "")
        task.final_url = str(data.get("final_url") or "")
        task.error = str(data.get("error") or "")
        for key in cls.PERSISTED:
            if key in data and key != "id":
                setattr(task, key, data[key])
        if data.get("secrets"):
            if isinstance(secrets, dict):
                for key in ("url", "referer", "final_url", "cookies", "error", "picture_url"):
                    if isinstance(secrets.get(key), str):
                        setattr(task, key, secrets[key])
                if isinstance(secrets.get("headers"), dict):
                    task.headers = {str(k): str(v) for k, v in secrets["headers"].items()}
                if isinstance(secrets.get("browser_cookies"), list):
                    task.browser_cookies = [c for c in secrets["browser_cookies"] if isinstance(c, dict)]
                if isinstance(secrets.get("mirrors"), list):
                    task.mirrors = [m for m in secrets["mirrors"] if isinstance(m, str)]
                if isinstance(secrets.get("log"), list):
                    task.log_lines.extend(tuple(x) for x in secrets["log"] if isinstance(x, list) and len(x) == 2)
            else:
                task.log("The saved address, cookies and headers couldn't be decrypted (saved by another "
                         "Windows user or PC?)")
        try:
            status = Status(data.get("status", "paused"))
        except ValueError:
            status = Status.PAUSED
        if status in ACTIVE_STATUSES:
            status = Status.QUEUED  # app was closed (or crashed) mid-download
        if not task.url and status != Status.COMPLETED:
            status = Status.FAILED
            task.error = "The saved address couldn't be read here. Use Refresh address to give it again."
        task.status = status
        task.segments = [Segment(int(a), None if b is None else int(b), int(p)) for a, b, p in data.get("segments", [])]
        task.downloaded = sum(s.pos - s.start for s in task.segments)
        task.stream = streams.restored(task.stream)
        task.sane()
        if not isinstance(task.start_at, (int, float)) or isinstance(task.start_at, bool) or not 0 <= task.start_at < 1e11:
            task.start_at = 0.0
        if not isinstance(task.quality, int):
            task.quality = 0
        if task.stream:
            task.downloaded = task.stream["bytes"]
            task.stream_done = set(range(task.stream["done"]))  # (roughly, until it goes on)
        if status == Status.COMPLETED and task.size is not None:
            task.downloaded = task.size
        if not task.log_lines:
            task.log_lines.extend(tuple(x) for x in data.get("log", []))  # older lists kept it in the clear
        task.limiter.set_rate(task.speed_limit)
        if task.when_done not in WHEN_DONE or not isinstance(task.when_done_target, str):
            task.when_done, task.when_done_target = "none", ""
        if not isinstance(task.queue, str):
            task.queue = ""
        if not isinstance(task.problem, str):
            task.problem = ""
        return task

    def move_when_done(self) -> bool:
        """Move the finished file to the folder chosen for it (never over another file). False, with a line
        in the log, if it can't be."""
        target = os.path.expandvars(os.path.expanduser(self.when_done_target.strip()))
        if not target:
            return False
        try:
            os.makedirs(target, exist_ok=True)
            name = self.manager.unique_name(target, self.filename, exclude=self)
            dest = os.path.join(target, name)
            if os.path.normcase(os.path.abspath(dest)) != os.path.normcase(os.path.abspath(self.path)):
                shutil.move(self.path, dest)  # a rename on the same drive; otherwise a copy, marks and all
        except OSError as e:
            self.log(f"Could not move it to {target}: {e.strerror or e}")
            return False
        with self.lock:
            self.folder, self.filename, self.folder_auto = target, name, False
        self.log(f"Moved to {dest}")
        return True

    def wants_extract(self) -> bool:
        """An archive set to be extracted: by its own choice, or by the setting (unless it's to be opened)."""
        if extract.archive_kind(self.filename) is None:
            return False
        return self.when_done == "extract" or (self.settings.auto_extract and self.when_done not in ("open", "run"))

    def test_archive(self) -> bool:
        """Read a finished archive through. False, with a line in the log, if it's damaged."""
        self.log("Testing the archive")
        problem = extract.test(self.path, self._stop)
        self.archive_ok = not problem
        self.log(f"The archive is damaged: {problem}" if problem else "The archive is whole")
        return self.archive_ok

    def extract_when_done(self) -> bool:
        """Extract the finished archive into a folder beside it. False, with a line in the log, if it can't be."""
        self.log("Extracting…")
        try:
            dest, count, skipped = extract.extract(self.path, delete=self.settings.extract_delete)
        except extract.ExtractError as e:
            self.log(f"Not extracted: {e}")
            return False
        line = f"Extracted {count} file{'s' if count != 1 else ''} to {dest}"
        if skipped:
            line += f" (left out {skipped} that would have gone outside that folder, or weren't plain files)"
        self.log(line)
        self.extracted_to = dest
        if not os.path.exists(self.path):  # the archive was deleted: the download is the folder now
            with self.lock:
                self.filename = os.path.basename(dest)
        return True


def compute_checksum(path: str, kind: str, stop: threading.Event | None = None) -> str:
    try:
        return compute_hashes(path, [kind], stop=stop)[kind]
    except Cancelled:
        raise StopRequested from None
