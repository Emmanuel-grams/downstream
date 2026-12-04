"""Tags and notes, changing several downloads at once, and the history."""

import os
import time
import tkinter as tk
import unittest
from pathlib import Path
from unittest import mock

from downstream import backup, history
from downstream.engine import Status
from downstream.engine.task import DownloadTask
from downstream.ui import dialogs, library, widgets

from . import test_looks
from .test_everyday import Everyday


class TagTests(unittest.TestCase):
    def test_typed_ones(self):
        for text, tags in (("", []), (" , ,", []), ("Work, home", ["Work", "home"]), ("#work,  WORK , big  files", ["Work", "big files"]),
                           ("x" * 50, ["x" * 30]), (",".join(map(str, range(30))), [str(n) for n in range(12)])):
            self.assertEqual(library.tags_in(text, ["Work"]), tags, text)

    def test_all_of_them(self):
        tasks = [DownloadTask("https://e.com/a", "x", "a") for _ in range(3)]
        tasks[0].tags, tasks[1].tags = ["b", "c"], ["c"]
        self.assertEqual(library.all_tags(tasks), ["c", "b"])

    def test_kept_and_encrypted(self):
        t = DownloadTask("https://e.com/a", "x", "a")
        t.manager = mock.Mock(settings=mock.Mock(encrypt_names=True))
        t.tags, t.note = ["secret project"], "for Sam"
        with mock.patch("downstream.engine.task.portable", return_value=False):
            data = t.to_dict()
        self.assertNotIn("tags", data)
        self.assertNotIn("note", data)
        back = DownloadTask.from_dict(data)
        self.assertEqual((back.tags, back.note), (["secret project"], "for Sam"))
        for odd in ("x", None, [1, "", "a,b", "fine"]):
            t.tags = odd
            t.note = 5
            t.sane()
            self.assertEqual((t.tags, t.note), (["fine"] if isinstance(odd, list) else [], ""))


class HistoryTests(Everyday):
    def test_what_finishes_is_there(self):
        t = self.download("/file/20000/h.bin")
        (e,) = self.mgr.history.entries()
        self.assertEqual((e["name"], e["url"], e["folder"], e["size"]), ("h.bin", t.url, t.folder, 20000))
        self.mgr.remove([t])
        self.assertEqual(len(self.mgr.history.entries()), 1)  # (it's for longer than the list)
        folder = Path(self.tmp) / "history"
        (path,) = folder.iterdir()
        self.assertEqual(path.stem, time.strftime("%Y-%m"))
        self.assertNotIn(b"h.bin", path.read_bytes())
        again = history.History(folder)
        self.assertEqual(again.entries(), self.mgr.history.entries())

    def test_off_or_private(self):
        self.settings.keep_history = False
        self.download("/file/20000/a.bin")
        self.settings.keep_history, self.settings.private_requests = True, True
        self.download("/file/20000/b.bin")
        self.assertEqual(self.mgr.history.entries(), [])
        self.assertFalse((Path(self.tmp) / "history").exists())

    def test_months_removing_and_clearing(self):
        h = self.mgr.history
        t = DownloadTask("https://e.com/a", "C:\\x", "a")
        for at in (1_700_000_000, 1_750_000_000, 1_750_000_100):
            t.filename, t.completed_at = str(at), at
            h.add(t)
        h.add(t)  # (the same again)
        self.assertEqual([e["name"] for e in h.entries()], ["1750000100", "1750000000", "1700000000"])
        self.assertEqual(h.months(), [time.strftime("%Y-%m", time.localtime(x)) for x in (1_750_000_000, 1_700_000_000)])
        h.remove({h.entries()[2]["id"]})
        self.assertEqual(len(h.months()), 1)
        (Path(self.tmp) / "history" / "notes.json").write_text("{}")
        (Path(self.tmp) / "history" / "2020-01.json").write_text("nonsense")
        self.assertEqual(len(history.History(h.folder).entries()), 2)
        h.clear()
        self.assertEqual(h.entries(), [])
        self.assertTrue((Path(self.tmp) / "history" / "notes.json").exists())

    def test_searching_and_exporting(self):
        entries = [{"id": "1", "name": "=HYPERLINK(1).zip", "url": "https://e.com/a", "folder": "D:\\Big", "size": 5, "at": 1.7e9, "category": ""},
                   {"id": "2", "name": "film, one.mp4", "url": "https://f.com/b", "folder": "D:\\", "size": 6, "at": 1.7e9, "category": "Video"}]
        self.assertEqual([e["id"] for e in history.search(entries, "E.com big")], ["1"])
        self.assertEqual(len(history.search(entries, "")), 2)
        lines = history.as_csv(entries).splitlines()
        self.assertEqual(lines[0], "Name,Address,Folder,Bytes,Finished,Category")
        self.assertTrue(lines[1].startswith("'=HYPERLINK(1).zip,"))
        self.assertTrue(lines[2].startswith('"film, one.mp4",https://f.com/b,'))

    def test_what_another_pc_gets(self):
        t = self.add("/file/20000/h.bin", "paused")
        t.tags, t.note, t.priority = ["a"], "n", 1
        data = backup.make(self.mgr, False)
        self.assertNotIn("keep_history", data["settings"])
        (back,) = backup.tasks_from({**data, "tasks": [{**data["tasks"][0], "url": "https://e.com/other", "tags": ["a", 5], "priority": 9}]},
                                    self.mgr)
        self.assertEqual((back.tags, back.note, back.priority), (["a"], "n", 0))


