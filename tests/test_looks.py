"""Modernized and the legacy look: drawing helpers, the animation clock, the style sheet, and the main window switching
between looks. The tests that still build the retired modern look ("modern") are of its own effects (its gradient toolbar,
lit edges, ripples, drawn menus and cards), kept working with its code."""

import collections
import gc
import json
import os
import socket
import tempfile
import time
import tkinter as tk
import unittest
from pathlib import Path
from tkinter import ttk
from unittest import mock

from downstream import config
from downstream.config import Settings
from downstream.ui import fx
from downstream.ui.theme import MODERN_PALETTES, MODERNIZED_PALETTES, PALETTES, Theme


class Ev:
    """Just the fields a handler reads from a Tk event."""

    def __init__(self, **fields):
        self.__dict__.update(fields)


def _text(widget):
    try:
        return widget.cget("text")
    except tk.TclError:
        return ""


class ColourTests(unittest.TestCase):
    def test_mixing(self):
        self.assertEqual(fx.mix("#000000", "#ffffff", 0.0), "#000000")
        self.assertEqual(fx.mix("#000000", "#ffffff", 1.0), "#ffffff")
        self.assertEqual(fx.mix("#000000", "#ff0080", 0.5), "#800040")

    def test_gradients(self):
        g = fx.Gradient(["#ff0000", "#0000ff"])
        self.assertEqual(g.at(0), "#ff0000")
        self.assertEqual(g.at(1), "#0000ff")
        self.assertEqual(g.at(-3), "#ff0000", "clamped")
        cyclic = fx.Gradient(["#ff0000", "#00ff00", "#0000ff"], cyclic=True)
        self.assertEqual(cyclic.at(0), cyclic.at(1), "a cyclic gradient joins up, so it can repeat")
        self.assertEqual(cyclic.at(0.25), cyclic.at(1.25))

    def test_easing_ends(self):
        for ease in (fx.ease_out, fx.ease_in_out, fx.ease_out_back, fx.ease_out_bounce, fx.linear):
            self.assertAlmostEqual(ease(0.0), 0.0, places=6)
            self.assertAlmostEqual(ease(1.0), 1.0, places=6)


class TkCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            cls.root = tk.Tk()
        except tk.TclError as e:  # no desktop to draw on
            raise unittest.SkipTest(str(e))
        cls.root.withdraw()

    @classmethod
    def tearDownClass(cls):
        gc.collect()
        cls.root.update()  # ttk's theme-changed notice runs when idle: let it, while the window exists
        cls.root.destroy()

    def pump(self, seconds=0.0):
        end = time.time() + seconds
        while True:
            self.root.update()
            if time.time() >= end:
                return
            time.sleep(0.005)


class PictureTests(TkCase):
    def test_png_round_trip(self):
        rows = [bytes((255, 0, 0, 255, 0, 0, 255, 255, 0, 255, 0, 0)) for _ in range(2)]
        img = fx.photo(self.root, 3, 2, rows)
        self.assertEqual((img.width(), img.height()), (3, 2))
        self.assertEqual(img.get(0, 0), (255, 0, 0))
        self.assertEqual(img.get(1, 1), (0, 0, 255))
        self.assertTrue(img.transparency_get(2, 0), "alpha 0 is see-through")
        # Redrawn in place, at another size
        fx.photo(self.root, 5, 4, fx.solid_rows(5, 4, (0, 255, 0)), img)
        self.assertEqual((img.width(), img.height()), (5, 4))
        self.assertEqual(img.get(4, 3), (0, 255, 0))

    def test_rounded_corners_are_soft(self):
        rows = fx.rounded_rows(40, 20, 8, "#336699")
        self.assertEqual(rows[0][3], 0, "the very corner is outside")
        self.assertEqual(rows[10][4 * 20 + 3], 255, "the middle is solid")
        edge = [rows[1][4 * x + 3] for x in range(8)]
        self.assertTrue(any(0 < a < 255 for a in edge), "the curve is anti-aliased")
        bordered = fx.rounded_rows(40, 20, 8, "#000000", border="#ffffff")
        self.assertEqual(bytes(bordered[10][0:3]), b"\xff\xff\xff", "the border runs down the side")
        self.assertEqual(bytes(bordered[10][4 * 20:4 * 20 + 3]), b"\x00\x00\x00")

    def test_aurora_repeats_seamlessly(self):
        theme = Theme(self.root, "dark", "modern")
        period = 400
        img = fx.aurora(self.root, 800, 40, period, theme.c["bg"], theme.flow, 0.5)
        self.assertEqual((img.width(), img.height()), (800, 40))
        for x in (0, 37, 120, 399):
            self.assertEqual(img.get(x, 30), img.get(x + period, 30), x)
        self.assertNotEqual(img.get(0, 39), img.get(0, 0), "brighter at the bottom")


