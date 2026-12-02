"""The download queue: owns all tasks, starts them as slots free up, saves state, runs the scheduler."""

from __future__ import annotations

import datetime as _dt
import json
import logging
import os
import queue
import shutil
import threading
import time
import urllib.parse
import uuid
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from .. import winapi
from .. import categories
from ..categories import category_for
from ..config import Settings, atomic_write_json, site_of
from ..util import PART_SUFFIX, guess_filename, sanitize_filename, unique_name
from ..winapi import protect_secret, unprotect_secret
from .. import power
from . import extract, http, streams, sums
from ..history import History
from ..pictures import Pictures
from .http import TransportOptions
from .ratelimit import RateLimiter
from .task import ACTIVE_STATUSES, WHEN_DONE, DownloadTask, Status
from .tuner import Network
from .usage import Usage, next_period, period_start

log = logging.getLogger(__name__)

STATE_VERSION = 1


def schedule_due(hhmm: str, now: _dt.datetime, before: tuple[_dt.datetime, float] | None,
                 real: float | None = None) -> _dt.date | None:
    """The day a scheduled time ("HH:MM", on the computer's clock) falls due now, or None.

    It's due during its minute, as always; and also when the clock jumped over it since the last check,
    a moment ago: the hour skipped when summer time starts, or a new time zone ahead of the old one.
    (A time missed while the computer slept isn't caught up: the check before is too long ago.)
    """
    try:
        h, m = (int(v) for v in hhmm.split(":"))
        at = now.replace(hour=h, minute=m, second=0, microsecond=0)
    except (AttributeError, ValueError):
        return None
    if at <= now < at + _dt.timedelta(minutes=1):
        return at.date()
    if before is not None:
        then, then_real = before
        gap = (real if real is not None else time.monotonic()) - then_real
        if gap < 120 and then < at <= now:
            return at.date()
    return None


class _Previews:
    """Preview links still on disk. Each is removed once nothing has it open any more (Windows won't delete a
    file a player has open), giving the player a minute to open it first."""

    GRACE = 60.0
    EVERY = 10.0

    def __init__(self):
        self._links: dict[str, float] = {}
        self._lock = threading.Lock()
        self._last = 0.0

    def add(self, link: str) -> None:
        with self._lock:
            self._links.setdefault(link, time.monotonic())

    def __contains__(self, link: str) -> bool:
        with self._lock:
            return link in self._links

    def tidy(self, force: bool = False) -> None:
        now = time.monotonic()
        if not force and now - self._last < self.EVERY:
            return
        self._last = now
        with self._lock:
            due = [link for link, made in self._links.items() if force or now - made >= self.GRACE]
        for link in due:
            try:
                os.remove(link)
            except FileNotFoundError:
                pass
            except OSError:
                continue  # still open in the player: next time
            with self._lock:
                self._links.pop(link, None)


UNDO_SECONDS = 600  # how long what's removed can be put back
UNDO_STEPS = 20
LATE = 900  # seconds a download may be late to start at its time
HOLD_EVERY = 10.0  # seconds between looks at the battery and the connection
YIELD_EVERY = 2.0  # seconds between looks at what other programs do
OTHERS = 300_000  # bytes a second that count as other programs downloading
QUIET = 20.0  # seconds without that, before the downloads speed up again
LATER_TRIES = 48  # times a failed download is tried again by itself
WORTH_RETRYING = {"busy", "reset", "cut", "server", "network"}  # problems that may be gone later


@dataclass(eq=False)
class Removal:
    at: float
    tasks: list[tuple[int, DownloadTask, Status]] = field(default_factory=list)  # (where in the list, it, how it was)
    deleted: bool = False  # their files too


def _delete_leftover(path: str) -> None:
    """An unfinished download's part, or a stream's pieces: nothing else."""
    if not isinstance(path, str):
        return
    name = os.path.basename(path)
    if name.endswith(PART_SUFFIX):
        try:
            os.remove(path)
        except OSError:
            pass
    elif name.startswith(".") and name.endswith(".pieces"):
        streams.clear(path)


