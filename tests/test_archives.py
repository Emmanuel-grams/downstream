"""7z and rar archives, and testing any kind for damage."""

import io
import os
import shutil
import struct
import subprocess
import tarfile
import tempfile
import threading
import unittest
import zipfile
import zlib
from unittest import mock

from downstream.engine import Status, extract, libarchive

from .test_engine import EngineTestCase

TAR = os.path.join(os.environ.get("SystemRoot", ""), "System32", "tar.exe")


def _number(n: int) -> bytes:
    out = b""
    while True:
        b, n = n & 0x7F, n >> 7
        out += bytes([b | (0x80 if n else 0)])
        if not n:
            return out


def _head(body: bytes) -> bytes:
    h = _number(len(body)) + body
    return struct.pack("<I", zlib.crc32(h)) + h


def rar5(files: list[tuple[str, bytes]]) -> bytes:
    """A rar whose files are only stored."""
    out = b"Rar!\x1a\x07\x01\x00" + _head(_number(1) + _number(0) + _number(0))
    for name, data in files:
        n = name.encode()
        body = (_number(2) + _number(2) + _number(len(data)) + _number(4) + _number(len(data)) + _number(0x20) +
                struct.pack("<I", zlib.crc32(data)) + _number(0) + _number(0) + _number(len(n)) + n)
        out += _head(body) + data
    return out + _head(_number(5) + _number(0) + _number(0))


def inside(folder: str) -> dict[str, bytes]:
    out = {}
    for at, _, names in os.walk(folder):
        for n in names:
            with open(os.path.join(at, n), "rb") as f:
                out[os.path.relpath(os.path.join(at, n), folder).replace("\\", "/")] = f.read()
    return out


class CleanTests(unittest.TestCase):
    def test_where_entries_go(self):
        for name, where in (("a.txt", "a.txt"), ("sub/b.txt", r"sub\b.txt"), (r"sub\b.txt", r"sub\b.txt"), ("./c", "c"), ("", ""),
                            ("../x", None), ("a/../../x", None), ("/etc/x", None), (r"\x", None), ("C:/x", None), ("C:x", None),
                            ("ab:stream", "ab_stream"), ("nul.txt", "_nul.txt"), ("a/CON", r"a\_CON"), ("dots. ", "dots"), ("...", None),
                            ('q"<>|?*.txt', "q______.txt"), ("a\x00b", "a_b"), ("日本/schön.txt", "日本\\schön.txt")):
            got = libarchive.clean(name)
            self.assertEqual(got.replace("/", "\\") if got else got, where, name)


