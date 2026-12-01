import hashlib
import os
import shutil
import tempfile
import time
import unittest
import urllib.parse
from pathlib import Path

from downstream.config import Settings
from downstream.engine import DownloadManager, Status
from tests.fake_server import FakeServer, payload, with_head

TERMINAL = (Status.COMPLETED, Status.FAILED, Status.PAUSED)


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def file_sha(path: str) -> str:
    with open(path, "rb") as f:
        return sha(f.read())


class EngineTestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = FakeServer()
        cls.server.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.stop()

    def setUp(self):
        from downstream.engine import http as http_module

        http_module.POOL.close_all()  # no connections kept from other tests (to servers since stopped)
        self.tmp = tempfile.mkdtemp(prefix="ds-test-")
        self.state = Path(self.tmp) / "downloads.json"
        self.settings = self.make_settings()
        self.mgr = self.make_manager()

    def tearDown(self):
        self.mgr.close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def make_settings(self, **overrides) -> Settings:
        s = Settings(
            download_dir=os.path.join(self.tmp, "dl"),
            category_subfolders=False,
            min_segment_kb=64,
            retry_delay=0.2,
            timeout=5,
            max_retries=4,
            proxy_mode="none",
        )
        for k, v in overrides.items():
            setattr(s, k, v)
        return s

    def make_manager(self) -> DownloadManager:
        mgr = DownloadManager(self.settings, self.state)
        mgr.load()
        mgr.start()
        return mgr

    def download(self, path: str, timeout: float = 30, mode: str = "now", **kw):
        task = self.mgr.create_task(self.server.url(path), **kw)
        self.mgr.add(task, mode)
        self.wait(task, timeout)
        return task

    def wait(self, task, timeout=30, statuses=TERMINAL):
        deadline = time.monotonic() + timeout
        time.sleep(0.1)
        while time.monotonic() < deadline:
            if task.status in statuses and not task.is_running and not task.force_start:
                return
            time.sleep(0.05)
        self.fail(f"Timed out; status={task.status} error={task.error} log={list(task.log_lines)[-5:]}")

    def assertDownloaded(self, task, data: bytes):
        self.assertEqual(task.status, Status.COMPLETED, f"{task.error} {list(task.log_lines)[-6:]}")
        self.assertTrue(os.path.exists(task.path), task.path)
        self.assertFalse(os.path.exists(task.part_path))
        self.assertEqual(os.path.getsize(task.path), len(data))
        self.assertEqual(file_sha(task.path), sha(data))


