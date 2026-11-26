import gc
import hashlib
import os
import tempfile
import threading
import time
import tkinter as tk
import unittest

from downstream import hashes
from downstream.engine.errors import StopRequested
from downstream.engine.task import Status, compute_checksum
from downstream.hashes import Cancelled, compute_hashes, known_hashes, parse_hash

EMPTY_SHA256 = "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
EMPTY_MD5 = "d41d8cd98f00b204e9800998ecf8427e"


class ParseHashTests(unittest.TestCase):
    def test_bare_hashes_of_each_length(self):
        self.assertEqual(parse_hash(EMPTY_MD5.upper()), ("md5", EMPTY_MD5))
        self.assertEqual(parse_hash(f"  {EMPTY_SHA256}\n"), ("sha256", EMPTY_SHA256))
        self.assertEqual(parse_hash("da39a3ee5e6b4b0d3255bfef95601890afd80709")[0], "sha1")
        self.assertEqual(parse_hash("ab" * 64)[0], "sha512")

    def test_as_download_pages_write_them(self):
        for text in (f"SHA256: {EMPTY_SHA256.upper()}",
                     f"{EMPTY_SHA256}  ubuntu-24.04-desktop-amd64.iso",  # sha256sum's format
                     f"{EMPTY_SHA256} *setup.exe",
                     f"SHA-256 checksum ({EMPTY_SHA256})",
                     "E3B0C442 98FC1C14 9AFBF4C8 996FB924 27AE41E4 649B934C A495991B 7852B855 cafe",  # groups
                     ":".join(EMPTY_SHA256[i:i + 2] for i in range(0, 64, 2))):  # E3:B0:C4:...
            self.assertEqual(parse_hash(text), ("sha256", EMPTY_SHA256), text)
        # Both listed: the first one wins.
        self.assertEqual(parse_hash(f"MD5: {EMPTY_MD5}\nSHA-256: {EMPTY_SHA256}"), ("md5", EMPTY_MD5))

    def test_not_hashes(self):
        for text in ("", None, "   ", "no hash here", EMPTY_SHA256[:-1], EMPTY_SHA256 + "0", "g" * 64):
            self.assertIsNone(parse_hash(text), text)


class ComputeHashesTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.dir.name, "file.bin")
        self.data = os.urandom(1_000_003)
        with open(self.path, "wb") as f:
            f.write(self.data)

    def tearDown(self):
        self.dir.cleanup()

    def test_one_read_for_both(self):
        seen = []
        values = compute_hashes(self.path, ["md5", "sha256"], progress=lambda done, total: seen.append((done, total)),
                                block=64 * 1024)
        self.assertEqual(values, {"md5": hashlib.md5(self.data).hexdigest(),
                                  "sha256": hashlib.sha256(self.data).hexdigest()})
        self.assertEqual(len(seen), 16, "one progress report per block")
        self.assertEqual(seen[-1], (len(self.data), len(self.data)))
        self.assertEqual([d for d, _ in seen], sorted(d for d, _ in seen))

    def test_empty_file(self):
        empty = os.path.join(self.dir.name, "empty")
        open(empty, "wb").close()
        self.assertEqual(compute_hashes(empty, ["md5", "sha256"]), {"md5": EMPTY_MD5, "sha256": EMPTY_SHA256})

    def test_stopping(self):
        stop = threading.Event()
        with self.assertRaises(Cancelled):
            compute_hashes(self.path, ["sha512"], progress=lambda *_: stop.set(), stop=stop, block=64 * 1024)
        self.assertNotIn("sha512", known_hashes(self.path), "a stopped run isn't remembered")
        stop = threading.Event()
        stop.set()
        with self.assertRaises(StopRequested):  # what the download engine expects
            compute_checksum(self.path, "sha1", stop)

    def test_remembered_until_the_file_changes(self):
        compute_hashes(self.path, ["md5", "sha256"])
        self.assertEqual(set(known_hashes(self.path)), {"md5", "sha256"})
        reads = []
        again = compute_hashes(self.path, ["sha256", "md5"], progress=lambda *a: reads.append(a))
        self.assertEqual(reads, [], "nothing is read again")
        self.assertEqual(again["md5"], hashlib.md5(self.data).hexdigest())
        # Asking for another type reads the file once more, for that type only.
        both = compute_hashes(self.path, ["sha1", "md5"], progress=lambda *a: reads.append(a))
        self.assertTrue(reads)
        self.assertEqual(both["sha1"], hashlib.sha1(self.data).hexdigest())
        with open(self.path, "ab") as f:
            f.write(b"more")
        self.assertEqual(known_hashes(self.path), {})
        self.assertEqual(compute_hashes(self.path, ["md5"])["md5"], hashlib.md5(self.data + b"more").hexdigest())


