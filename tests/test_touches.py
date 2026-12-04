"""The small touches of both looks: colours that fade, windows that arrive, rows that light up, the speed graph, and the
taskbar's progress. None of them may be needed to understand anything, and all of them stop with movement off."""

import sys
import time
import tkinter as tk
import unittest
from tkinter import ttk
from unittest import mock

from downstream import taskbar
from downstream.engine import Status
from downstream.ui import dialogs, fx, touches, widgets
from downstream.ui.theme import Theme

from .test_access import contrast
from .test_looks import TkCase as _TkCase
from .test_looks import WindowTests as _WindowTests


class PartsTests(_TkCase):
    def pump(self, seconds):
        end = time.time() + seconds
        while time.time() < end:
            self.root.update()
            time.sleep(0.004)

    def clock(self, on=True):
        clock = fx.clock_for(self.root)
        clock.enabled = on
        self.addCleanup(setattr, clock, "enabled", True)
        return clock

    def test_colours_glide(self):
        theme = Theme(self.root, "dark", "legacy")
        pressed = []
        b = widgets.ToolButton(self.root, theme, "add", "Add", lambda: pressed.append(1))
        b.pack()
        self.clock()
        rest, hover = theme.c["bg"], theme.c["hover"]
        seen = []
        real = b.configure
        with mock.patch.object(b, "configure", lambda **kw: (seen.append(kw.get("bg")), real(**kw))[1]):
            b._enter(None)
            self.assertEqual(str(b.cget("bg")), rest, "not at once")
            self.pump(0.3)
        self.assertEqual(str(b.cget("bg")), hover)
        self.assertGreater(len(set(seen)), 3, "through the colours between")
        b._press(None)
        self.pump(0.2)
        self.assertNotIn(str(b.cget("bg")), (rest, hover), "it looks pressed")
        b._click(None)
        self.pump(0.3)
        self.assertEqual((pressed, str(b.cget("bg"))), ([1], hover))
        self.clock(False)
        b._hover = False
        b.glide(fx.SLOW)
        self.assertEqual(str(b.cget("bg")), rest, "with movement off, at once")
        b.set_enabled(False)
        b._press(None)
        self.assertEqual(str(b.cget("bg")), rest, "a disabled one doesn't answer")
        b.destroy()

    def test_the_sidebar_glides_and_the_theme_changes_at_once(self):
        theme = Theme(self.root, "dark", "legacy")
        item = widgets.SidebarItem(self.root, theme, "all", "all", "All", lambda k: None)
        item.pack()
        self.clock()
        item.set_selected(True)
        self.pump(0.4)
        self.assertEqual(str(item.bar.cget("bg")), theme.c["accent"])
        item.set_selected(False)
        theme.switch("light", "legacy")  # halfway
        self.assertEqual(str(item.cget("bg")), theme.c["surface"])
        self.pump(0.4)
        self.assertEqual(str(item.cget("bg")), theme.c["surface"], "and the glide doesn't bring the old colours back")
        item.destroy()

    def test_windows_arrive(self):
        for on in (True, False):
            self.clock(on)
            win = tk.Toplevel(self.root)
            win.withdraw()
            win.geometry("120x60+300+300")
            touches.arrive(win, (300, 300), 8)
            self.assertEqual(float(win.attributes("-alpha")), 0.0 if on else 1.0)
            win.deiconify()
            self.pump(0.6)
            self.assertEqual(float(win.attributes("-alpha")), 1.0)
            self.assertEqual((win.winfo_x(), win.winfo_y()), (300, 300))
            win.destroy()

    def test_a_window_is_never_left_unseen(self):
        clock = self.clock()
        win = tk.Toplevel(self.root)
        touches.arrive(win)
        clock.stop(("arrive", str(win)))
        self.pump(0.9)
        self.assertEqual(float(win.attributes("-alpha")), 1.0)
        win.destroy()
        touches.arrive(win2 := tk.Toplevel(self.root))
        win2.destroy()  # closed while it arrives
        self.pump(0.9)

    def test_words_appear(self):
        clock = self.clock()
        theme = Theme(self.root, "dark", "legacy")
        label = ttk.Label(self.root, text="x", style="TLabel")
        plain = tk.Label(self.root, text="x", fg="#ffffff")
        touches.appear(clock, "a", [label, plain], theme.c["surface"])
        self.pump(0.05)
        self.assertNotEqual(str(plain.cget("fg")), "#ffffff")
        self.pump(0.4)
        self.assertEqual((str(plain.cget("fg")), str(label.cget("foreground"))), ("#ffffff", ""), "each has its own colour back")
        self.clock(False)
        touches.appear(clock, "b", [plain], theme.c["surface"])
        self.assertEqual(str(plain.cget("fg")), "#ffffff")
        label.destroy()
        plain.destroy()

    def test_the_graph(self):
        for look in ("modernized", "legacy"):
            for name in ("dark", "light"):
                theme = Theme(self.root, name, look)
                g = touches.SpeedGraph(self.root, theme)
                self.assertFalse(g.busy)
                g.draw()
                self.assertEqual(g.find_all(), ())
                for i in range(90):
                    g.add(i * 1e5)
                self.assertEqual((len(g.samples), g.top), (60, 89e5))
                g.draw()
                line = g.points(84, 18)
                self.assertEqual(len(line), 60)
                self.assertAlmostEqual(line[-1][0], 83)
                self.assertTrue(all(0 <= x <= 84 and 0 <= y <= 18 for x, y in line))
                self.assertGreater(line[0][1], line[-1][1], "faster is higher")
                colour = theme.c["bar_done"] if look == "modernized" else theme.c["accent"]
                self.assertGreaterEqual(contrast(colour, theme.c["bg"]), 3.0, "a graphic's contrast (WCAG 1.4.11)")
                for _ in range(60):
                    g.add(0)
                self.assertFalse(g.busy, "a minute later there's nothing to show")
                g.destroy()

    def test_no_text_is_hard_to_read_while_it_glows(self):
        for look in ("modernized", "legacy"):
            for name in ("dark", "light"):
                theme = Theme(self.root, name, look)
                tree = ttk.Treeview(self.root)
                tree.insert("", "end", iid="a", text="x")
                glow = touches.RowGlow(tree, theme, self.clock())
                for colour, words in (("success", "text"), ("danger", "danger")):
                    seen = []
                    with mock.patch.object(tree, "tag_configure", lambda tag, **kw: seen.append(kw["background"])):
                        glow.light("a", theme.c[colour], theme.c[words])
                        self.pump(0.1)
                    self.assertGreaterEqual(contrast(theme.c[words], seen[0]), 4.5, (look, name, colour))
                    self.assertGreater(contrast(seen[0], theme.c["surface"]), 1.03, "and it's there to see")
                glow.clear()
                tree.destroy()


