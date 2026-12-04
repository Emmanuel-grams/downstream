"""Finding a setting by typing: what's found, in what order, and where it takes you."""

import tkinter as tk
import unittest
from tkinter import ttk
from unittest import mock

from downstream.ui.settings_search import Item, find

from .test_looks import WindowTests as _WindowTests


def item(text, page="General", group="", keywords=""):
    return Item(text, page.lower(), page, group, None, keywords)


class FindTests(unittest.TestCase):
    ITEMS = [item("Play a sound with them", group="Notifications"), item("Retries", "Connection"),
             item("Total speed limit", "Connection", "Speed", "bandwidth throttle"),
             item("Stop downloading after", "Limits", "Data cap", "quota"),
             item("Theme", "Appearance", keywords="Dark Light"), item("Accept downloads", "Browser")]

    def texts(self, query):
        return [i.text for i in find(query, self.ITEMS)]

    def test_words(self):
        self.assertEqual(self.texts("speed"), ["Total speed limit"])
        self.assertEqual(self.texts("SPEED Limit"), ["Total speed limit"], "every word, in any case and order")
        self.assertEqual(self.texts("limit speed"), ["Total speed limit"])
        self.assertEqual(self.texts("speed banana"), [])
        self.assertEqual(self.texts("bandwidth"), ["Total speed limit"], "by a related word")
        self.assertEqual(self.texts("dark"), ["Theme"], "by a choice in its list")
        self.assertEqual(self.texts("notifications"), ["Play a sound with them"], "by its heading")
        self.assertEqual(self.texts("retr"), ["Retries"], "as it's typed")
        self.assertEqual(self.texts("andwidt"), ["Total speed limit"])

    def test_own_words_come_first(self):
        self.assertEqual(self.texts("limit")[0], "Total speed limit", "before a page called Limits")
        self.assertEqual(self.texts("limit"), ["Total speed limit", "Stop downloading after"])
        self.assertEqual(self.texts("download"), ["Stop downloading after", "Accept downloads"])

    def test_a_whole_word_comes_first(self):
        items = [item("Logins"), item("Log file", "About")]
        self.assertEqual([i.text for i in find("log", items)], ["Log file", "Logins"])

    def test_nothing_asked(self):
        for query in ("", "   ", "\t"):
            self.assertEqual(self.texts(query), [])
        for query in ("(", "[a", "*", "\\", "a" * 500, "“"):
            self.texts(query)  # (nothing in it is taken for a pattern)