class _Manager:
    def __init__(self, tasks):
        self.lock = threading.Lock()
        self.tasks = tasks
        self.dirty = 0

    def mark_dirty(self):
        self.dirty += 1


class _Task:
    def __init__(self, path):
        self.path, self.status = path, Status.COMPLETED
        self.checksum_type = self.checksum_value = self.checksum_actual = ""
        self.checksum_ok = None
        self.lines = []

    def log(self, line):
        self.lines.append(line)


class _App:
    """What the hash window uses of the main window."""

    def __init__(self, root, theme, tasks):
        self.root, self.theme = root, theme
        self.manager = _Manager(tasks)
        self.clipboard = ""
        self.refreshed = 0

    def read_clipboard(self):
        return self.clipboard

    def refresh(self):
        self.refreshed += 1


class HashDialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            cls.root = tk.Tk()
        except tk.TclError as e:
            raise unittest.SkipTest(str(e))
        cls.root.withdraw()
        from downstream.ui.theme import Theme

        cls.theme = Theme(cls.root, "dark")
        cls.theme.apply()

    @classmethod
    def tearDownClass(cls):
        gc.collect()
        cls.root.destroy()

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.data = os.urandom(300_000)
        self.path = os.path.join(self.dir.name, "setup.exe")
        with open(self.path, "wb") as f:
            f.write(self.data)
        self.task = _Task(self.path)
        self.app = _App(self.root, self.theme, [self.task])
        self.windows = []

    def tearDown(self):
        from downstream.ui.dialogs import HashDialog

        for w in self.windows:
            if w.winfo_exists():
                w.cancel()
        self.root.update()
        self.assertEqual(HashDialog._windows, {})
        self.dir.cleanup()

    def open(self, path=None, task=None):
        from downstream.ui.dialogs import HashDialog

        w = HashDialog.open(self.app, path or self.path, task)
        self.windows.append(w)
        return w

    def wait(self, w, kinds=("md5", "sha256")):
        end = time.time() + 10
        while time.time() < end and not all(k in w.results for k in kinds):
            self.root.update()
            time.sleep(0.02)
        self.root.update()
        self.assertTrue(all(k in w.results for k in kinds), w.results)

    def test_shows_both_and_compares(self):
        w = self.open()
        self.assertIs(w.task, self.task, "the download is found from the file's path")
        self.wait(w)
        self.assertEqual(w.rows["md5"]["var"].get(), hashlib.md5(self.data).hexdigest())
        self.assertEqual(w.rows["sha256"]["var"].get(), hashlib.sha256(self.data).hexdigest())
        self.assertIn("Read", w.progress_label.cget("text"))

        w.expect_var.set("SHA256: " + hashlib.sha256(self.data).hexdigest().upper())
        self.assertIn("Matches the SHA-256", w.result_text.cget("text"))
        self.assertTrue(w.rows["sha256"]["mark"].cget("text"))
        self.assertTrue(self.task.checksum_ok)
        self.assertEqual(self.task.checksum_type, "sha256")
        self.assertEqual(self.app.manager.dirty, 1)

        w.expect_var.set("0" * 32)
        self.assertIn("Doesn't match the MD5", w.result_text.cget("text"))
        self.assertTrue(self.task.checksum_ok, "a mismatch doesn't overwrite the download's checksum")
        w.expect_var.set("abc123")
        self.assertIn("6 characters so far", w.result_text.cget("text"))
        w.expect_var.set("not a hash at all")
        self.assertIn("isn't a hash", w.result_text.cget("text"))

    def test_other_hash_types_are_worked_out_when_pasted(self):
        w = self.open()
        self.wait(w)
        w.expect_var.set(hashlib.sha1(self.data).hexdigest())
        self.assertIn("sha1", w.rows)
        self.wait(w, ("sha1",))
        self.assertIn("Matches the SHA-1", w.result_text.cget("text"))

    def test_prefilled_from_the_clipboard_and_reused(self):
        self.app.clipboard = "SHA-256: " + hashlib.sha256(self.data).hexdigest()
        w = self.open()
        self.assertIn("clipboard", w.hint.cget("text"))
        self.wait(w)
        self.assertIn("Matches", w.result_text.cget("text"))
        self.assertIs(self.open(), w, "asking again brings back the same window")

    def test_missing_file(self):
        gone = os.path.join(self.dir.name, "gone.zip")
        w = self.open(gone)
        end = time.time() + 5
        while time.time() < end and "Can't read" not in w.progress_label.cget("text"):
            self.root.update()
            time.sleep(0.02)
        self.assertIn("isn't there any more", w.progress_label.cget("text"))

    def test_closing_stops_the_work(self):
        w = self.open()
        stop = w._job[0]
        w.cancel()
        self.assertTrue(stop.is_set())


if __name__ == "__main__":
    unittest.main()
