"""Feeds, and a watched folder."""

import os
import time
import unittest
from pathlib import Path
from unittest import mock

from downstream import backup, incoming
from downstream.config import Settings
from downstream.engine import Status
from downstream.ui import dialogs, feeds, widgets

from . import test_looks
from .fake_server import FakeServer
from .test_everyday import Everyday

BASE = "https://example.com/show/feed.xml"


def rss(*items: str, title: str = "The Show") -> bytes:
    return (f'<?xml version="1.0" encoding="utf-8"?><rss version="2.0"><channel><title>{title}</title>'
            f'<link>https://example.com/</link>{"".join(items)}</channel></rss>').encode()


def item(n: int, url: str = "", title: str = "", more: str = "") -> str:
    return (f'<item><title>{title or f"Episode {n}"}</title><guid>ep-{n}</guid><pubDate>Mon, 0{n} Jun 2026 08:00:00 +0200</pubDate>'
            f'<enclosure url="{url or f"/audio/{n}.mp3"}" type="audio/mpeg" length="1"/>{more}</item>')


class ParseTests(unittest.TestCase):
    def test_a_podcast(self):
        title, items = incoming.parse(rss(item(2), item(1, "https://cdn.example.org/one.mp3?x=1")), BASE)
        self.assertEqual(title, "The Show")
        self.assertEqual([(i.title, i.url) for i in items], [("Episode 2", "https://example.com/audio/2.mp3"),
                                                            ("Episode 1", "https://cdn.example.org/one.mp3?x=1")])
        self.assertEqual(time.gmtime(items[0].when)[:5], (2026, 6, 2, 6, 0))
        self.assertEqual([i.name() for i in items], ["Episode 2.mp3", "Episode 1.mp3"])
        self.assertEqual(len({i.id for i in items}), 2)

    def test_atom_and_media_rss(self):
        atom = (b'<feed xmlns="http://www.w3.org/2005/Atom"><title>News</title><entry><title>One: a/b</title><id>urn:1</id>'
                b'<updated>2026-06-01T10:00:00-02:30</updated><link rel="alternate" href="https://example.com/post"/>'
                b'<link rel="enclosure" href="files/a.zip"/><link rel="enclosure" href="files/b.zip"/></entry>'
                b'<entry><title>No file</title><id>urn:2</id><link href="https://example.com/page"/></entry></feed>')
        title, items = incoming.parse(atom, BASE)
        self.assertEqual((title, [i.url for i in items]), ("News", ["https://example.com/show/files/a.zip",
                                                                   "https://example.com/show/files/b.zip"]))
        self.assertEqual(time.gmtime(items[0].when)[:5], (2026, 6, 1, 12, 30))
        self.assertNotEqual(items[0].id, items[1].id)
        self.assertEqual(items[0].name(), "One_ a_b.zip")
        media = rss('<item><title>V</title><media:content xmlns:media="http://search.yahoo.com/mrss/" url="https://e.com/v.mp4"/></item>')
        self.assertEqual([i.url for i in incoming.parse(media, BASE)[1]], ["https://e.com/v.mp4"])

    def test_items_that_link_to_the_files(self):
        _, items = incoming.parse(rss("<item><title>A</title><link>https://e.com/a.iso</link></item>",
                                      "<item><title>B</title><link>https://e.com/b.html</link></item>",
                                      "<item><title>C</title><link>magnet:?xt=1</link></item>"), BASE)
        self.assertEqual([i.url for i in items], ["https://e.com/a.iso"])

    def test_what_is_not_one(self):
        for data in (b"", b"<html></html>", b"<rss", b"\xff\xfe\x00", b"<?xml version='1.0' encoding='nothing'?><rss/>"):
            with self.assertRaises(incoming.FeedError):
                incoming.parse(data, BASE)
        self.assertEqual(incoming.parse(rss(item(1, "javascript:alert(1)"), item(2, "file:///c:/x.mp3")), BASE)[1], [])

    def test_which_titles(self):
        for title, match, fits in (("Linux ISO 12", "", True), ("Linux ISO 12", "iso", True), ("Linux ISO 12", "iso 13", False),
                                   ("Linux ISO 12", "iso 13, linux", True), ("Linux ISO 12", "linux -iso", False),
                                   ("Linux ISO 12", "-beta", True), ("Linux ISO 12", " , ", True)):
            self.assertEqual(incoming.wanted(title, match), fits, (title, match))

    def test_how_it_is_kept(self):
        for odd in (None, "x", {}, {"url": "ftp://e.com/x"}, {"url": 3}):
            self.assertIsNone(incoming.clean(odd))
        f = incoming.clean({"url": " https://e.com/f ", "every": 7, "name": 5, "extra": 1})
        self.assertEqual((f["url"], f["every"], f["name"], f["add"], set(f) >= {"id", "queue"}), ("https://e.com/f", 60, "", True, True))
        self.assertNotIn("extra", f)


