"""Windows' own theme, the bookmark, keys for any program, the drop window, and the command line."""

import argparse
import ctypes
import datetime
import os
import time
import unittest
import urllib.parse
from unittest import mock

from downstream import __main__ as entry
from downstream import commands, hotkey, install, winapi
from downstream.config import Settings
from downstream.engine import Status
from downstream.integration.server import IntegrationServer, call_running_instance
from downstream.ui import customize, dialogs, dropwindow, widgets
from downstream.ui import keys as keymap

from . import test_looks
from .test_everyday import Everyday

NOW = datetime.datetime(2026, 12, 1, 14, 0)


def parsed(*argv):
    parser = argparse.ArgumentParser()
    parser.add_argument("urls", nargs="*")
    commands.add_arguments(parser)
    return commands.given(parser.parse_args(list(argv)))


class CommandTests(unittest.TestCase):
    def test_times(self):
        for text, at in (("23:30", datetime.datetime(2026, 12, 1, 23, 30)), ("2:15", datetime.datetime(2026, 12, 2, 2, 15)),
                         ("3pm", datetime.datetime(2026, 12, 1, 15, 0)), ("2026-12-31 23:30", datetime.datetime(2026, 12, 31, 23, 30)),
                         ("2027-1-2T05:00", datetime.datetime(2027, 1, 2, 5, 0))):
            self.assertEqual(commands.when(text, NOW), at.timestamp(), text)
        for text in ("", "soon", "25:00", "2026-11-30 10:00", "2026-13-01 10:00", "2026-12-01 13:00"):
            with self.assertRaises(ValueError, msg=text):
                commands.when(text, NOW)

    def test_what_is_given(self):
        self.assertEqual(parsed("https://e.com/a"), (None, ""))
        self.assertEqual(parsed("https://e.com/a", "--start", "ask"), (None, ""))
        self.assertEqual(parsed("https://e.com/a", "--limit", "2MB", "--priority", "high", "--tag", "a", "--tag", "b"),
                         ({"start": "queue", "priority": 1, "limit": 2 * 1024 ** 2, "tags": ["a", "b"]}, ""))
        (o, wrong) = parsed("https://e.com/a", "--folder", "here", "--filename", "a:b.zip", "--connections", "99", "--start", "now")
        self.assertEqual((o["folder"], o["filename"], o["connections"], o["start"], wrong),
                         (os.path.abspath("here"), "a_b.zip", 32, "now", ""))
        for argv, why in ((["--folder", "x"], "there isn't one"), (["u", "--limit", "fast"], "isn't a speed"),
                          (["u", "v", "--filename", "x"], "for one link"), (["u", "--start-at", "never"], "isn't a time"),
                          (["u", "--checksum", "abc"], "64 hexadecimal"), (["u", "--start", "ask", "--tag", "x"], "shows the Add window")):
            got, wrong = parsed(*argv)
            self.assertIsNone(got)
            self.assertIn(why, wrong)

    def test_what_is_accepted(self):
        for odd in (None, "x", {}, {"start": "ask"}, {"start": 1}):
            self.assertIsNone(commands.clean(odd))
        self.assertEqual(commands.clean({"start": "now", "folder": "relative", "priority": 7, "connections": True, "limit": -5, "at": "x",
                                         "checksum": "zz", "tags": ["a", 1], "when_done": "run", "queue": " Films "}),
                         {"start": "now", "priority": 1, "limit": 0, "tags": ["a"], "queue": "Films"})

    def test_a_web_page_cannot_give_options(self):
        for link in ("downstream://add?url=https%3A%2F%2Fe.com%2Fa%20--start%20now", "--start", "downstream://add?url=--folder"):
            with mock.patch.object(entry, "Settings"), mock.patch.object(entry, "load_or_create_key", return_value="k"), \
                    mock.patch.object(entry, "find_running_instance", return_value=True), \
                    mock.patch.object(entry, "call_running_instance") as call, mock.patch.object(entry.updates, "tidy"), \
                    mock.patch.object(entry.logging.handlers, "RotatingFileHandler"), mock.patch.object(entry.logging, "basicConfig"):
                entry.main(["--link", link])
            self.assertEqual(call.call_args.args[1], "/show")
        with mock.patch.object(entry, "Settings"), mock.patch.object(entry, "load_or_create_key", return_value="k"), \
                mock.patch.object(entry, "find_running_instance", return_value=True), \
                mock.patch.object(entry, "call_running_instance") as call, mock.patch.object(entry.updates, "tidy"), \
                mock.patch.object(entry.logging.handlers, "RotatingFileHandler"), mock.patch.object(entry.logging, "basicConfig"):
            entry.main(["https://e.com/a", "--start", "paused"])
            self.assertEqual((call.call_args.args[1], call.call_args.args[2]["options"]), ("/add", {"start": "paused"}))
            entry.main(["--start-queue", "Films"])
            self.assertEqual(call.call_args.args[1:3], ("/command", {"command": "start_queue", "path": "Films"}))
            entry.main(["--stop-queue"])
            self.assertEqual(call.call_args.args[2], {"command": "stop_queue", "path": ""})

    def test_without_a_console(self):
        with mock.patch.object(entry.sys, "stderr", None), mock.patch.object(winapi, "message_box") as box:
            with self.assertRaises(SystemExit):
                entry.main(["https://e.com/a", "--limit", "fast"])
        self.assertEqual(box.call_count, 1)
        self.assertIn("isn't a speed", box.call_args.args[0])