class DownloadManager:
    def __init__(self, settings: Settings, state_path: Path):
        self.settings = settings
        self.state_path = Path(state_path)
        self.tasks: list[DownloadTask] = []
        self.lock = threading.RLock()
        self.global_limiter = RateLimiter(settings.global_speed_limit)
        self.events: queue.Queue = queue.Queue()  # (kind, task_or_None) for the UI
        self.queue_running = True  # the main queue
        self.running_queues: set[str] = set()  # the other queues (Settings.queues) that are running
        self._dirty = False
        self._last_save = 0.0
        self._last_tick = time.monotonic()
        self._closing = threading.Event()
        self._wake = threading.Event()
        self._thread: threading.Thread | None = None
        self._completed_this_run = 0
        self._was_busy = False
        self._sched_fired: dict[str, _dt.date] = {}
        self._sched_last: tuple[_dt.datetime, float] | None = None  # the clock at the last check, and real time
        self.usage = Usage(self.state_path.with_name("usage.json"))
        self._counted: dict[str, int] = {}  # task id -> its bytes already counted in usage
        self.speed_rule: dict | None = None  # the time-of-day speed rule in force, if any
        self.capped = False  # the data cap is reached: the queue waits for the next day or month
        self.sums = sums.Finder()
        self.history = History(Path(state_path).parent / "history")
        self.pictures = Pictures(self, Path(state_path).parent / "pictures")
        self.yielding = ""  # why the downloads go slower meanwhile: "screen" or "others"
        self._flow_seen: tuple[float, int, int] | None = None  # (when, bytes by every program, bytes of ours)
        self._others: list[float] = []  # what other programs have received lately, in bytes a second
        self._quiet_since = 0.0
        self._yield_checked = 0.0
        self.hold = ""  # why the queues wait meanwhile: "metered" or "battery"
        self._hold_checked = 0.0
        self.removed: list[Removal] = []  # what was removed lately, which can be put back
        self._leftovers: list[str] = []  # what a removal's clearing up hasn't got to yet
        self.network = Network()  # what's known about the internet connection, for automatic connections
        self.total_speed_seen = 0.0  # all the downloads' speed together, as of the last look
        self.previews = _Previews()  # the links players opened partial files through (see DownloadTask.make_preview)

    # ------------------------------------------------------------------ lifecycle

    def load(self) -> None:
        try:
            with open(self.state_path, encoding="utf-8-sig") as f:  # tolerate a byte-order mark
                data = json.load(f)
        except FileNotFoundError:
            return
        except (OSError, ValueError) as e:
            log.warning("Could not read %s: %s", self.state_path, e)
            backup = self.state_path.with_suffix(".corrupt.json")
            try:
                os.replace(self.state_path, backup)
            except OSError:
                pass
            return
        speed = data.get("network_speed")
        if isinstance(speed, (int, float)) and not isinstance(speed, bool) and 0 <= speed < 1e12:
            self.network.speed = float(speed)
        self.queue_running = bool(data.get("queue_running", True))
        self.running_queues = {q for q in data.get("queues_running", []) if isinstance(q, str)}
        kept = False
        for item in data.get("tasks", []):
            try:
                task = DownloadTask.from_dict(item)
            except (KeyError, TypeError, ValueError) as e:
                log.warning("Skipping unreadable download entry: %s", e)
                if isinstance(item, dict) and item.get("secrets") and not kept:
                    kept = True  # it may be another Windows account's: keep the list for there
                    try:
                        shutil.copy2(self.state_path, self.state_path.with_suffix(".unreadable.json"))
                    except OSError:
                        pass
                continue
            task.manager = self
            self._note_missed(task)
            self.tasks.append(task)
        raw = unprotect_secret(data["leftovers"]) if isinstance(data.get("leftovers"), str) else ""
        try:  # (what was removed shortly before Downstream was cut short)
            for path in json.loads(raw) if raw else []:
                _delete_leftover(path)
        except (ValueError, TypeError):
            pass

    @staticmethod
    def _note_missed(task: DownloadTask) -> None:
        """Nothing starts by itself when Downstream opens, not even what was to start while it was closed."""
        if task.start_at and task.start_at < time.time():
            task.start_at = 0.0
            if task.status == Status.QUEUED:
                task.status = Status.PAUSED
            task.log("The time it was to start passed while Downstream was closed")

    def hold_queues(self) -> int:
        """Downstream is opening: its queues are stopped, unless they're set to go on. Returns how many downloads wait
        in queues that would have."""
        if self.settings.queue_at_start:
            return 0
        waiting = sum(t.status == Status.QUEUED and self.queue_is_running(self.queue_of(t)) for t in self.tasks)
        self.queue_running = False
        self.running_queues.clear()
        return waiting

    def start(self) -> None:
        if self._thread is None:
            self._thread = threading.Thread(target=self._loop, daemon=True, name="ds-manager")
            self._thread.start()

    def close(self, timeout: float = 8.0) -> None:
        """Stop everything (running tasks become Queued so they resume next launch) and save."""
        self._closing.set()
        self._wake.set()
        with self.lock:
            running = [t for t in self.tasks if t.is_running]
        for t in running:
            t.request_stop(Status.QUEUED)
        deadline = time.monotonic() + timeout
        for t in running:
            t.join(max(0.1, deadline - time.monotonic()))
        if self._thread is not None:
            self._thread.join(2.0)
        self.forget_removed()
        self.save()
        http.POOL.close_all()  # the kept-alive connections
        self.previews.tidy(force=True)
        self.pictures.close()

    # ------------------------------------------------------------------ helpers used by tasks

    def transport_options(self) -> TransportOptions:
        s = self.settings
        return TransportOptions(timeout=s.timeout, proxy_mode=s.proxy_mode, proxy=s.proxy, hide=s.hide_with,
                                adapter=s.vpn_adapter, guard_local=s.guard_local)

    def way_out(self) -> tuple:
        """The settings that decide how downloads reach sites, and what sites are told."""
        s = self.settings
        return s.hide_with, s.vpn_adapter if s.hide_with == "vpn" else "", s.proxy_mode, s.proxy, s.private_requests

    def reroute(self) -> int:
        """Those settings changed: running downloads start again from where they are, the new way. Returns how many
        can't (they'd lose what they have), and go on as they are."""
        http.POOL.close_all()
        with self.lock:
            running = [t for t in self.tasks if t.is_running and not t.stopping]
        kept = 0
        for t in running:
            if t.lost_if_stopped:
                kept += 1
                continue
            t.resume_after_stop = True
            t.request_stop(Status.PAUSED)
        return kept

    def default_folder(self, category: str, url: str = "") -> str:
        s = self.settings
        own = categories.folder_of(category)
        if own and os.path.isabs(os.path.expandvars(own)):
            base = os.path.expandvars(own)
        else:
            base = os.path.join(s.download_dir, own or category) if s.category_subfolders or own else s.download_dir
        if s.folder_by == "site" and url:
            base = os.path.join(base, sanitize_filename(site_of(url)) or "site")
        elif s.folder_by == "month":
            base = os.path.join(base, f"{winapi.local_now():%Y-%m}")
        return base

    def unique_name(self, folder: str, name: str, exclude: DownloadTask | None = None) -> str:
        folder_key = os.path.normcase(os.path.abspath(folder))
        self._let_go(folder_key, name)
        with self.lock:
            taken = {
                t.filename.lower()
                for t in self.tasks
                if t is not exclude and os.path.normcase(os.path.abspath(t.folder)) == folder_key
            }
        mine = ""
        if exclude is not None and os.path.normcase(os.path.abspath(exclude.folder)) == folder_key:
            mine = exclude.filename  # a download starting over may keep its name and its own partial file
        return unique_name(folder, name, taken, mine)

    def mark_dirty(self) -> None:
        self._dirty = True

    def wake(self) -> None:
        self._wake.set()

    def emit(self, kind: str, task: DownloadTask | None = None) -> None:
        self.events.put((kind, task))

    # ------------------------------------------------------------------ adding

    def create_task(
        self,
        url: str,
        *,
        filename: str | None = None,
        folder: str | None = None,
        referer: str = "",
        cookies: str = "",
        browser_cookies: list | None = None,
        headers: dict | None = None,
        auth_user: str = "",
        auth_password: str = "",
        connections: int = 0,
        speed_limit: int = 0,
        checksum_type: str = "",
        checksum_value: str = "",
        when_done: str = "none",
        when_done_target: str = "",
        queue: str = "",
        sequential: bool = False,
        mirrors: list[str] | None = None,
        quality: int = 0,
        sound: str = "",
        subtitles: str = "",
        rules: bool = True,
    ) -> DownloadTask:
        """rules: what's left as usual goes by the rule for its site, if there is one."""
        url = url.strip()
        rule = self.settings.rule_for(url) if rules else None
        if rule:
            folder = folder or os.path.expandvars(rule["folder"])
            connections = connections or rule["connections"]
            speed_limit = speed_limit or rule["limit"]
            queue = queue or rule["queue"]
        name_locked = bool(filename and filename.strip())
        name = sanitize_filename(filename.strip()) if name_locked else guess_filename(url)
        category = category_for(name)
        folder_auto = not folder
        folder = folder or self.default_folder(category, url)
        name = self.unique_name(folder, name)
        task = DownloadTask(url, folder, name)
        task.category = category
        task.name_locked = name_locked
        task.folder_auto = folder_auto
        task.referer = referer or ""
        task.browser_cookies = [c for c in (browser_cookies or []) if isinstance(c, dict)]
        task.cookies = cookies or "; ".join(f"{c.get('name')}={c.get('value')}" for c in task.browser_cookies)
        task.headers = dict(headers or {})
        task.auth_user = auth_user or ""
        task.auth_secret = protect_secret(auth_password) if auth_password else ""
        if not auth_user:
            saved = self.settings.login_for(url)  # a login saved for this site, if any
            if saved:
                task.auth_user, task.auth_secret = saved["user"], saved["secret"]
                task.auth_key = saved.get("key") or ""
                task.login_saved = True
        task.connections = int(connections or 0)
        task.set_speed_limit(int(speed_limit or 0))
        task.checksum_type = (checksum_type or "").lower()
        task.checksum_value = (checksum_value or "").strip().lower()
        task.when_done = when_done if when_done in WHEN_DONE else "none"
        task.when_done_target = (when_done_target or "").strip() if task.when_done in ("move", "run") else ""
        # (extracting is checked when it finishes: the server may give it an archive's name only then)
        task.queue = queue if queue and self.queue_settings(queue) else ""
        task.sequential = bool(sequential)
        task.folder_auto = task.folder_auto and not (rule and rule["folder"])
        task.quality = int(quality)  # (of a stream: see streams.py)
        task.sound, task.subtitles = sound, subtitles
        task.mirrors = [m.strip() for m in (mirrors or []) if m.strip() and m.strip() != url]
        task.manager = self
        return task

    def add(self, task: DownloadTask, mode: str = "now") -> DownloadTask:
        """mode: 'now' (start right away), 'queue' (start when the queue gets to it), 'paused'."""
        task.manager = self
        if mode == "paused":
            task.status = Status.PAUSED
        else:
            task.status = Status.QUEUED
            task.force_start = mode == "now"
        task.log(f"Added {task.url}")
        with self.lock:
            self.tasks.append(task)
        self.emit("added", task)
        self.mark_dirty()
        self.wake()
        return task

    def find_by_url(self, url: str) -> DownloadTask | None:
        with self.lock:
            return next((t for t in self.tasks if t.url == url and t.status != Status.COMPLETED), None)

    def get(self, task_id: str) -> DownloadTask | None:
        with self.lock:
            return next((t for t in self.tasks if t.id == task_id), None)

    # ------------------------------------------------------------------ control

    def resume(self, task: DownloadTask) -> None:
        if task.stopping:
            task.resume_after_stop = True
        elif task.is_running or task.status == Status.COMPLETED:
            return
        else:
            task.error = task.problem = ""
            task.status = Status.QUEUED
            task.force_start = True
        self.mark_dirty()
        self.wake()

    def pause(self, task: DownloadTask) -> None:
        task.resume_after_stop = False
        if task.is_running:
            task.request_stop(Status.PAUSED)
        elif task.status == Status.QUEUED:
            task.status = Status.PAUSED
            task.force_start = False
        task.wanted, task.start_at = False, 0.0
        self.mark_dirty()

    def retry_failed(self) -> int:
        """Try every failed download again, as soon as there's room (whether or not its queue is running)."""
        with self.lock:
            failed = [t for t in self.tasks if t.status == Status.FAILED and not t.is_running]
        for t in failed:
            t.error = t.problem = ""
            t.status, t.wanted = Status.QUEUED, True
        self.mark_dirty()
        self.wake()
        return len(failed)

    def start_later(self, tasks: list[DownloadTask], when: float) -> None:
        """Start them at a time (0: not by themselves any more)."""
        for t in tasks:
            if t.is_running or t.status == Status.COMPLETED:
                continue
            t.start_at, t.force_start, t.wanted = when, False, False
            if when and t.status == Status.FAILED:
                t.error = t.problem = ""
            if when:
                t.status = Status.QUEUED
        self.mark_dirty()
        self.wake()

    def redownload(self, task: DownloadTask) -> None:
        def worker():
            if task.is_running:
                task.request_stop(Status.PAUSED)
                task.join(10)
            if task.status == Status.COMPLETED or task.file_complete:
                try:
                    os.remove(task.path)
                except OSError:
                    pass
            task.reset_progress()
            task.log("Restarting from the beginning")
            task.status = Status.QUEUED
            task.force_start = True
            self.mark_dirty()
            self.wake()

        threading.Thread(target=worker, daemon=True).start()

    def remove(self, tasks: list[DownloadTask], delete_files: bool = False) -> None:
        """Take them off the list. Their unfinished parts stay for a few minutes, so they can be put back."""
        gone = Removal(time.monotonic())
        with self.lock:
            for t in tasks:
                if t in self.tasks:
                    gone.tasks.append((self.tasks.index(t) + len(gone.tasks), t, t.status))
                    self.tasks.remove(t)
            if gone.tasks:
                self.removed.append(gone)
        for t in tasks:
            t.resume_after_stop = t.force_start = t.wanted = False
            if t.is_running:
                t.request_stop(Status.PAUSED)
            self.emit("removed", t)

        def delete():
            for t in tasks:
                t.join(10)
                if t.status == Status.COMPLETED or t.file_complete:
                    winapi.delete_file(t.path, self.settings.delete_to_bin)

        if delete_files:
            gone.deleted = True
            threading.Thread(target=delete, daemon=True).start()
        while len(self.removed) > UNDO_STEPS:
            self._clear_away(self.removed.pop(0))
        self.mark_dirty()

    def undo_remove(self) -> list[DownloadTask]:
        """Put back what was removed last."""
        with self.lock:
            gone = self.removed.pop() if self.removed else None
            if gone is None:
                return []
            back = []
            for index, t, status in sorted(gone.tasks, key=lambda x: x[0]):
                t.join(5)
                t.status = status if status in (Status.COMPLETED, Status.FAILED, Status.QUEUED) else Status.PAUSED
                if status != Status.COMPLETED and t.file_complete and os.path.exists(t.path):
                    t.status = Status.COMPLETED
                t.manager = self
                self.tasks.insert(min(index, len(self.tasks)), t)
                back.append(t)
        for t in back:
            t.log("Put back in the list")
            self.emit("added", t)
        self.mark_dirty()
        return back

    def forget_removed(self, older_than: float = 0.0) -> None:
        """Clear up after what was removed (and can't be put back any more)."""
        now = time.monotonic()
        with self.lock:
            old = [g for g in self.removed if now - g.at >= older_than]
            self.removed = [g for g in self.removed if g not in old]
        for gone in old:
            self._clear_away(gone, wait=older_than == 0.0)

    def _clear_away(self, gone: "Removal", wait: bool = False) -> None:
        tasks = [t for _, t, _ in gone.tasks]
        self._leftovers += [p for t in tasks for p in (t.part_path, t.pieces_folder)]

        for t in tasks:
            self.pictures.forget(t.id)

        def clear():
            for t in tasks:
                t.join(10)
                for p in (t.part_path, t.pieces_folder):
                    _delete_leftover(p)
                    if p in self._leftovers:
                        self._leftovers.remove(p)

        self.mark_dirty()
        if wait:
            clear()
        else:
            threading.Thread(target=clear, daemon=True).start()

    def _let_go(self, folder_key: str, name: str) -> None:
        """A name is asked for that something removed still has an unfinished part under: that part goes."""
        with self.lock:
            for gone in list(self.removed):
                for entry in list(gone.tasks):
                    t = entry[1]
                    if t.filename.lower() == name.lower() and os.path.normcase(os.path.abspath(t.folder)) == folder_key \
                            and t.status != Status.COMPLETED and not t.is_running:
                        gone.tasks.remove(entry)
                        for p in (t.part_path, t.pieces_folder):
                            _delete_leftover(p)
                if not gone.tasks:
                    self.removed.remove(gone)

    def move(self, tasks: list[DownloadTask], where: str) -> None:
        with self.lock:
            chosen = [t for t in self.tasks if t in tasks]
            if not chosen:
                return
            if where == "top":
                rest = [t for t in self.tasks if t not in chosen]
                self.tasks[:] = chosen + rest
            elif where == "bottom":
                rest = [t for t in self.tasks if t not in chosen]
                self.tasks[:] = rest + chosen
            elif where == "up":
                for t in chosen:
                    i = self.tasks.index(t)
                    if i > 0 and self.tasks[i - 1] not in chosen:
                        self.tasks[i - 1], self.tasks[i] = self.tasks[i], self.tasks[i - 1]
            elif where == "down":
                for t in reversed(chosen):
                    i = self.tasks.index(t)
                    if i < len(self.tasks) - 1 and self.tasks[i + 1] not in chosen:
                        self.tasks[i + 1], self.tasks[i] = self.tasks[i], self.tasks[i + 1]
        self.mark_dirty()

    def move_before(self, tasks: list[DownloadTask], before: DownloadTask | None) -> None:
        """Put them, as they're ordered now, just before another (None: at the end)."""
        with self.lock:
            chosen = [t for t in self.tasks if t in tasks]
            rest = [t for t in self.tasks if t not in chosen]
            while before is not None and before in chosen:  # (dropped on one of themselves: before the next that isn't)
                at = self.tasks.index(before) + 1
                before = self.tasks[at] if at < len(self.tasks) else None
            at = rest.index(before) if before in rest else len(rest)
            self.tasks[:] = rest[:at] + chosen + rest[at:]
        self.mark_dirty()

    def pause_all(self) -> None:
        with self.lock:
            tasks = list(self.tasks)
        for t in tasks:
            if t.is_running or t.status == Status.QUEUED:
                self.pause(t)

    def resume_all(self) -> None:
        """Queue every paused or failed download and make sure their queues run."""
        with self.lock:
            tasks = list(self.tasks)
        queues = {""}
        for t in tasks:
            if t.status in (Status.PAUSED, Status.FAILED) and not t.is_running:
                t.error = ""
                t.status = Status.QUEUED
                queues.add(self.queue_of(t))
        for qid in queues:
            self.start_queue(qid)

    # ------------------------------------------------------------------ queues
    #
    # The main queue (id "") uses the settings that were always there: max_concurrent and the scheduler.
    # Other queues (Settings.queues) each have a name, their own number of downloads at once (within
    # max_concurrent, which stays the limit over all of them), and their own schedule.

    def queue_of(self, t: DownloadTask) -> str:
        """The queue a download waits in: its own if that queue still exists, else the main one."""
        return t.queue if t.queue and any(q["id"] == t.queue for q in self.settings.queues) else ""

    def queue_settings(self, qid: str) -> dict | None:
        return next((q for q in self.settings.queues if q["id"] == qid), None)

    def queue_name(self, qid: str) -> str:
        q = self.queue_settings(qid) if qid else None
        return q["name"] if q else "Main queue"

    def queue_is_running(self, qid: str = "") -> bool:
        return self.queue_running if not qid else qid in self.running_queues and self.queue_settings(qid) is not None

    def start_queue(self, qid: str = "") -> None:
        if qid:
            self.running_queues.add(qid)
        else:
            self.queue_running = True
        self.mark_dirty()
        self.wake()

    def stop_queue(self, qid: str = "") -> None:
        """Stop a queue: its running downloads go back to Queued and wait for it to start again."""
        if qid:
            self.running_queues.discard(qid)
        else:
            self.queue_running = False
        with self.lock:
            tasks = list(self.tasks)
        for t in tasks:
            if self.queue_of(t) != qid:
                continue
            if t.is_running:
                t.request_stop(Status.QUEUED)
            t.force_start = t.wanted = False
        self.mark_dirty()

    def add_queue(self, name: str, max_at_once: int = 0) -> str:
        qid = "q" + uuid.uuid4().hex[:8]
        self.settings.queues.append({"id": qid, "name": name.strip()[:60] or "Queue", "max": max(0, max_at_once),
                                     "sched_enabled": False, "start": "", "stop": "", "days": list(range(7))})
        self.running_queues.add(qid)  # a new queue runs, as the main one does at first
        self.mark_dirty()
        return qid

    def remove_queue(self, qid: str) -> None:
        """Remove a queue; its downloads go to the main queue."""
        with self.lock:
            tasks = list(self.tasks)
        for t in tasks:
            if t.queue == qid:
                t.queue = ""
        self.settings.queues = [q for q in self.settings.queues if q["id"] != qid]
        self.running_queues.discard(qid)
        self.mark_dirty()
        self.wake()

    def set_sequential(self, tasks: list[DownloadTask], on: bool) -> None:
        """Download in order (for previewing), or not. A running download restarts at once to take it up; its
        progress is kept."""
        for t in tasks:
            if t.sequential == on:
                continue
            t.sequential = on
            t.log("Downloading in order, from the start" if on else "Downloading in pieces, in any order")
            if on and t.is_running and t.resumable:
                t.resume_after_stop = True
                t.request_stop(Status.PAUSED)
        self.mark_dirty()

    def move_to_queue(self, tasks: list[DownloadTask], qid: str) -> None:
        qid = qid if qid and self.queue_settings(qid) else ""
        for t in tasks:
            t.queue = qid
        self.mark_dirty()
        self.wake()

    def set_global_speed_limit(self, bps: int) -> None:
        self.settings.global_speed_limit = max(0, int(bps))
        self.global_limiter.set_rate(self.settings.global_speed_limit)

    # ------------------------------------------------------------------ stats

    def counts(self) -> dict[str, int]:
        with self.lock:
            tasks = list(self.tasks)
        c = {"all": len(tasks), "active": 0, "queued": 0, "paused": 0, "completed": 0, "failed": 0}
        for t in tasks:
            if t.is_running or t.status in ACTIVE_STATUSES:
                c["active"] += 1
            elif t.status == Status.QUEUED:
                c["queued"] += 1
            elif t.status == Status.PAUSED:
                c["paused"] += 1
            elif t.status == Status.COMPLETED:
                c["completed"] += 1
            elif t.status == Status.FAILED:
                c["failed"] += 1
        return c

    def total_speed(self) -> float:
        with self.lock:
            return sum(t.speed for t in self.tasks if t.is_running)

    def flow(self) -> tuple[int, frozenset]:
        """What the downloads under way have received altogether, and which they are."""
        with self.lock:
            running = [t for t in self.tasks if t.is_running and t.status == Status.DOWNLOADING]
        return sum(t.received for t in running), frozenset(t.id for t in running)

    def recommended_connections(self, url: str, size: int | None, resumable: bool) -> int:
        """How many connections an automatic download from there would start with."""
        host = urllib.parse.urlsplit(url).hostname or ""
        return self.network.recommend(host, size, resumable, self.settings.min_segment_kb * 1024, time.monotonic(),
                                      self.global_limiter.rate)

    def any_running(self) -> bool:
        with self.lock:
            return any(t.is_running for t in self.tasks)

    # ------------------------------------------------------------------ task callback

    def _on_task_finished(self, task: DownloadTask) -> None:
        """Called on the task's own thread as it exits."""
        if task.status == Status.COMPLETED:
            self._completed_this_run += 1
            self.usage.add(winapi.local_now().date(), files=1)
            if task.when_done == "move" and not task.move_when_done():
                self.emit("move_failed", task)
            whole = not self.settings.test_archives or extract.archive_kind(task.filename) is None or task.test_archive()
            if self.settings.keep_history and not self.settings.private_requests:
                self.history.add(task)
            self.emit("completed", task)
            if not whole:
                self.emit("damaged", task)
            elif task.wants_extract():
                self.emit("extracted" if task.extract_when_done() else "extract_failed", task)
            task.later_tries = 0
        elif task.status == Status.FAILED:
            task.failed_at = time.time()
            if not self.retries_at(task) or not task.later_tries:  # (said once, not at every try)
                self.emit("failed", task)
        if task.resume_after_stop and task.status != Status.COMPLETED:
            task.resume_after_stop = False
            task.status = Status.QUEUED
            task.force_start = True
        self.emit("changed", task)
        self.mark_dirty()
        self.wake()

    # ------------------------------------------------------------------ the loop

    def _loop(self) -> None:
        while not self._closing.is_set():
            self._wake.wait(0.5)
            self._wake.clear()
            if self._closing.is_set():
                break
            try:
                self._tick()
            except Exception:  # pragma: no cover - keep the queue alive whatever happens
                log.exception("Manager tick failed")

    def _tick(self) -> None:
        now = time.monotonic()
        dt = now - self._last_tick
        self._last_tick = now
        with self.lock:
            tasks = list(self.tasks)
        running = [t for t in tasks if t.is_running]
        for t in running:
            t.sample(now)
            if t.status == Status.DOWNLOADING:
                t.active_seconds += dt
        self.total_speed_seen = sum(t.speed for t in running)
        received, group = self.flow()
        limits = [r for r in (self.global_limiter.rate, *(t.speed_limit for t in running)) if r]
        self.network.observe(now, received, group, bool(limits))

        clock = winapi.local_now()
        self._count_usage(tasks, clock.date())
        self._check_yield(running)
        self._apply_speed_rules(clock)
        self._share(running)
        self._check_cap(clock.date(), running)
        self._check_schedule(clock)
        self._check_hold(running)
        self._check_start_times(tasks)
        self._check_retry_later(tasks)
        self.forget_removed(UNDO_SECONDS)

        # Explicit user starts (Resume / Download now) go immediately, even past the data cap; the queue
        # fills free slots.
        for t in tasks:
            if t.force_start and t.status == Status.QUEUED and not t.is_running:
                self._start(t)
                running.append(t)
        if not self.capped and not self.hold:
            slots = self.settings.max_concurrent - len(running)  # over all the queues
            per_queue = Counter(self.queue_of(t) for t in running)
            per_site = Counter(self._limited_site(t) for t in running)
            for t in sorted(tasks, key=lambda t: -t.priority):
                if slots <= 0:
                    break
                if t.status != Status.QUEUED or t.is_running or t.start_at:
                    continue
                qid = self.queue_of(t)
                own = self.queue_settings(qid) if qid else None
                if not (self.queue_is_running(qid) or t.wanted) or (own and own["max"] and per_queue[qid] >= own["max"]):
                    continue
                site = self._limited_site(t)
                if site and per_site[site] >= self.settings.rule_for(t.url)["at_once"]:
                    continue
                self._start(t)
                running.append(t)
                per_queue[qid] += 1
                per_site[site] += 1
                slots -= 1

        busy = bool(running) or any(
            t.status == Status.QUEUED and (self.queue_is_running(self.queue_of(t)) or t.force_start or t.wanted or t.start_at)
            for t in tasks
        )
        if self._was_busy and not busy and self._completed_this_run:
            self.emit("queue_finished")
        self._was_busy = busy

        if self._dirty and now - self._last_save > 1.0 or (running and now - self._last_save > 5.0):
            self.save()
        self.previews.tidy()

    def _limited_site(self, t: DownloadTask) -> str:
        """The site whose rule says how many of its downloads may run at once ("" if none does)."""
        rule = self.settings.rule_for(t.url) if self.settings.site_rules else None
        return rule["site"] if rule and rule["at_once"] else ""

    def _check_yield(self, running: list[DownloadTask]) -> None:
        """Make way for what else goes on on this PC, if it's set to."""
        s, now = self.settings, time.monotonic()
        if not (s.yield_screen or s.yield_others) or not running:
            self.yielding, self._flow_seen = "", None
            self._others.clear()
            return
        if now - self._yield_checked < YIELD_EVERY:
            return
        self._yield_checked = now
        if s.yield_others:
            self._look_at_others(now)
        screen = s.yield_screen and winapi.busy_screen()
        others = s.yield_others and len(self._others) >= 3 and sorted(self._others)[len(self._others) // 2] > OTHERS
        if screen or others:
            self._quiet_since = now
            self.yielding = "screen" if screen else "others"
        elif self.yielding and now - self._quiet_since > (0 if self.yielding == "screen" else QUIET):
            self.yielding = ""

    def _look_at_others(self, now: float) -> None:
        """What the other programs receive: what all of them do, less what these downloads do."""
        everything, ours = power.received(), sum(t.received for t in list(self.tasks))
        before, self._flow_seen = self._flow_seen, None if everything is None else (now, everything, ours)
        if before is None or everything is None or now <= before[0]:
            return
        seconds = now - before[0]
        mine = max(0, ours - before[2])
        rest = (everything - before[1]) % 2 ** 32 - mine * 1.08  # (headers and acknowledgements come on top of ours)
        self._others.append(max(0.0, (rest - mine * 0.08) / seconds))
        del self._others[:-5]

    def _share(self, running: list[DownloadTask]) -> None:
        """Ones with a lower priority leave the speed to the others (what those don't use, they may)."""
        active = [t for t in running if t.status == Status.DOWNLOADING]
        top = max((t.priority for t in active), default=0)
        lower = [t for t in active if t.priority < top]
        fastest = max(self.network.speed, self.total_speed_seen)
        for t in running:
            rate = 0
            if t in lower:
                used = sum(x.speed for x in active if x.priority > t.priority)
                rate = int(max(64 * 1024, fastest * 0.1 * (1 if top - t.priority > 1 else 2), fastest - used * 1.15) /
                           max(1, sum(x.priority == t.priority for x in active)))
            if rate != t.yield_rate:
                t.yield_rate = rate
                t.apply_rate()

    def set_priority(self, tasks: list[DownloadTask], priority: int) -> None:
        for t in tasks:
            t.priority = max(-1, min(1, priority))
        self.mark_dirty()
        self.wake()

    def retries_at(self, t: DownloadTask) -> float:
        """When a failed download is tried again by itself (0: it isn't)."""
        minutes = self.settings.retry_later
        if not minutes or t.status != Status.FAILED or not t.failed_at or t.problem not in WORTH_RETRYING or t.later_tries >= LATER_TRIES:
            return 0.0
        return t.failed_at + minutes * 60

    def _check_retry_later(self, tasks: list[DownloadTask]) -> None:
        now = time.time()
        for t in tasks:
            at = self.retries_at(t)
            if at and at <= now and not t.is_running:
                t.later_tries += 1
                t.log(f"Trying again by itself ({t.later_tries} of {LATER_TRIES} times)")
                t.error = t.problem = ""
                t.status, t.wanted = Status.QUEUED, True
                self.mark_dirty()

    def _check_start_times(self, tasks: list[DownloadTask]) -> None:
        now = time.time()
        for t in tasks:
            if not t.start_at or t.start_at > now or t.is_running:
                continue
            late, t.start_at = now - t.start_at, 0.0
            if t.status == Status.COMPLETED:
                continue
            if late > LATE:  # (the PC was asleep, say: it isn't caught up later, as with the scheduler)
                t.status = Status.PAUSED if t.status == Status.QUEUED else t.status
                t.log("The time it was to start has passed")
                self.emit("start_missed", t)
            else:
                t.log("Starting at the time it was set to")
                t.error = t.problem = ""
                t.status, t.force_start = Status.QUEUED, True
            self.mark_dirty()

    def _check_hold(self, running: list[DownloadTask]) -> None:
        """The queues wait while the connection is metered, or the battery low, if they're set to."""
        s, now = self.settings, time.monotonic()
        if not (s.pause_metered or s.pause_battery):
            why = ""
        elif now - self._hold_checked < HOLD_EVERY:
            return
        else:
            self._hold_checked = now
            on_battery, level = power.battery()
            why = "metered" if s.pause_metered and power.metered() else \
                "battery" if s.pause_battery and on_battery and level is not None and level <= s.battery_level else ""
        before, self.hold = self.hold, why
        if why and not before:
            for t in running:
                if t.lost_if_stopped:  # (it would start over: it goes on)
                    continue
                t.request_stop(Status.QUEUED)
                t.force_start, t.wanted = False, True  # it goes on by itself afterwards
            self.emit("hold", why)
        elif before and not why:
            self.emit("hold_over", before)
            self.wake()

    def _start(self, t: DownloadTask) -> None:
        self._counted[t.id] = t.downloaded  # what it has so far is already counted (or came before)
        t.start()
        self.emit("changed", t)

    def _count_usage(self, tasks: list[DownloadTask], day: _dt.date) -> None:
        """Add what each download received since the last look to today's usage."""
        total, counted = 0, {}
        for t in tasks:
            before = self._counted.get(t.id)
            if before is None:
                continue
            now = t.downloaded
            if now > before:
                total += now - before
            if t.is_running:
                counted[t.id] = now  # (a download starting over counts again from where it is)
        self._counted = counted
        self.usage.add(day, total)

    def _apply_speed_rules(self, clock: _dt.datetime) -> None:
        rule = self.settings.speed_rule_at(clock)
        self.speed_rule = rule
        limit = rule["limit"] if rule else self.settings.global_speed_limit
        if self.yielding:
            limit = min(limit or self.settings.yield_speed, self.settings.yield_speed)
        if limit != self.global_limiter.rate:
            self.global_limiter.set_rate(limit)

    def cap_status(self, day: _dt.date | None = None) -> tuple[int, int, str, _dt.date]:
        """(used, cap, "day" or "month", when the next period starts)."""
        s = self.settings
        day = day or winapi.local_now().date()
        used, _ = self.usage.between(period_start(day, s.cap_period), day)
        return used, s.cap_bytes, s.cap_period, next_period(day, s.cap_period)

    def _check_cap(self, day: _dt.date, running: list[DownloadTask]) -> None:
        over = False
        if self.settings.cap_enabled:
            used, cap, _, _ = self.cap_status(day)
            over = used >= cap
        if over and not self.capped:
            self.capped = True
            for t in running:  # back in the queue, to go on in the next day or month
                t.request_stop(Status.QUEUED)
                t.force_start = False
            self.emit("cap_reached")
        elif not over and self.capped:
            self.capped = False
            self.emit("cap_lifted")
            self.wake()

    def _check_schedule(self, now: _dt.datetime | None = None) -> None:
        # Windows' own clock, so the schedule follows the computer's time zone as it is now: a change made
        # while Downstream runs (or made for it, on a laptop that travels) and summer time both count at once.
        now = now or winapi.local_now()
        real = time.monotonic()
        before, self._sched_last = self._sched_last, (now, real)
        s = self.settings
        # The main queue's schedule, then each other queue's.
        plans = [("", s.sched_start, s.sched_stop, s.sched_days)] if s.sched_enabled else []
        plans += [(q["id"], q["start"], q["stop"], q["days"]) for q in s.queues if q["sched_enabled"]]
        for qid, start, stop, days in plans:
            for kind, hhmm in (("start", start), ("stop", stop)):
                day = schedule_due(hhmm, now, before)
                fired = kind if not qid else f"{qid}:{kind}"
                if day is None or day.weekday() not in days or self._sched_fired.get(fired) == day:
                    continue
                self._sched_fired[fired] = day
                if kind == "start":
                    self.start_queue(qid)
                else:
                    self.stop_queue(qid)
                self.emit(f"schedule_{kind}", {"queue": qid, "name": self.queue_name(qid)} if qid else None)

    # ------------------------------------------------------------------ saving

    _save_lock = threading.Lock()

    def save(self) -> None:
        with self._save_lock:
            self._dirty = False
            self._last_save = time.monotonic()
            with self.lock:
                tasks = list(self.tasks)
            data = {
                "version": STATE_VERSION,
                "network_speed": int(self.network.speed),
                "queue_running": self.queue_running,
                "queues_running": sorted(self.running_queues),
                "tasks": [t.to_dict() for t in tasks],
            }
            left = self._leftovers + [p for g in list(self.removed) for _, t, _ in g.tasks for p in (t.part_path, t.pieces_folder)]
            if left:  # (to clear up after a crash)
                data["leftovers"] = protect_secret(json.dumps(left))
            try:
                atomic_write_json(self.state_path, data)
            except OSError as e:
                log.warning("Could not save downloads: %s", e)
                self._dirty = True
            self.usage.save(winapi.local_now().date())