class FeedTests(Everyday):
    def setUp(self):
        super().setUp()
        self.mgr.stop_queue()
        self.path = Path(self.tmp) / "feeds.json"
        self.feeds = incoming.Feeds(self.mgr, self.path)
        self.told = []
        emit = self.mgr.emit
        mock.patch.object(self.mgr, "emit", lambda kind, what=None: (self.told.append((kind, what)), emit(kind, what))).start()
        self.addCleanup(mock.patch.stopall)
        self.settings.guard_local = False

    def feed(self, **kw) -> dict:
        self.where = f"/blob/{self.id()}/feed.xml"
        f = incoming.clean({"url": self.server.url(self.where), **kw})
        self.settings.feeds.append(f)
        return f

    def has(self, *items: str, **kw):
        self.server.httpd.blobs[self.where] = rss(*items, **kw)

    def test_what_is_new_is_added(self):
        f = self.feed(titles=True)
        self.has(item(2), item(1))
        self.assertEqual(self.feeds.check(f), [])  # (what's there already)
        self.assertEqual(self.mgr.tasks, [])
        self.assertEqual((self.feeds.title(f), self.feeds.state[f["id"]]["error"]), ("The Show", ""))
        self.has(item(4), item(3), item(2), item(1))
        self.assertEqual([i.title for i in self.feeds.check(f)], ["Episode 4", "Episode 3"])
        self.assertEqual([(t.filename, t.status) for t in self.mgr.tasks],
                         [("Episode 3.mp3", Status.QUEUED), ("Episode 4.mp3", Status.QUEUED)])  # (the older first)
        self.assertFalse(self.mgr.queue_running)
        self.assertEqual([k for k, _ in self.told if k == "feed"], ["feed"])
        self.assertEqual(self.feeds.check(f), [])
        again = incoming.Feeds(self.mgr, self.path)  # (the next time Downstream runs)
        self.assertEqual(again.check(f), [])
        self.has(item(5), item(4))
        self.assertEqual([i.title for i in again.check(f)], ["Episode 5"])
        self.assertNotIn(b"The Show", self.path.read_bytes())
        self.assertNotIn(b"ep-", self.path.read_bytes())

    def test_only_what_is_wanted_and_where(self):
        qid = self.mgr.add_queue("Podcasts")
        f = self.feed(match="special", queue=qid, folder=os.path.join(self.tmp, "pods"))
        self.has(item(1))
        self.feeds.check(f)
        self.has(item(3, title="A special one"), item(2), item(1))
        self.feeds.check(f)
        (t,) = self.mgr.tasks
        self.assertEqual((t.queue, os.path.basename(t.folder), t.url[-6:]), (qid, "pods", "/3.mp3"))
        self.mgr.remove_queue(qid)
        self.has(item(4, title="special too"))
        self.feeds.check(f)
        self.assertEqual(self.mgr.tasks[-1].queue, "")  # (its queue is gone)

    def test_only_telling(self):
        f = self.feed(add=False)
        self.has(item(1))
        self.feeds.check(f)
        self.has(item(2), item(1))
        self.feeds.check(f)
        self.assertEqual(self.mgr.tasks, [])
        ((kind, (title, items, _, added)),) = [x for x in self.told if x[0] == "feed"]
        self.assertEqual((title, [i.title for i in items], added), ("The Show", ["Episode 2"], False))
        self.assertEqual(len(self.feeds.take(f, items)), 1)
        self.assertEqual(self.feeds.take(f, items), [])  # (it's in the list)

    def test_one_that_cannot_be_read_has_no_first_look(self):
        f = self.feed()
        self.assertEqual(self.feeds.check(f), [])
        self.assertIn("404", self.feeds.state[f["id"]]["error"])
        self.server.httpd.blobs[self.where] = b"<html>maintenance</html>"
        self.feeds.check(f)
        self.assertEqual(self.feeds.state[f["id"]]["error"], "It isn't a feed")
        self.has(item(2), item(1))
        self.assertEqual(self.feeds.check(f), [])
        self.assertEqual(self.mgr.tasks, [])
        self.has(item(3), item(2))
        self.assertEqual(len(self.feeds.check(f)), 1)

    def test_when_it_looks(self):
        f, now = self.feed(every=15), time.time()
        self.assertTrue(self.feeds.due(f, now))
        self.has(item(1))
        self.feeds.check(f)
        self.assertFalse(self.feeds.due(f, now + 800))
        self.assertTrue(self.feeds.due(f, now + 1000))
        self.assertFalse(self.feeds.due({**f, "on": False}, now + 1000))
        with mock.patch.object(self.feeds, "check") as check:
            self.feeds.tick()
            self.assertFalse(check.called)
            self.feeds.state[f["id"]]["checked"] = now - 1000
            self.feeds.tick()
            self.assertEqual(check.call_args.args, (f,))

    def test_a_feed_does_not_lead_into_this_network(self):
        f = self.feed()
        self.settings.guard_local = True
        data = rss(item(2, "http://192.168.1.1/admin.mp3"), item(1, "https://cdn.example.com/a.mp3"))
        with mock.patch.object(self.feeds, "fetch", return_value=(data, BASE)):
            self.feeds.check(f)
        self.assertEqual([i.url for i in self.feeds.items[f["id"]]], ["https://cdn.example.com/a.mp3"])

    def test_private_requests_and_logins(self):
        f = self.feed()
        self.has(item(1))
        self.settings.remember_login(f["url"], "sam", "secret", plain=True)
        self.feeds.check(f)
        self.assertTrue([h for p, h in self.server.seen if p == self.where][-1].get("authorization"))
        self.settings.private_requests = True
        self.feeds.check(f)
        asked = [h for p, h in self.server.seen if p == self.where][-1]
        self.assertNotIn("authorization", asked)
        self.assertIn("Firefox", asked["user-agent"])

    def test_addresses_are_kept_encrypted(self):
        self.feed(url="https://e.com/feed?token=verysecret")
        path = Path(self.tmp) / "settings.json"
        self.settings.save(path)
        self.assertNotIn("verysecret", path.read_text())
        self.assertEqual(Settings.load(path).feeds, self.settings.feeds)
        self.assertNotIn("feeds", backup.make(self.mgr, False)["settings"])


