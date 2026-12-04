"""Pictures of the downloads (pictures.py): where each comes from, what's never fetched, how they're kept and read, and the
tiles that show them."""

import json
import os
import shutil
import sys
import tempfile
import time
import types
import unittest
from pathlib import Path
from unittest import mock

from downstream import incoming, pictures
from downstream.config import Settings
from downstream.engine import Status
from downstream.engine.task import DownloadTask
from downstream.ui.theme import CATEGORY_GLYPHS

from . import test_looks
from .test_everyday import Everyday

WINDOWS = sys.platform == "win32"


def picture(w: int = 240, h: int = 160, colour=(200, 80, 40)) -> bytes:
    """A PNG: white on its left third, the colour on the rest."""
    white, other = bytes((255, 255, 255, 255)), bytes((*colour, 255))
    row = white * (w // 3) + other * (w - w // 3)
    return pictures.png(w, h, row * h)


def pixel(png: bytes, x: int, y: int) -> tuple:
    """A pixel of a PNG that png() made (RGBA, with no filter on its rows)."""
    import struct
    import zlib

    w, _ = pictures.png_size(png)
    at, data = 8, b""
    while at < len(png):
        n, kind = struct.unpack(">I4s", png[at:at + 8])
        if kind == b"IDAT":
            data += png[at + 8:at + 8 + n]
        at += 12 + n
    raw = zlib.decompress(data)
    start = y * (w * 4 + 1) + 1 + x * 4
    return tuple(raw[start:start + 4])


def task(name: str = "a.mkv", status: Status = Status.PAUSED, folder: str = "C:\\x", **kw) -> DownloadTask:
    t = DownloadTask(f"https://e.com/{name}", folder, name)
    t.status = status
    for k, v in kw.items():
        setattr(t, k, v)
    return t


class FormTests(unittest.TestCase):
    def test_pngs_and_what_looks_like_a_picture(self):
        data = picture(30, 20)
        self.assertEqual(pictures.png_size(data), (30, 20))
        self.assertEqual(pixel(data, 0, 0), (255, 255, 255, 255))
        self.assertEqual(pixel(data, 29, 19), (200, 80, 40, 255))
        self.assertIsNone(pictures.png_size(b"<html>"))
        for start in (data[:16], b"\xff\xd8\xff\xe0" + b"\0" * 12, b"GIF89a" + b"\0" * 10, b"RIFF\0\0\0\0WEBPVP8 ", b"BM" + b"\0" * 14,
                      b"\0\0\0\x1cftypavif\0\0\0\0"):
            self.assertTrue(pictures.looks_like_a_picture(start), start)
        for start in (b"<!doctype html>", b"%PDF-1.7", b"{\"a\": 1}", b"<svg xmlns="):
            self.assertFalse(pictures.looks_like_a_picture(start), start)

    def test_the_picture_a_page_names(self):
        base = "https://news.example.com/a/story.html"
        page = ('<html><head><meta name="twitter:image" content="https://cdn.example.com/t.jpg">'
                '<meta property="og:image" content="/img/og.jpg"></head><body><meta property="og:image" content="/later.jpg">')
        self.assertEqual(pictures.page_picture(page, base), "https://news.example.com/img/og.jpg")
        self.assertEqual(pictures.page_picture('<head><meta name="twitter:image" content="t.png"></head>', base),
                         "https://news.example.com/a/t.png")
        self.assertEqual(pictures.page_picture('<head><link rel="image_src" href="//cdn.example.com/s.png"></head>', base),
                         "https://cdn.example.com/s.png")
        for page in ('<head><meta property="og:image" content="javascript:alert(1)"></head>',
                     '<head><meta property="og:image" content="file:///C:/x.png"></head>',
                     "<head><title>none</title></head><body><img src='x.png'>", "<<<not html at all", ""):
            self.assertEqual(pictures.page_picture(page, base), "", page)
        late = "<head>" + "<meta name='x' content='y'>" * 5000 + "</head><body><meta property='og:image' content='late.png'>"
        self.assertEqual(pictures.page_picture(late, base), "")  # (only the head is read)

    def test_a_feeds_artwork(self):
        feed = (b'<?xml version="1.0"?><rss version="2.0" xmlns:itunes="http://www.itunes.com/dtds/podcast-1.0.dtd" '
                b'xmlns:media="http://search.yahoo.com/mrss/"><channel><title>Show</title>'
                b'<itunes:image href="https://e.com/show.jpg"/>'
                b'<item><title>One</title><guid>1</guid><enclosure url="/1.mp3" type="audio/mpeg"/>'
                b'<itunes:image href="art/one.jpg"/></item>'
                b'<item><title>Two</title><guid>2</guid><enclosure url="/2.mp3" type="audio/mpeg"/>'
                b'<media:thumbnail url="https://e.com/two.png"/></item>'
                b'<item><title>Three</title><guid>3</guid><enclosure url="/3.mp3" type="audio/mpeg"/></item>'
                b'</channel></rss>')
        _, items = incoming.parse(feed, "https://e.com/feed.xml")
        self.assertEqual([i.image for i in items], ["https://e.com/art/one.jpg", "https://e.com/two.png", "https://e.com/show.jpg"])
        plain = b'<rss><channel><title>S</title><image><url>https://e.com/logo.gif</url></image><item><title>A</title>' \
                b'<guid>a</guid><enclosure url="https://e.com/a.mp3"/></item></channel></rss>'
        self.assertEqual(incoming.parse(plain, "https://e.com/f")[1][0].image, "https://e.com/logo.gif")
        atom = b'<feed xmlns="http://www.w3.org/2005/Atom"><title>N</title><logo>/logo.png</logo><entry><title>E</title>' \
               b'<id>e</id><link rel="enclosure" href="https://e.com/e.zip"/></entry></feed>'
        self.assertEqual(incoming.parse(atom, "https://e.com/f")[1][0].image, "https://e.com/logo.png")
        bad = b'<rss><channel><title>S</title><item><title>A</title><guid>a</guid><enclosure url="https://e.com/a.mp3"/>' \
              b'<media:thumbnail xmlns:media="http://search.yahoo.com/mrss/" url="javascript:x"/></item></channel></rss>'
        self.assertEqual(incoming.parse(bad, "https://e.com/f")[1][0].image, "")


class Base(unittest.TestCase):
    """Pictures with a manager of its own (no window, no network)."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="ds-pictures-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.settings = Settings()
        self.tasks: list[DownloadTask] = []
        self.mgr = types.SimpleNamespace(settings=self.settings, tasks=self.tasks, removed=[],
                                         get=lambda tid: next((t for t in self.tasks if t.id == tid), None))
        self.pics = self.make()

    def make(self) -> pictures.Pictures:
        p = pictures.Pictures(self.mgr, self.tmp / "pictures")
        self.addCleanup(p.close)
        return p

    def keep(self, t, source="page", icon=False, size=(126, 60, 6)):
        data = picture(size[0], size[1])
        self.pics._keep(t.id, {"from": source, "icon": icon, "pictures": {"x".join(map(str, size)): data}, "tried": source == "file"})
        return data


class SourceTests(Base):
    def test_where_each_comes_from(self):
        folder = self.tmp / "files"
        folder.mkdir()
        (folder / "photo.png").write_bytes(picture())
        page = task("a.mkv", referer="https://e.com/watch")
        feed = task("b.mp3", referer="https://e.com/show", picture_url="https://e.com/art.png")
        none = task("c.zip")
        done = task("photo.png", Status.COMPLETED, str(folder), referer="https://e.com/gallery")
        gone = task("lost.png", Status.COMPLETED, str(folder), referer="https://e.com/gallery")
        archive = task("d.zip", Status.COMPLETED, str(folder), referer="https://e.com/files")
        (folder / "d.zip").write_bytes(b"PK")
        local = task("e.mkv", referer="file:///C:/page.html")
        got = {t.filename: self.pics._sources(t) for t in (page, feed, none, done, gone, archive, local)}
        self.assertEqual(got, {"a.mkv": ["page"], "b.mp3": ["feed"], "c.zip": [], "photo.png": ["file", "page"], "lost.png": ["page"],
                               "d.zip": ["page"], "e.mkv": []})
        self.settings.private_requests = True  # (nothing is fetched: a finished file's own is still shown)
        self.assertEqual([self.pics._sources(t) for t in (page, feed, done)], [[], [], ["file"]])
        self.settings.private_requests, self.settings.fetch_pictures = False, False
        self.assertEqual([self.pics._sources(t) for t in (page, feed, done)], [[], [], ["file"]])

    def test_turned_off_a_pages_picture_is_not_shown_either(self):
        a, b = task("a.mkv", referer="https://e.com/a"), task("b.png", Status.COMPLETED, referer="https://e.com/b")
        self.tasks += [a, b]
        self.keep(a, "page")
        self.keep(b, "file")
        self.assertIsNotNone(self.pics.get(a, 126, 60, 6))
        self.settings.fetch_pictures = False
        self.assertIsNone(self.pics.get(a, 126, 60, 6))
        self.assertIsNotNone(self.pics.get(b, 126, 60, 6))
        self.settings.fetch_pictures, self.settings.private_requests = True, True
        self.assertIsNone(self.pics.get(a, 126, 60, 6))

    def test_asked_for_once_and_not_again_for_nothing(self):
        t = task("a.mkv", referer="https://e.com/a")
        self.tasks.append(t)
        with mock.patch.object(self.pics, "_want") as want:
            self.assertIsNone(self.pics.get(t, 126, 60, 6))
            self.assertEqual(want.call_count, 1)
            self.pics._keep(t.id, {"none": time.time(), "from": "page"})  # (the page had none)
            self.pics.get(t, 126, 60, 6)
            self.assertEqual(want.call_count, 1)
            self.pics._keep(t.id, {"none": time.time() - pictures.AGAIN - 1, "from": "page"})  # (a week on, it's asked again)
            self.pics.get(t, 126, 60, 6)
            self.assertEqual(want.call_count, 2)
            nothing = task("b.zip")
            self.tasks.append(nothing)
            self.pics.get(nothing, 126, 60, 6)
            self.assertEqual(want.call_count, 2)
        with mock.patch.object(self.pics, "_make", side_effect=lambda t, size: time.sleep(0.2)) as make:
            for _ in range(5):
                self.pics.get(nothing, 126, 60, 6)
                self.pics._want(t, (126, 60, 6))  # (asked for while it's being looked for)
            time.sleep(0.4)
        self.assertEqual(make.call_count, 1)


class KeepingTests(Base):
    def test_kept_encrypted_and_read_back(self):
        t = task(referer="https://e.com/a")
        self.tasks.append(t)
        data = self.keep(t, "page")
        path = self.tmp / "pictures" / f"{t.id}.dat"
        raw = path.read_bytes()
        self.assertNotIn(b"PNG", raw)
        self.assertNotIn(b"page", raw)
        self.assertRaises(ValueError, json.loads, raw)
        again = self.make()  # (the next time Downstream runs)
        self.assertEqual(again.get(t, 126, 60, 6), (data, False))
        path.write_text("not what was kept", encoding="ascii")
        self.assertIsNone(self.make()._load(t.id))
        wrong = self.make()
        wrong._keep(t.id, {"from": "page", "icon": False, "pictures": {"99x99x6": picture(126, 60)}})  # (not the size it says)
        self.assertIsNone(self.make()._load(t.id))

    def test_forgotten_with_the_download(self):
        a, b = task("a.mkv"), task("b.mkv")
        self.tasks += [a, b]
        self.keep(a)
        self.keep(b)
        folder = self.tmp / "pictures"
        self.pics.forget(a.id)
        self.assertFalse((folder / f"{a.id}.dat").exists())
        self.assertIsNone(self.pics._load(a.id))
        self.tasks.remove(b)
        self.pics._keep(b.id, {"none": 1.0, "from": "page"})  # (removed meanwhile: nothing is written)
        self.assertEqual(json.loads(pictures.unprotect_secret((folder / f"{b.id}.dat").read_text(encoding="ascii")))["from"], "page")
        (folder / "old.tmp").write_text("x")
        (folder / "c0ffee.dat").write_text("x")
        held = task("c.mkv")
        self.tasks.append(held)
        self.keep(held)
        self.tasks.remove(held)
        self.mgr.removed.append(types.SimpleNamespace(tasks=[(0, held, Status.PAUSED)]))  # (removed, but can still be put back)
        self.pics._tidy()
        self.assertEqual(sorted(p.name for p in folder.iterdir()), [f"{held.id}.dat"])

    def test_only_so_many_in_memory(self):
        with mock.patch.object(pictures.Pictures, "KEEP_AT_HAND", 3):
            for n in range(6):
                t = task(f"{n}.mkv")
                self.tasks.append(t)
                self.keep(t)
                self.pics._load(t.id)
            self.assertEqual(len(self.pics._kept), 3)
            self.assertIsNotNone(self.pics.get(self.tasks[0], 126, 60, 6))  # (read again from its file)


@unittest.skipUnless(WINDOWS, "Windows reads the pictures")
class ReaderTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="ds-reader-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.reader = pictures.Reader()
        self.addCleanup(self.reader.close)

    def test_a_picture_made_to_each_size(self):
        (self.tmp / "wide.png").write_bytes(picture(300, 150))
        (self.tmp / "square.png").write_bytes(picture(100, 100, (0, 120, 255)))
        a = self.reader.ask({"kind": "image", "path": str(self.tmp / "wide.png"), "sizes": [[126, 60, 6], [160, 75, 0]]})
        self.assertTrue(a["ok"], a)
        got = {k: pictures.base64.b64decode(v) for k, v in a["pictures"].items()}
        self.assertEqual({k: pictures.png_size(v) for k, v in got.items()}, {"126x60x6": (126, 60), "160x75x0": (160, 75)})
        self.assertEqual(pixel(got["126x60x6"], 0, 0)[3], 0)  # (a rounded corner)
        self.assertEqual(pixel(got["160x75x0"], 0, 0)[3], 255)
        self.assertEqual(pixel(got["160x75x0"], 150, 40)[:3], (200, 80, 40))  # (cut to fill it)
        a = self.reader.ask({"kind": "image", "path": str(self.tmp / "square.png"), "sizes": [[126, 60, 0]]})
        square = pictures.base64.b64decode(a["pictures"]["126x60x0"])
        self.assertEqual(pixel(square, 63, 30)[:3], (0, 120, 255))  # (all of it, in the middle)
        side = pixel(square, 2, 30)
        self.assertEqual(side[3], 255)
        self.assertLess(sum(side[:3]), (85 + 165 + 255) * 0.6)  # (its own colour, darker, either side)

    def test_windows_thumbnails_and_icons(self):
        (self.tmp / "photo.png").write_bytes(picture(400, 300))
        a = self.reader.ask({"kind": "file", "path": str(self.tmp / "photo.png"), "ask": 256, "icons": False, "sizes": [[126, 60, 6]]})
        self.assertEqual((a["ok"], a["icon"]), (True, False), a)
        exe = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "notepad.exe")
        a = self.reader.ask({"kind": "file", "path": exe, "ask": 256, "icons": True, "sizes": [[126, 60, 6]]})
        self.assertEqual((a["ok"], a["icon"]), (True, True), a)
        icon = pictures.base64.b64decode(a["pictures"]["126x60x6"])
        self.assertEqual(pixel(icon, 2, 2)[3], 0)  # (see-through around it, for the tile under it)
        a = self.reader.ask({"kind": "file", "path": exe, "ask": 256, "icons": False, "sizes": [[126, 60, 6]]})
        self.assertFalse(a["ok"])  # (a program has no picture of its own but its icon)

    def test_what_cannot_be_read_and_starting_again(self):
        (self.tmp / "page.png").write_text("<html>not a picture</html>")
        (self.tmp / "tiny.png").write_bytes(picture(20, 20))
        for name in ("page.png", "tiny.png", "missing.png"):
            a = self.reader.ask({"kind": "image", "path": str(self.tmp / name), "sizes": [[126, 60, 6]]})
            self.assertFalse(a["ok"], name)
        (self.tmp / "fine.png").write_bytes(picture())
        fine = {"kind": "image", "path": str(self.tmp / "fine.png"), "sizes": [[126, 60, 6]]}
        self.assertTrue(self.reader.ask(fine)["ok"])
        first = self.reader._p
        first.kill()  # (it ended: it's started again)
        first.wait(5)
        self.assertTrue(self.reader.ask(fine)["ok"])
        self.assertIsNot(self.reader._p, first)
        self.reader._last = time.monotonic() - pictures.IDLE - 1
        self.reader.idle()  # (unused for a while: it ends)
        self.assertIsNone(self.reader._p)


class FindingTests(Everyday):
    """With the fake server: a page's picture, a feed's, and what's refused."""

    def setUp(self):
        super().setUp()
        self.mgr.stop_queue()
        self.settings.guard_local = False  # (the server is on this PC)
        self.pics = self.mgr.pictures
        self.before = len(self.server.seen)  # (the server's shared with the other tests)
        srv = self.server.httpd
        srv.blobs["/blob/pic.png"] = picture(300, 150)
        srv.blobs["/blob/fake.png"] = b"<html><body>Sign in</body></html>"
        srv.pages["/html/page"] = ('<html><head><title>A video</title><meta property="og:image" content="/blob/pic.png?ctype=image/png">'
                                   "</head><body>...</body></html>")
        srv.pages["/html/plain"] = "<html><head><title>Nothing</title></head><body></body></html>"
        srv.pages["/html/fake"] = '<html><head><meta property="og:image" content="/blob/fake.png?ctype=image/png"></head></html>'

    def wait(self, test, seconds=20):
        self.until(test, seconds)

    def shown(self, t, size=(126, 60, 6)):
        return self.pics.get(t, *size)

    def test_a_pages_picture(self):
        t = self.add("/file/1000/a.mkv", "paused")
        t.referer = self.server.url("/html/page")
        self.assertIsNone(self.shown(t))
        self.wait(lambda: self.shown(t) is not None)
        data, icon = self.shown(t)
        self.assertEqual((pictures.png_size(data), icon, self.pics._load(t.id)["from"]), ((126, 60), False, "page"))
        self.wait(lambda: (Path(self.tmp) / "pictures" / f"{t.id}.dat").exists())  # (it's shown just before it's written)
        sent = [(path, headers) for path, headers in self.server.seen[self.before:] if path.startswith(("/html/page", "/blob/pic.png"))]
        self.assertEqual([path.split("?")[0] for path, _ in sent], ["/html/page", "/blob/pic.png"])
        self.assertFalse(any("cookie" in headers for _, headers in sent))
        self.assertIsNone(self.shown(t, (160, 75, 6)))  # (another size: made from what's kept, with nothing fetched)
        asked = len(self.server.seen)
        self.wait(lambda: self.shown(t, (160, 75, 6)) is not None)
        self.assertEqual(len(self.server.seen), asked)

    def test_a_feeds_picture(self):
        t = self.add("/file/1000/one.mp3", "paused")
        t.picture_url = self.server.url("/blob/pic.png?ctype=image/png")
        self.wait(lambda: self.shown(t) is not None)
        self.assertEqual(self.pics._load(t.id)["from"], "feed")

    def test_none_or_not_a_picture(self):
        a, b = self.add("/file/1000/a.mkv", "paused"), self.add("/file/1000/b.mkv", "paused")
        a.referer, b.referer = self.server.url("/html/plain"), self.server.url("/html/fake")
        self.shown(a), self.shown(b)
        self.wait(lambda: all(self.pics._kept.get(t.id) for t in (a, b)))
        self.assertEqual([("none" in self.pics._load(t.id), self.shown(t)) for t in (a, b)], [(True, None), (True, None)])
        asked = len(self.server.seen)
        self.shown(a), self.shown(b)  # (not asked again)
        time.sleep(0.3)
        self.assertEqual(len(self.server.seen), asked)

    def test_never_while_private_or_turned_off(self):
        t = self.add("/file/1000/a.mkv", "paused")
        t.referer = self.server.url("/html/page")
        asked = len(self.server.seen)
        for private, fetch in ((True, True), (False, False)):
            self.settings.private_requests, self.settings.fetch_pictures = private, fetch
            self.assertIsNone(self.shown(t))
        time.sleep(0.4)
        self.assertEqual(len(self.server.seen), asked)

    def test_a_site_cannot_lead_it_into_this_network(self):
        self.settings.guard_local = True
        folder = Path(tempfile.mkdtemp(dir=self.tmp))
        asked = len(self.server.seen)
        self.assertIsNone(self.pics._fetch(self.server.url("/blob/pic.png?ctype=image/png"), "https://www.example.com/page", folder))
        self.assertEqual(len(self.server.seen), asked)
        with mock.patch.object(pictures, "page_picture", return_value="http://192.168.1.1/x.png"), \
                mock.patch("downstream.engine.http.open_stream") as fetch:
            fetch.return_value = mock.Mock(headers={"Content-Type": "text/html"}, read=mock.Mock(side_effect=[b"<html>", b""]),
                                           url="https://www.example.com/page")
            self.assertEqual(self.pics._from_page("https://www.example.com/page"), "")

    def test_the_files_own_picture_then_takes_its_place(self):
        t = self.add("/file/1000/photo.png", "paused")
        t.referer = self.server.url("/html/page")
        self.wait(lambda: self.shown(t) is not None)
        page_one, _ = self.shown(t)
        os.makedirs(t.folder, exist_ok=True)
        Path(t.path).write_bytes(picture(200, 200, (10, 200, 90)))
        t.status = Status.COMPLETED
        self.wait(lambda: self.shown(t) and self.pics._load(t.id)["from"] == "file")  # (asked for as it's drawn again)
        self.wait(lambda: self.shown(t) is not None)
        self.assertNotEqual(self.shown(t)[0], page_one)
        doc = self.add("/file/1000/notes.txt", "paused")  # (Windows has no picture of a text file: the page's stays)
        doc.referer = self.server.url("/html/page")
        self.wait(lambda: self.shown(doc) is not None)
        Path(doc.path).write_text("just words")
        doc.status = Status.COMPLETED
        self.assertIn("file", self.pics._sources(doc))
        self.shown(doc)
        self.wait(lambda: self.shown(doc) and self.pics._load(doc.id).get("tried"))
        self.assertEqual(self.pics._load(doc.id)["from"], "page")
        self.assertIsNotNone(self.shown(doc))

    def test_forgotten_when_it_is_gone_for_good(self):
        t = self.add("/file/1000/a.mkv", "paused")
        t.referer = self.server.url("/html/page")
        kept = Path(self.tmp) / "pictures" / f"{t.id}.dat"
        self.wait(lambda: self.shown(t) is not None and kept.exists())  # (it's shown just before it's written)
        self.mgr.remove([t])
        self.assertTrue(kept.exists())  # (it can still be put back)
        self.mgr.forget_removed()
        self.assertFalse(kept.exists())

    def test_its_feed_address_is_kept_encrypted(self):
        t = self.add("/file/1000/one.mp3", "paused")
        t.picture_url = "https://cdn.example.com/art.png?token=verysecret"
        self.mgr.save()
        self.assertNotIn("verysecret", self.state.read_text(encoding="utf-8"))
        again = self.make_manager()
        again.load()
        self.addCleanup(again.close)
        self.assertEqual(again.get(t.id).picture_url, t.picture_url)


class TileTests(test_looks.WindowTests):
    def make(self, **settings):
        app = super().make(**{"layout": "sections", **settings})
        app.root.geometry("1200x800+0+0")
        app.root.attributes("-alpha", 0.0)
        app.root.deiconify()
        self.pump(0.3)
        return app

    def images(self, cv) -> set:
        return {cv.itemcget(i, "image") for i in cv.find_all() if cv.type(i) == "image"}

    def test_the_tiles_show_them(self):
        for look in ("modernized", "legacy"):
            with self.subTest(look):
                app = self.make(look=look)
                px = app.theme.px
                a, b, c = self.add_tasks(3)
                a.status = Status.DOWNLOADING
                r = px(6) if app.theme.modern_layout else 0  # (rounded in Modernized too)
                pics = app.manager.pictures
                with mock.patch.object(pics, "_want"):  # (nothing is looked for)
                    for t, icon, w, h in ((a, False, px(126), px(60)), (a, False, px(160), px(75)), (b, True, px(126), px(60))):
                        kept = pics._kept[t.id] = pics._kept.get(t.id) or {"from": "file", "icon": icon, "pictures": {}, "tried": True}
                        kept["pictures"][f"{w}x{h}x{r}"] = picture(w, h)
                    app.refresh()
                    app.shelf.draw(force=True)
                    app.shelf.banner.draw(force=True)
                    self.pump(0.1)
                shelf = app.shelf
                made = {key[0]: str(pic) for key, pic in shelf._pictures.items() if key[1] == px(126)}
                self.assertEqual(set(made), {a.id, b.id})
                self.assertTrue({made[a.id], made[b.id]} <= self.images(shelf.canvas))
                banner = [str(pic) for key, pic in shelf._pictures.items() if key[0] == a.id and key[1] == px(160)]
                self.assertTrue(banner and banner[0] in self.images(shelf.banner))
                texts = [shelf.canvas.itemcget(i, "text") for i in shelf.canvas.find_all() if shelf.canvas.type(i) == "text"]
                self.assertIn("ZIP", texts)  # (each still says what kind of file it is)
                self.assertEqual(texts.count(app.theme.glyph(CATEGORY_GLYPHS["Compressed"])), 1)  # (only c has its category's)
                app.manager.tasks.clear()
                app.quit()
                self.app = None

    def test_a_new_picture_is_drawn_when_it_comes(self):
        app = self.make()
        (t,) = self.add_tasks(1)
        pics = app.manager.pictures
        px = app.theme.px
        with mock.patch.object(pics, "_want"):
            app.refresh()
            self.pump(0.1)
            self.assertEqual(app.shelf._pictures, {})
            pics._kept[t.id] = {"from": "page", "icon": False, "pictures": {f"{px(126)}x{px(60)}x{px(6)}": picture(px(126), px(60))},
                                "tried": False}
            pics.version += 1
            app.refresh()
            self.pump(0.1)
        self.assertEqual([key[0] for key in app.shelf._pictures], [t.id])


for name in [n for n in dir(TileTests) if n.startswith("test_")]:  # (the others run in test_looks)
    if name not in TileTests.__dict__:
        setattr(TileTests, name, None)


if __name__ == "__main__":
    unittest.main()
