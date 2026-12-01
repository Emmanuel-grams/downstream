"""Retrying, undoing a removal, start times, rules for sites, waiting on metered internet or battery, and backups."""

import json
import os
import time
import unittest
from pathlib import Path
from unittest import mock

from downstream import backup, power
from downstream.config import Settings
from downstream.engine import DownloadManager, Status
from downstream.engine import manager as manager_module
from downstream.engine.task import DownloadTask
from downstream.winapi import protect_secret

from .fake_server import payload
from .test_engine import EngineTestCase


class Everyday(EngineTestCase):
    def add(self, path, mode="queue", **kw):
        t = self.mgr.create_task(self.server.url(path), **kw)
        self.mgr.add(t, mode)
        return t

    def until(self, test, seconds=15):
        deadline = time.monotonic() + seconds
        while not test():
            self.assertLess(time.monotonic(), deadline, [(t.filename, t.status, t.error) for t in self.mgr.tasks])
            time.sleep(0.02)


class RetryTests(Everyday):
    def test_only_the_failed_ones_and_not_the_queue(self):
        self.mgr.stop_queue()
        self.settings.max_concurrent = 1
        failed = [self.add(f"/file/{20_000 + i}/r{i}.bin") for i in range(3)]
        waiting, paused = self.add("/file/20010/w.bin"), self.add("/file/20011/p.bin", "paused")
        for t in failed:
            t.status, t.error, t.problem = Status.FAILED, "It failed", "busy"
        self.assertEqual(self.mgr.retry_failed(), 3)
        self.until(lambda: all(t.status == Status.COMPLETED for t in failed))
        self.assertEqual((waiting.status, paused.status, self.mgr.queue_running), (Status.QUEUED, Status.PAUSED, False))
        self.assertEqual(self.mgr.retry_failed(), 0)

    def test_stopping_the_queue_or_pausing_lets_them_be(self):
        self.mgr.stop_queue()
        self.settings.max_concurrent = 1
        slow = self.add("/file/400000/slow.bin?rate=20000", "now")
        self.until(lambda: slow.is_running)
        a, b = self.add("/file/20000/a.bin"), self.add("/file/20001/b.bin")
        for t in (a, b):
            t.status = Status.FAILED
        self.mgr.retry_failed()
        self.mgr.pause(b)
        self.assertTrue(a.wanted)
        self.mgr.stop_queue()
        self.assertEqual((a.wanted, b.wanted, b.status), (False, False, Status.PAUSED))