class WatchedTests(Everyday):
    def setUp(self):
        super().setUp()
        self.mgr.stop_queue()
        self.folder = os.path.join(self.tmp, "drop")
        os.makedirs(self.folder)
        self.settings.watch_folder, self.settings.watch_dir = True, self.folder
        self.watch = incoming.WatchedFolder(self.mgr)

    def put(self, name: str, text: str, age: float = 60) -> str:
        path = os.path.join(self.folder, name)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        os.utime(path, (time.time() - age,) * 2)
        return path

    def test_links_go_in_the_queue_and_files_away(self):
        self.put("a.url", "[InternetShortcut]\nURL=https://example.com/a.zip\n", 90)
        self.put("b.txt", "see https://example.com/b.zip and\nhttps://example.com/c.zip https://example.com/a.zip", 60)
        self.put("notes.docx", "https://example.com/d.zip")
        self.put("new.txt", "https://example.com/e.zip", 0)  # (still being written)
        self.watch.tick()
        self.assertEqual([t.filename for t in self.mgr.tasks], ["a.zip", "b.zip", "c.zip"])
        self.assertTrue(all(t.status == Status.QUEUED for t in self.mgr.tasks))
        self.assertEqual(sorted(os.listdir(self.folder)), ["Added", "new.txt", "notes.docx"])
        self.put("b.txt", "https://example.com/f.zip")
        self.watch.tick()
        self.assertEqual(sorted(os.listdir(os.path.join(self.folder, "Added"))), ["a.url", "b (1).txt", "b.txt"])

    def test_metalink(self):
        self.put("x.meta4", '<metalink xmlns="urn:ietf:params:xml:ns:metalink"><file name="x.iso"><url>https://e.com/x.iso</url>'
                            f'<url>https://f.com/x.iso</url><hash type="sha-256">{"a" * 64}</hash></file></metalink>')
        self.put("bad.meta4", "<nothing/>")
        self.watch.tick()
        (t,) = self.mgr.tasks
        self.assertEqual((t.filename, t.mirrors, t.checksum_value), ("x.iso", ["https://f.com/x.iso"], "a" * 64))

    def test_one_that_cannot_be_put_away_is_read_once(self):
        path = self.put("a.txt", "https://example.com/a.zip")
        with mock.patch.object(incoming, "put_away", return_value=False):
            self.watch.tick()
            self.mgr.remove(list(self.mgr.tasks))
            self.watch.tick()
            self.assertEqual(self.mgr.tasks, [])
            self.put("a.txt", "https://example.com/b.zip", 30)
            self.watch.tick()
        self.assertEqual([t.filename for t in self.mgr.tasks], ["b.zip"])
        self.assertTrue(os.path.exists(path))

    def test_off_or_gone(self):
        self.put("a.txt", "https://example.com/a.zip")
        self.settings.watch_folder = False
        self.watch.tick()
        self.settings.watch_folder, self.settings.watch_dir = True, os.path.join(self.tmp, "nowhere")
        self.watch.tick()
        self.assertEqual(self.mgr.tasks, [])

    def test_it_runs_by_itself(self):
        thread = incoming.Incoming(self.mgr, Path(self.tmp))
        self.put("a.txt", "https://example.com/a.zip")
        thread.start()
        thread.wake()
        self.until(lambda: self.mgr.tasks)
        thread.stop()
        thread.join(10)
        self.assertFalse(thread.is_alive())


