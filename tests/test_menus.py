import gc
import re
import tkinter as tk
import unittest
from unittest import mock

from downstream import winapi
from downstream.ui import fx, menus
from downstream.ui.menus import KEY_TAG, PopupMenu
from downstream.ui.theme import Theme
from downstream.ui.widgets import MainMenu


def press(widget, sequence):
    """Run what a key is bound to on a widget, as if pressed (a generated key goes astray while another program has the
    keyboard)."""
    script = widget.bind(sequence)
    for code, value in (("%W", widget._w), ("%K", "x"), ("%A", "{}"), ("%D", "{}"), ("%T", "2")):
        script = script.replace(code, value)
    widget.tk.eval("catch {" + re.sub(r"%[#bfhkstwxyENXY]", "0", script) + "}")  # (catch: the "break" a handler ends with)


class Ev:
    """Just the fields the menu reads from a Tk event."""

    def __init__(self, keysym="", char="", x_root=0, y_root=0, num=1):
        self.keysym, self.char, self.x_root, self.y_root, self.num = keysym, char, x_root, y_root, num


class PopupMenuTests(unittest.TestCase):
    """How menus behave, in the legacy look (items are labels in a grid). ModernPopupMenuTests runs the same
    tests on the modern look's menus (items drawn on a canvas)."""

    LOOK = "legacy"

    @classmethod
    def setUpClass(cls):
        try:
            cls.root = tk.Tk()
        except tk.TclError as e:  # no desktop to draw on
            raise unittest.SkipTest(str(e))
        cls.root.geometry("320x220+120+120")
        cls.root.attributes("-topmost", True)  # so pointing at it finds it, whatever else is open
        # Menus close when the app loses the focus; a test window may never have had it.
        cls.focus_check, menus.FOCUS_CHECK = menus.FOCUS_CHECK, 600_000
        # These tests are about how menus behave; the modern look's transitions are tested in test_looks.
        fx.clock_for(cls.root).enabled = False
        cls.theme = Theme(cls.root, "dark", cls.LOOK)
        cls.theme.apply()
        cls.entry = tk.Entry(cls.root)
        cls.entry.pack()
        cls.root.update()

    @classmethod
    def tearDownClass(cls):
        menus.FOCUS_CHECK = cls.focus_check
        gc.collect()  # free Tk variables here, not later on some download thread
        cls.root.destroy()

    def setUp(self):
        self.calls = []
        self.menu = None
        self.flag = tk.BooleanVar(self.root, False)
        self.choice = tk.StringVar(self.root, "dark")

    def tearDown(self):
        if self.menu is not None:
            self.menu.unpost()
        self.pump()
        self.menu = self.flag = self.choice = None

    def pump(self):
        for _ in range(5):
            self.root.update()

    def post(self, x=None, y=None) -> PopupMenu:
        """Open, Copy, ---, Move >, Details [check], Light (radio), Delete; Open is disabled."""
        m = self.theme.make_menu(self.root)
        log = self.calls.append
        m.add_command(label="Open", accelerator="Enter", command=lambda: log("open"), state="disabled")
        m.add_command(label="Copy", accelerator="Ctrl+C", command=lambda: log("copy"))
        m.add_separator()
        sub = self.theme.make_menu(m)
        sub.add_command(label="Up", command=lambda: log("up"))
        sub.add_command(label="Down", command=lambda: log("down"))
        m.add_cascade(label="Move", menu=sub)
        m.add_checkbutton(label="Details", variable=self.flag, command=lambda: log("details"))
        m.add_radiobutton(label="Light", variable=self.choice, value="light")
        m.add_command(label="Delete", command=lambda: log("delete"))
        if x is None:
            x, y = self.root.winfo_rootx() + 150, self.root.winfo_rooty() + 40
        m.popup(x, y)
        self.menu = m
        self.pump()
        return m

    @property
    def session(self):
        return self.menu._session

    # ---- what an item looks like and where it is, in either look

    def spot(self, level, i):
        """A screen point inside item i (its label), and the widget there with the point on it."""
        if level.canvas is None:
            cell = level.rows[i][1]
            return cell.winfo_rootx() + 4, cell.winfo_rooty() + 4, cell, 4, 4
        x, y = level.canvas.coords(level.rows[i][1])[0] + 4, level.row_y[i][0] + 4
        return level.canvas.winfo_rootx() + int(x), level.canvas.winfo_rooty() + int(y), level.canvas, int(x), int(y)

    def top_of(self, level, i):
        if level.canvas is None:
            return level.rows[i][1].winfo_rooty()
        return level.canvas.winfo_rooty() + level.row_y[i][0]

    def is_lit(self, level, i):
        if level.canvas is None:
            return level.rows[i][1].cget("bg") == self.theme.c["hover"]
        canvas = level.canvas
        return (canvas.itemcget(level.pill, "state") == "normal" and level.pill_y == level.row_y[i][0]
                and canvas.itemcget(level.pill, "image") == str(level.pics["lit"]))

    def text_colour(self, level, i):
        if level.canvas is None:
            return level.rows[i][1].cget("fg")
        return level.canvas.itemcget(level.rows[i][1], "fill")

    def mark_of(self, level, i):
        if level.canvas is None:
            return level.rows[i][0].cget("text")
        return level.canvas.itemcget(level.rows[i][0], "text")

    def press_keys(self, *keys):
        for k in keys:
            self.session._key(Ev(keysym=k, char=k if len(k) == 1 else ""))

    def test_keyboard_skips_disabled_and_separators(self):
        self.post()
        level = self.session.levels[0]
        self.press_keys("Down")
        self.assertEqual(level.active, 1)  # Copy: Open is disabled
        self.press_keys("Down")
        self.assertEqual(level.active, 3)  # the separator is skipped too
        self.press_keys("Up", "Up")
        self.assertEqual(level.active, 6, "Up from the first usable item wraps to the last")
        self.press_keys("Home", "Return")
        self.pump()
        self.assertEqual(self.calls, ["copy"])
        self.assertFalse(self.menu.posted)
        self.assertEqual(str(self.root.tk.call("grab", "current")), "")

    def test_submenu_from_the_keyboard(self):
        self.post()
        self.press_keys("Down", "Down", "Right")
        levels = self.session.levels
        self.assertEqual(len(levels), 2)
        self.assertEqual(levels[1].active, 0, "the submenu opens with its first item lit")
        self.assertEqual(levels[0].active, 3)
        self.press_keys("Escape")
        self.assertEqual(len(self.session.levels), 1, "Esc closes just the submenu")
        self.press_keys("Right", "Down", "Return")
        self.pump()
        self.assertEqual(self.calls, ["down"])

    def test_submenu_sits_beside_its_item(self):
        self.post()
        self.press_keys("Down", "Down", "Right")
        parent, child = self.session.levels
        self.pump()
        self.assertEqual(child.x, parent.x + parent.width - 1)
        self.assertEqual(self.top_of(child, 0), self.top_of(parent, 3))

    def test_check_and_radio_items(self):
        self.post()
        self.press_keys("d")  # Details and Delete both start with d: the first is lit, nothing chosen yet
        self.assertEqual(self.session.levels[0].active, 4)
        self.press_keys("Return")
        self.pump()
        self.assertTrue(self.flag.get())
        self.assertEqual(self.calls, ["details"])

        self.post()
        self.assertTrue(self.mark_of(self.session.levels[0], 4), "a ticked item shows its mark")
        self.press_keys("l")  # only Light starts with l, so it's chosen at once
        self.pump()
        self.assertEqual(self.choice.get(), "light")
        self.assertFalse(self.menu.posted)

    def test_mouse_click_on_an_item(self):
        self.post()
        level = self.session.levels[0]
        x, y, *_ = self.spot(level, 1)
        # The release of the right-click that opened the menu doesn't choose anything.
        self.session._release(Ev(x_root=x, y_root=y, num=3))
        self.assertTrue(self.menu.posted)
        self.session._motion(Ev(x_root=x, y_root=y))
        self.assertEqual(level.active, 1)
        self.assertTrue(self.is_lit(level, 1))
        self.session._press(Ev(x_root=x, y_root=y))
        self.session._release(Ev(x_root=x, y_root=y))
        self.pump()
        self.assertEqual(self.calls, ["copy"])

    def test_disabled_item_does_nothing(self):
        self.post()
        level = self.session.levels[0]
        x, y, *_ = self.spot(level, 0)
        self.session._motion(Ev(x_root=x, y_root=y))
        self.assertEqual(level.active, -1)
        self.session._press(Ev(x_root=x, y_root=y))
        self.session._release(Ev(x_root=x, y_root=y))
        self.pump()
        self.assertEqual(self.calls, [])
        self.assertTrue(self.menu.posted)
        self.assertEqual(self.text_colour(level, 0), self.theme.c["faint"])

    def test_click_outside_closes(self):
        self.post()
        self.session._press(Ev(x_root=self.root.winfo_rootx() + 5, y_root=self.root.winfo_rooty() + 5))
        self.pump()
        self.assertFalse(self.menu.posted)
        self.assertEqual(self.calls, [])

    def test_events_from_tk(self):
        """Real Tk events, not handler calls: hover lights an item, and the grab brings a click on the window
        under the menu to the menu, which closes."""
        self.post()
        self.assertEqual(str(self.root.tk.call("grab", "status", str(self.session.levels[0].win))), "global")
        x, y, widget, wx, wy = self.spot(self.session.levels[0], 1)
        widget.event_generate("<Motion>", x=wx, y=wy, rootx=x, rooty=y)
        self.pump()
        self.assertEqual(self.session.levels[0].active, 1)
        x, y = self.entry.winfo_rootx() + 2, self.entry.winfo_rooty() + 2
        self.entry.event_generate("<ButtonPress-1>", x=2, y=2, rootx=x, rooty=y)
        self.pump()
        self.assertFalse(self.menu.posted)
        self.assertEqual(self.calls, [])
        self.assertEqual(str(self.root.tk.call("grab", "current")), "")

    def test_the_menu_behind_its_button(self):
        """The window's menus are submenus of one menu (the ☰ button's), each with its Alt key beside it. Alt and a menu's
        letter opens it at that menu, its first item lit; F10 opens it with its first menu lit; the button is lit while
        it's open."""
        held = []
        button = type("Button", (), {"set_held": lambda self, on: held.append(on)})()
        main = MainMenu(self.root, self.theme, anchor=lambda: (self.root.winfo_rootx() + 10, self.root.winfo_rooty() + 10,
                                                               self.root.winfo_rooty()))
        main.button = button
        built = []
        main.add("File", lambda m: (built.append("file"), m.add_command(label="Quit")))
        main.add("&Views", lambda m: (built.append("view"), m.add_command(label="Zoom"), m.add_command(label="Wide")))
        try:
            self.assertEqual(main.titles, ["File", "Views"])
            self.assertEqual(sorted(main._keys), ["<Alt-f>", "<Alt-v>", "<F10>"])
            main.post()
            self.pump()
            menu = main._open
            self.assertTrue(main.posted)
            self.assertEqual([(e["type"], e["label"], e["accelerator"]) for e in menu.entries],
                             [("cascade", "File", "Alt+F"), ("cascade", "Views", "Alt+V")])
            self.assertEqual(built, ["file", "view"], "each menu is filled as it opens, as it is now")
            self.assertEqual(held, [True])
            self.assertEqual(menu._session.levels[0].active, -1, "opened with the mouse: nothing lit")
            menu.unpost()
            self.assertFalse(main.posted)
            self.assertEqual(held, [True, False], "the button lets go")
            # Alt+V: at the Views menu, its first item lit, as a menu bar's Alt+V did.
            press(self.root, "<Alt-v>")
            session = main._open._session  # (looked at before the pointer, wherever it is, can light another item)
            self.assertEqual(len(session.levels), 2)
            self.assertEqual(session.levels[0].active, 1)
            self.assertEqual(session.levels[1].menu.entries[session.levels[1].active]["label"], "Zoom")
            self.pump()
            session._key(Ev(keysym="Escape"))  # back to the list of menus
            self.pump()
            self.assertEqual(len(session.levels), 1)
            main._open.unpost()
            press(self.root, "<F10>")
            self.assertEqual(main._open._session.levels[0].active, 0, "F10: the first menu lit")
            self.pump()
            main._open.unpost()
        finally:
            main.destroy()
        self.assertEqual(main._keys, [])
        self.assertFalse(self.root.bind("<Alt-v>"), "its keys go with it")

    def test_switching_to_another_app_closes(self):
        self.post()
        real_call = menus._Session._call

        def call(session, *args):  # the app has no focus any more
            return "" if args == ("focus",) else real_call(session, *args)

        with mock.patch.object(menus._Session, "_call", call):
            self.session._check_focus()
        self.assertFalse(self.menu.posted)

    def test_keys_are_borrowed_and_given_back(self):
        self.root.focus_force()
        self.entry.focus_set()
        self.pump()
        if str(self.root.tk.call("focus")) != str(self.entry):
            self.skipTest("the test window didn't get the keyboard focus")
        self.post()
        self.assertEqual(self.entry.bindtags()[0], KEY_TAG)
        self.entry.event_generate("<KeyPress>", keysym="Down")
        self.pump()
        self.assertEqual(self.session.levels[0].active, 1, "keys typed reach the menu, not the entry")
        self.menu.unpost()
        self.assertNotIn(KEY_TAG, self.entry.bindtags())

    def test_stays_on_screen(self):
        left, top, right, bottom = winapi.monitor_work_area(200, 200) or (
            0, 0, self.root.winfo_screenwidth(), self.root.winfo_screenheight())
        self.post(right - 5, bottom - 5)
        level = self.session.levels[0]
        self.pump()
        w, h = level.win.winfo_width(), level.win.winfo_height()
        self.assertLessEqual(level.x + w, right)
        self.assertLessEqual(level.y + h, bottom)
        self.assertEqual(level.x, right - 5 - w, "opens to the left of the pointer")
        self.assertEqual(level.y, bottom - 5 - h, "and upwards")

    def test_posting_again_replaces_the_open_menu(self):
        m = self.post()
        first = m._session
        m.popup(self.root.winfo_rootx() + 10, self.root.winfo_rooty() + 10)
        self.pump()
        self.assertTrue(first.closed)
        self.assertIsNot(m._session, first)
        toplevels = [w for w in self.root.winfo_children() if isinstance(w, tk.Toplevel)]
        self.assertEqual(len(toplevels), 1)


class ModernPopupMenuTests(PopupMenuTests):
    """The same, for the modern look's menus, drawn on a canvas (with animation off: these are about
    behaviour; the motion is tested in test_looks)."""

    LOOK = "modern"

    def test_items_are_drawn_on_a_canvas(self):
        self.post()
        level = self.session.levels[0]
        self.assertIsNotNone(level.canvas)
        self.assertIsNone(level.rows[2], "the separator")
        self.assertEqual(set(level.lights), {0, 1, 3, 4, 5, 6}, "every item's edge can light up")
        self.assertFalse(level.lights[0].enabled, "except the disabled one")


if __name__ == "__main__":
    unittest.main()
