"""Downloading a stream given as a playlist (see hls.py): its pieces, several at once, and then one file of them.

Each piece is a file in a hidden folder beside the download, and joins the partial file as soon as the ones before it
have (so it takes hardly more room than the stream itself). Only where the sound is a playlist of its own do they wait for
the end. Either way a download that's paused, or interrupted, goes on where it was. The pieces' addresses often last only a
while: each start, and each new try, reads the playlist again.
"""

from __future__ import annotations

import dataclasses
import os
import re
import shutil
import threading
import time
import traceback
import urllib.parse
from dataclasses import dataclass
from typing import TYPE_CHECKING

from ..quarantine import Blocked, mark_downloaded
from ..util import human_duration, human_size, sanitize_filename, split_ext
from ..winapi import hide_file
from . import dash, hls, http, mp4, route, subtitles
from .errors import DownloadError, FatalDownloadError, StopRequested

if TYPE_CHECKING:
    from .task import DownloadTask

AT_ONCE = 6  # pieces fetched at once, when that's automatic
MOST = 12
TRIES = 3  # for a piece, before the whole download tries again
ROOM = 64 * 1024 ** 2  # left free after joining
LARGE = 64 * 1024 ** 2  # a piece this large isn't read into memory
PLAYLIST_ITSELF = -1  # as its quality: the playlist is the file that's wanted

# Names that say nothing about what it is: its folder's does better.
_PLAIN = re.compile(r"(?:index|master|playlist|chunklist|manifest|prog_?index|stream|video|audio|main|media|hls|live|"
                    r"\d+p?|[a-z]{1,2})(?:[-_.]?(?:[a-z]{0,2}\d{1,6}[a-z]?|hls|hd|sd|fhd|high|low|[av]))*", re.I)


def name_for(url: str, name: str) -> str:
    """A name without an ending, for a stream whose own is often just index.m3u8."""
    stem, ext = split_ext(name)
    if ext.lower() not in hls.LISTS:
        return stem or "stream"
    if not _PLAIN.fullmatch(stem):
        return stem
    parts = [urllib.parse.unquote(p) for p in urllib.parse.urlsplit(url).path.split("/")[:-1] if p]
    for part in reversed(parts):
        part = split_ext(part)[0] if part.lower().endswith((".m3u8", ".mpd", ".smil", ".mp4", ".mov", ".mkv", ".ism")) else part
        if len(part) > 2 and not _PLAIN.fullmatch(part):
            return sanitize_filename(part)
    return sanitize_filename(urllib.parse.urlsplit(url).hostname or "stream")


def restored(stream) -> dict | None:
    """A download's stream, as it was saved (None if that makes no sense)."""
    try:
        total, done, size, joined = (int(stream[k]) for k in ("total", "done", "bytes", "joined"))
        if not 0 <= done <= total <= 2 * hls.MAX_PIECES + 2 or not total or min(size, joined) < 0:
            return None
        return {"what": str(stream["what"]), "quality": str(stream["quality"])[:60], "total": total, "done": done,
                "bytes": size, "joined": joined, "seconds": float(stream["seconds"])}
    except (TypeError, KeyError, ValueError):
        return None


def read_text(stream: http.Stream) -> str:
    data = b""
    while True:
        piece = stream.read(256 * 1024)
        if not piece:
            break
        data += piece
        if len(data) > hls.MAX_PLAYLIST:
            raise hls.StreamError("The stream's playlist is too long")
    return data.decode("utf-8", "replace")


def patiently(do, *args, seconds: float = 4.0):
    """Antivirus programs hold a file open for a moment after it's written, when it can't be opened or renamed."""
    until = time.monotonic() + seconds
    while True:
        try:
            return do(*args)
        except PermissionError:
            if time.monotonic() > until:
                raise
            time.sleep(0.05)


def clear(folder: str) -> None:
    for _ in range(40):
        shutil.rmtree(folder, ignore_errors=True)
        if not os.path.exists(folder):
            return
        time.sleep(0.05)


@dataclass
class Look:
    """What a playlist offers."""

    variants: list[hls.Variant]  # (none: it's the pieces' own list)
    seconds: float = 0.0
    name: str = ""  # what it would be called


def _probable_ending(m: hls.Media) -> str:
    """Before any of it is there. (What the pieces are decides, once they are.)"""
    ext = split_ext(urllib.parse.urlsplit(m.pieces[0].url).path)[1].lower()
    return ".mp4" if m.map is not None or ext in (".m4s", ".mp4", ".m4v") else ext if ext in (".aac", ".mp3", ".ac3") else ".ts"


