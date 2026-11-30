"""What each server may see, the downloaded-from-the-internet mark, and other safety checks."""

import base64
import io
import json
import sys
import unittest
import urllib.parse
import urllib.request
from collections import namedtuple
from pathlib import Path
from unittest import mock

from downstream import quarantine
from downstream.config import Settings
from downstream.engine import Status
from downstream.engine import task as task_module
from downstream.engine.http import (
    Credentials,
    InsecureRedirect,
    _SafeRedirects,
    make_cookie_jar,
    referrer_for,
)
from downstream.util import sanitize_filename
from tests.fake_server import FakeServer, payload
from tests.test_engine import EngineTestCase


def cookies_sent(jar, url: str) -> set[str]:
    req = urllib.request.Request(url)
    jar.add_cookie_header(req)
    header = req.get_header("Cookie") or ""
    return {part.split("=")[0] for part in header.split("; ") if part}


class CookieScopeTests(unittest.TestCase):
    """Each cookie goes only where the browser itself would send it."""

    BROWSER = [
        {"name": "SID", "value": "a", "domain": ".google.com", "hostOnly": False, "path": "/", "secure": True},
        {"name": "HOST", "value": "b", "domain": "drive.google.com", "hostOnly": True, "path": "/", "secure": True},
        {"name": "PLAIN", "value": "c", "domain": ".google.com", "hostOnly": False, "path": "/", "secure": False},
        {"name": "DEEP", "value": "d", "domain": "drive.google.com", "hostOnly": True, "path": "/private",
         "secure": False},
    ]

    def test_browser_cookies_keep_their_scope(self):
        jar = make_cookie_jar("https://drive.google.com/uc?id=1", browser_cookies=self.BROWSER)
        self.assertEqual(cookies_sent(jar, "https://drive.google.com/uc"), {"SID", "HOST", "PLAIN"})
        self.assertEqual(cookies_sent(jar, "https://drive.google.com/private/f"), {"SID", "HOST", "PLAIN", "DEEP"})
        # A redirect to another google.com host gets the domain-wide cookies only.
        self.assertEqual(cookies_sent(jar, "https://drive.usercontent.google.com/d"), {"SID", "PLAIN"})
        self.assertEqual(cookies_sent(jar, "http://drive.google.com/uc"), {"PLAIN"})  # https-only stay off http
        self.assertEqual(cookies_sent(jar, "https://evil.example/x"), set())
        self.assertEqual(cookies_sent(jar, "https://notgoogle.com/x"), set())

    def test_typed_cookies_belong_to_the_download_site_only(self):
        jar = make_cookie_jar("https://files.example.com/a.zip", header="a=1; b=2")
        self.assertEqual(cookies_sent(jar, "https://files.example.com/other"), {"a", "b"})
        self.assertEqual(cookies_sent(jar, "https://cdn.files.example.com/a.zip"), set())
        self.assertEqual(cookies_sent(jar, "https://example.com/"), set())
        self.assertEqual(cookies_sent(jar, "http://files.example.com/a.zip"), set())


