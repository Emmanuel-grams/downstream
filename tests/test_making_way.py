"""Checksums sites publish, trying failed downloads again later, priorities, and making way for other programs."""

import time
import unittest
from unittest import mock

from downstream import power
from downstream.engine import Status, sums
from downstream.engine import manager as manager_module
from downstream.engine.errors import DownloadError
from downstream.engine.task import DownloadTask
from downstream.ui import customize, dialogs, widgets
from downstream.ui.main_window import COLUMNS

from . import test_looks
from .fake_server import payload
from .test_engine import sha
from .test_everyday import Everyday

A, B = "a" * 64, "b" * 64


class SumsTests(unittest.TestCase):
    def test_reading_them(self):
        text = (f"{A}  one.zip\n{B.upper()} *dir/two.zip\nSHA256 (three.zip) = {A}\n# a comment\n{'c' * 63}  short.zip\n"
                f"-----BEGIN PGP SIGNED MESSAGE-----\n{'d' * 40}  sha1.zip\n{B}\n")
        self.assertEqual(sums.parse(text), ({"one.zip": A, "two.zip": B, "three.zip": A}, [B]))
        self.assertEqual(sums.parse("<html>404</html>"), ({}, []))

    def find(self, url: str, texts: dict[str, str], names=()):
        asked = []

        def get(address, *_):
            asked.append(address)
            return texts.get(address, "")

        finder = sums.Finder()
        with mock.patch.object(finder, "_get", get):
            return finder.find(url, set(names), {}, None, None), asked, finder

    def test_where_it_looks(self):
        url = "https://example.com/d/one%20a.zip"
        own, listed = url + ".sha256", "https://example.com/d/SHA256SUMS"
        for texts, found in (({own: A + "\n"}, (A, own)), ({own: f"{A}  one a.zip"}, (A, own)),
                             ({own: f"{A}  renamed.zip"}, (A, own)), ({listed: f"{B}  x\n{A}  one a.zip"}, (A, listed)),
                             ({own: f"{A}\n{B}", listed: f"{B}  other.zip"}, ("", "")), ({}, ("", ""))):
            (got, _, _) = self.find(url, texts)
            self.assertEqual(got, found, texts)

    def test_where_it_does_not(self):
        for url in ("http://example.com/a.zip", "https://example.com/a.zip?token=secret", "https://example.com/d/",
                    "ftp://example.com/a.zip"):
            got, asked, _ = self.find(url, {url + ".sha256": A})
            self.assertEqual((got, asked), (("", ""), []))

    def test_a_folder_is_asked_once(self):
        finder, asked = sums.Finder(), []
        with mock.patch.object(finder, "_get", lambda u, *_: asked.append(u) or (f"{A}  a.zip\n{B}  b.zip" if "SUMS" in u else "")):
            self.assertEqual(finder.find("https://e.com/d/a.zip", set(), {}, None, None)[0], A)
            self.assertEqual(finder.find("https://e.com/d/b.zip", set(), {}, None, None)[0], B)
        self.assertEqual([u.rsplit("/", 1)[1] for u in asked], ["a.zip.sha256", "SHA256SUMS", "b.zip.sha256"])

    def test_nothing_that_goes_wrong_matters(self):
        with mock.patch.object(sums.http, "open_stream", side_effect=DownloadError("no")):
            self.assertEqual(sums.Finder().find("https://e.com/a.zip", set(), {}, None, None), ("", ""))


class FoundTests(Everyday):
    SIZE = 1_200_000

    def get(self, value: str, name: str, **kw):
        with mock.patch.object(self.mgr.sums, "find", return_value=(value, "https://e.com/x.sha256")) as find:
            task = self.download(f"/file/{self.SIZE}/{name}", **kw)
        return task, find

    def test_it_is_checked_with_it(self):
        task, _ = self.get(sha(payload(self.SIZE)), "good.bin")
        self.assertDownloaded(task, payload(self.SIZE))
        self.assertTrue(task.checksum_ok)
        self.assertTrue(any("The site publishes its SHA-256" in line for _, line in task.log_lines))

    def test_one_that_differs_fails(self):
        task, _ = self.get(A, "bad.bin")
        self.assertEqual(task.status, Status.FAILED)
        self.assertIn("the one the site publishes is aaaaaaaaaaaa", task.error)

    def test_when_it_is_not_looked_for(self):
        task, find = self.get(A, "own.bin", checksum_type="sha256", checksum_value=sha(payload(self.SIZE)))
        self.assertTrue(task.checksum_ok)
        self.assertFalse(find.called)  # (one that's given counts)
        self.settings.find_checksums = False
        task, find = self.get(A, "off.bin")
        self.assertEqual((task.status, find.called), (Status.COMPLETED, False))


