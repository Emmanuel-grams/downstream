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

from ..categories import category_for
from ..hashes import Cancelled, compute_hashes
from ..quarantine import Blocked, mark_downloaded
from ..util import (
    PART_SUFFIX,
    existing_ancestor,
    extension_for_type,
    human_size,
    needs_extension,
    sanitize_filename,
    sniff_extension,
    with_extension,
)
from ..winapi import hide_file, make_sparse, protect_secret, unprotect_secret
from . import extract, http
from .errors import DownloadError, FatalDownloadError, NeedsRestart, StopRequested
from .ratelimit import RateLimiter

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
                    if not e.retryable or isinstance(e, NeedsRestart):
                        t._worker_failed(self, e)
                        return
                    if self.kicked:  # we dropped it ourselves for stalling: reconnect straight away
                        self.kicked = False
                        continue
                    if self._progressed:
                        failures = 0
                        self._progressed = False
                    failures += 1
                    if failures > self.QUICK_RETRIES:
                        t._worker_failed(self, e)
                        return
                    delay = e.retry_after if e.retry_after is not None else min(30.0, t.settings.retry_delay * failures)
                    t.log(f"Connection {self.index}: {e}; reconnecting in {delay:.0f}s")
                    if t._halt.wait(min(delay, 120.0)) or self.cancelled:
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


PREVIEWABLE = ("Video", "Music")  # (only these: nothing to run, and no document to open, before it's marked)

# What a download does once it's finished. "move" and the rest happen as it finishes: the move here, in the
# engine (so the notification already shows where it went), the others in the window.
WHEN_DONE = {
    "none": "Nothing",
    "open": "Open the file",
    "folder": "Show it in its folder",
    "move": "Move it to a folder",
    "run": "Open it with a program",
    "extract": "Extract it (zip or tar)",
}