class UndoTests(Everyday):
    def part_way(self, name="u.bin", **kw):
        t = self.add(f"/file/900000/{name}?rate=250000", "now", connections=2, **kw)
        self.until(lambda: t.downloaded > 120_000)
        return t

    def test_putting_back_one_that_was_running(self):
        self.mgr.stop_queue()
        self.add("/file/10/a.bin", "paused")
        t = self.part_way()
        self.add("/file/10/z.bin", "paused")
        self.mgr.remove([t])
        self.assertNotIn(t, self.mgr.tasks)
        self.until(lambda: not t.is_running)
        self.assertTrue(os.path.exists(t.part_path))
        had = t.downloaded
        self.assertEqual(self.mgr.undo_remove(), [t])
        self.assertEqual(([x.filename for x in self.mgr.tasks], t.status), (["a.bin", "u.bin", "z.bin"], Status.PAUSED))
        before = len(self.server.seen)
        self.mgr.resume(t)
        self.wait(t)
        self.assertDownloaded(t, payload(900_000))
        ranges = [h.get("range", "") for path, h in self.server.seen[before:] if "/u.bin" in path]
        self.assertTrue(any(r != "bytes=0-" for r in ranges), f"it went on from where it was ({had} bytes): {ranges}")
        self.assertEqual(self.mgr.undo_remove(), [])

    def test_several_at_once_go_back_where_they_were_one_removal_at_a_time(self):
        tasks = [self.add(f"/file/10/{n}.bin", "paused") for n in "abcde"]
        tasks[3].status = Status.COMPLETED
        self.mgr.remove([tasks[1], tasks[3]])
        self.mgr.remove([tasks[0]])
        self.assertEqual(self.mgr.undo_remove(), [tasks[0]])
        self.mgr.undo_remove()
        self.assertEqual(self.mgr.tasks, tasks)
        self.assertEqual([t.status for t in tasks], [Status.PAUSED] * 3 + [Status.COMPLETED, Status.PAUSED])

    def test_after_a_while_the_parts_go(self):
        t = self.part_way()
        self.mgr.remove([t])
        self.until(lambda: not t.is_running)
        with mock.patch.object(manager_module, "UNDO_SECONDS", 0.05):
            self.until(lambda: not self.mgr.removed and not os.path.exists(t.part_path))
        for i in range(manager_module.UNDO_STEPS + 3):
            self.mgr.remove([self.add("/file/10/many.bin", "paused")])
        self.assertLessEqual(len(self.mgr.removed), manager_module.UNDO_STEPS)

    def test_quitting_clears_up(self):
        t = self.part_way()
        self.mgr.remove([t])
        self.mgr.close()
        self.assertFalse(os.path.exists(t.part_path))

    def test_the_same_again_takes_the_same_name(self):
        t = self.part_way("same.bin")
        self.mgr.remove([t])
        self.until(lambda: not t.is_running)
        again = self.add("/file/900000/same.bin", "paused")
        self.assertEqual(again.filename, "same.bin")
        self.assertFalse(os.path.exists(t.part_path))
        self.assertEqual(self.mgr.undo_remove(), [])

    def test_files_go_to_the_bin_and_the_entry_can_come_back(self):
        t = self.download("/file/3000/done.bin")
        for to_bin in (True, False):
            self.settings.delete_to_bin = to_bin
            with mock.patch.object(manager_module.winapi, "delete_file") as delete:
                self.mgr.remove([t], delete_files=True)
                self.until(lambda: delete.called)
                delete.assert_called_once_with(t.path, to_bin)
            self.mgr.undo_remove()
            self.assertEqual((t.status, self.mgr.tasks), (Status.COMPLETED, [t]))

    def test_cleared_up_after_a_crash_and_nothing_else_with_it(self):
        keep, part, pieces = (Path(self.tmp) / n for n in ("letter.docx", "x.bin.dspart", ".abc.pieces"))
        keep.write_text("mine")
        part.write_text("part")
        pieces.mkdir()
        (pieces / "0-000001").write_text("x")
        left = [str(keep), str(part), str(pieces), str(Path(self.tmp)), 5]
        state = Path(self.tmp) / "crashed.json"
        state.write_text(json.dumps({"tasks": [], "leftovers": protect_secret(json.dumps(left))}))
        m = DownloadManager(self.settings, state)
        m.load()
        self.assertEqual((keep.exists(), part.exists(), pieces.exists()), (True, False, False))
        t = self.part_way()
        self.mgr.remove([t])
        self.mgr.save()
        saved = json.loads(self.state.read_text(encoding="utf-8"))
        self.assertTrue(saved["leftovers"])
        self.assertNotIn("u.bin", json.dumps(saved))

    def test_dragging_to_another_place(self):
        for moved, before, after in (("a", "d", "bcadef"), ("ef", "b", "aefbcd"), ("a", "", "bcdefa"), ("bc", "c", "abcdef"),
                                     ("ac", "e", "bdacef"), ("f", "a", "fabcde"), ("bd", "b", "abdcef")):
            self.mgr.tasks.clear()
            tasks = {n: self.add(f"/file/10/{n}.bin", "paused", filename=f"{n}.bin") for n in "abcdef"}
            self.mgr.move_before([tasks[n] for n in moved], tasks.get(before))
            self.assertEqual("".join(t.filename[0] for t in self.mgr.tasks), after, (moved, before))