class WindowTests(test_looks.WindowTests):
    def setUp(self):
        super().setUp()
        real = widgets.Dialog.show
        patch = mock.patch.object(widgets.Dialog, "show", lambda d, focus=None, wait=None: real(d, focus, False))
        patch.start()
        self.addCleanup(patch.stop)

    def test_the_window(self):
        with FakeServer() as server:
            server.httpd.blobs["/blob/feed.xml"] = rss(item(2), item(1))
            for look in ("modernized", "legacy"):
                with self.subTest(look):
                    app = self.make(look=look)
                    app.settings.guard_local = False
                    d = app.feeds_dialog()
                    self.pump(0.1)
                    self.assertTrue(all(b.instate(["disabled"]) for b in d.needs_one + [d.download_button]))
                    with mock.patch.object(feeds.FeedDialog, "show", lambda f: f._ok() or f.result):
                        with mock.patch.object(feeds, "show_message") as said:
                            d._add()  # (no address)
                            self.assertTrue(said.called)
                            for w in d.winfo_children():
                                if isinstance(w, feeds.FeedDialog):
                                    w.destroy()
                        d._add(server.url("/blob/feed.xml"))
                    self.wait(lambda: len(d.items.get_children()) == 2)
                    (f,) = app.settings.feeds
                    self.assertEqual(d.list.item(f["id"], "values")[:2], ("The Show", "Every hour"))
                    self.assertEqual(d.what.cget("text"), "In The Show")
                    d.items.selection_set("1")
                    self.pump(0.05)
                    with mock.patch.object(app, "confirm") as confirm:
                        d._download()
                    self.assertEqual(confirm.call_args.args, ("1 added to the queue",))
                    self.assertEqual([t.filename for t in app.manager.tasks], ["1.mp3"])
                    self.assertEqual(d.items.item("1", "values")[2], "In the list")
                    d._toggle()
                    self.pump(0.1)
                    self.assertEqual((app.settings.feeds[0]["on"], d.toggle_button.cget("text")), (False, "Start"))
                    with mock.patch.object(feeds, "ask_yes_no", return_value=True):
                        d._remove()
                    self.assertEqual(app.settings.feeds, [])
                    app.manager.remove(list(app.manager.tasks))
                    app.quit()
                    self.app = None

    def test_what_is_said(self):
        app = self.make()
        f = incoming.clean({"url": "https://e.com/f"})
        items = [incoming.Item(str(n), f"Episode {n}", f"https://e.com/{n}.mp3") for n in (2, 1)]
        with mock.patch.object(app.toasts, "show") as show:
            feeds.said(app, ("The Show", items, f, True))
            self.assertEqual(show.call_args.args[:2], ("New in The Show", "Episode 2\nand 1 more"))
            app.settings.notify_names = False
            feeds.said(app, ("The Show", items, f, False))
            self.assertEqual(show.call_args.args[:2], ("New in a feed", "2 new"))
            show.call_args.kwargs["actions"][0][1]()
        self.assertEqual(len(app.manager.tasks), 2)
        app.settings.notify_names = True
        with mock.patch.object(app.toasts, "show") as show:
            app.manager.emit("watched", ("links.txt", list(app.manager.tasks)))
            app.manager.emit("watched", ("empty.txt", []))
            app._drain_events()
            self.assertEqual([c.args[:2] for c in show.call_args_list if c.args[0] != "Download failed"],
                             [("Added from your folder", "2 downloads from links.txt"), ("No links found", "empty.txt")])

    def test_settings(self):
        for look in ("modernized", "legacy"):
            app = self.make(look=look)
            d = dialogs.SettingsDialog(app, "automatic")
            self.pump(0.2)
            self.assertEqual(d.page_title.cget("text"), "Automatic")
            d.v["watch_folder"].set(True)
            d.v["watch_dir"].set(os.path.dirname(__file__))
            d._save()
            s = app.settings
            self.assertTrue(s.watch_folder and s.watch_dir)
            self.assertEqual(Settings.load(app.settings_path).watch_dir, s.watch_dir)
            app.settings_path.unlink()
            app.quit()
            self.app = None

    def wait(self, test, seconds=10):
        deadline = time.monotonic() + seconds
        while not test():
            self.assertLess(time.monotonic(), deadline)
            self.pump(0.05)


for name in [n for n in dir(WindowTests) if n.startswith("test_")]:  # (the others run in test_looks)
    if name not in WindowTests.__dict__:
        setattr(WindowTests, name, None)


if __name__ == "__main__":
    unittest.main()
