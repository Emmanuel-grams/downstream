"""The files for winget and Scoop, and how the tests are run on GitHub."""

import json
import re
import tempfile
import unittest
from pathlib import Path

from downstream import VERSION, install
from tools import packages, testing


class PackageTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dist = Path(tmp.name)
        (self.dist / "Downstream.exe").write_bytes(b"portable")
        (self.dist / "Downstream-Setup.exe").write_bytes(b"setup")

    def test_what_is_written(self):
        files = packages.everything(self.dist, "9.8.7", "2026-12-01")
        self.assertEqual(sorted(files), ["scoop/downstream.json", *(f"winget/9.8.7/Emmanuel-grams.Downstream{x}.yaml" for x in
                                                                   (".installer", ".locale.en-US", ""))])
        installer = files["winget/9.8.7/Emmanuel-grams.Downstream.installer.yaml"]
        self.assertIn("InstallerSha256: " + packages.sha256(self.dist / "Downstream-Setup.exe"), installer)
        self.assertIn("/releases/download/v9.8.7/Downstream-Setup.exe", installer)
        for text in files.values():
            self.assertNotIn("\t", text)
            self.assertNotRegex(text, r"(?i)[\w.]+@[\w.]+\.(com|org)")  # (nobody's address)
        scoop = json.loads(files["scoop/downstream.json"])
        self.assertEqual((scoop["version"], scoop["architecture"]["64bit"]["hash"]),
                         ("9.8.7", packages.sha256(self.dist / "Downstream.exe").lower()))

    def test_it_is_what_setup_does(self):
        installer = packages.winget(VERSION, "A" * 64, "B" * 64, "2026-12-01")["Emmanuel-grams.Downstream.installer.yaml"]
        self.assertIn("ProductCode: " + install._UNINSTALL.rsplit("\\", 1)[1], installer)
        entry = (packages.ROOT / "downstream" / "__main__.py").read_text(encoding="utf-8")
        for option in re.findall(r"--[a-z]+", installer):
            self.assertIn(f'"{option}"', entry)
        self.assertEqual([int(n) for n in re.findall(r"InstallerReturnCode: (\d)", installer)], [3, 4])
        self.assertTrue("return 3" in entry and "return 4" in entry)

    def test_what_failed(self):
        output = ("ERROR: test_a (tests.test_x.XTests.test_a)\nFAIL: test_b (tests.test_y.YTests.test_b) [modern]\n"
                  "FAIL: test_b (tests.test_y.YTests.test_b) [legacy]\nRan 3 tests\n")
        self.assertEqual(testing.failed(output), ["tests.test_x.XTests.test_a", "tests.test_y.YTests.test_b"])
        self.assertEqual(testing.failed("Ran 3 tests\nOK"), [])


if __name__ == "__main__":
    unittest.main()
