"""The Privacy page of Settings, and what the window says about it."""

import time
import unittest
from tkinter import ttk
from unittest import mock

from downstream import privacy
from downstream.engine import Status, route
from downstream.engine.errors import DownloadError
from downstream.ui import dialogs, main_window, widgets

from .test_looks import WindowTests as _WindowTests

S = privacy.Sighting
ADAPTERS = [route.Adapter("Ethernet", "Realtek", 5, 5, ("192.168.1.5",), True),
            route.Adapter("Loopback", "", 1, 1, ("127.0.0.1",), True, True),
            route.Adapter("Work VPN", "WireGuard Tunnel", 9, 9, ("10.2.0.2",), True)]


class PrivacyPageTests(_WindowTests):
    """(With WindowTests' ways of opening a window; its own tests aren't run again here.)"""

    def page(self, look="modernized", **settings):
        app = self.make(look=look, **settings)
        with mock.patch.object(route, "adapters", lambda: ADAPTERS):
            return app, self.open_settings(app, "privacy")

    def test_choosing_and_saving(self):
        for look in ("modernized", "legacy"):
            with self.subTest(look):
                app, d = self.page(look)
                self.assertEqual(d.notebook.tab("current", "text"), "Privacy")
                combo = d.adapter_box
                self.assertEqual(combo.cget("values"), ("Work VPN", "Ethernet"), "the VPN first, and not this PC itself")
                self.assertEqual(d.adapter_var.get(), "Work VPN", "the likely one")
                for way, label in dialogs.HIDE_LABELS.items():
                    d.hide_var.set(label)
                    self.assertEqual(d.hide_note.cget("text"), dialogs.HIDE_NOTES[way])
                    self.assertEqual(bool(combo.winfo_manager()), way == "vpn", "only asked for when it matters")
                d.hide_var.set(dialogs.HIDE_LABELS["vpn"])
                d.v["private_requests"].set(True)
                d.v["notify_names"].set(False)
                d.v["mark_source"].set(False)
                d.v["guard_local"].set(False)
                with mock.patch.object(app.manager, "reroute", return_value=0) as reroute:
                    d._save()
                    self.pump(0.1)
                reroute.assert_called_once()
                s = app.settings
                self.assertEqual((s.hide_with, s.vpn_adapter, s.private_requests, s.notify_names, s.mark_source,
                                  s.guard_local, s.encrypt_names, s.https_first),
                                 ("vpn", "Work VPN", True, False, False, False, True, True))
                self.assertEqual(app.named(mock.Mock(filename="secret.zip")), "A download")
                _, d = app, self.open_settings(app, "privacy")  # the connection isn't there any more
                self.assertEqual(d.adapter_var.get(), "Work VPN", "it stays chosen")
                with mock.patch.object(app.manager, "reroute") as reroute:
                    d._save()
                    self.pump(0.1)
                reroute.assert_not_called()
                app.quit()
                self.app = None

    def test_what_cannot_be_saved(self):
        app, d = self.page()
        with mock.patch.object(dialogs, "show_message") as said:
            d.hide_var.set(dialogs.HIDE_LABELS["proxy"])
            d._save()
            self.assertIn("give its address on the Connection page", said.call_args.args[3])
            d.hide_var.set(dialogs.HIDE_LABELS["vpn"])
            d.adapter_var.set("")
            d._save()
            self.assertIn("which network connection", said.call_args.args[3])
        self.assertEqual(app.settings.hide_with, "none")
        d.destroy()

    def test_looking_up_what_sites_see(self):
        app, d = self.page()
        asked = []

        def look(opts):
            asked.append((opts.hide, opts.adapter, opts.proxy_mode))
            if isinstance(answer, Exception):
                raise answer
            return answer

        self.assertEqual(asked, [], "nothing is asked until the button is pressed")
        with mock.patch.object(dialogs.privacy, "what_sites_see", look):
            for way, answer, words in (
                ("none", S("203.0.113.5", way="none", at=1e9), "To compare: connect your VPN"),
                ("tor", S("203.0.113.6", way="tor", tor=True, at=1e9), "Different from before"),
                ("tor", S("203.0.113.7", way="tor", tor=False, at=1e9), "isn't one of Tor's"),
                ("vpn", S("203.0.113.7", way="vpn", at=1e9), "Different from before"),
                ("tor", DownloadError("Tor isn't running"), "Tor isn't running"),
            ):
                d.hide_var.set(dialogs.HIDE_LABELS[way])
                d.see_button.invoke()
                end = time.monotonic() + 3
                while d.see_button.instate(["disabled"]) and time.monotonic() < end:
                    self.pump(0.05)
                self.assertIn(words, d.see_label.cget("text"))
                self.assertFalse(any("203.0" in str(w.cget("text")) for w in self.all_widgets(d)
                                     if isinstance(w, ttk.Label)), "not shown until it's revealed")
        self.assertEqual([a[0] for a in asked], ["none", "tor", "tor", "vpn", "tor"])
        self.assertEqual(app.settings.hide_with, "none", "looking changes nothing")
        d.destroy()

    def test_revealing_and_hiding(self):
        own = S("203.0.113.5", "2001:db8:1111:2222:3333:4444:5555:6666", "San Francisco, US", "A Rather Long Provider Name, Inc.",
                at=1e9)
        vpn = S("198.51.100.200", "2001:db8:9999:8888:7777:6666:5555:4444", "Amsterdam, NL", "Some Hosting Company B.V.",
                way="vpn", at=1e9 + 600)
        for look in ("modernized", "legacy"):
            with self.subTest(look):
                app, d = self.page(look)
                values = [value for _, value in d.seen_rows]
                asked = []
                self.assertEqual([v.cget("text") for v in values][0], d.MASK)
                self.assertEqual((str(d.reveal_button.cget("text")), values[1].winfo_manager()), ("Reveal", ""))
                with mock.patch.object(dialogs.privacy, "what_sites_see", lambda opts: (asked.append(opts), own)[1]):
                    d.reveal_button.invoke()  # with nothing looked up yet, that looks it up
                    end = time.monotonic() + 3
                    while not app.seen_by_sites and time.monotonic() < end:
                        self.pump(0.05)
                    self.assertEqual(values[0].cget("text"), "\n".join(own.lines()))
                    self.assertEqual(str(d.reveal_button.cget("text")), "Hide")
                    d.reveal_button.invoke()
                    self.assertEqual(values[0].cget("text"), d.MASK)
                    d.reveal_button.invoke()
                self.assertEqual(len(asked), 1, "looked up once")
                app.seen_by_sites.append(vpn)
                d._show_seen()
                self.assertEqual([v.cget("text") for v in values], ["\n".join(vpn.lines()), "\n".join(own.lines())])
                self.assertTrue(d.seen_rows[1][0].cget("text").startswith("Before ("))
                self.assertTrue(values[1].winfo_manager())
                self.pump(0.1)
                page = d.nametowidget(d.notebook.select())
                self.assertLessEqual(page.winfo_reqheight(), d.notebook.winfo_height(), "all of it fits, revealed")
                self.assertLessEqual(page.winfo_reqwidth(), d.notebook.winfo_width())
                d.destroy()
                d = self.open_settings(app, "privacy")  # opened again: hidden again, and still there to compare
                self.assertEqual([v.cget("text") for _, v in d.seen_rows], [d.MASK, d.MASK])
                self.assertEqual(d.see_label.cget("text"), "Different from before: sites see another address now.")
                d._save()
                self.pump(0.1)
                saved = (self.home / "settings.json").read_text(encoding="utf-8") + \
                    (self.home / "downstream.log").read_text(encoding="utf-8") if (self.home / "downstream.log").exists() \
                    else (self.home / "settings.json").read_text(encoding="utf-8")
                self.assertNotIn("203.0.113", saved)
                app.quit()
                self.app = None

    def test_it_fits_at_every_size(self):
        for look in ("modernized", "legacy"):
            for size in (100, 125, 150):
                with self.subTest(look=look, size=size):
                    app = self.make(look=look, text_size=size)
                    six = "2001:db8:1111:2222:3333:4444:5555:666"
                    app.seen_by_sites = [S(f"203.0.113.{n}", six + str(n), "San Francisco, US",
                                           "A Rather Long Provider Name, Inc.", at=1e9 + n) for n in (1, 2)]
                    d = self.open_settings(app, "privacy")
                    d._revealed = True
                    d._show_seen()
                    for way in dialogs.HIDE_LABELS.values():
                        d.hide_var.set(way)
                        self.pump(0.05)
                        page = d.nametowidget(d.notebook.select())
                        self.assertLessEqual(page.winfo_reqheight(), d.notebook.winfo_height(), way)
                        self.assertLessEqual(page.winfo_reqwidth(), d.notebook.winfo_width(), way)
                    d.destroy()
                    app.quit()
                    self.app = None

    def test_the_list_says_so(self):
        app = self.make()
        task = self.add_tasks(1)[0]
        app.tree.selection_set(task.id)
        task.status, task.problem, task.error = Status.CONNECTING, "route", "Tor isn't running"
        task.retry_at = time.time() + 9
        self.assertEqual(app.status_text(task), "Waiting · Tor isn't running")
        self.assertIn("Nothing goes out any other way", app.advice(task))
        task.status, task.problem, task.retry_at = Status.FAILED, "certificate", None
        self.assertIn("Properties", app.advice(task))
        task.status, task.error, task.url = Status.DOWNLOADING, "", "http://example.com/a.zip"
        with mock.patch.object(type(task), "is_running", True):
            task._transport.hide = "tor"
            app.update_details(force=True)
            self.assertIn("through Tor", app.d_stats.cget("text"))
            self.assertIn("not encrypted", app.d_stats.cget("text"))
        task.status = Status.PAUSED

    def test_properties(self):
        app = self.make()
        task = self.add_tasks(1)[0]
        real_show = widgets.Dialog.show

        def props():
            with mock.patch.object(widgets.Dialog, "show", lambda d, focus=None, wait=None: real_show(d, focus, False)):
                return dialogs.PropertiesDialog(app, task)

        task.url = "https://example.com/a.zip"
        task.auth_user, task.login_saved = "bob", True
        d = props()
        d.unchecked_var.set(True)
        d._save()
        self.assertEqual((task.unchecked, task.login_saved), (True, True))
        d = props()
        d.pass_var.set("mine")
        d._save()
        self.assertFalse(task.login_saved, "typed for this download")

    def test_adding_with_a_login_kept_back(self):
        app = self.make()
        app.settings.remember_login("example.com", "bob", "pw")
        with mock.patch.object(dialogs.http, "probe", side_effect=DownloadError("not asked")):
            d = dialogs.AddDialog(app, url="http://example.com/a.zip")
            self.pump(0.3)
            self.assertEqual((d.user_var.get(), d.login_note.cget("text")),
                             ("", "Your saved login for example.com isn't sent unencrypted"))
            d.url_var.set("https://example.com/a.zip")
            self.pump(0.8)
            self.assertEqual(d.user_var.get(), "bob")
            d._submit("paused")
        task = app.manager.tasks[-1]
        self.assertEqual((task.auth_user, task.login_saved), ("bob", True))

    def test_a_private_clipboard_is_left_alone(self):
        app = self.make(clipboard_monitor=True)
        app.read_clipboard = lambda: "https://example.com/new.zip"
        app._last_clip = ""
        with mock.patch.object(main_window.winapi, "private_clipboard", return_value=True), \
                mock.patch.object(app.toasts, "show") as show:
            app._check_clipboard()
            show.assert_not_called()
        with mock.patch.object(main_window.winapi, "private_clipboard", return_value=False), \
                mock.patch.object(app.toasts, "show") as show:
            app._check_clipboard()
            show.assert_called_once()


for _name in [n for n in dir(_WindowTests) if n.startswith("test_")]:
    if _name not in PrivacyPageTests.__dict__:
        setattr(PrivacyPageTests, _name, None)
del _WindowTests

if __name__ == "__main__":
    unittest.main()