class LaterTests(Everyday):
    def fail_one(self, problem: str, **settings):
        for k, v in settings.items():
            setattr(self.settings, k, v)
        self.mgr.stop_queue()
        t = self.add("/file/30000/later.bin", "paused")
        t.status, t.error, t.problem, t.failed_at = Status.FAILED, "It failed", problem, time.time()
        return t

    def test_it_is_off_unless_chosen(self):
        t = self.fail_one("network")
        t.failed_at -= 1e6
        time.sleep(0.5)
        self.assertEqual((t.status, self.mgr.retries_at(t)), (Status.FAILED, 0.0))

    def test_after_the_time_it_tries_again(self):
        t = self.fail_one("network", retry_later=15)
        self.assertAlmostEqual(self.mgr.retries_at(t), t.failed_at + 900, delta=1)
        time.sleep(0.4)
        self.assertEqual(t.status, Status.FAILED)
        t.failed_at -= 901
        self.until(lambda: t.status == Status.COMPLETED and not t.is_running)  # (its thread has a word to say after that)
        self.assertFalse(self.mgr.queue_running)
        self.assertEqual(t.later_tries, 0)

    def test_what_will_not_get_better_is_left_alone(self):
        for problem in ("page", "denied", ""):
            t = self.fail_one(problem, retry_later=15)
            self.assertEqual(self.mgr.retries_at(t), 0.0, problem)
        t = self.fail_one("busy")
        t.later_tries = manager_module.LATER_TRIES
        self.assertEqual(self.mgr.retries_at(t), 0.0)

    def test_it_is_said_once(self):
        self.settings.retry_later, self.settings.max_retries, self.settings.timeout = 15, 0, 1
        self.mgr.stop_queue()
        said = []
        with mock.patch.object(self.mgr, "emit", lambda kind, *a: said.append(kind)):
            t = self.add("/status/503", "now")
            self.until(lambda: t.status == Status.FAILED and not t.is_running)
            self.assertGreater(self.mgr.retries_at(t), time.time())
            t.failed_at -= 1000
            self.until(lambda: t.later_tries == 1 and t.status == Status.FAILED and not t.is_running and t.failed_at > time.time() - 60)
        self.assertEqual(said.count("failed"), 1)


class PriorityTests(Everyday):
    def test_the_higher_ones_go_first(self):
        self.mgr.stop_queue()
        self.settings.max_concurrent = 1
        tasks = [self.add(f"/file/20000/p{i}.bin") for i in range(4)]
        self.mgr.set_priority([tasks[2]], 1)
        self.mgr.set_priority([tasks[0]], -5)
        started = []
        start = self.mgr._start
        with mock.patch.object(self.mgr, "_start", lambda t: (started.append(t), start(t))):
            self.mgr.start_queue()
            self.until(lambda: all(t.status == Status.COMPLETED for t in tasks))
        self.assertEqual([tasks.index(t) for t in started], [2, 1, 3, 0])
        self.assertEqual([t.priority for t in tasks], [-1, 0, 1, 0])

    def test_it_is_kept(self):
        t = self.add("/file/20000/k.bin", "paused")
        self.mgr.set_priority([t], 1)
        self.assertEqual(DownloadTask.from_dict(t.to_dict()).priority, 1)
        for odd in (7, "x", True, None):
            self.assertEqual(DownloadTask.from_dict({**t.to_dict(), "priority": odd}).priority, 0)

    def test_the_lower_ones_leave_it_the_speed(self):
        fast, slow = (DownloadTask("http://e.com/" + n, self.tmp, n) for n in "ab")
        for t, p, speed in ((fast, 1, 4e6), (slow, 0, 4e6)):
            t.priority, t.status, t.speed = p, Status.DOWNLOADING, speed
        self.mgr.close()  # (it would look itself)
        self.mgr.total_speed_seen = 8e6
        with mock.patch.object(self.mgr.network, "speed", 8e6):
            self.mgr._share([fast, slow])
            self.assertEqual(fast.limiter.rate, 0)
            self.assertAlmostEqual(slow.limiter.rate, 3.4e6, delta=2e4)  # what the other doesn't use
            slow.set_speed_limit(1_000_000)  # (its own limit still counts)
            self.assertEqual(slow.limiter.rate, 1_000_000)
            slow.set_speed_limit(0)
            fast.speed = 7.9e6
            self.mgr._share([fast, slow])
            self.assertAlmostEqual(slow.limiter.rate, 1.6e6, delta=2e4)  # (never nothing)
            fast.status = Status.COMPLETED
            self.mgr._share([fast, slow])
            self.assertEqual(slow.limiter.rate, 0)


