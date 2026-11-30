import os
import tempfile
import time
import unittest

from downstream.categories import category_for
from downstream.util import (
    day_and_time,
    expand_pattern,
    guess_filename,
    human_duration,
    human_size,
    is_url,
    parse_content_disposition,
    parse_header_lines,
    parse_size,
    sanitize_filename,
    sniff_extension,
    split_ext,
    unique_name,
)


class FormatTests(unittest.TestCase):
    def test_day_and_time(self):
        def at(*when):
            return time.mktime((*when, 0, 0, 0, -1))

        now = at(2026, 3, 1, 0, 30)
        self.assertEqual(day_and_time(at(2026, 3, 1, 0, 5), now, True), ("today", "12:05 AM"))
        self.assertEqual(day_and_time(at(2026, 2, 28, 23, 59), now, True), ("yesterday", "11:59 PM"), "by the calendar")
        self.assertEqual(day_and_time(at(2026, 2, 28, 13, 7), now, False), ("yesterday", "13:07"))
        self.assertEqual(day_and_time(at(2026, 2, 27, 23, 59), now, False)[0].split()[1], "27")
        self.assertIn("2025", day_and_time(at(2025, 12, 31, 9, 0), now, False)[0])
        self.assertIn("2026", day_and_time(at(2026, 3, 4, 9, 0), at(2025, 3, 1, 9, 0), False)[0], "a clock put back")

    def test_human_size(self):
        self.assertEqual(human_size(0), "0 B")
        self.assertEqual(human_size(1023), "1023 B")
        self.assertEqual(human_size(1536), "1.5 KB")
        self.assertEqual(human_size(5 * 1024**3), "5.0 GB")
        self.assertEqual(human_size(None), "Unknown")

    def test_parse_size(self):
        self.assertEqual(parse_size("512K"), 512 * 1024)
        self.assertEqual(parse_size("1.5 MB"), int(1.5 * 1024**2))
        self.assertEqual(parse_size("2m/s"), 2 * 1024**2)
        self.assertEqual(parse_size(""), 0)
        self.assertEqual(parse_size("unlimited"), 0)
        self.assertEqual(parse_size("300"), 300)
        with self.assertRaises(ValueError):
            parse_size("fast")

    def test_human_duration(self):
        self.assertEqual(human_duration(5), "5s")
        self.assertEqual(human_duration(125), "2m 05s")
        self.assertEqual(human_duration(3 * 3600 + 60), "3h 01m")
        self.assertEqual(human_duration(None), "")


