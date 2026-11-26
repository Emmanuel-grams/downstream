"""Other languages: looking text up, plurals, choosing a language, and the tool that lists what to translate."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from downstream import i18n
from downstream.i18n import ntr, tr
from tools import strings


class LanguageCase(unittest.TestCase):
    """With a folder of language tables of its own, and English again afterwards."""

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.locales = Path(self.dir.name)
        patch = mock.patch.object(i18n, "LOCALES", self.locales)
        patch.start()
        self.addCleanup(patch.stop)
        self.addCleanup(i18n.set_language, "en")
        self.addCleanup(self.dir.cleanup)

    def table(self, code, strings, name=None, plural="one_other"):
        (self.locales / f"{code}.json").write_text(
            json.dumps({"name": name or code, "plural": plural, "strings": strings}), encoding="utf-8")


class LookupTests(LanguageCase):
    def test_english_by_default(self):
        self.assertEqual(i18n.current(), "en")
        self.assertEqual(tr("Pause all"), "Pause all")
        self.assertEqual(tr("Stop “{name}”", name="Overnight"), "Stop “Overnight”")
        self.assertEqual(ntr("{n} file", "{n} files", 1), "1 file")
        self.assertEqual(ntr("{n} file", "{n} files", 3), "3 files")
        self.assertEqual(tr("Braces {stay} without values"), "Braces {stay} without values")

    def test_a_translation(self):
        self.table("de", {"Pause all": "Alle anhalten", "Stop “{name}”": "„{name}“ anhalten",
                          "{n} file": ["{n} Datei", "{n} Dateien"]}, "Deutsch")
        self.assertEqual(i18n.set_language("de"), "de")
        self.assertEqual(tr("Pause all"), "Alle anhalten")
        self.assertEqual(tr("Stop “{name}”", name="Nachts"), "„Nachts“ anhalten", "the value can move")
        self.assertEqual(ntr("{n} file", "{n} files", 1), "1 Datei")
        self.assertEqual(ntr("{n} file", "{n} files", 7), "7 Dateien")
        self.assertEqual(tr("Not translated yet"), "Not translated yet", "anything missing stays English")

    def test_plural_rules(self):
        self.table("ru", {"{n} file": ["{n} файл", "{n} файла", "{n} файлов"]}, plural="east_slavic")
        i18n.set_language("ru")
        got = {n: ntr("{n} file", "{n} files", n) for n in (1, 2, 5, 11, 12, 21, 22, 25, 111)}
        self.assertEqual(got, {1: "1 файл", 2: "2 файла", 5: "5 файлов", 11: "11 файлов", 12: "12 файлов",
                               21: "21 файл", 22: "22 файла", 25: "25 файлов", 111: "111 файлов"})
        rule = i18n.PLURALS
        self.assertEqual([rule["one_upto_1"](n) for n in (0, 1, 2)], [0, 0, 1], "French: 0 is singular")
        self.assertEqual([rule["polish"](n) for n in (1, 2, 5, 12, 22, 25)], [0, 1, 2, 2, 1, 2])
        self.assertEqual([rule["czech"](n) for n in (1, 3, 5)], [0, 1, 2])
        self.assertEqual(rule["none"](5), 0)

    def test_a_translation_with_a_mistake(self):
        self.table("de", {"Stop “{name}”": "„{nmae}“ anhalten", "{n} file": "{n} Dateien {oops}"})
        i18n.set_language("de")
        with self.assertLogs("downstream.i18n", "WARNING"):
            self.assertEqual(tr("Stop “{name}”", name="X"), "Stop “X”", "the English, not a crash")
        with self.assertLogs("downstream.i18n", "WARNING"):
            self.assertEqual(ntr("{n} file", "{n} files", 2), "2 files")

    def test_choosing_a_language(self):
        self.table("de", {}, "Deutsch")
        self.table("pt-BR", {}, "Português (Brasil)")
        self.table("fr", {}, "Français")
        codes = ["en", "de", "pt-BR", "fr"]
        self.assertEqual(i18n.match("de-AT", codes), "de", "the same language")
        self.assertEqual(i18n.match("pt", codes), "pt-BR", "the only Portuguese there is")
        self.assertEqual(i18n.match("PT_br", codes), "pt-BR")
        self.assertEqual(i18n.match("ja-JP", codes), "en", "English when there's no table")
        self.assertEqual(i18n.available(), [("en", "English"), ("de", "Deutsch"), ("fr", "Français"),
                                            ("pt-BR", "Português (Brasil)")])
        with mock.patch("downstream.winapi.ui_language", return_value="fr-CA"):
            self.assertEqual(i18n.set_language("auto"), "fr", "Windows' own language")
        with mock.patch("downstream.winapi.ui_language", return_value=""):
            self.assertEqual(i18n.set_language("auto"), "en")

    def test_tables_that_cant_be_used(self):
        (self.locales / "xx.json").write_text("{not json", encoding="utf-8")
        (self.locales / "yy.json").write_text('["a list"]', encoding="utf-8")
        self.table("zz", {"Pause all": 5, "Resume all": "", "Quit": ["", "x"]}, plural="made-up")
        self.table("_template", {})
        with self.assertLogs("downstream.i18n", "WARNING") as said:
            self.assertEqual([c for c, _ in i18n.available()], ["en", "zz"])
            self.assertEqual(i18n.set_language("zz"), "zz")
            self.assertEqual((tr("Pause all"), tr("Resume all"), tr("Quit")), ("Pause all", "Resume all", "Quit"),
                             "entries that aren't text are passed over")
            self.assertEqual(i18n.set_language("../zz"), "en", "a code is only a code")
            self.assertEqual(i18n.set_language("xx"), "en")
            with mock.patch.object(i18n, "MAX_TABLE", 10):
                self.assertEqual(i18n.set_language("zz"), "en", "too big to be a table")
        self.assertTrue(any("too big" in line for line in said.output))

    def test_pseudo_language(self):
        i18n.set_language("pseudo")
        out = tr("Stop “{name}”", name="Overnight")
        self.assertTrue(out.startswith("[") and out.endswith("]"), out)
        self.assertIn("Overnight", out, "values left alone")
        self.assertNotIn("Stop", out, "letters accented")
        self.assertGreater(len(tr("Pause all")), len("Pause all") * 1.3)
        self.assertIn("3", ntr("{n} file", "{n} files", 3))


class StringsToolTests(unittest.TestCase):
    def test_every_text_can_be_found(self):
        found, problems = strings.collect()
        self.assertEqual(problems, [], "every tr() has its text written out")
        for text in ("Pause all", "Main queue", "Video", "Downloading · {n} connection", "Open Downstream",
                     "Add a download"):
            self.assertIn(text, found)
        self.assertEqual(found["Downloading · {n} connection"]["plural"], "Downloading · {n} connections")
        self.assertTrue(any("main_window.py" in w for w in found["Pause all"]["where"]))

    def test_checking_a_table(self):
        found = {"Stop “{name}”": {"plural": None, "where": []}, "{n} file": {"plural": "{n} files", "where": []},
                 "Quit": {"plural": None, "where": []}}
        table = {"plural": "one_other", "strings": {"Stop “{name}”": "{name} {extra}", "{n} file": ["one file", "{n}"],
                                                   "Old": "Alt"}}
        mistakes, missing, unused = strings.check_table("de", table, found)
        self.assertEqual(len(mistakes), 1, mistakes)
        self.assertIn("{extra}", mistakes[0])
        self.assertEqual((missing, unused), (["Quit"], ["Old"]))
        mistakes, _, _ = strings.check_table("de", {"strings": {"Stop “{name}”": "Anhalten"}}, found)
        self.assertIn("leaves out {name}", mistakes[0])

    def test_shipped_tables_are_sound(self):
        found, _ = strings.collect()
        for path in sorted(strings.LOCALES.glob("*.json")):
            if path.name.startswith("_"):
                continue
            with self.subTest(path.name):
                mistakes, _, _ = strings.check_table(path.stem, json.loads(path.read_text(encoding="utf-8-sig")),
                                                     found)
                self.assertEqual(mistakes, [])

    def test_settings_keep_a_sound_language(self):
        from downstream.config import Settings

        s = Settings()
        self.assertEqual(s.language, "auto")
        for value, kept in (("de", "de"), ("pt-BR", "pt-BR"), ("pseudo", "pseudo"), ("../../x", "auto"), ("", "auto")):
            s.language = value
            s.validate()
            self.assertEqual(s.language, kept)


if __name__ == "__main__":
    unittest.main()