class DownloadTests(EngineTestCase):
    def test_segmented_download(self):
        data = payload(3_000_000)
        task = self.download("/file/3000000/movie.mp4", connections=8)
        self.assertDownloaded(task, data)
        self.assertTrue(task.resumable)
        self.assertGreaterEqual(len(task.segments), 8)
        self.assertEqual(task.filename, "movie.mp4")
        self.assertEqual(task.category, "Video")

    def test_server_without_range_support(self):
        data = payload(500_000)
        task = self.download("/file/500000/a.bin?norange=1")
        self.assertDownloaded(task, data)
        self.assertFalse(task.resumable)
        self.assertEqual(len(task.segments), 1)

    def asked(self, name: str) -> list[str | None]:
        """The ranges asked for a file, in order (None: asked for without one)."""
        return [headers.get("range") for path, headers in self.server.httpd.seen if f"/{name}?" in path]

    def test_a_server_that_sends_one_byte_for_a_range(self):
        data = payload(400_000, seed=21)
        task = self.download("/file/400000/onebyte.bin?seed=21&onebyte=1", timeout=15)
        self.assertDownloaded(task, data)
        self.assertFalse(task.resumable)
        self.assertEqual(self.asked("onebyte.bin"), ["bytes=0-", None])  # (and not eight times over)
        self.mgr.redownload(task)  # the next time, it may know better
        time.sleep(0.3)
        self.wait(task)
        self.assertDownloaded(task, data)
        self.assertEqual(self.asked("onebyte.bin"), ["bytes=0-", None] * 2)

    def test_cut_off_where_it_cannot_resume(self):
        self.settings.retry_delay = 1.0
        data = payload(500_000, seed=22)
        start = time.monotonic()
        task = self.download("/file/500000/cut.bin?seed=22&norange=1&drop=200000", timeout=15)
        self.assertDownloaded(task, data)
        self.assertEqual(self.asked("cut.bin"), ["bytes=0-", None])
        self.assertLess(time.monotonic() - start, 1.9)  # (it waits once before starting over, not twice)
        self.assertTrue(any("closed before the data was complete. The site can't resume, so it starts over. "
                            "Retrying" in line for _, line in task.log_lines), list(task.log_lines))

    def test_a_site_that_always_hangs_up(self):
        self.settings.max_retries = 2
        task = self.download("/file/400000/always.bin?seed=24&norange=1&flaky=1", timeout=15)
        self.assertEqual(task.status, Status.FAILED)
        self.assertIn("gave up after 2 retries", task.error)
        task = self.mgr.create_task(self.server.url("/file/400000/mid.bin?norange=1&drop=100000&seed=25"))
        self.settings.retry_delay = 30
        self.mgr.add(task, "now")
        deadline = time.monotonic() + 10
        while task.retry_at is None and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertEqual((task.problem, task.resumable), ("cut", False))
        self.mgr.pause(task)

    def test_what_stopping_would_lose(self):
        for name, options, loses in (("no", "norange=1&", True), ("yes", "", False)):
            task = self.mgr.create_task(self.server.url(f"/file/2000000/{name}.bin?{options}seed=26&rate=400000"),
                                        connections=1)
            self.assertEqual(task.lost_if_stopped, 0, "not started")
            self.mgr.add(task, "now")
            deadline = time.monotonic() + 10
            while task.downloaded < 200_000 and time.monotonic() < deadline:
                time.sleep(0.02)
            self.assertEqual(task.lost_if_stopped > 100_000, loses)
            self.mgr.pause(task)
            self.assertEqual(task.lost_if_stopped, 0, "already stopping")
            self.wait(task)
            self.assertEqual((task.status, task.lost_if_stopped), (Status.PAUSED, 0))
        task = self.download("/file/5000/done.bin?norange=1")
        self.assertEqual((task.resumable, task.lost_if_stopped), (False, 0), "it's complete")

    def test_the_servers_date(self):
        task = self.download("/file/5000/dated.bin")
        self.assertEqual(int(os.path.getmtime(task.path)), 1_445_412_480, "21 October 2015, as the server said")
        self.settings.preserve_timestamp = False
        self.assertGreater(os.path.getmtime(self.download("/file/5000/new.bin").path), 1_700_000_000)

    def test_reserving_space_writes_nothing(self):
        # (truncate() would write all of it: 5 GB of zeros, with the server's connection waiting)
        task = self.mgr.create_task(self.server.url("/file/10/big.bin"))
        os.makedirs(task.folder, exist_ok=True)
        task.size, task.resumable = 5 * 1024 ** 3, True
        start = time.perf_counter()
        task._open_file(create=True)
        self.addCleanup(task._close_file)
        self.assertLess(time.perf_counter() - start, 1.0)
        self.assertEqual(os.fstat(task._file.fileno()).st_size, 5 * 1024 ** 3)
        if os.name == "nt":
            from ctypes import c_wchar_p, windll, wintypes

            windll.kernel32.GetCompressedFileSizeW.restype = wintypes.DWORD
            on_disk = windll.kernel32.GetCompressedFileSizeW(c_wchar_p(task.part_path), None)
            self.assertLess(on_disk, 10 * 1024 ** 2)

    def test_unknown_length(self):
        data = payload(300_000)
        task = self.download("/file/300000/s.bin?norange=1&nolength=1")
        self.assertDownloaded(task, data)
        self.assertEqual(task.size, 300_000)

    def test_empty_file(self):
        task = self.download("/file/0/empty.txt")
        self.assertDownloaded(task, b"")

    def test_redirect_and_content_disposition(self):
        target = "/file/1000/x?" + urllib.parse.urlencode({"cd": 'attachment; filename="report final.pdf"'})
        task = self.download("/redirect?" + urllib.parse.urlencode({"to": target}))
        self.assertDownloaded(task, payload(1000))
        self.assertEqual(task.filename, "report final.pdf")
        self.assertEqual(task.category, "Documents")

    def test_extension_from_content_type(self):
        # The real case: a file host link ending in an id, no Content-Disposition, a 7-Zip content type.
        task = self.download("/file/50000/d/aiij69viodlj?ctype=application/x-7z-compressed")
        self.assertDownloaded(task, payload(50000))
        self.assertEqual(task.filename, "aiij69viodlj.7z")
        self.assertEqual(task.category, "Compressed")

    def test_extension_from_file_contents(self):
        head = "377abcaf271c0004"
        task = self.download(f"/file/50000/d/aiij69viodlj?head={head}")  # application/octet-stream
        self.assertDownloaded(task, with_head(payload(50000), head))
        self.assertEqual(task.filename, "aiij69viodlj.7z")
        self.assertTrue(any("saved as aiij69viodlj.7z" in m for _, m in task.log_lines))

    def test_script_name_replaced_by_real_type(self):
        task = self.download("/file/3000/get.php?head=504b0304")
        self.assertEqual(task.filename, "get.zip")

    def test_unknown_type_keeps_name(self):
        task = self.download("/file/3000/d/blob")
        self.assertDownloaded(task, payload(3000))
        self.assertEqual(task.filename, "blob")

    def test_name_chosen_by_user_wins(self):
        target = "/file/1000/x?" + urllib.parse.urlencode({"cd": 'attachment; filename="server.pdf"'})
        task = self.download(target, filename="mine.pdf")
        self.assertDownloaded(task, payload(1000))
        self.assertEqual(task.filename, "mine.pdf")

    def test_existing_file_is_not_overwritten(self):
        folder = self.settings.download_dir
        os.makedirs(folder, exist_ok=True)
        with open(os.path.join(folder, "data.bin"), "wb") as f:
            f.write(b"keep me")
        task = self.download("/file/2000/data.bin")
        self.assertDownloaded(task, payload(2000))
        self.assertEqual(task.filename, "data (1).bin")
        with open(os.path.join(folder, "data.bin"), "rb") as f:
            self.assertEqual(f.read(), b"keep me")

    def test_a_web_page_instead_of_the_file(self):
        self.server.httpd.pages["/html/game.7z"] = "\n <!doctype html><title>Please wait</title>"
        task = self.download("/html/game.7z")
        self.assertEqual((task.status, task.problem), (Status.FAILED, "page"))
        self.assertEqual(task.error, "The site sent a web page instead of the file")
        self.assertFalse(os.path.exists(task.part_path), "nothing of it is kept")
        self.assertFalse(any("Retrying" in m for _, m in task.log_lines), "trying again wouldn't help")
        # a page that's meant to be one is downloaded, and so is a file the server has the wrong type for
        for name in ("page.html", "readme.txt", "www.example.org", "Python_3.12", "get.php"):
            self.server.httpd.pages[f"/html/{name}"] = "<html>hello</html>"
            self.assertEqual(self.download(f"/html/{name}").status, Status.COMPLETED, name)
        task = self.download("/file/50000/wrong.zip?seed=71&ctype=text/html&head=504b0304")
        self.assertDownloaded(task, with_head(payload(50_000, seed=71), "504b0304"))

    def test_a_page_never_replaces_what_is_downloaded(self):
        data = payload(2_000_000, seed=72)
        self.server.httpd.pages["/html/e.zip"] = "<html>This link has expired</html>"
        task = self.mgr.create_task(self.server.url("/file/2000000/e.zip?seed=72&rate=300000"), connections=2)
        self.mgr.add(task, "now")
        deadline = time.monotonic() + 10
        while task.downloaded < 200_000 and time.monotonic() < deadline:
            time.sleep(0.02)
        self.mgr.pause(task)
        self.wait(task)
        got, url, size = task.downloaded, task.url, os.path.getsize(task.part_path)
        task.url = self.server.url("/html/e.zip")
        self.mgr.resume(task)
        self.wait(task)
        self.assertEqual((task.status, task.problem), (Status.FAILED, "page"))
        self.assertEqual((task.downloaded, os.path.getsize(task.part_path)), (got, size), "it's all still there")
        self.mgr.close()  # (and what went wrong is remembered)
        self.mgr = self.make_manager()
        task = self.mgr.tasks[0]
        self.assertEqual((task.status, task.problem, task.error),
                         (Status.FAILED, "page", "The site sent a web page instead of the file"))
        task.url = url.replace("&rate=300000", "")
        self.mgr.resume(task)
        self.wait(task)
        self.assertDownloaded(task, data)
        self.assertFalse(any("Starting over" in m for _, m in task.log_lines))
        self.assertEqual((task.error, task.problem), ("", ""))

    def test_why_it_is_trying_again(self):
        self.settings.retry_delay, self.settings.max_retries = 0.3, 1
        for status, text, problem in ((503, "The site is busy or limits downloads (503)", "busy"),
                                      (429, "The site says there were too many requests (429)", "busy"),
                                      (502, "The site's server has a problem (502)", "server"),
                                      (522, "The site's server isn't answering (522)", "server")):
            with self.subTest(status):
                task = self.mgr.create_task(self.server.url(f"/status/{status}"))
                self.mgr.add(task, "now")
                deadline = time.monotonic() + 5
                while task.retry_at is None and time.monotonic() < deadline:
                    time.sleep(0.01)
                self.assertEqual((task.error, task.problem, task.attempt), (text, problem, 1))
                self.wait(task)
                self.assertEqual(task.error, f"{text} (gave up after 1 retry)")
        task = self.download("/status/403")
        self.assertEqual((task.status, task.problem), (Status.FAILED, "denied"))
        task = self.mgr.create_task("http://127.0.0.1:9/nothing-there.zip")
        self.mgr.add(task, "now")
        self.wait(task, 30)
        self.assertIn(task.problem, ("reset", "network"))

    def test_flaky_connections(self):
        data = payload(2_000_000, seed=7)
        task = self.download("/file/2000000/f.bin?seed=7&flaky=0.03", timeout=60, connections=4)
        self.assertDownloaded(task, data)

    def test_server_connection_cap(self):
        data = payload(3_000_000, seed=3)
        task = self.download("/file/3000000/c.bin?seed=3&maxconn=2&rate=1500000", timeout=60, connections=8)
        self.assertDownloaded(task, data)
        self.assertTrue(any("continuing with" in m for _, m in task.log_lines))

    def test_stalled_connection_is_replaced(self):
        self.settings.timeout = 30  # the socket timeout alone would take 30 s
        data = payload(400_000, seed=21)
        start = time.monotonic()
        task = self.download("/file/400000/h.bin?seed=21&hang=200000", timeout=25, connections=1)
        self.assertDownloaded(task, data)
        self.assertLess(time.monotonic() - start, 20)
        self.assertTrue(any("received nothing" in m for _, m in task.log_lines))

    def test_a_silent_connection_is_replaced_sooner_while_others_flow(self):
        self.settings.timeout = 30  # alone, a silent connection is given 10 s
        data = payload(4_000_000, seed=23)  # 4 s for each of the others: still going when one goes quiet
        start = time.monotonic()
        task = self.download("/file/4000000/q.bin?seed=23&hang=100000&rate=250000", timeout=30, connections=4)
        self.assertDownloaded(task, data)
        self.assertLess(time.monotonic() - start, 9)
        self.assertTrue(any("received nothing for 3s" in m for _, m in task.log_lines), list(task.log_lines))

    def test_moved_to_a_folder_when_done(self):
        from downstream.engine.task import DownloadTask

        target = os.path.join(self.tmp, "sorted")
        task = self.download("/file/40000/m.bin?seed=41", when_done="move", when_done_target=target)
        self.assertDownloaded(task, payload(40000, seed=41))
        self.assertEqual(os.path.normcase(task.folder), os.path.normcase(target))
        self.assertFalse(os.path.exists(os.path.join(self.settings.download_dir, "m.bin")), "moved, not copied")
        if os.name == "nt":
            self.assertTrue(os.path.exists(task.path + ":Zone.Identifier"), "still marked as from the internet")
        again = self.download("/file/40000/m.bin?seed=42", when_done="move", when_done_target=target)
        self.assertEqual(again.filename, "m (1).bin", "never over another file")
        self.assertEqual(DownloadTask.from_dict(again.to_dict()).when_done_target, target, "kept in the list")
        blocker = os.path.join(self.tmp, "a-file")
        with open(blocker, "w"):
            pass
        bad = self.download("/file/1000/n.bin?seed=43", when_done="move", when_done_target=os.path.join(blocker, "x"))
        self.assertDownloaded(bad, payload(1000, seed=43))
        self.assertEqual(os.path.normcase(bad.folder), os.path.normcase(self.settings.download_dir), "left where it is")
        self.assertTrue(any("Could not move it" in m for _, m in bad.log_lines))
        events = []
        while not self.mgr.events.empty():
            events.append(self.mgr.events.get_nowait())
        self.assertIn(("move_failed", bad), events)

    def test_downloading_in_order_and_previewing(self):
        from unittest import mock

        from downstream.engine.task import DownloadTask

        data = payload(2_500_000, seed=61)
        with mock.patch.object(DownloadTask, "_chunk", lambda self: 256 * 1024):
            task = self.mgr.create_task(self.server.url("/file/2500000/clip.mp4?seed=61&rate=400000"), connections=3,
                                        sequential=True)
            self.mgr.add(task)
            deadline = time.monotonic() + 10
            while not task.can_preview() and time.monotonic() < deadline:
                time.sleep(0.05)
            self.assertTrue(task.can_preview(), "a video whose start is here")
            started = [i for i, s in enumerate(task.segments) if s.pos > s.start]
            self.assertEqual(started, list(range(len(started))), "taken in order, from the start")
            self.assertGreater(len(task.segments), 3, "in small pieces")
            link = task.make_preview()
            self.assertEqual(os.path.basename(link), ".preview clip.mp4")
            if os.name == "nt":
                import ctypes

                self.assertTrue(ctypes.windll.kernel32.GetFileAttributesW(link) & 0x2, "hidden")
            with open(link, "rb") as player:
                self.assertEqual(player.read(1000), data[:1000], "the same file, as it arrives")
            # A player that won't let the file be renamed while it has it open (some don't mind; some do).
            released = False
            real_replace = os.replace

            def replace(src, dst):
                if not released:
                    raise PermissionError(13, "The file is in use")
                return real_replace(src, dst)

            with mock.patch("downstream.engine.task.os.replace", replace):
                deadline = time.monotonic() + 20
                while not any("waiting for the preview" in m for _, m in task.log_lines) \
                        and time.monotonic() < deadline:
                    time.sleep(0.05)
                self.assertNotEqual(task.status, Status.COMPLETED, "finished, but waiting for the player")
                self.assertTrue(os.path.exists(task.part_path))
                released = True
                self.wait(task, 10)
            self.assertDownloaded(task, data)
            self.mgr.previews.tidy(force=True)
            self.assertFalse(os.path.exists(link), "the link goes once nothing has it open")

    def test_connections_are_kept_and_reused(self):
        from downstream.engine import http as http_module

        http_module.POOL.close_all()
        srv = self.server.httpd
        connections, requests = srv.connections, srv.requests
        for i in range(5):
            self.assertDownloaded(self.download(f"/file/20000/small{i}.bin?seed={i}"), payload(20000, seed=i))
        self.assertEqual(srv.requests - requests, 5)
        self.assertLessEqual(srv.connections - connections, 2, "the next file reuses the last one's connection")
        self.assertGreaterEqual(http_module.POOL.count(), 1, "and it's kept for the next")
        self.mgr.close()
        self.assertEqual(http_module.POOL.count(), 0, "closed when Downstream stops")

    def test_pause_is_quick_even_when_the_connection_is_silent(self):
        self.settings.timeout = 30
        task = self.mgr.create_task(self.server.url("/file/400000/p.bin?seed=22&hang=98304"), connections=1)
        self.mgr.add(task)
        deadline = time.monotonic() + 10
        while task.downloaded < 98304 and time.monotonic() < deadline:
            time.sleep(0.05)
        time.sleep(0.5)  # the server is now silent and the worker is blocked reading
        start = time.monotonic()
        self.mgr.pause(task)
        self.wait(task, timeout=10, statuses=(Status.PAUSED,))
        self.assertLess(time.monotonic() - start, 3)

    def test_not_found_fails_fast(self):
        start = time.monotonic()
        task = self.download("/status/404")
        self.assertEqual(task.status, Status.FAILED)
        self.assertIn("404", task.error)
        self.assertLess(time.monotonic() - start, 5)

    def test_server_error_retries_then_fails(self):
        self.settings.max_retries = 2
        task = self.download("/status/503", timeout=20)
        self.assertEqual(task.status, Status.FAILED)
        self.assertIn("gave up", task.error)

    def test_checksum(self):
        data = payload(50_000)
        good = self.download("/file/50000/good.bin", checksum_type="sha256", checksum_value=sha(data))
        self.assertDownloaded(good, data)
        self.assertTrue(good.checksum_ok)
        bad = self.download("/file/50000/bad.bin", checksum_type="md5", checksum_value="0" * 32)
        self.assertEqual(bad.status, Status.FAILED)
        self.assertIn("Checksum mismatch", bad.error)
        self.assertFalse(bad.checksum_ok)

    def test_speed_limit(self):
        start = time.monotonic()
        task = self.download("/file/600000/slow.bin", speed_limit=200_000, timeout=20)
        elapsed = time.monotonic() - start
        self.assertDownloaded(task, payload(600_000))
        self.assertGreater(elapsed, 2.3)

    def test_global_speed_limit(self):
        self.mgr.set_global_speed_limit(300_000)
        start = time.monotonic()
        a = self.mgr.add(self.mgr.create_task(self.server.url("/file/450000/g1.bin?seed=11")))
        b = self.mgr.add(self.mgr.create_task(self.server.url("/file/450000/g2.bin?seed=12")))
        self.wait(a)
        self.wait(b)
        self.assertGreater(time.monotonic() - start, 2.3)  # 900 KB shared at 300 KB/s
        self.assertDownloaded(a, payload(450_000, 11))
        self.assertDownloaded(b, payload(450_000, 12))

    def test_queue_respects_concurrency(self):
        self.settings.max_concurrent = 2
        tasks = [
            self.mgr.add(self.mgr.create_task(self.server.url(f"/file/400000/q{i}.bin?rate=400000&seed={i}")), "queue")
            for i in range(4)
        ]
        peak = 0
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline and not all(t.status == Status.COMPLETED for t in tasks):
            peak = max(peak, sum(t.is_running for t in tasks))
            time.sleep(0.05)
        self.assertEqual(peak, 2)
        for i, t in enumerate(tasks):
            self.assertDownloaded(t, payload(400_000, i))

    def test_stopped_queue_holds_queued_downloads(self):
        self.mgr.stop_queue()
        task = self.mgr.add(self.mgr.create_task(self.server.url("/file/1000/later.bin")), "queue")
        time.sleep(1.2)
        self.assertEqual(task.status, Status.QUEUED)
        self.assertFalse(task.is_running)
        self.mgr.start_queue()
        self.wait(task)
        self.assertDownloaded(task, payload(1000))


