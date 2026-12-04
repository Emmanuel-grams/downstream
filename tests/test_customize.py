"""Making Downstream one's own: colours, the list, the toolbar, the keys, categories, and what's dropped or dragged."""

import ctypes
import json
import os
import shutil
import struct
import sys
import tempfile
import time
import tkinter as tk
import unittest
from pathlib import Path
from unittest import mock

from downstream import categories, shortcuts, util, winapi
from downstream.config import Settings
from downstream.engine import Status
from downstream.ui import accents, appicon, customize, dialogs, drops, keys, logo, main_window, widgets
from downstream.ui.theme import MODERN_PALETTES, MODERNIZED_PALETTES, PALETTES, ROWS

from .test_looks import WindowTests as _WindowTests


class ColourTests(unittest.TestCase):
    def test_every_set_can_be_read(self):
        for look, palettes in (("modernized", MODERNIZED_PALETTES), ("legacy", PALETTES), ("modern", MODERN_PALETTES)):
            for theme, palette in palettes.items():
                for name in [*accents.SETS, "#ffee00", "#000000", "#ffffff", "#0000ff", "#00ff00"]:
                    if name == "default":
                        continue  # (test_looks measures it)
                    # (Modernized's dark shades are all dark; it takes the same accents as the modern look did)
                    c = {**palette, **accents.colours(name, palette, theme != "light", look != "legacy")}
                    with self.subTest(look=look, theme=theme, name=name):
                        self.assertGreaterEqual(accents.contrast(c["accent"], c["accent_text"]), 4.5)
                        for ground in ("bg", "surface", "select"):
                            for ink in ("text", "muted") + (("link",) if "link" in c else ()):
                                self.assertGreaterEqual(accents.contrast(c[ink], c[ground]), 4.4, (ink, ground))
                        self.assertGreaterEqual(accents.contrast(c["bar_done"], c["bar_bg"]), 2.2)
                        if look == "modern" and accents.stops(name):
                            for stop in ("grad_a", "grad_b"):
                                self.assertGreaterEqual(accents.contrast(c[stop], "#ffffff"), 3.7)

    def test_the_usual_ones_are_unchanged_and_odd_ones_do_nothing(self):
        for name in ("default", "nonsense", ""):
            self.assertEqual(accents.colours(name, MODERN_PALETTES["dark"], True, True), {})
        with mock.patch.object(winapi, "accent_colour", lambda: ""):
            self.assertEqual(accents.colours("windows", MODERN_PALETTES["dark"], True, True), {})
        s = Settings(accent="url(x)", density="huge", toast_corner=5, columns=["size", "size", 4], keys={"add": 4, 5: "x", "undo": "Ctrl+Y"})
        s.validate()
        self.assertEqual((s.accent, s.density, s.toast_corner, s.columns, s.keys), ("default", "normal", "br", ["size"], {"undo": "Ctrl+Y"}))


class IconTests(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, True)

    def test_the_usual_icon_is_unchanged(self):
        self.assertIsNone(accents.icon_stops("default"))
        self.assertEqual(logo.rgba_rows(40), logo.rgba_rows(40, stops=None))
        sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
        try:
            import make_icons
        finally:
            sys.path.pop(0)
        made = make_icons.ico([16, 32])
        asset = (Path(__file__).resolve().parent.parent / "assets" / "downstream.ico").read_bytes()
        self.assertIn(make_icons.png(32), asset)
        self.assertEqual(made[:6], struct.pack("<HHH", 0, 1, 2))

    def test_never_lost_on_the_taskbar(self):
        for name in [*accents.SETS, "#000000", "#ffffff", "#ffee00", "#0000ff", "#101010"]:
            three = accents.icon_stops(name)
            for c in three or ():
                self.assertTrue(0.07 <= accents.luminance(c) <= 0.57, (name, c, accents.luminance(c)))
            if three:
                self.assertGreaterEqual(accents.contrast(appicon.square(three), "#ffffff"), 3.3, name)
                rows = logo.rgba_rows(16, stops=three)
                self.assertNotEqual(rows, logo.rgba_rows(16), name)
                self.assertEqual([r[3::4] for r in rows], [r[3::4] for r in logo.rgba_rows(16)], "the same shape")

    def test_its_file(self):
        with mock.patch.dict(os.environ, {"DOWNSTREAM_HOME": str(self.dir)}):
            ruby, rose = accents.icon_stops("ruby"), accents.icon_stops("rose")
            path = appicon.make(ruby)
            data = path.read_bytes()
            self.assertEqual(struct.unpack_from("<HHH", data), (0, 1, len(appicon.SIZES)))
            for i, size in enumerate(appicon.SIZES):
                w, h, _, _, _, bits, length, at = struct.unpack_from("<BBBBHHII", data, 6 + 16 * i)
                self.assertEqual((w or 256, bits, data[at:at + 4]), (size, 32, b"\x89PNG"))
            with mock.patch.object(logo, "ico") as made:
                self.assertEqual(appicon.make(ruby), path)
                made.assert_not_called()
            other = appicon.make(rose)
            appicon.tidy(str(other))
            self.assertEqual(list(appicon.folder().iterdir()), [other])
            appicon.tidy("")
            self.assertFalse(appicon.folder().exists())
            with mock.patch.object(shortcuts, "our_links") as links:
                self.assertEqual(appicon.dress(str(other)), 0)
                links.assert_not_called()  # (these settings are only for trying things out)

    @unittest.skipUnless(winapi.IS_WINDOWS, "Windows")
    def test_a_shortcut_keeps_everything_else(self):
        link, icon, again = self.dir / "Downstream.lnk", self.dir / "a.ico", self.dir / "b.ico"
        for p in (icon, again):
            p.write_bytes(logo.ico([16]))
        shortcuts.write_shortcut(link, sys.executable, '"-m" "downstream"', str(self.dir), sys.executable, "Download manager", "Downstream.Test")
        self.assertTrue(shortcuts.set_icon(link, str(icon)))
        self.assertFalse(shortcuts.set_icon(link, str(icon)))
        self.assertTrue(shortcuts.set_icon(link, str(again)))
        target, args = shortcuts.read_shortcut(link)
        self.assertEqual((os.path.normcase(target), args), (os.path.normcase(sys.executable), '"-m" "downstream"'))
        raw = link.read_bytes()
        for kept in ("Downstream.Test", "Download manager", str(again)):
            self.assertIn(kept.encode("utf-16-le"), raw)
        with self.assertRaises(OSError):
            shortcuts.set_icon(self.dir / "gone.lnk", str(icon))

    @unittest.skipUnless(winapi.IS_WINDOWS, "Windows")
    def test_only_what_starts_this_copy(self):
        pins = self.dir / "TaskBar"
        pins.mkdir()
        places = {"desktop": self.dir / "desk", "start_menu": self.dir / "menu", "pinned": self.dir}
        ours, other = (sys.executable, '"x"'), r"C:\Windows\notepad.exe"
        with mock.patch.object(shortcuts, "folder", lambda place: places[place]), mock.patch.object(shortcuts, "_ours", lambda: ours):
            shortcuts.write_shortcut(places["desktop"] / "Downstream.lnk", ours[0], ours[1])
            shortcuts.write_shortcut(places["start_menu"] / "Downstream.lnk", other, "")
            shortcuts.write_shortcut(pins / "Anything.lnk", ours[0], ours[1])
            shortcuts.write_shortcut(pins / "Notepad.lnk", other, "")
            self.assertEqual({p.name for p in shortcuts.our_links()}, {"Downstream.lnk", "Anything.lnk"})
            self.assertTrue(shortcuts.has_shortcut("desktop") and not shortcuts.has_shortcut("start_menu"))
            env = {k: v for k, v in os.environ.items() if k != "DOWNSTREAM_HOME"}
            with mock.patch.dict(os.environ, env, clear=True), mock.patch.object(winapi, "icons_changed") as told, \
                    mock.patch.object(appicon.install, "is_installed_copy", lambda: True), \
                    mock.patch.object(appicon.install, "set_icon", lambda p: True) as _:
                icon = self.dir / "own.ico"
                icon.write_bytes(logo.ico([16]))
                self.assertEqual(appicon.dress(str(icon)), 3)
                self.assertEqual(told.call_count, 1)
                self.assertIn(str(icon).encode("utf-16-le"), (pins / "Anything.lnk").read_bytes())
                self.assertNotIn(str(icon).encode("utf-16-le"), (pins / "Notepad.lnk").read_bytes())

    def test_in_settings_apps(self):
        from downstream import install

        now = {"DisplayIcon": "x.exe,0"}
        with mock.patch.object(install, "program", lambda: "x.exe"), mock.patch.object(install, "_read", lambda p, n: now.get(n, "")), \
                mock.patch.object(install, "_write", lambda p, **v: now.update(v)):
            self.assertEqual([install.set_icon(""), install.set_icon("y.ico"), install.set_icon("y.ico"), install.set_icon("")],
                             [False, True, False, True])
            now.clear()
            self.assertFalse(install.set_icon("y.ico"), "it isn't installed")