class AddingTests(Everyday):
    def test_as_it_says(self):
        qid = self.mgr.add_queue("Films")
        self.mgr.stop_queue()
        at = time.time() + 5000
        (t,), said = commands.add(self.mgr, [self.server.url("/file/20000/x.bin")], {
            "start": "queue", "queue": "films", "folder": os.path.join(self.tmp, "f"), "filename": "y.bin", "priority": -1,
            "connections": 3, "limit": 5000, "referer": "https://e.com/", "checksum": "a" * 64, "tags": ["b", "B", "c"], "at": at})
        self.assertEqual((t.queue, os.path.basename(t.folder), t.filename, t.priority, t.connections, t.speed_limit, t.referer,
                          t.checksum_value, t.tags, t.start_at, said),
                         (qid, "f", "y.bin", -1, 3, 5000, "https://e.com/", "a" * 64, ["b", "c"], at, ""))
        (t,), said = commands.add(self.mgr, [self.server.url("/file/20001/z.bin")], {"start": "paused", "queue": "nowhere"})
        self.assertEqual((t.status, t.queue), (Status.PAUSED, ""))
        self.assertIn("no queue called “nowhere”", said)
        (t,), _ = commands.add(self.mgr, [self.server.url("/file/20002/n.bin")], {"start": "now"})
        self.until(lambda: t.status == Status.COMPLETED)

    def test_over_the_local_api(self):
        got = []
        server = IntegrationServer(test_looks._free_port(), lambda kind, what: got.append((kind, what)), lambda: True, key="k" * 64)
        self.assertTrue(server.start())
        try:
            items = {"items": [{"url": "https://e.com/a"}]}
            call_running_instance(server.port, "/add", {**items, "options": {"start": "now", "folder": "C:\\x", "run": "calc"}}, key="k" * 64)
            self.assertEqual(got[-1][1]["options"], {"start": "now", "folder": "C:\\x"})
            call_running_instance(server.port, "/add", {**items, "options": {"start": "ask"}}, key="k" * 64)
            self.assertNotIn("options", got[-1][1])
            import http.client
            import json

            for headers in ({"X-Downstream-Client": "extension"}, {"X-Downstream-Client": "x", "Origin": "chrome-extension://abc"}):
                c = http.client.HTTPConnection("127.0.0.1", server.port)
                c.request("POST", "/add", json.dumps({**items, "options": {"start": "now"}}),
                          {"Content-Type": "application/json", "X-Downstream-Key": "k" * 64, **headers})
                self.assertEqual(c.getresponse().status, 200)
                self.assertNotIn("options", got[-1][1])  # (an extension doesn't get to)
                c.close()
        finally:
            server.stop()


class HotkeyTests(unittest.TestCase):
    def test_keys(self):
        for key, code in (("D", 0x44), ("5", 0x35), ("F1", 0x70), ("F12", 0x7B), ("Space", 0x20), ("Up", 0x26), ("F13", 0), ("Nope", 0)):
            self.assertEqual(hotkey.key_code(key), code, key)
        self.assertTrue(keymap.allowed("anywhere", "Ctrl+Alt+D") and keymap.allowed("add", "Ctrl+D"))
        self.assertFalse(keymap.allowed("anywhere", "Ctrl+C") or keymap.allowed("anywhere", "F5"))
        self.assertEqual(keymap.current({"anywhere": "Ctrl+C"})["anywhere"], "")
        self.assertEqual(keymap.current({"anywhere": "Ctrl+Alt+D"})["anywhere"], "Ctrl+Alt+D")

    @unittest.skipUnless(winapi.IS_WINDOWS, "Windows only")
    def test_pressing_them(self):
        pressed = []
        keys = "Ctrl+Alt+Shift+F11"
        h = hotkey.Hotkey(keys, lambda: pressed.append(1))
        if not h.begin():
            self.skipTest("those keys are taken here")
        second = hotkey.Hotkey(keys, lambda: None)
        self.assertFalse(second.begin())  # (they're taken now)
        ctypes.windll.user32.PostThreadMessageW(h._id, 0x0312, 1, 0)
        deadline = time.monotonic() + 3
        while not pressed and time.monotonic() < deadline:
            time.sleep(0.02)
        self.assertEqual(pressed, [1])
        h.stop()
        self.assertFalse(h.is_alive())
        third = hotkey.Hotkey(keys, lambda: None)
        self.assertTrue(third.begin())
        third.stop()


