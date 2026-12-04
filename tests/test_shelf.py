"""The downloads as a page of sections (ui/shelf.py): which group each is in, and using it with the mouse and the keyboard."""

import time
import unittest
from unittest import mock

from downstream import i18n
from downstream.engine import Status
from downstream.engine.task import DownloadTask
from downstream.ui import reader, shelf, widgets

from . import test_looks


def task(name: str, status: Status, **kw) -> DownloadTask:
    t = DownloadTask(f"https://e.com/{name}", "C:\\x", name)
    t.status = status
    for k, v in kw.items():
        setattr(t, k, v)
    return t


class GroupTests(unittest.TestCase):
    def test_which_group(self):
        later, sooner = time.time() + 900, time.time() + 60
        tasks = [task("a", Status.QUEUED), task("b", Status.DOWNLOADING), task("c", Status.QUEUED, start_at=later),
                 task("d", Status.PAUSED, start_at=sooner), task("e", Status.PAUSED), task("f", Status.FAILED), task("g", Status.COMPLETED),
                 task("h", Status.VERIFYING)]
        got = {key: [t.filename for t in group] for key, group in shelf.sections(tasks)}
        self.assertEqual(got, {"active": ["b", "h"], "next": ["a"], "scheduled": ["d", "c"], "paused": ["e"], "failed": ["f"],
                               "done": ["g"]})
        self.assertEqual([key for key, _ in shelf.sections([task("g", Status.COMPLETED)])], ["next", "done"])  # (where they'd wait)

    def test_tiles(self):
        self.assertEqual(shelf.tile_colour("Video"), shelf.TILES["Video"])
        self.assertIn(shelf.tile_colour("3D models"), shelf.SPARE_TILES)
        self.assertEqual(shelf.tile_colour("3D models"), shelf.tile_colour("3D models"))


