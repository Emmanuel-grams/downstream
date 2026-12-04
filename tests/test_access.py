"""Accessibility: the colours measured, everything bigger, less movement, notifications that stay and are read."""

import dataclasses
import time
import unittest
from tkinter import ttk
from unittest import mock

from downstream import speech, winapi
from downstream.config import Settings
from downstream.ui import access
from downstream.ui.access import Access, colors
from downstream.ui.theme import MODERN_PALETTES, MODERNIZED_PALETTES, PALETTES, Theme

from .test_looks import TkCase
from .test_looks import WindowTests as _WindowTests


def luminance(color):
    parts = [int(color[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    r, g, b = (p / 12.92 if p <= 0.03928 else ((p + 0.055) / 1.055) ** 2.4 for p in parts)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(a, b):
    high, low = sorted((luminance(a), luminance(b)), reverse=True)
    return (high + 0.05) / (low + 0.05)


def seen_as(color, kind):
    """About how a colour looks without one of the three kinds of cone (Viénot and others, 1999)."""
    r, g, b = ((p / 12.92 if p <= 0.04045 else ((p + 0.055) / 1.055) ** 2.4)
               for p in (int(color[i:i + 2], 16) / 255 for i in (1, 3, 5)))
    if kind == "protan":
        y = 0.11238 * r + 0.88762 * g
        return y, y, 0.00401 * r - 0.00401 * g + b
    y = 0.29275 * r + 0.70725 * g
    return y, y, -0.02234 * r + 0.02234 * g + b


class ColourTests(unittest.TestCase):
    ALL = [(look, name, palettes[name]) for look, palettes in (("modern", MODERN_PALETTES), ("legacy", PALETTES))
           for name in ("dark", "light")] + [  # (Modernized's dark shades are all its "dark")
        ("modernized", "light" if shade == "light" else "dark", palette) for shade, palette in MODERNIZED_PALETTES.items()]

    def test_nothing_changes_unless_asked(self):
        for look, name, palette in self.ALL:
            self.assertEqual(colors(palette, name, look, Access()), palette)
            self.assertEqual(colors(palette, name, look, Access(zoom=1.5, underline=True)), palette)

    def test_higher_contrast(self):
        for safe in (False, True):
            for look, name, palette in self.ALL:
                c = colors(palette, name, look, Access(contrast=True, safe_colors=safe))
                self.assertEqual(set(palette) - set(c), set())
                with self.subTest(look=look, theme=name, safe=safe):
                    for text in ("text", "muted", "link", "success", "warning", "danger"):
                        for on in ("bg", "surface", "surface2", "field"):
                            self.assertGreaterEqual(contrast(c[text], c[on]), 7, f"{text} on {on}")
                    for on in ("select", "select_side", "hover"):
                        self.assertGreaterEqual(contrast(c["text"], c[on]), 7, on)
                    self.assertGreaterEqual(contrast(c["faint"], c["bg"]), 4.5, "what's disabled can be read too")
                    for edge in ("border", "outline"):
                        for on in ("bg", "surface", "field"):
                            self.assertGreaterEqual(contrast(c[edge], c[on]), 4.5, f"{edge} on {on}")
                    for fill in ("accent", "accent_hover"):
                        self.assertGreaterEqual(contrast(c["accent_text"], c[fill]), 4.5, f"words on {fill}")
                    self.assertGreaterEqual(contrast("#ffffff", c["danger_fill"]), 4.5, "white words on danger_fill")
                    self.assertGreaterEqual(contrast(c["accent"], c["bg"]), 3, "buttons stand out")
                    for state in ("success", "danger"):
                        self.assertGreaterEqual(contrast(c["mark"], c[state]), 4.5, f"the mark on {state}")
                    for stop in ("grad_a", "grad_b", "grad_c") if look == "modern" else ():
                        self.assertGreaterEqual(contrast("#ffffff", c[stop]), 4.5, stop)
                        self.assertGreaterEqual(contrast(c["bg"], c[stop]), 3, stop)
                    for bar in ("bar_done", "bar_active"):
                        self.assertGreaterEqual(contrast(c[bar], c["bar_bg"]), 3, bar)

    def test_colours_told_apart(self):
        """With either kind of red-green colour blindness, what went well looks nothing like what didn't."""
        for look, name, palette in self.ALL:
            for high in (False, True):
                c = colors(palette, name, look, Access(safe_colors=True, contrast=high))
                for kind in ("protan", "deutan"):
                    with self.subTest(look=look, theme=name, high=high, kind=kind):
                        well, badly = seen_as(c["success"], kind), seen_as(c["danger"], kind)
                        blue = (well[2] - well[0]) - (badly[2] - badly[0])
                        self.assertGreater(blue, 0.15, "one bluer than the other")
                for text in ("success", "warning", "danger"):
                    for on in ("bg", "surface"):
                        self.assertGreaterEqual(contrast(c[text], c[on]), 4.5, f"{look} {name} {text} on {on}")
                self.assertGreaterEqual(contrast("#ffffff", c["danger_fill"]), 4.5)

    def test_focus(self):
        c = colors(MODERN_PALETTES["dark"], "dark", "modern", Access(focus=True))
        self.assertEqual(c["focus"], c["text"])


class SettingsTests(unittest.TestCase):
    def test_what_windows_says(self):
        self.assertIsInstance(winapi.high_contrast(), bool)
        self.assertIsInstance(winapi.animations_on(), bool)
        s = Settings()
        for on in (True, False):
            with mock.patch.object(winapi, "high_contrast", lambda: on), \
                    mock.patch.object(winapi, "animations_on", lambda: on):
                self.assertEqual(access.from_settings(s, 1.0).contrast, on)
                self.assertEqual(access.moving(s), on)
                for setting, high in (("high", True), ("normal", False)):
                    self.assertEqual(access.from_settings(dataclasses.replace(s, contrast=setting), 1.0).contrast, high)
                self.assertFalse(access.moving(dataclasses.replace(s, reduce_motion="on")))
                self.assertTrue(access.moving(dataclasses.replace(s, reduce_motion="off")))
                self.assertFalse(access.moving(dataclasses.replace(s, reduce_motion="off", animations=False)))

    def test_sizes_that_fit(self):
        for area, dpi, fit in (((0, 0, 1366, 728), 1.0, [100]), ((0, 0, 1920, 1040), 1.0, [100, 110, 125, 150]),
                               ((0, 0, 2560, 1400), 1.0, [100, 110, 125, 150]),
                               ((0, 0, 2560, 1400), 1.75, [100, 110]), ((0, 0, 1920, 1032), 1.25, [100, 110]), ((0, 0, 3840, 2100), 2.0, [100, 110, 125, 150]),
                               ((0, 0, 800, 500), 1.0, [100]), (None, 1.0, [100, 110, 125, 150])):
            with mock.patch.object(winapi, "work_area", lambda: area):
                self.assertEqual(access.sizes_that_fit(dpi), fit, area)
                wanted = access.from_settings(Settings(text_size=150), dpi).zoom
                self.assertEqual(wanted, fit[-1] / 100, "as big as there's room for")
                self.assertEqual(access.from_settings(Settings(text_size=100), dpi).zoom, 1.0)

    def test_saved_settings(self):
        s = Settings(text_size=900, contrast="loud", reduce_motion="", notify_seconds=-7)
        s.validate()
        self.assertEqual((s.text_size, s.contrast, s.reduce_motion, s.notify_seconds), (150, "system", "system", 0))
        s = Settings(text_size=3, contrast="high", reduce_motion="on", notify_seconds=-1)
        s.validate()
        self.assertEqual((s.text_size, s.contrast, s.reduce_motion, s.notify_seconds), (100, "high", "on", -1))


class ThemeTests(TkCase):
    def test_bigger_and_back(self):
        theme = Theme(self.root, "dark", "modernized")
        theme.apply()
        style = ttk.Style(self.root)
        for look in ("modernized", "legacy"):
            theme.switch(look=look)
            before = {name: abs(f.cget("size")) for name, f in theme.fonts.items()}
            line, sizes = theme.fonts["base"].metrics("linespace"), (theme.px(100), theme.scale)
            toast = theme.toast_fonts["base"].metrics("linespace")
            layouts = {name: str(style.layout(name)) for name in ("TButton", "TEntry", "TCombobox", "Treeview.Heading")}
            row = style.lookup("Treeview", "rowheight")
            button = ttk.Button(self.root, text="Save")
            small = button.winfo_reqheight(), button.winfo_reqwidth()
            theme.switch(access=Access(zoom=1.5))
            self.pump()
            self.assertEqual((theme.px(100), theme.scale), (round(sizes[0] * 1.5), sizes[1] * 1.5))
            self.assertAlmostEqual(theme.fonts["base"].metrics("linespace") / line, 1.5, delta=0.2)
            self.assertAlmostEqual(theme.toast_fonts["base"].metrics("linespace") / toast, 1.5, delta=0.2)
            self.assertAlmostEqual(int(style.lookup("Treeview", "rowheight")) / int(row), 1.5, delta=0.1)
            self.assertGreater(button.winfo_reqheight(), small[0] * 1.2)
            self.assertGreater(button.winfo_reqwidth(), small[1] * 1.2)
            theme.switch(access=Access())
            self.pump()
            self.assertEqual({name: abs(f.cget("size")) for name, f in theme.fonts.items()}, before)
            self.assertEqual((button.winfo_reqheight(), button.winfo_reqwidth()), small)
            self.assertEqual({name: str(style.layout(name)) for name in layouts}, layouts)
            button.destroy()

    def test_links_and_focus(self):
        theme = Theme(self.root, "dark", "modernized")
        theme.apply()
        style = ttk.Style(self.root)
        thin = theme.focus_line
        for look in ("modernized", "legacy"):
            theme.switch(look=look, access=Access())
            self.assertFalse(theme.link_font.cget("underline"))
            self.assertNotIn("focus", str(style.layout("TCheckbutton")))
            theme.switch(access=Access(underline=True, focus=True))
            self.assertTrue(theme.link_font.cget("underline"))
            self.assertIn("Checkbutton.focus", str(style.layout("TCheckbutton")))
            self.assertIn("Radiobutton.focus", str(style.layout("TRadiobutton")))
            self.assertEqual(theme.focus_line, 2 * thin)
            self.assertEqual(str(style.lookup("TCheckbutton", "focuscolor")), theme.c["text"])
        self.assertEqual(str(style.lookup("TButton", "bordercolor", ["focus"])), theme.c["text"])
        self.assertEqual(str(style.lookup("TButton", "relief")), "raised", "the legacy look's buttons show an edge")
        theme.switch(access=Access())
        self.assertEqual(str(style.lookup("TButton", "relief")), "flat", "as they never have otherwise")
        self.assertNotEqual(str(style.lookup("TButton", "lightcolor", ["focus"])), theme.c["text"])


class SpeechTests(unittest.TestCase):
    def test_what_is_said(self):
        self.assertEqual(speech.spoken("Download complete", "movie.mkv"), "Download complete. movie.mkv")
        self.assertEqual(speech.spoken("Download failed", "a.zip\nThe site is busy (503)."),
                         "Download failed. a.zip. The site is busy (503)")
        self.assertEqual(speech.spoken("Queue", "“Night” stopped · later…"), "Queue. Night stopped later")
        self.assertEqual(speech.spoken("Title", ""), "Title")
        self.assertLessEqual(len(speech.spoken("x" * 900, "y" * 900)), speech.LONGEST)

    @unittest.skipUnless(winapi.IS_WINDOWS, "Windows' voice")
    def test_saying_it(self):
        """(At no volume: nothing's heard.)"""
        voice = speech.Speaker(volume=0)
        voice.say("Download complete. <notes> & more.zip")
        for i in range(10):
            voice.say(f"Number {i}")
        self.assertLessEqual(voice._queue.qsize(), 5, "what's piled up isn't all read")
        thread = voice._thread
        time.sleep(0.5)
        voice.stop()
        thread.join(6)
        self.assertFalse(thread.is_alive(), "it stops when told")
        voice.say("")  # nothing to say
        self.assertIsNone(voice._thread)
        if voice.error:
            self.skipTest(f"no voice or sound device here: {voice.error}")


class InTheWindowTests(_WindowTests):
    """(With WindowTests' ways of opening a window; its own tests aren't run again here.)"""

    def open_page(self, app):
        return self.open_settings(app, "accessibility")

    def test_choosing_and_saving(self):
        room = mock.patch.object(winapi, "work_area", lambda: (0, 0, 2560, 1400))
        room.start()
        self.addCleanup(room.stop)
        for look in ("modernized", "legacy"):
            with self.subTest(look):
                app = self.make(look=look, contrast="normal", reduce_motion="off")
                scale, bg = app.theme.scale, app.theme.c["bg"]
                task = self.add_tasks(1)[0]
                app.tree.selection_set(task.id)
                app.tree.column("size", width=100)
                d = self.open_page(app)
                page = d.nametowidget(d.notebook.select())
                boxes = [w for w in self.all_widgets(page) if w.winfo_class() in ("TCombobox", "TCheckbutton", "TButton",
                                                                                "Canvas")]
                self.assertTrue(all(w.winfo_ismapped() for w in boxes))
                d.size_var.set("125%")
                d.contrast_var.set("Higher")
                d.hold_var.set("Until I close them")
                d.motion_var.set("Yes")
                for name in ("safe_colors", "underline_links", "strong_focus", "speak"):
                    d.v[name].set(True)
                with mock.patch.object(app, "say") as say:
                    d._save()
                    self.pump(0.2)
                    s = app.settings
                    self.assertEqual((s.text_size, s.contrast, s.notify_seconds, s.reduce_motion), (125, "high", -1, "on"))
                    self.assertTrue(s.safe_colors and s.underline_links and s.strong_focus and s.speak)
                    self.assertEqual(app.theme.access, Access(1.25, True, True, True, True), "at once")
                    self.assertAlmostEqual(app.theme.scale, scale * 1.25)
                    self.assertNotEqual(app.theme.c["bg"], bg)
                    self.assertEqual(app.tree.selection(), (task.id,), "the list is as it was")
                    self.assertEqual(app.tree.column("size", "width"), 125, "its columns bigger too")
                    self.assertEqual(app.root.minsize()[0], app.theme.px(860))
                    self.assertFalse(app.clock.enabled)
                    app.toasts.speak = app.say
                    app.toasts.show("Download complete", "a.zip", duration=60)
                    say.assert_called_once_with("Download complete", "a.zip")
                    self.pump(0.4)
                    self.assertEqual(len(app.toasts.toasts), 1, "it stays")
                    self.assertGreater(float(app.toasts.toasts[0].attributes("-alpha")), 0.9, "and appeared at once")
                    self.assertEqual(app.toasts.toasts[0].winfo_children()[0].cget("bg"), app.theme.c["surface"], "in its colours")
                    app.root.event_generate("<Escape>")
                    self.pump(0.05)
                    if app.toasts.toasts:  # (a window that's never been shown gets no keys)
                        app.toasts.close_all()
                # the windows at this size
                from downstream.ui import dialogs
                d = self.open_page(app)
                self.assertEqual((d.size_var.get(), d.contrast_var.get(), d.motion_var.get(), d.hold_var.get()),
                                 ("125%", "Higher", "Yes", "Until I close them"))
                d.build_all()  # (the pages after the one opened are filled a moment later: all of them, to measure)
                d.update_idletasks()
                for i, tab in enumerate(d.notebook.tabs()):
                    p = d.nametowidget(tab)
                    self.assertLessEqual(p.winfo_reqheight(), d.notebook.winfo_height(), d.notebook.tab(tab, "text"))
                    self.assertLessEqual(p.winfo_reqwidth(), d.notebook.winfo_width(), d.notebook.tab(tab, "text"))
                motion = [w for w in self.all_widgets(d) if isinstance(w, ttk.Checkbutton)
                          and w.cget("text") == "Moving gradients and effects"]
                self.assertTrue(motion[0].instate(["disabled"]), "less movement settles that too")
                d.motion_var.set("No")
                self.assertTrue(motion[0].instate(["disabled"]), "the retired modern look's own: never in these two")
                # and everything as it was
                d.size_var.set("100%")
                d.contrast_var.set("Standard")
                d.hold_var.set("As usual")
                for name in ("safe_colors", "underline_links", "strong_focus", "speak"):
                    d.v[name].set(False)
                d._save()
                self.pump(0.2)
                self.assertEqual(app.theme.access, Access())
                self.assertEqual((app.theme.c["bg"], app.theme.scale), (bg, scale))
                self.assertEqual(app.tree.column("size", "width"), 100)
                self.assertTrue(app.clock.enabled)
                self.assertIsNone(app.toasts.speak)
                app.toasts.show("Download complete", "a.zip", duration=80)
                self.pump(0.5)
                self.assertEqual(app.toasts.toasts, [], "it goes by itself again")
                del dialogs
                app.quit()
                self.app = None

    def test_every_window_fits_at_every_size(self):
        from downstream.ui import dialogs, stats, widgets

        real_show = widgets.Dialog.show
        for look in ("modernized", "legacy"):
            app = self.make(look=look)
            task = self.add_tasks(1)[0]
            for zoom in (1.1, 1.25, 1.5):
                app._rebuild(lambda: app.theme.switch(access=Access(zoom=zoom)))
                with mock.patch.object(widgets.Dialog, "show",
                                       lambda d, focus=None, wait=None: real_show(d, focus, False)):
                    for name, make in (("add", lambda: dialogs.AddDialog(app, url="http://127.0.0.1:9/a.zip")),
                                       ("properties", lambda: dialogs.PropertiesDialog(app, task)),
                                       ("batch", lambda: dialogs.BatchDialog(app, text="http://127.0.0.1:9/a.zip")),
                                       ("statistics", lambda: stats.StatsDialog(app)),
                                       ("settings", lambda: dialogs.SettingsDialog(app, "accessibility"))):
                        with self.subTest(look=look, zoom=zoom, window=name):
                            d = make()
                            if name == "add":
                                d._toggle_adv()
                            self.pump(0.1)
                            self.assertLessEqual(d.winfo_reqheight(), access.TALLEST * app.theme.scale + 1)
                            if name == "settings":
                                d.build_all()
                                d.update_idletasks()
                                for tab in d.notebook.tabs():
                                    p = d.nametowidget(tab)
                                    title = d.notebook.tab(tab, "text")
                                    self.assertLessEqual(p.winfo_reqheight(), d.notebook.winfo_height(), title)
                                    self.assertLessEqual(p.winfo_reqwidth(), d.notebook.winfo_width(), title)
                            d.destroy()
            app.quit()
            self.app = None

    def test_from_the_start(self):
        with mock.patch.object(winapi, "work_area", lambda: (0, 0, 2560, 1400)):
            app = self.make(text_size=150, contrast="high", notify_seconds=20, reduce_motion="on")
            self.assertEqual(app.theme.access, Access(zoom=1.5, contrast=True))
            self.assertEqual(app.toasts.seconds, 20)
            self.assertFalse(app.clock.enabled)
            self.assertEqual(app.theme.c["bg"], "#000000")
            self.assertEqual(app.root.minsize(), (app.theme.px(860), app.theme.px(520)))
            app.set_look("legacy")  # (with the colours and size kept)
            self.pump(0.1)
            self.assertEqual((app.theme.access.zoom, app.theme.c["bg"]), (1.5, "#000000"))
            app.set_look("modernized")
            app.set_theme("light")
            self.pump(0.1)
            self.assertEqual(app.theme.c["bg"], "#ffffff")

    def test_narrow_windows_keep_the_status(self):
        for look in ("modernized", "legacy"):
            app = self.make(look=look)
            self.add_tasks(2)
            px, every = app.theme.px, ["size", "progress", "speed", "eta", "status", "added"]
            for width, hidden in ((1100, []), (700, ["added"]), (600, ["added", "eta"]), (480, ["added", "eta", "size"]),
                                  (20, ["added", "eta", "size"]), (1100, [])):
                app._fit_columns(px(width))
                self.assertEqual([str(c) for c in app.tree.cget("displaycolumns")],
                                 [c for c in every if c not in hidden], f"{look} {width}")
            app.quit()
            self.app = None

    def test_hearing_it(self):
        app = self.make()
        d = self.open_page(app)
        with mock.patch.object(app.speaker, "say") as say:
            hear = next(w for w in self.all_widgets(d) if _label(w) == "Hear it" and w.winfo_class() in ("TButton", "Canvas"))
            (getattr(hear, "command", None) if callable(getattr(hear, "command", None)) else hear.invoke)()
            self.assertIn("This is how notifications sound", say.call_args[0][0])
        d.destroy()


def _label(w):
    try:
        return str(w.cget("text"))
    except Exception:
        return ""


# (the tests above only: not WindowTests' own again)
for _name in [n for n in dir(_WindowTests) if n.startswith("test_")]:
    if _name not in InTheWindowTests.__dict__:
        setattr(InTheWindowTests, _name, None)
del _WindowTests

if __name__ == "__main__":
    unittest.main()