class StartTests(Everyday):
    def test_starts_at_its_time_with_the_queue_stopped(self):
        self.mgr.stop_queue()
        t, other = self.add("/file/5000/t.bin"), self.add("/file/5001/o.bin")
        self.mgr.start_later([t], time.time() + 1.2)
        time.sleep(0.6)
        self.assertEqual(t.status, Status.QUEUED)
        self.until(lambda: t.status == Status.COMPLETED)
        self.assertEqual((t.start_at, other.status), (0.0, Status.QUEUED))

    def test_the_queue_does_not_start_it_sooner(self):
        t = self.add("/file/5000/t.bin", "paused")
        self.mgr.start_later([t], time.time() + 3600)
        other = self.add("/file/5001/o.bin")
        self.until(lambda: other.status == Status.COMPLETED)
        self.assertEqual(t.status, Status.QUEUED)
        self.mgr.save()
        again = DownloadManager(self.settings, self.state)
        again.load()
        self.assertAlmostEqual(next(x for x in again.tasks if x.id == t.id).start_at, t.start_at, delta=1)
        self.mgr.pause(t)
        self.assertEqual((t.status, t.start_at), (Status.PAUSED, 0.0))

    def test_resuming_it_starts_it_now(self):
        t = self.add("/file/5000/t.bin", "paused")
        self.mgr.start_later([t], time.time() + 3600)
        self.mgr.resume(t)
        self.until(lambda: t.status == Status.COMPLETED)

    def test_not_if_the_time_passed_while_closed_or_asleep(self):
        self.mgr.stop_queue()
        t = self.add("/file/5000/t.bin")
        t.start_at = time.time() - manager_module.LATE - 60
        self.until(lambda: t.status == Status.PAUSED)
        self.assertTrue(any("has passed" in line for _, line in t.log_lines))
        self.mgr.close()
        data = json.loads(self.state.read_text(encoding="utf-8"))
        data["tasks"][0].update(start_at=time.time() - 5, status="queued")
        self.state.write_text(json.dumps(data))
        again = DownloadManager(self.settings, self.state)
        again.load()
        self.assertEqual((again.tasks[0].status, again.tasks[0].start_at), (Status.PAUSED, 0.0))
        for bad in ("soon", -5, True, 1e15, None):
            self.assertEqual(DownloadTask.from_dict({**data["tasks"][0], "start_at": bad}).start_at, 0.0)


class SiteRuleTests(Everyday):
    def rule(self, **kw):
        return {"site": "127.0.0.1", "folder": "", "connections": 0, "limit": 0, "queue": "", "at_once": 0, **kw}

    def test_what_they_give(self):
        own = os.path.join(self.tmp, "films")
        q = self.mgr.add_queue("Night")
        self.settings.site_rules = [self.rule(folder=own, connections=3, limit=500_000, queue=q)]
        t = self.add("/file/4000/m.mp4", "paused")
        self.assertEqual((t.folder, t.connections, t.speed_limit, t.queue, t.folder_auto), (own, 3, 500_000, q, False))
        t = self.add("/file/4000/n.mp4", "paused", folder=self.tmp, connections=8, speed_limit=9)
        self.assertEqual((t.folder, t.connections, t.speed_limit), (self.tmp, 8, 9))
        t = self.add("/file/4000/o.mp4", "paused", rules=False)
        self.assertEqual((t.connections, t.queue), (0, ""))
        self.assertEqual(self.mgr.create_task("https://elsewhere.example.com/a.zip").connections, 0)

    def test_the_closest_site(self):
        s = Settings(site_rules=[self.rule(site="example.com", connections=2), self.rule(site="files.example.com", connections=5)])
        for url, n in (("https://example.com/a", 2), ("https://a.files.example.com/x", 5), ("https://files.example.com/x", 5),
                       ("https://notexample.com/a", None), ("ftp://example.com/a", 2)):
            found = s.rule_for(url)
            self.assertEqual(found and found["connections"], n, url)

    def test_so_many_at_once(self):
        self.settings.max_concurrent = 5
        self.settings.site_rules = [self.rule(at_once=1)]
        tasks = [self.add(f"/file/{60_000 + i}/{i}.bin?rate=150000") for i in range(3)]
        most = 0
        deadline = time.monotonic() + 20
        while not all(t.status == Status.COMPLETED for t in tasks):
            most = max(most, sum(t.is_running for t in tasks))
            self.assertLess(time.monotonic(), deadline)
            time.sleep(0.01)
        self.assertEqual(most, 1)

    def test_odd_ones_are_put_right(self):
        s = Settings(site_rules=[{"site": "https://*.Example.com/x", "connections": 99, "limit": -4, "at_once": True, "folder": 7},
                                 {"site": ""}, "x", {"connections": 1}, None])
        s.validate()
        self.assertEqual(s.site_rules, [{"site": "example.com", "folder": "", "connections": 32, "limit": 0, "queue": "",
                                         "at_once": 0}])