class InTheWindowTests(_WindowTests):
    """(With WindowTests' ways of opening a window; its own tests aren't run again here.)"""

    def look_for(self, d, query):
        d.search.var.set(query)
        self.pump(0.05)
        return [i.text for i in d.search.results]

    def test_every_page_can_be_found(self):
        app = self.make()
        d = self.open_settings(app, "general")
        items = d.search.items()
        self.assertEqual({i.page for i in items}, {key for key, _ in d.search.pages})
        self.assertGreater(len(items), 60)
        self.assertTrue(all(i.text.strip() and len(i.text) <= 80 for i in items))
        texts = [i.text for i in items]
        for box in (w for w in self.all_widgets(d) if isinstance(w, ttk.Checkbutton)):
            text = str(box.cget("text"))
            self.assertTrue(len(text) == 3 or text in texts, f"every check box: {text}")
        from downstream.ui import settings_search
        unknown = set(settings_search.KEYWORDS) - set(texts) - {"Start Downstream when I sign in to Windows"}
        self.assertEqual(unknown, set(), "the related words are for settings that exist")
        self.assertNotIn(app.aria2_secret(), " ".join(f"{i.text} {i.keywords}" for i in items), "never what's in a field")
        for query, first, page in (("proxy", "Connect through", "connection"), ("bandwidth", "Total speed limit", "connection"),
                                   ("dark", "Theme", "appearance"), ("unzip", None, "downloads"),
                                   ("secret key", "Secret Key", "browser"), ("rpc", "RPC URL", "browser"),
                                   ("shut down", "When everything is done", "scheduler"), ("tls", None, "advanced"),
                                   ("log", "Log file", "about"), ("quota", "Stop downloading after", "limits"),
                                   ("overwrite", "If the file exists", "downloads"), ("sign in", None, "general"),
                                   ("password", None, "logins"), ("saved login", "Sites and logins", "logins"),
                                   ("appearance", "Appearance", "appearance"),
                                   ("monday", None, None), ("mon", None, "scheduler")):
            with self.subTest(query):
                found = self.look_for(d, query)
                if page is None:
                    self.assertEqual(found, [])
                    self.assertIn(query, d.search.nothing.cget("text"))
                    self.assertTrue(d.search.nothing.winfo_ismapped())
                    continue
                self.assertTrue(found, "something")
                self.assertEqual(d.search.results[0].page if first else next(
                    i.page for i in d.search.results if i.page == page), page)
                if first:
                    self.assertEqual(found[0], first)
        d.destroy()

    def test_searching(self):
        for look in ("modernized", "legacy"):
            with self.subTest(look):
                app = self.make(look=look)
                d = self.open_settings(app, "general")
                s = d.search
                self.assertFalse(s.box.winfo_ismapped())
                self.assertTrue(s.hint.winfo_ismapped(), "the box says what it's for")
                self.look_for(d, "retries")
                self.assertTrue(s.box.winfo_ismapped())
                self.assertFalse(s.hint.winfo_ismapped())
                self.assertEqual(d.page_title.cget("text"), "Search results")
                self.assertEqual((s.box.winfo_width(), s.box.winfo_height()),
                                 (d.notebook.winfo_width(), d.notebook.winfo_height()), "over the whole page")
                self.assertEqual(s.tree.item("0", "values"), ("Retries", "Connection  ›  When a connection fails"))
                s._enter()
                self.pump(0.2)
                self.assertFalse(s.box.winfo_ismapped())
                self.assertEqual((s.var.get(), d.page_title.cget("text"), d.nav.current), ("", "Connection", "connection"))
                self.assertEqual(len(s._outline), 4, "outlined...")
                spin = next(m for m in self.all_widgets(d) if m.winfo_class() == "TSpinbox" and m.winfo_ismapped()
                            and str(m.cget("textvariable")) == str(d.v["max_retries"]))
                xs = [f.winfo_rootx() for f in s._outline] + [f.winfo_rootx() + f.winfo_width() for f in s._outline]
                ys = [f.winfo_rooty() for f in s._outline] + [f.winfo_rooty() + f.winfo_height() for f in s._outline]
                self.assertTrue(min(xs) <= spin.winfo_rootx() and spin.winfo_rootx() + spin.winfo_width() <= max(xs))
                self.assertTrue(min(ys) <= spin.winfo_rooty() and spin.winfo_rooty() + spin.winfo_height() <= max(ys))
                self.assertEqual(str(d.focus_lastfor()), str(spin), "with the keyboard on it (when the window has it)")
                self.pump(2.0)
                self.assertEqual(s._outline, [], "...for a moment")
                self.look_for(d, "secret key")
                s._enter()
                self.pump(0.1)
                self.assertEqual(d.focus_lastfor().winfo_class(), "TEntry", "the field, not the buttons beside it")
                # a check box, found by a related word and chosen from the list
                found = self.look_for(d, "unpack")
                s.tree.selection_set(str(found.index("Extract zip, tar, 7z and rar archives when they finish")))
                s._open_selected()
                self.pump(0.1)
                self.assertEqual(d.nav.current, "downloads")
                # choosing a page, or Esc, ends a search
                self.look_for(d, "proxy")
                d.nav.on_select("about")
                self.pump(0.1)
                self.assertEqual((s.active, d.page_title.cget("text")), (False, "About"))
                self.look_for(d, "proxy")
                self.assertEqual(s._escape(), "break", "Esc clears the search first")
                self.assertEqual(d.page_title.cget("text"), "About")
                self.assertIsNone(s._escape(), "and then closes the window, as ever")
                self.look_for(d, "zzzz")
                self.assertEqual(s._enter(), "break", "nothing to open")
                self.assertTrue(d.winfo_exists())
                s.close()
                # the keyboard
                self.look_for(d, "download")
                self.assertGreater(len(s.results), 5)
                s._into_results()
                self.assertEqual(s.tree.selection(), ("0",))
                s.close()
                # every one of them can be gone to
                for i in s.items():
                    with mock.patch.object(d, "after"):
                        s.open(i)
                    self.assertEqual(s.pages[d.notebook.index("current")][0], i.page)
                d._save()
                self.pump(0.05)
                app.quit()
                self.app = None


# (the tests above only: not WindowTests' own again)
for _name in [n for n in dir(_WindowTests) if n.startswith("test_")]:
    if _name not in InTheWindowTests.__dict__:
        setattr(InTheWindowTests, _name, None)
del _WindowTests

if __name__ == "__main__":
    unittest.main()