class UnitTests(unittest.TestCase):
    def tearDown(self):
        util.set_units()

    def test_bytes_and_bits(self):
        self.assertEqual((util.human_size(1536), util.human_speed(1_000_000)), ("1.5 KB", "976.6 KB/s"))
        util.set_units("1000", "bits")
        self.assertEqual((util.human_size(1_500_000), util.human_speed(1_000_000), util.human_speed(12), util.human_speed(0)),
                         ("1.5 MB", "8.0 Mb/s", "96 b/s", ""))
        # what's typed in again stays as it's read
        self.assertEqual(dialogs.speed_label(2 * 1024 ** 2), "2.0 MB/s")
        self.assertEqual(dialogs.parse_speed(dialogs.speed_label(2 * 1024 ** 2)), 2 * 1024 ** 2)
        self.assertEqual(util.parse_size(util.human_size(50 * 1024 ** 3, step=1024)), 50 * 1024 ** 3)


class KeyTests(unittest.TestCase):
    def test_what_can_be_keys(self):
        for good in ("Ctrl+N", "Ctrl+Shift+R", "Alt+Enter", "F5", "Shift+Delete", "Ctrl+,", "Ctrl+1", "Ctrl+Up", "Delete"):
            self.assertTrue(keys.valid(good), good)
        for bad in ("", "N", "Shift+N", "Ctrl+", "Hyper+N", "Ctrl+Ctrl+N", "Up", "Ctrl+Nonsense", "1", ","):
            self.assertFalse(keys.valid(bad), bad)
        for shown, tk_name in (("Ctrl+N", "<Control-n>"), ("Ctrl+Shift+R", "<Control-Shift-R>"), ("Enter", "<Return>"), ("Ctrl+,", "<Control-comma>"),
                               ("Ctrl+1", "<Control-KeyPress-1>"), ("Alt+Enter", "<Alt-Return>"), ("F5", "<F5>"), ("Shift+Delete", "<Shift-Delete>")):
            self.assertEqual(keys.sequence(shown), tk_name)

    def test_changed_ones(self):
        usual = keys.current({})
        self.assertEqual(len(set(usual.values())), len(usual), "no two the same")
        now = keys.current({"undo": "Ctrl+N", "pause": "", "grab": "nonsense", "unknown": "Ctrl+Q"})
        self.assertEqual((now["undo"], now["add"], now["pause"], now["grab"], now["quit"]), ("Ctrl+N", "", "", "Ctrl+G", "Ctrl+Q"))


class CategoryTests(unittest.TestCase):
    def tearDown(self):
        categories.configure([])

    def test_ones_own_come_on_top(self):
        self.assertEqual((categories.category_for("a.stl"), categories.category_for("a.MP4")), ("Other", "Video"))
        categories.configure([{"name": "3D", "exts": "stl mp4", "folder": "Models"}, {"name": "Images", "exts": "jpg", "folder": ""}])
        self.assertEqual([categories.category_for(f"a.{e}") for e in ("stl", "mp4", "mkv", "jpg", "png", "")],
                         ["3D", "3D", "Video", "Images", "Other", "Other"])
        self.assertEqual((categories.names()[-2:], categories.folder_of("3D"), categories.folder_of("Video")), (["3D", "Other"], "Models", ""))
        categories.configure([])
        self.assertEqual((categories.category_for("a.png"), "3D" in categories.names()), ("Images", False))

    def test_where_they_go(self):
        from downstream.engine import DownloadManager

        s = Settings(download_dir=r"D:\dl")
        m = DownloadManager(s, Path("nowhere.json"))
        categories.configure([{"name": "3D", "exts": "stl", "folder": "Models"}, {"name": "Video", "exts": "mp4", "folder": r"E:\Films"}])
        for by, category, where in (("none", "3D", r"D:\dl\Models"), ("none", "Video", r"E:\Films"), ("none", "Music", r"D:\dl\Music"),
                                    ("site", "Music", r"D:\dl\Music\files.example.com"), ("site", "Video", r"E:\Films\files.example.com")):
            s.folder_by = by
            self.assertEqual(m.default_folder(category, "https://files.example.com:8080/x"), where)
        s.folder_by, s.category_subfolders = "month", False
        self.assertRegex(m.default_folder("Music"), r"^D:\\dl\\\d{4}-\d\d$")
        self.assertEqual(os.path.dirname(m.default_folder("3D")), r"D:\dl\Models")


