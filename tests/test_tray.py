import queue
import sys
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
            self.assertEqual(commands.get(timeout=3), "show")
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

    def test_icon_file_exists(self):
        self.assertTrue(tray.icon_file().is_file())


if __name__ == "__main__":
    unittest.main()
