import datetime as dt
import json
import os
import queue
import shutil
import tempfile
import time
import unittest
from pathlib import Path

from downstream.config import Settings
from downstream.engine import DownloadManager, Status
from downstream.engine.task import DownloadTask
from downstream.winapi import protect_secret, unprotect_secret
from tests.fake_server import FakeServer


class SettingsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="ds-settings-"))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_round_trip(self):
        s = Settings(download_dir=str(self.tmp), max_concurrent=5, theme="light", sched_days=[0, 4])
        s.save(self.tmp / "s.json")
        loaded = Settings.load(self.tmp / "s.json")
        self.assertEqual(loaded.max_concurrent, 5)
        self.assertEqual(loaded.theme, "light")
        self.assertEqual(loaded.sched_days, [0, 4])

    def test_bad_values_fall_back(self):
        (self.tmp / "s.json").write_text(json.dumps({
            "max_concurrent": 999, "connections": "eight", "theme": "neon", "unknown_key": 1,
            "server_port": 80, "sched_days": [1, 9, "x"], "https_first": "yes",
        }))
        s = Settings.load(self.tmp / "s.json")
        self.assertEqual(s.max_concurrent, 50)
        self.assertEqual(s.connections, 0)
        self.assertEqual(s.theme, "dark")
        self.assertEqual(s.server_port, 7311)
        self.assertEqual(s.sched_days, [1])
        self.assertTrue(s.https_first)

    def test_connections_become_automatic_once(self):
        """Settings saved before they could be automatic; a number chosen since is kept."""
        for raw, connections in (({"connections": 32}, 0), ({"connections": 8, "settings_version": 1}, 0),
                                 ({"connections": 32, "settings_version": 2}, 32), ({"connections": 0,
                                                                                     "settings_version": 2}, 0),
                                 ({"connections": 99, "settings_version": 2}, 32)):
            path = self.tmp / "s.json"
            path.write_text(json.dumps(raw))
            s = Settings.load(path)
            self.assertEqual((s.connections, s.settings_version), (connections, 2), raw)
            s.save(path)
            self.assertEqual(Settings.load(path).connections, connections)

    def test_queues_are_stopped_when_downstream_opens(self):
        s = Settings(download_dir=str(self.tmp))
        m = DownloadManager(s, self.tmp / "d.json")
        night, idle = m.add_queue("Overnight"), m.add_queue("Idle")
        for i, qid in enumerate(("", "", night, idle)):
            t = m.create_task(f"https://example.com/{i}.zip", queue=qid)
            m.add(t, "queue")
        m.add(m.create_task("https://example.com/p.zip"), "paused")
        m.running_queues.discard(idle)
        m.save()
        for setting, running, waiting in ((False, False, 3), (True, True, 0)):
            s.queue_at_start = setting
            again = DownloadManager(s, self.tmp / "d.json")
            again.load()
            self.assertEqual(again.hold_queues(), waiting, "not the one whose queue was stopped already, nor a paused one")
            self.assertEqual((again.queue_running, again.queue_is_running(night), again.queue_is_running(idle)),
                             (running, running, False))
        new = DownloadManager(Settings(download_dir=str(self.tmp)), self.tmp / "none.json")
        new.load()
        self.assertEqual(new.hold_queues(), 0)
        self.assertFalse(new.queue_running, "the first time too")

    def test_certificate_checks_cannot_be_off_for_everything(self):
        (self.tmp / "s.json").write_text('{"verify_tls": false}')  # (as it could be before 1.25)
        s = Settings.load(self.tmp / "s.json")
        self.assertFalse(hasattr(s, "verify_tls"))
        self.assertTrue(DownloadManager(s, self.tmp / "d.json").transport_options().verify_tls)

    def test_corrupt_file_is_set_aside_not_lost(self):
        (self.tmp / "s.json").write_text("{not json")
        self.assertEqual(Settings.load(self.tmp / "s.json").max_concurrent, 3)
        self.assertEqual((self.tmp / "s.corrupt.json").read_text(), "{not json")

    def test_byte_order_mark_is_accepted(self):
        # PowerShell and older Notepad save UTF-8 with a BOM; that must not reset every setting.
        (self.tmp / "s.json").write_bytes(b"\xef\xbb\xbf" + json.dumps({"server_port": 7393}).encode())
        self.assertEqual(Settings.load(self.tmp / "s.json").server_port, 7393)

    def test_proxy_password_is_encrypted(self):
        s = Settings(download_dir=str(self.tmp), proxy_mode="custom", proxy="http://me:hunter2@proxy.lan:3128")
        s.save(self.tmp / "s.json")
        self.assertNotIn("hunter2", (self.tmp / "s.json").read_text())
        self.assertEqual(Settings.load(self.tmp / "s.json").proxy, "http://me:hunter2@proxy.lan:3128")
        s.proxy = "proxy.lan:3128"  # no password: nothing to hide
        s.save(self.tmp / "s.json")
        self.assertIn("proxy.lan:3128", (self.tmp / "s.json").read_text())

    def test_secret_protection(self):
        token = protect_secret("hunter2")
        self.assertNotIn("hunter2", token)
        self.assertEqual(unprotect_secret(token), "hunter2")
        self.assertEqual(unprotect_secret("garbage"), "")


class ManagerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="ds-mgr-")
        self.settings = Settings(download_dir=os.path.join(self.tmp, "dl"), category_subfolders=True,
                                 proxy_mode="none", retry_delay=0.2)
        self.mgr = DownloadManager(self.settings, Path(self.tmp) / "downloads.json")

    def tearDown(self):
        self.mgr.close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def drain(self):
        out = []
        while True:
            try:
                out.append(self.mgr.events.get_nowait())
            except queue.Empty:
                return out

    def test_category_folders_and_unique_names(self):
        a = self.mgr.add(self.mgr.create_task("https://x.org/movie.mkv"), "paused")
        b = self.mgr.add(self.mgr.create_task("https://y.org/movie.mkv"), "paused")
        self.assertTrue(a.folder.endswith("Video"))
        self.assertEqual(a.filename, "movie.mkv")
        self.assertEqual(b.filename, "movie (1).mkv")

    def test_state_survives_restart(self):
        t = self.mgr.create_task("https://x.org/file.zip", referer="https://x.org", cookies="a=b",
                                 headers={"X-Test": "1"}, auth_user="me", auth_password="pw",
                                 checksum_type="sha256", checksum_value="AB" * 32, speed_limit=1000)
        self.mgr.add(t, "paused")
        t.status = Status.DOWNLOADING  # as if the app died mid-download
        self.mgr.save()
        other = DownloadManager(self.settings, Path(self.tmp) / "downloads.json")
        other.load()
        loaded = other.get(t.id)
        self.assertEqual(loaded.status, Status.QUEUED)
        self.assertEqual(loaded.url, "https://x.org/file.zip")
        self.assertEqual(loaded.referer, "https://x.org")
        self.assertEqual(loaded.headers, {"X-Test": "1"})
        self.assertEqual(loaded.credentials().headers["Authorization"], "Basic bWU6cHc=")
        self.assertNotIn("Authorization", loaded.request_headers())  # only for the download's own site
        self.assertEqual(loaded.checksum_value, "ab" * 32)
        self.assertEqual(loaded.speed_limit, 1000)
        self.assertEqual(loaded.cookies, "a=b")
        with open(Path(self.tmp) / "downloads.json", encoding="utf-8") as f:
            saved = f.read()
        self.assertNotIn('"pw"', saved)
        self.assertNotIn("a=b", saved)  # cookies and headers are encrypted at rest
        self.assertNotIn("X-Test", saved)
        self.assertNotIn("x.org", saved)  # so are addresses, which often carry access codes

    def test_lists_saved_by_older_versions_still_load(self):
        data = DownloadTask("https://x.org/old.zip", self.tmp, "old.zip").to_dict()
        del data["secrets"]
        data.update(url="https://x.org/old.zip", referer="https://x.org/page", final_url="https://cdn.x.org/old.zip")
        t = DownloadTask.from_dict(data)
        self.assertEqual((t.url, t.referer, t.final_url),
                         ("https://x.org/old.zip", "https://x.org/page", "https://cdn.x.org/old.zip"))

    def test_unreadable_saved_address(self):
        data = DownloadTask("https://x.org/a.zip", self.tmp, "a.zip").to_dict()
        data["secrets"] = "dpapi:bm90LXJlYWxseS1lbmNyeXB0ZWQ="  # e.g. copied from another PC
        t = DownloadTask.from_dict(data)
        self.assertEqual(t.status, Status.FAILED)
        self.assertIn("Refresh address", t.error)

    def test_corrupt_state_is_set_aside(self):
        (Path(self.tmp) / "downloads.json").write_text("{broken")
        self.mgr.load()
        self.assertEqual(self.mgr.tasks, [])
        self.assertTrue((Path(self.tmp) / "downloads.corrupt.json").exists())

    def test_move(self):
        ts = [self.mgr.add(self.mgr.create_task(f"https://x.org/{i}.bin"), "paused") for i in range(4)]
        self.mgr.move([ts[3]], "top")
        self.assertEqual(self.mgr.tasks[0], ts[3])
        self.mgr.move([ts[3]], "down")
        self.assertEqual(self.mgr.tasks[1], ts[3])
        self.mgr.move([ts[0], ts[1]], "bottom")
        self.assertEqual(self.mgr.tasks[-2:], [ts[0], ts[1]])

    def test_scheduler(self):
        now = dt.datetime.now()
        self.settings.sched_enabled = True
        self.settings.sched_days = [now.weekday()]
        self.settings.sched_start = now.strftime("%H:%M")
        self.settings.sched_stop = ""
        self.mgr.queue_running = False
        self.mgr._check_schedule()
        self.assertTrue(self.mgr.queue_running)
        self.assertIn(("schedule_start", None), self.drain())
        self.mgr.queue_running = False
        self.mgr._check_schedule()  # fires once per day only
        self.assertFalse(self.mgr.queue_running)

        self.settings.sched_start = ""
        self.settings.sched_stop = now.strftime("%H:%M")
        self.mgr.start_queue()
        self.mgr._check_schedule()
        self.assertFalse(self.mgr.queue_running)
        self.assertIn(("schedule_stop", None), self.drain())

    def test_scheduler_reads_the_windows_clock(self):
        from unittest import mock

        from downstream import winapi

        when = dt.datetime(2026, 3, 8, 9, 15, 30)  # a Sunday
        self.settings.sched_enabled = True
        self.settings.sched_days = [when.weekday()]
        self.settings.sched_start = "09:15"
        self.mgr.queue_running = False
        with mock.patch.object(winapi, "local_now", return_value=when):
            self.mgr._check_schedule()
        self.assertTrue(self.mgr.queue_running, "the time comes from Windows' clock, not Python's")

    def test_a_time_the_clock_jumps_over_still_fires(self):
        from downstream.engine.manager import schedule_due

        # Summer time starts: 01:59:59 is followed by 03:00:00, so 02:30 never shows on the clock.
        before = (dt.datetime(2026, 3, 8, 1, 59, 59), 100.0)
        after = dt.datetime(2026, 3, 8, 3, 0, 0)
        self.assertEqual(schedule_due("02:30", after, before, real=100.5), after.date())
        self.assertIsNone(schedule_due("02:30", after, before, real=100.0 + 3 * 3600),
                          "but a time missed while the computer slept isn't caught up")
        self.assertIsNone(schedule_due("04:00", after, before, real=100.5), "not one still to come")
        self.assertEqual(schedule_due("03:00", after, None), after.date(), "in its own minute, as always")
        self.assertIsNone(schedule_due("", after, before))
        self.assertIsNone(schedule_due("nonsense", after, before))

    def test_scheduler_respects_days(self):
        now = dt.datetime.now()
        self.settings.sched_enabled = True
        self.settings.sched_days = [(now.weekday() + 1) % 7]
        self.settings.sched_start = now.strftime("%H:%M")
        self.mgr.queue_running = False
        self.mgr._check_schedule()
        self.assertFalse(self.mgr.queue_running)

    def test_queue_finished_event(self):
        with FakeServer() as server:
            self.mgr.start()
            t = self.mgr.add(self.mgr.create_task(server.url("/file/20000/q.bin")))
            deadline = time.monotonic() + 15
            kinds = []
            while time.monotonic() < deadline and "queue_finished" not in kinds:
                kinds += [k for k, _ in self.drain()]
                time.sleep(0.1)
            self.assertEqual(t.status, Status.COMPLETED)
            self.assertIn("completed", kinds)
            self.assertIn("queue_finished", kinds)

    def test_several_queues(self):
        self.settings.max_concurrent = 5
        night = self.mgr.add_queue("Night", max_at_once=1)
        self.assertTrue(self.mgr.queue_is_running(night), "a new queue runs, as the main one does")
        with FakeServer() as server:
            slow = "/file/3000000/{}.bin?rate=400000"
            a = self.mgr.add(self.mgr.create_task(server.url(slow.format("a")), queue=night), "queue")
            b = self.mgr.add(self.mgr.create_task(server.url(slow.format("b")), queue=night), "queue")
            c = self.mgr.add(self.mgr.create_task(server.url(slow.format("c"))), "queue")
            self.assertEqual((self.mgr.queue_of(a), self.mgr.queue_of(c)), (night, ""))
            self.mgr._tick()
            self.assertTrue(a.is_running)
            self.assertFalse(b.is_running, "one at a time in Night")
            self.assertTrue(c.is_running, "the main queue goes on its own")
            self.mgr.stop_queue(night)
            deadline = time.monotonic() + 5
            while a.is_running and time.monotonic() < deadline:
                time.sleep(0.05)
            self.assertEqual(a.status, Status.QUEUED, "back in its queue")
            self.assertTrue(c.is_running, "stopping Night leaves the main queue alone")
            self.mgr._tick()
            self.assertFalse(a.is_running or b.is_running)
            self.mgr.save()
            again = DownloadManager(self.settings, Path(self.tmp) / "downloads.json")
            again.load()
            self.assertEqual(again.running_queues, set(), "Night stays stopped after a restart")
            self.assertEqual(again.get(b.id).queue, night)
            self.mgr.remove_queue(night)
            self.assertEqual((b.queue, self.mgr.queue_of(b)), ("", ""), "its downloads go to the main queue")
            self.assertEqual(self.mgr.queue_name(night), "Main queue")

    def test_a_queue_with_its_own_schedule(self):
        from unittest import mock

        from downstream import winapi

        when = dt.datetime(2026, 3, 8, 22, 0, 10)
        night = self.mgr.add_queue("Night")
        self.mgr.queue_settings(night).update(sched_enabled=True, start="22:00", stop="06:00", days=[when.weekday()])
        self.mgr.stop_queue(night)
        self.settings.validate()
        with mock.patch.object(winapi, "local_now", return_value=when):
            self.mgr._check_schedule()
        self.assertTrue(self.mgr.queue_is_running(night))
        self.assertIn(("schedule_start", {"queue": night, "name": "Night"}), self.drain())
        self.assertTrue(self.mgr.queue_running, "the main queue's own schedule is separate")

    def test_speed_limits_by_time_of_day(self):
        from unittest import mock

        from downstream import winapi

        s = self.settings
        s.speed_rules = [{"days": [0, 1, 2, 3, 4], "start": "09:00", "end": "17:00", "limit": 100_000},
                         {"days": [5], "start": "22:00", "end": "06:00", "limit": 0},
                         {"days": [0], "start": "25:00", "end": "26:00", "limit": 5}]
        s.validate()
        self.assertEqual(len(s.speed_rules), 2, "a rule with times that can't be read is dropped")
        monday = dt.datetime(2026, 11, 23, 10, 0)
        self.assertEqual(s.speed_rule_at(monday)["limit"], 100_000)
        self.assertIsNone(s.speed_rule_at(monday.replace(hour=17)), "up to the end time, not including it")
        self.assertIsNone(s.speed_rule_at(dt.datetime(2026, 11, 28, 10, 0)), "not on other days")
        self.assertEqual(s.speed_rule_at(dt.datetime(2026, 11, 28, 23, 0))["limit"], 0, "Saturday evening")
        self.assertEqual(s.speed_rule_at(dt.datetime(2026, 11, 29, 3, 0))["limit"], 0, "...into Sunday morning")
        self.assertIsNone(s.speed_rule_at(dt.datetime(2026, 11, 29, 23, 0)), "but not Sunday evening")
        s.global_speed_limit = 0
        with mock.patch.object(winapi, "local_now", return_value=monday):
            self.mgr._tick()
        self.assertEqual((self.mgr.global_limiter.rate, self.mgr.speed_rule["limit"]), (100_000, 100_000))
        with mock.patch.object(winapi, "local_now", return_value=monday.replace(hour=18)):
            self.mgr._tick()
        self.assertEqual(self.mgr.global_limiter.rate, 0, "back to the usual limit")
        self.assertIsNone(self.mgr.speed_rule)

    def test_usage_is_counted_and_kept(self):
        from downstream import winapi
        from downstream.engine.usage import Usage

        with FakeServer() as server:
            self.mgr.start()
            t = self.mgr.add(self.mgr.create_task(server.url("/file/300000/u.bin")))
            deadline = time.monotonic() + 15
            while t.status != Status.COMPLETED and time.monotonic() < deadline:
                time.sleep(0.05)
            time.sleep(0.8)  # the next look counts the last of it
            today = winapi.local_now().date()
            self.assertEqual(self.mgr.usage.on(today), (300000, 1))
            self.mgr.save()
            self.assertEqual(Usage(Path(self.tmp) / "usage.json").on(today), (300000, 1), "kept in usage.json")

    def test_the_data_cap_holds_the_queue_until_the_next_period(self):
        from unittest import mock

        from downstream import winapi

        s = self.settings
        s.cap_enabled, s.cap_bytes, s.cap_period = True, 1024 ** 2, "day"
        today = winapi.local_now().date()
        with FakeServer() as server:
            self.mgr.start()
            running = self.mgr.add(self.mgr.create_task(server.url("/file/4000000/r.bin?rate=700000")))
            deadline = time.monotonic() + 15
            while not self.mgr.capped and time.monotonic() < deadline:
                time.sleep(0.05)
            self.assertTrue(self.mgr.capped, "past 1 MB today")
            while running.is_running and time.monotonic() < deadline:
                time.sleep(0.05)
            self.assertEqual(running.status, Status.QUEUED, "back in the queue, not failed")
            self.assertIn(("cap_reached", None), self.drain())
            waiting = self.mgr.add(self.mgr.create_task(server.url("/file/1000/w.bin")), "queue")
            time.sleep(1.0)
            self.assertFalse(waiting.is_running or waiting.status == Status.COMPLETED, "the queue waits")
            used, cap, period, until = self.mgr.cap_status()
            self.assertGreaterEqual(used, cap)
            self.assertEqual((period, until), ("day", today + dt.timedelta(days=1)))
            self.mgr.resume(waiting)  # by hand: it goes anyway
            deadline = time.monotonic() + 10
            while waiting.status != Status.COMPLETED and time.monotonic() < deadline:
                time.sleep(0.05)
            self.assertEqual(waiting.status, Status.COMPLETED)
            self.mgr.close()
            tomorrow = dt.datetime.combine(today + dt.timedelta(days=1), dt.time(0, 1))
            with mock.patch.object(winapi, "local_now", return_value=tomorrow):
                self.mgr._check_cap(tomorrow.date(), [])
            self.assertFalse(self.mgr.capped, "a new day")
            self.assertIn(("cap_lifted", None), self.drain())

    def test_unknown_status_in_state_file(self):
        data = DownloadTask("https://x.org/a", self.tmp, "a").to_dict()
        data["status"] = "exploded"
        t = DownloadTask.from_dict(data)
        self.assertEqual(t.status, Status.PAUSED)


if __name__ == "__main__":
    unittest.main()
