"""The main window's own title bar (Windows 11): the toolbar's row in place of Windows' strip, with the title at its left
and the window's buttons in its top right-hand corner, in Modernized and in the legacy look (see ui/chrome.py)."""

import ctypes
import sys
import unittest
from unittest import mock

from downstream import config, winapi
from downstream.ui import fx
from downstream.ui.chrome import (HTCAPTION, HTCLIENT, HTMAXBUTTON, HTTOP, HTTOPLEFT, HTTOPRIGHT, HTTRANSPARENT,
                                  SC_CLOSE, SC_MAXIMIZE, SC_MINIMIZE, SC_RESTORE, passes, zone)

from .test_looks import WindowTests as _WindowTests

WM_NCHITTEST, WM_NCMOUSEMOVE, WM_NCLBUTTONDOWN, WM_NCLBUTTONUP, WM_NCACTIVATE = 0x84, 0xA0, 0xA1, 0xA2, 0x86


class ZoneTests(unittest.TestCase):
    """What Windows is told is where (in the window's client area, 1000 wide; the row 40 high, the top edge 8)."""

    MAXIMIZE = (862, 0, 908, 40)

    def at(self, x, y, maximized=False):
        return zone(x, y, 1000, maximized, 8, 40, self.MAXIMIZE)

    def test_the_top_edge_resizes_the_window(self):
        self.assertEqual(self.at(500, 0), HTTOP)
        self.assertEqual(self.at(500, 7), HTTOP)
        self.assertEqual(self.at(3, 2), HTTOPLEFT)
        self.assertEqual(self.at(995, 2), HTTOPRIGHT)
        self.assertEqual(self.at(880, 2), HTTOP, "over the maximize button too, as over Windows' own")

    def test_the_rest_of_the_row_is_the_title_bar(self):
        self.assertEqual(self.at(500, 8), HTCAPTION)
        self.assertEqual(self.at(500, 39), HTCAPTION)
        self.assertEqual(self.at(500, 40), HTCLIENT)
        self.assertEqual(self.at(880, 20), HTMAXBUTTON, "Windows' own maximize button: its snap layouts open there")
        self.assertEqual(self.at(908, 20), HTCAPTION, "(the close button is Downstream's, over the row)")

    def test_maximized_it_has_no_edge_to_resize_by(self):
        self.assertEqual(self.at(500, 0, maximized=True), HTCAPTION)
        self.assertEqual(self.at(3, 2, maximized=True), HTCAPTION)
        self.assertEqual(self.at(880, 2, maximized=True), HTMAXBUTTON, "the button reaches the screen's top")

    def test_what_passes_the_pointer_on(self):
        self.assertTrue(passes("row", 20, False, 8, 40), "the toolbar's gaps, the title: the title bar")
        self.assertFalse(passes("row", 40, False, 8, 40), "below the row, the window's own")
        self.assertTrue(passes("row", 2, True, 8, 40))
        self.assertFalse(passes("edge", 20, False, 8, 40), "the buttons and the search box take the pointer")
        self.assertTrue(passes("edge", 2, False, 8, 40), "except at the top edge, to resize by")
        self.assertFalse(passes("edge", 2, True, 8, 40), "(which a maximized window hasn't)")
        self.assertTrue(passes("maximize", 20, False, 8, 40), "Windows looks after the maximize button")


