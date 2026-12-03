"""Downstream-Setup.exe's window: install, or update the copy that's installed (see install.py)."""

from __future__ import annotations

import os
import queue
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, ttk

from .. import APP_NAME, VERSION, install, updates
from . import alone
from .dialogs import INSTALL_LABELS
from .widgets import Dialog, make_button, order_buttons


class SetupDialog(Dialog):
    def __init__(self, root: tk.Tk, theme, settings, at: str = ""):
        self.settings = settings
        self.there = install.installed_version()
        mine = updates.parse_version(VERSION)
        self.newer_there = bool(self.there and self.there > mine)
        verb = "Update" if self.there and self.there < mine else "Install"
        super().__init__(root, theme, f"{verb} {APP_NAME}")
        px, b = theme.px, self.body
        ttk.Label(b, text=f"{verb} {APP_NAME} {VERSION}", style="Title.TLabel").pack(anchor="w")
        intro = "For your Windows account only, so no admin rights are needed."
        if self.newer_there:
            intro = (f"Version {install.version_text(self.there)} is already installed, which is newer. An older one "
                     "can't read its list, so it isn't put back.")
        elif self.there:
            intro = (f"Version {install.version_text(self.there)} is installed. Your settings, list and downloads stay "
                     "as they are. Choose another folder to move it there.")
        else:
            intro += " If you've used the portable copy, your settings, list and downloads stay as they are."
        ttk.Label(b, text=intro, style="Muted.TLabel", wraplength=px(440), justify="left").pack(
            anchor="w", pady=(px(4), px(12)))
        now = install.chosen() if self.there else {**install.OPTIONS,
                                                   "startup": install.OPTIONS["startup"] or settings.launch_at_startup}
        self.vars: dict[str, tk.BooleanVar] = {}
        self.folder_var = tk.StringVar(self, value=at or str(install.root()))
        if not self.newer_there:
            row = ttk.Frame(b)
            row.pack(fill="x", pady=(0, px(10)))
            ttk.Label(row, text="Folder").pack(side="left", padx=(0, px(10)))
            make_button(row, text="Browse…", command=self._browse).pack(side="right", padx=(px(8), 0))
            ttk.Entry(row, textvariable=self.folder_var).pack(side="left", fill="x", expand=True)
            for name, label in INSTALL_LABELS.items():
                self.vars[name] = tk.BooleanVar(self, value=now[name])
                ttk.Checkbutton(b, text=label, variable=self.vars[name]).pack(anchor="w", pady=px(2))
        self.status = ttk.Label(b, style="Small.TLabel", wraplength=px(440), justify="left")
        self.status.pack(anchor="w", pady=(px(10), 0))
        if not self.newer_there:
            self.status.configure(text="Windows may say the publisher is unknown: Downstream isn't code-signed.")
        buttons = ttk.Frame(b)
        buttons.pack(anchor="e", pady=(px(14), 0))
        self.cancel_button = make_button(buttons, text="Close" if self.newer_there else "Cancel", command=self.cancel)
        self.cancel_button.pack(side="left")
        self.go = make_button(buttons, text=verb, style="Accent.TButton", command=self._go)
        if not self.newer_there:
            self.go.pack(side="left", padx=(px(8), 0))
        order_buttons(theme, buttons)
        self._busy = False
        self._results: queue.Queue = queue.Queue()
        self.installed = False

    def options(self) -> dict[str, bool]:
        return {name: bool(v.get()) for name, v in self.vars.items()}

    def _browse(self):
        start = self.folder_var.get().strip()
        while start and not os.path.isdir(start) and os.path.dirname(start) != start:
            start = os.path.dirname(start)
        folder = filedialog.askdirectory(parent=self, title="Where to install Downstream", initialdir=start or None,
                                         mustexist=False)
        if folder:
            self.folder_var.set(install.suggest(os.path.normpath(folder)))

    def cancel(self):
        if not self._busy:  # (it's done in a moment, one way or the other)
            super().cancel()

    def _go(self):
        problem = install.why_not(self.folder_var.get())
        if problem:
            self.status.configure(text=problem, style="Danger.TLabel")
            return
        to = Path(os.path.abspath(self.folder_var.get().strip()))
        self._busy = True
        for button in (self.go, self.cancel_button):
            button.state(["disabled"])
        self.status.configure(text="Closing the Downstream that's open, if there is one…", style="Small.TLabel")
        options = self.options()

        def work():
            try:
                if not alone.open_copy_quits(self.settings):
                    self._results.put(("error", "Downstream is still open. Quit it (right-click its icon by the clock), "
                                                "then try again."))
                    return
                self._results.put(("step", "Installing…"))
                self._results.put(("ok", install.install(options, to=to)))
            except install.InstallError as e:
                self._results.put(("error", str(e)))
            except Exception as e:  # noqa: BLE001 - say what happened, whatever it was
                self._results.put(("error", f"{e.__class__.__name__}: {e}"))

        threading.Thread(target=work, daemon=True, name="ds-install").start()
        self._poll()

    def _poll(self):
        if not self.winfo_exists():
            return
        try:
            kind, value = self._results.get_nowait()
        except queue.Empty:
            self.after(100, self._poll)
            return
        if kind == "step":
            self.status.configure(text=value)
            self.after(50, self._poll)
            return
        self._busy = False
        if kind == "ok":
            try:
                install.start(value)
                self.installed = True
                self.destroy()
                return
            except install.InstallError as e:
                value = f"It's installed, but: {e}"
        for button in (self.go, self.cancel_button):
            button.state(["!disabled"])
        self.status.configure(text=value, style="Danger.TLabel")


def run(at: str = "") -> int:
    settings = alone.settings_here()
    root, theme = alone.open_root(settings, "Downstream.Setup")
    try:
        dialog = SetupDialog(root, theme, settings, at)
        dialog.show(focus=dialog.cancel_button if dialog.newer_there else dialog.go)
        return 0 if dialog.installed else 2
    finally:
        root.destroy()
