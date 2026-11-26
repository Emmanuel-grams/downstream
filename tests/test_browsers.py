import json
import os
import shutil
import socket
import sys
import tempfile
import unittest
from pathlib import Path

from downstream import shortcuts, winapi
from downstream.browsers import Browser, ContactLog, ago, exe_from_command, installed_browsers

WINDOWS = sys.platform == "win32"


class BrowserListTests(unittest.TestCase):
    def test_exe_from_command(self):
        self.assertEqual(exe_from_command('"C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe" --x'),
                         "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe")
        self.assertEqual(exe_from_command("C:\\Apps\\Browser\\browser.exe %1"), "C:\\Apps\\Browser\\browser.exe")
        self.assertEqual(exe_from_command("C:\\Program Files\\Opera\\launcher.exe"),
                         "C:\\Program Files\\Opera\\launcher.exe")

    def test_pages_and_support(self):
        edge = Browser("Microsoft Edge", r"C:\Edge\Application\msedge.exe")
        self.assertEqual(edge.extensions_page, "edge://extensions")
        self.assertEqual(edge.private_windows, "InPrivate")
        self.assertEqual(Browser("Comet", r"C:\Comet\comet.exe").extensions_page, "chrome://extensions")
        self.assertFalse(Browser("Firefox", r"C:\Mozilla Firefox\firefox.exe").supported)
        self.assertTrue(Browser("Brave", r"C:\Brave\brave.exe").supported)

    @unittest.skipUnless(WINDOWS, "reads the Windows registry")
    def test_installed_browsers(self):
        found = installed_browsers()
        for b in found:
            self.assertTrue(os.path.isfile(b.exe), b.exe)
            self.assertNotEqual(b.exe_name, "iexplore.exe")
        self.assertEqual(len({b.key for b in found}), len(found))  # each listed once


class ContactLogTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="ds-browsers-"))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_record_match_and_persist(self):
        chrome = Browser("Google Chrome", r"C:\Program Files\Google\Chrome\Application\chrome.exe")
        opera = Browser("Opera", r"C:\Users\me\AppData\Local\Programs\Opera\launcher.exe")
        log = ContactLog(self.tmp / "browsers.json")
        self.assertIsNone(log.last_contact(chrome))
        self.assertTrue(log.record(r"C:\Program Files\Google\Chrome\Application\CHROME.EXE", now=100.0))
        self.assertFalse(log.record(r"C:\Program Files\Google\Chrome\Application\chrome.exe", now=200.0))
        # Opera's registered program is its launcher; the browser itself runs from a version folder.
        log.record(r"C:\Users\me\AppData\Local\Programs\Opera\115.0.5322.68\opera.exe", now=150.0)
        log.record(r"D:\Portable\Thorium\thorium.exe", now=50.0)
        self.assertEqual(log.last_contact(chrome), 200.0)
        self.assertEqual(log.last_contact(opera), 150.0)
        self.assertEqual(log.others([chrome, opera]), [(r"D:\Portable\Thorium\thorium.exe", 50.0)])
        log.save()
        again = ContactLog(self.tmp / "browsers.json")
        self.assertEqual(again.last_contact(chrome), 200.0)
        self.assertEqual(again.last_contact(opera), 150.0)

    def test_unreadable_file_is_ignored(self):
        (self.tmp / "browsers.json").write_text("{nope")
        self.assertIsNone(ContactLog(self.tmp / "browsers.json").last_contact(Browser("x", r"C:\x\x.exe")))
        (self.tmp / "browsers.json").write_text(json.dumps({"browsers": [{"exe": 5}]}))
        self.assertEqual(ContactLog(self.tmp / "browsers.json").others([]), [])

    def test_ago(self):
        self.assertEqual(ago(5), "just now")
        self.assertEqual(ago(60), "1 minute ago")
        self.assertEqual(ago(7300), "2 hours ago")
        self.assertEqual(ago(90000), "yesterday")
        self.assertEqual(ago(86400 * 3), "3 days ago")


@unittest.skipUnless(WINDOWS, "Windows-only APIs")
class WindowsTests(unittest.TestCase):
    def test_connection_owner_is_this_process(self):
        server = socket.socket()
        server.bind(("127.0.0.1", 0))
        server.listen(1)
        client = socket.create_connection(server.getsockname())
        conn, _ = server.accept()
        try:
            owner = winapi.connection_owner(client.getsockname()[1], server.getsockname()[1])
            self.assertEqual(os.path.normcase(owner or ""), os.path.normcase(sys.executable))
            self.assertIsNone(winapi.connection_owner(1, 2))
        finally:
            for s in (conn, client, server):
                s.close()

    def test_shortcut_round_trip(self):
        tmp = Path(tempfile.mkdtemp(prefix="ds-lnk-"))
        try:
            link = tmp / "sub" / "Test.lnk"
            shortcuts.write_shortcut(link, sys.executable, '"C:\\some script.pyw"', str(tmp), "", "Test", "Test.App")
            target, args = shortcuts.read_shortcut(link)
            self.assertEqual(os.path.normcase(target), os.path.normcase(sys.executable))
            self.assertEqual(args, '"C:\\some script.pyw"')
            self.assertIsNone(shortcuts.read_shortcut(tmp / "missing.lnk"))
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