class TaskbarTests(unittest.TestCase):
    def task(self, size, got, running=True, retry=None, stopping=False):
        return mock.Mock(size=size, downloaded=got, is_running=running, stopping=stopping, retry_at=retry)

    def test_what_it_shows(self):
        t = self.task
        for tasks, want in (([], (taskbar.NONE, 0.0)), ([t(100, 50, running=False)], (taskbar.NONE, 0.0)),
                            ([t(100, 50, stopping=True)], (taskbar.NONE, 0.0)), ([t(None, 50)], (taskbar.UNKNOWN, 0.0)),
                            ([t(100, 50)], (taskbar.NORMAL, 0.5)), ([t(100, 100), t(300, 0)], (taskbar.NORMAL, 0.25)),
                            ([t(100, 50), t(None, 9)], (taskbar.NORMAL, 0.5)), ([t(100, 50, retry=1)], (taskbar.PAUSED, 0.5)),
                            ([t(100, 50, retry=1), t(100, 50)], (taskbar.NORMAL, 0.5))):
            self.assertEqual(taskbar.progress(tasks), want)

    @unittest.skipUnless(sys.platform == "win32", "Windows' taskbar")
    def test_only_when_it_changes(self):
        bar = taskbar.Taskbar(mock.Mock())
        with mock.patch.object(bar, "_set") as put:
            bar.show(taskbar.NONE)
            put.assert_not_called()
            for fraction in (0.5, 0.5, 0.5001):
                bar.show(taskbar.NORMAL, fraction)
            put.assert_called_once_with(taskbar.NORMAL, 500)
            bar.show(taskbar.NONE)
            self.assertEqual(put.call_count, 2)
            put.side_effect = OSError("no")
            bar.show(taskbar.NORMAL, 0.1)
            bar.show(taskbar.NORMAL, 0.2)
            self.assertEqual(put.call_count, 3, "and not again once Windows won't")
        bar.close()

    @unittest.skipUnless(sys.platform == "win32", "Windows' taskbar")
    def test_the_real_thing(self):
        root = tk.Tk()
        root.attributes("-alpha", 0.0)
        root.update()
        bar = taskbar.Taskbar(root)
        for state, fraction in ((taskbar.NORMAL, 0.3), (taskbar.PAUSED, 0.6), (taskbar.UNKNOWN, 0), (taskbar.NONE, 0)):
            bar.show(state, fraction)
            self.assertFalse(bar._gone)
        bar.close()
        bar.show(taskbar.NORMAL, 0.5)
        root.destroy()