@unittest.skipUnless(os.name == "nt", "Windows' certificate stores")
class CertificateTests(unittest.TestCase):
    """Old certificates left in Windows' stores made sites with good ones fail."""

    def setUp(self):
        import ssl

        from downstream.engine import http

        self.http, self.ssl = http, ssl
        self.stored = [der for store in ("CA", "ROOT") for der, kind, _ in ssl.enum_certificates(store)
                       if kind == "x509_asn"]

    def test_when_a_certificate_ends(self):
        read = 0
        for der in set(self.stored):
            ctx = self.ssl.SSLContext(self.ssl.PROTOCOL_TLS_CLIENT)
            try:
                ctx.load_verify_locations(cadata=der)
                (known,) = ctx.get_ca_certs()
            except (self.ssl.SSLError, ValueError):
                continue
            self.assertEqual(self.http.valid_until(der), self.ssl.cert_time_to_seconds(known["notAfter"]),
                             known["subject"])
            read += 1
        self.assertGreater(read, 10)

    def test_what_cannot_be_read(self):
        der = self.stored[0]
        for bad in (b"", b"\x30", b"\x30\x82", der[:40], der[:100], b"\xff" * 300, b"\x30\x84\xff\xff\xff\xff" + der):
            self.assertIsNone(self.http.valid_until(bad))

    def test_expired_ones_are_left_out_and_the_rest_kept(self):
        now = time.time()
        ctx = self.http._new_tls_context()
        kept = set(ctx.get_ca_certs(binary_form=True))
        usual = set(self.ssl.create_default_context().get_ca_certs(binary_form=True))
        self.assertEqual(kept, {der for der in usual if self.http.valid_until(der) > now})
        self.assertGreater(len(kept), 10)

    def test_it_still_checks(self):
        ctx = self.http.tls_context(True)
        self.assertTrue(ctx.check_hostname)
        self.assertEqual(ctx.verify_mode, self.ssl.CERT_REQUIRED)
        self.assertGreaterEqual(ctx.minimum_version, self.ssl.TLSVersion.TLSv1_2)
        self.assertEqual(ctx.options, self.ssl.create_default_context().options)
        # (not Python 3.13's stricter rules, which refuse certificates that browsers take)
        self.assertEqual(ctx.verify_flags, self.ssl.VerifyFlags.VERIFY_X509_TRUSTED_FIRST)
        self.assertEqual(self.http.tls_context(False).verify_mode, self.ssl.CERT_NONE)