class DownloadTask:
    PERSISTED = (
        "id", "folder", "filename", "category", "auth_user", "auth_secret",
        "connections", "speed_limit", "checksum_type", "checksum_value", "checksum_actual", "checksum_ok",
        "size", "resumable", "etag", "last_modified", "content_type", "created",
        "completed_at", "name_locked", "folder_auto", "file_complete", "active_seconds",
        "when_done", "when_done_target", "queue", "sequential",
    )
    # Saved encrypted for this Windows user: addresses often carry one-time access codes, cookies
    # and headers carry sign-ins, and errors and the log can quote addresses.
    SECRET = ("url", "referer", "final_url", "cookies", "headers", "browser_cookies", "error", "mirrors")

    def __init__(self, url: str, folder: str, filename: str, *, id: str | None = None):
        self.id = id or uuid.uuid4().hex
        self.url = url
        self.folder = folder
        self.filename = filename
        self.category = category_for(filename)
        self.referer = ""
        self.headers: dict[str, str] = {}
        self.cookies = ""  # Cookie header text, as shown and edited in the dialogs
        # The same cookies as the browser gave them, with domain, path and https-only flags, so each
        # goes only where the browser would send it. Dropped if the user edits the text above.
        self.browser_cookies: list[dict] = []
        self.auth_user = ""
        self.auth_secret = ""  # password, DPAPI-protected
        self.connections = 0  # 0 = use the global setting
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
        self.queue = ""  # the queue it waits in: "" for the main one, else a queue's id (Settings.queues)
        # Downloaded from the start onwards (in small pieces, taken in order) so it can be previewed.
        self.sequential = False
        self.preview_link = ""  # (runtime) the link a player opened it through, while it downloaded
        # Other addresses for the same file (mirrors): new connections are spread over them and the main one.
        # Logins, cookies and custom headers still go only to the main address's site.
        self.mirrors: list[str] = []
        self._bad_mirrors: set[str] = set()  # (runtime) mirrors left out for this run
        self._next_source = 0

        self.status = Status.QUEUED
        self.error = ""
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
        self._samples: collections.deque = collections.deque()
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._halt = threading.Event()
        self._wake = threading.Event()
        self._stop_status = Status.PAUSED
        self._workers: list[SegmentWorker] = []
        self._file = None
        self._error: DownloadError | None = None
        self._conn_cap = 32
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
    def progress(self) -> float | None:
        if self.status == Status.COMPLETED:
            return 1.0
        if self.size:
            return min(1.0, self.downloaded / self.size)
        if self.size == 0:
            return 1.0 if self.file_complete else 0.0
        return None

    @property
    def eta(self) -> float | None:
        if self.size and self.speed > 0 and self.status == Status.DOWNLOADING:
            return max(0.0, (self.size - self.downloaded) / self.speed)
        return None

    @property
    def active_connections(self) -> int:
        return sum(1 for w in list(self._workers) if w.is_alive())

    @property
    def host(self) -> str:
        return urllib.parse.urlsplit(self.final_url or self.url).hostname or ""

    def connection_limit(self) -> int:
        n = self.connections or (self.settings.connections if self.manager else 8)
        return max(1, min(32, int(n)))

    def set_speed_limit(self, bps: int) -> None:
        self.speed_limit = max(0, int(bps))
        self.limiter.set_rate(self.speed_limit)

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
        h = {"User-Agent": self.settings.user_agent, "Accept": "*/*"}
        if self.referer:
            h["Referer"] = self.referer  # trimmed per request, as browsers do
        return h

    def credentials(self) -> http.Credentials:
        password = unprotect_secret(self.auth_secret) if self.auth_user else ""
        return http.Credentials.build(self.url, self.cookies, self.browser_cookies or None, self.auth_user, password,
                                      self.headers)

    # ------------------------------------------------------------------ control (called by the manager)

    def start(self) -> None:
        if self.is_running:
            return
        self._stop = threading.Event()
        self._halt = threading.Event()
        self._wake = threading.Event()
        self._stop_status = Status.PAUSED
        self.resume_after_stop = False
        self.force_start = False
        self._bad_mirrors = set()  # (each run gives every mirror another chance)
        self.error = ""
        self.retry_at = None
        self.speed = 0.0
        self._samples.clear()
        self.limiter.set_rate(self.speed_limit)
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
            self.error = ""
            self.active_seconds = 0.0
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
                        self._fail(str(e))
                        return
                    if self.downloaded > mark:  # made progress since last failure: fresh retry budget
                        attempt = 0
                        mark = self.downloaded
                    attempt += 1
                    if attempt > s.max_retries:
                        self._fail(f"{e} (gave up after {s.max_retries} retries)")
                        return
                    delay = e.retry_after if e.retry_after is not None else s.retry_delay * 2 ** (attempt - 1)
                    delay = min(300.0, delay)
                    self.error = str(e)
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
        self._transport = self.manager.transport_options()
        self.status = Status.CONNECTING
        self.manager.mark_dirty()
        have_progress = self.downloaded > 0 and bool(self.segments)
        self.log(f"Connecting to {self.host or self.url}")
        result = http.probe(self.url, self._headers, self._transport, keep_stream=True, creds=self._creds)
        try:
            if self._stop.is_set():
                raise StopRequested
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
            self.manager.mark_dirty()
            stream, result.stream = result.stream, None
            self._run_workers(stream)
        finally:
            result.close()
        self._close_file()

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
        if self.category not in PREVIEWABLE or self.status == Status.COMPLETED or not self.segments:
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
                    make_sparse(f)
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
                raise NeedsRestart("Connection lost and the server cannot resume; starting over")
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
            if url == main:
                raise
            # A mirror that fails, or serves another file, is left out: the others carry on without it.
            self._bad_mirrors.add(url)
            self.log(f"Mirror {urllib.parse.urlsplit(url).hostname or url} left out: {e}")
            return self._open_segment_stream(start, end)

    def _run_workers(self, first_stream: http.Stream | None) -> None:
        self._halt.clear()
        self._error = None
        self._conn_cap = self.connection_limit()
        index = 0
        try:
            while True:
                if self._stop.is_set():
                    raise StopRequested
                if self._error is not None:
                    raise self._error
                with self.lock:
                    self._workers = [w for w in self._workers if w.is_alive()]
                    pending = [s for s in self.segments if not s.done]
                    if not pending and not self._workers:
                        return
                    limit = min(self._conn_cap, self.connection_limit())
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
                        index += 1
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
            self._halt_workers()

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

    def _worker_failed(self, worker: SegmentWorker, err: DownloadError) -> None:
        with self.lock:
            others = [w for w in self._workers if w is not worker and w.is_alive() and not w.cancelled]
            network_problem = err.retryable or err.status is not None  # not a disk error
            if (
                network_problem
                and not isinstance(err, NeedsRestart)
                and others
                and any(w.received > 0 for w in others)
            ):
                # Typical of servers that cap connections per client (503, 429, even 403):
                # the other connections are fine, so keep going with fewer.
                cap = max(1, len(others))
                if cap < self._conn_cap:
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
                # close (pausing still works; the file is kept, complete, for later).
                if not self.preview_link or waited >= 600:
                    self._fail(f"Could not save the finished file: {e.strerror or e}")
                    return
                if not waited:
                    self.log("Finished: waiting for the preview to be closed, to save the file under its name")
                if self._stop.wait(1.0):
                    raise StopRequested from None
                waited += 1
            except OSError as e:
                self._fail(f"Could not save the finished file: {e.strerror or e}")
                return
        self.file_complete = True
        if self.settings.preserve_timestamp and self.last_modified:
            try:
                ts = email.utils.parsedate_to_datetime(self.last_modified).timestamp()
                os.utime(target, (ts, ts))
            except (TypeError, ValueError, OSError, OverflowError):
                pass
        # Like a browser: tag the file as downloaded from the internet (SmartScreen and Office's
        # Protected View use the tag) and let the antivirus scan it.
        self.status = Status.VERIFYING
        self.log("Checking the file with Windows security")
        try:
            mark_downloaded(target, self.final_url or self.url, self.referer)
        except Blocked as e:
            self.file_complete = False
            self._fail(str(e))
            return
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

    def _verify_and_complete(self) -> None:
        if self.checksum_type and self.checksum_value.strip():
            self.status = Status.VERIFYING
            self.log(f"Verifying {self.checksum_type.upper()} checksum")
            actual = compute_checksum(self.path, self.checksum_type, self._stop)
            expected = self.checksum_value.strip().lower()
            self.checksum_actual = actual
            self.checksum_ok = actual == expected
            if not self.checksum_ok:
                self._fail(f"Checksum mismatch: expected {expected[:12]}..., got {actual[:12]}...")
                return
            self.log("Checksum verified")
        self.status = Status.COMPLETED
        self.completed_at = time.time()
        self.error = ""
        self.log(f"Download complete: {self.path}")

    def _fail(self, message: str) -> None:
        self.status = Status.FAILED
        self.error = message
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
            data["secrets"] = protect_secret(json.dumps(secret))
            data["status"] = self.status.value
            data["segments"] = [s.to_list() for s in self.segments]
        return data

    @classmethod
    def from_dict(cls, data: dict) -> "DownloadTask":
        # Lists saved by Downstream 1.2 and older keep the addresses in the clear.
        task = cls(str(data.get("url") or ""), data["folder"], data["filename"], id=data.get("id"))
        task.referer = str(data.get("referer") or "")
        task.final_url = str(data.get("final_url") or "")
        task.error = str(data.get("error") or "")
        for key in cls.PERSISTED:
            if key in data and key != "id":
                setattr(task, key, data[key])
        if data.get("secrets"):
            raw = unprotect_secret(data["secrets"])
            try:
                secrets = json.loads(raw) if raw else None
            except ValueError:
                secrets = None
            if isinstance(secrets, dict):
                for key in ("url", "referer", "final_url", "cookies", "error"):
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
        if status == Status.COMPLETED and task.size is not None:
            task.downloaded = task.size
        if not task.log_lines:
            task.log_lines.extend(tuple(x) for x in data.get("log", []))  # older lists kept it in the clear
        task.limiter.set_rate(task.speed_limit)
        if task.when_done not in WHEN_DONE or not isinstance(task.when_done_target, str):
            task.when_done, task.when_done_target = "none", ""
        if not isinstance(task.queue, str):
            task.queue = ""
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
