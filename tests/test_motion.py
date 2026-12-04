"""The EG apps' motion (ui/motion.py) in Modernized and the legacy look, and Settings filling its pages as they're
needed."""

import time
import tkinter as tk
import unittest
from tkinter import ttk
from unittest import mock

from downstream.ui import fx, motion, widgets
from downstream.ui.theme import MODERNIZED_PALETTES, Theme

from .test_looks import TkCase, WindowTests as _WindowTests


class CurveTests(unittest.TestCase):
    def test_the_curves(self):
        for ease in (motion.enter, motion.move, motion.leave):
            self.assertEqual((ease(0), ease(1)), (0.0, 1.0))
            values = [ease(i / 50) for i in range(51)]
            self.assertEqual(values, sorted(values), "never back")
        self.assertGreater(motion.enter(0.2), 0.6, "arriving: most of the way at once, then settling")
        self.assertLess(motion.leave(0.5), 0.2, "going: slowly, then all at once")
        self.assertAlmostEqual(motion.bezier(0.25, 0.25, 0.75, 0.75)(0.3), 0.3, places=2, msg="a straight line is linear")


class FieldTests(TkCase):
    def test_fields_are_flush(self):
        """Modernized's text fields have one even edge all round: no brighter line along the foot."""
        theme = Theme(self.root, "dark", "modernized")
        theme.apply()
        style = ttk.Style(self.root)
        c = MODERNIZED_PALETTES["dark"]
        for key in ("field", "field_hover"):
            image = theme._images[key]
            w, h = image.width(), image.height()
            middle = w // 2
            bottom = next(y for y in range(h - 1, 0, -1) if not image.transparency_get(middle, y))
            top = next(y for y in range(h) if not image.transparency_get(middle, y))
            self.assertEqual(image.get(middle, bottom), image.get(middle, top), f"{key}: its foot is its top edge")
        edge = theme._images["field"].get(theme._images["field"].width() // 2, 0)
        self.assertEqual("#%02x%02x%02x" % edge, c["border"], "the quiet edge")
        self.assertIn("Modern.Entry.field", str(style.layout("TEntry")))

    def test_drop_downs_have_no_dark_corners(self):
        """A drop-down's (and a spin box's) rounded corners show what's round it, as a text field's do: its arrow is a
        picture with nothing round it, so its background needn't be the field's colour."""
        from downstream.ui import cards

        theme = Theme(self.root, "dark", "modernized")
        theme.apply()
        style = ttk.Style(self.root)
        c = MODERNIZED_PALETTES["dark"]
        for widget in ("TCombobox", "TSpinbox", "TEntry"):
            self.assertEqual(style.lookup(widget, "background"), c["bg"], widget)
            self.assertEqual(style.lookup(widget, "background", ["active"]), c["bg"], "not lit at the corners either")
            self.assertEqual(style.lookup(cards.card_style(theme, widget), "background"), c["surface"], "on a card")
        self.assertIn("Modern.Combobox.downarrow", str(style.layout("TCombobox")))
        layout = str(style.layout("TSpinbox"))
        self.assertTrue("Spinbox.uparrow" in layout and "Spinbox.downarrow" in layout, "(ttk finds them by their names)")
        arrow = theme._images["arrow_normal"]
        self.assertEqual(arrow.transparency_get(0, 0), True, "nothing round the chevron")
        self.assertEqual(ttk.Combobox(self.root, width=26).winfo_reqwidth(), ttk.Combobox(
            self.root, width=26, style="Card.TCombobox").winfo_reqwidth())


class LitTests(TkCase):
    def test_a_button_goes_out_when_the_pointer_is_found_elsewhere(self):
        """A toolbar button lit under the pointer goes out once the pointer is anywhere else, though Tk didn't say it
        left (a menu or a dialog opened from it took the pointer)."""
        from downstream.ui import touches

        theme = Theme(self.root, "dark", "modernized")
        theme.apply()
        b = widgets.ToolButton(self.root, theme, "menu", "", lambda: None)
        other = tk.Frame(self.root, width=40, height=40)
        b.pack()
        other.pack()
        self.root.geometry("+-3000+-3000")  # (shown, for Tk to deliver the movements made up here; nowhere to be seen)
        self.root.deiconify()
        self.addCleanup(self.root.withdraw)
        self.pump(0.1)
        b._enter(None)
        self.assertTrue(b._hover)
        other.event_generate("<Motion>", x=1, y=1)  # (the next movement, somewhere else)
        self.assertFalse(b._hover, "out")
        b._enter(None)
        b.icon.event_generate("<Motion>", x=1, y=1)
        self.assertTrue(b._hover, "still over it: still lit")
        touches._focus_moved(type("E", (), {"widget": other})())  # (the focus came back, the pointer elsewhere)
        self.assertFalse(b._hover)
        self.assertFalse(touches._lit)
        b.destroy()
        other.destroy()


class SliderTests(TkCase):
    def setUp(self):
        self.root.deiconify()
        self.root.geometry("300x400+150+150")
        fx.clock_for(self.root).enabled = True

    def tearDown(self):
        for child in self.root.winfo_children():
            child.destroy()
        self.root.withdraw()

    def test_the_bar_slides_to_the_page_chosen(self):
        for look, pill in (("modernized", True), ("legacy", False)):
            with self.subTest(look):
                theme = Theme(self.root, "dark", look)
                theme.apply()
                chosen = []
                nav = widgets.SideNav(self.root, theme, [(k, "page", k.title()) for k in ("one", "two", "three", "four")],
                                      chosen.append, width=200)
                nav.pack(fill="y")
                nav.select("one")
                self.pump(0.3)
                bar, one, four = nav.slider.bar, nav.items["one"], nav.items["four"]
                self.assertEqual(nav.winfo_children(), [bar], "the list is drawn: one window, and the bar")
                self.assertTrue(bar.winfo_ismapped(), "beside the page chosen")
                self.assertEqual(int(bar.place_info()["height"]) < one.h, pill,
                                 "a short pill in Modernized, the row's height in the legacy look")
                nav.select("four")
                self.pump(0.06)
                y = int(bar.place_info()["y"])
                self.assertTrue(one.y < y < four.y, "on its way")
                self.pump(0.4)
                self.assertEqual(int(bar.place_info()["y"]) + int(bar.place_info()["height"]) // 2,
                                 four.y + four.h // 2, "and there")
                fx.clock_for(self.root).enabled = False
                nav.select("two")
                two = nav.items["two"]
                self.assertEqual(int(bar.place_info()["y"]) + int(bar.place_info()["height"]) // 2, two.y + two.h // 2,
                                 "with movement kept to a minimum: at once")
                self.assertEqual(nav.itemcget(two.label, "font"), str(theme.fonts["bold"]), "the chosen one's name bold")
                self.assertEqual(nav.itemcget(two.rect, "fill"), theme.c["select_side"])
                fx.clock_for(self.root).enabled = True
                nav.destroy()

    def test_a_quick_sweep_leaves_nothing_lit(self):
        theme = Theme(self.root, "dark", "modernized")
        theme.apply()
        keys = ("one", "two", "three", "four", "five")
        nav = widgets.SideNav(self.root, theme, [(k, "page", k.title()) for k in keys], lambda key: None, width=200)
        nav.pack(fill="y")
        nav.select("one")
        self.pump(0.3)
        for key in keys[1:]:  # (faster than a frame: each row's light hasn't begun when the pointer is on the next)
            nav._hover_to(nav.items[key])
        self.pump(0.6)
        lit = [key for key in keys[1:-1] if nav.itemcget(nav.items[key].rect, "fill") != theme.c["surface"]]
        self.assertEqual(lit, [], "only the row under the pointer is lit")
        self.assertEqual(nav.itemcget(nav.items["five"].rect, "fill"), theme.c["hover"])
        nav._hover_to(None)
        self.pump(0.6)
        self.assertEqual(nav.itemcget(nav.items["five"].rect, "fill"), theme.c["surface"])
        nav.destroy()


class WindowTests(_WindowTests):
    def open_settings(self, app, tab):
        from downstream.ui.dialogs import SettingsDialog

        real_show = widgets.Dialog.show
        with mock.patch.object(widgets.Dialog, "show", lambda d, focus=None, wait=None: real_show(d, focus, False)):
            return SettingsDialog(app, tab)

    def test_settings_closes_at_once_before_its_pages_are_filled(self):
        from downstream.ui import dialogs

        app = self.make(look="modernized")
        d = self.open_settings(app, "general")
        self.assertIsNotNone(d._pages_left, "the other pages aren't filled yet")
        with mock.patch.object(dialogs.SettingsDialog, "build_all", side_effect=AssertionError("filled them all")):
            d._close()  # (Esc)
        self.assertFalse(d.winfo_exists(), "closed, without filling the rest to see whether they were changed")

        asked = []

        def ask(dialog, *a, **k):
            asked.append(dialog)
            return 2  # Cancel: Settings stays open

        with mock.patch.object(dialogs.MessageDialog, "show", ask):
            for change in ("general", "connection"):  # on a page filled at first, and on one filled later
                d = self.open_settings(app, "general")
                if change == "general":
                    d.v["launch_at_startup"].set(not app.settings.launch_at_startup)
                else:
                    d._build_until("connection")
                    d.limit_var.set("3 MB/s")
                d._close()
                self.assertEqual(len(asked), 1, change)
                self.assertTrue(d.winfo_exists(), "a change still asks before it's lost")
                asked.clear()
                d.cancel()

    def test_settings_fills_its_pages_as_they_are_needed(self):
        from downstream.ui import dialogs

        app = self.make(look="modernized")
        d = self.open_settings(app, "downloads")
        self.assertEqual(d._built, {"general", "downloads"}, "the page asked for, and those before it, at once")
        self.assertFalse(d.nametowidget(d.notebook.tabs()[14]).winfo_children(), "About isn't filled yet")
        end = time.time() + 5
        while d._pages_left is not None and time.time() < end:
            self.pump(0.05)
        self.assertIsNone(d._pages_left, "the rest are filled a moment after, a page at a time")
        self.assertTrue(d.nametowidget(d.notebook.tabs()[14]).winfo_children())
        self.assertIsNotNone(d._at_first, "what the pages read, as nothing was changed meanwhile")
        self.assertFalse(d._changed())
        d.destroy()

        d = self.open_settings(app, "general")
        self.assertEqual(d._built, {"general"})
        d.nav.on_select("connection")
        self.assertIn("connection", d._built, "a page chosen is filled first")
        self.assertEqual(d.notebook.index("current"), 6)
        d.v["sound"].set(not app.settings.sound)  # (changed before the last pages are filled...)
        self.assertEqual(d.v["server_port"].get(), str(app.settings.server_port), "asking for a later page's fills it")
        self.assertIsNone(d._pages_left)
        self.assertIsNone(d._at_first, "...so whatever differs from the settings counts as changed")
        self.assertTrue(d._changed())
        with mock.patch.object(dialogs, "MessageDialog") as asked:
            asked.return_value.show.return_value = 2  # Cancel
            d._close()
        self.assertTrue(asked.called, "closing asks about the change")
        d.destroy()

        d = self.open_settings(app, "general")
        self.assertIsInstance(d.meanwhile, dict, "a later page's part: filled when asked for")
        d.destroy()
        d = self.open_settings(app, "general")
        d.search.var.set("proxy")
        self.pump(0.3)
        self.assertIn("connection", {i.page for i in d.search.results}, "search looks at every page")
        d.destroy()
        d = self.open_settings(app, "general")
        d.destroy()
        self.pump(0.5)  # (its pages left aren't filled once it's gone)

    def test_a_page_comes_up_into_place(self):
        for look in ("modernized", "legacy"):
            with self.subTest(look):
                app = self.make(look=look)
                d = self.open_settings(app, "general")
                self.pump(0.6)
                d.focus_force()
                self.pump(0.1)
                focus = d.focus_get()
                d.nav.on_select("downloads")
                sheet = d._ds_sheet
                win = sheet.win
                self.assertTrue(win.winfo_ismapped(), "a sheet in the page's colour lies over it")
                self.assertEqual(win.cget("bg"), app.theme.c["bg"])
                self.assertGreater(float(win.attributes("-alpha")), 0.5, "most of the way over it at first")
                self.assertGreater(int(d.notebook.place_info()["y"]), 0, "the page a little below its place")
                self.assertEqual((win.winfo_rootx(), win.winfo_rooty(), win.winfo_width(), win.winfo_height()),
                                 (d._stage.winfo_rootx(), d._stage.winfo_rooty(), d._stage.winfo_width(),
                                  d._stage.winfo_height()), "exactly over the page")
                self.pump(0.5)
                self.assertFalse(win.winfo_ismapped(), "then gone")
                self.assertEqual(int(d.notebook.place_info()["y"]), 0, "and the page in its place")
                self.assertEqual(d.focus_get(), focus, "the focus never moved")
                d.nav.on_select("automatic")
                self.pump(0.08)
                sheet._interrupted()
                self.assertFalse(win.winfo_ismapped(), "a click or a key finishes it at once")
                self.assertEqual(int(d.notebook.place_info()["y"]), 0)
                app.clock.enabled = False
                d.nav.on_select("appearance")
                self.assertFalse(win.winfo_ismapped(), "nothing moves while movement is kept to a minimum")
                app.clock.enabled = True
                d.destroy()

    def test_the_list_comes_out_of_the_background(self):
        app = self.make(look="modernized", layout="sections")
        app.root.deiconify()
        self.pump(0.4)
        app.set_filter("queued")
        win = app.root._ds_sheet.win
        self.assertTrue(win.winfo_ismapped())
        self.assertEqual(win.cget("bg"), app.theme.c["bg"])
        self.pump(0.5)
        self.assertFalse(win.winfo_ismapped())
        bar = app._side._ds_slider.bar
        self.assertEqual(int(bar.place_info()["y"]) + int(bar.place_info()["height"]) // 2,
                         app.side_items["queued"].winfo_y() + app.side_items["queued"].winfo_height() // 2,
                         "the sidebar's bar beside the view chosen")
        app.set_filter("queued")
        self.assertFalse(win.winfo_ismapped(), "the same view again: nothing to show")

    def test_the_sidebar_slides_in_as_it_opens(self):
        app = self.make(look="modernized")
        app.root.deiconify()
        self.pump(0.4)
        app.fold_sidebar(True)
        self.pump(0.4)
        app.fold_sidebar(False)
        inner = app._side._ds_inner
        self.pump(0.05)
        self.assertLess(int(inner.place_info()["x"]), 0, "its rows come in from the edge")
        self.pump(0.5)
        self.assertEqual(int(inner.place_info()["x"]), 0)
        self.assertEqual(app._side.shown if hasattr(app._side, "shown") else app.side_items["all"].shown, 1.0)

    def test_the_search_box_lights_as_it_is_typed_in(self):
        for look in ("modernized", "legacy"):
            with self.subTest(look):
                app = self.make(look=look)
                app.root.deiconify()
                self.pump(0.3)
                c, box, icon, hint = app.theme.c, app._search_box, app._search_icon, app.search_hint
                self.assertEqual((box.cget("highlightbackground"), hint.winfo_manager()), (c["border"], "place"))
                width = box.winfo_width()
                with mock.patch.object(app.root, "focus_get", return_value=app.search_entry):
                    app.search_entry.event_generate("<FocusIn>")
                    self.pump(0.04)
                    self.assertNotIn(box.cget("highlightbackground"), (c["border"], c["accent"]), "its edge on its way")
                    self.assertEqual(hint.winfo_manager(), "place", "the hint going, not gone")
                    self.pump(0.4)
                    self.assertEqual((box.cget("highlightbackground"), icon.cget("fg")), (c["accent"], c["accent"]))
                    self.assertEqual(hint.winfo_manager(), "", "out of the way")
                    self.assertEqual(app.search_keys.cget("fg"), app.search_keys.cget("bg"), "the shortcut faded")
                    self.assertEqual(box.winfo_width(), width, "the box keeps its width")
                app.search_entry.event_generate("<FocusOut>")
                self.pump(0.04)
                self.assertGreater(int(hint.place_info()["x"]), 0, "coming back from a little to the right")
                self.pump(0.5)
                self.assertEqual((int(hint.place_info()["x"]), hint.cget("fg")), (0, c["muted"]))
                self.assertEqual((box.cget("highlightbackground"), icon.cget("fg")), (c["border"], c["muted"]))
                self.assertEqual(app.search_keys.cget("fg"), c["muted"], "the shortcut back")
                app.clock.enabled = False
                app.search_var.set("zip")
                self.pump(0.1)
                self.assertEqual(hint.winfo_manager(), "", "typed: no hint, at once")
                self.assertEqual((app._search_end, box.winfo_width()), (app.search_clear, width),
                                 "the clear button in the shortcut's room")
                app.search_var.set("")
                app.clock.enabled = True

    def test_notifications_come_in_from_the_edge(self):
        app = self.make(look="modernized", toast_corner="br")
        app.toasts.still = False
        app.toasts.show("Download complete", "a.zip", duration=5000)
        win = app.toasts.toasts[-1]
        self.pump(0.02)
        x, y, _ = win._at
        self.assertGreater(win.winfo_rooty(), y, "a little below its place at first")
        self.pump(0.4)
        self.assertEqual(win.winfo_rooty(), y, "then in it")
        app.toasts.close_all()

    def test_notifications_go_quietly_and_make_room(self):
        for look in ("modernized", "legacy"):
            app = self.make(look=look, toast_corner="br")
            toasts = app.toasts
            toasts.still = False
            done = []
            toasts.show("Download complete", "a.zip", duration=60000)
            toasts.show("Download complete", "b.zip", duration=60000, actions=[("Open", lambda: done.append(1))])
            older, newer = toasts.toasts
            self.pump(0.4)
            place = older.winfo_rooty()
            self.assertGreater(newer.winfo_rooty(), place, look)  # (the newest nearest the corner)
            toasts._close(newer)
            self.assertEqual(toasts.toasts, [older], "it's gone from the list at once")
            self.pump(0.05)
            self.assertTrue(newer.winfo_exists(), "but fades away")
            self.assertLess(float(newer.attributes("-alpha")), 0.97, look)
            self.assertGreater(older.winfo_rooty(), place, "while the other makes for the room it leaves")
            self.pump(0.5)
            self.assertFalse(newer.winfo_exists(), look)
            self.assertEqual(older.winfo_rooty(), older._at[1], "and is there")

            # an action is done once, however quickly it's clicked again as the notification goes
            toasts.show("Download complete", "c.zip", duration=60000, actions=[("Open", lambda: done.append(1))])
            win = toasts.toasts[-1]
            self.pump(0.3)
            act = next(w for w in self.all_widgets(win) if isinstance(w, (ttk.Button, tk.Label)) and w.cget("text") == "Open")
            for _ in range(2):
                if isinstance(act, ttk.Button):
                    act.invoke()
                else:
                    act.event_generate("<Button-1>")
            self.assertEqual(done, [1], look)

            # and with movement kept to a minimum, at once
            toasts.still = True
            toasts._close(older)
            self.assertFalse(older.winfo_exists(), look)
            toasts.close_all()


for _name in [n for n in dir(_WindowTests) if n.startswith("test_")]:
    if _name not in WindowTests.__dict__:  # (test_looks runs its own)
        setattr(WindowTests, _name, None)
del _WindowTests


if __name__ == "__main__":
    unittest.main()