@unittest.skipUnless(sys.platform == "win32" and winapi.rounds_windows(), "Windows 11's")
class TitleBarTests(_WindowTests):
    """(With WindowTests' ways of opening a window; its own tests aren't run again here.)"""

    def setUp(self):
        super().setUp()
        retired = mock.patch.object(config, "MODERN_LOOK", False)
        retired.start()
        self.addCleanup(retired.stop)
        self.user = ctypes.WinDLL("user32")
        from ctypes import wintypes

        self.wintypes = wintypes
        u = self.user
        u.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        u.SendMessageW.restype = ctypes.c_ssize_t
        u.GetWindowRect.argtypes = u.GetClientRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
        u.ClientToScreen.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.POINT)]

    # ---- helpers

    def client_top(self, app):
        """How far below the window's top its client area starts."""
        w = self.wintypes
        rect, point = w.RECT(), w.POINT(0, 0)
        self.user.GetWindowRect(app.title_bar.frame, ctypes.byref(rect))
        self.user.ClientToScreen(app.title_bar.frame, ctypes.byref(point))
        return point.y - rect.top

    def lparam(self, app, x, y):
        point = self.wintypes.POINT(x, y)
        self.user.ClientToScreen(app.title_bar.frame, ctypes.byref(point))
        return (point.y & 0xFFFF) << 16 | (point.x & 0xFFFF)

    def hit(self, app, widget, x, y):
        """What the window of `widget` (None: the frame's) tells Windows is at (x, y) in the client area."""
        hwnd = app.title_bar.frame if widget is None else widget.winfo_id()
        return self.user.SendMessageW(hwnd, WM_NCHITTEST, 0, self.lparam(app, x, y))

    def activate(self, app):
        """As Windows says when the window becomes the active one (the tests' windows open behind whatever is)."""
        self.user.SendMessageW(app.title_bar.frame, WM_NCACTIVATE, 1, 0)
        self.settle(app)

    def settle(self, app):
        """Until the colours have stopped gliding (however busy the computer is)."""
        self.pump(0.1)
        clock = fx.clock_for(app.root)
        for _ in range(200):
            if not any(clock.running((b, "colours")) for b in app.title_bar.buttons.values()):
                return
            self.pump(0.01)

    @staticmethod
    def middle(app, widget):
        root = app.root
        return (widget.winfo_rootx() - root.winfo_rootx() + widget.winfo_width() // 2,
                widget.winfo_rooty() - root.winfo_rooty() + widget.winfo_height() // 2)

    # ---- the tests

    def test_the_toolbar_is_the_title_bar_in_both_looks(self):
        for look in ("modernized", "legacy"):
            with self.subTest(look=look):
                app = self.make(look=look)
                self.activate(app)
                bar, root, px, c = app.title_bar, app.root, app.theme.px, app.theme.c
                self.assertTrue(bar.on and bar.frame)
                self.assertEqual(self.client_top(app), 0, "Windows' strip is gone")
                self.assertEqual(bar.title.cget("text"), "Downstream")
                self.assertEqual(bar.title.cget("image"), "", "the title alone, without the icon")
                self.assertLess(bar.title.winfo_rootx(), app.menu_button.winfo_rootx(), "the title, left of ☰")
                self.assertEqual(bar.title.winfo_rootx() - root.winfo_rootx(), px(16))
                self.assertEqual(str(bar.title.cget("font")), str(app.theme.fonts["base"]))
                self.assertEqual(bar.title.cget("fg"), c["text"])
                right = root.winfo_rootx() + root.winfo_width()
                buttons = [bar.buttons[k] for k in ("minimize", "maximize", "close")]
                for i, button in enumerate(buttons):
                    self.assertEqual(button.winfo_width(), px(46))
                    self.assertEqual(button.winfo_rooty(), root.winfo_rooty(), "flush with the window's top")
                    self.assertEqual(button.winfo_rootx() + button.winfo_width(), right - (2 - i) * px(46))
                    self.assertEqual(button.winfo_height(), bar.row, "as tall as the row")
                    self.assertEqual(button.cget("bg"), c["bg"])
                    self.assertEqual(button.cget("fg"), c["text"])
                self.assertEqual(bar.row, bar.line.winfo_rooty() - root.winfo_rooty(), "down to the line under the row")
                search = app._search_box
                self.assertLessEqual(search.winfo_rootx() + search.winfo_width(), buttons[0].winfo_rootx() - px(8),
                                     "the search box leaves the buttons their room")
                self.assertEqual([b.cget("text") for b in buttons], ["", "", ""])

    def test_windows_finds_the_title_bar_where_it_should(self):
        app = self.make(look="modernized")
        self.pump(0.2)
        bar, root = app.title_bar, app.root
        width, row = root.winfo_width(), bar.row
        edge = bar._edge()
        self.assertEqual(self.hit(app, None, width // 2, 1), HTTOP)
        self.assertEqual(self.hit(app, None, 1, 1), HTTOPLEFT)
        self.assertEqual(self.hit(app, None, width - 2, 1), HTTOPRIGHT)
        self.assertEqual(self.hit(app, None, width // 2, row // 2), HTCAPTION)
        self.assertEqual(self.hit(app, None, *self.middle(app, bar.buttons["maximize"])), HTMAXBUTTON)
        self.assertEqual(self.hit(app, None, width // 2, row + 20), HTCLIENT)
        for widget in (app._toolbar, bar.title, root, bar.room):
            with self.subTest(widget=str(widget)):
                self.assertEqual(self.hit(app, widget, self.middle(app, widget)[0], row // 2), HTTRANSPARENT,
                                 "passes the pointer to the frame: the title bar")
        self.assertEqual(self.hit(app, root, width // 2, row + 20), HTCLIENT, "the window's contents are its own")
        for widget in (app.menu_button, app.buttons["add"], app.search_entry, bar.buttons["minimize"], bar.buttons["close"]):
            with self.subTest(widget=str(widget)):
                x, y = self.middle(app, widget)
                self.assertEqual(self.hit(app, widget, x, y), HTCLIENT, "a button takes the pointer")
                self.assertEqual(self.hit(app, widget, x, edge - 1), HTTRANSPARENT, "but not at the top edge")
        self.assertEqual(self.hit(app, bar.buttons["maximize"], *self.middle(app, bar.buttons["maximize"])),
                         HTTRANSPARENT, "the maximize button is Windows' own as far as Windows is concerned")

    def test_its_buttons_do_what_windows_own_do(self):
        app = self.make(look="legacy")
        self.pump(0.2)
        bar = app.title_bar
        with mock.patch.object(bar, "command") as command:
            for kind, code in (("minimize", SC_MINIMIZE), ("close", SC_CLOSE)):
                button = bar.buttons[kind]
                button.event_generate("<Enter>", x=5, y=5)
                button.event_generate("<ButtonPress-1>", x=5, y=5)
                self.pump(0.05)
                self.assertTrue(button.down)
                button.event_generate("<ButtonRelease-1>", x=5, y=5)
                command.assert_called_once_with(code)
                command.reset_mock()
                self.assertFalse(button.hover or button.down)
            button = bar.buttons["close"]
            button.event_generate("<ButtonPress-1>", x=5, y=5)
            button.event_generate("<ButtonRelease-1>", x=-50, y=5)
            command.assert_not_called()  # (let go elsewhere: nothing, as with Windows' own)

            send, frame = self.user.SendMessageW, bar.frame
            where = self.lparam(app, *self.middle(app, bar.buttons["maximize"]))
            self.assertEqual(send(frame, WM_NCLBUTTONUP, HTMAXBUTTON, where), 0)
            command.assert_not_called()  # (not pressed there first)
            self.assertEqual(send(frame, WM_NCLBUTTONDOWN, HTMAXBUTTON, where), 0, "Windows doesn't draw its own")
            self.assertTrue(bar.down)
            self.assertEqual(send(frame, WM_NCLBUTTONUP, HTMAXBUTTON, where), 0)
            command.assert_called_once_with(SC_MAXIMIZE)
            self.assertFalse(bar.down)

    def test_the_maximize_button_shows_what_windows_says(self):
        app = self.make(look="modernized")
        self.pump(0.2)
        bar, c = app.title_bar, app.theme.c
        button = bar.buttons["maximize"]
        where = self.lparam(app, *self.middle(app, button))
        self.user.SendMessageW(bar.frame, WM_NCMOUSEMOVE, HTMAXBUTTON, where)
        self.assertTrue(bar.hover)
        bar._told()  # (what the queued event does; the pointer isn't really there, so Windows says it left at once)
        self.assertEqual(button.targets()[(button, "bg")], c["hover"])
        self.pump(0.3)
        self.assertFalse(bar.hover, "and it went")
        self.assertEqual(button.cget("bg"), c["bg"])

        self.user.SendMessageW(bar.frame, WM_NCACTIVATE, 0, 0)
        self.pump(0.4)
        self.assertFalse(bar.active)
        self.assertEqual(bar.title.cget("fg"), c["muted"], "dimmer while the window isn't active")
        for kind, b in bar.buttons.items():
            self.assertEqual(b.cget("fg"), c["faint"], kind)
        self.user.SendMessageW(bar.frame, WM_NCACTIVATE, 1, 0)
        self.pump(0.4)
        self.assertEqual(bar.title.cget("fg"), c["text"])
        self.assertEqual(button.cget("fg"), c["text"])

    def test_maximized_it_shows_restore_and_keeps_its_contents_on_the_screen(self):
        app = self.make(look="modernized")
        self.pump(0.2)
        bar, root = app.title_bar, app.root
        try:
            root.state("zoomed")
            self.pump(0.5)
            self.assertTrue(bar.zoomed)
            self.assertEqual(bar.buttons["maximize"].cget("text"), "", "restore")
            point = self.wintypes.POINT(0, 0)
            self.user.ClientToScreen(bar.frame, ctypes.byref(point))
            area = winapi.monitor_work_area(root.winfo_rootx() + 50, root.winfo_rooty() + 50)
            self.assertEqual(point.y, area[1], "its top at the screen's top (the frame is off the screen there)")
            with mock.patch.object(bar, "command") as command:
                where = self.lparam(app, *self.middle(app, bar.buttons["maximize"]))
                self.user.SendMessageW(bar.frame, WM_NCLBUTTONDOWN, HTMAXBUTTON, where)
                self.user.SendMessageW(bar.frame, WM_NCLBUTTONUP, HTMAXBUTTON, where)
                command.assert_called_once_with(SC_RESTORE)
        finally:
            root.state("normal")
            self.pump(0.3)
        self.assertFalse(bar.zoomed)
        self.assertEqual(bar.buttons["maximize"].cget("text"), "")
        self.assertEqual(self.client_top(app), 0)

    def test_it_stays_through_changes_and_goes_with_the_retired_look(self):
        app = self.make(look="modernized")
        self.pump(0.2)
        bar = app.title_bar
        app.set_look("legacy")
        self.pump(0.3)
        self.assertIs(app.title_bar, bar, "one for the window")
        self.assertTrue(bar.on)
        self.assertTrue(all(b.winfo_ismapped() for b in bar.buttons.values()), "the new toolbar's own buttons")
        self.assertEqual(bar.title.master, app._toolbar)
        self.assertEqual(self.client_top(app), 0)
        app.set_theme("light")
        self.activate(app)
        self.assertEqual(bar.title.cget("bg"), app.theme.c["bg"])
        self.assertEqual(bar.buttons["close"].cget("bg"), app.theme.c["bg"])
        self.assertEqual(bar.buttons["close"].cget("fg"), app.theme.c["text"])

        with mock.patch.object(config, "MODERN_LOOK", True):
            app.set_look("modern")
            self.pump(0.3)
            self.assertFalse(bar.on, "the retired modern look's header goes under Windows' title bar")
            self.assertGreater(self.client_top(app), 0)
            app.set_look("modernized")
            self.pump(0.3)
            self.assertTrue(bar.on)
            self.assertEqual(self.client_top(app), 0)

    def test_the_window_keeps_the_size_it_was_given(self):
        """What's in it stays the size that was kept, not that and the title bar Windows had (or Downstream would grow by
        a title bar each time it opens); and there and back again through the retired look."""
        px = self.make(look="modernized").theme.px
        w, h = px(880), px(540)  # (just above its smallest, within GitHub's smaller screen)
        app = self.make(look="modernized", geometry=f"{w}x{h}+40+40")
        self.pump(0.2)
        root = app.root
        self.assertEqual(self.client_top(app), 0)
        self.assertEqual(root.winfo_geometry(), f"{w}x{h}+40+40")
        with mock.patch.object(config, "MODERN_LOOK", True):
            app.set_look("modern")
            self.pump(0.3)
            self.assertGreater(self.client_top(app), 0)
            self.assertEqual(root.winfo_geometry(), f"{w}x{h}+40+40", "under Windows' title bar, the same inside")
            app.set_look("modernized")
            self.pump(0.3)
        self.assertEqual(self.client_top(app), 0)
        self.assertEqual(root.winfo_geometry(), f"{w}x{h}+40+40")

    def test_the_toolbar_still_fits(self):
        app = self.make(look="modernized")
        self.pump(0.2)
        bar, root, px = app.title_bar, app.root, app.theme.px
        root.geometry(f"{root.minsize()[0]}x600")  # (as narrow as it goes)
        self.pump(0.4)
        self.assertFalse(app.buttons["batch"].caption.winfo_ismapped(), "the captions go first")
        search = app._search_box
        self.assertLessEqual(search.winfo_rootx() + search.winfo_width(), bar.buttons["minimize"].winfo_rootx())
        self.assertLessEqual(bar.title.winfo_rootx() + bar.title.winfo_width(), app.menu_button.winfo_rootx())
        self.assertTrue(search.winfo_ismapped())

    def test_before_windows_11_windows_own_stays(self):
        with mock.patch.object(winapi, "rounds_windows", return_value=False):
            app = self.make(look="modernized")
        self.pump(0.2)
        self.assertIsNone(app.title_bar)
        self.assertGreater(self.client_top_of(app), 0)
        first = sorted(app._toolbar.pack_slaves(), key=lambda w: w.winfo_x())[0]
        self.assertIs(first, app.menu_button, "the toolbar as it was: ☰ first")

    def client_top_of(self, app):
        w = self.wintypes
        hwnd = winapi.window_handle(app.root)
        rect, point = w.RECT(), w.POINT(0, 0)
        self.user.GetWindowRect(hwnd, ctypes.byref(rect))
        self.user.ClientToScreen(hwnd, ctypes.byref(point))
        return point.y - rect.top


for _name in [n for n in dir(_WindowTests) if n.startswith("test_")]:
    if _name not in TitleBarTests.__dict__:
        setattr(TitleBarTests, _name, None)
del _WindowTests

if __name__ == "__main__":
    unittest.main()