class YieldTests(Everyday):
    def setUp(self):
        super().setUp()
        self.mgr.stop_queue()
        self.busy = mock.patch.object(manager_module.winapi, "busy_screen", return_value=False).start()
        self.addCleanup(mock.patch.stopall)
        mock.patch.object(manager_module, "YIELD_EVERY", 0.0).start()

    def test_something_full_screen(self):
        s = self.settings
        s.yield_screen, s.yield_speed = True, 300_000
        t = self.add("/file/3000000/y.bin?rate=100000", "now", connections=1)
        self.until(lambda: t.downloaded)
        self.assertEqual((self.mgr.yielding, self.mgr.global_limiter.rate), ("", 0))
        self.busy.return_value = True
        self.until(lambda: self.mgr.yielding == "screen")
        self.until(lambda: self.mgr.global_limiter.rate == 300_000)
        s.global_speed_limit = 200_000  # (a lower one counts)
        self.until(lambda: self.mgr.global_limiter.rate == 200_000)
        self.busy.return_value = False
        self.until(lambda: not self.mgr.yielding and self.mgr.global_limiter.rate == 200_000)
        s.global_speed_limit = 0
        self.until(lambda: self.mgr.global_limiter.rate == 0)
        self.busy.return_value = True
        self.until(lambda: self.mgr.yielding)
        s.yield_screen = False
        self.until(lambda: not self.mgr.yielding and self.mgr.global_limiter.rate == 0)

    def test_other_programs(self):
        m, s = self.mgr, self.settings
        m.close()  # (by hand, below)
        s.yield_others, s.yield_speed = True, 100_000
        t = DownloadTask("http://e.com/a", self.tmp, "a")
        m.tasks.append(t)
        clock, everything = [1000.0], [2 ** 32 - 500_000]

        def step(ours: int, others: int):
            clock[0] += 2
            t.received += ours * 2
            everything[0] += round(ours * 2 * 1.05) + others * 2
            with mock.patch.object(manager_module.time, "monotonic", lambda: clock[0]), \
                    mock.patch.object(power, "received", lambda: everything[0] % 2 ** 32):
                m._check_yield([t])

        for _ in range(6):  # its own downloads aren't other programs'
            step(5_000_000, 0)
        self.assertEqual(m.yielding, "")
        for _ in range(4):
            step(5_000_000, 2_000_000)
        self.assertEqual(m.yielding, "others")
        for _ in range(8):  # a page being read, meanwhile
            step(100_000, 20_000)
        self.assertEqual(m.yielding, "others")
        for _ in range(8):
            step(100_000, 20_000)
        self.assertEqual(m.yielding, "")
        with mock.patch.object(power, "received", lambda: None):  # (it can't be told)
            m._check_yield([t])
        m._check_yield([])
        self.assertEqual((m.yielding, m._others), ("", []))

    def test_what_windows_says(self):
        n = power.received()
        self.assertTrue(n is None or 0 <= n < 2 ** 32)


class WindowTests(test_looks.WindowTests):
    def setUp(self):
        super().setUp()
        real = widgets.Dialog.show
        patch = mock.patch.object(widgets.Dialog, "show", lambda d, focus=None, wait=None: real(d, focus, False))
        patch.start()
        self.addCleanup(patch.stop)

    def test_the_window_for_it(self):
        for look in ("modernized", "legacy"):
            app = self.make(look=look)
            d = dialogs.SettingsDialog(app)
            m = customize.MeanwhileDialog(d, app.theme, d.meanwhile)
            self.pump(0.1)
            self.assertLessEqual(m.winfo_reqwidth(), m.winfo_screenwidth())
            m.mine["yield_speed"].set("nonsense")
            with mock.patch.object(customize, "show_message") as said:
                m._ok()
            self.assertTrue(said.called and m.winfo_exists())
            m.mine["yield_speed"].set("500 KB/s")
            m.mine["yield_screen"].set(True)
            m._ok()
            d._save()
            self.assertEqual((app.settings.yield_screen, app.settings.yield_speed, app.settings.yield_others), (True, 512_000, False))
            app.quit()
            self.app = None

    def test_trying_again_later_is_kept(self):
        app = self.make()
        d = dialogs.SettingsDialog(app)
        self.assertEqual(d.own["retry_later"][0].get(), customize.RETRIES[0])
        d.own["retry_later"][0].set(customize.RETRIES[60])
        d.v["find_checksums"].set(False)
        d.v["test_archives"].set(True)
        d._save()
        s = app.settings
        self.assertEqual((s.retry_later, s.find_checksums, s.test_archives), (60, False, True))

    def test_in_the_list(self):
        for look in ("modernized", "legacy"):
            app = self.make(look=look)
            a, b = self.add_tasks(2)
            app.manager.set_priority([a], 1)
            app.refresh()
            self.pump(0.2)
            i = [c[0] for c in COLUMNS].index("priority")
            self.assertEqual([app.tree.item(t.id, "values")[i] for t in (a, b)], ["High", ""])
            b.status, b.error, b.problem, b.failed_at = Status.FAILED, "The site is busy", "busy", time.time()
            self.assertEqual(app.status_text(b), "Failed · The site is busy")
            app.settings.retry_later = 30
            self.assertIn("Failed · The site is busy · tries again ", app.status_text(b))
            app.quit()
            self.app = None


for name in [n for n in dir(WindowTests) if n.startswith("test_")]:  # (the others run in test_looks)
    if name not in WindowTests.__dict__:
        setattr(WindowTests, name, None)


if __name__ == "__main__":
    unittest.main()
