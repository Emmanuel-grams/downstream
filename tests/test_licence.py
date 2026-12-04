"""Downstream's licence, where it's said, and the notices of what the program carries with it."""

import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path
from tkinter import ttk
from unittest import mock

from downstream import licences
from downstream.ui import dialogs, widgets
from tools import packages

from . import test_looks

ROOT = Path(__file__).resolve().parent.parent


class TextTests(unittest.TestCase):
    def test_it_is_the_gpl_word_for_word(self):
        self.assertEqual(hashlib.sha256((ROOT / "LICENSE").read_bytes()).hexdigest(),
                         "3972dc9744f6499f0f9b2dbf76696f2ae7ad8af9b23dde66d6af86c9dfb36986")  # (the FSF's gpl-3.0.txt)
        self.assertTrue(licences.own().lstrip().startswith("GNU GENERAL PUBLIC LICENSE"))
        self.assertIn("Apache License", licences.python())  # (OpenSSL's, with libffi's, bzip2's, Tcl/Tk's and others)
        self.assertIn("SIL OPEN FONT LICENSE\n\nVersion 1.1", licences.typeface())  # (EG Tessel's)

    def test_in_the_program_files(self):
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder) / "licenses" / "python").mkdir(parents=True)
            (Path(folder) / "LICENSE").write_text("the GPL")
            (Path(folder) / "licenses" / "python" / "LICENSE.txt").write_text("Python's")
            (Path(folder) / "downstream" / "fonts").mkdir(parents=True)
            (Path(folder) / "downstream" / "fonts" / "OFL.txt").write_text("the OFL")
            with mock.patch.object(sys, "frozen", True, create=True), mock.patch.object(sys, "_MEIPASS", folder, create=True):
                self.assertEqual((licences.own(), licences.python(), licences.typeface()), ("the GPL", "Python's", "the OFL"))
            with mock.patch.object(sys, "frozen", True, create=True), mock.patch.object(sys, "_MEIPASS", folder + "x", create=True):
                self.assertIn(licences.URL, licences.own())
                self.assertIn(licences.OFL_URL, licences.typeface())
        self.assertIn("LICENSE", (ROOT / "downstream.spec").read_text(encoding="utf-8"))

    def test_what_winget_and_scoop_are_told(self):
        files = packages.winget("1.0.0", "A" * 64, "B" * 64, "2026-12-01")
        self.assertIn("License: GPL-3.0-only\nLicenseUrl: https://github.com/Emmanuel-grams/downstream/blob/main/LICENSE",
                      files["Emmanuel-grams.Downstream.locale.en-US.yaml"])
        self.assertEqual(packages.scoop("1.0.0", "b" * 64)["license"]["identifier"], "GPL-3.0-only")
        kept = json.loads((ROOT / "packaging" / "scoop" / "downstream.json").read_text(encoding="utf-8"))
        self.assertEqual(kept["license"]["identifier"], "GPL-3.0-only")


class WindowTests(test_looks.WindowTests):
    def test_the_about_page_says_so(self):
        for look in ("modernized", "legacy"):
            app = self.make(look=look)
            real = widgets.Dialog.show
            with mock.patch.object(widgets.Dialog, "show", lambda d, focus=None, wait=None: real(d, focus, False)):
                d = dialogs.SettingsDialog(app, "about")
                self.pump(0.2)
                texts = [str(w.cget("text")) for w in self.all_widgets(d) if isinstance(w, ttk.Label)]
                self.assertTrue(any("GNU GPL, version 3, with no warranty" in t and "Emmanuel-grams" in t for t in texts), texts)
                button = next(w for w in self.all_widgets(d) if isinstance(w, ttk.Button) and w.cget("text") == "Licence…")
                button.invoke()
                self.pump(0.2)
                shown = next(w for w in d.winfo_children() if isinstance(w, dialogs.LicenceDialog))
                boxes = [w for w in self.all_widgets(shown) if w.winfo_class() == "Text"]
                self.assertTrue(boxes[0].get("1.0", "end").lstrip().startswith("GNU GENERAL PUBLIC LICENSE"))
                self.assertIn("Apache License", boxes[1].get("1.0", "end"))
                self.assertTrue(boxes[2].get("1.0", "end").startswith("Copyright (c) 2026 EG,"))
                self.assertIn("SIL OPEN FONT LICENSE", boxes[2].get("1.0", "end"))
                self.assertEqual(str(boxes[0].cget("state")), "disabled")
                shown.destroy()
                d.destroy()


for name in [n for n in dir(WindowTests) if n.startswith("test_")]:  # (the others run in test_looks)
    if name not in WindowTests.__dict__:
        setattr(WindowTests, name, None)


if __name__ == "__main__":
    unittest.main()
