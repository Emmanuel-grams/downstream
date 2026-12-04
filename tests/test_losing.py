"""Asking before a pause, a stopped queue, quitting or updating loses what a site can't resume; and before Settings,
closed with its X or Esc, loses what's been changed in it."""

import re
import unittest
from tkinter import ttk
from unittest import mock

from downstream.engine import Status
from downstream.engine.task import DownloadTask
from downstream.ui import dialogs, main_window, widgets

from .test_looks import WindowTests as _WindowTests

MB = 1024 * 1024


class LosingTests(_WindowTests):
    """(With WindowTests' ways of opening a window; its own tests aren't run again here.)"""

    def start(self, look="modernized", lost=(40 * MB, 0, 0), **settings):
        """Three downloads that count as running, which would lose this much each."""
        app = self.make(look=look, **settings)
        self.tasks = self.add_tasks(3)
        amounts = {t.id: n for t, n in zip(self.tasks, lost)}
        for t in self.tasks:
            t.status = Status.DOWNLOADING
        self.paused, self.asked, self.answer = [], [], None
        test = self

        class Asked:  # what MessageDialog was asked to show
            def __init__(self, master, theme, title, message, kind="info", buttons=(), **kw):
                test.asked.append((title, message, buttons))

            def show(self):
                return test.answer

        for patch in (
            mock.patch.object(DownloadTask, "lost_if_stopped", property(lambda t: amounts.get(t.id, 0))),
            mock.patch.object(DownloadTask, "is_running", property(lambda t: t.status == Status.DOWNLOADING)),
            mock.patch.object(app.manager, "pause", lambda t: (test.paused.append(t), setattr(t, "status", Status.PAUSED))),
            mock.patch.object(main_window, "MessageDialog", Asked),
        ):
            patch.start()
            self.addCleanup(patch.stop)
        app.refresh()
        return app

    def again(self):
        for t in self.tasks:
            t.status = Status.DOWNLOADING
        self.paused.clear()
        self.asked.clear()
        self.app.refresh()

    def test_pausing(self):
        for look in ("modernized", "legacy"):
            with self.subTest(look):
                app = self.start(look)
                bad, good, other = self.tasks
                app.tree.selection_set(bad.id)
                for ways in (app.pause_selected, app._details_action):
                    for answer, paused in ((None, []), (0, []), (1, [bad])):
                        self.again()
                        self.answer = answer
                        ways()
                        self.pump(0.05)
                        self.assertEqual(self.paused, paused, (ways, answer))
                        ((title, message, buttons),) = self.asked
                        self.assertEqual((title, buttons),
                                         ("Pause and lose progress?", ("Keep downloading", "Pause anyway")))
                        self.assertIn(f"“{bad.filename}” can't be resumed", message)
                        self.assertIn("The 40.0 MB downloaded so far would be lost", message)
                # one that can resume is never asked about
                self.again()
                app.tree.selection_set(good.id)
                app.pause_selected()
                self.assertEqual((self.paused, self.asked), ([good], []))
                app.quit()
                self.app = None
                mock.patch.stopall()

    def test_pausing_several(self):
        app = self.start(lost=(40 * MB, 10 * MB, 0))
        bad, worse, good = self.tasks
        for ways in (app.pause_all, lambda: app._tray_command("pause_all"), lambda: app.buttons["pause_all"].invoke()
                     if hasattr(app.buttons["pause_all"], "invoke") else app.pause_all()):
            for answer, paused in ((None, []), (0, [good]), (1, [bad, worse, good]), (2, [])):
                self.again()
                self.answer = answer
                ways()
                self.pump(0.05)
                self.assertEqual(self.paused, paused, answer)
                ((_, message, buttons),) = self.asked
                self.assertEqual(buttons, ("Pause the others", "Pause all anyway", "Cancel"))
                self.assertIn("2 of these downloads can't be resumed", message)
                self.assertIn("The 50.0 MB downloaded", message)

    def test_next_to_nothing_is_not_worth_asking_about(self):
        app = self.start(lost=(MB - 1, 0, 0))
        app.pause_all()
        self.assertEqual((self.paused, self.asked), (self.tasks, []))

    def test_one_that_finished_while_asking_is_left_alone(self):
        app = self.start()
        bad, good, other = self.tasks

        def finish(*_):
            bad.status = Status.COMPLETED
            return 1

        with mock.patch.object(app, "ask_about_losing", finish):
            app.pause_all()
        self.assertEqual(self.paused, [good, other])

    def test_stopping_a_queue(self):
        app = self.start()
        app.manager.start_queue()
        with mock.patch.object(app.manager, "stop_queue") as stop:
            for answer, stopped in ((None, False), (0, False), (1, True)):
                stop.reset_mock()
                self.answer = answer
                app.toggle_queue()
                self.assertEqual(stop.called, stopped)
            self.assertEqual(self.asked[0][0], "Stop the queue and lose progress?")
            self.asked.clear()
            other = app.manager.add_queue("Other")  # (none of them is in it)
            app.toggle_queue(other)
            stop.assert_called_with(other)
            self.assertEqual(self.asked, [])

    def test_quitting_and_updating(self):
        app = self.start(confirm_exit=False)
        app.root.withdraw()
        with mock.patch.object(app, "quit") as leave, mock.patch.object(app, "bring_to_front") as front:
            for answer, left in ((None, False), (0, False), (1, True)):
                leave.reset_mock()
                self.answer = answer
                app.on_close()
                self.assertEqual(leave.called, left, answer)
                ((title, message, _),) = self.asked
                self.assertEqual(title, "Quit and lose progress?")
                self.assertTrue(message.endswith("The other downloads pause now, and wait in the queue the next time you "
                                                 "open Downstream until you start it."))
                self.asked.clear()
            self.assertTrue(front.called, "the window was hidden")
            app._asking = True  # the question is open, and Quit is chosen from the tray too
            leave.reset_mock()
            app.on_close()
            self.assertEqual((self.asked, leave.called), ([], False))
            app._asking = False
        self.app.manager.any_running = lambda: True
        page = mock.Mock(spec=["app", "theme", "_update_state", "_download_update"], app=app, theme=app.theme,
                         _update_state="found")
        with mock.patch.object(dialogs.updates, "can_install", return_value=True), \
                mock.patch.object(dialogs, "ask_yes_no", side_effect=AssertionError("asked twice")):
            for answer, updates in ((None, 0), (0, 0), (1, 1)):
                self.answer = answer
                dialogs.SettingsDialog._update_action(page)
                self.assertEqual(page._download_update.call_count, updates)
        self.assertEqual(self.asked[0][0::2], ("Update and lose progress?", ("Not now", "Update anyway")))

    def test_the_question_itself(self):
        for look in ("modernized", "legacy"):
            for size in (100, 150):
                with self.subTest(look=look, size=size):
                    app = self.make(look=look, text_size=size)
                    task = self.add_tasks(1)[0]
                    task.filename = "A rather long name for a file " * 4 + "x" * 60 + ".7z"
                    real_show = widgets.Dialog.show
                    with mock.patch.object(DownloadTask, "lost_if_stopped", 5 * 1024 * MB), \
                            mock.patch.object(widgets.Dialog, "show",
                                              lambda d, focus=None, wait=None: (real_show(d, focus, False), focus)[1]):
                        first = app.ask_about_losing("Pause and lose progress?", app.losing_text([task]),
                                                     ("Pause the others", "Pause all anyway", "Cancel"))
                    self.pump(0.1)
                    self.assertEqual(str(first.cget("text")), "Pause the others", "Enter loses nothing")
                    d = first.winfo_toplevel()
                    for b in d._buttons:
                        self.assertLessEqual(b.winfo_rootx() + b.winfo_width(), d.winfo_rootx() + d.winfo_width())
                        self.assertGreaterEqual(b.winfo_width(), b.winfo_reqwidth())
                    text = next(w for w in self.all_widgets(d) if isinstance(w, ttk.Label)
                                and "can't be resumed" in str(w.cget("text")))
                    self.assertIn("5.0 GB", str(text.cget("text")))
                    self.assertLessEqual(d.winfo_reqheight(), 660 * app.theme.scale)
                    self.assertFalse(app._asking)
                    d.destroy()
                    app.quit()
                    self.app = None

    def test_settings_closed_with_changes(self):
        asked, answers = [], []

        class Asked:
            def __init__(self, master, theme, title, message, kind="info", buttons=(), **kw):
                asked.append((title, message, buttons))

            def show(self):
                return answers.pop(0)

        def close(d):  # as its X does
            d.tk.call(d.tk.call("wm", "protocol", d._w, "WM_DELETE_WINDOW"))

        def esc(d):  # what Esc on the window runs (a key made up for it goes astray while another program has the keyboard)
            script = d.bind("<Escape>")
            for code, value in (("%W", d._w), ("%K", "Escape"), ("%A", "{}"), ("%D", "{}"), ("%T", "2")):
                script = script.replace(code, value)
            d.tk.eval(re.sub(r"%[#bfhkstwxyENXY]", "0", script))

        real_show = widgets.Dialog.show
        for look in ("modernized", "legacy"):
            with self.subTest(look), mock.patch.object(dialogs, "MessageDialog", Asked), \
                    mock.patch.object(widgets.Dialog, "show", lambda d, focus=None, wait=None: real_show(d, focus, False)):
                app = self.make(look=look, global_speed_limit=300_000, cap_bytes=50_000_000_000, retry_delay=2.5)
                sound = app.settings.sound
                for way in (close, esc):
                    d = dialogs.SettingsDialog(app)
                    self.pump(0.1)
                    way(d)
                    self.assertFalse(d.winfo_exists(), "nothing changed (sizes and times read as the pages show them)")
                self.assertEqual(asked, [])
                d = dialogs.SettingsDialog(app)
                d.v["sound"].set(not sound)
                d.v["sound"].set(sound)
                self.assertFalse(d._changed(), "changed back")
                d.v["sound"].set(not sound)
                answers[:] = [2, None, 1]  # Cancel, then Esc on the question: it stays; then Don't save
                close(d)
                esc(d)
                self.assertTrue(d.winfo_exists())
                close(d)
                self.assertFalse(d.winfo_exists())
                self.assertEqual(app.settings.sound, sound)
                self.assertEqual(asked[0], ("Save your changes?", "You've changed some settings and not saved them yet.",
                                            ("Save", "Don't save", "Cancel")))
                self.assertEqual(len(asked), 3)
                d = dialogs.SettingsDialog(app)
                d.v["sound"].set(not sound)
                answers[:] = [0]  # Save
                esc(d)
                self.assertFalse(d.winfo_exists())
                self.assertEqual(app.settings.sound, not sound)
                d = dialogs.SettingsDialog(app)
                d.v["sound"].set(sound)
                d.cancel()  # the Cancel button: a choice already, not asked about
                self.assertEqual((len(asked), app.settings.sound), (4, not sound))
                d = dialogs.SettingsDialog(app)
                d.limit_var.set("fast please")
                answers[:] = [0]
                with mock.patch.object(dialogs, "show_message") as said:
                    close(d)  # Save, but it can't be: why is said, and it stays open
                self.assertEqual(said.call_args[0][2], "Speed limit")
                self.assertTrue(d.winfo_exists())
                d.destroy()
                app.quit()
                self.app = None
                asked.clear()


for _name in [n for n in dir(_WindowTests) if n.startswith("test")]:
    if _name not in LosingTests.__dict__:
        setattr(LosingTests, _name, None)
del _WindowTests

if __name__ == "__main__":
    unittest.main()
