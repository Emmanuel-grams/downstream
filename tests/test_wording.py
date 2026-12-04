"""Every window in another language: what's said in plain English, looked up on its way to the screen."""

import datetime
import json
import time
import tkinter as tk
from pathlib import Path
from tkinter import ttk
from unittest import mock

from downstream import dates, i18n
from downstream.engine import Status
from downstream.ui import customize, dialogs, feeds, library, stats, widgets, wording
from tools import strings

from . import test_looks
from .test_i18n import LanguageCase


class AutoTests(LanguageCase):
    def test_whole_texts_lines_and_sentences(self):
        self.table("de", {"Save": "Sichern", "Nothing yet": "Noch nichts", "Close it.": "Zumachen.", "Open": "Auf"}, "Deutsch")
        self.assertEqual(i18n.auto("Save"), "Save")  # (English)
        i18n.set_language("de")
        self.assertEqual(i18n.auto("Save"), "Sichern")
        self.assertEqual(i18n.auto("Save\nNothing yet"), "Sichern\nNoch nichts")
        self.assertEqual(i18n.auto("Close it. Not known. Close it."), "Zumachen. Not known. Zumachen.")
        self.assertEqual(i18n.auto("Open · 3 MB · Nothing yet"), "Auf · 3 MB · Noch nichts")
        for same in ("", "123", "→", "report.pdf", "Save as"):
            self.assertEqual(i18n.auto(same), same)
        self.assertEqual(i18n.auto("Sichern"), "Sichern")  # (it's translated already)
        self.assertEqual((i18n.source("Sichern"), i18n.source("Other")), ("Save", "Other"))
        i18n.set_language("en")
        self.assertEqual((i18n.auto("Save"), i18n.source("Sichern")), ("Save", "Sichern"))

    def test_texts_that_are_put_together(self):
        self.table("de", {"{0} download{1} added to {2}": "{2} bekam {0} Download{1}", "{n} files in {folder}": "{n} Dateien in {folder}",
                          "Main queue": "Hauptliste", "{0} of {1}": "{0} von {1}", "{0}: {1}": "nie", "Could not read {0}": "{0} {7}"},
                   "Deutsch")
        i18n.set_language("de")
        self.assertEqual(i18n.auto("3 downloads added to Main queue"), "Hauptliste bekam 3 Downloads")
        self.assertEqual(i18n.auto("1 download added to Films"), "Films bekam 1 Download")
        self.assertEqual(i18n.auto("5 files in C:\\x {y}"), "5 Dateien in C:\\x {y}")
        self.assertEqual(i18n.auto("3 of 4"), "3 of 4")  # (too little of its own to go by)
        self.assertEqual(i18n.auto("a: b"), "a: b")
        self.assertEqual(i18n.auto("Could not read x"), "Could not read x")  # (a translation with a mistake)

    def test_it_does_not_grow_for_ever(self):
        self.table("de", {"Save": "Sichern"}, "Deutsch")
        i18n.set_language("de")
        for n in range(9000):
            i18n.auto(f"Text {n}")
        self.assertLess(len(i18n._known), 4100)

    def test_dates(self):
        d = datetime.date(2026, 12, 1)
        self.assertEqual((dates.long(d), dates.long(d, False), dates.short(d), dates.short(d, True), dates.on_weekday(d), dates.on_day(d)),
                         ("December 1, 2026", "December 1", "Dec 1", "Dec 1, 2026", "Tuesday, December 1", "Tue, Dec 1"))
        with mock.patch.object(i18n, "LOCALES", Path(i18n.__file__).parent / "locales"):
            i18n.set_language("es")
        self.assertEqual((dates.long(d), dates.short(d, True), dates.on_weekday(d)),
                         ("1 de diciembre de 2026", "1 dic 2026", "Martes, 1 de diciembre"))

    def test_the_tool_finds_them(self):
        found = strings.collect_plain()
        for text in ("Waiting and slowing down…", "{0} download{1} waiting", "The stream has too many pieces", "Keep a history"):
            self.assertIn(text, found)
        for text in ("Muted.TLabel", "<Button-1>", "readonly", "we", "Segoe UI"):
            self.assertNotIn(text, found)


class TableTests(LanguageCase):
    def test_spanish(self):
        found, problems = strings.everything()
        self.assertEqual(problems, [])
        path = Path(i18n.__file__).parent / "locales" / "es.json"
        mistakes, missing, unused = strings.check_table("es", json.loads(path.read_text(encoding="utf-8")), found)
        self.assertEqual(mistakes, [])
        self.assertLess(len(missing), len(found) * 0.03, missing[:20])
        self.assertEqual(unused, [])