class RedirectTests(unittest.TestCase):
    def test_https_to_http_is_refused(self):
        req = urllib.request.Request("https://files.example.com/a.zip")
        with self.assertRaises(InsecureRedirect) as cm:
            _SafeRedirects(None, "").redirect_request(req, io.BytesIO(), 302, "Found", {},
                                                      "http://files.example.com/a.zip")
        self.assertIn("files.example.com", str(cm.exception))

    def test_password_and_custom_headers_stay_behind(self):
        creds = Credentials.build("https://files.example.com/a.zip", user="me", password="pw",
                                  headers={"X-Api-Key": "k"})
        req = urllib.request.Request("https://files.example.com/a.zip",
                                     headers={**creds.headers, "Referer": "https://files.example.com/page?q=1"})
        handler = _SafeRedirects(creds, "https://files.example.com/page?q=1")
        new = handler.redirect_request(req, io.BytesIO(), 302, "Found", {}, "https://cdn.example.net/a.zip")
        self.assertFalse(new.has_header("Authorization"))
        self.assertFalse(new.has_header("X-api-key"))
        self.assertEqual(new.get_header("Referer"), "https://files.example.com/")
        # Back on the same site, they are sent again.
        back = handler.redirect_request(new, io.BytesIO(), 302, "Found", {}, "https://files.example.com/b.zip")
        self.assertTrue(back.has_header("Authorization"))
        self.assertEqual(back.get_header("Referer"), "https://files.example.com/page?q=1")

    def test_referrer_policy(self):
        page = "https://shop.example/basket?id=7#top"
        self.assertEqual(referrer_for(page, "https://shop.example/f.zip"), "https://shop.example/basket?id=7")
        self.assertEqual(referrer_for(page, "https://cdn.example/f.zip"), "https://shop.example/")
        self.assertEqual(referrer_for(page, "http://shop.example/f.zip"), "")
        self.assertEqual(referrer_for("https://me:pw@shop.example/p", "https://cdn.example/f"), "https://shop.example/")
        self.assertEqual(referrer_for("file:///C:/x.html", "https://cdn.example/f"), "")


class CredentialLeakTests(EngineTestCase):
    def test_a_real_download_keeps_credentials_on_their_site(self):
        with FakeServer() as other:
            target = other.url("/file/2000000/leak-test.bin", host="localhost")  # another site
            url = self.server.url("/redirect?to=" + urllib.parse.quote(target, safe=""))
            page = self.server.url("/page/private?order=42")
            task = self.mgr.create_task(url, referer=page, cookies="session=s3cret", headers={"X-Api-Key": "k3y"},
                                        auth_user="me", auth_password="pw", connections=4)
            self.mgr.add(task, "now")
            self.wait(task)
            self.assertDownloaded(task, payload(2_000_000))
            first = [h for p, h in self.server.seen if p.startswith("/redirect") and "leak-test" in p][-1]
            self.assertEqual(first.get("cookie"), "session=s3cret")
            self.assertEqual(first.get("x-api-key"), "k3y")
            self.assertIn("authorization", first)
            self.assertEqual(first.get("referer"), page)
            requests = [h for p, h in other.seen if "leak-test" in p]
            self.assertGreater(len(requests), 1)  # the probe and the extra connections all went there
            for h in requests:
                self.assertNotIn("cookie", h)
                self.assertNotIn("authorization", h)
                self.assertNotIn("x-api-key", h)
                self.assertEqual(h.get("referer"), f"http://127.0.0.1:{self.server.port}/")


class SavedLoginTests(EngineTestCase):
    def test_which_site_a_login_is_for(self):
        s = self.settings
        s.remember_login("https://files.example.com/a.zip", "bob", "hunter2-secret")
        s.remember_login("*.example.com", "alice", "other-secret")
        self.assertEqual(s.login_for("https://files.example.com/b.zip")["user"], "bob")
        self.assertEqual(s.login_for("https://cdn.files.example.com/b")["user"], "bob", "its subdomains too")
        self.assertEqual(s.login_for("https://www.example.com/")["user"], "alice", "else the parent domain's")
        self.assertIsNone(s.login_for("https://example.org/"))
        self.assertIsNone(s.login_for("https://notexample.com/"), "not just any name ending the same way")
        self.assertNotIn("hunter2-secret", json.dumps(s.site_logins), "kept encrypted")
        path = Path(self.tmp) / "settings.json"
        s.save(path)
        loaded = Settings.load(path)
        self.assertEqual([e["site"] for e in loaded.site_logins], ["example.com", "files.example.com"])
        loaded.forget_login("https://example.com/")
        self.assertEqual([e["site"] for e in loaded.site_logins], ["files.example.com"])
        path.write_text(json.dumps({"site_logins": [{"site": "x.com"}, "junk", {"site": "y.com", "user": "u",
                                                                                  "secret": ""}]}))
        self.assertEqual([e["site"] for e in Settings.load(path).site_logins], ["y.com"], "broken entries dropped")

    def test_downloads_use_the_saved_login_on_its_site_only(self):
        self.settings.remember_login("127.0.0.1", "bob", "hunter2")
        task = self.download("/file/1000/a.bin?seed=40")
        self.assertDownloaded(task, payload(1000, seed=40))
        self.assertEqual(task.auth_user, "bob")
        sent = [h for p, h in self.server.seen if "seed=40" in p]
        expected = "Basic " + base64.b64encode(b"bob:hunter2").decode()
        self.assertTrue(sent and all(h.get("authorization") == expected for h in sent))
        own = self.mgr.create_task(self.server.url("/file/1000/b.bin"), auth_user="carol", auth_password="x")
        self.assertEqual(own.auth_user, "carol", "a download's own login wins")
        self.assertEqual(self.mgr.create_task(self.server.url("/file/1000/c.bin", host="localhost")).auth_user, "",
                         "another site gets nothing")