def fetch_text(url: str, headers: dict, opts: http.TransportOptions, creds: http.Credentials | None) -> tuple[str, str]:
    """(a playlist's text, the address it came from)"""
    hls.allowed(url)
    stream = http.open_stream(url, headers, opts, creds=creds)
    try:
        hls.allowed(stream.url)
        return read_text(stream), stream.url
    finally:
        stream.close()


def is_dash(text: str) -> bool:
    return dash.looks_like_one(text[:4096].encode("utf-8", "replace"))


def is_one(content_type: str, start: bytes) -> bool:
    """What a server answered is a stream's playlist, of either kind."""
    return hls.looks_like_one(content_type, start) or dash.looks_like_one(start)


def is_local_for(url: str, other: str) -> bool:
    """other is on this PC or network, and url isn't."""
    here, there = (urllib.parse.urlsplit(u).hostname or "" for u in (url, other))
    return route.is_local_name(there) and not route.is_local_name(here)


def look(result: http.ProbeResult, headers: dict, opts: http.TransportOptions, creds: http.Credentials | None) -> Look:
    """What there is to choose from, for the Add window. (Takes the result's stream.)"""
    hls.allowed(result.url)
    opts = dataclasses.replace(opts, public_only=result.stream.public)
    text, plain = read_text(result.stream), result.url.lower().startswith("http:")
    result.close()
    found = []
    base = result.url
    if is_dash(text):
        found = dash.variants(text, base, plain)
        m = found[0].media
    else:
        if hls.is_master(text):
            found = hls.variants(text, base, plain)
            if opts.guard_local and is_local_for(base, found[0].url):
                raise route.LocalAddress(urllib.parse.urlsplit(found[0].url).hostname or "")
            text, base = fetch_text(found[0].url, headers, opts, creds)
        m = hls.media(text, base, plain)
    if not m.pieces:
        return Look(found, 0.0, name_for(result.url, result.filename) + ".mp4")
    return Look(found, m.seconds, name_for(result.url, result.filename) + _probable_ending(m))


@dataclass
class Item:
    track: int  # 0 the picture (or everything), 1 the sound where it's separate
    number: int  # -1 for what comes before the pieces
    piece: hls.Piece

    @property
    def name(self) -> str:
        return f"{self.track}-{self.number + 1:06d}"