class WindowTests(test_looks.WindowTests):
    def setUp(self):
        super().setUp()
        real = widgets.Dialog.show
        patch = mock.patch.object(widgets.Dialog, "show", lambda d, focus=None, wait=None: real(d, focus, False))
        patch.start()
        self.addCleanup(patch.stop)
        wording.install()
        i18n.set_language("es")
        self.addCleanup(i18n.set_language, "en")

    def texts(self, top) -> list[str]:
        out = []
        for w in [top, *self.all_widgets(top)]:
            if isinstance(w, (ttk.Label, ttk.Button, ttk.Checkbutton, tk.Label)) or hasattr(w, "_text"):
                try:
                    out.append(str(w.cget("text")))
                except tk.TclError:
                    pass
        return [t for t in out if t]

    def test_windows_are_in_it(self):
        for look in ("modernized", "legacy"):
            with self.subTest(look):
                app = self.make(look=look, language="es")
                (t, u) = self.add_tasks(2)
                for make, some in ((lambda: dialogs.SettingsDialog(app, "automatic"), ("Una carpeta para enlaces", "Guardar", "Cancelar")),
                                   (lambda: dialogs.AddDialog(app, url=""), ("Añadir descarga", "Descargar ahora", "Guardar en")),
                                   (lambda: dialogs.PropertiesDialog(app, t), ("Nombre", "Al terminar")),
                                   (lambda: library.HistoryDialog(app), ("Historial", "Exportar…", "Guardar un historial")),
                                   (lambda: library.SeveralDialog(app, [t, u]), ("Cambiar 2 descargas", "Cambiarlas", "Ahora Normal")),
                                   (lambda: feeds.FeedsDialog(app), ("Fuentes", "Mirar ahora")),
                                   (lambda: stats.StatsDialog(app), ("Estadísticas", "Hoy")),
                                   (lambda: customize.KeysDialog(app), ("Atajos de teclado",))):
                    d = make()
                    if not d.winfo_viewable():
                        d.show()
                    self.pump(0.05)
                    texts = self.texts(d)
                    for s in some:
                        self.assertIn(s, texts)
                    d.destroy()
                self.assertEqual(app.status_text(t).split(" ·")[0], "En cola")
                t.status, t.error = Status.FAILED, "File not found (404)"
                self.assertEqual(app.status_text(t), "Error · Archivo no encontrado (404)")
                app.quit()
                self.app = None

    def test_lists_to_choose_from(self):
        app = self.make(language="es")
        d = dialogs.SettingsDialog(app, "appearance")
        self.pump(0.1)
        self.assertEqual(d.theme_var.get(), "Dark")  # (the code keeps the English)
        box = next(w for w in self.all_widgets(d) if isinstance(w, ttk.Combobox) and w._own is d.theme_var)
        self.assertEqual((list(box.cget("values")), box.get()), (["Oscuro", "Claro", "Como Windows"], "Dark"))
        self.assertEqual(box.tk.call(box._w, "get"), "Oscuro")
        box.current(1)
        self.assertEqual(d.theme_var.get(), "Light")
        d.theme_var.set("Same as Windows")
        self.assertEqual(box.tk.call(box._w, "get"), "Como Windows")
        d.theme_var.set("Dark")
        # one that can be typed in: what isn't a choice stays as it is
        d.notebook.select(6)
        self.pump(0.05)  # (the page is filled as it's shown: <<NotebookTabChanged>> comes as an event)
        limit = next(w for w in self.all_widgets(d) if isinstance(w, ttk.Combobox) and w._own is d.limit_var)
        self.assertEqual(limit.tk.call(limit._w, "get"), "Sin límite")
        limit.delete(0, "end")
        limit.insert(0, "3 MB/s")
        self.assertEqual(d.limit_var.get(), "3 MB/s")
        d._save()
        self.assertEqual((app.settings.global_speed_limit, app.settings.theme), (3 * 1024 ** 2, "dark"))

    def test_searching_the_settings(self):
        app = self.make(language="es")
        d = dialogs.SettingsDialog(app, "general")
        for words in ("límite total", "total speed", "bandwidth"):  # in it, in English, and by what it's about
            d.search.var.set(words)
            self.pump(0.3)
            self.assertTrue(any("total" in i.text.casefold() for i in d.search.results), words)

    def test_the_pages_fit(self):
        for look in ("modernized", "legacy"):
            app = self.make(look=look, language="es")
            with mock.patch.object(dialogs.access, "sizes_that_fit", return_value=[100, 110]):  # (a small screen, which is said)
                d = dialogs.SettingsDialog(app, "general")
            d.build_all()  # (every page, to measure: those after the one opened are filled a moment later)
            self.pump(0.2)
            room = d.notebook.winfo_height(), d.notebook.winfo_width()
            for tab in d.notebook.tabs():
                page = d.nametowidget(tab)
                with self.subTest(look=look, page=d.notebook.tab(tab, "text")):
                    self.assertLessEqual(page.winfo_reqheight(), room[0])
                    self.assertLessEqual(page.winfo_reqwidth(), room[1])

    def test_names_are_left_alone(self):
        app = self.make(language="es")
        (t,) = self.add_tasks(1)
        t.filename = "Settings"
        app.refresh()
        self.assertIn("Settings", app.tree.item(t.id, "text"))

    def test_changing_it(self):
        i18n.set_language("en")
        for look in ("modernized", "legacy"):
            app = self.make(look=look, language="en")
            new = app.settings.copy()
            new.language = "es"
            app.apply_settings(new)
            self.pump(0.3)
            self.assertEqual(i18n.current(), "es")
            self.assertEqual(app.tree.heading("status", "text").strip(), "Estado")
            new = app.settings.copy()
            new.language = "en"
            app.apply_settings(new)
            self.pump(0.3)
            self.assertEqual(app.tree.heading("status", "text").strip(), "Status")
            app.quit()
            self.app = None

    def test_the_whole_of_it_at_once(self):
        """Opening windows isn't slower for it, to speak of."""
        app = self.make(language="es")
        start = time.perf_counter()
        for _ in range(3000):
            i18n.auto("3 of 17 pieces of something nobody has written down · 4.2 MB/s")
            i18n.auto("Waiting and slowing down…")
        self.assertLess(time.perf_counter() - start, 0.5)
        self.assertTrue(app.root.winfo_exists())


for name in [n for n in dir(WindowTests) if n.startswith("test_")]:  # (the others run in test_looks)
    if name not in WindowTests.__dict__:
        setattr(WindowTests, name, None)
del LanguageCase


if __name__ == "__main__":
    import unittest

    unittest.main()