class ClockTests(TkCase):
    def test_it_stops_when_its_window_goes(self):
        root = tk.Tk()
        root.withdraw()
        clock = fx.Clock(root)
        clock.tween("a", 400, lambda t: None)
        due = clock._after
        self.assertIsNotNone(due)
        interp = root.tk
        root.destroy()
        self.assertIsNone(clock._after)
        self.assertNotIn(due, interp.call("after", "info"))  # (it would have run on a window that's gone)

    def test_tween_runs_to_its_end(self):
        clock = fx.Clock(self.root)
        seen, done = [], []
        clock.tween("a", 60, seen.append, done=lambda: done.append(True), ease=fx.linear)
        self.assertTrue(clock.running("a"))
        self.pump(0.25)
        self.assertEqual(seen[-1], 1.0)
        self.assertEqual(done, [True])
        self.assertEqual(seen, sorted(seen))
        self.assertFalse(clock.running("a"))

    def test_a_new_tween_replaces_the_old(self):
        clock = fx.Clock(self.root)
        first, second = [], []
        clock.tween("k", 200, first.append, done=lambda: first.append("done"))
        clock.tween("k", 30, second.append)
        self.pump(0.3)
        self.assertNotIn("done", first)
        self.assertEqual(second[-1], 1.0)

    def test_loops_and_turning_animation_off(self):
        clock = fx.Clock(self.root)
        frames = []
        self.assertTrue(clock.loop("spin", frames.append, fps=60))
        self.pump(0.2)
        self.assertEqual(frames, [], "nobody can see it: the window is hidden")
        with mock.patch.object(clock, "_loop_frame", lambda: 1 / 60):
            self.pump(0.5)
        self.assertGreater(len(frames), 8)
        clock.stop("spin")
        n = len(frames)
        self.pump(0.1)
        self.assertEqual(len(frames), n)
        clock.enabled = False
        seen = []
        clock.tween("t", 5000, seen.append, done=lambda: seen.append("done"))
        self.assertEqual(seen, [1.0, "done"], "with animation off a tween jumps to its end")
        self.assertFalse(clock.loop("spin", frames.append))

    def test_there_is_only_ever_one_timer(self):
        clock = fx.Clock(self.root)
        ticks = []
        real = clock._tick
        clock._tick = lambda: (ticks.append(time.perf_counter()), real())
        clock.loop("on and on", lambda now: None, fps=60)
        with mock.patch.object(clock, "_loop_frame", lambda: 1 / 30):
            def again(n):  # one movement starts as another ends
                if n:
                    clock.tween(("m", n), 15, lambda t: None, done=lambda: again(n - 1))

            again(20)
            self.pump(1.2)
            ticks.clear()
            self.pump(1.0)
            self.assertLess(len(ticks), 40, "the frames of one timer at 30 a second")
            waiting = [a for a in self.root.tk.splitlist(self.root.tk.call("after", "info"))]
            clock.stop("on and on")
            self.pump(0.2)
        self.assertLessEqual(len(waiting), 3)
        self.assertIsNone(clock._after)

    def test_frames_come_evenly_and_at_the_screens_pace(self):
        clock = fx.Clock(self.root)
        for rate, frame in ((60, 60), (30, 60), (75, 75), (144, 120), (520, 120)):
            with mock.patch("downstream.winapi.refresh_rate", return_value=rate):
                clock._rate = 0
                self.assertEqual(round(1 / clock.frame), frame)
        seen = []
        clock.tween("t", 400, lambda t: seen.append(time.perf_counter()))
        self.pump(0.6)
        self.assertGreater(len(seen), 25)
        self.assertLess(len(seen), 60)

    def test_loops_give_way(self):
        clock = fx.Clock(self.root)
        self.assertIsNone(clock._loop_frame(), "hidden")
        self.root.attributes("-alpha", 0.0)
        self.root.deiconify()
        self.pump(0.2)
        try:
            clock._moved = time.perf_counter()
            with mock.patch.object(clock, "widget", mock.Mock(wraps=self.root)) as w:
                w.tk = mock.Mock()
                for focus, moved, rate in ((".x", 0, clock.LOOPING), (".x", 60, clock.CALM), ("", 0, clock.AWAY)):
                    w.tk.call.return_value = focus
                    clock._moved = time.perf_counter() - moved
                    self.assertEqual(round(1 / clock._loop_frame()), rate)
                w.tk.call.return_value = ".x"
                clock._moved, clock._cost = time.perf_counter(), 0.011
                self.assertAlmostEqual(clock._loop_frame(), 0.05, msg="slow to draw: they go slower")
                clock._cost = 5.0
                self.assertEqual(round(1 / clock._loop_frame()), clock.SLOWEST, "but not to a crawl")
            clock._loops["splash"] = [None, 1 / 120, 0.0, True]
            self.assertEqual(clock._loop_frame(), clock.frame, "but not the thing to look at")
        finally:
            self.root.withdraw()
            self.root.attributes("-alpha", 1.0)

    def test_a_busy_moment_doesnt_make_a_movement_jump(self):
        clock = fx.Clock(self.root)
        seen = []
        clock.tween("ripple", 300, seen.append, ease=fx.linear)
        self.pump(0.08)
        before = seen[-1]
        time.sleep(0.25)  # (a window being built, say)
        self.pump(0.03)
        self.assertLess(seen[-1] - before, 0.2, "it carries on from where it was, rather than jumping to its end")
        self.pump(0.45)
        self.assertEqual(seen[-1], 1.0, "and still gets there")

    def test_loops_take_turns_while_something_moves(self):
        clock = fx.Clock(self.root)
        runs = collections.Counter()
        for i in range(6):  # (each as slow to draw as a panel's light)
            clock.loop(("light", i), lambda now, i=i: (runs.update([i]), time.sleep(0.003)), fps=60)
        frames = []
        with mock.patch.object(clock, "_loop_frame", lambda: 1 / 60):
            clock.tween("press", 400, lambda t: frames.append(time.perf_counter()))
            self.pump(0.45)
        gaps = sorted(b - a for a, b in zip(frames, frames[1:]))
        self.assertLess(gaps[len(gaps) * 8 // 10], clock.frame + 0.008, "the movement's frames stay quick: not six loops in one")
        self.assertTrue(all(runs[i] for i in range(6)), "but every loop still moves")
        self.assertLessEqual(max(runs.values()), 0.45 * clock.BUSY + 2, "at BUSY at most")

    def test_a_loop_in_a_window_not_in_use_goes_slower(self):
        clock = fx.Clock(self.root)
        top = tk.Toplevel(self.root)
        top.withdraw()
        self.addCleanup(top.destroy)
        runs = []
        clock.loop("light", runs.append, fps=60, widget=top)
        counts = []
        for focused in (str(top), str(self.root)):
            runs.clear()
            with mock.patch.object(clock, "_loop_frame", lambda: 1 / 60), mock.patch.object(clock, "_focused", lambda: focused):
                self.pump(0.5)
            counts.append(len(runs))
        self.assertLess(counts[1], counts[0] * 0.6, counts)
        self.assertLessEqual(counts[1], 0.5 * clock.AWAY + 2)

    def test_soon_draws_once_a_frame(self):
        clock = fx.Clock(self.root)
        seen = []
        for _ in range(40):  # (the pointer moving)
            clock.soon("light", lambda: seen.append(time.perf_counter()))
        self.pump(0.1)
        self.assertEqual(len(seen), 1, "once, however often it was asked for before the frame")
        seen.clear()
        end = time.perf_counter() + 0.3

        def ask():
            clock.soon("light", lambda: seen.append(time.perf_counter()))
            if time.perf_counter() < end:
                self.root.after(1, ask)

        ask()
        self.pump(0.4)
        self.assertLessEqual(len(seen), 0.3 / clock.frame + 3, "no more often than the screen shows")
        clock.enabled = False
        clock.soon("now", lambda: seen.append("now"))
        self.assertEqual(seen[-1], "now", "with animations off, at once")

    def test_flat_shapes_are_drawn_the_same_the_quick_way(self):
        def seen(rows):  # (what's under nothing doesn't matter)
            return [[bytes(r[i:i + 4]) if r[i + 3] else b"" for i in range(0, len(r), 4)] for r in rows]

        for w, h, radius in ((141, 27, 6), (90, 34, 9), (30, 8, 4), (33, 33, 16.5), (12, 6, 40), (1, 1, 3), (300, 60, 4.5)):
            for inset, border, bw, fa, ba in ((0, None, 1, 1, 1), (0, "#445566", 1, 1, 1), (2, "#ffffff", 1.5, 0.5, 0.4),
                                              (0.5, "#445566", 3, 1, 1)):
                for fill in ("#112233", (12.7, 200.2, 33.9)):
                    quick = fx.rounded_rows(w, h, radius, fill, fa, border, ba, bw, inset)
                    self.assertEqual(seen(quick), seen(fx._any_rows(w, h, radius, fill, fa, border, ba, bw, inset)),
                                     (w, h, radius, inset, border))

    def test_a_failing_step_does_not_stop_the_others(self):
        clock = fx.Clock(self.root)
        good = []

        def bad(_t):
            raise ValueError("boom")

        with self.assertLogs("downstream.ui.fx", "ERROR"):
            clock.tween("bad", 30, bad)
            clock.tween("good", 30, good.append)
            self.pump(0.2)
        self.assertEqual(good[-1], 1.0)


class StyleTests(TkCase):
    PROBES = [("TButton", "foreground", ["disabled"]), ("TButton", "background", ["active"]),
              ("Accent.TButton", "foreground", ["disabled"]), ("TEntry", "background", ["readonly"]),
              ("TCombobox", "bordercolor", ["focus"]), ("TCombobox", "darkcolor", []),
              ("Treeview.Heading", "foreground", ["active"]), ("TNotebook.Tab", "font", ["selected"]),
              ("Treeview", "rowheight", []), ("Horizontal.TProgressbar", "background", []),
              ("TNotebook.Tab", "padding", ["selected"]), ("TNotebook.Tab", "padding", []),
              ("Treeview.Heading", "padding", []), ("Sash", "sashthickness", []), ("Link.TButton", "foreground", []),
              ("Link.TButton", "foreground", ["active"]), ("TButton", "padding", [])]
    LAYOUTS = ("TButton", "Accent.TButton", "TEntry", "TCombobox", "TSpinbox", "Horizontal.TProgressbar",
               "TNotebook.Tab", "Vertical.TScrollbar", "Treeview.Heading", "TCheckbutton", "Horizontal.TSeparator")

    def snapshot(self, theme=None):
        style = ttk.Style(self.root)
        looks = {(name, option, *state): str(style.lookup(name, option, state)) for name, option, state in self.PROBES}
        if theme is not None:
            looks.update({name: str(font.actual()) for name, font in theme.fonts.items()})
        layouts = {name: style.layout(name) for name in self.LAYOUTS}
        return looks, layouts

    def test_contrast(self):
        """WCAG 2.2 AA: 4.5:1 for text, 3:1 for the outlines of controls, on everything they stand on."""
        def luminance(color):
            parts = [int(color[i:i + 2], 16) / 255 for i in (1, 3, 5)]
            r, g, b = (p / 12.92 if p <= 0.03928 else ((p + 0.055) / 1.055) ** 2.4 for p in parts)
            return 0.2126 * r + 0.7152 * g + 0.0722 * b

        def contrast(a, b):
            high, low = sorted((luminance(a), luminance(b)), reverse=True)
            return (high + 0.05) / (low + 0.05)

        for name, c in [*MODERN_PALETTES.items(), *(("modernized " + k, v) for k, v in MODERNIZED_PALETTES.items())]:
            for text in ("text", "muted", "link", "success", "warning", "danger"):
                for on in ("bg", "surface", "surface2", "field") if name.startswith("modernized") else ("bg", "surface"):
                    with self.subTest(theme=name, text=text, on=on):
                        self.assertGreaterEqual(contrast(c[text], c[on]), 4.5)
            for on in ("accent", "accent_hover"):
                with self.subTest(theme=name, button=on):
                    self.assertGreaterEqual(contrast(c["accent_text"], c[on]), 4.5)
            for on in ("bg", "surface", "field"):
                with self.subTest(theme=name, outline=on):
                    self.assertGreaterEqual(contrast(c["outline"], c[on]), 3.0)
            for on in ("select", "select_side") if name.startswith("modernized") else ():  # (the accent at a fifth)
                with self.subTest(theme=name, chosen=on):
                    self.assertGreaterEqual(contrast(c["text"], c[on]), 7)
                    self.assertGreaterEqual(contrast(c["muted"], c[on]), 4.5)
            if name.startswith("modernized"):
                self.assertGreaterEqual(contrast(c["bar_done"], c["bar_bg"]), 3, name)
                self.assertGreaterEqual(contrast("#ffffff", c["danger_fill"]), 4.5, name)
                self.assertEqual(set(c), set(MODERNIZED_PALETTES["dark"]), "every shade has every colour")

    def test_type(self):
        theme = Theme(self.root, "dark", "modernized")
        theme.apply()

        def ramp():  # (the EG apps')
            size = {name: -font.cget("size") / theme.scale for name, font in theme.fonts.items()
                    if name in ("base", "small", "heading", "title")}
            return {k: round(v) for k, v in size.items()}

        self.assertEqual(ramp(), {"base": 13, "small": 11, "heading": 15, "title": 20})
        toast = str(theme.toast_fonts["base"].actual())
        theme.switch("dark", "legacy")
        self.assertEqual(theme.fonts["base"].cget("size"), 9, "the legacy look's own sizes")
        self.assertEqual(theme.fonts["title"].cget("weight"), "bold")
        self.assertEqual(str(theme.toast_fonts["base"].actual()), toast, "the legacy look's notifications keep their type")
        self.assertEqual(str(theme.fonts["base"].actual()), toast)
        theme.switch("dark", "modernized")
        self.assertEqual(ramp(), {"base": 13, "small": 11, "heading": 15, "title": 20}, "and back again")
        self.assertEqual(theme.fonts["bold"].actual("family"), theme.semibold_family or theme.ui_family)

    def test_modernized_takes_eg_tessel_which_downstream_carries(self):
        import hashlib
        import shutil
        import sys
        from tkinter import font as tkfont

        from downstream.ui import theme as themes

        # Downstream carries it, with its licence, the SIL Open Font License 1.1, as the licence asks
        repo = Path(themes.__file__).resolve().parents[2]
        folder = themes.type_folder()
        self.assertEqual(folder, repo / "downstream" / "fonts")
        self.assertEqual(sorted(p.name for p in folder.iterdir()), sorted((*themes.TYPE_FILES, "OFL.txt")))
        licence = (folder / "OFL.txt").read_bytes()
        self.assertTrue(licence.startswith(b'Copyright (c) 2026 EG,\nwith Reserved Font Name "EG Tessel".\n'))
        self.assertEqual(hashlib.sha256(licence).hexdigest(),
                         "01dcc699e1b9f3c410dc3f2205c726367e6dd2a19c3892b26dce7538ec38a194", "SIL's words, word for word")
        for name in themes.TYPE_FILES:
            data = (folder / name).read_bytes()
            for said in ("This Font Software is licensed under the SIL Open Font License, Version 1.1.",
                         'Copyright (c) 2026 EG, with Reserved Font Name "EG Tessel".'):
                self.assertIn(said.encode("utf-16-be"), data, f"{name} says so itself")
        spec = (repo / "downstream.spec").read_text(encoding="utf-8")
        for name in (*themes.TYPE_FILES, "OFL.txt"):
            self.assertIn(f'"{name}"', spec, "and the program files carry them")
        with mock.patch.object(sys, "frozen", True, create=True), mock.patch.object(sys, "_MEIPASS", "X:\\program", create=True):
            self.assertEqual(themes.type_folder(), Path("X:\\program") / "downstream" / "fonts")

        # made usable by Downstream alone, as it starts: once, and nothing else
        spare = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, spare, True)
        loaded = []
        with mock.patch.object(themes, "type_folder", lambda: spare), \
                mock.patch.object(themes.winapi, "add_private_font", lambda path: (loaded.append(Path(path).name), True)[1]):
            self.assertFalse(themes.load_type(), "not there")
            themes._type_loaded.clear()
            for name in (*themes.TYPE_FILES, "Other.ttf"):
                shutil.copy(folder / name if name in themes.TYPE_FILES else folder / "OFL.txt", spare / name)
            self.assertTrue(themes.load_type())
            self.assertEqual(sorted(loaded), sorted(themes.TYPE_FILES), "its own, and nothing else")
            self.assertTrue(themes.load_type())
            self.assertEqual(len(loaded), 3, "once")
        with mock.patch.object(themes, "type_folder", lambda: spare / "won't"), \
                mock.patch.object(themes.winapi, "add_private_font", lambda path: False):
            (spare / "won't").mkdir()
            for name in themes.TYPE_FILES:
                (spare / "won't" / name).write_bytes(b"")
            self.assertFalse(themes.load_type(), "files that won't load")
        themes._type_loaded.clear()
        self.assertTrue(themes.load_type(), "its own do")
        if os.name == "nt":
            self.assertLessEqual(set(themes.EG_TYPE), set(tkfont.families(self.root)), "for Tk to use")

        # Modernized in it, the legacy look and notifications in Windows' own
        real = tkfont.families
        theme = Theme(self.root, "dark", "modernized")
        theme.apply()
        self.assertEqual(theme.eg_type, ("EG Tessel", "EG Tessel SemiBold"))
        expect = {"base": "EG Tessel", "small": "EG Tessel", "bold": "EG Tessel SemiBold", "heading": "EG Tessel SemiBold",
                  "title": "EG Tessel SemiBold"}
        self.assertEqual({name: theme.fonts[name].cget("family") for name in expect}, expect)
        self.assertEqual(theme.link_font.cget("family"), "EG Tessel")
        self.assertEqual(tkfont.nametofont("TkDefaultFont").cget("family"), "EG Tessel", "for what has no font of its own")
        self.assertEqual(theme.fonts["mono"].cget("family"), theme.mono_family, "logs and addresses stay monospaced")
        windows = theme.windows_type[0]
        self.assertEqual(theme.toast_fonts["base"].cget("family"), windows, "the legacy look's notifications keep Windows' own")
        theme.switch("dark", "legacy")
        self.assertEqual({theme.fonts[name].cget("family") for name in expect}, {windows}, "the legacy look keeps its own")
        self.assertEqual(tkfont.nametofont("TkDefaultFont").cget("family"), windows)
        theme.switch("dark", "modernized")
        self.assertEqual(theme.fonts["heading"].cget("family"), "EG Tessel SemiBold", "and back again")
        # and where it isn't, Windows' own there too
        with mock.patch.object(themes.tkfont, "families",
                               lambda root=None, displayof=None: [f for f in real(root) if f not in themes.EG_TYPE]):
            plain = Theme(self.root, "dark", "modernized")
        plain.apply()
        self.assertIsNone(plain.eg_type)
        self.assertEqual(plain.fonts["base"].cget("family"), windows)
        self.assertEqual(plain.fonts["bold"].cget("family"), plain.windows_type[1] or windows)

    def test_palettes(self):
        theme = Theme(self.root, "dark", "modernized")
        self.assertEqual(theme.c["bg"], MODERNIZED_PALETTES["dark"]["bg"])
        self.assertEqual(theme.legacy, PALETTES["dark"], "notifications keep the legacy colours")
        self.assertEqual(set(PALETTES["dark"]) - set(theme.c), set(), "every legacy colour has a Modernized one")
        theme.switch("light", "legacy")
        self.assertEqual(theme.c, PALETTES["light"])
        self.assertFalse(theme.modern)
        self.assertEqual(Theme(self.root, "dark", "nonsense").look, "modernized")
        theme = Theme(self.root, "dark", "modernized", shade="grey")
        self.assertEqual(theme.c, MODERNIZED_PALETTES["grey"])
        self.assertEqual((theme.modern, theme.modernized, theme.modern_layout), (False, True, True))
        theme.switch("light")
        self.assertEqual(theme.c, MODERNIZED_PALETTES["light"], "a light window has one shade")
        theme.switch("dark", shade="black")
        self.assertEqual(theme.c, MODERNIZED_PALETTES["black"])
        self.assertEqual(Theme(self.root, "dark", "modernized", shade="purple").shade, "dark")

    def test_legacy_is_unchanged_after_a_round_trip(self):
        fresh = Theme(self.root, "dark", "legacy")
        fresh.apply()
        before = self.snapshot()
        style = ttk.Style(self.root)
        self.assertEqual(style.lookup("TButton", "foreground", ["disabled"]), PALETTES["dark"]["faint"],
                         "disabled buttons have faint text, as they always had")
        fresh.switch(look="modernized")
        modern = self.snapshot()
        self.assertNotEqual(modern[1]["TButton"], before[1]["TButton"], "Modernized has rounded buttons")
        self.assertIn("Modern.Treeheading.cell", str(modern[1]["Treeview.Heading"]), "and raised list headings")
        fresh.switch(look="legacy")
        self.assertEqual(self.snapshot(), before)

    def test_light_and_dark_modernized(self):
        theme = Theme(self.root, "light", "modernized")
        theme.apply()
        style = ttk.Style(self.root)
        self.assertIn("Modern.Button.border", style.element_names())
        theme.switch("dark")
        self.assertEqual(style.lookup("TButton", "background"), MODERNIZED_PALETTES["dark"]["bg"],
                         "the button's own background shows at its rounded corners, so it's the window colour")


class TransitionTests(TkCase):
    """Menus pop in and fade out in every look; Modernized's buttons fade their hover (the retired modern look's menus,
    drawn on a canvas, have more of their own)."""

    def setUp(self):
        self.root.deiconify()
        self.root.geometry("300x200+150+150")
        fx.clock_for(self.root).enabled = True
        self.pump(0.2)  # on screen before any menu opens (shown after, it would cover the menu)

    def tearDown(self):
        self.pump(0.3)
        self.root.withdraw()

    def menu(self, look):
        from downstream.ui.menus import PopupMenu

        theme = Theme(self.root, "dark", look)
        theme.apply()
        m = PopupMenu(self.root, theme)
        for label in ("Open", "Copy", "Delete"):
            m.add_command(label=label)
        return m

    def test_modern_menus_fade_and_slide_in_and_out(self):
        m = self.menu("modern")
        m.popup(200, 200)
        level = m._session.levels[0]
        win = level.win
        self.assertEqual(float(win.attributes("-alpha")), 0.0, "it starts invisible")
        self.pump(0.4)
        self.assertEqual(float(win.attributes("-alpha")), 1.0)
        self.assertEqual((win.winfo_rootx(), win.winfo_rooty()), (level.x, level.y), "and slides into place")

        canvas = level.canvas
        self.assertIsNotNone(canvas, "its items are drawn on a canvas")
        m._session._set_active(level, 0)
        shown = canvas.itemcget(level.pill, "state") == "normal"
        self.assertFalse(shown and canvas.itemcget(level.pill, "image") == str(level.pics["lit"]),
                         "the highlight fades in...")
        self.pump(0.3)
        self.assertEqual(canvas.itemcget(level.pill, "image"), str(level.pics["lit"]), "...on the first item")
        self.assertEqual(canvas.coords(level.pill)[1], level.row_y[0][0])
        m._session._set_active(level, 2)
        self.pump(0.04)
        y = canvas.coords(level.pill)[1]
        self.assertTrue(level.row_y[0][0] < y < level.row_y[2][0], "then glides down to the third")
        self.pump(0.3)
        self.assertEqual(canvas.coords(level.pill)[1], level.row_y[2][0])
        m._session._set_active(level, -1)
        self.pump(0.3)
        self.assertEqual(canvas.itemcget(level.pill, "state"), "hidden", "and fades when the pointer leaves")

        m.unpost()
        self.assertFalse(m.posted, "closed at once, as far as anything else can tell")
        self.assertTrue(win.winfo_exists(), "but still on screen, fading")
        self.pump(0.4)
        self.assertFalse(win.winfo_exists())

    def test_submenu_arrow_steps_out_while_open(self):
        from downstream.ui.menus import PopupMenu

        theme = Theme(self.root, "dark", "modern")
        theme.apply()
        m = PopupMenu(self.root, theme)
        sub = PopupMenu(m, theme)
        sub.add_command(label="Up")
        m.add_cascade(label="Move", menu=sub)
        m.popup(200, 200)
        self.pump(0.3)
        session = m._session
        level = session.levels[0]
        arrow = level.rows[0][3]
        rest = level.canvas.coords(arrow)[0]
        session._open_child(level, 0)
        self.pump(0.3)
        self.assertEqual(level.canvas.coords(arrow)[0], rest + theme.px(3))
        session._close_below(level)
        self.pump(0.3)
        self.assertEqual(level.canvas.coords(arrow)[0], rest)
        m.unpost()

    def test_menu_items_reveal_and_ripple(self):
        m = self.menu("modern")
        m.popup(200, 200)
        self.pump(0.3)
        level = m._session.levels[0]
        light = level.lights[1]
        x0, y0, x1, y1 = light.box
        level.reveal.pointer = (level.canvas.winfo_rootx() + x0 - 10, level.canvas.winfo_rooty() + y0 + 5)
        level.reveal.redraw()
        self.assertTrue(light.lit, "an item's edge lights up near the pointer")
        x, y = level.canvas.winfo_rootx() + x0 + 20, level.canvas.winfo_rooty() + y0 + 8
        m._session._press(Ev(x_root=x, y_root=y))
        self.pump(0.05)
        self.assertEqual(level.canvas.itemcget(light.ripple_item, "state"), "normal", "and a press ripples")
        m.unpost()

    def test_menus_pop_in_and_fade_out(self):
        """The EG apps' pop-in: fading in as it drops the last few pixels into place; then gone in a moment."""
        for look in ("modernized", "legacy"):
            with self.subTest(look):
                m = self.menu(look)
                m.popup(200, 200)
                level = m._session.levels[0]
                win = level.win
                self.assertEqual(float(win.attributes("-alpha")), 0.0, "it starts unseen")
                self.assertLess(win.winfo_rooty(), level.y, "a little above where it goes")
                self.pump(0.4)
                self.assertEqual(float(win.attributes("-alpha")), 1.0)
                self.assertEqual((win.winfo_rootx(), win.winfo_rooty()), (level.x, level.y), "and in place")
                m._session._set_active(level, 1)
                self.assertEqual(level.rows[1][1].cget("bg"), m.theme.c["hover"], "an item lights at once")
                m.unpost()
                self.assertFalse(m.posted, "closed at once, as far as anything else can tell")
                self.pump(0.3)
                self.assertFalse(win.winfo_exists(), "and gone from the screen a moment later")
                fx.clock_for(self.root).enabled = False
                m.popup(200, 200)
                win = m._session.levels[0].win
                self.assertEqual(float(win.attributes("-alpha")), 1.0, "with movement kept to a minimum: there at once")
                m.unpost()
                self.assertFalse(win.winfo_exists(), "and gone at once")
                fx.clock_for(self.root).enabled = True

    def test_buttons_fade_their_hover(self):
        theme = Theme(self.root, "dark", "modernized")
        theme.apply()
        plain = ttk.Button(self.root, text="Cancel")
        accent = ttk.Button(self.root, text="Save", style="Accent.TButton")
        link = ttk.Button(self.root, text="a link", style="Link.TButton")
        from downstream.ui.theme import FADE_STATES

        steps = {b: [] for b in (plain, accent, link)}

        def step_of(b):
            state = set(b.state())
            for n, spec in enumerate(FADE_STATES):
                if {s for s in spec.split() if not s.startswith("!")} == state & {"user1", "user2", "user3"} \
                        and state & {"user1", "user2", "user3"}:
                    return n
            return None

        def watch(seconds):
            end = time.time() + seconds
            while time.time() < end:
                self.root.update()
                for b, seen in steps.items():
                    seen.append(step_of(b))
                time.sleep(0.003)

        for b in steps:
            b.pack()
        # On screen first (the first showing can hold up the event loop for a moment), and past the drawing of the ticks,
        # which comes 400 ms after a look is applied.
        self.pump(0.9)
        for b in steps:
            theme._button_hover(b, True)
        watch(0.4)
        went = [n for n in dict.fromkeys(steps[plain]) if n is not None]
        self.assertEqual(went, sorted(went), "it steps towards the hovered look")
        self.assertTrue({1, 2, 3} & set(went), "through the in-between looks (83 ms: a busy moment can skip some)")
        self.assertIn(2, steps[accent])
        self.assertEqual(set(steps[link]), {None}, "link buttons don't fade")
        self.assertEqual((steps[plain][-1], steps[accent][-1]), (None, None), "and end on their own look")
        self.assertEqual(str(plain.cget("style")), "", "the style is never touched")
        steps[plain].clear()
        theme._button_hover(plain, False)
        watch(0.1)
        self.assertTrue(any(n is not None for n in steps[plain]))
        theme.switch(look="legacy")  # mid-transition: ended at once
        self.assertIsNone(step_of(plain))
        theme._button_hover(plain, True)
        self.pump(0.05)
        self.assertIsNone(step_of(plain), "legacy buttons don't fade")
        for b in (plain, accent, link):
            b.destroy()

    def test_fine_timer_only_while_moving(self):
        calls = []
        clock = fx.Clock(self.root)
        with mock.patch("downstream.winapi.fine_timer", calls.append):
            clock.tween("t", 80, lambda t: None)
            self.pump(0.3)
            self.assertEqual(calls, [True, False], "asked for while the tween ran, then given back")
            clock.loop("slow", lambda now: None, fps=20)
            self.pump(0.2)
            with mock.patch.object(clock, "_loop_frame", lambda: 1 / 20):
                self.pump(0.5)
                self.assertEqual(calls, [True, False, True], "Windows' own ticks would make it uneven")
            clock.stop("slow")
            self.pump(0.3)
        self.assertEqual(calls, [True, False, True, False])

    def test_sidebar_highlight_flows(self):
        from downstream.ui.modern import ModernSidebar

        theme = Theme(self.root, "dark", "modern")
        bar = ModernSidebar(self.root, theme, fx.clock_for(self.root), [("DOWNLOADS", [("all", "all", "All"),
                                                                                       ("done", "done", "Done")])],
                            lambda key: None, width=200)
        bar.pack()
        bar.select("all")
        self.pump(0.1)
        first = bar.itemcget(bar._pill_item, "image")
        self.pump(0.3)
        self.assertNotEqual(bar.itemcget(bar._pill_item, "image"), first, "its gradient moves")
        bar.select("done")
        start = bar._sel_y
        self.pump(0.05)
        self.assertLess(bar._sel_y - start, (bar.items["done"].y - start) / 2, "glides off gently")
        self.pump(0.5)
        self.assertEqual(bar._sel_y, bar.items["done"].y)
        bar.destroy()


class RaisedTests(TkCase):
    """Panels standing on the backdrop (raised.py)."""

    def test_a_panel_partly_out_of_the_picture(self):
        """Laid into a picture, clear: what falls outside it is left out, and what's inside is as it would be whole."""
        from downstream.ui import raised

        theme = Theme(self.root, "dark", "modernized")
        panel = raised.Raised(self.root, theme, clear=True)
        whole, cut = (tk.PhotoImage(master=self.root, width=220, height=160) for _ in range(2))
        panel.paint(whole, 30, 60, 190, 140)
        panel.paint(cut, -20, -30, 140, 50)  # (the same, 50 to the left and 90 up)
        for x in range(0, 150, 7):
            for y in range(0, 60, 3):
                self.assertEqual(cut.get(x, y), whole.get(x + 50, y + 90), (x, y))
                self.assertEqual(cut.transparency_get(x, y), whole.transparency_get(x + 50, y + 90), (x, y))
        panel.paint(cut, -400, -400, -300, -300)  # (wholly out of it: nothing)


class RevealTests(TkCase):
    """Button edges light up in the gradient as the pointer comes near (modern look only)."""

    def setUp(self):
        self.root.deiconify()
        self.root.geometry("400x200+150+150")
        fx.clock_for(self.root).enabled = True

    def tearDown(self):
        for child in self.root.winfo_children():
            child.destroy()
        self.root.withdraw()

    def make(self, look="modern"):
        from downstream.ui.modern import Reveal, RevealLight

        theme = Theme(self.root, "dark", look)
        theme.apply()
        canvas = tk.Canvas(self.root, width=400, height=200, highlightthickness=0)
        canvas.pack()
        reveal = Reveal(self.root, theme, fx.clock_for(self.root))
        light = reveal.add(RevealLight(canvas, theme))
        light.place((100, 60, 200, 100))  # a 100 x 40 button
        self.pump(0.2)
        return reveal, light, canvas

    def point(self, reveal, canvas, x, y):
        reveal.pointer = (canvas.winfo_rootx() + x, canvas.winfo_rooty() + y)
        reveal.redraw()

    def test_the_edge_nearest_the_pointer_lights_up(self):
        reveal, light, canvas = self.make()
        self.point(reveal, canvas, 80, 80)  # 20 px left of the button
        self.assertTrue(light.lit)
        img = light._ring_img
        self.assertFalse(img.transparency_get(0, 20), "the near (left) edge is lit")
        self.assertTrue(img.transparency_get(99, 20), "the far (right) edge isn't")
        self.assertTrue(img.transparency_get(50, 20), "and the middle never is")
        self.assertEqual(canvas.itemcget(light.spot_item, "state"), "hidden", "no glow until it's on the button")
        self.point(reveal, canvas, 150, 80)
        self.assertEqual(canvas.itemcget(light.spot_item, "state"), "normal", "a glow follows it on the button")
        self.point(reveal, canvas, 380, 180)
        self.assertFalse(light.lit, "out of reach: dark")

    def test_closer_is_brighter(self):
        reveal, light, canvas = self.make()

        def lit_pixels(x):
            self.point(reveal, canvas, x, 80)
            img = light._ring_img
            return sum(not img.transparency_get(px, py) for px in range(img.width()) for py in range(img.height()))

        self.assertGreater(lit_pixels(90), lit_pixels(40), "more of the edge lights up as the pointer nears")

    def test_not_in_the_legacy_look_or_with_animations_off(self):
        reveal, light, canvas = self.make("legacy")
        self.point(reveal, canvas, 150, 80)
        self.assertFalse(light.lit)
        reveal, light, canvas = self.make("modern")
        fx.clock_for(self.root).enabled = False
        self.point(reveal, canvas, 150, 80)
        self.assertFalse(light.lit)

    def test_a_button_that_changes_size_while_it_ripples(self):
        reveal, light, canvas = self.make()
        clock = fx.clock_for(self.root)
        for box in ((100, 60, 260, 100), (100, 60, 150, 100)):  # (its label changed as it was pressed: wider, then narrower)
            light.place((100, 60, 200, 100))
            self.pump(0.05)
            light.press(clock, 150, 80)
            light.place(box)
            w = box[2] - box[0]
            for cx, radius in ((w - 10, 40), (w / 2, w), (10, w * 2)):
                light._paint_ripple(cx, 20, radius, 0.8)
                self.assertEqual((light._ripple_img.width(), light._ripple_img.height()), (w, 40))
            light.flash = 1.0
            light._paint_ring()
            self.assertEqual(light._ring_img.width(), w)
            self.assertFalse(light._ring_img.transparency_get(w - 1, 20), "its edge is where the button is now")
            self.pump(0.7)  # (the rest of the ripple, on the clock)

    def test_disabled_buttons_stay_dark(self):
        reveal, light, canvas = self.make()
        light.enabled = False
        self.point(reveal, canvas, 150, 80)
        self.assertFalse(light.lit)

    def test_canvas_button_answers_like_a_ttk_button(self):
        from downstream.ui.modern import RevealButton

        theme = Theme(self.root, "dark", "modern")
        theme.apply()
        clicks = []
        b = RevealButton(self.root, theme, fx.clock_for(self.root), "Pause", lambda: clicks.append(1), accent=True)
        b.pack()
        self.pump(0.1)
        self.assertEqual(b.cget("text"), "Pause")
        width = b.winfo_reqwidth()
        b.configure(text="Download again")
        self.assertEqual(b.cget("text"), "Download again", "it says its new label at once")
        self.pump(0.5)  # (while its label changes, smoothly)
        self.assertGreater(b.winfo_reqwidth(), width, "it grows to fit")
        b.invoke()
        self.assertEqual(clicks, [1])
        b.state(["disabled"])
        self.assertTrue(b.instate(["disabled"]))
        self.assertFalse(b.instate(["!disabled"]))
        b.invoke()
        self.assertEqual(clicks, [1], "a disabled button does nothing")
        self.assertFalse(b.light.enabled, "and its edge stays dark")
        b.state(["!disabled"])
        b._hover(True)
        self.pump(0.3)
        self.assertEqual(b._glow, 1.0, "the hover look fades in")
        b.destroy()


class _Click:
    def __init__(self, x, y):
        self.x, self.y = x, y


class PressTests(TkCase):
    """Pressing answers at once (it sinks, the edge flashes, a ripple spreads), and the action runs once
    that has shown."""

    def setUp(self):
        self.root.deiconify()
        self.root.geometry("420x220+150+150")
        fx.clock_for(self.root).enabled = True
        self.theme = Theme(self.root, "dark", "modern")
        self.theme.apply()
        self.pump(0.2)  # on screen before any menu opens

    def tearDown(self):
        self.pump(0.6)
        for child in self.root.winfo_children():
            child.destroy()
        self.root.withdraw()

    def button(self, clicks):
        from downstream.ui.modern import RevealButton

        b = RevealButton(self.root, self.theme, fx.clock_for(self.root), "Save", lambda: clicks.append(1),
                         accent=True)
        b.pack(pady=20)
        self.pump(0.2)
        return b

    def test_button_sinks_ripples_and_then_acts(self):
        clicks = []
        b = self.button(clicks)
        b._press(_Click(10, 10))
        self.assertTrue(b._pressed)
        self.pump(0.12)
        self.assertEqual(b._down, 1.0, "pressed in")
        self.assertEqual(b.coords(b.text_item)[1], b.winfo_reqheight() / 2 + self.theme.px(1), "its label sank")
        self.assertEqual(b.itemcget(b.light.ripple_item, "state"), "normal", "a ripple spreads from the click")
        self.assertFalse(b.light._ring_img.transparency_get(b.winfo_reqwidth() - 2, b.winfo_reqheight() // 2),
                         "and the whole edge flashes, even the far side")
        b._release(_Click(10, 10))
        self.assertEqual(clicks, [], "the action waits a frame or two, so the press shows first")
        self.pump(0.1)
        self.assertEqual(clicks, [1])
        self.pump(0.6)
        self.assertAlmostEqual(b._down, 0.0, places=3)
        self.assertEqual(b.itemcget(b.light.ripple_item, "state"), "hidden", "and it's all gone again")

    def test_dragging_off_while_held_does_not_fire(self):
        clicks = []
        b = self.button(clicks)
        b._press(_Click(10, 10))
        b._hover(False)
        b._release(_Click(500, 500))
        self.pump(0.3)
        self.assertEqual(clicks, [])
        self.assertFalse(b._pressed)

    def test_with_animations_off_it_presses_at_once(self):
        clicks = []
        b = self.button(clicks)
        fx.clock_for(self.root).enabled = False
        b._press(_Click(10, 10))
        self.assertEqual(b._down, 1.0)
        self.assertEqual(b.itemcget(b.light.ripple_item, "state"), "hidden", "no ripple")
        b._release(_Click(10, 10))
        self.assertEqual(b._down, 0.0)
        self.pump(0.1)
        self.assertEqual(clicks, [1])

    def test_space_presses_from_the_middle(self):
        clicks = []
        b = self.button(clicks)
        b._key_press()
        self.pump(0.03)
        self.assertGreater(b._down, 0)
        self.pump(0.4)
        self.assertEqual(clicks, [1])

    def test_toolbar_buttons_sink_and_act_after(self):
        from downstream.ui.modern import AuroraHeader

        clicks = []
        header = AuroraHeader(self.root, self.theme, fx.clock_for(self.root))
        header.pack(fill="x")
        b = header.add_button("add", "add", "Add URL", lambda: clicks.append(1))
        self.pump(0.3)
        x0, y0, x1, y1 = b.box
        icon_y = header.coords(b.icon)[1]
        header._press(_Click(x0 + 5, y0 + 5))
        self.pump(0.12)
        self.assertEqual(b.down, 1.0)
        self.assertEqual(header.coords(b.icon)[1], icon_y + self.theme.px(1))
        header._release(_Click(x0 + 5, y0 + 5))
        self.assertEqual(clicks, [])
        self.pump(0.1)
        self.assertEqual(clicks, [1])
        self.pump(0.4)
        self.assertEqual(header.coords(b.icon)[1], icon_y, "back up")

    def test_menu_item_blinks_as_its_menu_closes(self):
        from downstream.ui.menus import PopupMenu

        chosen = []
        m = PopupMenu(self.root, self.theme)
        m.add_command(label="Open", command=lambda: chosen.append("open"))
        m.add_command(label="Copy")
        m.popup(220, 220)
        self.pump(0.3)
        session = m._session
        level = session.levels[0]
        session._set_active(level, 0)
        self.pump(0.2)
        session._invoke(level, 0)
        self.pump(0.03)
        self.assertEqual(level.canvas.itemcget(level.pill, "image"), str(level.pics["chosen"]),
                         "the chosen item lights up in the accent colour")
        self.assertEqual(level.canvas.itemcget(level.lights[0].ripple_item, "state"), "normal",
                         "with a ripple (from its middle: it was chosen without a click)")
        self.assertEqual(float(level.win.attributes("-alpha")), 1.0, "while its menu holds still")
        self.assertFalse(m.posted, "though as far as anything else knows, it's closed")
        self.pump(0.1)
        self.assertEqual(chosen, ["open"], "and the action has run")
        self.pump(0.4)
        self.assertFalse(level.win.winfo_exists())

    def test_sidebar_ripples_then_changes_filter(self):
        from downstream.ui.modern import ModernSidebar

        picked = []
        bar = ModernSidebar(self.root, self.theme, fx.clock_for(self.root),
                            [("DOWNLOADS", [("all", "all", "All"), ("done", "done", "Done")])],
                            lambda key: (picked.append(key), bar.select(key)), width=200)
        bar.pack()
        bar.select("all")
        self.pump(0.2)
        done = bar.items["done"]
        label_y = bar.coords(done.label)[1]
        bar._click(_Click(50, done.y + 10))
        self.assertEqual(picked, [], "the filter changes a moment later")
        self.assertEqual(bar.coords(done.label)[1], label_y + self.theme.px(1), "its text dips while held")
        self.pump(0.05)
        self.assertEqual(bar.itemcget(done.light.ripple_item, "state"), "normal")
        self.pump(0.1)
        self.assertEqual(picked, ["done"])
        bar._dip(done, False)
        self.assertEqual(bar.coords(done.label)[1], label_y)


class FeedbackTests(TkCase):
    """State feedback in the modern look: disabled buttons say why, shortcuts show on the toolbar, changing
    labels fade, tabs glide, ticks draw themselves in; and one set of timings for all of it."""

    def setUp(self):
        self.root.deiconify()
        self.root.geometry("520x260+150+150")
        fx.clock_for(self.root).enabled = True
        self.theme = Theme(self.root, "dark", "modern")
        self.theme.apply()
        self.pump(0.2)

    def tearDown(self):
        self.pump(0.5)
        for child in self.root.winfo_children():
            child.destroy()
        self.root.withdraw()

    def watch(self, seen, seconds=0.3) -> bool:
        """Whether seen() comes true at some moment in the next few frames."""
        end = time.time() + seconds
        while time.time() < end:
            self.root.update()
            if seen():
                return True
            time.sleep(0.004)
        return False

    def test_one_set_of_timings(self):
        from downstream.ui import menus, modern

        self.assertLess(fx.FAST, fx.NORMAL)
        self.assertLess(fx.NORMAL, fx.SLOW)
        self.assertEqual((modern.PRESS_MS, modern.RELEASE_MS, modern.ACT_AFTER_MS), (fx.FAST, fx.SPRING, fx.ACT_AFTER))
        self.assertEqual((menus.OPEN_MS, menus.LIGHT_MS, menus.UNLIGHT_MS), (fx.NORMAL, fx.FAST, fx.NORMAL))
        self.assertLess(menus.CLOSE_MS, menus.OPEN_MS, "a menu goes away faster than it came")
        self.assertEqual(menus.ACT_AFTER_MS, fx.ACT_AFTER)

    def test_shake_and_stretch(self):
        self.assertAlmostEqual(fx.shake(0.0), 0.0)
        self.assertAlmostEqual(fx.shake(1.0), 0.0, places=6, msg="it ends where it started")
        self.assertGreater(max(abs(fx.shake(t / 100)) for t in range(100)), 0.5)
        src = fx.rounded_image(self.root, 60, 20, 6, "#336699")
        out = fx.stretch(src, 90, 8, tk.PhotoImage(master=self.root))
        self.assertEqual((out.width(), out.height()), (90, 20))
        self.assertEqual(out.transparency_get(0, 0), src.transparency_get(0, 0), "the corners are kept")
        self.assertEqual(out.get(45, 10), src.get(30, 10), "the middle is the middle")

    def header(self, **buttons):
        from downstream.ui.modern import AuroraHeader

        header = AuroraHeader(self.root, self.theme, fx.clock_for(self.root))
        header.pack(fill="x")
        clicks = []
        made = {key: header.add_button(key, "play", text, lambda k=key: clicks.append(k))
                for key, text in buttons.items()}
        self.pump(0.3)
        return header, made, clicks

    def test_a_disabled_toolbar_button_shakes_and_says_why(self):
        header, b, clicks = self.header(pause="Pause")
        pause = b["pause"]
        pause.why = lambda: "Select a running download first."
        pause.set_enabled(False)
        x0, y0, _, _ = pause.box
        icon_x = header.coords(pause.icon)[0]
        header._press(_Click(x0 + 5, y0 + 5))
        self.assertEqual(header._tip.text, "Select a running download first.", "it says why at once")
        self.assertTrue(self.watch(lambda: header.coords(pause.icon)[0] != icon_x), "and shakes its head")
        header._release(_Click(x0 + 5, y0 + 5))
        self.pump(0.5)
        self.assertEqual(header.coords(pause.icon)[0], icon_x, "and settles back")
        self.assertEqual(clicks, [], "nothing ran")
        header._leave()
        self.assertEqual(header._tip.text, "", "the tip goes with the pointer")

    def test_shortcuts_press_their_toolbar_button(self):
        header, b, clicks = self.header(add="Add URL", pause="Pause")
        add, pause = b["add"], b["pause"]
        self.assertTrue(header.flash("add"), "go ahead")
        self.pump(0.06)
        self.assertGreater(add.down, 0.5, "the button presses in, as if clicked")
        self.assertEqual(header.itemcget(add.light.ripple_item, "state"), "normal", "with a ripple")
        self.pump(0.5)
        self.assertAlmostEqual(add.down, 0.0, places=3, msg="and comes back up")
        pause.set_enabled(False)
        pause.why = "Nothing to pause."
        self.assertFalse(header.flash("pause"), "a disabled one says no")
        self.assertEqual(header._tip.text, "Nothing to pause.")
        self.assertTrue(header.flash("missing"), "a shortcut with no button just goes ahead")

    def test_a_changing_toolbar_label_fades(self):
        header, b, _ = self.header(queue="Stop queue")
        q = b["queue"]
        q.set_glyph("play", "Start queue")
        self.pump(0.04)
        self.assertLess(q.shown, 1.0, "the old label fades out")
        self.assertEqual(header.itemcget(q.caption, "text"), "Stop queue", "before it changes")
        self.pump(0.5)
        self.assertEqual(header.itemcget(q.caption, "text"), "Start queue")
        self.assertEqual((q.shown, q.rise), (1.0, 0.0), "and the new one is in place")
        q.set_glyph("play", "Start queue")
        self.assertFalse(fx.clock_for(self.root).running((header, "queue", "swap")), "no change: nothing moves")
        fx.clock_for(self.root).enabled = False
        q.set_glyph("stop", "Stop queue")
        self.assertEqual(header.itemcget(q.caption, "text"), "Stop queue", "with animations off: at once")

    def button(self, text="Pause", **kw):
        from downstream.ui.modern import RevealButton

        clicks = []
        b = RevealButton(self.root, self.theme, fx.clock_for(self.root), text, lambda: clicks.append(1), **kw)
        b.pack(pady=20)
        self.pump(0.2)
        return b, clicks

    def test_a_disabled_dialog_button_shakes_and_says_why(self):
        b, clicks = self.button("Open")
        b.why = "The file can be opened once it has finished downloading."
        b.state(["disabled"])
        text_x = b.coords(b.text_item)[0]
        b._press(_Click(10, 10))
        self.assertEqual(b._tip.text, b.why)
        self.assertTrue(self.watch(lambda: b.coords(b.text_item)[0] != text_x), "its label shakes")
        b._release(_Click(10, 10))
        self.pump(0.5)
        self.assertEqual(b.coords(b.text_item)[0], text_x)
        self.assertEqual(clicks, [])
        b._hover(False)
        self.assertEqual(b._tip.text, "")

    def test_a_dialog_button_relabels_smoothly(self):
        b, _ = self.button("Pause", accent=True)
        width = b.winfo_reqwidth()
        b.configure(text="Download again")
        self.assertEqual(b.cget("text"), "Download again", "it answers with its new label at once")
        self.pump(0.04)
        self.assertLess(b._shown, 1.0, "while the old one fades")
        self.assertEqual(b.itemcget(b.text_item, "text"), "Pause")
        seen = set()
        end = time.time() + 0.5
        while time.time() < end:
            self.root.update()
            seen.add(b.winfo_reqwidth())
            time.sleep(0.005)
        final = b.winfo_reqwidth()
        self.assertGreater(final, width)
        self.assertTrue(any(width < w < final for w in seen), "it grows through the widths in between")
        self.assertEqual(b.itemcget(b.text_item, "text"), "Download again")
        self.assertEqual(b._shown, 1.0)
        self.assertEqual(b.coords(b.text_item)[0], final / 2, "centred in its new width")

    def test_tabs_glide(self):
        from downstream.ui.widgets import make_notebook

        top = tk.Toplevel(self.root)
        top.theme = self.theme
        top.geometry("460x200+160+160")
        nb = make_notebook(top)
        nb.pack(fill="both", expand=True)
        for name in ("General", "Connection", "Browser"):
            nb.add(ttk.Frame(nb), text=name)
        self.pump(0.3)
        self.assertEqual(str(nb.cget("style")), "Glide.TNotebook")
        spans, height = nb.glide.spans()
        self.assertEqual(len(spans), 3)
        x0 = nb.glide.now[0]
        self.assertAlmostEqual(x0, spans[0][0] + nb.glide.inset, delta=1, msg="under the first tab")
        nb.select(2)
        self.pump(0.1)
        between = nb.glide.now[0]
        self.pump(0.4)
        spans, _ = nb.glide.spans()
        x2 = nb.glide.now[0]
        self.assertAlmostEqual(x2, spans[2][0] + nb.glide.inset, delta=1, msg="under the third tab")
        self.assertLess(x0, between)
        self.assertLess(between, x2, "on its way there, not jumping")
        self.assertEqual(int(nb.glide.line.place_info()["y"]), height - nb.glide.h - nb.glide.up)
        top.destroy()
        legacy = Theme(self.root, "dark", "legacy")
        top = tk.Toplevel(self.root)
        top.theme = legacy
        nb = make_notebook(top)
        self.assertFalse(hasattr(nb, "glide"), "the legacy look keeps ttk's own tabs")
        self.assertEqual(str(nb.cget("style")), "")
        top.destroy()

    def test_a_tick_draws_itself_in(self):
        var = tk.BooleanVar(value=False)
        box = ttk.Checkbutton(self.root, text="Play a sound", variable=var)
        box.pack()
        self.pump(0.6)  # (its pictures are drawn soon after the look is applied)
        self.assertEqual(self.theme._ticks_for, (self.theme.name, self.theme.look, self.theme.shade, self.theme.access))
        layout = str(ttk.Style(self.root).layout("TCheckbutton"))
        self.assertIn("DSM.Checkbutton.indicator", layout)
        self.theme._ticked(box, "press")
        box.invoke()
        self.theme._ticked(box, "release")
        self.pump(0.02)
        self.assertTrue(box.instate(["user1"]) or box.instate(["user2"]), "on its way in")
        self.pump(0.4)
        self.assertFalse(any(box.instate([s]) for s in ("user1", "user2", "user3")), "then plainly ticked")
        self.theme._ticked(box, "press")
        box.invoke()  # unticked: nothing to draw
        self.theme._ticked(box, "release")
        self.pump(0.02)
        self.assertFalse(box.instate(["user1"]))
        self.theme._ticked(box, "press")  # pressed while unticked, let go of elsewhere: still unticked
        self.theme._ticked(box, "release")
        self.assertFalse(fx.clock_for(self.root).running((self.theme, "tick", str(box))))
        self.theme._ticked(box, "key")  # Space has always just changed it: unticked, so nothing
        self.assertFalse(fx.clock_for(self.root).running((self.theme, "tick", str(box))))
        legacy = Theme(self.root, "dark", "legacy")
        legacy.apply()
        self.assertIn("DS.Checkbutton.indicator", str(ttk.Style(self.root).layout("TCheckbutton")))
        self.assertNotIn("DSM", str(ttk.Style(self.root).layout("TCheckbutton")), "legacy: as it always was")
        box.invoke()
        legacy._ticked(box, "key")
        self.assertFalse(box.instate(["user1"]))
        self.theme.apply()

    def test_full_tick_pictures_are_unchanged(self):
        from downstream.ui.images import checkbox_image

        c = self.theme.c
        whole = checkbox_image(self.root, 16, "check", True, c, c["bg"], gap=4)
        partway = checkbox_image(self.root, 16, "check", True, c, c["bg"], gap=4, tick=0.4)
        empty = checkbox_image(self.root, 16, "check", True, c, c["bg"], gap=4, tick=0.0, fill=0.55)
        pixels = lambda img: [img.get(x, y) for y in range(16) for x in range(20)]
        self.assertNotEqual(pixels(whole), pixels(partway))
        white = lambda img: sum(1 for p in pixels(img) if min(p) > 220)
        self.assertGreater(white(whole), white(partway), "less of the tick so far")
        self.assertGreater(white(partway), white(empty))
        self.assertEqual(white(empty), 0, "no tick yet")


class ToastTests(TkCase):
    def test_in_the_legacy_look_as_they_were(self):
        from downstream.ui.widgets import ToastManager

        theme = Theme(self.root, "dark", "legacy")
        toasts = ToastManager(self.root, theme)
        toasts.show("Download complete", "file.zip", "success", actions=[("Open", lambda: None)])
        win = toasts.toasts[-1]
        frame = win.winfo_children()[0]
        self.assertEqual(frame.cget("bg"), PALETTES["dark"]["surface"])
        self.assertEqual(frame.cget("highlightbackground"), PALETTES["dark"]["border"])
        icon = frame.grid_slaves(row=0, column=0)[0]
        self.assertEqual(icon.cget("fg"), PALETTES["dark"]["success"])
        self.assertEqual(icon.cget("font"), str(theme.toast_fonts["icon"]))
        self.assertFalse([w for w in WindowTests.all_widgets(win) if isinstance(w, ttk.Button)], "its actions are links")
        toasts.close_all()

    def test_in_modernized_in_the_eg_style(self):
        from downstream import winapi
        from downstream.ui.widgets import ToastManager

        for name, shade in (("dark", "dark"), ("dark", "grey"), ("light", "dark")):
            theme = Theme(self.root, name, "modernized", shade=shade)
            theme.apply()
            c, px = theme.c, theme.px
            self.assertEqual(c["surface"], MODERNIZED_PALETTES[shade if name == "dark" else "light"]["surface"])
            toasts = ToastManager(self.root, theme)
            toasts.show("Download complete", "file.zip", "success",
                        actions=[("Open", lambda: None), ("Show in folder", lambda: None)])
            win = toasts.toasts[-1]
            self.pump()
            frame = win.winfo_children()[0]
            self.assertEqual(frame.cget("bg"), c["surface"], "in the window's colours")
            self.assertEqual(int(frame.cget("highlightthickness")), 0 if winapi.rounds_windows() else 1,
                             "Windows 11 draws its edge, round the corners it rounds")
            self.assertEqual(win.winfo_width(), px(ToastManager.WIDTH))
            labels = {str(w.cget("text")): w for w in WindowTests.all_widgets(win) if isinstance(w, tk.Label)}
            self.assertIn("Downstream", labels, "whose it is")
            self.assertEqual(labels["Download complete"].cget("font"), str(theme.fonts["bold"]))
            self.assertEqual(labels["file.zip"].cget("fg"), c["muted"])
            self.assertEqual(labels[theme.glyph("check")].cget("fg"), c["success"])
            buttons = [w for w in WindowTests.all_widgets(win) if isinstance(w, ttk.Button)]
            self.assertEqual([str(b.cget("text")) for b in buttons], ["Open", "Show in folder"])
            self.assertEqual({str(b.cget("style")) for b in buttons}, {"Surface.TButton"}, "rounded, on the panel")
            self.assertEqual(len({b.winfo_width() for b in buttons}), 1, "as wide as each other")
            self.assertEqual(sum(b.winfo_width() for b in buttons) + px(8), win.winfo_width() - 2 * px(16), "across the foot")
            toasts.close_all()


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class WindowTests(unittest.TestCase):
    """The main window in each look, and switching between them while it runs."""

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.home = Path(self.dir.name)
        self.env = mock.patch.dict(os.environ, {"DOWNSTREAM_HOME": str(self.home)})
        self.env.start()
        self.app = None
        # A window's remains must be cleared up by this thread: Tcl ends the program if another one does it, as Python's garbage
        # collection in the middle of a download thread's work would.
        gc.disable()

    def tearDown(self):
        self.quit()
        gc.collect()
        gc.enable()
        self.env.stop()
        for attempt in range(10):  # (Windows' taskbar or an antivirus can hold the window's icon file a moment longer)
            try:
                self.dir.cleanup()
                break
            except OSError:
                if attempt == 9:
                    raise
                time.sleep(0.2)

    def quit(self):
        app, self.app = self.app, None
        if app is not None:
            try:
                app.quit()
            except tk.TclError:
                pass

    def make(self, **settings):
        from downstream.engine import DownloadManager
        from downstream.ui.main_window import App

        self.quit()
        gc.collect()
        values = {"server_port": _free_port(), "download_dir": str(self.home / "dl"), "tray_icon": False,
                  "confirm_exit": False, "clipboard_monitor": False, "proxy_mode": "none",
                  "startup_animation": False,
                  "reduce_motion": "off",  # (whether or not Windows' own animations are on here)
                  "layout": "list",  # (the list with columns, which most of these look at; test_shelf has the other)
                  **settings}
        (self.home / "settings.json").write_text(json.dumps(values))
        s = Settings.load(self.home / "settings.json")
        manager = DownloadManager(s, self.home / "downloads.json")
        manager.load()
        manager.start()
        try:
            root = tk.Tk()
        except tk.TclError as e:
            manager.close()
            raise unittest.SkipTest(str(e))
        root.withdraw()
        self.app = App(root, s, self.home / "settings.json", manager)
        self.pump(0.1)
        return self.app

    def pump(self, seconds=0.0):
        root = self.app.root
        end = time.time() + seconds
        while True:
            root.update()
            if time.time() >= end:
                return
            time.sleep(0.005)

    def add_tasks(self, n=3):
        self.app.manager.stop_queue()  # they stay queued
        tasks = []
        for i in range(n):
            t = self.app.manager.create_task(f"http://127.0.0.1:9/file{i}.zip")
            self.app.manager.add(t, "queue")
            tasks.append(t)
        self.app.refresh()
        return tasks

    def test_switching_looks_keeps_the_view(self):
        from downstream.ui.widgets import SidebarItem

        app = self.make(look="modernized")
        tasks = self.add_tasks()
        app.set_filter("queued")
        app.tree.selection_set(tasks[1].id)
        app.search_var.set("file")
        self.pump(0.1)
        app.set_look("legacy")
        self.pump(0.1)
        self.assertIsNone(app.header)
        self.assertIsInstance(app.side_items["all"], SidebarItem)
        self.assertIsInstance(app.d_progress, ttk.Progressbar)
        self.assertIsInstance(app.d_folder, ttk.Button, "the legacy look keeps its ttk buttons")
        self.assertEqual(app.filter_key, "queued")
        self.assertEqual(app.search_var.get(), "file")
        self.assertEqual(app.tree.selection(), (tasks[1].id,))
        self.assertTrue(app.side_items["queued"].selected)
        self.assertEqual(json.loads((self.home / "settings.json").read_text())["look"], "legacy", "saved")
        for row in range(6):
            self.assertLessEqual(len(app.root.grid_slaves(row=row)), 1, "the old look's widgets are gone")

        app.set_theme("light")  # within legacy: recoloured in place, as before
        self.pump(0.05)
        self.assertEqual(app.theme.c, PALETTES["light"])

        app.set_look("modernized")
        self.pump(0.1)
        self.assertTrue(app.side_items["queued"].selected)
        self.assertEqual(app.tree.selection(), (tasks[1].id,))
        self.assertEqual(app.theme.c["bg"], MODERNIZED_PALETTES["light"]["bg"])

    def test_search_box_edge_reveals_too(self):
        app = self.make(look="modern")
        app.root.geometry("1100x640+80+60")
        self.pump(0.3)
        light = app.header.search_light
        self.assertIn(light, app.reveal.lights)
        self.assertFalse(light.glow, "the field covers the inside: no glow there")
        x0, y0, x1, y1 = light.box
        h = app.header
        app.reveal.pointer = (h.winfo_rootx() + x0 - 20, h.winfo_rooty() + (y0 + y1) // 2)  # just left of it
        app.reveal.redraw()
        self.assertTrue(light.lit)
        self.assertFalse(light._ring_img.transparency_get(0, (y1 - y0) // 2), "its near end lights up")
        self.assertTrue(light._ring_img.transparency_get(x1 - x0 - 1, (y1 - y0) // 2), "the far end doesn't")
        app.set_look("legacy")
        self.pump(0.1)
        self.assertIsNone(app.header, "nothing of it in the legacy look")

    def test_menu_bar_keys_survive_a_rebuild(self):
        app = self.make()
        app.set_look("legacy")
        app.set_look("modernized")
        self.pump(0.05)
        bound = app.root.bind("<Alt-f>")
        self.assertTrue(bound)
        self.assertEqual(bound.count("<lambda>"), 1, "one binding, for the live menu bar")

    def test_animations_off(self):
        app = self.make(animations=False, look="modern")
        self.assertFalse(app.clock.enabled)
        self.assertFalse(app.clock.running(app.header), "the header holds still")
        card = app.details
        self.assertFalse(app.clock.running((card, "round")), "and so does the cards' glint...")
        self.assertEqual(card._turn, 0.0)
        self.assertTrue(card._shown[0], "...resting along the top")
        tasks = self.add_tasks(1)
        app.tree.selection_set(tasks[0].id)
        app.update_details(force=True)
        app.set_filter("queued")
        self.assertEqual(app.side_items["all"].bar._sel_y, app.side_items["queued"].y, "no glide: it's there")
        app.set_animations(True)
        self.pump(0.1)
        self.assertTrue(app.clock.running(app.header))
        self.assertTrue(app.clock.running((app.details, "round")))

    def test_details_progress_states(self):
        from downstream.engine import Status

        app = self.make(look="modern")
        tasks = self.add_tasks(1)
        t = tasks[0]
        app.tree.selection_set(t.id)
        self.pump(0.05)
        bar = app.d_progress
        self.assertEqual(bar.state, "idle")
        self.assertTrue(app.d_open.instate(["disabled"]), "Open waits for the file to finish")
        t.status, t.size, t.downloaded = Status.PAUSED, 1000, 400
        app.update_details()
        self.assertEqual(bar.state, "paused")
        self.assertEqual(app.d_action.cget("text"), "Resume")
        self.pump(0.6)
        self.assertAlmostEqual(bar.shown, 0.4, places=3)
        self.assertFalse(app.clock.running((bar, "sweep")), "no light sweeps a paused download")

    def test_startup_animation(self):
        from downstream.ui.modern import Splash

        with mock.patch.object(Splash, "DURATION", 0.25), mock.patch.object(Splash, "FADE", 0.1):
            app = self.make(startup_animation=True, look="modern")
            self.assertIsNotNone(app.splash)
            self.assertEqual(float(app.root.attributes("-alpha")), 0.0, "the window waits, unseen")
            self.pump(1.2)
            self.assertIsNone(app.splash)
            self.assertEqual(float(app.root.attributes("-alpha")), 1.0)

    def test_anything_that_needs_the_window_ends_the_animation(self):
        app = self.make(startup_animation=True, look="modern")
        splash = app.splash
        self.assertIsNotNone(splash)
        app.bring_to_front()
        self.assertIsNone(app.splash)
        self.assertFalse(splash.win.winfo_exists())
        self.pump(1.2)
        self.assertEqual(float(app.root.attributes("-alpha")), 1.0)

    def test_version_and_about_page(self):
        from downstream import VERSION
        from downstream.ui import widgets

        app = self.make()
        shown = []
        real_show = widgets.Dialog.show

        def show(dialog, focus=None, wait=None):  # Settings waits for its window to close: not here
            shown.append(dialog)
            return real_show(dialog, focus, wait=False)

        for look in ("modernized", "legacy"):
            app.set_look(look)
            self.assertIn(VERSION, app.status_version.cget("text"), look)
            with mock.patch.object(widgets.Dialog, "show", show):
                app.status_version.event_generate("<Button-1>")
                self.pump(0.1)
            d = shown[-1]
            self.assertEqual(d.notebook.tab(d.notebook.select(), "text"), "About", "clicking it opens About")
            details = dict(d.about_details())
            self.assertEqual(details["Version"], VERSION)
            self.assertEqual(details["Settings and downloads"], str(self.home))
            with mock.patch.object(d, "clipboard_clear"), mock.patch.object(d, "clipboard_append") as put:
                d.about_copy.invoke()  # (not the real clipboard)
            copied = put.call_args[0][0]
            self.assertIn(f"Downstream: {VERSION}", copied)
            self.assertIn(str(self.home), copied)
            self.assertEqual(d.about_copy.cget("text"), "Copied")
            d.destroy()

    def test_preview_from_the_list(self):
        from downstream.engine import Status
        from downstream.engine.task import Segment

        app = self.make()
        t = self.add_tasks(1)[0]
        self.assertFalse(t.can_preview(), "not an archive")
        t.filename, t.category, t.size, t.status = "clip.mp4", "Video", 1_000_000, Status.PAUSED
        t.folder = str(self.home)
        t.segments = [Segment(0, 499_999, 200_000), Segment(500_000, 999_999)]
        with open(t.part_path, "wb") as f:
            f.write(b"\0" * 1_000_000)
        self.assertTrue(t.can_preview())
        app.refresh()
        app.tree.selection_set(t.id)
        with mock.patch("downstream.winapi.open_path") as opened:
            app.preview_selected()
        link = opened.call_args[0][0]
        self.assertTrue(os.path.samefile(link, t.part_path), "the partial file itself, under its own name")
        app.manager.set_sequential([t], True)
        self.assertTrue(t.sequential and not t.is_running, "a paused one just takes it up when it starts")
        app.manager.previews.tidy(force=True)
        self.assertFalse(os.path.exists(link))

    def test_queues_in_the_window(self):
        from downstream.ui import dialogs

        app = self.make()
        self.assertNotIn("queue:", app.side_items, "with just the main queue, no queue section")
        qd = app.queues_dialog()
        self.pump(0.1)
        self.assertEqual(qd.list.get_children(), ("main",))
        night = {"name": "Night", "max": 2, "sched_enabled": True, "start": "23:00", "stop": "06:00",
                 "days": [0, 1, 2, 3, 4]}
        with mock.patch.object(dialogs.QueueDialog, "show", lambda self, **kw: dict(night)):
            qd._add()
        self.pump(0.2)
        qid = app.settings.queues[0]["id"]
        self.assertIn(f"queue:{qid}", app.side_items, "the sidebar lists the queues now")
        self.assertIn("queue:", app.side_items, "the main one too")
        self.assertEqual(qd.list.item(qid, "values")[:3], ("Night", "2", "Mon–Fri, 11:00 PM – 6:00 AM"))
        tasks = self.add_tasks(2)  # (they stop the main queue)
        app.tree.selection_set(tasks[0].id)
        app.move_selected_to_queue(qid)
        app.set_filter(f"queue:{qid}")
        self.pump(0.1)
        self.assertEqual(app.tree.get_children(), (tasks[0].id,), "the queue's own downloads")
        d = dialogs.AddDialog(app, url="http://127.0.0.1:9/x.zip")
        self.pump(0.1)
        self.assertEqual(d.queue_choice.value(), qid, "a new download goes in the queue being looked at")
        d.destroy()
        app._update_statusbar()
        self.assertIn("Queues: 1 of 2 running", app.status_queue.cget("text"))
        qd.list.selection_set(qid)
        qd._toggle()
        self.assertEqual(qd.list.item(qid, "values")[3], "Stopped")
        with mock.patch.object(dialogs, "ask_yes_no", return_value=True):
            qd._remove()
        self.pump(0.2)
        self.assertEqual(app.settings.queues, [])
        self.assertNotIn(f"queue:{qid}", app.side_items)
        self.assertEqual(app.filter_key, "all", "back to everything, the queue being gone")
        self.assertEqual(tasks[0].queue, "", "its downloads are in the main queue")
        qd.destroy()

    def test_the_sidebar_scrolls_when_it_doesnt_fit(self):
        queues = [{"id": f"q{i}", "name": f"Queue {i}"} for i in range(4)]
        app = self.make(queues=queues, look="modern")
        app.root.geometry("1100x560+80+60")
        self.pump(0.4)
        bar = app.side_items["all"].bar
        self.assertGreater(bar.content_height, bar.winfo_height(), "more filters than fit")
        self.assertEqual(bar.yview()[0], 0.0)
        wheel = type("E", (), {"delta": -120, "x": 40, "y": 30})()
        for _ in range(10):
            bar._wheel(wheel)
        self.assertGreater(bar.yview()[0], 0.0, "the wheel scrolls them")
        self.assertAlmostEqual(bar.yview()[1], 1.0, places=2, msg="down to the last")
        last = bar.items["queue:q3"]
        bar._motion(type("E", (), {"x": 40, "y": int(last.y - bar.canvasy(0)) + 5})())
        self.assertIs(bar._hover, last, "the pointer finds the filter where it's drawn now")

    def test_statistics(self):
        import datetime as dt

        from downstream import winapi
        from downstream.engine import Status
        from downstream.ui import stats

        self.assertEqual(stats.nice_scale(900 * 1024 ** 2)[1:], ("MB", 500, [0, 500, 1000]))
        self.assertEqual(stats.nice_scale(3 * 1024 ** 3)[1:], ("GB", 1, [0, 1, 2, 3]))
        app = self.make()
        today = winapi.local_now().date()
        empty = app.stats_dialog()
        self.pump(0.1)
        self.assertIn("Nothing downloaded", " ".join(str(empty.canvas.itemcget(i, "text"))
                                                    for i in empty.canvas.find_all() if empty.canvas.type(i) == "text"))
        empty.destroy()
        app.manager.usage.add(today, 3 * 1024 ** 3, files=2)
        app.manager.usage.add(today - dt.timedelta(days=3), 512 * 1024 ** 2, files=1)
        app.manager.usage.add(today - dt.timedelta(days=40), 1024 ** 3, files=5)  # before the chart's 30 days
        t = self.add_tasks(1)[0]
        t.status, t.size, t.active_seconds = Status.COMPLETED, 4 * 1024 ** 2, 2.0
        d = app.stats_dialog()
        self.pump(0.2)
        self.assertEqual(d.tiles["Today"][0].cget("text"), "3.0 GB")
        self.assertEqual(d.tiles["Today"][1].cget("text"), "2 downloads")
        self.assertEqual(d.tiles["Last 7 days"][0].cget("text"), "3.5 GB")
        since = next(k for k in d.tiles if k.startswith("Since"))
        self.assertEqual(d.tiles[since][1].cget("text"), "8 downloads", "everything kept")
        self.assertEqual(sum(1 for _, _, items in d._bars if items), 2, "a bar for each day with downloads")
        x0, x1, _ = d._bars[-1]
        d._motion(type("E", (), {"x": (x0 + x1) // 2})())
        self.assertIn("3.0 GB · 2 downloads", d.canvas.itemcget(d._tip[1], "text"), "today's figures on hover")
        d._point(None)
        self.assertEqual(d.canvas.itemcget(d._tip[1], "state"), "hidden")
        d._toggle()
        self.assertEqual(len(d.table.get_children()), 30, "the same figures as a table")
        self.assertIn("1 finished", d.list_lines[0].cget("text"))
        self.assertIn("4.0 MB, at 2.0 MB/s on average", d.list_lines[1].cget("text"))
        self.assertIn("Most from: 127.0.0.1", d.list_lines[2].cget("text"))
        d.destroy()

    def test_limits_page_and_status_bar(self):
        from downstream.ui import dialogs

        self.assertEqual(dialogs.days_text([0, 1, 2, 3, 4]), "Mon–Fri")
        self.assertEqual(dialogs.days_text([0, 2, 4]), "Mon, Wed, Fri")
        self.assertEqual(dialogs.days_text([5, 6]), "Weekends")
        self.assertEqual(dialogs.days_text(list(range(7))), "Every day")
        app = self.make(clock="24")
        rule_window = dialogs.SpeedRuleDialog(app.root, app.theme, twelve=False)
        rule_window.start_var.set("22:00")
        rule_window.end_var.set("6am")
        rule_window.limit_var.set("Unlimited")
        rule_window._ok()
        self.assertEqual(rule_window.result, {"days": [0, 1, 2, 3, 4], "start": "22:00", "end": "06:00", "limit": 0})
        s = self.open_settings(app, "limits")
        self.assertEqual(s.notebook.tab("current", "text"), "Limits")
        with mock.patch.object(dialogs.SpeedRuleDialog, "show",
                               lambda self, **kw: {"days": [5, 6], "start": "09:00", "end": "18:00", "limit": 1048576}):
            s._add_rule()
        self.assertEqual(s.rules_list.item("0", "values"), ("Weekends", "09:00 – 18:00", "1.0 MB/s"))
        s.v["cap_enabled"].set(True)
        s.cap_var.set("20 GB")
        s.cap_period_var.set(dialogs.CAP_PERIODS["day"])
        s._save()
        self.pump(0.1)
        st = app.settings
        self.assertEqual((st.cap_enabled, st.cap_bytes, st.cap_period), (True, 20 * 1024 ** 3, "day"))
        self.assertEqual(st.speed_rules[0]["days"], [5, 6])
        st.speed_rules = [{"days": list(range(7)), "start": "00:00", "end": "00:00", "limit": 1048576}]  # all day
        self.pump(0.8)  # (the manager applies it on its next look)
        app._update_statusbar()
        text = app.status_limit.cget("text")
        self.assertIn("1.0 MB/s (by time of day)", text)
        self.assertIn("of 20.0 GB today", text)

    def test_grab_links_from_a_page(self):
        from downstream.ui import dialogs
        from tests.fake_server import FakeServer

        app = self.make()
        with FakeServer() as srv:
            srv.httpd.pages["/html/list"] = ('<a href="/file/10/a.zip">A</a><a href="/file/10/b.mp4">Bee</a>'
                                             '<img src="/file/10/c.png"><a href="/html/next">Next</a>')
            d = dialogs.GrabDialog(app, url=srv.url("/html/list"))
            deadline = time.time() + 8
            while not d._found and time.time() < deadline:
                self.pump(0.05)
            self.assertEqual({f.name for f in d._shown}, {"a.zip", "b.mp4", "c.png"}, "pages left out at first")
            self.assertIn("Found 3 files on 1 page", d.status.cget("text"))
            d.kind_vars["Images"].set(False)
            d._refill()
            self.assertEqual({f.name for f in d._shown}, {"a.zip", "b.mp4"})
            d.filter_var.set("bee")
            self.assertEqual([f.name for f in d._shown], ["b.mp4"], "by the link's words too")
            d.filter_var.set("")
            self.assertEqual(d.add_button.cget("text"), "Add 2…", "all shown, when none are picked")
            d.list.selection_set(d.list.get_children()[0])
            self.pump(0.05)
            self.assertEqual(d.add_button.cget("text"), "Add 1…")
            with mock.patch.object(app, "batch_dialog") as batch:
                d._add()
            self.assertEqual(batch.call_args.kwargs["items"], [{"url": srv.url("/file/10/a.zip"),
                                                                "referer": srv.url("/html/list")}])

    def test_what_a_download_does_when_done(self):
        from downstream.engine.task import WHEN_DONE
        from downstream.ui import dialogs

        app = self.make()
        t = self.add_tasks(1)[0]
        (self.home / "x.bin").write_bytes(b"1")
        t.folder, t.filename = str(self.home), "x.bin"
        with mock.patch("downstream.winapi.open_path") as opened:
            t.when_done = "open"
            app._when_done(t)
        opened.assert_called_once_with(t.path)
        with mock.patch("downstream.winapi.reveal_in_folder") as revealed:
            t.when_done = "folder"
            app._when_done(t)
        revealed.assert_called_once_with(t.path)
        with mock.patch("subprocess.Popen") as ran:
            t.when_done, t.when_done_target = "run", r"C:\Tools\viewer.exe"
            app._when_done(t)
        self.assertEqual(ran.call_args[0][0], [r"C:\Tools\viewer.exe", t.path], "the file as its own argument")
        d = dialogs.AddDialog(app, url="http://127.0.0.1:9/a.zip")
        self.pump(0.1)
        self.assertIn("disabled", d.when_done.entry.state(), "nothing to choose for “Nothing”")
        d.when_done.action_var.set(WHEN_DONE["run"])
        d.when_done._sync()
        self.assertNotIn("disabled", d.when_done.entry.state())
        self.assertIn("Choose the program", d.when_done.problem())
        d.when_done.action_var.set(WHEN_DONE["move"])
        d.when_done.target_var.set(str(self.home / "sorted"))
        self.assertIsNone(d.when_done.problem())
        self.assertEqual(d.when_done.values(), ("move", str(self.home / "sorted")))
        d.destroy()

    def test_saved_logins_in_the_add_window_and_settings(self):
        from downstream.ui import dialogs

        app = self.make()
        app.settings.remember_login("127.0.0.1", "bob", "hunter2")
        d = dialogs.AddDialog(app, url="http://127.0.0.1:9/file.zip")
        self.pump(0.3)
        self.assertEqual((d.user_var.get(), d.pass_var.get()), ("bob", "hunter2"), "filled in from the saved login")
        self.assertIn("saved login for 127.0.0.1", d.login_note.cget("text"))
        d.url_var.set("http://localhost:9/file.zip")
        self.pump(0.8)
        self.assertEqual((d.user_var.get(), d.pass_var.get()), ("", ""), "another site: emptied again")
        d.user_var.set("me")
        d.url_var.set("http://127.0.0.1:9/other.zip")
        self.pump(0.8)
        self.assertEqual(d.user_var.get(), "me", "what you type yourself stays")
        d.destroy()
        d = dialogs.AddDialog(app, url="http://localhost:9/f.zip")
        self.pump(0.2)
        d.user_var.set("zed")
        d.pass_var.set("pw")
        d.remember_var.set(True)
        d._submit("paused")
        self.assertEqual(app.settings.login_for("http://localhost/x")["user"], "zed", "remembered")

        s = self.open_settings(app, "logins")
        self.assertEqual(s.notebook.tab("current", "text"), "Sites and logins")
        self.assertEqual(set(s.logins_list.get_children()), {"127.0.0.1", "localhost"})
        with mock.patch.object(dialogs.LoginDialog, "show", lambda self, **kw: ("files.example.com", "amy", "x", False, "")):
            s._add_login()
        s.logins_list.selection_set("127.0.0.1")
        s._remove_login()
        self.assertEqual(set(s.logins_list.get_children()), {"files.example.com", "localhost"})
        self.assertIsNotNone(app.settings.login_for("http://127.0.0.1/"), "nothing changes until Save")
        s._save()
        self.pump(0.1)
        self.assertEqual([e["site"] for e in app.settings.site_logins], ["files.example.com", "localhost"])

    def test_the_browser_extension_is_out_for_now(self):
        import urllib.error
        import urllib.request

        from downstream.integration import BROWSER_EXTENSION
        from downstream.integration.server import CLIENT_HEADER

        self.assertFalse(BROWSER_EXTENSION, "work in progress: see ROADMAP.md")
        app = self.make()
        self.assertFalse((self.home / "browser_extension").exists(), "no copy of the extension to load")
        self.assertIsNone(app.status_server, "nothing about browsers in the status bar")
        self.assertIsNone(app.contacts)
        d = self.open_settings(app, "browser")
        self.assertEqual(d.page_title.cget("text"), "Browser")
        words = " ".join(str(_text(w)) for w in self.all_widgets(d))
        self.assertIn("Aria2 Explorer", words, "the page is about extensions made for aria2")
        for own in ("Extension folder", "Your browsers", "Developer mode"):
            self.assertNotIn(own, words, "nothing of Downstream's own extension")
        self.assertIn("server_port", d.v, "the local port is still there (under Connection)")
        d.destroy()
        port = app.server.port

        def ask(client):
            req = urllib.request.Request(f"http://127.0.0.1:{port}/ping", headers={CLIENT_HEADER: client})
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            try:
                with opener.open(req, timeout=3) as r:
                    return r.status
            except urllib.error.HTTPError as e:
                return e.code

        self.assertEqual(ask("extension"), 403, "an extension still loaded in a browser is turned away...")
        self.assertEqual(ask("cli"), 200, "...but a second launch can still hand its links over")

    def open_settings(self, app, tab):
        from downstream.ui import widgets
        from downstream.ui.dialogs import SettingsDialog

        real_show = widgets.Dialog.show
        with mock.patch.object(widgets.Dialog, "show", lambda d, focus=None, wait=None: real_show(d, focus, False)):
            d = SettingsDialog(app, tab)
        self.pump(0.1)
        return d

    def test_scheduler_on_a_12_hour_clock(self):
        from downstream import winapi

        app = self.make(sched_start="14:30", sched_stop="", clock="12")
        d = self.open_settings(app, "scheduler")
        text_var, ampm_var, half = d.sched_vars["start"]
        self.assertEqual((text_var.get(), ampm_var.get()), ("2:30", "PM"))
        self.assertTrue(half.winfo_ismapped(), "AM/PM beside the time")
        self.assertIn("Your computer's clock says", d.clock_note.cget("text"))
        self.assertIn(winapi.time_zone()[0], d.clock_note.cget("text"), "with its time zone")
        d.clock_var.set(d.clock_labels["24"])
        self.pump(0.05)
        self.assertEqual(text_var.get(), "14:30", "the typed time follows the clock chosen")
        self.assertFalse(half.winfo_ismapped())
        d.clock_var.set(d.clock_labels["12"])
        text_var.set("7:05")
        ampm_var.set("AM")
        d.sched_vars["stop"][0].set("11:30 pm")
        d._save()
        self.pump(0.05)
        s = app.settings
        self.assertEqual((s.clock, s.sched_start, s.sched_stop), ("12", "07:05", "23:30"), "kept as 24-hour")
        self.assertEqual(json.loads((self.home / "settings.json").read_text())["clock"], "12")

    def test_the_window_in_another_language(self):
        """The window's own text goes through the translations: in the made-up test language all of it changes,
        and English comes back as it was."""
        from downstream import i18n

        def translated(text):
            return text.startswith("[") and text.endswith("]")

        for look in ("modernized", "legacy"):
            with self.subTest(look):
                i18n.set_language("pseudo")
                self.addCleanup(i18n.set_language, "en")
                app = self.make(look=look)
                task = self.add_tasks(1)[0]
                titles = app.main_menu.titles
                self.assertTrue(all(translated(t) for t in titles), titles)
                self.assertIn("<Alt-f>", app.main_menu._keys, "Alt+F still opens the File menu")
                heads = [app.tree.heading(c, "text").strip() for c in ("#0", "size", "progress", "status", "added")]
                self.assertTrue(all(translated(h) for h in heads), heads)
                side = [e.label.cget("text") for e in app.side_items.values()]
                captions = [b.caption.cget("text") for b in app.buttons.values()]
                self.assertTrue(all(translated(t) for t in side + captions), side + captions)
                self.assertTrue(translated(app.status_text(task)))
                self.assertTrue(translated(app.status_left.cget("text").split("·")[0].strip()))
                menu = app.theme.make_menu(app.root)
                app._menu_downloads(menu)
                labels = [e["label"] for e in menu.entries if e["type"] != "separator"]
                self.assertTrue(all(translated(t) for t in labels), labels)
                try:
                    app.quit()
                except tk.TclError:  # (as in tearDown)
                    pass
                self.app = None
                i18n.set_language("en")
        app = self.make()
        self.assertEqual(app.main_menu.titles[0], "File")
        self.assertEqual(app.tree.heading("size", "text"), "Size")

    def test_choosing_a_language(self):
        from downstream import i18n

        self.addCleanup(i18n.set_language, "en")
        app = self.make()
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(i18n, "LOCALES", Path(folder)):
            d = self.open_settings(app, "general")
            self.assertIsNone(d.language_var, "no choice while English is all there is")
            d.destroy()
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(i18n, "LOCALES", Path(folder)):
            (Path(folder) / "de.json").write_text(json.dumps({"name": "Deutsch", "strings": {}}), encoding="utf-8")
            d = self.open_settings(app, "general")
            self.assertEqual(d.language_var.get(), "Same as Windows")
            d.language_var.set("Deutsch")
            d._save()
            self.pump(0.05)
        self.assertEqual(app.settings.language, "de")
        self.assertEqual(json.loads((self.home / "settings.json").read_text())["language"], "de")

    def test_checking_for_updates(self):
        from downstream import VERSION, updates
        from downstream.ui import dialogs

        def settle(d, done):
            end = time.time() + 5
            while not done() and time.time() < end:
                self.pump(0.02)
            self.assertTrue(done(), d.update_status.cget("text"))

        app = self.make()
        newer = updates.Release(version="99.0.0", page="https://github.com/x/downstream/releases/tag/v99.0.0",
                                notes="## New\n- **Faster**", published="2026-11-26T12:00:00Z")
        with mock.patch.object(updates, "latest", return_value=newer):
            d = self.open_settings(app, "updates")  # (Help > Check for updates: it looks at once)
            settle(d, lambda: d._update_state == "found")
        self.assertIn("99.0.0 is available, released November 26, 2026", d.update_status.cget("text"))
        self.assertEqual(d.update_notes.cget("text"), "New\n• Faster")
        self.assertEqual(d.update_button.cget("text"), "Update and restart", "from the source code too (through Setup)")
        self.assertEqual(d.update_page.winfo_manager(), "pack", "and What's new, beside it")
        with mock.patch.object(dialogs.webbrowser, "open") as opened, mock.patch.object(d, "_download_update") as get:
            d.update_button.invoke()
        get.assert_called_once_with()
        opened.assert_not_called()  # (it's fetched and installed, not left to the release page)
        with mock.patch.object(updates, "can_install", return_value=False):  # (where it can't be: not on Windows)
            d._set_update("found", "Downstream 99.0.0 is available.")
            self.assertEqual(d.update_button.cget("text"), "Open the download page")
            with mock.patch.object(dialogs.webbrowser, "open") as opened:
                d.update_button.invoke()
            opened.assert_called_once_with(newer.page)
        self.assertEqual(app.settings.update_seen, "99.0.0")
        self.assertGreater(app.settings.update_checked, 0)
        d.destroy()

        same = updates.Release(version=VERSION, page="", notes="", published="")
        with mock.patch.object(updates, "latest", return_value=same):
            d = self.open_settings(app, "updates")
            settle(d, lambda: d._update_checked and d._update_state == "idle")
        self.assertEqual(d.update_status.cget("text"), "You have the latest version.")
        self.assertEqual(d.update_button.cget("text"), "Check again")
        d.destroy()

        with mock.patch.object(updates, "latest", side_effect=updates.UpdateError("Couldn't reach GitHub: offline")):
            d = self.open_settings(app, "general")
            self.assertEqual(d.update_button.cget("text"), "Check for updates", "nothing checked until asked")
            d.update_button.invoke()
            settle(d, lambda: d._update_state == "idle")
        self.assertEqual(d.update_status.cget("text"), "Couldn't reach GitHub: offline")
        self.assertTrue(str(d.update_status.cget("style")).endswith("Warning.TLabel"), "(on its card, in Modernized)")
        self.assertTrue(d.v["check_updates"].get(), "on by default")
        d.v["check_updates"].set(False)
        d._save()
        self.pump(0.05)
        self.assertFalse(app.settings.check_updates)

    def test_quitting_from_the_tray_menu(self):
        app = self.make()
        real_quit = app.quit

        def quit():
            try:
                real_quit()
            except tk.TclError:  # (a quirk of many windows in one test run, as in tearDown)
                pass

        app._api_request("tray", {"command": "quit"})
        with mock.patch.object(app, "quit", quit), self.assertNoLogs("downstream.ui.main_window", "ERROR"):
            app._poll()  # (it used to go on refreshing the window it had just closed)
        self.assertTrue(app._quitting)
        self.app = None

    def check_quit(self, app):
        """Quitting ends mainloop and takes the window down, whatever is open."""
        root = app.root
        with self.assertNoLogs("downstream.ui.main_window", "ERROR"):
            app.quit()
        with self.assertRaises(tk.TclError, msg="the window is gone"):
            root.winfo_exists()
        self.app = None

    def test_quitting_while_a_notification_shows(self):
        app = self.make()
        app.toasts.show("Download complete", "file.zip", "success")
        self.pump(0.2)
        self.check_quit(app)

    def test_quitting_with_dialogs_open(self):
        app = self.make()
        d = self.open_settings(app, "general")
        d.after(60_000, lambda: None)
        d.update_button.after(60_000, lambda: None)
        self.pump(0.1)
        self.check_quit(app)

    def test_quitting_from_a_dialog(self):
        """As an update does: from a timer of the Settings window's own."""
        app = self.make()
        root, d = app.root, self.open_settings(app, "general")
        d.after(30, app.quit)
        end = time.time() + 5
        while not app._quitting and time.time() < end:
            root.update()
            time.sleep(0.01)
        with self.assertRaises(tk.TclError):
            root.winfo_exists()
        self.app = None

    def test_closing_settings_stops_an_update(self):
        app = self.make()
        d = self.open_settings(app, "general")
        stop = d._update_stop
        self.assertFalse(stop.is_set())
        d.destroy()
        self.assertTrue(stop.is_set())

    def test_settings_pages(self):
        """The same pages, in the same places, in both looks."""
        for look in ("modernized", "legacy"):
            with self.subTest(look):
                app = self.make(look=look)
                d = self.open_settings(app, "general")
                labels = [d.notebook.tab(t, "text") for t in d.notebook.tabs()]
                self.assertEqual(labels, ["General", "Downloads", "Automatic", "Appearance", "Window", "Accessibility", "Connection", "Limits",
                                          "Privacy", "Sites and logins", "Browser", "Scheduler", "Advanced", "Updates", "About"])
                self.assertEqual(list(d.nav.items), [label.lower().replace("sites and ", "") for label in labels],
                                 "listed down the side")
                self.assertEqual(str(d.notebook.cget("style")), "Bare.TNotebook")
                d.notebook.select(6)
                self.pump(0.5)
                self.assertEqual((d.nav.current, d.page_title.cget("text")), ("connection", "Connection"))
                d.nav.on_select("about")
                self.pump(0.5)
                self.assertEqual((d.notebook.index("current"), d.nav.current), (14, "about"))
                # every page is all there: nothing cut off by the window's size
                room = d.notebook.winfo_height(), d.notebook.winfo_width()
                for i, label in enumerate(labels):
                    page = d.nametowidget(d.notebook.tabs()[i])
                    with self.subTest(label):
                        self.assertLessEqual(page.winfo_reqheight(), room[0])
                        self.assertLessEqual(page.winfo_reqwidth(), room[1])
                self.assertLessEqual(d.winfo_reqheight() / app.theme.scale, 640, "it fits a small laptop")
                # settings that only mean something with another on
                box = next(w for w in self.all_widgets(d) if isinstance(w, ttk.Checkbutton)
                           and w.cget("text") == "Then delete the archive")
                self.assertTrue(box.instate(["disabled"]))
                d.v["auto_extract"].set(True)
                self.assertFalse(box.instate(["disabled"]))
                d.v["auto_extract"].set(False)
                # what was saved is what was shown, page by page
                d.v["max_retries"].set("5")
                d.v["sound"].set(False)
                d.exists_var.set("Overwrite it")
                d._save()
                self.pump(0.05)
                s = app.settings
                self.assertEqual((s.max_retries, s.sound, s.on_exists, s.theme, s.look),
                                 (5, False, "overwrite", "dark", look))
                app.quit()
                self.app = None

    def test_the_looks_share_their_layouts(self):
        """The words of each window, in reading order: the legacy look's are Modernized's (the two differ in style, not
        in what's where)."""
        from downstream.ui import dialogs, stats, widgets

        app = self.make()
        task = self.add_tasks(1)[0]
        real_show = widgets.Dialog.show

        def words(d):
            found = []
            for w in self.all_widgets(d):
                if w.winfo_ismapped() and w.winfo_class() in ("TLabel", "TButton", "TCheckbutton", "TRadiobutton", "Canvas"):
                    text = str(_text(w))
                    if text:
                        found.append((round(w.winfo_rooty() / 14), w.winfo_rootx(), text))
            return [text for _, _, text in sorted(found)]

        makers = {
            "add": lambda: dialogs.AddDialog(app, url="http://127.0.0.1:9/a.zip"),
            "batch": lambda: dialogs.BatchDialog(app, text="http://127.0.0.1:9/a.zip"),
            "properties": lambda: dialogs.PropertiesDialog(app, task),
            "queues": lambda: dialogs.QueuesDialog(app),
            "grab": lambda: dialogs.GrabDialog(app),
            "statistics": lambda: stats.StatsDialog(app),
            "settings": lambda: dialogs.SettingsDialog(app, "downloads"),
        }
        seen = {}
        for look in ("modernized", "legacy"):
            app.set_look(look)
            with mock.patch.object(widgets.Dialog, "show", lambda d, focus=None, wait=None: real_show(d, focus, False)):
                for name, make in makers.items():
                    d = make()
                    if name == "add":
                        d._toggle_adv()
                    self.pump(0.25)
                    texts = words(d)
                    seen[look, name] = sorted(texts), [t for t in texts if t in (
                        "Download now", "Add to queue", "Add 1", "Save", "Add…", "Select all", "Cancel", "Close")]
                    self.assertLessEqual(d.winfo_reqheight() / app.theme.scale, 690, f"{name} fits a small screen")
                    d.destroy()
            seen[look, "main"] = ([app.tree.heading(c, "text") for c in ("#0", "size", "progress", "status", "added")],
                                  [str(b.cget("text")) for b in (app.d_open, app.d_folder, app.d_hashes, app.d_action)])
            app.sort_by("size")
            self.assertEqual(app.tree.heading("status", "text"), seen[look, "main"][0][3], "sorting keeps the titles")
            app.set_sort(None)
            row = app.tree.item(task.id)
            seen[look, "row"] = (row["text"], [str(v) for v in row["values"]])
        own = {"Moving gradients and effects"}
        for name in (*makers, "main", "row"):
            with self.subTest(name):
                modernized, legacy = seen["modernized", name], seen["legacy", name]
                self.assertEqual([t for t in modernized[0] if t not in own], [t for t in legacy[0] if t not in own])
                self.assertEqual(modernized[1], legacy[1], "its buttons in the same order")

    def test_read_only_fields_have_no_pale_corners(self):
        app = self.make()
        style = ttk.Style(app.root)
        for look in ("modernized", "legacy"):
            for theme in ("dark", "light"):
                app.set_look(look)
                app.set_theme(theme)
                for state in ("readonly", "disabled"):
                    self.assertEqual(str(style.lookup("TEntry", "background", [state])), app.theme.c["bg"],
                                     f"{look}, {theme}, {state}: the toolkit's own is light grey, whatever the theme")

    def rpc(self, app, *params, method="aria2.addUri", secret=None):
        """A call from a browser's extension, over the network."""
        import http.client

        secret = app.aria2_secret() if secret is None else secret
        conn = http.client.HTTPConnection("127.0.0.1", app.server.port, timeout=5)
        conn.request("POST", "/jsonrpc", json.dumps({"jsonrpc": "2.0", "id": 1, "method": method,
                                                     "params": [f"token:{secret}", *params]}),
                     {"Content-Type": "application/json", "Origin": "chrome-extension://abc"})
        answer = json.loads(conn.getresponse().read())
        conn.close()
        return answer

    def test_a_download_from_an_extension(self):
        from downstream.integration import aria2
        from downstream.ui.dialogs import AddDialog

        app = self.make(aria2_enabled=True, aria2_salt="ab" * 16, browser_show_dialog=False)
        app.manager.stop_queue()
        url = "http://127.0.0.1:9/files/a%20b.zip"
        options = {"header": ["Cookie: sid=1", "User-Agent: TestBrowser/1"], "referer": "http://127.0.0.1:9/page",
                   "out": "a b.zip"}
        gid = self.rpc(app, [url], options)["result"]
        with mock.patch.object(app.toasts, "show") as said:
            app._drain_api()
        self.assertEqual(said.call_args[0][:2], ("Download added", "a b.zip"))
        task = app.manager.tasks[-1]
        self.assertEqual((task.url, task.filename, task.cookies, task.referer, task.headers),
                         (url, "a b.zip", "sid=1", "http://127.0.0.1:9/page", {"User-Agent": "TestBrowser/1"}))
        creds = task.credentials()
        self.assertEqual(creds.headers.get("User-Agent"), "TestBrowser/1", "for the download's own site only")
        self.assertIn(self.rpc(app, gid, method="aria2.tellStatus")["result"]["status"], ("active", "waiting", "error"))
        self.assertEqual(self.rpc(app, method="aria2.getGlobalStat")["result"]["numWaiting"].isdigit(), True)
        # with the Add window for each
        app.settings.browser_show_dialog = True
        self.rpc(app, [url], options)
        app._drain_api()
        self.pump(0.1)
        d = next(w for w in app.root.winfo_children() if isinstance(w, AddDialog))
        self.assertEqual((d.url_var.get(), d.cookies_var.get(), d.headers_text.get(), d.name_var.get()),
                         (url, "sid=1", "User-Agent: TestBrowser/1", "a b.zip"))
        d.destroy()
        # refused: the wrong secret, the old secret, and turned off
        before = app.aria2_secret()
        self.assertEqual(self.rpc(app, [url], secret="nope")["error"]["message"], "Unauthorized")
        app.new_aria2_secret()
        self.assertNotEqual(app.aria2_secret(), before)
        self.assertEqual(self.rpc(app, [url], secret=before)["error"]["message"], "Unauthorized")
        app.settings.aria2_enabled = False
        self.assertIn("isn't taking downloads", self.rpc(app, [url])["error"]["message"])
        self.assertTrue(app.ui_queue.empty())
        saved = (self.home / "settings.json").read_text()
        self.assertNotIn(app.aria2_secret(), saved, "the secret itself is in no file")
        self.assertNotIn(before, saved)
        self.assertRegex(json.loads(saved)["aria2_salt"], "^[0-9a-f]{32}$")
        self.assertNotIn(app.aria2_secret(), (self.home / "pairing.key").read_text())

    def test_the_browser_page(self):
        from downstream.ui import dialogs

        for look in ("modernized", "legacy"):
            with self.subTest(look):
                app = self.make(look=look)
                d = self.open_settings(app, "browser")
                self.assertEqual(d.rpc_url.get(), f"http://localhost:{app.server.port}/jsonrpc")
                self.assertEqual(d.rpc_secret.get(), app.aria2_secret())
                self.assertEqual(len(d.rpc_secret.get()), 40)
                self.assertTrue(d.try_button.instate(["disabled"]), "nothing to try while it's off")
                self.assertIn("isn't taking", self.rpc(app, ["http://127.0.0.1:9/x"])["error"]["message"])
                d.catcher_on.set(True)
                self.assertFalse(d.try_button.instate(["disabled"]))
                now = time.time
                with mock.patch.object(dialogs.webbrowser, "open") as opened:
                    d.try_button.invoke()
                link = opened.call_args[0][0]
                self.assertIn("Waiting for the browser", d._catcher_news(now())[0])
                import urllib.request
                urllib.request.urlopen(link, timeout=5).read()
                self.assertIn("Waiting for the extension", d._catcher_news(now())[0])
                self.assertEqual(d._catcher_news(now() + 20)[1], "Warning.TLabel", "the browser kept it")
                self.rpc(app, [link], secret="wrong")
                self.assertIn("wrong secret", d._catcher_news(now())[0])
                self.assertIn("result", self.rpc(app, [link]), "it works before Settings is saved")
                news, style = d._catcher_news(now())
                self.assertEqual(style, "Success.TLabel")
                self.assertIn("It works", news)
                self.assertTrue(app.ui_queue.empty(), "the test isn't added")
                with mock.patch.object(dialogs, "ask_yes_no", return_value=True):
                    old = d.rpc_secret.get()
                    d._new_secret()
                self.assertNotEqual(d.rpc_secret.get(), old)
                self.assertEqual(self.rpc(app, [link], secret=old)["error"]["message"], "Unauthorized")
                d.destroy()
                self.assertIn("isn't taking", self.rpc(app, ["http://127.0.0.1:9/x"])["error"]["message"],
                              "closed without saving: still off")
                d = self.open_settings(app, "browser")
                d.catcher_on.set(True)
                d._save()
                self.pump(0.05)
                self.assertTrue(app.settings.aria2_enabled)
                self.assertIn("result", self.rpc(app, method="aria2.getVersion"))
                app.quit()
                self.app = None

    def test_a_long_path_on_one_line(self):
        app = self.make()
        d = self.open_settings(app, "about")
        path = "C:\\Users\\Sam\\" + "\\".join(f"a folder number {i}" for i in range(9)) + "\\downstream.log"
        shown = d._shortened(path, 300)
        self.assertLessEqual(app.theme.fonts["base"].measure(shown), 300)
        start, end = shown.split("\\…")
        self.assertTrue(path.startswith(start) and path.endswith(end), f"its own start and end: {shown}")
        self.assertEqual(d._shortened("C:\\Users\\Sam", 300), "C:\\Users\\Sam")
        d.destroy()

    def test_the_order_of_buttons(self):
        app = self.make()
        for look, order in (("modernized", ["Save", "Cancel"]), ("legacy", ["Save", "Cancel"])):
            app.set_look(look)
            d = self.open_settings(app, "general")
            row = next(w for w in self.all_widgets(d) if getattr(w, "cget", None) and w.winfo_class() in (
                "Canvas", "TButton") and _text(w) == "Save").master
            shown = sorted((w for w in row.pack_slaves() if _text(w)), key=lambda w: w.winfo_x())
            with self.subTest(look):
                self.assertEqual([_text(w) for w in shown], order)
            d.destroy()

    def test_text_too_long_for_its_column(self):
        app = self.make()
        long = "a-very-long-name-" * 10 + ".zip"
        task = app.manager.create_task("http://127.0.0.1:9/x", filename=long)
        app.manager.stop_queue()
        app.manager.add(task, "queue")
        app.refresh()
        shown = app.tree.item(task.id, "text")
        self.assertTrue(shown.endswith("…"), shown)
        self.assertLessEqual(app.theme.fonts["base"].measure(shown), app.tree.column("#0", "width"))
        app.tree.column("#0", width=2600)
        app.refresh()
        self.assertEqual(app.tree.item(task.id, "text"), long, "the whole of it once there's room")
        app.set_look("legacy")
        app.tree.column("#0", width=200)
        app.refresh()
        self.assertTrue(app.tree.item(task.id, "text").endswith("…"), "in either look")

    def test_each_look_keeps_its_column_widths(self):
        app = self.make(column_widths={"size": 133})
        self.assertNotEqual(app.tree.column("size", "width"), 133, "Modernized has its own")
        app.tree.column("size", width=177)
        app.set_look("legacy")
        self.assertEqual(app.tree.column("size", "width"), 133)
        app.set_look("modernized")
        self.assertEqual(app.tree.column("size", "width"), 177)

    def test_empty_lists_say_what_to_do(self):
        app = self.make()
        clicked = []
        app.add_dialog = lambda *a, **k: clicked.append("add")
        app._rebuild()
        app.refresh()
        self.pump(0.1)
        self.assertEqual(app.empty_title.cget("text"), "No downloads yet")
        app.empty_button.invoke()
        self.assertEqual(clicked, ["add"])
        self.add_tasks(1)
        app.refresh()
        self.pump(0.05)
        self.assertFalse(app.empty_box.winfo_ismapped())
        app.search_var.set("nothing like this")
        self.pump(0.05)
        self.assertEqual(app.empty_title.cget("text"), "No downloads match your search")
        app.empty_button.invoke()
        self.assertEqual(app.search_var.get(), "")
        app.set_filter("failed")
        self.pump(0.05)
        self.assertEqual(app.empty_button.cget("text"), "Show all downloads")
        app.empty_button.invoke()
        self.assertEqual(app.filter_key, "all")

    def test_a_new_version_is_announced_once(self):
        from downstream import updates

        app = self.make()
        newer = updates.Release(version="99.0.0", page="", notes="", published="")
        labels = []

        class Recorder:
            def add_command(self, label, command=None, **kw):
                labels.append(label)

            def add_separator(self):
                pass

        app._menu_help(Recorder())
        self.assertIn("Check for updates…", labels)
        with mock.patch.object(app.toasts, "show") as shown:
            app._api_request("update", newer)
            app._drain_api()
            app._api_request("update", newer)
            app._drain_api()
        self.assertEqual(shown.call_count, 1, "once, however often it's checked")
        self.assertEqual(shown.call_args[0][0], "Downstream 99.0.0 is available")
        saved = json.loads((self.home / "settings.json").read_text())
        self.assertEqual(saved["update_seen"], "99.0.0")
        self.assertGreater(saved["update_checked"], 0)

    def test_scheduler_refuses_a_time_it_cannot_read(self):
        from downstream.ui import dialogs

        app = self.make(clock="24")
        d = self.open_settings(app, "scheduler")
        d.sched_vars["start"][0].set("25:99")
        with mock.patch.object(dialogs, "show_message") as said:
            d._save()
        self.assertIn("02:00 or 23:30", said.call_args[0][3])
        self.assertTrue(d.winfo_exists(), "Settings stays open to fix it")
        d.destroy()

    def test_dialog_buttons_reveal_in_the_modern_look_only(self):
        from downstream.ui.modern import RevealButton

        app = self.make(look="modern")
        d = self.open_settings(app, "general")
        d.build_all()  # (Browse… is on Downloads: the pages after the one opened are filled a moment later)
        buttons = [w for w in self.all_widgets(d) if isinstance(w, RevealButton)]
        self.assertTrue({"Save", "Cancel", "Browse…"} <= {b.cget("text") for b in buttons})
        self.assertTrue(all(b.light in d.reveal.lights for b in buttons), "each lights up near the pointer")
        save = next(b for b in buttons if b.cget("text") == "Save")
        self.assertTrue(save.accent)
        d.destroy()
        app.set_look("legacy")
        d = self.open_settings(app, "general")
        self.assertIsNone(d.reveal)
        self.assertFalse(any(isinstance(w, RevealButton) for w in self.all_widgets(d)), "legacy: ttk buttons")
        self.assertTrue(any(isinstance(w, ttk.Button) and w.cget("text") == "Save" for w in self.all_widgets(d)))
        d.destroy()

    @staticmethod
    def all_widgets(w):
        out = [w]
        for child in w.winfo_children():
            out += WindowTests.all_widgets(child)
        return out

    def test_the_list_stands_on_cards(self):
        from downstream.ui.modern import Card

        app = self.make(look="modern")
        app.root.geometry("1100x700+80+60")
        self.pump(0.3)
        self.assertIsInstance(app.details, Card, "the details pane is a card")
        card = app.tree.master.master
        self.assertIsInstance(card, Card, "and so is the list")
        ml, mt, mr, mb = card.margins
        self.assertEqual(app.tree.master.winfo_x(), ml + card.inset, "laid inside the card's edge")
        self.assertEqual(app.tree.master.winfo_width(), card.winfo_width() - ml - mr - 2 * card.inset)
        cl, ct, cr, cb = card._cuts
        self.assertEqual(card.coords(card._corner_items[3]), [card.winfo_width() - cr, card.winfo_height() - cb],
                         "its far corner is in the far corner")
        self.assertEqual(card._edges[0].width(), card.winfo_width() - cl - cr, "its top edge spans between them")
        self.assertEqual(card.itemcget(card._part_items[0], "state"), "normal", "and catches the light")
        self.assertTrue(app.empty_box.winfo_ismapped(), "an empty list isn't just blank")
        self.assertEqual(app.empty_button.cget("text"), "Add a download", "it says what to do, with a button for it")
        tasks = self.add_tasks(2)
        self.pump(0.1)
        plain = app.tree.item(tasks[0].id, "image")
        app.tree.selection_set(tasks[0].id)
        self.pump(0.05)
        marked = app.tree.item(tasks[0].id, "image")
        self.assertNotEqual(marked, plain, "a selected row is marked")
        app.tree.selection_set(tasks[1].id)
        self.pump(0.05)
        self.assertEqual(app.tree.item(tasks[0].id, "image"), plain, "and unmarked when it isn't")
        app.tree.selection_set(())
        self.pump(0.05)
        self.assertEqual(app.d_empty.cget("text").strip(), "2 downloads in your list. Select one to see its details.")
        app.manager.remove([tasks[1]])
        app.refresh()
        self.assertEqual(app.d_empty.cget("text").strip(), "1 download in your list. Select one to see its details.",
                         "one download, not one downloads")
        app.set_look("legacy")
        self.pump(0.1)
        self.assertNotIsInstance(app.details, Card, "the legacy look stays flat")
        self.assertIsInstance(app.empty_button, ttk.Button, "an empty list's button is the look's own")
        before = app.tree.item(tasks[0].id, "image")
        app.tree.selection_set(tasks[0].id)
        self.pump(0.05)
        self.assertEqual(app.tree.item(tasks[0].id, "image"), before, "and unmarked")

    def test_the_cards_light_goes_round_and_lights_up(self):
        from downstream.engine import Status

        app = self.make(look="modern")
        app.root.geometry("1100x700+80+60")
        self.pump(0.3)
        lst, card = app.cards
        self.assertIs(card, app.details)
        start = card._turn
        self.pump(0.4)
        self.assertNotEqual(card._turn, start, "the glint travels round")
        self.assertFalse(card.lit)
        lst._turn = 0.0
        lst._show()
        self.assertEqual(lst._shown, [True, False, False, True],
                         "resting, the glint is on the top (and reaches round to the left): the rest is dark")
        self.assertEqual(min(card._built["chans"][3]), 0, "idle, the edge is dark away from the glint")
        tasks = self.add_tasks(2)
        tasks[0].status = Status.DOWNLOADING
        app.refresh()
        self.assertTrue(card.lit and lst.lit, "a download running lights both cards up")
        self.pump(card.LIGHT_MS / 1000 + 0.3)
        self.assertEqual(card._level, 1.0)
        self.assertEqual(card._built["step"], card.LEVELS)
        self.assertEqual(card._shown, [True] * 4, "the whole edge, all round")
        self.assertGreater(min(card._built["chans"][3]), 100, "lit all round")
        r, out = card.radius, card._out
        deep = len(card._across) - out
        bottom = card._parts[2]
        base = tuple(card._bases[2][deep - 1])  # the edge line's own colour, along the bottom
        self.assertNotEqual(tuple(bottom.get(card._bend_size + 40, r - 1)), base, "in the gradient's colours")
        turn = card._turn
        self.pump(0.2)
        self.assertNotEqual(card._turn, turn, "still going round")
        tasks[0].status = Status.QUEUED
        app.refresh()
        self.assertFalse(card.lit)
        self.pump(card.LIGHT_MS / 1000 + 0.3)
        self.assertEqual(card._level, 0.0)
        self.assertEqual(card._built["step"], 0, "back to the glint alone")
        from downstream.ui.modern import Card

        spare = Card(app.root, app.theme)
        spare.place(x=0, y=0, width=400, height=200)
        self.pump(0.1)
        self.assertTrue(app.clock.running((spare, "round")))
        spare.destroy()
        self.assertFalse(app.clock.running((spare, "round")), "it stops with its card")

    def test_the_scroll_bar_shows_only_when_needed(self):
        app = self.make()
        app.root.geometry("1100x700+80+60")
        self.pump(0.2)
        bar = next(w for w in app.tree.master.winfo_children() if isinstance(w, ttk.Scrollbar))
        self.assertFalse(bar.winfo_ismapped(), "nothing to scroll")
        self.add_tasks(40)
        self.pump(0.2)
        self.assertTrue(bar.winfo_ismapped(), "now there is")

    def test_shortcuts_show_on_the_toolbar(self):
        app = self.make(look="modern")
        tasks = self.add_tasks(2)
        app.tree.selection_set(())
        self.pump(0.05)
        ran = []
        app._on_toolbar("pause", lambda: ran.append("pause"))
        self.assertEqual(ran, [], "nothing selected: Pause can't do anything")
        self.assertEqual(app.header._tip.text, "Select a running or queued download to pause it.")
        app.tree.selection_set(tasks[0].id)
        self.pump(0.05)
        app._on_toolbar("pause", lambda: ran.append("pause"))
        self.assertEqual(ran, [], "it runs once the button has shown being pressed")
        end = time.time() + 0.08  # (the press's first frame: within a frame or two, later on a busy machine)
        while app.buttons["pause"].down == 0 and time.time() < end:
            self.pump(0.005)
        self.assertGreater(app.buttons["pause"].down, 0)
        self.pump(0.1)
        self.assertEqual(ran, ["pause"])
        from downstream.engine import Status

        app.tree.selection_set(())
        self.assertIn("Select", app._why_resume(), "the reason fits the moment")
        tasks[1].status = Status.COMPLETED
        app.tree.selection_set(tasks[1].id)
        self.assertEqual(app._why_resume(), "The selected download is already running or finished.")
        app.set_look("legacy")
        self.pump(0.05)
        app._on_toolbar("pause", lambda: ran.append("legacy"))
        self.assertEqual(ran, ["pause", "legacy"], "the legacy look: at once, as before")

    def test_copying_says_so_in_the_status_bar(self):
        app = self.make()
        tasks = self.add_tasks(2)
        app.tree.selection_set(tasks[0].id)
        self.pump(0.05)
        with mock.patch.object(app.root, "clipboard_clear"), mock.patch.object(app.root, "clipboard_append"), \
                mock.patch.object(fx, "HOLD", 150):
            app.copy_url()
            self.pump(0.05)
            self.assertTrue(app.status_note.winfo_ismapped())
            self.assertIn("Copied the address", app.status_note.cget("text"))
            self.pump(0.2)
            self.assertNotEqual(str(app.status_note.cget("fg")), app.theme.c["bg"], "it shows")
            self.pump(0.5)
            self.assertFalse(app.status_note.winfo_ismapped(), "and goes again")
            app.tree.selection_set([t.id for t in tasks])
            app.copy_url()
            self.assertIn("Copied 2 addresses", app.status_note.cget("text"))
            app.set_look("legacy")
            self.pump(0.05)
            app.copy_url()
            self.pump(0.05)
            self.assertIn("Copied 2 addresses", app.status_note.cget("text"), "in the legacy look too")

    def test_no_animation_in_legacy_or_when_started_hidden(self):
        app = self.make(startup_animation=True, look="legacy")
        self.assertIsNone(app.splash)
        self.assertEqual(float(app.root.attributes("-alpha")), 1.0)


class SettingsTests(unittest.TestCase):
    def test_look_is_validated(self):
        s = Settings()
        self.assertEqual((s.look, s.dark_shade), ("modernized", "dark"))
        s.look, s.dark_shade = "fancy", "purple"
        s.validate()
        self.assertEqual((s.look, s.dark_shade), ("modernized", "dark"))
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "s.json"
            path.write_text(json.dumps({"look": "legacy", "animations": False}))
            loaded = Settings.load(path)
            self.assertEqual((loaded.look, loaded.animations, loaded.startup_animation), ("legacy", False, True))



class RetiredTests(WindowTests):
    """Downstream as it ships for now: Modernized and the legacy look, without the modern look (config.MODERN_LOOK off).
    (With WindowTests' ways of opening a window; its own tests aren't run again here.)"""

    def setUp(self):
        super().setUp()
        retired = mock.patch.object(config, "MODERN_LOOK", False)
        retired.start()
        self.addCleanup(retired.stop)

    def test_modernized_opens_with_its_own_animation(self):
        from downstream.ui.opening import Opening

        with mock.patch.object(Opening, "DURATION", 0.25), mock.patch.object(Opening, "FADE", 0.1):
            app = self.make(startup_animation=True)
            opening = app.splash
            self.assertIsInstance(opening, Opening)
            self.assertEqual(float(app.root.attributes("-alpha")), 0.0, "the window waits, unseen")
            self.pump(1.2)
            self.assertIsNone(app.splash)
            self.assertTrue(opening.finished and opening.revealed)
            self.assertFalse(opening.win.winfo_exists())
            self.assertEqual(float(app.root.attributes("-alpha")), 1.0)
        app = self.make(startup_animation=True)
        opening = app.splash
        self.pump(0.05)
        opening.skip()  # (a click or a key)
        self.pump(0.6)
        self.assertIsNone(app.splash, "skipped to the hand-over")
        self.assertEqual(float(app.root.attributes("-alpha")), 1.0)
        app = self.make(startup_animation=True, reduce_motion="on")
        self.assertIsNone(app.splash, "none while movement is kept to a minimum")
        self.assertEqual(float(app.root.attributes("-alpha")), 1.0)
        app = self.make(startup_animation=True, look="legacy")
        self.assertIsNone(app.splash, "none in the legacy look")
        # its switch is on General, and has a say only where there's one to play
        d = self.open_settings(app, "general")
        box = d._startup_box
        self.assertEqual(str(box.cget("text")), "Play the startup animation")
        self.assertTrue(box.instate(["disabled"]), "legacy has none")
        d.look_var.set("Modernized")
        self.assertFalse(box.instate(["disabled"]))
        d.motion_var.set("Yes")  # (Reduce movement)
        self.assertTrue(box.instate(["disabled"]), "nor while movement is kept to a minimum")
        d.motion_var.set("No")
        self.assertFalse(box.instate(["disabled"]))
        d.destroy()

    def test_the_water_pours_into_the_logo(self):
        from downstream.ui import logo

        app = self.make(startup_animation=True)
        opening = app.splash
        opening.clock.stop(opening)  # (its moments, one at a time)
        opening._t0, opening._skip, opening._poured = None, 0.0, None
        cv = opening.canvas
        for item in (opening.tile, opening.water, opening.arrow):  # (a busy machine may have got some way in already)
            cv.itemconfigure(item, state="hidden")
        drawn = []
        real = logo.rgba_rows
        with mock.patch.object(logo, "rgba_rows", lambda *a, **k: (drawn.append(k), real(*a, **k))[1]):
            opening._frame(100.0)
            for t in (0.1, 0.2):
                opening._frame(100 + t)
            self.assertEqual(cv.itemcget(opening.water, "state"), "hidden", "the tile and its arrow first")
            self.assertEqual(drawn, [])
            self.assertEqual(cv.itemcget(opening.tile, "state"), "normal")
            for t in (0.3, 0.4, 0.5, 0.6, 0.7, 0.8):
                opening._frame(100 + t)
            self.assertEqual(cv.itemcget(opening.water, "state"), "normal")
            levels = [k["level"] for k in drawn]
            self.assertEqual(levels, sorted(levels), "rising")
            self.assertLess(levels[0], 0.05, "from empty, as it begins to pour")
            self.assertGreater(drawn[0]["stream"], 0, "from the arrow's point")
            self.assertLess(drawn[-1]["stream"], drawn[0]["stream"], "the stream thinning")
            self.assertLess(abs(drawn[-1]["wave"]), abs(drawn[0]["wave"]), "and the wave calming")
            opening._frame(100.9)
            self.assertNotIn("level", drawn[-1], "at the end, the logo's own water")
            count = len(drawn)
            opening._frame(100.92)
            self.assertEqual(len(drawn), count, "and then not drawn again")
            self.assertEqual(drawn[-1].get("stops"), app.theme.logo_stops)
        opening.finish()

    def test_a_saved_modern_look_becomes_modernized(self):
        self.assertEqual(config.looks(), ("modernized", "legacy"))
        self.assertEqual(Settings().look, "modernized", "from the start")
        path = self.home / "settings.json"
        path.write_text(json.dumps({"look": "modern", "theme": "light"}))
        loaded = Settings.load(path)
        self.assertEqual((loaded.look, loaded.theme), ("modernized", "light"), "the rest as it was")
        path.write_text(json.dumps({"look": "legacy"}))
        self.assertEqual(Settings.load(path).look, "legacy", "the legacy look stays")
        s = Settings(look="modern")
        s.validate()
        self.assertEqual(s.look, "modernized")

    def test_the_window_offers_modernized_and_legacy(self):
        from downstream.ui.modern import RevealButton
        from downstream.ui.opening import Opening

        app = self.make(look="modern", startup_animation=True)
        self.assertFalse(app.theme.modern)
        self.assertTrue(app.theme.modernized)
        self.assertIsInstance(app.splash, Opening, "Modernized's own startup animation, not the modern look's")
        app.splash.finish()
        self.assertEqual(app.settings.look, "modernized")
        app.set_look("modern")
        self.pump(0.1)
        self.assertFalse(app.theme.modern, "not even when asked")
        self.assertEqual(app.settings.look, "modernized")
        m = app.theme.make_menu(app.root)
        app._menu_view(m)
        theme = next(e["menu"] for e in m.entries if e.get("label") == "Theme")
        self.assertEqual([e["label"] for e in theme.entries if e["type"] != "separator"],
                         ["Modernized", "Legacy (the original look)", "Dark", "Light", "Same as Windows"])
        d = self.open_settings(app, "appearance")
        page = d.nametowidget(d.notebook.select())
        shown = {str(w.cget("text")) for w in self.all_widgets(page) if isinstance(w, (ttk.Label, ttk.Checkbutton))}
        for gone in ("Motion", "Moving gradients and effects", "Play the startup animation"):
            self.assertNotIn(gone, shown)
        self.assertTrue({"Look", "Theme", "Look and theme"} <= shown)
        shade = next(w for w in self.all_widgets(page) if isinstance(w, ttk.Combobox) and str(w.cget("textvariable")) == str(d.shade_var))
        self.assertEqual(list(shade.cget("values")), ["Near-black", "Black", "Soft grey"])
        self.assertEqual((shade.said_as, str(shade.cget("state"))), ("Dark background", "readonly"), "beside the theme")
        looks = [w for w in self.all_widgets(page) if isinstance(w, ttk.Combobox) and str(w.cget("textvariable")) == str(d.look_var)]
        self.assertEqual(list(looks[0].cget("values")), ["Modernized", "Legacy (the original look)"])
        self.assertFalse(any(isinstance(w, RevealButton) for w in self.all_widgets(d)))
        self.assertLessEqual(page.winfo_reqheight(), d.notebook.winfo_height())
        d.shade_var.set("Soft grey")
        d.look_var.set("Legacy (the original look)")
        self.assertEqual(str(shade.cget("state")), "disabled", "a dark window's shade is Modernized's own")
        d._save()
        self.pump(0.2)
        self.assertEqual((app.settings.look, app.settings.dark_shade), ("legacy", "grey"))
        saved = json.loads((self.home / "settings.json").read_text())
        self.assertEqual((saved["look"], saved["dark_shade"]), ("legacy", "grey"), "and saved so")

    def test_modernized_in_each_shade(self):
        from downstream.ui import raised
        from downstream.ui.theme import MODERNIZED_PALETTES

        app = self.make(theme="dark", dark_shade="black")
        self.assertEqual(app.theme.c["bg"], MODERNIZED_PALETTES["black"]["bg"])
        self.assertIsInstance(app.details, raised.Card, "the list and details stand as flat cards")
        self.assertEqual(app.cards, [], "with no light going round them")
        self.assertEqual(int(app.details.inner.cget("height")), app.theme.px(250))
        self.assertEqual(int(ttk.Style(app.root).lookup("Treeview", "rowheight")), app.theme.px(36), "the modern look's rows")
        app.set_layout(dark_shade="grey")
        self.pump(0.1)
        self.assertEqual(app.theme.c["bg"], MODERNIZED_PALETTES["grey"]["bg"])
        app.set_theme("light")
        self.pump(0.1)
        self.assertEqual(app.theme.c["bg"], MODERNIZED_PALETTES["light"]["bg"])

    def test_modernized_puts_settings_on_cards_and_buttons_on_a_band(self):
        from downstream.ui import cards, dialogs, widgets

        real_show = widgets.Dialog.show

        def foot(window, w):
            return (w.winfo_rootx() + w.winfo_width(), w.winfo_rooty() + w.winfo_height()), \
                (window.winfo_rootx() + window.winfo_width(), window.winfo_rooty() + window.winfo_height())

        app = self.make()
        d = self.open_settings(app, "general")
        page = d.nametowidget(d.notebook.select())
        on = [w for w in page.winfo_children() if isinstance(w, cards._Card)]
        heads = [w for w in self.all_widgets(page) if isinstance(w, ttk.Label) and str(w.cget("style")) == "SurfaceBold.TLabel"]
        self.assertGreaterEqual(len(on), 3)
        self.assertEqual(len(on), len(heads), "a card for each group")
        for head in heads:
            x, y = head.winfo_rootx() + 2, head.winfo_rooty() + 2
            self.assertTrue(any(c.winfo_rootx() < x < c.winfo_rootx() + c.winfo_width()
                                and c.winfo_rooty() < y < c.winfo_rooty() + c.winfo_height() for c in on),
                            f"{head.cget('text')!r} is inside its card")
        self.assertFalse([w for w in self.all_widgets(page) if isinstance(w, ttk.Separator) and w.winfo_ismapped()],
                         "the cards part the groups")
        self.assertLessEqual(page.winfo_reqheight(), d.notebook.winfo_height())
        band = d._footer
        self.assertEqual(band.winfo_manager(), "place")
        (right, bottom), (edge, end) = foot(d, band)
        self.assertLessEqual(abs(right - edge) + abs(bottom - end), 2, "across the foot, to the window's edge")
        self.assertIn("Surface.Accent.TButton", {str(b.cget("style")) for b in band.winfo_children() if isinstance(b, ttk.Button)})
        d.destroy()
        with mock.patch.object(widgets.Dialog, "show", lambda d, focus=None, wait=None: real_show(d, focus, False)):
            add = dialogs.AddDialog(app, url="http://127.0.0.1:9/a.zip")
        self.pump(0.2)
        bands = [w for w in self.all_widgets(add) if getattr(w, "_ds_band", False)]
        self.assertEqual(len(bands), 1, "Add download's buttons on a band")
        (right, bottom), (edge, end) = foot(add, bands[0])
        self.assertLessEqual(abs(right - edge) + abs(bottom - end), 2)
        add.destroy()

        app.set_look("legacy")
        self.pump(0.1)
        d = self.open_settings(app, "general")
        page = d.nametowidget(d.notebook.select())
        self.assertFalse([w for w in page.winfo_children() if isinstance(w, cards._Card)], "legacy's pages as they were")
        self.assertEqual(d._footer.winfo_manager(), "grid")
        d.destroy()
        with mock.patch.object(widgets.Dialog, "show", lambda d, focus=None, wait=None: real_show(d, focus, False)):
            add = dialogs.AddDialog(app, url="http://127.0.0.1:9/a.zip")
        self.pump(0.1)
        self.assertFalse([w for w in self.all_widgets(add) if getattr(w, "_ds_band", False)])
        add.destroy()


for _name in [n for n in dir(WindowTests) if n.startswith("test_")]:  # (the tests above only)
    if _name not in RetiredTests.__dict__:
        setattr(RetiredTests, _name, None)


if __name__ == "__main__":
    unittest.main()