class PieceWorker(threading.Thread):
    """Fetches pieces, one after the other. (As task.SegmentWorker, for the parts of the engine that look at those.)"""

    def __init__(self, job: "StreamJob", index: int):
        super().__init__(daemon=True, name=f"ds-{job.task.id[:6]}-p{index}")
        self.job, self.index = job, index
        self.stream: http.Stream | None = None
        self.cancelled = False
        self.received = 0
        self.read_since: float | None = None
        self.last_data: float | None = None

    def abort(self) -> None:
        self.cancelled = True
        self.kick()

    def kick(self) -> None:
        self.read_since = None
        stream = self.stream
        if stream is not None:
            stream.abort()

    def run(self) -> None:
        job = self.job
        try:
            while not self.cancelled:
                item = job.take()
                if item is None:
                    return
                if not self._get(item):
                    return
        except Exception as e:  # a bug must not leave the download hanging
            job.task.log(traceback.format_exc())
            job.fail(FatalDownloadError(f"Internal error: {e!r}"))
        finally:
            job.task._wake.set()

    def _get(self, item: Item) -> bool:
        job, task = self.job, self.job.task
        for attempt in range(1, TRIES + 1):
            got = 0
            try:
                for n in self._fetch(item):
                    got += n
                job.done(item)
                return True
            except DownloadError as e:
                task.take_back(got)
                if self.cancelled or job.stopped:
                    job.put_back(item)
                    return False
                if e.status in (401, 403, 404, 410):  # its address may have lapsed: the playlist has new ones
                    e = DownloadError(f"The site doesn't give out a piece of the stream ({e.status})", problem="denied")
                elif attempt < TRIES and e.retryable and e.problem != "route" and not \
                        (e.problem == "busy" and job.others(self)):
                    if job.halt.wait(min(8.0, task.settings.retry_delay * attempt)):
                        job.put_back(item)
                        return False
                    continue
                job.put_back(item)
                if e.problem not in ("denied", "route") and e.retryable and job.one_less(self, e):
                    return False  # the others carry on
                job.fail(e)
                return False
            finally:
                stream, self.stream = self.stream, None
                if stream is not None:
                    stream.close()
        return False

    def _fetch(self, item: Item):
        """Write a piece to its file, yielding how much came each time."""
        job, task, piece = self.job, self.job.task, item.piece
        glob = task.manager.global_limiter
        end = None if piece.length is None else piece.start + piece.length - 1
        self.stream = stream = http.open_stream(piece.url, task._headers, task._transport, piece.start, end,
                                                creds=task._creds)
        hls.allowed(stream.url)
        if piece.start is not None:
            cr = stream.content_range()
            if stream.status != 206 or cr is None or cr[0] != piece.start:
                raise DownloadError("The server ignored the byte range request")
        want = stream.content_length()
        got = 0
        path = os.path.join(job.folder, item.name)
        new = f"{path}.{job.token}.new"  # (its own: a connection that was given up on may still be there)

        def stopping() -> bool:
            return self.cancelled or job.stopped

        try:
            if stopping():
                raise DownloadError("Stopped")
            with open(new, "wb") as f:
                while True:
                    size = min(task.limiter.chunk_size(), glob.chunk_size())
                    task.limiter.consume(size, stopping)
                    glob.consume(size, stopping)
                    if stopping():
                        raise DownloadError("Stopped")
                    self.read_since = time.monotonic()
                    try:
                        data = stream.read(size)
                    finally:
                        self.read_since = None
                    if len(data) < size:
                        task.limiter.refund(size - len(data))
                        glob.refund(size - len(data))
                    if not data:
                        break
                    if not got and item.number >= 0 and len(data) >= 12 and not hls.kind_of(data):
                        raise FatalDownloadError("The stream's pieces aren't video or sound that can be joined")
                    self.last_data = time.monotonic()
                    f.write(data)
                    got += len(data)
                    self.received += len(data)
                    task.add_bytes(len(data))
                    yield len(data)
        except OSError as e:
            raise FatalDownloadError(f"Could not write to disk: {e.strerror or e}") from e
        if (want is not None and got < want) or (piece.length is not None and got != piece.length) or not got:
            raise DownloadError("Connection closed before the data was complete")
        if stopping():
            raise DownloadError("Stopped")
        try:
            patiently(os.replace, new, path)
        except OSError as e:
            raise FatalDownloadError(f"Could not write to disk: {e.strerror or e}") from e