class WindowTests(_WindowTests):
    """(With WindowTests' ways of opening a window; its own tests aren't run again here.)"""

    def test_the_legacy_bar_glides(self):
        app = self.make(look="legacy")
        task = self.add_tasks(1)[0]
        app.tree.selection_set(task.id)
        self.pump(0.1)
        task.size, task.downloaded = 1000, 200
        app._details_task_id = None
        with mock.patch.object(app.d_progress, "winfo_viewable", return_value=True):
            app.update_details()
            self.assertEqual(float(app.d_progress.cget("value")), 200, "a newly picked one's at once")
            task.downloaded = 800
            app.update_details()
            self.pump(0.1)
            self.assertTrue(200 < float(app.d_progress.cget("value")) < 800)
            self.pump(0.6)
            self.assertEqual(float(app.d_progress.cget("value")), 800)

    def test_rows_light_up_when_something_happens(self):
        for look in ("modernized", "legacy"):
            app = self.make(look=look)
            tasks = self.add_tasks(3)
            app.tree.selection_set(tasks[2].id)
            for t, kind, status in ((tasks[0], "completed", Status.COMPLETED), (tasks[1], "failed", Status.FAILED)):
                t.status = status
                app.manager.emit(kind, t)
            with mock.patch.object(app.toasts, "show"):
                app._drain_events()
                self.pump(0.2)
            for t in tasks[:2]:
                self.assertIn(f"glow-{t.id}", app.tree.item(t.id, "tags"))
            self.assertNotIn("glow", " ".join(app.tree.item(tasks[2].id, "tags")))
            tasks[0].error = "changed meanwhile"
            app.refresh()
            self.assertIn(f"glow-{tasks[0].id}", app.tree.item(tasks[0].id, "tags"), "a row that's refreshed goes on")
            self.pump(1.4)
            for t in tasks:
                self.assertNotIn("glow", " ".join(app.tree.item(t.id, "tags")))
            app.clock.enabled = False
            app.row_glow.light(tasks[0].id, "#00ff00")
            self.assertEqual(app.row_glow.tags, {})
            app.quit()
            self.app = None

    def test_the_speed_graph_comes_and_goes(self):
        app = self.make(look="modernized")
        self.assertFalse(app.speed_graph.winfo_manager())
        speed = [5e6]
        with mock.patch.object(app.manager, "total_speed", lambda: speed[0]):
            for _ in range(5):
                app._speed_at = 0.0
                app._show_speed()
            self.assertTrue(app.speed_graph.winfo_manager())
            app.set_appearance(look="legacy")
            self.pump(0.2)
            app._speed_at = 0.0
            app._show_speed()
            self.assertGreaterEqual(len(app.speed_graph.samples), 5, "what it knew comes along to the other look")
            self.assertTrue(app.speed_graph.winfo_manager())
            speed[0] = 0.0
            for _ in range(60):
                app._speed_at = 0.0
                app._show_speed()
            self.assertFalse(app.speed_graph.winfo_manager())

    def test_dialogs_arrive_and_can_be_used_at_once(self):
        for look in ("modernized", "legacy"):
            app = self.make(look=look)
            real_show = widgets.Dialog.show
            with mock.patch.object(widgets.Dialog, "show", lambda d, focus=None, wait=None: real_show(d, focus, False)):
                d = dialogs.LoginDialog(app.root, app.theme)
                d.show()
            self.assertLess(float(d.attributes("-alpha")), 1.0)
            d.site_var.set("example.com")
            d.user_var.set("me")
            d._ok()  # before it's all there
            self.assertEqual(d.result[:2], ("example.com", "me"))
            self.pump(0.5)
            app.quit()
            self.app = None

    def test_a_word_in_the_status_bar_in_both_looks(self):
        for look in ("modernized", "legacy"):
            app = self.make(look=look)
            app.confirm("Copied")
            self.pump(0.3)
            self.assertIn("Copied", app.status_note.cget("text"))
            self.assertTrue(app.status_note.winfo_manager())
            app.quit()
            self.app = None

    def test_the_details_come_in(self):
        for look in ("modernized", "legacy"):
            app = self.make(look=look)
            tasks = self.add_tasks(2)
            with mock.patch("downstream.ui.main_window.appear") as appear:
                app.tree.selection_set(tasks[0].id)
                app.update_details()
                self.assertEqual(appear.call_count, 1)
                app.update_details()
                self.assertEqual(appear.call_count, 1, "only when it's another download")
                app.tree.selection_set(tasks[1].id)
                app.update_details()
                self.assertEqual(appear.call_count, 2)
            app.quit()
            self.app = None


for _name in [n for n in dir(_WindowTests) if n.startswith("test_")]:
    if _name not in WindowTests.__dict__:
        setattr(WindowTests, _name, None)
del _WindowTests, _TkCase

if __name__ == "__main__":
    unittest.main()