@unittest.skipUnless(libarchive.available(), "Windows' archive library")
class OtherKinds(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="ds-arch-")
        self.addCleanup(shutil.rmtree, self.dir, True)

    def put(self, name: str, data: bytes) -> str:
        path = os.path.join(self.dir, name)
        with open(path, "wb") as f:
            f.write(data)
        return path

    def seven(self, files: dict[str, bytes], *options) -> str:
        src = os.path.join(self.dir, "src")
        shutil.rmtree(src, True)
        for name, data in files.items():
            p = os.path.join(src, name)
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "wb") as f:
                f.write(data)
        path = os.path.join(self.dir, "t.7z")
        subprocess.run([TAR, "--format", "7zip", *options, "-cf", path, "-C", src, *files], check=True, capture_output=True)
        return path

    def test_rar(self):
        p = self.put("photos.rar", rar5([("a.txt", b"hello"), ("sub/schön 日本.txt", b"x" * 70_000), ("../evil.txt", b"bad"),
                                         ("C:/evil.txt", b"bad"), ("/evil.txt", b"bad"), ("con.txt", b"odd")]))
        before = set(os.listdir(self.dir))
        dest, count, skipped = extract.extract(p)
        self.assertEqual((os.path.basename(dest), count, skipped), ("photos", 3, 3))
        self.assertEqual(inside(dest), {"a.txt": b"hello", "sub/schön 日本.txt": b"x" * 70_000, "_con.txt": b"odd"})
        self.assertEqual(set(os.listdir(self.dir)) - before, {"photos"})

    def test_7z(self):
        files = {"a.txt": b"hello" * 5000, "sub/b.bin": os.urandom(90_000)}
        for options in ((), ("--options", "7zip:compression=store"), ("--options", "7zip:compression=bzip2")):
            with self.subTest(options):
                p = self.seven(files, *options)
                self.assertEqual(extract.test(p), "")
                dest, count, skipped = extract.extract(p)
                self.assertEqual((count, skipped, inside(dest)), (2, 0, files))

    def test_marks_and_deleting(self):
        p = self.put("m.rar", rar5([("a.txt", b"hello")]))
        with open(p + ":Zone.Identifier", "w") as f:
            f.write("[ZoneTransfer]\nZoneId=3\n")
        dest, _, _ = extract.extract(p, delete=True)
        with open(os.path.join(dest, "a.txt:Zone.Identifier")) as f:
            self.assertIn("ZoneId=3", f.read())
        self.assertFalse(os.path.exists(p))

    def test_damage(self):
        data = rar5([("a.txt", b"hello"), ("b.txt", b"y" * 5000)])
        good = self.put("g.rar", data)
        self.assertEqual(extract.test(good), "")
        for name, content in (("cut.rar", data[:-2000]), ("junk.rar", b"not at all" * 50), ("header.rar", data[:30] + b"??" + data[32:])):
            p = self.put(name, content)
            self.assertTrue(extract.test(p), name)
        seven = bytearray(open(self.seven({"a.bin": os.urandom(4000)}, "--options", "7zip:compression=store"), "rb").read())
        seven[200] ^= 1
        self.assertTrue(extract.test(self.put("bad.7z", bytes(seven))))
        with self.assertRaises(extract.ExtractError):
            extract.extract(self.put("bad2.7z", b"7z\xbc\xaf\x27\x1c" + bytes(40)))
        self.assertFalse(os.path.exists(os.path.join(self.dir, "bad2")), "nothing is left half-made")

    def test_parts_and_room(self):
        with self.assertRaisesRegex(extract.ExtractError, "several parts"):
            extract.extract(self.put("x.part1.rar", rar5([("a", b"b")])))
        self.assertEqual(extract.test(os.path.join(self.dir, "x.part1.rar")), "")
        p = self.put("big.rar", rar5([("a.bin", b"z" * 400_000)]))
        with self.assertRaisesRegex(libarchive.Unreadable, "disk space"):
            libarchive.unpack(p, os.path.join(self.dir, "full"), 100_000)
        with mock.patch.object(extract.shutil, "disk_usage", lambda path: mock.Mock(free=1000)):
            with self.assertRaisesRegex(extract.ExtractError, "disk space"):
                extract.extract(p)

    def test_the_other_process(self):
        p = self.put("a.rar", rar5([("a.txt", b"hello")]))
        self.assertEqual(libarchive.run("look", p), {"size": 5, "entries": 1})
        with mock.patch("downstream.winapi.launch_target", lambda: (os.path.join(os.environ["SystemRoot"], "System32", "where.exe"), [])):
            with self.assertRaisesRegex(libarchive.Unreadable, "damaged"):  # (it fell over)
                libarchive.run("look", p)
        stop = threading.Event()
        stop.set()
        with mock.patch("downstream.winapi.launch_target", lambda: (os.path.join(os.environ["SystemRoot"], "System32", "ping.exe"), ["-n", "20", "127.0.0.1"])):
            with mock.patch.object(libarchive, "run", libarchive.run):
                try:
                    libarchive.run("test", p, stop=stop)
                except libarchive.Unreadable:
                    pass

    def test_what_has_no_library(self):
        with mock.patch.object(libarchive, "available", lambda: False):
            self.assertIsNone(extract.archive_kind("a.7z"))
        self.assertEqual([extract.archive_kind(n) for n in ("a.7z", "b.RAR", "c.zip", "d.tar.gz", "e.iso")],
                         ["other", "other", "zip", "tar", None])


class ZipAndTarTests(unittest.TestCase):
    def test_damage(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        z, t = os.path.join(d, "a.zip"), os.path.join(d, "a.tar.gz")
        with zipfile.ZipFile(z, "w") as f:
            f.writestr("a.txt", b"hello" * 3000)
        with tarfile.open(t, "w:gz") as f:
            info = tarfile.TarInfo("a.bin")
            info.size = 50_000
            f.addfile(info, io.BytesIO(os.urandom(50_000)))
        for p in (z, t):
            self.assertEqual(extract.test(p), "")
            data = bytearray(open(p, "rb").read())
            data[len(data) // 3] ^= 0xFF
            open(p, "wb").write(data)
            self.assertTrue(extract.test(p), p)
            open(p, "wb").write(data[:100])
            self.assertTrue(extract.test(p), p)


class WhenDoneTests(EngineTestCase):
    def test_tested_and_extracted_when_it_finishes(self):
        self.settings.test_archives = self.settings.auto_extract = True
        good = rar5([("a.txt", b"hello" * 100)])
        for name, data, ok in (("good.rar", good, True), ("bad.rar", good[:-200], False)):
            self.server.httpd.blobs[f"/blob/{name}"] = data
            t = self.download(f"/blob/{name}")
            self.assertEqual((t.status, t.archive_ok, bool(t.extracted_to)), (Status.COMPLETED, ok, ok), list(t.log_lines)[-4:])
        kinds = []
        while not self.mgr.events.empty():
            kinds.append(self.mgr.events.get()[0])
        self.assertEqual([k for k in kinds if k in ("extracted", "damaged")], ["extracted", "damaged"])
        t = self.download("/file/2000/plain.bin")
        self.assertIsNone(t.archive_ok)


if __name__ == "__main__":
    unittest.main()