@unittest.skipUnless(sys.platform == "win32", "the zone mark is an NTFS stream")
class MarkOfTheWebTests(EngineTestCase):
    def test_finished_downloads_are_marked(self):
        self.settings.guard_local = False  # (a web page's link to this PC)
        task = self.download("/file/50000/marked.zip", referer="https://example.com/page")
        self.assertDownloaded(task, payload(50_000))
        mark = quarantine.read_mark(task.path)
        self.assertIn("ZoneId=3", mark)
        self.assertIn(f"HostUrl={self.server.url('/file/50000/marked.zip')}", mark)

    def test_no_password_in_the_mark(self):
        path = f"{self.tmp}\\file.bin"
        with open(path, "wb") as f:
            f.write(b"test")
        quarantine.mark_downloaded(path, "https://me:pw@files.example.com/file.bin?x=1")
        mark = quarantine.read_mark(path)
        self.assertIn("HostUrl=https://files.example.com/file.bin", mark)
        self.assertNotIn("pw", mark)
        self.assertNotIn("x=1", mark, "nor codes in the address")
        quarantine.mark_downloaded(path, "https://files.example.com/file.bin", "https://example.com/", say_where=False)
        mark = quarantine.read_mark(path)
        self.assertIn("ZoneId=3", mark)
        self.assertNotIn("example.com", mark)

    def test_a_file_windows_security_removes_fails_the_download(self):
        with mock.patch.object(task_module, "mark_downloaded",
                               side_effect=quarantine.Blocked("Your antivirus found a threat in this file")):
            task = self.download("/file/20000/flagged.exe")
        self.assertEqual(task.status, Status.FAILED)
        self.assertIn("antivirus", task.error)


class DiskSpaceTests(EngineTestCase):
    def test_stops_before_the_disk_fills(self):
        usage = namedtuple("usage", "total used free")(10**12, 10**12 - 10 * 1024**2, 10 * 1024**2)
        with mock.patch.object(task_module, "SPACE_CHECK_EVERY", 64 * 1024), \
                mock.patch.object(task_module.shutil, "disk_usage", return_value=usage):
            task = self.download("/file/2000000/endless.bin?nolength=1")  # size unknown up front
        self.assertEqual(task.status, Status.FAILED)
        self.assertIn("left on the disk", task.error)


class FilenameTests(unittest.TestCase):
    def test_direction_tricks_are_removed(self):
        # Would display as "invoiceexe.pdf" in Explorer while really being an .exe.
        self.assertEqual(sanitize_filename("invoice\u202efdp.exe"), "invoicefdp.exe")
        self.assertEqual(sanitize_filename("a\u2066b\u2069.txt"), "ab.txt")


if __name__ == "__main__":
    unittest.main()
