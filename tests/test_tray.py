import queue
import sys
import time
import unittest

from downstream import tray


@unittest.skipUnless(sys.platform == "win32", "the notification area is Windows-only")
class TrayIconTests(unittest.TestCase):
    def test_icon_click_tooltip_and_restart(self):
        commands: queue.Queue = queue.Queue()
        icon = tray.TrayIcon("Downstream test", commands.put)
        self.assertTrue(icon.start())
        try:
            self.assertTrue(icon.added, "the icon should be in the notification area")
            # A left click on the icon asks the app to show its window.
            icon._u.PostMessageW(icon._hwnd, tray._WM_TRAY, 1, tray.WM_LBUTTONUP)
            self.assertEqual(commands.get(timeout=3), "click")
            icon.set_tooltip("Downstream\n" + "x" * 300)  # over-long text is cut, not an error
            self.assertEqual(len(icon._tip), 127)
        finally:
            icon.stop()
        self.assertFalse(icon.running)
        self.assertFalse(icon.added)

        # Turning it off and on again reuses the window class without trouble.
        again = tray.TrayIcon("Downstream test 2", commands.put)
        self.assertTrue(again.start())
        again.stop()

    def test_another_picture(self):
        import tempfile
        from pathlib import Path

        from downstream.ui import logo

        path = Path(tempfile.mkdtemp()) / "own.ico"
        path.write_bytes(logo.ico([16, 24, 32], ("#ff0000", "#00ff00", "#0000ff")))
        icon = tray.TrayIcon("Downstream test", lambda c: None)
        if not icon.start():
            self.skipTest("no tray here")
        try:
            first = icon._hicon
            icon.set_icon(str(path))
            deadline = time.monotonic() + 3
            while icon._hicon == first and time.monotonic() < deadline:
                time.sleep(0.02)
            self.assertNotIn(icon._hicon, (first, None, 0))
            icon.set_icon(str(path) + ".gone")  # (the program's own, then)
            time.sleep(0.2)
            self.assertTrue(icon._hicon)
        finally:
            icon.stop()

    def test_icon_file_exists(self):
        self.assertTrue(tray.icon_file().is_file())


if __name__ == "__main__":
    unittest.main()
