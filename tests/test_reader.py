"""What screen readers, and the built-in voice, are told of the windows."""

import ctypes
import subprocess
import sys
import time
import tkinter as tk
import unittest
from pathlib import Path
from tkinter import ttk
from unittest import mock

from downstream import winapi
from downstream.config import Settings
from downstream.ui import dialogs, library, reader, widgets

from . import test_looks

# Asks UI Automation (as Narrator does) what some windows are, in a process of its own.
ASK = r'''
import ctypes, sys
sys.path.insert(0, sys.argv[1])
from downstream import com
ctypes.windll.ole32.CoInitializeEx(None, 0)
uia = com.create_instance("{FF48DBA4-60EF-4201-AA87-54103EEF594E}", "{30CBE57D-D9D0-452A-AB13-7AC5AC4825EE}")
for h in sys.argv[2:]:
    out = ctypes.c_void_p()
    uia.call(6, (ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)), int(h), ctypes.byref(out))
    el = com.ComPtr(out)
    kind, name = ctypes.c_int(), ctypes.c_wchar_p()
    el.call(21, (ctypes.POINTER(ctypes.c_int),), ctypes.byref(kind))
    el.call(23, (ctypes.POINTER(ctypes.c_wchar_p),), ctypes.byref(name))
    print(kind.value, name.value)
'''


class DescribeTests(unittest.TestCase):
    def setUp(self):
        try:
            self.root = tk.Tk()
        except tk.TclError as e:
            self.skipTest(str(e))
        self.root.withdraw()
        self.addCleanup(self.root.destroy)

    def said(self, w) -> tuple:
        s = reader.describe(w)
        return None if s is None else (s.role, s.name, s.value)

    def test_fields_have_the_words_beside_them(self):
        f = ttk.Frame(self.root)
        f.grid(row=0, column=0)
        ttk.Label(f, text="Address:").grid(row=0, column=0)
        entry = ttk.Entry(f)
        entry.grid(row=0, column=1)
        entry.insert(0, "https://e.com/")
        self.assertEqual(self.said(entry), (reader.TEXT, "Address", "https://e.com/"))
        row = ttk.Frame(f)  # (a row of its own, beside its label)
        ttk.Label(f, text="Folder").grid(row=1, column=0)
        row.grid(row=1, column=1)
        inner = ttk.Combobox(row, values=["a", "b"])
        inner.pack(side="left")
        inner.set("b")
        self.assertEqual(self.said(inner), (reader.COMBO, "Folder", "b"))
        line = ttk.Frame(f)
        line.grid(row=2, column=0, columnspan=2)
        ttk.Checkbutton(line, text="Stop downloading after").pack(side="left")
        cap = ttk.Entry(line)
        cap.pack(side="left")
        self.assertEqual(self.said(cap)[1], "Stop downloading after")
        own = ttk.Entry(f)
        own.said_as = "Search"
        self.assertEqual(self.said(own)[1], "Search")

    def test_a_password_is_never_said(self):
        e = ttk.Entry(self.root, show="•")
        e.insert(0, "secret")
        s = reader.describe(e)
        self.assertEqual((s.value, bool(s.state & reader.PROTECTED)), ("", True))
        self.assertNotIn("secret", s.spoken())

    def test_boxes_and_buttons(self):
        v = tk.BooleanVar(self.root, value=True)
        c = ttk.Checkbutton(self.root, text="Keep a history", variable=v)
        c.pack()
        self.root.update()
        self.assertEqual(reader.describe(c).spoken(), "Keep a history. check box. on")
        v.set(False)
        self.root.update()
        self.assertEqual(reader.describe(c).spoken(), "Keep a history. check box. off")
        b = ttk.Button(self.root, text="Open")
        b.why = "It isn't finished."
        b.state(["disabled"])
        self.assertEqual(reader.describe(b).spoken(), "Open. button. not available. It isn't finished.")

    def test_lists_and_tabs(self):
        t = ttk.Treeview(self.root, columns=("size", "status", "x"), displaycolumns=("size", "status"))
        for c, text in (("size", "Size ▼"), ("status", "Status"), ("x", "Hidden")):
            t.heading(c, text=text)
        t.said_as = "Downloads"
        self.assertEqual(reader.describe(t).spoken(), "Downloads. empty")
        t.insert("", "end", iid="a", text="one.iso", values=("5 GB", "Paused", "never"))
        t.insert("", "end", iid="b", text="two.zip", values=("", "Failed", ""))
        self.assertEqual(reader.describe(t).spoken(), "Downloads. 2 rows")
        t.selection_set("a")
        t.focus("a")
        self.assertEqual(reader.describe(t).spoken(), "one.iso, Size: 5 GB, Status: Paused. 1 of 2")
        t.selection_set("a", "b")
        t.focus("b")
        self.assertEqual(reader.describe(t).spoken(), "two.zip, Status: Failed. 2 of 2. 2 chosen")
        plain = ttk.Treeview(self.root, columns=("a", "b"), show="headings")
        plain.heading("a", text="Queue")
        plain.heading("b", text="Now")
        plain.insert("", "end", iid="x", values=("Main queue", "Stopped"))
        plain.selection_set("x")
        self.assertEqual(reader.describe(plain).name, "Main queue, Now: Stopped")
        nb = ttk.Notebook(self.root)
        for text in ("General", "Notes"):
            nb.add(ttk.Frame(nb), text=text)
        nb.select(1)
        self.assertEqual(reader.describe(nb).spoken(), "Notes. tab. 2 of 2")

    def test_what_is_only_for_looks(self):
        self.assertIsNone(reader.describe(tk.Label(self.root, text="")))
        self.assertIsNone(reader.describe(tk.Frame(self.root)))
        self.assertIsNone(reader.describe(tk.Canvas(self.root)))
        gone = ttk.Entry(self.root)
        gone.destroy()
        self.assertIsNone(reader.describe(gone))


