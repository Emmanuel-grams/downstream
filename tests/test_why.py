"""What the window says about a download that's trying again or failed, and choosing the number of connections."""

import time
import tkinter as tk
import unittest
from tkinter import ttk
from unittest import mock

from downstream.engine import Status
from downstream.engine import http as engine_http
from downstream.ui import dialogs, widgets

from .test_looks import WindowTests as _WindowTests

MB = 1024 * 1024


class WhyTests(_WindowTests):
    """(With WindowTests' ways of opening a window; its own tests aren't run again here.)"""

    def open(self, make):
        real_show = widgets.Dialog.show
        with mock.patch.object(widgets.Dialog, "show", lambda d, focus=None, wait=None: real_show(d, focus, False)):
            d = make()
        self.pump(0.1)
        return d

    def failing(self, task, problem, error, waiting=False):
        task.status = Status.CONNECTING if waiting else Status.FAILED
        task.retry_at = time.time() + 30 if waiting else None
        task.problem, task.error = problem, error
        self.app.refresh()
        self.app.update_details(force=True)
        self.pump(0.05)

    def test_the_reason_is_shown(self):
        for look in ("modernized", "legacy"):
            with self.subTest(look):
                app = self.make(look=look)
                app.root.geometry("1240x760")
                task = self.add_tasks(1)[0]
                app.tree.selection_set(task.id)
                busy = "The site is busy or limits downloads (503)"
                app.manager.network.host("127.0.0.1").refused(2, time.monotonic())
                self.failing(task, "busy", busy, waiting=True)
                self.assertRegex(app.status_text(task), r"^Retrying in (29|30)s · The site is busy or limits downloads")
                self.assertIn("The next try uses at most 2 connections.", app.d_stats.cget("text"))
                row = app.tree.item(task.id)["values"]
                self.assertTrue(any("Retrying in" in str(v) and "The site" in str(v) for v in row), row)
                app.manager.network.host("127.0.0.1").refused(1, time.monotonic())
                self.assertEqual(app.advice(task), "The next try uses 1 connection.")
                task.connections = 16
                self.assertEqual(app.advice(task), "It may allow fewer connections: try Automatic, or 1, in Properties.")
                task.connections = 0
                self.assertEqual(str(app.d_open.cget("text")), "Open")
                # failed: what might work instead
                with mock.patch("webbrowser.open") as opened:
                    for problem in ("page", "busy", "reset", "cut", "denied"):
                        self.failing(task, problem, "No")
                        self.assertEqual(str(app.d_open.cget("text")), "Open in browser", problem)
                        self.assertFalse("disabled" in str(app.d_open.state()), problem)
                        app._details_open()
                        opened.assert_called_with("http://127.0.0.1:9/file0.zip")
                    task.referer = "https://example.com/page"
                    app._details_open()
                    opened.assert_called_with("https://example.com/page")
                    for problem in ("server", "network", ""):
                        self.failing(task, problem, "No")
                        self.assertEqual(str(app.d_open.cget("text")), "Open", problem)
                        self.assertTrue(app.d_open.instate(["disabled"]), problem)
                    task.url, task.referer = "ftp://127.0.0.1/x", "javascript:alert(1)"
                    self.assertEqual(app.browser_address(task), "", "only web addresses go to a browser")
                    opened.reset_mock()
                    app.open_in_browser(task)
                    opened.assert_not_called()
                    self.failing(task, "page", "The site sent a web page instead of the file")
                    self.assertTrue(app.d_open.instate(["disabled"]))
                advised = {p: bool(self.failing(task, p, "x") or app.advice(task))
                           for p in ("busy", "reset", "cut", "server", "network", "page", "denied", "")}
                self.assertEqual([p for p, some in advised.items() if not some], ["denied", ""])
                task.status = Status.PAUSED
                self.assertEqual(app.advice(task), "")
                d = self.open(lambda: (self.failing(task, "busy", busy, waiting=True),
                                       dialogs.PropertiesDialog(app, task))[1])
                self.assertTrue(any("The site is busy" in str(w.cget("text")) and "next try" in str(w.cget("text"))
                                    for w in self.all_widgets(d) if isinstance(w, ttk.Label)))
                d.destroy()
                app.quit()
                self.app = None

    def test_long_reasons_do_not_push_the_buttons(self):
        for look in ("modernized", "legacy"):
            app = self.make(look=look)
            app.root.geometry("1000x700+40+40")
            app.root.attributes("-alpha", 0.0)
            app.root.deiconify()
            task = self.add_tasks(1)[0]
            app.tree.selection_set(task.id)
            self.failing(task, "network", "Network error: " + "something went wrong " * 12, waiting=True)
            self.pump(0.3)
            app.update_details()
            self.pump(0.1)
            shown = str(app.d_status.cget("text"))
            self.assertTrue(shown.endswith("…"), shown)
            self.assertLessEqual(app.d_status.winfo_rootx() + app.d_status.winfo_reqwidth(), app._d_buttons.winfo_rootx())
            self.assertTrue(app._d_status_full.startswith("Retrying in"))
            self.assertIn(task.error, app.d_stats.cget("text"), "it's all in the row below")
            self.assertEqual([str(c) for c in app.tree.cget("displaycolumns")][-1], "status" if look in ("modern", "modernized") else
                             "added")
            self.assertLessEqual(sum(app.tree.column(c, "width") for c in
                                     ["#0", *map(str, app.tree.cget("displaycolumns"))]), app.tree.winfo_width() + 2)
            self.assertLessEqual(app._d_buttons.winfo_rootx() + app._d_buttons.winfo_width(),
                                 app.root.winfo_rootx() + app.root.winfo_width())
            app.quit()
            self.app = None

    def test_the_columns_fit_whatever_the_width_was(self):
        for look in ("modernized", "legacy"):
            for first in ("900x640+0+0", "960x640+0+0", "980x640+0+0", "1180x740+0+0"):
                with self.subTest(look=look, first=first):
                    app = self.make(look=look, geometry=first)
                    app.root.attributes("-alpha", 0.0)
                    app.root.deiconify()
                    for then in ("", "1000x700+0+0", "940x700+0+0"):
                        if then:
                            app.root.geometry(then)
                        self.pump(0.3)
                        wide = sum(app.tree.column(c, "width") for c in ["#0", *map(str, app.tree.cget("displaycolumns"))])
                        self.assertLessEqual(wide, app.tree.winfo_width() + 2, then)

    def test_the_notification(self):
        app = self.make()
        task = self.add_tasks(1)[0]
        task.status, task.error, task.problem = Status.FAILED, "The site sent a web page instead of the file", "page"
        with mock.patch.object(app.toasts, "show") as show, mock.patch("webbrowser.open") as opened:
            app.manager.emit("failed", task)
            self.pump(1.2)
            actions = dict(show.call_args.kwargs["actions"])
            self.assertEqual(list(actions), ["Open in browser", "Retry"])
            actions["Open in browser"]()
            opened.assert_called_once_with(task.url)
            task.problem = "server"
            app.manager.emit("failed", task)
            self.pump(1.2)
            self.assertEqual([name for name, _ in show.call_args.kwargs["actions"]], ["Retry"])