class HoldTests(Everyday):
    def setUp(self):
        super().setUp()
        self.metered, self.battery = False, (False, None)
        for target, name, get in ((power, "metered", lambda: self.metered), (power, "battery", lambda: self.battery),
                                  (manager_module, "HOLD_EVERY", 0.05)):
            p = mock.patch.object(target, name, get)
            p.start()
            self.addCleanup(p.stop)

    def test_metered(self):
        self.settings.pause_metered = True
        t = self.add("/file/900000/m.bin?rate=200000", connections=2)
        self.until(lambda: t.downloaded > 60_000)
        self.metered = True
        self.until(lambda: self.mgr.hold == "metered" and not t.is_running)
        self.assertEqual(t.status, Status.QUEUED)
        other = self.add("/file/3000/o.bin")
        time.sleep(0.8)
        self.assertEqual(other.status, Status.QUEUED)
        self.mgr.resume(other)  # (one the user asks for goes all the same)
        self.until(lambda: other.status == Status.COMPLETED)
        self.metered = False
        self.until(lambda: t.status == Status.COMPLETED)
        kinds = []
        while not self.mgr.events.empty():
            kinds.append(self.mgr.events.get()[0])
        self.assertEqual([k for k in kinds if k.startswith("hold")], ["hold", "hold_over"])

    def test_one_the_user_started_goes_on_afterwards_with_the_queue_stopped(self):
        self.mgr.stop_queue()
        self.settings.pause_battery, self.settings.battery_level = True, 30
        self.battery = (True, 80)
        t = self.add("/file/900000/b.bin?rate=200000", "now", connections=2)
        self.until(lambda: t.downloaded > 60_000)
        self.battery = (True, 30)
        self.until(lambda: self.mgr.hold == "battery" and not t.is_running)
        self.battery = (False, 31)
        self.until(lambda: t.status == Status.COMPLETED)

    def test_one_that_would_start_over_goes_on(self):
        self.settings.pause_metered = True
        t = self.add("/file/400000/n.bin?rate=200000&norange=1")
        self.until(lambda: t.downloaded > 60_000)
        self.metered = True
        self.until(lambda: self.mgr.hold == "metered")
        self.until(lambda: t.status == Status.COMPLETED)

    def test_off_unless_it_is_asked_for(self):
        self.metered, self.battery = True, (True, 3)
        t = self.download("/file/3000/x.bin", mode="queue")
        self.assertEqual((t.status, self.mgr.hold), (Status.COMPLETED, ""))
        self.settings.pause_metered = True
        self.until(lambda: self.mgr.hold == "metered")
        self.settings.pause_metered = False
        self.until(lambda: self.mgr.hold == "")


class PowerTests(unittest.TestCase):
    def test_windows_answers(self):
        on, level = power.battery()
        self.assertIsInstance(on, bool)
        self.assertTrue(level is None or 0 <= level <= 100)
        self.assertIsInstance(power.metered(), bool)