class FilenameTests(unittest.TestCase):
    def test_sanitize(self):
        self.assertEqual(sanitize_filename('a<b>c:"d"|e?.txt'), "a_b_c__d__e_.txt")
        self.assertEqual(sanitize_filename("CON.txt"), "_CON.txt")
        self.assertEqual(sanitize_filename("  name.  "), "name")
        self.assertEqual(sanitize_filename(""), "download")
        long = "x" * 300 + ".zip"
        self.assertTrue(sanitize_filename(long).endswith(".zip"))
        self.assertLessEqual(len(sanitize_filename(long)), 200)

    def test_content_disposition(self):
        self.assertEqual(parse_content_disposition('attachment; filename="report.pdf"'), "report.pdf")
        self.assertEqual(parse_content_disposition("attachment; filename=plain.zip"), "plain.zip")
        self.assertEqual(
            parse_content_disposition("attachment; filename=\"fallback.txt\"; filename*=UTF-8''na%C3%AFve%20file.txt"),
            "naïve file.txt",
        )
        # raw UTF-8 bytes decoded as latin-1 by http.client
        mojibake = "résumé.pdf".encode("utf-8").decode("latin-1")
        self.assertEqual(parse_content_disposition(f'attachment; filename="{mojibake}"'), "résumé.pdf")
        self.assertIsNone(parse_content_disposition("inline"))

    def test_guess_filename(self):
        self.assertEqual(guess_filename("https://x.org/files/My%20Song.mp3?x=1"), "My Song.mp3")
        self.assertEqual(guess_filename("https://x.org/dl", 'attachment; filename="a.zip"'), "a.zip")
        self.assertEqual(guess_filename("https://x.org/get", None, "application/pdf"), "get.pdf")
        self.assertEqual(guess_filename("https://x.org/"), "x.org")
        self.assertEqual(guess_filename("https://x.org/d", 'attachment; filename="../../evil.exe"'), "evil.exe")

    def test_extension_from_type(self):
        self.assertEqual(guess_filename("https://h.to/d/aiij69viodlj?v=x", None, "application/x-7z-compressed"),
                         "aiij69viodlj.7z")
        self.assertEqual(guess_filename("https://h.to/download.php?id=3", None, "application/zip"), "download.zip")
        self.assertEqual(guess_filename("https://h.to/a.iso", None, "application/zip"), "a.iso")  # real ext kept
        self.assertEqual(guess_filename("https://h.to/d/x", None, "application/octet-stream"), "x")

    def test_sniff_extension(self):
        cases = {
            b"7z\xbc\xaf\x27\x1c\x00\x04": ".7z", b"PK\x03\x04rest": ".zip", b"Rar!\x1a\x07\x01\x00": ".rar",
            b"%PDF-1.7": ".pdf", b"MZ\x90\x00": ".exe", b"\x00\x00\x00\x20ftypisom": ".mp4",
            b"\x1aE\xdf\xa3....webm": ".webm", b"RIFF\x00\x00\x00\x00WAVE": ".wav", b"hello world": "",
            b"\x00" * 0x8001 + b"CD001": ".iso",
        }
        with tempfile.TemporaryDirectory() as d:
            for i, (data, ext) in enumerate(cases.items()):
                path = os.path.join(d, str(i))
                with open(path, "wb") as f:
                    f.write(data)
                self.assertEqual(sniff_extension(path), ext, data[:12])

    def test_split_ext(self):
        self.assertEqual(split_ext("a.tar.gz"), ("a", ".tar.gz"))
        self.assertEqual(split_ext("a.zip"), ("a", ".zip"))
        self.assertEqual(split_ext("noext"), ("noext", ""))

    def test_unique_name(self):
        with tempfile.TemporaryDirectory() as d:
            open(os.path.join(d, "a.zip"), "w").close()
            self.assertEqual(unique_name(d, "a.zip"), "a (1).zip")
            self.assertEqual(unique_name(d, "a.zip", {"a (1).zip"}), "a (2).zip")
            self.assertEqual(unique_name(d, "b.tar.gz"), "b.tar.gz")
            open(os.path.join(d, "b.tar.gz.dspart"), "w").close()
            self.assertEqual(unique_name(d, "b.tar.gz"), "b (1).tar.gz")
            # A download starting over keeps its name: its own partial file doesn't count.
            open(os.path.join(d, "a (1).zip.dspart"), "w").close()
            self.assertEqual(unique_name(d, "a.zip", mine="a (1).zip"), "a (1).zip")
            self.assertEqual(unique_name(d, "a.zip"), "a (2).zip")

    def test_category(self):
        self.assertEqual(category_for("movie.MKV"), "Video")
        self.assertEqual(category_for("x.tar.gz"), "Compressed")
        self.assertEqual(category_for("setup.exe"), "Programs")
        self.assertEqual(category_for("thing"), "Other")


class PatternTests(unittest.TestCase):
    def test_numeric(self):
        self.assertEqual(expand_pattern("a[1-3].jpg"), ["a1.jpg", "a2.jpg", "a3.jpg"])
        self.assertEqual(expand_pattern("a[08-10]")[0], "a08")
        self.assertEqual(len(expand_pattern("img[001-120].png")), 120)
        self.assertEqual(expand_pattern("p[0-10:5]"), ["p0", "p5", "p10"])
        self.assertEqual(expand_pattern("p[3-1]"), ["p3", "p2", "p1"])

    def test_letters_and_product(self):
        self.assertEqual(expand_pattern("[a-b][1-2]"), ["a1", "a2", "b1", "b2"])

    def test_no_pattern_and_limit(self):
        self.assertEqual(expand_pattern("http://x/y"), ["http://x/y"])
        with self.assertRaises(ValueError):
            expand_pattern("[1-100000]")

    def test_is_url_and_headers(self):
        self.assertTrue(is_url("https://example.com/a.zip"))
        self.assertFalse(is_url("example.com"))
        self.assertFalse(is_url("https://a b"))
        self.assertEqual(parse_header_lines("X-A: 1\nbad line\nAuthorization: Bearer t:k"),
                         {"X-A": "1", "Authorization": "Bearer t:k"})


if __name__ == "__main__":
    unittest.main()