class BookmarkTests(unittest.TestCase):
    def test_what_it_sends_is_taken(self):
        self.assertTrue(customize.BOOKMARK.startswith("javascript:void(location.href='downstream://add?url='+"))
        page = "https://example.com/watch?v=1&list=a b#x"
        link = "downstream://add?url=" + urllib.parse.quote(page.replace(" ", "%20"), safe="")
        self.assertEqual(install.parse_link(link), page.replace(" ", "%20"))


class PlaceTests(unittest.TestCase):
    def test_it_stays_on_the_screen(self):
        areas = lambda x, y: (0, 0, 1920, 1040)  # noqa: E731
        for saved, at in (("100,200", (100, 200)), ("-500,9000", (0, 940)), ("1900,0", (1820, 0)), ("", None), ("x,y", None), ("1", None)):
            self.assertEqual(dropwindow.place(saved, 100, areas), at, saved)


class WindowTests(test_looks.WindowTests):
    def setUp(self):
        super().setUp()
        real = widgets.Dialog.show
        patch = mock.patch.object(widgets.Dialog, "show", lambda d, focus=None, wait=None: real(d, focus, False))
        patch.start()
        self.addCleanup(patch.stop)

    def test_as_windows(self):
        for look in ("modernized", "legacy"):
            with self.subTest(look), mock.patch.object(winapi, "shown_theme", lambda name: self.windows if name == "system" else name):
                self.windows = "light"
                app = self.make(look=look, theme="system")
                self.assertEqual((app.settings.theme, app.theme.name), ("system", "light"))
                self.windows = "dark"
                self.pump(1.6)
                self.assertEqual((app.settings.theme, app.theme.name), ("system", "dark"))
                d = dialogs.SettingsDialog(app, "appearance")
                self.pump(0.1)
                self.assertEqual(d.theme_var.get(), "Same as Windows")
                d._save()
                self.assertEqual(app.settings.theme, "system")
                app.set_theme("light")
                self.windows = "dark"
                self.pump(1.2)
                self.assertEqual(app.theme.name, "light")
                app.quit()
                self.app = None

    def test_what_windows_says(self):
        self.assertIn(winapi.shown_theme("system"), ("dark", "light"))
        self.assertEqual((winapi.shown_theme("dark"), winapi.shown_theme("light")), ("dark", "light"))

    def test_the_drop_window(self):
        with mock.patch.object(winapi, "busy_screen", lambda: self.busy):
            for look in ("modernized", "legacy"):
                with self.subTest(look):
                    self.busy = False
                    app = self.make(look=look)
                    app.set_drop_window(True)
                    w = app.drop_window
                    self.pump(0.2)
                    self.assertTrue(w.winfo_viewable() and w.overrideredirect() and w.attributes("-topmost"))
                    self.assertEqual((w.winfo_width(), w.winfo_height()), (w.winfo_reqwidth(),) * 2)
                    (t,) = self.add_tasks(1)
                    with mock.patch.object(app, "_dropped") as dropped:
                        w.drop.events.extend([("enter", True), ("leave",), ("links", ["https://e.com/a"])])
                        self.pump(0.3)
                    self.assertEqual(dropped.call_args.args, ("links", ["https://e.com/a"]))
                    e = mock.Mock(x_root=500, y_root=500)
                    with mock.patch.object(app, "bring_to_front") as front:
                        w._press(e)
                        w._release(e)
                        self.assertTrue(front.called)
                        front.reset_mock()
                        w._press(e)
                        w._move(mock.Mock(x_root=440, y_root=430))
                        self.pump(0.1)
                        w._release(e)
                        self.assertFalse(front.called)
                    self.assertEqual(app.settings.drop_at, f"{w.winfo_x()},{w.winfo_y()}")
                    self.busy = True
                    w.show_progress()
                    self.pump(0.1)
                    self.assertFalse(w.winfo_viewable())
                    self.busy = False
                    w.show_progress()
                    self.pump(0.1)
                    self.assertTrue(w.winfo_viewable())
                    app.set_theme("light")
                    self.pump(0.3)
                    self.assertIsNot(app.drop_window, w)  # (made again, in those colours)
                    self.assertFalse(w.winfo_exists())
                    app.set_drop_window(False)
                    self.assertIsNone(app.drop_window)
                    app.set_theme("dark")
                    app.quit()
                    self.app = None

    def test_keys_for_any_program(self):
        app = self.make()
        with mock.patch("downstream.ui.main_window.Hotkey") as made:
            made.return_value.keys, made.return_value.begin.return_value = "Ctrl+Alt+D", True
            new = app.settings.copy()
            new.keys = {"anywhere": "Ctrl+Alt+D"}
            app.apply_settings(new)
            self.assertEqual(made.call_args.args[0], "Ctrl+Alt+D")
            with mock.patch.object(app, "add_from_clipboard") as add, mock.patch.object(app, "bring_to_front"):
                made.call_args.args[1]()
                app._drain_api()
            self.assertTrue(add.called)
            made.return_value.begin.return_value = False
            new = app.settings.copy()
            new.keys = {"anywhere": "Ctrl+Alt+E"}
            with mock.patch.object(app.toasts, "show") as show:
                app.apply_settings(new)
            self.assertEqual(show.call_args.args[0], "Those keys are taken")
            made.return_value.keys = "Ctrl+Alt+E"
            new = app.settings.copy()
            new.keys = {}
            app.apply_settings(new)
            self.assertTrue(made.return_value.stop.called)
            self.assertIsNone(app.hotkey)

    def test_choosing_them(self):
        app = self.make()
        d = customize.KeysDialog(app)
        d.list.selection_set("anywhere")
        for keys, ok in (("Ctrl+C", False), ("Ctrl+Alt+D", True)):
            d._ask()
            with mock.patch.object(keymap, "from_event", return_value=keys):
                d._pressed(mock.Mock(keysym="d"))
            self.assertEqual(d.changed.get("anywhere", ""), keys if ok else "")
        self.assertEqual(d.list.set("anywhere", "keys"), "Ctrl+Alt+D")

    def test_links_from_the_command_line(self):
        app = self.make()
        app.manager.stop_queue()
        with mock.patch.object(app.toasts, "show") as show:
            app._api_request("add", {"items": [{"url": "https://e.com/a.zip"}, {"url": "nonsense"}], "client": "local",
                                     "options": {"start": "queue", "tags": ["x"]}})
            app._api_request("command", {"command": "start_queue", "path": "Nowhere"})
            app._drain_api()
        self.assertEqual([(t.filename, t.tags) for t in app.manager.tasks], [("a.zip", ["x"])])
        self.assertEqual([c.args[0] for c in show.call_args_list], ["Download added", "Not added", "No such queue"])
        qid = app.manager.add_queue("Films")
        app.manager.stop_queue(qid)
        app._api_request("command", {"command": "start_queue", "path": "films"})
        app._drain_api()
        self.assertTrue(app.manager.queue_is_running(qid))
        app._api_request("command", {"command": "stop_queue", "path": "Films"})
        app._drain_api()
        self.assertFalse(app.manager.queue_is_running(qid))

    def test_the_bookmarks_window(self):
        for look in ("modernized", "legacy"):
            app = self.make(look=look)
            d = customize.BookmarkDialog(app.root, app)
            d.show()
            self.pump(0.1)
            d._copy()
            self.assertEqual((d.copy.cget("text"), app.root.clipboard_get()), ("Copied", customize.BOOKMARK))
            app.quit()
            self.app = None

    def test_the_settings_keep_them(self):
        path = self.home / "kept.json"
        s = Settings(theme="system", drop_window=True, drop_at="5,6", keys={"anywhere": "Ctrl+Alt+D"})
        s.save(path)
        self.assertEqual((Settings.load(path).theme, Settings.load(path).drop_window, Settings.load(path).drop_at), ("system", True, "5,6"))


for name in [n for n in dir(WindowTests) if n.startswith("test_")]:  # (the others run in test_looks)
    if name not in WindowTests.__dict__:
        setattr(WindowTests, name, None)


if __name__ == "__main__":
    unittest.main()