class WindowTests(test_looks.WindowTests):
    def setUp(self):
        super().setUp()
        real = widgets.Dialog.show
        patch = mock.patch.object(widgets.Dialog, "show", lambda d, focus=None, wait=None: real(d, focus, False))
        patch.start()
        self.addCleanup(patch.stop)

    def test_tags_in_the_sidebar_and_the_list(self):
        for look in ("modernized", "legacy"):
            with self.subTest(look):
                app = self.make(look=look)
                a, b, c = self.add_tasks(3)
                app.refresh()
                self.assertFalse([k for k in app.side_items if k.startswith("tag:")])
                app.tree.selection_set(a.id, b.id)
                app.tag_selected("Work", True)
                self.pump(0.1)
                self.assertIn("tag:Work", app.side_items)
                self.assertEqual((a.tags, b.tags, c.tags), (["Work"], ["Work"], []))
                app.set_filter("tag:Work")
                self.assertEqual(app.visible_tasks(), [a, b])
                app.tree.selection_set(a.id)
                menu = app._tags_menu(app.root)
                self.assertTrue(app._tag_vars["Work"].get())
                del menu
                with mock.patch.object(library.TagDialog, "show", return_value=["Home", "Work"]):
                    app.new_tag()
                self.assertEqual(a.tags, ["Home", "Work"])
                app.set_layout(columns=["size", "tags", "note"])
                a.note = "two\nlines"
                app._row_cache.clear()
                app.refresh()
                self.pump(0.1)
                self.assertEqual(app.tree.item(a.id, "values")[-2:], ("Home, Work", "two lines"))
                app.set_filter("all")
                app.search_var.set("lines")
                self.assertEqual(app.visible_tasks(), [a])
                app.search_var.set("hom")
                self.assertEqual(app.visible_tasks(), [a])
                app.search_var.set("")
                app.set_filter("tag:Home")
                app.tree.selection_set(a.id)
                app.tag_selected("Home", False)
                self.pump(0.1)
                self.assertNotIn("tag:Home", app.side_items)
                self.assertEqual(app.filter_key, "all")  # (its tag is gone)
                app.set_theme("light")
                self.pump(0.2)
                app.set_theme("dark")
                app.manager.tasks.clear()
                app.quit()
                self.app = None

    def test_in_properties(self):
        app = self.make()
        (t,) = self.add_tasks(1)
        t.tags = ["Work"]
        d = dialogs.PropertiesDialog(app, t)
        self.pump(0.1)
        d.tags.toggle("Work")
        self.assertEqual(d.tags.value(), [])
        d.tags.var.set("home, #Big")
        d.note_text.set("Remember this")
        d._save()
        self.assertEqual((t.tags, t.note), (["home", "Big"], "Remember this"))

    def test_changing_several(self):
        for look in ("modernized", "legacy"):
            with self.subTest(look):
                app = self.make(look=look)
                qid = app.manager.add_queue("Films")
                a, b, c = self.add_tasks(3)
                a.speed_limit = 5
                b.downloaded, b.tags = 10, ["old"]
                d = library.SeveralDialog(app, [a, b, c])
                self.pump(0.1)
                self.assertTrue(all(v.get() == library.AS_IS for v in d.vars.values()))
                d._ok()
                self.assertEqual((a.speed_limit, b.priority, c.queue), (5, 0, ""))  # (nothing was chosen)
                d = library.SeveralDialog(app, [a, b, c])
                for key, value in (("queue", "Films"), ("priority", "High"), ("connections", "4"), ("limit", "nonsense"),
                                   ("order", "Yes"), ("when", "Extract it")):
                    d.vars[key].set(value)
                d.tags.var.set("new")
                d.folder.set("relative")
                with mock.patch.object(library, "show_message") as said:
                    d._ok()
                    d.vars["limit"].set("500 KB/s")
                    d._ok()
                self.assertEqual(said.call_count, 2)
                where = os.path.join(os.path.dirname(a.folder), "elsewhere")
                d.folder.set(where)
                before = b.folder
                d._ok()
                for t in (a, b, c):
                    self.assertEqual((t.queue, t.priority, t.connections, t.speed_limit, t.sequential, t.when_done),
                                     (qid, 1, 4, 512_000, True, "extract"))
                self.assertEqual((a.tags, b.tags), (["new"], ["old", "new"]))
                self.assertEqual((a.folder, b.folder, c.folder), (where, before, where))  # (b has begun)
                app.tree.selection_set(a.id, b.id)
                with mock.patch.object(library, "SeveralDialog") as several:
                    app.properties_selected()
                self.assertTrue(several.called)
                app.manager.remove_queue(qid)
                app.quit()
                self.app = None

    def test_the_history(self):
        for look in ("modernized", "legacy"):
            with self.subTest(look):
                app = self.make(look=look)
                h = app.manager.history
                t = DownloadTask("https://e.com/one.zip", os.path.dirname(__file__), "one.zip")
                for n, name in enumerate(("one.zip", os.path.basename(__file__), "three.mp4")):
                    t.filename, t.completed_at, t.size = name, 1_750_000_000 + n, 1000
                    h.add(t)
                d = app.history_dialog()
                self.pump(0.2)
                self.assertEqual([d.list.item(i, "values")[0] for i in d.list.get_children()],
                                 ["three.mp4", os.path.basename(__file__), "one.zip"])
                self.assertEqual(d.count.cget("text"), "3 downloads")
                first, second, third = d.list.get_children()
                d.list.selection_set(second)
                self.pump(0.1)
                self.assertTrue(d.one[0].instate(["!disabled"]))
                d.list.selection_set(third)
                self.pump(0.1)
                self.assertTrue(d.one[0].instate(["disabled"]) and d.some[0].instate(["!disabled"]))
                with mock.patch.object(app, "add_dialog") as add:
                    d._again()
                self.assertEqual(add.call_args.kwargs["url"], "https://e.com/one.zip")
                d.list.selection_set(first, third)
                with mock.patch.object(app.manager, "add") as add:
                    d._again()
                self.assertEqual(add.call_count, 2)
                d.search.set("mp4")
                self.pump(0.4)
                self.assertEqual(len(d.list.get_children()), 1)
                path = os.path.join(str(h.folder.parent), "out.csv")
                with mock.patch.object(library.filedialog, "asksaveasfilename", return_value=path):
                    d._export()
                with open(path, encoding="utf-8-sig") as f:
                    self.assertEqual(len(f.read().splitlines()), 2)
                d.search.set("")
                self.pump(0.4)
                d.list.selection_set(first)
                d._remove()
                self.assertEqual(len(h.entries()), 2)
                with mock.patch.object(library, "ask_yes_no", return_value=True):
                    d._clear()
                self.assertEqual((h.entries(), d.count.cget("text")), ([], "Nothing yet"))
                d.keep.set(False)
                d._keep()
                self.assertFalse(app.settings.keep_history)
                app.settings.keep_history = True
                app.quit()
                self.app = None


for name in [n for n in dir(WindowTests) if n.startswith("test_")]:  # (the others run in test_looks)
    if name not in WindowTests.__dict__:
        setattr(WindowTests, name, None)


if __name__ == "__main__":
    unittest.main()
