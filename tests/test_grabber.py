"""Finding the files a page links to (File > Grab links from a page)."""

import threading
import unittest

from downstream import grabber
from downstream.engine import http
from tests.fake_server import FakeServer

PAGE = """<!doctype html><html><head><title>Mirror</title></head><body>
<h1>Downloads</h1>
<a href="/file/2000/setup.exe">Installer <b>v2</b></a>
<a href="files/manual.pdf#page=2">Manual</a>
<a href="https://cdn.example.com/video/trailer.mp4?sig=1">Trailer</a>
<a href="/html/older">Older versions</a>
<a href="mailto:me@example.com">Mail</a> <a href="javascript:void(0)">Nothing</a>
<a href="/file/2000/setup.exe">Installer again</a>
<img src="/img/logo.png" alt="Logo"> <video poster="/img/poster.jpg"><source src="clips/demo.webm"></video>
</body></html>"""


class ParsingTests(unittest.TestCase):
    def test_every_address_made_absolute_once(self):
        found = grabber.links_in(PAGE, "http://site.test/downloads/index.html")
        urls = [u for u, _, _ in found]
        self.assertEqual(urls, [
            "http://site.test/file/2000/setup.exe",
            "http://site.test/downloads/files/manual.pdf",
            "https://cdn.example.com/video/trailer.mp4?sig=1",
            "http://site.test/html/older",
            "http://site.test/img/logo.png",
            "http://site.test/img/poster.jpg",
            "http://site.test/downloads/clips/demo.webm",
        ])
        self.assertEqual(found[0][1], "Installer v2", "with the link's words")

    def test_base_and_srcset(self):
        page = '<base href="https://other.test/root/"><a href="a.zip">A</a><img srcset="b.png 1x, c.png 2x">'
        self.assertEqual([u for u, _, _ in grabber.links_in(page, "http://site.test/")],
                         ["https://other.test/root/a.zip", "https://other.test/root/b.png",
                          "https://other.test/root/c.png"])

    def test_files_and_pages(self):
        self.assertEqual(grabber.classify("http://x.test/a/b.zip", True), (False, "Compressed"))
        self.assertEqual(grabber.classify("http://x.test/a/page.html", True), (True, "Page"))
        self.assertEqual(grabber.classify("http://x.test/a/", True), (True, "Page"))
        self.assertEqual(grabber.classify("http://x.test/image?id=4", False), (False, "Other"), "an <img> is a file")

    def test_a_broken_page_still_gives_what_it_can(self):
        self.assertEqual(len(grabber.links_in("<a href='x.zip'>x</a><a href=\"<<<", "http://s.test/")), 1)


class GrabTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = FakeServer()
        cls.server.start()
        s = cls.server
        s.httpd.pages.update({
            "/html/start": PAGE.replace("/html/older", "/html/older") + '<a href="/html/deep">Deeper</a>'
                           + f'<a href="http://localhost:{s.port}/html/elsewhere">Another site</a>',
            "/html/older": '<a href="/file/1000/old-setup.exe">Old</a><a href="/html/start">Back</a>',
            "/html/deep": '<a href="/html/deeper">On</a><a href="/file/500/deep.zip">Deep</a>',
            "/html/deeper": '<a href="/file/500/deepest.zip">Deepest</a>',
            "/html/elsewhere": '<a href="/file/500/elsewhere.zip">Elsewhere</a>',
        })

    @classmethod
    def tearDownClass(cls):
        cls.server.stop()

    def grab(self, path, depth=0, **kw):
        opts = http.TransportOptions(timeout=5, proxy_mode="none")
        return grabber.grab(self.server.url(path), lambda u: ({"User-Agent": "test"}, None), opts, depth=depth, **kw)

    def names(self, found):
        return {f.name for f in found if not f.is_page}

    def test_one_page(self):
        found, problems = self.grab("/html/start")
        self.assertEqual(problems, [])
        self.assertEqual(self.names(found), {"setup.exe", "manual.pdf", "trailer.mp4", "logo.png", "poster.jpg",
                                             "demo.webm"})
        setup = next(f for f in found if f.name == "setup.exe")
        self.assertEqual((setup.category, setup.page), ("Programs", self.server.url("/html/start")))
        pages = {f.url for f in found if f.is_page}
        self.assertIn(self.server.url("/html/older"), pages, "pages are listed too, as pages")

    def test_following_links_on_the_same_site(self):
        found, _ = self.grab("/html/start", depth=1)
        names = self.names(found)
        self.assertIn("old-setup.exe", names)
        self.assertIn("deep.zip", names)
        self.assertNotIn("deepest.zip", names, "one level only")
        self.assertNotIn("elsewhere.zip", names, "another site's pages aren't followed")
        found, _ = self.grab("/html/start", depth=2)
        self.assertIn("deepest.zip", self.names(found))

    def test_limits_and_stopping(self):
        found, _ = self.grab("/html/start", depth=3, max_pages=1)
        self.assertNotIn("old-setup.exe", self.names(found))
        stop = threading.Event()
        stop.set()
        found, _ = self.grab("/html/start", depth=3, stop=stop)
        self.assertEqual(found, [])

    def test_a_file_or_a_missing_page(self):
        with self.assertRaises(grabber.NotAPage):
            self.grab("/file/1000/x.zip")
        with self.assertRaises(http.DownloadError):
            self.grab("/html/missing")
        self.server.httpd.pages["/html/broken-link"] = '<a href="/html/missing">x</a><a href="/file/9/a.zip">a</a>'
        found, problems = self.grab("/html/broken-link", depth=1)
        self.assertEqual(self.names(found), {"a.zip"})
        self.assertEqual(len(problems), 1, "a page that can't be read is noted and skipped")


if __name__ == "__main__":
    unittest.main()