class DropTests(unittest.TestCase):
    """The drop target, called as Windows calls it."""

    def test_links(self):
        self.assertEqual(drops.links_in("see https://a.example.com/x.zip and <ftp://b.example.com/y>\r\nhttps://a.example.com/x.zip javascript:1 file:///c"),
                         ["https://a.example.com/x.zip", "ftp://b.example.com/y"])
        self.assertEqual(drops.links_in(""), [])

    @unittest.skipUnless(winapi.IS_WINDOWS, "Windows")
    def test_what_is_dropped(self):
        from downstream import com

        k = ctypes.windll.kernel32
        k.GlobalAlloc.restype = k.GlobalLock.restype = ctypes.c_void_p
        k.GlobalAlloc.argtypes, k.GlobalLock.argtypes = [ctypes.c_uint, ctypes.c_size_t], [ctypes.c_void_p]
        k.GlobalUnlock.argtypes = [ctypes.c_void_p]
        offered = {}
        get = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.POINTER(drops.FORMATETC), ctypes.POINTER(drops.STGMEDIUM))
        has = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.POINTER(drops.FORMATETC))

        def get_data(this, f, medium):
            data = offered.get(f.contents.cfFormat)
            if data is None:
                return -1
            h = k.GlobalAlloc(2, len(data))
            ctypes.memmove(k.GlobalLock(h), data, len(data))
            k.GlobalUnlock(h)
            medium.contents.tymed, medium.contents.hGlobal, medium.contents.pUnkForRelease = 1, h, None
            return 0

        class Table(ctypes.Structure):
            _fields_ = [("q", ctypes.c_void_p), ("a", ctypes.c_void_p), ("r", ctypes.c_void_p), ("get", get), ("here", ctypes.c_void_p), ("has", has)]

        table = Table(None, None, None, get(get_data), None, has(lambda this, f: 0 if f.contents.cfFormat in offered else 1))
        pointer = ctypes.pointer(table)
        data = ctypes.cast(ctypes.pointer(pointer), ctypes.c_void_p)

        target = drops.DropTarget.__new__(drops.DropTarget)
        with mock.patch.object(ctypes.windll.ole32, "RegisterDragDrop", lambda *a: 0):
            target.__init__(0)
        target.registered = False
        effect = ctypes.pointer(ctypes.c_ulong())

        def drop(allowed=7, **formats):
            offered.clear()
            names = {"url": target._url_w, "text": drops.CF_UNICODETEXT, "files": drops.CF_HDROP}
            offered.update({names[n]: v for n, v in formats.items()})
            target.events.clear()
            effect[0] = allowed
            target._enter(None, data, 0, 0, effect)
            seen = effect[0]
            effect[0] = allowed
            target._over(None, 0, 0, effect)
            self.assertEqual(effect[0], seen)
            target._drop(None, data, 0, 0, effect)
            return seen, list(target.take())

        wide = lambda s: (s + "\0").encode("utf-16-le")  # noqa: E731
        hdrop = (20).to_bytes(4, "little") + bytes(12) + (1).to_bytes(4, "little") + ("C:\\a b\\x.url\0D:\\y.txt\0\0").encode("utf-16-le")
        self.assertEqual(drop(url=wide("https://a.example.com/x.zip"), text=wide("a page's name")),
                         (1, [("enter", True), ("leave",), ("links", ["https://a.example.com/x.zip"])]))
        self.assertEqual(drop(text=wide("https://a.example.com/1 https://a.example.com/2"))[1][-1],
                         ("links", ["https://a.example.com/1", "https://a.example.com/2"]))
        self.assertEqual(drop(files=hdrop)[1][-1], ("files", ["C:\\a b\\x.url", "D:\\y.txt"]))
        self.assertEqual(drop(allowed=4, text=wide("https://a.example.com/1"))[0], 4, "a link, where that's all that's allowed")
        self.assertEqual(drop(), (0, [("enter", False), ("leave",), ("links", [])]))
        self.assertEqual(drop(files=b"\x14\0\0\0")[1][-1], ("links", []))
        self.assertEqual(drop(text=b"\xff")[1][-1], ("links", []))
        out = ctypes.pointer(ctypes.c_void_p())
        self.assertEqual(target._query(5, ctypes.pointer(com.guid("{00000122-0000-0000-C000-000000000046}")), out), 0)
        self.assertLess(target._query(5, ctypes.pointer(com.guid("{00000109-0000-0000-C000-000000000046}")), out), 0)