class WindowTests(test_looks.WindowTests):
    def setUp(self):
        super().setUp()
        real = widgets.Dialog.show
        patch = mock.patch.object(widgets.Dialog, "show", lambda d, focus=None, wait=None: real(d, focus, False))
        patch.start()
        self.addCleanup(patch.stop)

    def listen(self, app) -> list[str]:
        heard = []
        app.reader.voice = heard.append
        app.settings.read_focus = True
        app._set_up_toasts()
        return heard

    def event(self, app, w):
        """(As if it had the keyboard, whether or not the window does.)"""
        app.reader._focus(mock.Mock(widget=w))

    def test_the_built_in_voice(self):
        for look in ("modernized", "legacy"):
            with self.subTest(look):
                app = self.make(look=look)
                heard = self.listen(app)
                (t,) = self.add_tasks(1)
                t.size = 5000
                app.refresh()
                app.tree.selection_set(t.id)
                app.tree.focus(t.id)
                self.event(app, app.tree)
                self.assertTrue(heard[-1].startswith(f"{t.filename}, Size: "), heard[-1])
                self.event(app, app.search_entry)
                self.assertEqual(heard[-1], "Search downloads. text field")
                d = dialogs.SettingsDialog(app, "accessibility")
                self.pump(0.1)
                box = next(w for w in self.all_widgets(d) if isinstance(w, ttk.Checkbutton) and "Read aloud" in str(w.cget("text")))
                self.event(app, box)
                self.assertEqual(heard[-1], "Read aloud what the keyboard is on. check box. on")
                button = next(w for w in self.all_widgets(d) if hasattr(w, "invoke") and w.cget("text") == "Save")
                self.event(app, button)
                self.assertEqual(heard[-1], "Save. button")
                d.v["read_focus"].set(False)
                d._save()
                self.assertFalse(app.settings.read_focus or app.reader.aloud)
                n = len(heard)
                self.event(app, app.tree)
                self.assertEqual(len(heard), n)
                app.quit()
                self.app = None

    def test_menus(self):
        app = self.make()
        heard = self.listen(app)
        m = app.theme.make_menu(app.root)
        app._menu_view(m)
        m.popup(100, 100)
        self.pump(0.3)
        session = m._session
        level = session.levels[0]
        for n, e in enumerate(m.entries):
            session._set_active(level, n)
            if e["type"] == "cascade" and e["label"] == "Only":
                self.assertEqual(heard[-1], "Only. menu item. opens a menu")
            if e.get("label") == "Details pane":
                self.assertEqual(heard[-1], "Details pane. menu item. on")
        m.unpost()
        self.pump(0.3)

    def test_only_shows_what_the_sidebar_does(self):
        app = self.make()
        (a, b) = self.add_tasks(2)
        a.tags = ["Work"]
        app.refresh()
        menu = app._filter_menu(app.root)
        labels = [e["label"] for e in menu.entries if e["type"] == "radio"]
        self.assertEqual(labels[0], "All downloads")
        self.assertEqual(labels[-1], "Work")
        self.assertEqual(len(labels), len(app.side_items))
        next(e for e in menu.entries if e.get("label") == "Work")["command"]()
        self.assertEqual(app.visible_tasks(), [a])

    @unittest.skipUnless(winapi.IS_WINDOWS, "Windows only")
    def test_windows_is_told(self):
        for look in ("modernized", "legacy"):
            with self.subTest(look):
                app = self.make(look=look, screen_reader="on")
                self.assertTrue(app.reader.on)
                (t,) = self.add_tasks(1)
                d = library.HistoryDialog(app)
                self.pump(0.3)
                app.reader.tell(app.tree)
                keep = next(w for w in self.all_widgets(d) if isinstance(w, ttk.Checkbutton))
                export = d.export_button
                args = [sys.executable, "-X", "utf8", "-c", ASK, str(Path(__file__).parent.parent)]
                p = subprocess.Popen(args + [str(w.winfo_id()) for w in (d.entry, keep, export, d.list, app.search_entry)],
                                     stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8")
                deadline = time.monotonic() + 30
                while p.poll() is None and time.monotonic() < deadline:
                    self.pump(0.02)  # (it asks this process's windows)
                lines = p.stdout.read().splitlines()
                p.stdout.close()
                self.assertEqual(lines[:3], ["50004 Search", "50002 Keep a history", "50000 Export…"], lines)
                self.assertTrue(lines[3].startswith("50008 "), lines)
                self.assertEqual(lines[4], "50004 Search downloads")
                app.quit()
                self.app = None

    def test_what_changes_is_told_again(self):
        app = self.make(screen_reader="on")
        with mock.patch.object(app.reader, "_teller") as teller:
            app.root.deiconify()
            self.pump(0.3)
            app.reader.look_again()
            teller.say.reset_mock()
            self.add_tasks(1)
            app.refresh()
            self.pump(0.2)
            app.reader.look_again()
            said = [c.args[1] for c in teller.say.call_args_list]
            self.assertTrue(any(s.role == reader.LIST and s.value == "1 row" for s in said), said)
            self.assertTrue(any(s.role == reader.LABEL and "1 queued" in s.name for s in said), said)
            teller.say.reset_mock()
            app.reader.look_again()
            self.assertFalse([c.args[1] for c in teller.say.call_args_list])  # (nothing new)

    def test_when_one_is_noticed(self):
        app = self.make()
        self.assertEqual(app.reader.on, reader.running())
        with mock.patch.object(reader, "running", return_value=True), mock.patch.object(reader, "Teller") as teller:
            app._clip_tick = 11
            app.reader.on = False
            app.reader._teller = None
            self.pump(0.8)
            self.assertTrue(app.reader.on and teller.called)
            app.toasts.show("Download complete", "one.iso")
            self.pump(0.1)
            said = [c.args[1] for c in teller.return_value.say.call_args_list]
            self.assertTrue(any(s.role == reader.ALERT and s.name == "Download complete. one.iso" for s in said))
        app.settings.screen_reader = "off"
        app._set_up_toasts()
        self.assertFalse(app.reader.on)

    def test_one_that_fails_does_not_matter(self):
        app = self.make()
        with mock.patch.object(reader, "Teller", side_effect=OSError("no")):
            app.reader._teller = None
            app.reader.configure(True, False)
        self.assertFalse(app.reader.on)

    def test_it_is_kept(self):
        path = self.home / "kept.json"
        Settings(read_focus=True, screen_reader="on").save(path)
        s = Settings.load(path)
        self.assertEqual((s.read_focus, s.screen_reader), (True, "on"))
        self.assertIn(ctypes.c_int(reader.running()).value, (0, 1))


for name in [n for n in dir(WindowTests) if n.startswith("test_")]:  # (the others run in test_looks)
    if name not in WindowTests.__dict__:
        setattr(WindowTests, name, None)


if __name__ == "__main__":
    unittest.main()
