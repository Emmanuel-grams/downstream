"""Extracting finished zip and tar archives."""

import io
import os
import sys
import tarfile
import time
import zipfile
from unittest import mock

from downstream.engine import Status, extract
from tests.test_engine import EngineTestCase


def make_zip(entries: dict[str, bytes], password_flag: bool = False) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, data in entries.items():
            zf.writestr(zipfile.ZipInfo(name, date_time=(2024, 5, 6, 7, 8, 10)), data)
    data = bytearray(buf.getvalue())
    if password_flag:  # (zipfile won't write it: set the "encrypted" bit in each header by hand)
        for signature, offset in ((b"PK\x03\x04", 6), (b"PK\x01\x02", 8)):
            i = data.find(signature)
            while i != -1:
                data[i + offset] |= 0x1
                i = data.find(signature, i + 4)
    return bytes(data)


def make_tar(entries: dict[str, bytes], links: dict[str, str] | None = None) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        for name, data in entries.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tf.addfile(info, io.BytesIO(data))
        for name, target in (links or {}).items():
            info = tarfile.TarInfo(name)
            info.type, info.linkname = tarfile.SYMTYPE, target
            tf.addfile(info)
    return buf.getvalue()


class ExtractTests(EngineTestCase):
    def serve(self, name: str, data: bytes) -> str:
        path = f"/blob/{name}"
        self.server.httpd.blobs[path] = data
        return path

    def events(self):
        out = []
        while not self.mgr.events.empty():
            out.append(self.mgr.events.get_nowait())
        return out

    def test_kinds(self):
        self.assertEqual(extract.archive_kind("a.ZIP"), "zip")
        self.assertEqual(extract.archive_kind("a.tar.gz"), "tar")
        self.assertEqual(extract.archive_kind("a.tgz"), "tar")
        self.assertIsNone(extract.archive_kind("a.iso"))
        self.assertEqual(extract._folder_name("photos.tar.xz"), "photos")

    def test_a_zip_set_to_be_extracted(self):
        data = make_zip({"readme.txt": b"hello", "docs/guide.pdf": b"%PDF-1", "../escape.txt": b"no",
                         "empty/": b""})
        task = self.download(self.serve("bundle.zip", data), when_done="extract")
        self.assertEqual(task.status, Status.COMPLETED)
        deadline = time.monotonic() + 5
        while not task.extracted_to and time.monotonic() < deadline:
            time.sleep(0.05)
        folder = task.extracted_to
        self.assertEqual(os.path.basename(folder), "bundle")
        with open(os.path.join(folder, "readme.txt"), "rb") as f:
            self.assertEqual(f.read(), b"hello")
        self.assertTrue(os.path.exists(os.path.join(folder, "docs", "guide.pdf")))
        self.assertFalse(os.path.exists(os.path.join(self.settings.download_dir, "escape.txt")), "nothing escapes")
        self.assertTrue(any("left out 1" in m for _, m in task.log_lines), list(task.log_lines))
        self.assertEqual(time.localtime(os.path.getmtime(os.path.join(folder, "readme.txt")))[:3], (2024, 5, 6))
        if sys.platform == "win32":
            self.assertTrue(os.path.exists(os.path.join(folder, "readme.txt") + ":Zone.Identifier"),
                            "marked as from the internet, like the archive")
        self.assertTrue(os.path.exists(task.path), "the archive is kept")
        self.assertIn(("extracted", task), self.events())
        again = self.download(self.serve("bundle2/bundle.zip", data), when_done="extract")
        deadline = time.monotonic() + 5
        while not again.extracted_to and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertEqual(os.path.basename(again.extracted_to), "bundle (1)", "never into an existing folder")

    def test_a_python_that_cannot_do_it_safely(self):
        path = os.path.join(self.tmp, "a.tar")
        with tarfile.open(path, "w") as tf:
            tf.add(__file__, "a.py")
        with mock.patch.object(extract, "tarfile", mock.Mock(spec=["open"])):
            with self.assertRaises(extract.ExtractError):
                extract.extract(path)
        self.assertEqual(os.listdir(self.tmp).count("a"), 0)

    def test_the_setting_extracts_tar_and_deletes_the_archive(self):
        self.settings.auto_extract, self.settings.extract_delete = True, True
        data = make_tar({"src/main.py": b"print(1)\n", "/etc/passwd-copy": b"x"}, links={"link": "/etc/hosts"})
        task = self.download(self.serve("project.tar.gz", data))
        deadline = time.monotonic() + 5
        while not task.extracted_to and time.monotonic() < deadline:
            time.sleep(0.05)
        folder = task.extracted_to
        self.assertTrue(os.path.exists(os.path.join(folder, "src", "main.py")))
        self.assertFalse(os.path.lexists(os.path.join(folder, "link")), "a link pointing outside is left out")
        self.assertFalse(os.path.exists(os.path.join(self.settings.download_dir, "project.tar.gz")), "deleted")
        self.assertEqual(task.filename, "project", "the download is the folder now")
        plain = self.download(self.serve("notes.zip", make_zip({"a.txt": b"a"})), when_done="open")
        time.sleep(0.5)
        self.assertEqual(plain.extracted_to, "", "not when it's set to be opened instead")

    def test_what_isnt_extracted(self):
        locked = self.download(self.serve("locked.zip", make_zip({"a.txt": b"a"}, password_flag=True)),
                               when_done="extract")
        broken = self.download(self.serve("broken.zip", b"PK\x03\x04 not really a zip"), when_done="extract")
        time.sleep(0.8)
        self.assertTrue(any("protected with a password" in m for _, m in locked.log_lines))
        self.assertTrue(any("couldn't be extracted" in m for _, m in broken.log_lines))
        self.assertFalse(os.path.exists(os.path.join(self.settings.download_dir, "broken")), "nothing half-made")
        kinds = [k for k, _ in self.events()]
        self.assertEqual(kinds.count("extract_failed"), 2)