class SocksTests(EngineTestCase):
    def use(self, proxy: str):
        self.settings.proxy_mode, self.settings.proxy = "custom", proxy

    def test_the_address_forms(self):
        from downstream.engine.socks import SocksProxy

        p = SocksProxy.parse("socks5h://me%40home:p%3Ass@proxy.lan:9050")
        self.assertEqual((p.host, p.port, p.user, p.password, p.remote_dns), ("proxy.lan", 9050, "me@home", "p:ss", True))
        self.assertEqual(SocksProxy.parse("socks5://127.0.0.1").port, 1080)
        self.assertFalse(SocksProxy.parse("socks5://127.0.0.1").remote_dns, "socks5: looked up here, as curl does")
        for other in ("http://proxy:3128", "proxy:3128", "socks4://x:1080", "socks5://"):
            self.assertIsNone(SocksProxy.parse(other), other)

    def test_through_a_socks5_proxy_that_looks_names_up(self):
        from tests.socks_server import SocksServer

        with SocksServer() as proxy:
            self.use(f"socks5h://127.0.0.1:{proxy.port}")
            data = payload(600_000, seed=31)
            task = self.mgr.create_task(self.server.url("/file/600000/s.bin?seed=31", host="localhost"),
                                        connections=4)
            self.mgr.add(task)
            self.wait(task)
            self.assertDownloaded(task, data)
            self.assertIn((3, "localhost", self.server.port), proxy.seen, "the proxy was given the name")

    def test_with_a_username_and_password(self):
        from tests.socks_server import SocksServer

        with SocksServer(("me", "s3cret")) as proxy:
            self.use(f"socks5://me:s3cret@127.0.0.1:{proxy.port}")
            task = self.download("/file/300000/a.bin?seed=32")
            self.assertDownloaded(task, payload(300_000, seed=32))
            self.assertIn((1, "127.0.0.1", self.server.port), proxy.seen, "socks5: the address, looked up here")
            self.use(f"socks5://me:wrong@127.0.0.1:{proxy.port}")
            start = time.monotonic()
            task = self.download("/file/300000/b.bin?seed=33")
            self.assertEqual(task.status, Status.FAILED)
            self.assertIn("refused the username or password", task.error)
            self.assertLess(time.monotonic() - start, 5, "no point retrying")
            self.use(f"socks5://127.0.0.1:{proxy.port}")
            task = self.download("/file/300000/c.bin?seed=34")
            self.assertIn("wants a username and password", task.error)

    def test_an_address_that_isnt_a_socks_proxy(self):
        self.use(f"socks5://127.0.0.1:{self.server.port}")  # the web server itself: it waits, saying nothing
        start = time.monotonic()
        task = self.download("/file/1000/x.bin", timeout=20)
        self.assertEqual(task.status, Status.FAILED)
        self.assertIn("doesn't answer as a SOCKS5 proxy", task.error)
        self.assertLess(time.monotonic() - start, self.settings.timeout + 3, "one wait, no retries")