class StreamJob:
    def __init__(self, task: "DownloadTask"):
        self.task = task
        self.folder = task.pieces_folder
        self.halt = threading.Event()
        self.token = os.urandom(4).hex()
        self.closed = False
        self.error: DownloadError | None = None
        self.kinds: dict[int, str] = {}
        self.cap = MOST
        self.joined, self.length = 0, 0  # how many of the pieces are in the partial file, and how long that makes it
        self._lock = threading.Lock()
        self._joining = threading.Lock()
        self._out = self._notes = None  # (open while pieces join it)
        self._todo: list[Item] = []

    @property
    def stopped(self) -> bool:
        return self.halt.is_set() or self.task._halt.is_set() or self.task._stop.is_set()

    # ---- what there is

    def plan(self, result: http.ProbeResult) -> None:
        """Read the playlist (and the ones it leads to)."""
        task = self.task
        hls.allowed(result.url)
        text = read_text(result.stream)
        result.close()
        label = ""
        sound = None
        base = result.url
        plain = task.url.lower().startswith("http:")  # (it was asked for over http: https may only have been tried first)
        self.texts: list[hls.Track] = []
        if is_dash(text):
            chosen = hls.choose(dash.variants(text, base, plain), task.quality)
            label, video = chosen.label, self._with_index(chosen.media)
            track = chosen.sound(task.sound)
            sound = self._with_index(track.media) if track is not None else None
            self.texts = chosen.texts
        else:
            if hls.is_master(text):
                chosen = hls.choose(hls.variants(text, base, plain), task.quality)
                label = chosen.label
                track = chosen.sound(task.sound)
                address = track.url if track is not None else chosen.audio
                if address and address != chosen.url:
                    sound = hls.media(*self._playlist(address), plain)
                self.texts = chosen.texts
                text, base = self._playlist(chosen.url)
            video = hls.media(text, base, plain)
        self._plain = plain
        self.media = [video] + ([sound] if sound else [])
        for m in self.media:
            for host in {urllib.parse.urlsplit(p.url).hostname or "" for p in m.pieces + ([m.map] if m.map else [])}:
                self._check_host(host)
        self.items = []
        for track, m in enumerate(self.media):
            if m.map is not None:
                self.items.append(Item(track, -1, m.map))
            self.items += [Item(track, i, p) for i, p in enumerate(m.pieces)]
        what = ":".join(f"{len(m.pieces)}/{round(m.seconds)}" for m in self.media) + f":{label}:{task.sound}"
        old = task.stream or {}
        there: dict[str, int] = {}
        try:
            if old.get("what") == what and os.path.isdir(self.folder):
                for e in os.scandir(self.folder):
                    if e.name.endswith(".new"):  # (cut short)
                        try:
                            os.remove(e.path)
                        except OSError:
                            pass
                    else:
                        there[e.name] = e.stat().st_size
                self._what_is_joined()
            else:
                if old:
                    task.log("Starting over: " + ("the stream isn't the same any more" if old.get("what") != what else
                                                  "its pieces are missing"))
                clear(self.folder)
            os.makedirs(self.folder, exist_ok=True)
        except OSError as e:
            raise FatalDownloadError(f"Cannot use {self.folder}: {e.strerror or e}") from e
        hide_file(self.folder)
        have = {i for i, item in enumerate(self.items) if i < self.joined or item.name in there}
        self._todo = [item for i, item in enumerate(self.items) if i not in have]
        size = self.length + sum(there[self.items[i].name] for i in have if i >= self.joined)
        with task.lock:
            task.downloaded = size
            task.stream = {"what": what, "quality": label, "total": len(self.items), "done": len(have), "bytes": size,
                           "joined": self.length, "seconds": round(video.seconds, 1)}
            task.stream_done = have
            task.size, task.resumable, task.segments = None, True, []
        self._index = {item.name: i for i, item in enumerate(self.items)}

    def _with_index(self, m: hls.Media) -> hls.Media:
        """(Where a file says itself where its pieces are, that's asked for.)"""
        if m.index is None:
            return m
        task, (url, start, end) = self.task, m.index
        self._check_host(urllib.parse.urlsplit(url).hostname or "")
        stream = http.open_stream(url, task._headers, task._transport, start, end, creds=task._creds)
        try:
            data = b""
            while len(data) < min(end - start + 1, hls.MAX_PLAYLIST):
                more = stream.read(256 * 1024)
                if not more:
                    break
                data += more
        finally:
            stream.close()
        m.pieces = dash.pieces_in_index(data, url, end + 1)
        return m

    def subtitles(self) -> None:
        """The subtitles that were asked for, each as an .srt file. (What can't be had is only noted: it's beside the point.)"""
        task = self.task
        wanted = [t for t in self.texts if task.subtitles == "all" or t.key in task.subtitles.split("\n")] if task.subtitles else []
        task._text_files = []
        names: set[str] = set()
        for track in wanted:
            if task._stop.is_set():
                raise StopRequested
            try:
                m = track.media or hls.media(*self._playlist(track.url), self._plain)
                texts = []
                for piece in m.pieces:
                    if task._stop.is_set():
                        raise StopRequested
                    self._check_host(urllib.parse.urlsplit(piece.url).hostname or "")
                    texts.append(fetch_text(piece.url, task._headers, task._transport, task._creds)[0])
                cues = subtitles.join(texts)
                if not cues:
                    raise hls.StreamError("they're in a form that can't be saved")
                name = sanitize_filename(track.language or track.name or "subtitles")
                if name.lower() in names:  # (two in one language: for the hard of hearing, say)
                    name = sanitize_filename(f"{name} {track.name or len(names) + 1}")
                if name.lower() in names:
                    name = f"{name} {len(names) + 1}"
                names.add(name.lower())
                path = os.path.join(self.folder, f"text-{name}.srt")
                with open(path, "w", encoding="utf-8-sig", newline="\r\n") as f:
                    f.write(subtitles.srt(cues))
                task._text_files.append((name, path))
            except (DownloadError, OSError) as e:
                task.log(f"The subtitles ({track.label}) couldn't be saved: {e}")

    def _check_host(self, host: str) -> None:
        """A playlist from the internet doesn't get to fetch from this PC or network."""
        task = self.task
        if task.settings.guard_local and is_local_for(task.url, f"//{host}"):
            raise route.LocalAddress(host)

    def _playlist(self, url: str) -> tuple[str, str]:
        task = self.task
        self._check_host(urllib.parse.urlsplit(url).hostname or "")
        return fetch_text(url, task._headers, task._transport, task._creds)

    # ---- fetching

    def take(self) -> Item | None:
        with self._lock:
            return self._todo.pop(0) if self._todo and not self.stopped and self.error is None else None

    def put_back(self, item: Item) -> None:
        with self._lock:
            self._todo.insert(0, item)

    def done(self, item: Item) -> None:
        task = self.task
        with task.lock:
            task.stream_done.add(self._index[item.name])
            task.stream["done"] = len(task.stream_done)
            task.stream["bytes"] = task.downloaded
        task.manager.mark_dirty()
        if len(self.media) == 1:
            self._join_more()

    def others(self, worker: PieceWorker) -> int:
        """How many of the others receive something."""
        return sum(1 for w in self.task._workers if w is not worker and w.is_alive() and not w.cancelled and w.received)

    def one_less(self, worker: PieceWorker, e: DownloadError) -> bool:
        """The site may not allow that many connections: go on with the ones it serves, if there are any."""
        with self._lock:
            n = self.others(worker)
            if not n:
                return False
            worker.cancelled = True
            if n < self.cap:
                self.cap = n
                self.task.log(f"Connection {worker.index} failed ({e}); continuing with {n} connection(s)")
            return True

    def fail(self, e: DownloadError) -> None:
        with self._lock:
            if self.error is None:
                self.error = e
        self.task._wake.set()

    def run(self) -> None:
        """Fetch what's missing. StopRequested, or DownloadError."""
        task = self.task
        task._halt.clear()
        workers: list[PieceWorker] = []
        index = chosen = 0
        try:
            if len(self.media) == 1:
                self._join_more()  # (what came before it was last stopped)
            while True:
                if task._stop.is_set():
                    raise StopRequested
                if self.error is not None:
                    raise self.error
                workers = [w for w in workers if w.is_alive()]
                with self._lock:
                    left = len(self._todo)
                if not left and not workers:
                    return
                if task.automatic:
                    limit = min(AT_ONCE, task.allowed_connections())
                else:
                    limit = task.connection_limit()
                    if limit != chosen:
                        chosen, self.cap = limit, MOST  # (the user changed it: try that)
                limit = min(limit, self.cap, route.TOR_MOST if task.settings.hide_with == "tor" else MOST)
                for w in workers[limit:]:  # (it was set lower)
                    w.abort()
                while len(workers) < limit and left > 0:
                    index += 1
                    worker = PieceWorker(self, index)
                    workers.append(worker)
                    worker.start()
                    left -= 1
                with task.lock:
                    task._workers = list(workers)
                now, stall = time.monotonic(), task.stall_limit()
                for w in workers:
                    if w.read_since is not None and now - w.read_since > stall:
                        task.log(f"Connection {w.index} received nothing for {int(now - w.read_since)}s; reconnecting")
                        w.kick()
                task._wake.wait(0.25)
                task._wake.clear()
        finally:
            self.halt.set()
            for w in workers:
                w.abort()
            deadline = time.monotonic() + 5.0
            for w in workers:
                w.join(max(0.05, deadline - time.monotonic()))
            with task.lock:
                task._workers = []

    # ---- joining

    def _path(self, track: int, number: int) -> str:
        return os.path.join(self.folder, Item(track, number, hls.Piece("")).name)

    def _read(self, track: int, number: int) -> bytes:
        with open(self._path(track, number), "rb") as f:
            return f.read()

    def _look_at(self, track: int, data: bytes) -> str:
        """Check a track by its start, and say what ending its file has."""
        kind = self.kinds[track] = hls.kind_of(data)
        if not kind:
            raise hls.StreamError("The stream's pieces aren't video or sound that can be joined")
        if hls.protected(data, kind):
            raise hls.StreamError(hls.PROTECTED)
        m = self.media[track]
        if kind == "mp4" and m.map is None and len(m.pieces) > 1 and data[4:8] == b"ftyp":
            raise hls.StreamError("The stream's pieces are films of their own, which can't be joined")
        return hls.ending(data, kind)

    # -- as they come (where everything is in one playlist)

    @property
    def _note(self) -> str:
        return os.path.join(self.folder, "joined")

    def _what_is_joined(self) -> None:
        """From the notes that are kept of it (a line for each piece), if the partial file is still that long."""
        self.joined = self.length = 0
        if len(self.media) != 1 or not os.path.exists(self._note):
            return
        n = length = 0
        with open(self._note, encoding="ascii", errors="replace") as f:
            for line in f:
                m = re.fullmatch(r"(\d{1,9}) (\d{1,18})\n", line)  # (the last may be cut short)
                if m and int(m[1]) in (n, n + 1):
                    n, length = int(m[1]), int(m[2])
        try:
            there = os.path.getsize(self.task.part_path)
        except OSError:
            there = 0
        if 0 < n <= len(self.items) and 0 < length <= there:
            self.joined, self.length = n, length
            return
        self.task.log("The partial file is missing: what was in it is downloaded again")
        patiently(os.remove, self._note)

    def _join_more(self) -> None:
        """Put the pieces that come next into the partial file."""
        if not self._joining.acquire(blocking=False):
            return  # (another thread is at it)
        try:
            while not self.closed and not self.task._stop.is_set() and self.joined < len(self.items):
                if not self._join_next():
                    break
        except DownloadError as e:
            self.fail(e)
        except OSError as e:
            self.fail(FatalDownloadError(f"Could not join it: {e.strerror or e}"))
        finally:
            self._joining.release()

    def _join_next(self) -> bool:
        task, item = self.task, self.items[self.joined]
        path = os.path.join(self.folder, item.name)
        if not os.path.exists(path):
            return False
        size = os.path.getsize(path)
        with patiently(open, path, "rb") as f:
            data = f.read(min(size, LARGE))  # (not just LARGE: that much is set aside each time)
        if not self.joined:
            task.take_ending(self._look_at(0, data))
        if self._out is None:
            self._out = patiently(open, task.part_path, "r+b" if self.joined else "w+b")
            self._notes = patiently(open, self._note, "ab")
        out = self._out
        if self.media[0].map is not None and size <= LARGE:
            try:
                data = mp4.start_of(data) if item.number < 0 else \
                    mp4.Join(self.joined * 1000).fragment(data, self.length, was_at=item.piece.start or 0) or data
            except mp4.Mp4Error:
                pass  # (as it is, then)
        out.seek(self.length)
        out.truncate()  # (a piece that was only half in, when the PC went off)
        out.write(data)
        if size > LARGE:
            with patiently(open, path, "rb") as f:
                f.seek(LARGE)
                shutil.copyfileobj(f, out, 1024 * 1024)
        out.flush()
        self.joined, self.length = self.joined + 1, out.tell()
        self._notes.write(f"\n{self.joined} {self.length}\n".encode())
        self._notes.flush()
        try:
            os.remove(path)
        except OSError:
            pass  # (it goes with the folder)
        with task.lock:
            task.stream["joined"] = self.length
            task.stream["bytes"] = task.downloaded
        return True

    def close(self) -> None:
        with self._joining:
            self.closed = True
            for f in (self._out, self._notes):
                if f is not None:
                    try:
                        f.close()
                    except OSError:
                        pass
            self._out = self._notes = None

    # -- at the end

    def join(self) -> None:
        """Make one file of it all, where that isn't done yet."""
        task = self.task
        if len(self.media) == 1:
            with self._joining:
                pass
            self._join_more()
            self._check()
            if self.error is not None:
                raise self.error
            if self.joined != len(self.items):
                raise DownloadError("A piece of the stream went missing")
        else:
            self._join_tracks()
        self.close()
        if self.kinds.get(0) == "mp4" or (self.media[0].map is not None and self.joined):
            self._make_ordinary()
        with task.lock:
            task.size = task.downloaded = os.path.getsize(task.part_path)
            task.stream["bytes"] = task.size
        task.log(f"Joined {len(self.items)} pieces, {human_duration(self.media[0].seconds) or 'some'} long")

    def _make_ordinary(self) -> None:
        """One index for all of it, as other MP4 files have: some players can't do much with one that's in fragments."""
        try:
            with patiently(open, self.task.part_path, "r+b") as f:
                mp4.complete(f)
        except mp4.Mp4Error as e:
            self.task.log(f"It stays a fragmented MP4, which some players can't play ({e})")
        except OSError as e:
            raise FatalDownloadError(f"Could not join it: {e.strerror or e}") from e

    def _join_tracks(self) -> None:
        task = self.task
        size = sum(os.path.getsize(os.path.join(self.folder, item.name)) for item in self.items)
        try:
            free = shutil.disk_usage(self.folder).free
        except OSError:
            free = size + ROOM
        if free < size + ROOM:
            raise FatalDownloadError(f"Not enough disk space to join it: need {human_size(size + ROOM)}, {human_size(free)} free")
        endings = [self._look_at(track, self._read(track, -1 if m.map is not None else 0)) for track, m in enumerate(self.media)]
        task.log("Joining the picture and the sound")
        task.take_ending(endings[0])
        try:
            with patiently(open, task.part_path, "wb") as out:
                try:
                    self._join_two(out)
                except mp4.Mp4Error as e:
                    task.log(f"The sound stays a file of its own ({e})")
                    out.seek(0)
                    out.truncate()
                    self._join_one(out, 0)
                    self._sound_apart(endings[1])
                self.length = out.tell()
        except OSError as e:
            raise FatalDownloadError(f"Could not join it: {e.strerror or e}") from e

    def _check(self) -> None:
        if self.task._stop.is_set():
            raise StopRequested

    def _join_one(self, out, track: int) -> None:
        m = self.media[track]
        for number in range(-1 if m.map is not None else 0, len(m.pieces)):
            self._check()
            with open(self._path(track, number), "rb") as f:
                shutil.copyfileobj(f, out, 1024 * 1024)

    def _join_two(self, out) -> None:
        video, sound = self.media
        if self.kinds.get(0) != "mp4" or self.kinds.get(1) != "mp4" or video.map is None or sound.map is None:
            raise mp4.Mp4Error("only fragmented MP4 can be put together")
        starts = [self._read(0, -1), self._read(1, -1)]
        out.write(mp4.join_starts(*starts))
        joined, next_ = mp4.Join(), [0, 0]
        waiting: list[tuple[float, bytes] | None] = [None, None]
        while True:
            self._check()
            for track, m in enumerate(self.media):
                if waiting[track] is None and next_[track] < len(m.pieces):
                    data = self._read(track, next_[track])
                    when = mp4.starts_at(data, starts[track])
                    if when < 0:  # (by its place, where it doesn't say)
                        when = sum(p.seconds for p in m.pieces[:next_[track]])
                    waiting[track] = (when, data)
                    next_[track] += 1
            ready = [t for t in (0, 1) if waiting[t] is not None]
            if not ready:
                return
            track = min(ready, key=lambda t: (waiting[t][0], t))
            piece = self.media[track].pieces[next_[track] - 1]
            out.write(joined.fragment(waiting[track][1], out.tell(), track + 1, piece.start or 0))
            waiting[track] = None

    def _sound_apart(self, ending: str) -> None:
        path = os.path.join(self.folder, "sound" + ending)
        with open(path, "w+b") as out:
            self._join_one(out, 1)
            if ending == ".m4a":
                try:
                    mp4.complete(out)
                except mp4.Mp4Error as e:
                    self.task.log(f"Its sound stays fragmented ({e})")
        self.task._sound_file = path