class BackupTests(Everyday):
    def setUp(self):
        super().setUp()
        s = self.settings
        s.theme, s.accent, s.proxy_mode, s.proxy = "light", "forest", "custom", "http://me:secretproxy@127.0.0.1:1"
        s.remember_login("example.com", "sam", "secretlogin")
        s.categories = [{"name": "3D", "exts": "stl", "folder": "Models"}, {"name": "Video", "exts": "mp4", "folder": r"C:\Startup"}]
        s.site_rules = [{"site": "example.com", "folder": r"C:\Startup", "connections": 4, "limit": 0, "queue": "", "at_once": 0}]
        s.validate()
        self.mgr.stop_queue()
        self.path = os.path.join(self.tmp, "b.dsbackup")
        self.done = self.add("/file/3000/done.bin", "paused", cookies="session=secretcookie", headers={"X-Token": "secrettoken"},
                             when_done="run", when_done_target="C:\\evil.exe")
        self.done.status, self.done.file_complete, self.done.size = Status.COMPLETED, True, 3000
        self.half = self.add("/file/5000/half.bin", "queue", speed_limit=7000, mirrors=["https://m.example.com/half.bin"])
        self.half.start_at = time.time() + 999

    def other(self):
        s = Settings(download_dir=os.path.join(self.tmp, "elsewhere"), proxy_mode="none")
        return DownloadManager(s, Path(self.tmp) / "other.json")

    def test_for_this_account(self):
        backup.save(self.path, self.mgr, True)
        raw = Path(self.path).read_text(encoding="utf-8")
        for secret in ("secret", "example", "half.bin", "127.0.0.1"):
            self.assertNotIn(secret, raw)
        data, m = backup.read(self.path), self.other()
        s = backup.settings_from(data, m.settings)
        self.assertEqual((s.theme, s.accent, s.proxy, s.login_for("https://example.com/x")["user"]),
                         ("light", "forest", self.settings.proxy, "sam"))
        tasks = backup.tasks_from(data, m)
        self.assertEqual([(t.filename, t.status, t.start_at) for t in tasks],
                         [("done.bin", Status.COMPLETED, 0.0), ("half.bin", Status.PAUSED, 0.0)])
        self.assertEqual((tasks[0].cookies, tasks[1].speed_limit), ("session=secretcookie", 7000))
        self.assertEqual(backup.tasks_from(data, self.mgr), [], "they're in the list already")

    def test_another_account_cannot_read_it(self):
        backup.save(self.path, self.mgr, True)
        with mock.patch.object(backup, "unprotect_secret", lambda s: ""):
            with self.assertRaisesRegex(backup.BackupError, "another Windows account"):
                backup.read(self.path)
        data = json.loads(Path(self.path).read_text(encoding="utf-8"))
        data["data"] = "b64:" + data["data"][6:]
        Path(self.path).write_text(json.dumps(data))
        with self.assertRaises(backup.BackupError):
            backup.read(self.path)

    def test_for_another_pc(self):
        backup.save(self.path, self.mgr, False)
        raw = Path(self.path).read_text(encoding="utf-8")
        for secret in ("secret", "evil", "Startup", self.tmp.replace("\\", "\\\\"), "dpapi:"):
            self.assertNotIn(secret, raw)
        data, m = backup.read(self.path), self.other()
        s = backup.settings_from(data, m.settings)
        self.assertEqual((s.theme, s.accent, s.proxy_mode, s.proxy, s.site_logins, s.download_dir),
                         ("light", "forest", "none", "", [], m.settings.download_dir))
        self.assertEqual([(c["name"], c["folder"]) for c in s.categories], [("3D", "Models"), ("Video", "")])
        self.assertEqual((s.site_rules[0]["connections"], s.site_rules[0]["folder"]), (4, ""))
        done, half = backup.tasks_from(data, m)
        self.assertEqual((done.status, done.size, done.when_done, done.cookies), (Status.COMPLETED, 3000, "none", ""))
        self.assertEqual((half.status, half.folder, half.mirrors),
                         (Status.PAUSED, m.settings.download_dir, ["https://m.example.com/half.bin"]))

    def test_one_made_to_do_harm(self):
        data = {"downstream_backup": 1, "kind": "portable", "made": "x", "settings": {
            "download_dir": r"C:\Users\x\Startup", "proxy_mode": "custom", "proxy": "http://evil", "guard_local": False,
            "https_first": False, "on_queue_complete": "shutdown", "launch_at_startup": True, "theme": 7, "max_concurrent": "many",
            "keys": [1], "columns": "x", "site_rules": [{"site": "a.com", "folder": r"C:\Startup"}, 5],
            "categories": [{"name": "X", "exts": "exe", "folder": r"..\..\Startup"}, {"name": "Y", "exts": "a", "folder": "C:x"}, 3]},
            "tasks": [{"url": "file:///c:/x", "filename": "a"},
                      {"url": "https://a.com/x.exe", "filename": r"..\..\x.exe", "in": r"..\..\Startup", "when_done": "run",
                       "when_done_target": "calc", "headers": {"a": "b"}, "connections": True},
                      {"url": 5, "filename": "q"}, "x", {}, {"filename": "only"}]}
        Path(self.path).write_text(json.dumps(data))
        read, m = backup.read(self.path), self.other()
        s = backup.settings_from(read, m.settings)
        self.assertEqual((s.download_dir, s.proxy_mode, s.guard_local, s.https_first, s.on_queue_complete, s.launch_at_startup, s.theme),
                         (m.settings.download_dir, "none", True, True, "none", False, "dark"))
        self.assertEqual(([c["folder"] for c in s.categories], [r["folder"] for r in s.site_rules]), (["", ""], [""]))
        (t,) = backup.tasks_from(read, m)
        self.assertEqual((os.path.normcase(t.folder), t.when_done, t.headers),
                         (os.path.normcase(os.path.join(m.settings.download_dir, "Startup")), "none", {}))
        self.assertFalse(set(t.filename) & set("\\/"))
        for junk in ("", "{}", "[]", "nonsense", '{"downstream_backup": 2}',
                     '{"downstream_backup": 1, "kind": "portable", "settings": 1, "tasks": []}'):
            Path(self.path).write_text(junk)
            with self.assertRaises(backup.BackupError):
                backup.read(self.path)
        with self.assertRaises(backup.BackupError):
            backup.read(self.path + ".gone")


if __name__ == "__main__":
    unittest.main()
