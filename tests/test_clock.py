"""Times of day on a 12- or 24-hour clock, and the computer's own clock and time zone."""

import datetime as dt
import unittest
from unittest import mock

from downstream import clock, winapi


class ClockTests(unittest.TestCase):
    def test_reading_typed_times(self):
        for text, ampm, want in (("2:30", "", "02:30"), ("02:30", "", "02:30"), ("14:30", "", "14:30"),
                                 ("2:30", "PM", "14:30"), ("2:30", "AM", "02:30"), ("2:30 pm", "AM", "14:30"),
                                 ("2pm", "", "14:00"), ("2.30 PM", "", "14:30"), ("12:15 AM", "", "00:15"),
                                 ("12:15 PM", "", "12:15"), ("12 am", "", "00:00"), ("14:30", "AM", "14:30"),
                                 ("0:45", "", "00:45"), ("", "PM", ""), ("  ", "", "")):
            self.assertEqual(clock.parse(text, ampm), want, (text, ampm))
        for bad in ("25:00", "2:60", "noon", "2:3", "13:00:00", "-1:00"):
            self.assertIsNone(clock.parse(bad), bad)

    def test_showing_times(self):
        self.assertEqual(clock.split("14:30", True), ("2:30", "PM"))
        self.assertEqual(clock.split("00:05", True), ("12:05", "AM"))
        self.assertEqual(clock.split("12:00", True), ("12:00", "PM"))
        self.assertEqual(clock.split("02:00", False), ("02:00", ""))
        self.assertEqual(clock.split("", True), ("", ""))
        self.assertEqual(clock.show("23:45", True), "11:45 PM")
        for hhmm in ("00:00", "07:05", "12:00", "12:59", "13:00", "23:59"):  # round trips both ways
            self.assertEqual(clock.parse(*clock.split(hhmm, True)), hhmm)
            self.assertEqual(clock.parse(*clock.split(hhmm, False)), hhmm)

    def test_like_windows(self):
        with mock.patch.object(winapi, "clock_is_12_hour", return_value=True):
            self.assertTrue(clock.twelve_hour("system"))
            self.assertFalse(clock.twelve_hour("24"))
        with mock.patch.object(winapi, "clock_is_12_hour", return_value=False):
            self.assertFalse(clock.twelve_hour("system"))
            self.assertTrue(clock.twelve_hour("12"))

    def test_the_computers_clock(self):
        now = winapi.local_now()
        self.assertLess(abs((now - dt.datetime.now()).total_seconds()), 5)
        name, offset = winapi.time_zone()
        self.assertTrue(name)
        self.assertTrue(-14 * 60 <= offset <= 14 * 60)
        with mock.patch.object(winapi, "time_zone", return_value=("Eastern Standard Time", -300)):
            self.assertEqual(clock.zone_text(), "Eastern Standard Time (UTC−05:00)")
        with mock.patch.object(winapi, "time_zone", return_value=("India Standard Time", 330)):
            self.assertEqual(clock.zone_text(), "India Standard Time (UTC+05:30)")
        with mock.patch.object(winapi, "local_now", return_value=dt.datetime(2026, 1, 1, 15, 4, 9)):
            self.assertEqual(clock.now_text(True), "3:04:09 PM")
            self.assertEqual(clock.now_text(False), "15:04:09")


if __name__ == "__main__":
    unittest.main()