def finish(task: "DownloadTask") -> None:
    """The file is there: put its sound beside it, where that's a file of its own, and clear the pieces away."""
    stem = split_ext(task.filename)[0]
    texts, task._text_files = task._text_files, []
    for language, path in texts:
        name = task.manager.unique_name(task.folder, f"{stem}.{language}.srt")
        try:
            os.replace(path, os.path.join(task.folder, name))
            mark_downloaded(os.path.join(task.folder, name), task.final_url or task.url, task.referer, task.settings.mark_source)
            task.log(f"Its subtitles are in {name}")
        except Blocked as e:
            task.log(str(e))
        except OSError as e:
            task.log(f"Its subtitles couldn't be saved: {e.strerror or e}")
    sound, task._sound_file = task._sound_file, ""
    if sound and os.path.exists(sound):
        name = task.manager.unique_name(task.folder, f"{stem} (sound){split_ext(sound)[1]}")
        path = os.path.join(task.folder, name)
        try:
            os.replace(sound, path)
            mark_downloaded(path, task.final_url or task.url, task.referer, task.settings.mark_source)
            task.log(f"Its sound is in {name}")
        except Blocked as e:
            task.log(str(e))
        except OSError as e:
            task.log(f"Its sound couldn't be saved: {e.strerror or e}")
            return
    clear(task.pieces_folder)