class WindowTests(test_looks.WindowTests):
    def make(self, **settings):
        app = super().make(**{"layout": "sections", **settings})
        app.root.geometry("1200x800+0+0")
        app.root.attributes("-alpha", 0.0)
        app.root.deiconify()
        self.pump(0.3)
        return app

    def some(self, app):
        app.manager.stop_queue()
        tasks = self.add_tasks(5)
        tasks[1].status = Status.PAUSED
        tasks[2].status, tasks[2].completed_at = Status.COMPLETED, time.time()
        tasks[3].status, tasks[3].error = Status.FAILED, "File not found (404)"
        tasks[4].start_at = time.time() + 3600
        app.refresh()
        self.pump(0.2)
        return tasks

    def row_of(self, app, t):
        return next(r for r in app.shelf.rows if r.task is t)

    def at(self, app, t, x=None, **kw):
        """An event on its row (by default, on its name)."""
        r = self.row_of(app, t)
        cv = app.shelf.canvas
        return mock.Mock(x=x if x is not None else app.theme.px(200), y=int(r.y - cv.canvasy(0) + app.theme.px(26)), state=kw.get("state", 0),
                         x_root=100, y_root=100, widget=cv)

    def button_of(self, app, t):
        x0, y0, x1, y1, what, tid = next(s for s in app.shelf._spots if s[5] == t.id and s[4] not in ("folder", "details", "handle"))
        cv = app.shelf.canvas
        return mock.Mock(x=int((x0 + x1) / 2), y=int((y0 + y1) / 2 - cv.canvasy(0)), state=0, widget=cv), what

    def test_it_is_the_main_screen(self):
        for look in ("modernized", "legacy"):
            with self.subTest(look):
                app = self.make(look=look)
                self.assertTrue(app.shelf.winfo_ismapped())
                self.assertFalse(app.tree.winfo_viewable())
                tasks = self.some(app)
                kinds = [(r.kind, r.key) for r in app.shelf.rows if r.kind == "head"]
                self.assertEqual([k for _, k in kinds], ["next", "scheduled", "paused", "failed", "done"])
                self.assertEqual(len([r for r in app.shelf.rows if r.kind == "task"]), 5)
                app.search_var.set("file2")
                self.assertEqual([r.task for r in app.shelf.rows if r.kind == "task"], [tasks[2]])
                app.search_var.set("nothing like it")
                self.assertEqual([r.kind for r in app.shelf.rows], ["empty"])
                self.assertEqual(app.shelf.empty[0], "No downloads match your search")
                app.search_var.set("")
                app.set_layout(layout="list")
                self.pump(0.2)
                self.assertIsNone(app.shelf)
                self.assertTrue(app.tree.winfo_viewable())
                self.assertGreater(app.tree.winfo_height(), app.theme.px(200), "the list has room: the details pane doesn't take it all")
                self.assertGreater(app.paned.sashpos(0), app.theme.px(200))
                app.set_layout(layout="sections")
                self.assertTrue(app.shelf.winfo_ismapped())
                app.manager.tasks.clear()
                app.quit()
                self.app = None

    def test_choosing_with_the_mouse_and_the_keyboard(self):
        app = self.make()
        a, b, c, d, e = self.some(app)
        sh = app.shelf
        sh._press(self.at(app, a))
        self.assertEqual(app.selected_tasks(), [a])
        sh._press(self.at(app, d, state=0x4))  # (Ctrl)
        self.assertEqual(set(app.selected_tasks()), {a, d})
        sh._press(self.at(app, a))
        order = [app.manager.get(i) for i in sh.order]
        sh._press(self.at(app, order[2], state=0x1))  # (Shift)
        self.assertEqual(set(app.selected_tasks()), set(order[:3]))
        sh._choose(order[0].id)
        sh._step(1, None)
        self.assertEqual(app.selected_tasks(), [order[1]])
        sh._step(10 ** 6, None)
        self.assertEqual(app.selected_tasks(), [order[-1]])
        sh._step(-1, None, extend=True)
        self.assertEqual(set(app.selected_tasks()), set(order[-2:]))
        with mock.patch.object(app, "task_menu") as menu:
            sh._menu(self.at(app, b))
        self.assertTrue(menu.called)
        self.assertEqual(app.selected_tasks(), [b])
        with mock.patch.object(app, "activate") as activate:
            sh._double(self.at(app, c))
        self.assertEqual(activate.call_args.args, (c,))
        sh._press(mock.Mock(x=10, y=sh.canvas.winfo_height() - 2, state=0))  # (where there's no row)
        self.assertEqual(app.selected_tasks(), [])

    def test_the_buttons(self):
        app = self.make()
        a, b, c, d, e = self.some(app)
        for t, expected in ((a, "start"), (b, "resume"), (c, "open"), (d, "resume"), (e, "start")):
            app.shelf.show(t.id)
            event, what = self.button_of(app, t)
            self.assertEqual(what, expected, t.filename)
        app.shelf.show(c.id)
        event, _ = self.button_of(app, c)
        with mock.patch.object(app, "open_selected") as opened:
            app.shelf._press(event)
        self.assertTrue(opened.called)
        app.shelf.show(b.id)
        event, _ = self.button_of(app, b)
        with mock.patch.object(app, "resume_selected") as resumed:
            app.shelf._press(event)
        self.assertEqual((resumed.called, app.selected_tasks()), (True, [b]))
        with mock.patch.object(app, "clear_completed") as cleared:
            app.shelf._act("clear", "")
        self.assertTrue(cleared.called)
        app.shelf._act("queue", "")
        self.assertTrue(app.manager.queue_running)
        app.manager.stop_queue()
        with mock.patch.object(app, "properties_selected") as props:
            app.shelf._act("details", d.id)
        self.assertTrue(props.called)
        app.shelf._choose(b.id)
        with mock.patch.object(app, "resume_selected") as resumed:
            app.shelf._main_action()
        self.assertTrue(resumed.called)

    def test_dragging_up_next(self):
        app = self.make()
        app.manager.stop_queue()
        a, b, c = self.add_tasks(3)
        app.refresh()
        self.pump(0.2)
        sh = app.shelf
        sh._motion(self.at(app, c, x=sh.canvas.winfo_width() // 2))
        self.assertIn(("handle", c.id), [(s[4], s[5]) for s in sh._spots])
        sh._press(self.at(app, c, x=sh.canvas.winfo_width() // 2))
        top = self.at(app, a, x=sh.canvas.winfo_width() // 2)
        top.y -= app.theme.px(20)  # (the top half of its row: before it)
        sh._dragging(top)
        sh._release(None)
        self.assertEqual([t.filename for t in app.manager.tasks][:3], [c.filename, a.filename, b.filename])
        app.sort_by("name")  # (sorted otherwise, there's no handle)
        sh._motion(self.at(app, a, x=sh.canvas.winfo_width() // 2))
        self.assertNotIn("handle", [s[4] for s in sh._spots])

    def test_the_banner(self):
        for look in ("modernized", "legacy"):
            app = self.make(look=look)
            (t,) = self.add_tasks(1)
            t.status, t.size, t.downloaded, t.speed = Status.DOWNLOADING, 1000, 400, 50.0
            t._workers = [mock.Mock(is_alive=lambda: True) for _ in range(8)]  # (connections that are open)
            for n in range(30):
                app.speed_history.append(n * 1000.0)
            app.speed_peak = 29000.0
            app.refresh()
            app.shelf.banner.draw(force=True)
            self.pump(0.1)
            b = app.shelf.banner
            words = [b.itemcget(i, "text") for i in b.find_all() if b.type(i) == "text"]
            self.assertIn(t.filename, words)
            self.assertTrue(any(w.startswith("40%") for w in words), words)
            self.assertIn("28.3 KB/s", words)  # (the peak)
            self.assertIn("8 connections", words)  # (under its bar)
            cv = app.shelf.canvas
            self.assertIn("8 connections", [cv.itemcget(i, "text") for i in cv.find_all() if cv.type(i) == "text"])
            t._workers = t._workers[:1]
            app.refresh()
            self.pump(0.1)
            self.assertIn("1 connection", [cv.itemcget(i, "text") for i in cv.find_all() if cv.type(i) == "text"])
            t._workers = []
            self.assertGreater(len([i for i in b.find_all() if b.type(i) == "rectangle"]), 20)  # (the bars)
            with mock.patch.object(app, "pause") as paused:
                x0, y0, x1, y1, run, _ = next(s for s in b._spots if s[5] == "pause")
                b._click(mock.Mock(x=(x0 + x1) / 2, y=(y0 + y1) / 2))
            self.assertEqual(paused.call_args.args, ([t],))
            app.quit()
            self.app = None

    def test_the_light_in_the_banner(self):
        """In the modern look it drifts: slowly with nothing downloading, faster the faster the downloads go. It holds still
        with animations off, and the legacy look has none."""
        Banner = shelf.Banner
        rates = [Banner.rate(s) for s in (0, 50e3, 1e6, 20e6, Banner.FAST)]
        self.assertEqual(rates[0], Banner.RATE[0])
        self.assertEqual(rates, sorted(set(rates)), "each faster speed, a faster drift")
        self.assertEqual(Banner.rate(10 * Banner.FAST), Banner.RATE[1])
        app = self.make(look="modern", page_light=False)  # (its own light: with the one behind the page it shows that, see below)
        b = app.shelf.banner
        self.assertTrue(app.clock.running((b, "light")))
        self.assertEqual((b._view.width(), b._view.height()), b._view_size)
        at = b._offset
        self.pump(0.6)
        idle = (b._offset - at) % b._period
        self.assertGreater(idle, 0, "it drifts with nothing downloading")
        with mock.patch.object(app.manager, "total_speed", return_value=50e6):
            self.pump(1.5)  # (taking up the new speed)
            at = b._offset
            self.pump(0.6)
        self.assertGreater((b._offset - at) % b._period, 3 * idle)
        app.root.geometry(f"{app.root.winfo_width() - 500}x800")  # (narrower: the light reaches less far, once it's made again)
        self.pump(0.5)
        self.assertLess(b._view_size[0], b.winfo_width() * 0.6)
        self.assertEqual(b._view.width(), b._view_size[0])
        app.quit()
        self.app = None
        for settings in ({"look": "legacy"}, {"look": "modernized"}, {"look": "modern", "animations": False}):
            with self.subTest(**settings):
                app = self.make(page_light=False, **settings)
                b = app.shelf.banner
                self.pump(0.3)
                self.assertFalse(app.clock.running((b, "light")))
                self.assertEqual(b._view is None, settings["look"] != "modern", "with animations off the light is there, at rest")
                app.quit()
                self.app = None

    def test_sections_stand_on_panels(self):
        """Each section is a panel on the page, its rows inside: no rules across between them."""
        for look in ("modernized", "legacy"):
            with self.subTest(look):
                app = self.make(look=look)
                self.some(app)
                sh, cv = app.shelf, app.shelf.canvas
                heads = [r for r in sh.rows if r.kind == "head"]
                self.assertEqual([top for top, _ in sh.panels], [r.y for r in heads])
                for r in sh.rows:
                    self.assertTrue(any(top <= r.y and r.y + r.h <= bottom for top, bottom in sh.panels), (r.kind, r.key))
                self.assertTrue(all(a[1] < b[0] for a, b in zip(sh.panels, sh.panels[1:])), "room between them")
                self.assertEqual(cv.cget("bg"), app.theme.c["bg"], "the page they stand on")
                self.assertEqual([i for i in cv.find_all() if cv.type(i) == "line"], [])
                app.quit()
                self.app = None

    def test_light_goes_round_the_panels(self):
        """In the modern look, as round the list's cards: a glint going round each panel's edge, the banner's too, and the
        whole edge lit while downloads run. It stays while the page is drawn again, and goes with its section. (Solid, with
        the light behind the page off; over it, see-through: test_the_light_behind_the_page.)"""
        app = self.make(look="modern", page_light=False)
        tasks = self.some(app)
        sh, cv, px = app.shelf, app.shelf.canvas, app.theme.px
        self.assertEqual(list(sh._edges), sh.panel_keys)
        self.assertEqual(sh.panel_keys, [key for key, _ in shelf.sections(app.manager.tasks)])
        edge = sh._edges["next"]
        a, b = sh.panels[sh.panel_keys.index("next")]
        self.assertEqual(edge.box, (px(sh.SIDE), a, cv.winfo_width() - px(sh.SIDE), b), "round its panel")
        self.assertEqual(cv.coords(edge._part_items[0]), [px(sh.SIDE) - edge._out, a - edge._out])
        self.assertEqual(len(cv.find_withtag("edge")), 4 * len(sh.panels))
        banner = sh.banner._edge
        self.assertFalse(banner._solid, "see-through over the banner's own light")
        items = sh.banner.find_all()
        words = [i for i in items if sh.banner.type(i) == "text"]
        self.assertTrue(all(items.index(p) < items.index(words[0]) for p in banner._part_items), "under what's said on it")
        turn = edge._turn
        self.pump(0.4)
        self.assertNotEqual(edge._turn, turn, "it goes round")
        before = dict(sh._edges)
        sh.draw(force=True)
        self.assertEqual(sh._edges, before, "drawn again, it stays")
        self.assertEqual(len(cv.find_withtag("edge")), 4 * len(sh.panels))
        self.assertFalse(any(e.lit for e in [*sh._edges.values(), banner]))
        tasks[0].status = Status.DOWNLOADING
        app.refresh()
        self.assertTrue(all(e.lit for e in [*sh._edges.values(), banner]), "a download running lights them all up")
        tasks[0].status = Status.QUEUED
        app.refresh()
        self.assertFalse(any(e.lit for e in [*sh._edges.values(), banner]))
        failed = sh._edges["failed"]
        views = list(failed._part_views)
        app.manager.remove([tasks[3]])
        app.refresh()
        self.pump(0.1)
        self.assertNotIn("failed", sh._edges, "it goes with its section")
        self.assertFalse(any(v.winfo_exists() for v in views))
        self.assertFalse(app.clock.running((failed, "round")))
        edges = [*sh._edges.values(), banner]
        app.set_look("legacy")
        self.pump(0.2)
        self.assertFalse(any(app.clock.running((e, "round")) for e in edges), "they stop with the page they were on")
        self.assertEqual((app.shelf._edges, app.shelf.banner._edge), ({}, None), "the legacy look has none")
        app.quit()
        self.app = None

    def test_the_light_behind_the_page(self):
        """The modern look's light drifting behind the whole page (unless Settings has it off): the banner shows it rather
        than a light of its own, the panels stand on it with their edges' light see-through, and a panel half scrolled out
        of sight is still laid into it."""
        app = self.make(look="modern")
        tasks = self.some(app)
        for t in self.add_tasks(12):
            t.status, t.completed_at = Status.COMPLETED, time.time()
        app.refresh()
        self.pump(0.3)
        sh = app.shelf
        page = sh.page_light
        self.assertIsNotNone(page)
        self.assertTrue(app.clock.running((page, "drift")))
        self.assertFalse(app.clock.running((sh.banner, "light")), "the banner is a window onto it")
        self.assertTrue(sh._edges and not any(e._solid for e in sh._edges.values()))
        at = page.offset
        self.pump(1.0)
        self.assertNotEqual(page.offset, at, "it drifts")
        cv = sh.canvas
        a, b = sh.panels[-1]
        cv.yview_moveto((a + (b - a) / 2) / float(cv.cget("scrollregion").split()[3]))
        sh.draw(force=True)  # (the last panel's top out of sight)
        self.pump(0.1)
        self.assertLess(a, cv.canvasy(0))
        before = len(cv.find_all())
        sh.draw(force=True)
        self.assertEqual(len(cv.find_all()), before, "drawn again, nothing piles up")
        tasks[0].status = Status.DOWNLOADING
        with mock.patch.object(app.manager, "total_speed", return_value=50e6):
            app.refresh()
            self.pump(1.5)
        self.assertGreater(page.target, page.RATE[0], "faster while downloads run")
        app.quit()
        self.app = None
        for settings in ({"look": "legacy"}, {"page_light": False}):
            with self.subTest(**settings):
                app = self.make(**settings)
                self.assertIsNone(app.shelf.page_light)
                app.quit()
                self.app = None

    def test_the_outline_is_for_the_keyboard(self):
        """A row chosen with the mouse is highlighted; one come to with the keys has the keyboard's outline too (always, with
        the stronger outline asked for)."""
        for strong in (False, True):
            with self.subTest(strong=strong):
                app = self.make(strong_focus=strong)
                a, *_ = self.some(app)
                sh = app.shelf
                with mock.patch.object(sh, "focus_get", return_value=sh.canvas), \
                        mock.patch.object(sh, "_highlight", wraps=sh._highlight) as drawn:
                    sh._press(self.at(app, a))
                    sh.draw(force=True)
                    rings = [c for c in drawn.call_args_list if c.kwargs.get("ring")]
                    self.assertEqual(bool(rings), strong)
                    self.assertTrue([c for c in drawn.call_args_list if c.kwargs.get("fill") == app.theme.c["select"]])
                    drawn.reset_mock()
                    sh._step(1, None)
                    sh.draw(force=True)
                    self.assertTrue([c for c in drawn.call_args_list if c.kwargs.get("ring")])
                app.quit()
                self.app = None

    def test_what_screen_readers_hear(self):
        app = self.make()
        a, *_ = self.some(app)
        said = reader.describe(app.shelf.canvas)
        self.assertEqual((said.role, said.name), (reader.LIST, "Downloads"))
        app.shelf._choose(a.id)
        said = reader.describe(app.shelf.canvas)
        self.assertEqual(said.role, reader.ITEM)
        self.assertTrue(said.name.startswith(f"{a.filename}, Up next"), said.name)
        self.assertEqual(said.value, "1 of 5")

    def test_in_spanish(self):
        from downstream.ui import wording

        wording.install()
        i18n.set_language("es")
        self.addCleanup(i18n.set_language, "en")
        app = self.make(language="es")
        self.some(app)
        cv = app.shelf.canvas
        words = [cv.itemcget(i, "text") for i in cv.find_all() if cv.type(i) == "text"]
        self.assertIn("A continuación", words)
        self.assertIn("EN COLA", words)

    def test_it_keeps_up_without_redrawing_for_nothing(self):
        app = self.make()
        self.some(app)
        with mock.patch.object(app.shelf.canvas, "delete", wraps=app.shelf.canvas.delete) as cleared:
            for _ in range(5):
                app.refresh()
        self.assertEqual(cleared.call_count, 0)


for name in [n for n in dir(WindowTests) if n.startswith("test_")]:  # (the others run in test_looks)
    if name not in WindowTests.__dict__:
        setattr(WindowTests, name, None)


if __name__ == "__main__":
    unittest.main()