class CustomWindowTests(_WindowTests):
    def tearDown(self):
        super().tearDown()
        util.set_units()
        categories.configure([])
        shortcuts.custom_icon = ""

    def both(self, **settings):
        for look in ("modernized", "legacy"):
            with self.subTest(look):
                yield self.make(look=look, **settings)
                self.app.quit()
                self.app = None
                (self.home / "downloads.json").unlink(missing_ok=True)

    def quietly(self, app):
        """Windows that would wait for an answer don't."""
        real = widgets.Dialog.show
        for p in (mock.patch.object(widgets.Dialog, "show", lambda d, focus=None, wait=None: real(d, focus, False)),):
            p.start()
            self.addCleanup(p.stop)

    def test_columns(self):
        for app in self.both(columns=["size", "progress", "status", "site", "category", "queue", "finished", "folder"]):
            app.root.geometry("1800x700+0+0")
            t, *_ = self.add_tasks(2)
            t.status, t.completed_at, t.category = Status.COMPLETED, 1.7e9, "Video"
            app.refresh()
            self.pump(0.3)
            shown = list(map(str, app.tree.cget("displaycolumns")))
            self.assertLessEqual(set(shown), {"size", "progress", "status", "site", "category", "queue", "finished", "folder"})
            self.assertIn("site", shown)
            row = dict(zip([c[0] for c in main_window.COLUMNS], app.tree.item(t.id, "values")))
            self.assertEqual((row["site"], row["category"], row["queue"], row["folder"]), ("127.0.0.1", "Video", "Main queue", t.folder))
            for key in ("site", "category", "queue", "finished", "folder"):
                app.sort_by(key)
            app.set_sort(None)
            # chosen from the headings' menu
            menu = app._columns_menu(app.root)
            app._column_vars["folder"].set(False)
            app._column_vars["speed"].set(True)
            app._columns_chosen()
            self.pump(0.2)
            self.assertEqual((("folder" in app._columns()), ("speed" in app._columns())), (False, True))
            del menu
            app.set_layout(columns=[])
            self.assertEqual(app._columns(), main_window.USUAL_COLUMNS)
            self.assertIn(t.id, app.tree.get_children())

    def test_a_narrow_window_keeps_name_and_status(self):
        for app in self.both(columns=[c[0] for c in main_window.COLUMNS]):
            app.root.geometry("900x600+0+0")
            self.pump(0.3)
            app._fit_columns(640)
            shown = list(map(str, app.tree.cget("displaycolumns")))
            self.assertIn("status", shown)
            self.assertNotIn("folder", shown)
            app.set_layout(columns=["size"])
            app._fit_columns(640)
            self.assertEqual(list(map(str, app.tree.cget("displaycolumns"))), ["size"])

    def test_the_toolbar(self):
        for app in self.both(toolbar=["add", "undo", "retry", "stats", "nonsense"], toolbar_text=False):
            self.assertEqual(list(app.buttons), ["add", "undo", "retry", "stats"])
            app._update_toolbar()
            for key in ("<Control-r>", "<Control-comma>", "<Control-z>"):
                with mock.patch.object(app, "settings_dialog"):
                    app.root.event_generate(key)
                    self.pump(0.05)
            if app.header is not None:
                self.assertEqual(app.header.winfo_reqheight(), app.theme.px(app.header.HEIGHT), "one row, captions or not")
                self.assertTrue(all(b.text == "" for b in app.header.items if b is not None))
            else:
                self.assertFalse(any(b.captioned for b in app.buttons.values()))
            app.set_layout(toolbar=[], toolbar_text=True)
            self.assertEqual(list(app.buttons), main_window.USUAL_TOOLBAR)

    def test_the_menu_behind_its_button(self):
        """The menus are behind the ☰ button at the toolbar's left, not in a menu bar of their own (in both looks): it
        opens them under itself, lit while they're open; Alt and a menu's letter and F10 open them too."""
        for app in self.both():
            self.pump(0.2)
            self.assertEqual(app.main_menu.titles, ["File", "Downloads", "View", "Tools", "Help"])
            self.assertTrue(app.root.bind("<Alt-d>") and app.root.bind("<F10>"))
            self.assertFalse(app.root.grid_slaves(row=0), "no menu bar above the toolbar")
            app.open_main_menu()
            self.pump(0.1)
            menu = app.main_menu._open
            self.assertTrue(menu.posted)
            held = app.menu_button.held if app.header is not None else app.menu_button._held
            self.assertTrue(held, "its button stays lit")
            _, _, top = app._menu_anchor()
            self.assertGreaterEqual(menu._session.levels[0].y, top, "it opens under its button")
            self.assertEqual([e["label"] for e in menu.entries], app.main_menu.titles)
            view = [e["label"] for e in menu.entries[2]["menu"].entries if e["type"] != "separator"]
            self.assertIn("Collapse the sidebar", view)
            menu.unpost()
            self.pump(0.2)
            held = app.menu_button.held if app.header is not None else app.menu_button._held
            self.assertFalse(held)

    def test_collapsing_the_sidebar(self):
        """Its button (beside ☰), F9 or the View menu fold the sidebar to a strip of its icons, each named in a tip with its
        number, and open it again; what's shown stays chosen, and it stays folded after a restart. Hidden, its button
        brings it back."""
        from .test_menus import press

        for app in self.both():
            app.root.geometry("1200x700+0+0")
            tasks = self.add_tasks(3)
            app.set_filter("queued")
            self.pump(0.3)
            wide = app._side.winfo_width()
            keys = list(app.side_items)
            self.assertEqual(app.keys["sidebar"], "F9")
            self.assertEqual(app._fold_tip(), "Collapse the sidebar (F9)")
            app.fold_sidebar()
            self.pump(0.5)
            self.assertTrue(app.settings.sidebar_folded)
            self.assertTrue(json.loads((self.home / "settings.json").read_text())["sidebar_folded"], "saved")
            self.assertLess(app._side.winfo_width(), wide / 3, "a narrow strip")
            self.assertEqual(list(app.side_items), keys, "the same filters")
            self.assertEqual(app.filter_key, "queued")
            queued = sum(1 for t in tasks if app._matches(t, "queued"))
            self.assertEqual(app.side_items["queued"].said(), f"Queued ({queued})", "its tip")
            self.assertEqual(app._fold_tip(), "Expand the sidebar (F9)")
            if app.header is not None:
                bar = app._side
                self.assertEqual(bar.current, "queued")
                self.assertEqual(bar.itemcget(app.side_items["queued"].label, "state"), "hidden", "the icons alone")
                self.assertEqual(app.fold_button.tip, "Expand the sidebar (F9)")
                self.assertEqual(app.header.itemcget(app.fold_button.icon, "text"), app.theme.glyph("unfold"))
            else:
                self.assertTrue(app.side_items["queued"].selected)
                self.assertFalse(app.side_items["queued"].label.winfo_ismapped(), "the icons alone")
                self.assertEqual(app.fold_button.icon.cget("text"), app.theme.glyph("unfold"))
            app._rebuild()  # (as for another look or language)
            self.pump(0.2)
            self.assertLess(app._side.winfo_width(), wide / 3, "still folded")
            press(app.root, "<F9>")
            self.pump(0.5)
            self.assertFalse(app.settings.sidebar_folded)
            self.assertGreaterEqual(app._side.winfo_width(), wide - 1, "open again")
            if app.header is not None:
                self.assertEqual(app._side.shown, 1.0, "the names faded back in")
            app.set_layout(show_sidebar=False)
            app.fold_sidebar()
            self.pump(0.3)
            self.assertTrue(app.settings.show_sidebar and app._side.winfo_ismapped(), "back, open")
            self.assertFalse(app.settings.sidebar_folded)

    def test_the_search_box_ends(self):
        """Its shortcut at its right end while nothing's typed, a button that clears it while something is."""
        for app in self.both():
            self.pump(0.2)
            self.assertEqual(app.search_keys.cget("text"), "Ctrl+F")
            app.tree.focus_set()
            app._place_search_hint()
            self.pump(0.05)
            self.assertTrue(app.search_keys.winfo_ismapped())
            self.assertFalse(app.search_clear.winfo_ismapped())
            app.search_var.set("ubuntu")
            self.pump(0.1)
            self.assertTrue(app.search_clear.winfo_ismapped())
            self.assertFalse(app.search_keys.winfo_ismapped())
            app.search_clear.event_generate("<Button-1>")
            self.pump(0.1)
            self.assertEqual(app.search_var.get(), "")
            self.assertFalse(app.search_clear.winfo_ismapped())

    def test_a_narrow_window_keeps_the_toolbar_in_one_row(self):
        """Where the captions don't fit, they go (all but Add URL's first), and come back with the room."""
        def captioned(app):
            if app.header is not None:
                return [k for k, b in app.buttons.items() if not b.compact]
            return [k for k, b in app.buttons.items() if b.captioned]

        def search_left(app):
            if app.header is not None:
                return app.header.coords(app.header._search[1])[0]
            return app._search_box.winfo_x()

        def last_right(app):
            b = list(app.buttons.values())[-1]
            return b.box[2] if app.header is not None else b.winfo_x() + b.winfo_width()

        for app in self.both():
            app.root.wm_maxsize(3000, 2000)  # (Tk keeps a window to the screen's size, and GitHub's machines have 1024 x 768)
            app.root.geometry("1800x700+0+0")  # (room for them all, beside the title and the window's buttons)
            self.pump(0.3)
            self.assertEqual(captioned(app), list(app.buttons))
            self.assertLess(last_right(app), search_left(app))
            app.root.geometry(f"{app.theme.px(860)}x600+0+0")
            self.pump(0.3)
            self.assertLessEqual(set(captioned(app)), {"add"})
            self.assertLess(last_right(app), search_left(app), "nothing under the search box")
            app.root.geometry("1800x700+0+0")
            self.pump(0.3)
            self.assertEqual(captioned(app), list(app.buttons))

    def test_parts_of_the_window(self):
        for app in self.both(show_sidebar=False, show_statusbar=False):
            self.pump(0.2)
            side = next(iter(app.side_items.values()))
            self.assertFalse(app.status_left.winfo_ismapped())
            app.set_filter("completed")
            self.assertEqual(app.filter_key, "completed")
            app.confirm("Nothing breaks")
            app.set_layout(show_sidebar=True, show_statusbar=True, sidebar_categories=False, sidebar_counts=False, status_items=["queue"])
            self.pump(0.3)
            self.assertTrue(app.status_queue.winfo_ismapped())
            self.assertFalse(app.status_version.winfo_ismapped() or app.status_limit.winfo_ismapped())
            self.assertFalse([k for k in app.side_items if k.startswith("cat:")])
            self.assertEqual(app.filter_key, "completed", "what's shown stays")
            del side

    def test_rows_and_colours_take_at_once(self):
        for app in self.both():
            self.add_tasks(3)
            style = tk.ttk.Style(app.root)
            for density, height in ROWS[app.theme.look].items():
                app.set_layout(density=density)
                self.assertEqual(int(style.lookup("Treeview", "rowheight")), app.theme.px(height))
            before = app.theme.c["accent"]
            app.set_layout(accent="forest")
            self.assertNotEqual(app.theme.c["accent"], before)
            self.assertEqual(len(app.tree.get_children()), 3)
            toast = app.theme.legacy["accent"]
            app.set_layout(accent="default")
            self.assertEqual((app.theme.c["accent"], app.theme.legacy["accent"]), (before, toast), "notifications keep their colours")

    @unittest.skipUnless(winapi.IS_WINDOWS, "Windows")
    def test_windows_hears_of_a_new_icon(self):
        user = ctypes.windll.user32
        user.SendMessageW.restype, user.SendMessageW.argtypes = ctypes.c_void_p, [ctypes.c_void_p, ctypes.c_uint, ctypes.c_void_p, ctypes.c_void_p]
        for app in self.both():
            with mock.patch.object(appicon, "dress", lambda p: 0):
                self.pump(0.2)
                hwnd = winapi.top_window(app.root.winfo_id())
                icons = lambda: [user.SendMessageW(hwnd, 0x7F, kind, None) for kind in (1, 0)]  # noqa: E731 (WM_GETICON)
                before = icons()
                self.assertTrue(all(before))
                app.set_layout(accent="forest")
                self.assertTrue(all(icons()))
                self.assertNotEqual(icons(), before)

    def test_the_icon_takes_the_colours_too(self):
        for app in self.both():
            def drawn():
                big = app.root._app_icons[0]
                n = big.width() // 2
                return [big.get(n, y) for y in range(big.height())]

            usual, dressed = drawn(), []
            with mock.patch.object(appicon, "dress", dressed.append):
                app.set_layout(accent="forest")
                forest = drawn()
                self.assertNotEqual(forest, usual)
                deadline = time.time() + 10
                while not app.settings.icon_file and time.time() < deadline:
                    self.pump(0.1)
                path = app.settings.icon_file
                self.assertTrue(os.path.isfile(path))
                self.assertEqual((shortcuts.custom_icon, Settings.load(app.settings_path).icon_file), (path, path))
                about = dialogs.SettingsDialog
                real = widgets.Dialog.show
                with mock.patch.object(widgets.Dialog, "show", lambda d, focus=None, wait=None: real(d, focus, False)):
                    d = about(app, "about")
                    self.pump(0.2)
                    d.destroy()
                app.set_layout(accent="ruby")
                self.assertNotIn(drawn(), (usual, forest))
                deadline = time.time() + 10
                while app.settings.icon_file == path and time.time() < deadline:
                    self.pump(0.1)
                app.set_layout(accent_icon=False)
                self.assertEqual((drawn(), app.theme.accent), (usual, "ruby"), "the colours stay, the icon is its own")
                deadline = time.time() + 10
                while (app.settings.icon_file or len(dressed) < 3) and time.time() < deadline:
                    self.pump(0.1)
                self.assertEqual((app.settings.icon_file, dressed[-1]), ("", ""))
                self.assertTrue(all(dressed[:-1]) and len(set(dressed[:-1])) == 2, dressed)  # (the one at the start may repeat it)
                app.set_layout(accent="default", accent_icon=True)
                self.assertEqual(drawn(), usual)

    def test_the_startup_animation_and_empty_lists_take_them(self):
        from downstream.ui import modern, opening

        app = self.make(look="modern", accent="sunset")
        seen = []
        real = logo.rgba_rows
        with mock.patch.object(logo, "rgba_rows", lambda *a, **k: (seen.append(k.get("stops")), real(*a, **k))[1]):
            splash = modern.Splash(app.root, app.theme, (0, 0, 900, 600), on_reveal=lambda: None)
            modern.quiet_logo(app.root, app.theme, 40)
            splash.finish()
            card = opening.Opening(app.root, app.theme, (0, 0, 900, 600), on_reveal=lambda: None)
            card._pour(0.5, 1.0, 0)  # (the water, as it's poured in)
            card.finish()
        self.assertEqual(set(seen), {accents.icon_stops("sunset")})

    def test_the_title(self):
        app = self.make(title_progress=True)
        app._show_title(0.5)
        self.assertEqual(app.root.title(), "Downstream")
        with mock.patch.object(app.manager, "any_running", lambda: True), mock.patch.object(app.manager, "total_speed", lambda: 2 * 1024 ** 2):
            app._show_title(0.421)
            self.assertEqual(app.root.title(), "42% · 2.0 MB/s - Downstream")
            app._show_title(None)
            self.assertEqual(app.root.title(), "2.0 MB/s - Downstream")
        app.settings.title_progress = False
        app._show_title(0.5)
        self.assertEqual(app.root.title(), "Downstream")

    def test_double_clicking(self):
        app = self.make()
        done, other = self.add_tasks(2)
        done.status = Status.COMPLETED
        app.refresh()
        calls = []
        for name in ("open_selected", "open_folder_selected", "properties_selected", "pause_selected", "resume_selected"):
            p = mock.patch.object(app, name, lambda name=name: calls.append(name))
            p.start()
            self.addCleanup(p.stop)
        event = mock.Mock(x=60, y=0)
        with mock.patch.object(app.tree, "identify_region", lambda x, y: "cell"):
            for task, setting, values in ((done, "open_done", {"open": "open_selected", "folder": "open_folder_selected", "properties": "properties_selected"}),
                                          (other, "open_other", {"properties": "properties_selected", "toggle": "pause_selected", "folder": "open_folder_selected"})):
                app.tree.selection_set(task.id)
                for value, called in values.items():
                    setattr(app.settings, setting, value)
                    calls.clear()
                    app._on_double_click(event)
                    self.assertEqual(calls, [called], (setting, value))
            other.status = Status.PAUSED
            app.settings.open_other = "toggle"
            calls.clear()
            app._on_double_click(event)
            self.assertEqual(calls, ["resume_selected"])
        with mock.patch.object(app.tree, "identify_region", lambda x, y: "heading"):
            calls.clear()
            app._on_double_click(event)
            self.assertEqual(calls, [])

    def test_where_it_starts(self):
        app = self.make(start_view="failed")
        self.assertEqual(app.filter_key, "failed")
        app.set_filter("paused")
        app.quit()
        self.assertEqual(app.settings.last_view, "paused")
        self.app = None
        self.assertEqual(self.make(start_view="last", last_view="paused").filter_key, "paused")

    def test_the_tray(self):
        app = self.make(tray_click="add")
        with mock.patch.object(app, "add_dialog") as add, mock.patch.object(app, "bring_to_front") as front:
            app._tray_command("click")
            self.assertEqual((add.call_count, front.call_count), (1, 1))
            app.settings.tray_click = "show"
            app._tray_command("click")
            self.assertEqual((add.call_count, front.call_count), (1, 2))
        app.settings.tray_click = "toggle"
        with mock.patch.object(app, "pause_all") as pause, mock.patch.object(app.manager, "resume_all") as resume:
            self.add_tasks(1)
            app._tray_command("click")
            app.manager.tasks[0].status = Status.PAUSED
            app._tray_command("click")
            self.assertEqual((pause.call_count, resume.call_count), (1, 1))

    def test_minimizing_to_the_tray(self):
        app = self.make(minimize_to_tray=True)
        self.pump(0.3)
        with mock.patch.object(type(app), "tray_running", True), mock.patch.object(app, "hide_to_tray") as hide:
            app.root.iconify()
            self.pump(0.4)
            self.assertEqual(hide.call_count, 1)
            app.settings.minimize_to_tray = False
            app.root.deiconify()
            self.pump(0.3)
            app.root.iconify()
            self.pump(0.3)
            self.assertEqual(hide.call_count, 1)

    def test_where_notifications_appear(self):
        app = self.make()
        area = winapi.work_area() or (0, 0, app.root.winfo_screenwidth(), app.root.winfo_screenheight())
        for corner in ("br", "bl", "tr", "tl"):
            app.settings.toast_corner = corner
            app._set_up_toasts()
            app.toasts.show("One", "first")
            app.toasts.show("Two", "second")
            app.root.update()
            one, two = app.toasts.toasts
            x, y = two.winfo_x(), two.winfo_y()
            self.assertEqual((x < (area[0] + area[2]) / 2, y < (area[1] + area[3]) / 2), (corner[1] == "l", corner[0] == "t"), corner)
            self.assertNotEqual(one.winfo_y(), y)
            app.toasts.close_all()
        app.settings.quiet_fullscreen = True
        app._set_up_toasts()
        with mock.patch.object(winapi, "busy_screen", lambda: True):
            app.toasts.show("Three", "not now")
        self.assertEqual(app.toasts.toasts, [])

    def test_sounds(self):
        wav = os.path.join(self.home, "a.wav")
        Path(wav).write_bytes(b"RIFF")
        import winsound

        with mock.patch.object(winsound, "PlaySound") as play, mock.patch.object(winapi, "message_beep") as beep:
            for choice, counts in (("none", (0, 0)), ("", (0, 1)), (wav, (1, 1)), (wav + ".gone", (1, 2))):
                winapi.play_sound(choice)
                self.assertEqual((play.call_count, beep.call_count), counts, choice)

    def test_changed_keys(self):
        for app in self.both(keys={"undo": "Ctrl+Y", "pause": "", "add": "Ctrl+D"}):
            calls = []
            for name in ("undo_remove", "pause_selected", "add_dialog"):
                p = mock.patch.object(app, name, lambda name=name, **kw: calls.append(name))
                p.start()
                self.addCleanup(p.stop)
            app._bind_keys()
            app.tree.focus_force()
            self.pump(0.1)
            for sequence in ("<Control-y>", "<Control-z>", "<Control-p>", "<Control-d>", "<Control-n>"):
                app.root.event_generate(sequence)
                self.pump(0.4)
            self.assertIn("add_dialog", calls)
            self.assertNotIn("pause_selected", calls)
            self.assertLessEqual(calls.count("add_dialog"), 1)
            self.assertEqual(app._toolbar_all()["add"][4], "Add a download (Ctrl+D)")

    def test_the_keys_window(self):
        for app in self.both():
            self.quietly(app)
            d = customize.KeysDialog(app)
            d.list.selection_set("undo")
            d._ask()
            press = lambda keysym, state: d._pressed(mock.Mock(keysym=keysym, state=state))  # noqa: E731
            press("Control_L", 0)
            press("z", 0)
            self.assertIn("can't be used", d.note.cget("text"))
            press("n", 4)  # (Add a download's)
            self.assertEqual((d.changed, d.list.set("undo", "keys"), d.list.set("add", "keys")), ({"add": "", "undo": "Ctrl+N"}, "Ctrl+N", "–"))
            d._ask()
            press("Escape", 0)
            self.assertEqual(d._asking, "")
            d.list.selection_set("pause")
            d._set("")
            self.assertEqual(d.changed["pause"], "")
            d._ok()
            self.assertEqual(d.result, {"add": "", "undo": "Ctrl+N", "pause": ""})
            d = customize.KeysDialog(app)
            d._reset()
            self.assertEqual((d.changed, d.list.set("add", "keys")), ({}, "Ctrl+N"))
            d.destroy()

    def test_starting_later_from_the_windows(self):
        for app in self.both():
            self.quietly(app)
            t, *_ = self.add_tasks(1)
            d = customize.StartAtDialog(app)
            d.time_var.set("nonsense")
            with mock.patch.object(customize, "show_message") as say:
                d._ok()
                d.day_var.set("Today")
                d.time_var.set("00:00")
                d._ok()
                self.assertEqual(say.call_count, 2)
            d.day_var.set("Tomorrow")
            d.time_var.set("23:30")
            d._ok()
            with mock.patch.object(customize.StartAtDialog, "show", lambda s, **k: (s.destroy(), d.result)[1]):
                app.tree.selection_set(t.id)
                app.start_selected_later()
            self.assertAlmostEqual(t.start_at, d.result)
            self.assertTrue(app.status_text(t).startswith("Starts "), app.status_text(t))
            a = dialogs.AddDialog(app, url="http://127.0.0.1:9/later.zip")
            with mock.patch.object(customize.StartAtDialog, "show", lambda s, **k: (s.destroy(), d.result)[1]):
                a._later()
            added = app.manager.tasks[-1]
            self.assertEqual((added.filename, added.start_at, added.status), ("later.zip", d.result, Status.QUEUED))

    def test_a_sites_rule_in_the_add_window(self):
        rules = [{"site": "127.0.0.1", "folder": r"D:\Films", "connections": 4, "limit": 1024 ** 2, "queue": "", "at_once": 0}]
        for app in self.both(site_rules=rules):
            d = dialogs.AddDialog(app, url="http://127.0.0.1:9/a.mp4")
            d._probe()
            self.assertEqual((d.folder_var.get(), d.conn_var.get(), d.limit_var.get()), (r"D:\Films", "4", "1.0 MB/s"))
            d.limit_var.set("2 MB/s")
            d.url_var.set("http://localhost:9/b.mp4")
            d._probe()
            self.assertNotEqual(d.folder_var.get(), r"D:\Films")
            self.assertEqual((d.conn_var.get(), d.limit_var.get()), ("Automatic", "2 MB/s"), "what's typed stays")
            d.url_var.set("http://127.0.0.1:9/c.mp4")
            d._probe()
            with mock.patch.object(app.manager, "add") as add, mock.patch.object(app, "after_add"):
                d._submit("queue")
            t = add.call_args.args[0]
            self.assertEqual((t.folder, t.connections, t.speed_limit), (r"D:\Films", 4, 2 * 1024 ** 2))

    def test_undo_and_retry_from_the_window(self):
        for app in self.both(confirm_delete=False):
            tasks = self.add_tasks(3)
            app.tree.selection_set([tasks[0].id, tasks[2].id])
            app.remove_selected()
            self.assertEqual(list(app.tree.get_children()), [tasks[1].id])
            self.assertEqual(app._undo_label(), "Undo removing 2 downloads")
            app.set_filter("failed")
            app.undo_remove()
            self.assertEqual((app.filter_key, list(app.tree.get_children())), ("all", [t.id for t in tasks]))
            self.assertEqual(set(app.tree.selection()), {tasks[0].id, tasks[2].id})
            app.undo_remove()
            with mock.patch.object(app.manager, "retry_failed", lambda: 2):
                app.retry_failed()
            app.speed_graph.event_generate("<Button-1>")  # (it opened nothing, and said nothing, in 1.27 and 1.28)

    def test_dragging_rows(self):
        for app in self.both():
            tasks = self.add_tasks(5)
            app.root.geometry("1100x760+0+0")
            self.pump(0.4)
            tree, moved = app.tree, []
            tree.unbind("<Double-1>")  # (two presses close together)

            def middle(i, below=False):
                x, y, w, h = tree.bbox(tasks[i].id)
                return x + 30, y + (h - 2 if below else h // 2 - 2 if not below else 0)

            def drag(start, end, below=False):
                x, y = middle(start)
                tree.event_generate("<ButtonPress-1>", x=x, y=y)
                tree.event_generate("<B1-Motion>", x=x, y=y + 3)
                ex, ey = middle(end, below)
                tree.event_generate("<B1-Motion>", x=ex, y=ey, state=0x100)
                tree.event_generate("<B1-Motion>", x=ex, y=ey, state=0x100)
                tree.event_generate("<ButtonRelease-1>", x=ex, y=ey, state=0x100)
                self.pump(0.1)

            drag(0, 3)
            self.assertEqual([app.manager.tasks.index(t) for t in tasks], [2, 0, 1, 3, 4])
            tree.selection_set([tasks[1].id, tasks[2].id])  # the two on top, together to the end
            self.pump(0.1)
            drag(1, 4, below=True)
            self.assertEqual(app.manager.tasks, [tasks[0], tasks[3], tasks[4], tasks[1], tasks[2]])
            self.assertEqual(set(tree.selection()), {tasks[1].id, tasks[2].id})
            x, y = middle(1)
            tree.event_generate("<ButtonPress-1>", x=x, y=y)  # a click on one of them: it alone
            tree.event_generate("<ButtonRelease-1>", x=x, y=y)
            self.assertEqual(tree.selection(), (tasks[1].id,))
            app.sort_by("name")
            self.pump(0.1)
            before = list(app.manager.tasks)
            drag(0, 3)
            self.assertEqual(app.manager.tasks, before, "sorted by a column: they stay")
            app.set_sort(None)
            x, y = middle(0)
            tree.event_generate("<ButtonPress-1>", x=x, y=y)
            tree.event_generate("<B1-Motion>", x=x, y=y + 40, state=0x100)
            tree.focus_force()
            tree.event_generate("<Escape>")
            tree.event_generate("<ButtonRelease-1>", x=x, y=y + 40, state=0x100)
            self.assertEqual(app.manager.tasks, before)
            del moved

    def test_dropping_on_the_window(self):
        for app in self.both():
            self.pump(0.7)
            if winapi.IS_WINDOWS:
                self.assertTrue(app.drop is not None and app.drop.registered)
            url, txt, links = (os.path.join(self.home, n) for n in ("a.url", "b.txt", "c.exe"))
            Path(url).write_text("[InternetShortcut]\nURL=https://one.example.com/a.zip\n")
            Path(txt).write_text("https://two.example.com/b.zip\nnothing\nhttps://one.example.com/a.zip")
            Path(links).write_bytes(b"MZ")
            with mock.patch.object(app, "add_dialog") as add, mock.patch.object(app, "batch_dialog") as batch, \
                    mock.patch.object(app, "open_metalink") as meta, mock.patch.object(app, "restore") as restore, \
                    mock.patch.object(app, "bring_to_front"), mock.patch.object(app, "confirm") as say:
                app._dropped("links", ["https://one.example.com/a.zip"])
                add.assert_called_once_with(url="https://one.example.com/a.zip")
                app._dropped("files", [url])
                self.assertEqual(add.call_count, 2)
                app._dropped("files", [url, txt])
                batch.assert_called_once_with(text="https://one.example.com/a.zip\nhttps://two.example.com/b.zip")
                app._dropped("files", ["x.meta4", "y.dsbackup"])
                self.assertEqual((meta.call_count, restore.call_count), (1, 1))
                app._dropped("files", [links])
                app._dropped("links", [])
                self.assertEqual(say.call_count, 2)
                app.drop.events.extend([("enter", True)])
                self.pump(0.3)
                self.assertIsNotNone(app._drop_note)
                app.drop.events.extend([("leave",), ("links", ["https://one.example.com/z"])])
                self.pump(0.3)
                self.assertIsNone(app._drop_note)
                self.assertEqual(add.call_count, 3)

    def test_everything_in_settings_is_kept(self):
        for app in self.both():
            real = widgets.Dialog.show
            with mock.patch.object(widgets.Dialog, "show", lambda d, focus=None, wait=None: real(d, focus, False)):
                d = dialogs.SettingsDialog(app, "window")
                self.pump(0.2)
                d.build_all()  # (a page filled later, while saving, would start from the settings as they were)
                for name, label in (("density", "Compact"), ("open_done", "Shows it in its folder"), ("open_other", "Pauses or resumes it"),
                                    ("start_view", "Failed"), ("speed_units", "Bits (Mb/s)"), ("size_units", "By 1000"), ("folder_by", "Site"),
                                    ("tray_click", "Opens Add download")):
                    d.own[name][0].set(label)
                for name in ("toolbar_text", "show_sidebar", "sidebar_categories", "sidebar_counts", "delete_to_bin"):
                    d.v[name].set(False)
                for name in ("title_progress", "minimize_to_tray", "pause_metered", "pause_battery"):
                    d.v[name].set(True)
                d.v["battery_level"].set("35")
                d.status_vars["version"].set(False)
                d.lists["columns"] = ["size", "status"]
                d.accent = "ruby"
                d.own_keys = {"undo": "Ctrl+Y"}
                d.own_categories = [{"name": "3D", "exts": "stl", "folder": ""}]
                d._site_rules = [{"site": "example.com", "folder": "", "connections": 2, "limit": 0, "queue": "", "at_once": 1}]
                d.notify["toast_corner"].set("tl")
                d.notify["sound_failed"].set("none")
                d._save()
            self.pump(0.3)
            s = Settings.load(app.settings_path)
            self.assertEqual((s.density, s.open_done, s.open_other, s.start_view, s.speed_units, s.size_units, s.folder_by, s.tray_click),
                             ("compact", "folder", "toggle", "failed", "bits", "1000", "site", "add"))
            self.assertEqual((s.toolbar_text, s.show_sidebar, s.sidebar_categories, s.sidebar_counts, s.delete_to_bin), (False,) * 5)
            self.assertEqual((s.title_progress, s.minimize_to_tray, s.pause_metered, s.pause_battery, s.battery_level), (True,) * 4 + (35,))
            self.assertEqual((s.status_items, s.columns, s.accent, s.keys, s.toast_corner, s.sound_failed),
                             (["graph", "limit", "queue"], ["size", "status"], "ruby", {"undo": "Ctrl+Y"}, "tl", "none"))
            self.assertEqual((s.categories[0]["name"], s.site_rules[0]["at_once"], s.site_rules[0]["site"]), ("3D", 1, "example.com"))
            self.assertIn("3D", categories.names())
            self.assertEqual((app.theme.accent, app.theme.density), ("ruby", "compact"))
            self.assertNotIn("cat:3D", app.side_items)  # (the categories are off)
            app.set_layout(show_sidebar=True, sidebar_categories=True)
            self.assertIn("cat:3D", app.side_items)
            app.settings_path.unlink()

    def test_categories_sites_and_ticks(self):
        for app in self.both():
            self.quietly(app)
            d = customize.CategoriesDialog(app.root, app.theme, [])
            new = {"name": "3D", "exts": "stl obj", "folder": ""}
            with mock.patch.object(customize.CategoryDialog, "show", lambda s, **k: (s.destroy(), dict(new))[1]):
                d._add()
                self.assertTrue(d.list.exists("3D"))
                new = {"name": "Video", "exts": "mp4", "folder": "Films"}
                d.list.selection_set("Video")
                d._edit()
            self.assertEqual(d.buttons["Remove"].cget("text"), "Reset")
            d._remove()
            self.assertEqual(d._exts("Video"), " ".join(categories.CATEGORIES["Video"]))
            d._ok()
            self.assertEqual(d.result, [{"name": "3D", "exts": "stl obj", "folder": ""}])
            c = customize.CategoryDialog(app.root, app.theme, {"music"})
            with mock.patch.object(customize, "show_message") as say:
                for name, folder in (("", ""), ("a/b", ""), ("Music", ""), ("New", "..\\x"), ("ends.", "")):
                    c.name_var.set(name)
                    c.folder_var.set(folder)
                    c._ok()
                self.assertEqual(say.call_count, 5)
            c.name_var.set("New")
            c.folder_var.set("")
            c.exts_var.set(".STL, obj  obj")
            c._ok()
            self.assertEqual(c.result, {"name": "New", "exts": "stl obj", "folder": ""})
            r = customize.SiteRuleDialog(app.root, app.theme, app)
            with mock.patch.object(customize, "show_message") as say:
                r._ok()
                r.site_var.set("https://Files.Example.com/x")
                r.once_var.set("none")
                r._ok()
                self.assertEqual(say.call_count, 2)
            r.once_var.set("2")
            r.conn_var.set("Automatic")
            r._ok()
            self.assertEqual(r.result, {"site": "files.example.com", "folder": "", "limit": 0, "queue": "", "connections": -1, "at_once": 2})
            self.assertEqual(customize.rule_text(r.result, []), "automatic connections · 2 at a time")
            t = customize.TickDialog(app.root, app.theme, "Pick", "", [("a", "A"), ("b", "B"), ("c", "C")], ["a"], ["b"], 2)
            t._reset()
            with mock.patch.object(customize, "show_message") as say:
                for var in t.vars.values():
                    var.set(True)
                t._ok()
                self.assertEqual(say.call_count, 1)
            t.vars["a"].set(False)
            t._ok()
            self.assertEqual(t.result, ["b", "c"])

    def test_backing_up_and_restoring_from_the_window(self):
        path = os.path.join(self.home, "x.dsbackup")
        for app in self.both(theme="light", accent="ocean"):
            self.quietly(app)
            self.add_tasks(2)
            with mock.patch.object(customize.filedialog, "asksaveasfilename", lambda **k: path):
                app.back_up()
                d = next(w for w in app.root.winfo_children() if isinstance(w, customize.BackupDialog))
                d._ok()
            app.set_layout(accent="default")
            app.manager.tasks.clear()
            app.restore(path)
            r = next(w for w in app.root.winfo_children() if isinstance(w, customize.RestoreDialog))
            r._ok()
            self.assertEqual((app.settings.accent, len(app.manager.tasks), app.theme.accent), ("ocean", 2, "ocean"))
            with mock.patch.object(customize, "show_message") as say:
                Path(path).write_text("junk")
                app.restore(path)
                self.assertEqual(say.call_count, 1)


for _name in [n for n in dir(_WindowTests) if n.startswith("test")]:
    if _name not in CustomWindowTests.__dict__:
        setattr(CustomWindowTests, _name, None)
del _WindowTests

if __name__ == "__main__":
    unittest.main()