class ConnectionsTests(_WindowTests):
    open = WhyTests.open

    def test_choices(self):
        app = self.make()
        self.assertEqual(app.settings.connections, 0)
        var = tk.StringVar(app.root)
        for typed, got in (("Automatic", 0), ("automatic", 0), (" AUTO ", 0), ("0", 0), ("6", 6), ("99", 32), ("-3", 1),
                           ("", 5), ("lots", 5), ("7.9", 7)):
            var.set(typed)
            self.assertEqual(dialogs.chosen_connections(var, 5), got, typed)
        self.assertEqual([dialogs.task_connections(c, s) for c, s in ((0, 0), (8, 8), (0, 8), (4, 0), (4, 8))],
                         [0, 0, -1, 4, 4])
        self.assertEqual([dialogs.connections_label(n) for n in (0, -1, 8)], ["Automatic", "Automatic", "8"])

    def test_in_every_window(self):
        for look in ("modernized", "legacy"):
            with self.subTest(look):
                app = self.make(look=look)
                app.manager.stop_queue()
                d = self.open_settings(app, "connection")
                self.assertEqual(d.v["connections"].get(), "Automatic")
                d.v["connections"].set("6")
                d._save()
                self.pump(0.05)
                self.assertEqual(app.settings.connections, 6)
                # the Add window: the setting, automatic for this one, or another number
                for choice, kept in ((None, 0), ("Automatic", -1), ("12", 12)):
                    a = self.open(lambda: dialogs.AddDialog(app, url=f"http://127.0.0.1:9/{look}-{choice}.zip"))
                    self.assertEqual(a.conn_var.get(), "6")
                    if choice:
                        a.conn_var.set(choice)
                    a._submit("queue")
                    self.pump(0.05)
                    self.assertEqual(app.manager.tasks[-1].connections, kept)
                auto, twelve = app.manager.tasks[-2:]
                self.assertTrue(auto.automatic)
                p = self.open(lambda: dialogs.PropertiesDialog(app, auto))
                self.assertEqual(p.conn_var.get(), "Automatic")
                p.conn_var.set("3")
                p._save()
                self.assertEqual(auto.connections, 3)
                p = self.open(lambda: dialogs.PropertiesDialog(app, twelve))
                self.assertEqual(p.conn_var.get(), "12")
                p.conn_var.set("6")
                p._save()
                self.assertEqual(twelve.connections, 0, "the same as the setting: it follows it")
                b = self.open(lambda: dialogs.BatchDialog(app, text=f"http://127.0.0.1:9/{look}-b[1-2].zip"))
                b.conn_var.set("Automatic")
                b.mode_var.set("paused")
                b._submit()
                self.pump(0.05)
                self.assertEqual([t.connections for t in app.manager.tasks[-2:]], [-1, -1])
                d = self.open_settings(app, "connection")
                self.assertEqual(d.v["connections"].get(), "6")
                d.v["connections"].set("Automatic")
                d._save()
                self.pump(0.05)
                self.assertEqual(app.settings.connections, 0)
                app.quit()
                self.app = None

    def test_the_recommended_number(self):
        app = self.make()
        a = self.open(lambda: dialogs.AddDialog(app, url="http://127.0.0.1:9/a.zip"))
        result = engine_http.ProbeResult("http://127.0.0.1:9/a.zip", 206, 900 * MB, True, "a.zip", "application/zip", "", "")
        a._show_probe("ok", result)
        self.assertIn("4 connections recommended", a.info_label.cget("text"))
        app.manager.network.speed = 30 * MB
        a._show_probe("ok", result)
        self.assertIn("8 connections recommended", a.info_label.cget("text"))
        result.resumable = False
        a._show_probe("ok", result)
        self.assertIn("1 connection recommended", a.info_label.cget("text"))
        a.destroy()
        d = self.open_settings(app, "connection")
        self.assertTrue(any("30.0 MB/s" in str(w.cget("text")) for w in self.all_widgets(d) if isinstance(w, ttk.Label)))
        d.destroy()

    def test_shown_while_downloading(self):
        app = self.make()
        task = self.add_tasks(1)[0]
        app.tree.selection_set(task.id)
        task.status, task.size, task.downloaded = Status.DOWNLOADING, 100, 5
        with mock.patch.object(type(task), "is_running", True):
            app.update_details(force=True)
            self.assertIn("0 of 4 connections (automatic)", app.d_stats.cget("text"))
            task.connections = 9
            app.update_details(force=True)
            self.assertIn("0 of 9 connections", app.d_stats.cget("text"))
            self.assertNotIn("automatic", app.d_stats.cget("text"))
        task.status = Status.PAUSED


# (the tests above only: not WindowTests' own again)
for _cls in (WhyTests, ConnectionsTests):
    for _name in [n for n in dir(_WindowTests) if n.startswith("test_")]:
        if _name not in _cls.__dict__:
            setattr(_cls, _name, None)
del _WindowTests, _cls

if __name__ == "__main__":
    unittest.main()
