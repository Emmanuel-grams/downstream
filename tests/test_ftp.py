"""FTP downloads, through the same engine as HTTP ones."""

import time

from downstream.engine import Status
from tests.fake_server import payload
from tests.ftp_server import FtpServer
from tests.test_engine import EngineTestCase


class FtpTests(EngineTestCase):
    def fetch(self, url: str, timeout: float = 30, **kw):
        task = self.mgr.create_task(url, **kw)
        self.mgr.add(task, "now")
        self.wait(task, timeout)
        return task

    def test_anonymous_with_several_connections(self):
        data = payload(2_000_000, seed=51)
        with FtpServer({"/pub/big.iso": data}) as ftp:
            task = self.fetch(ftp.url("/pub/big.iso"), connections=4)
            self.assertDownloaded(task, data)
            self.assertTrue(task.resumable)
            self.assertEqual(task.filename, "big.iso")
            offsets = [rest for _, rest in ftp.server.retrieved]
            self.assertGreater(len(offsets), 1, "more than one connection")
            self.assertTrue(any(o > 0 for o in offsets), "each from its own byte (REST)")

    def test_logins(self):
        data = payload(100_000, seed=52)
        with FtpServer({"/private/report.pdf": data}, login=("bob", "s3cret")) as ftp:
            self.assertDownloaded(self.fetch(ftp.url("/private/report.pdf", "bob:s3cret")), data)
            start = time.monotonic()
            refused = self.fetch(ftp.url("/private/report.pdf", "bob:wrong"))
            self.assertEqual(refused.status, Status.FAILED)
            self.assertIn("refused the login", refused.error)
            self.assertLess(time.monotonic() - start, 5, "no point retrying")
            self.settings.remember_login("127.0.0.1", "bob", "s3cret")
            saved = self.fetch(ftp.url("/private/report.pdf"))
            self.assertDownloaded(saved, data)
            self.assertEqual(saved.auth_user, "bob", "the login saved for the site")

    def test_a_server_that_cant_resume(self):
        data = payload(500_000, seed=53)
        with FtpServer({"/a.bin": data}, rest=False) as ftp:
            task = self.fetch(ftp.url("/a.bin"), connections=4)
            self.assertDownloaded(task, data)
            self.assertFalse(task.resumable)
            self.assertEqual(len(ftp.server.retrieved), 1, "one connection, from the start")

    def test_missing_file_and_a_proxy(self):
        with FtpServer({}) as ftp:
            missing = self.fetch(ftp.url("/nothing.zip"))
            self.assertEqual(missing.status, Status.FAILED)
            self.assertIn("not found on the FTP server", missing.error)
            self.settings.proxy_mode, self.settings.proxy = "custom", "127.0.0.1:3128"
            proxied = self.fetch(ftp.url("/nothing.zip"))
            self.assertIn("can't go through a proxy", proxied.error)