class ResumeTests(EngineTestCase):
    def test_pause_and_resume_after_restart(self):
        size = 4_000_000
        data = payload(size, seed=5)
        task = self.mgr.create_task(self.server.url(f"/file/{size}/r.bin?seed=5&rate=300000"), connections=2)
        self.mgr.add(task)
        deadline = time.monotonic() + 20
        while task.downloaded < 700_000 and time.monotonic() < deadline:
            time.sleep(0.05)
        self.mgr.pause(task)
        self.wait(task, statuses=(Status.PAUSED,))
        self.assertTrue(os.path.exists(task.part_path))
        partial = task.downloaded
        self.assertGreater(partial, 0)
        self.assertLess(partial, size)
        task_id = task.id

        # Simulate quitting and relaunching the app, now allowing 4 connections.
        self.mgr.close()
        self.settings.connections = 4
        self.mgr = self.make_manager()
        task = self.mgr.get(task_id)
        self.assertEqual(task.status, Status.PAUSED)
        self.assertEqual(task.downloaded, partial)
        task.connections = 0  # follow the new global setting
        self.mgr.resume(task)
        self.wait(task, timeout=40)
        self.assertDownloaded(task, data)
        self.assertGreater(len(task.segments), 2, "resume with more connections should split segments")
        self.assertFalse(any("Starting over" in m for _, m in task.log_lines))

    def test_changed_file_restarts(self):
        size = 2_000_000
        task = self.mgr.create_task(self.server.url(f"/file/{size}/e.bin?seed=9&rate=400000&etag=v1"), connections=2)
        self.mgr.add(task)
        while task.downloaded < 300_000:
            time.sleep(0.05)
        self.mgr.pause(task)
        self.wait(task, statuses=(Status.PAUSED,))
        # The "server" now has a different file at the same address.
        task.url = self.server.url(f"/file/{size}/e.bin?seed=10&etag=v2")
        self.mgr.resume(task)
        self.wait(task)
        self.assertDownloaded(task, payload(size, 10))
        self.assertTrue(any("Starting over" in m for _, m in task.log_lines))

    def test_redownload(self):
        task = self.download("/file/5000/again.bin")
        self.assertDownloaded(task, payload(5000))
        self.mgr.redownload(task)
        time.sleep(0.3)
        self.wait(task)
        self.assertDownloaded(task, payload(5000))
        self.assertEqual(task.filename, "again.bin")

    def test_remove_with_files(self):
        task = self.download("/file/5000/gone.bin")
        path = task.path
        self.mgr.remove([task], delete_files=True)
        time.sleep(0.5)
        self.assertFalse(os.path.exists(path))
        self.assertIsNone(self.mgr.get(task.id))


if __name__ == "__main__":
    unittest.main()
