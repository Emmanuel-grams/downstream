"""Making Downstream one's own: the Settings > Window page, and the windows for start times, site rules, categories,
notifications, keyboard shortcuts and backups. (Laid out once for both looks.)"""

from __future__ import annotations

import datetime
import os
import time
import tkinter as tk
from tkinter import colorchooser, filedialog, ttk
from typing import TYPE_CHECKING

from .. import APP_NAME, backup, categories, clock, dates, install, winapi
from ..config import site_of
from . import accents
from . import keys as keymap
from .widgets import Dialog, make_button, order_buttons, show_message

if TYPE_CHECKING:
    from .main_window import App

DENSITIES = {"compact": "Compact", "normal": "Normal", "roomy": "Roomy"}
OPEN_DONE = {"open": "Opens the file", "folder": "Shows it in its folder", "properties": "Opens its Properties"}
OPEN_OTHER = {"properties": "Opens its Properties", "toggle": "Pauses or resumes it", "folder": "Shows it in its folder"}
VIEWS = {"all": "All downloads", "active": "Downloading", "queued": "Queued", "paused": "Paused", "completed": "Completed",
         "failed": "Failed", "last": "What was shown last"}
TRAY_CLICKS = {"show": "Opens the window", "add": "Opens Add download", "toggle": "Pauses or resumes everything"}
CORNERS = {"br": "Bottom right", "bl": "Bottom left", "tr": "Top right", "tl": "Top left"}
STATUS_ITEMS = {"graph": "Speed graph", "limit": "Speed limit", "queue": "Queue", "version": "Version"}
SPEED_UNITS = {"bytes": "Bytes (MB/s)", "bits": "Bits (Mb/s)"}
SIZE_UNITS = {"1024": "By 1024, as Windows shows them", "1000": "By 1000"}
RETRIES = {0: "No", 15: "After 15 minutes", 30: "After half an hour", 60: "After an hour", 180: "After 3 hours", 720: "After 12 hours"}
FOLDER_BY = {"none": "Nothing more", "site": "Site", "month": "Month"}


def _pick(labels: dict, text: str, usual):
    return next((k for k, label in labels.items() if label == text), usual)


def _head(d: Dialog, text: str, under: str = "", columns: int = 2) -> None:
    px = d.theme.px
    ttk.Label(d.body, text=text, style="Title.TLabel").grid(row=0, column=0, columnspan=columns, sticky="w",
                                                            pady=(0, px(2 if under else 12)))
    if under:
        ttk.Label(d.body, text=under, style="Muted.TLabel", justify="left", wraplength=px(440)).grid(
            row=1, column=0, columnspan=columns, sticky="w", pady=(0, px(12)))


def _foot(d: Dialog, row: int, ok: str, command, columns: int = 2, more=()) -> ttk.Frame:
    px = d.theme.px
    buttons = ttk.Frame(d.body)
    buttons.grid(row=row, column=0, columnspan=columns, sticky="e", pady=(px(16), 0))
    make_button(buttons, text="Cancel", command=d.cancel).pack(side="left")
    for text, run in more:
        make_button(buttons, text=text, command=run).pack(side="left", padx=(px(8), 0))
    make_button(buttons, text=ok, style="Accent.TButton", command=command).pack(side="left", padx=(px(8), 0))
    order_buttons(d.theme, buttons)
    d.bind("<Return>", lambda e: command())
    return buttons


# ---------------------------------------------------------------------------------------- starting at a set time

class StartAtDialog(Dialog):
    """When a download starts by itself. show() gives the time (time.time(); 0: not by itself), or None."""

    DAYS = 8

    def __init__(self, app: "App", current: float = 0.0, master=None):
        super().__init__(master or app.root, app.theme, "Start at a set time")
        self.app = app
        px, b = app.theme.px, self.body
        self._twelve = clock.twelve_hour(app.settings.clock)
        self._today = winapi.local_now().date()
        days = [self._today + datetime.timedelta(days=n) for n in range(self.DAYS)]
        self._days = {("Today" if n == 0 else "Tomorrow" if n == 1 else dates.on_weekday(d)): d for n, d in enumerate(days)}
        at = datetime.datetime.fromtimestamp(current) if current > time.time() else None
        if at is None:  # (the next whole hour, at least half an hour away)
            at = winapi.local_now().replace(tzinfo=None) + datetime.timedelta(minutes=90)
            at = at.replace(minute=0)
        day = next((label for label, d in self._days.items() if d == at.date()), "Today")
        _head(self, "Start at a set time", "It starts by itself then, whether or not its queue is running. Downstream has to be "
                                           "open, and this PC awake.")
        self.day_var, self.time_var = tk.StringVar(value=day), tk.StringVar(
            value=f"{at:%I:%M %p}".lstrip("0") if self._twelve else f"{at:%H:%M}")
        ttk.Label(b, text="Day").grid(row=2, column=0, sticky="w", padx=(0, px(12)), pady=px(3))
        ttk.Combobox(b, textvariable=self.day_var, values=list(self._days), state="readonly", width=24).grid(
            row=2, column=1, sticky="w", pady=px(3))
        ttk.Label(b, text="Time").grid(row=3, column=0, sticky="w", padx=(0, px(12)), pady=px(3))
        self._first = ttk.Entry(b, textvariable=self.time_var, width=12)
        self._first.grid(row=3, column=1, sticky="w", pady=px(3))
        _foot(self, 4, "Set", self._ok, more=[("Not by itself", self._never)] if current else ())

    def show(self, focus=None, wait=None):
        return super().show(focus=focus or self._first, wait=wait)

    def _never(self):
        self.result = 0.0
        self.destroy()

    def _ok(self):
        hhmm = clock.parse(self.time_var.get())
        if not hhmm:
            show_message(self, self.theme, "Start at a set time", "Enter the time like 11:30 PM or 23:30.", "warning")
            return
        hours, minutes = map(int, hhmm.split(":"))
        when = datetime.datetime.combine(self._days[self.day_var.get()], datetime.time(hours, minutes)).timestamp()
        if when <= time.time():
            show_message(self, self.theme, "Start at a set time", "That time has passed already.", "warning")
            return
        self.result = when
        self.destroy()


# ---------------------------------------------------------------------------------------- rules for sites

class SiteRuleDialog(Dialog):
    """What's different for one site's downloads. show() gives the rule (as in Settings.site_rules), or None."""

    def __init__(self, master, theme, app: "App", rule: dict | None = None):
        from .dialogs import AUTOMATIC, CONNECTION_CHOICES, SPEED_PRESETS, _browse_folder, speed_label

        super().__init__(master, theme, "Rule for a site")
        self.app, px, b = app, theme.px, self.body
        b.columnconfigure(1, weight=1)
        r = rule or {"site": "", "folder": "", "connections": 0, "limit": 0, "queue": "", "at_once": 0}
        _head(self, "Rule for a site", "For downloads from it and its subdomains, unless they're given something else.", 3)
        self.site_var, self.folder_var = tk.StringVar(value=r["site"]), tk.StringVar(value=r["folder"])
        self._usual, self._any = "As usual", "Any number"
        self.conn_var = tk.StringVar(value=self._usual if not r["connections"] else AUTOMATIC if r["connections"] < 0 else str(r["connections"]))
        self.limit_var = tk.StringVar(value=speed_label(r["limit"]))
        self.once_var = tk.StringVar(value=str(r["at_once"]) if r["at_once"] else self._any)
        self._queues = {"As usual": "", **{q["name"]: q["id"] for q in app.settings.queues}}
        self.queue_var = tk.StringVar(value=next((n for n, i in self._queues.items() if i == r["queue"]), "As usual"))

        def row(n, label, widget, span=2):
            ttk.Label(b, text=label).grid(row=n, column=0, sticky="w", padx=(0, px(12)), pady=px(3))
            widget.grid(row=n, column=1, columnspan=span, sticky="we" if span == 1 else "w", pady=px(3))
            return widget

        self._first = row(2, "Site", ttk.Entry(b, textvariable=self.site_var, width=32))
        row(3, "Save to", ttk.Entry(b, textvariable=self.folder_var, width=32), 1)
        make_button(b, text="Browse…", command=lambda: _browse_folder(self, self.folder_var)).grid(row=3, column=2, padx=(px(8), 0))
        row(4, "Connections", ttk.Combobox(b, textvariable=self.conn_var, values=[self._usual, *CONNECTION_CHOICES], state="readonly", width=14))
        row(5, "Speed limit", ttk.Combobox(b, textvariable=self.limit_var, values=SPEED_PRESETS, width=14))
        row(6, "At the same time", ttk.Combobox(b, textvariable=self.once_var, values=[self._any, *map(str, range(1, 11))], width=14))
        if len(self._queues) > 1:
            row(7, "Queue", ttk.Combobox(b, textvariable=self.queue_var, values=list(self._queues), state="readonly", width=20))
        _foot(self, 8, "Save", self._ok, 3)

    def show(self, focus=None, wait=None):
        return super().show(focus=focus or self._first, wait=wait)

    def _ok(self):
        from .dialogs import AUTOMATIC, parse_speed

        site = site_of(self.site_var.get())
        problem = "" if site and "." in site or site == "localhost" else "Enter the site, such as example.com."
        try:
            limit = parse_speed(self.limit_var.get())
        except ValueError:
            problem = problem or "Enter a speed such as 500 KB/s or 2 MB/s, or Unlimited."
        once = self.once_var.get().strip()
        if once != self._any and not (once.isdigit() and 1 <= int(once) <= 50):
            problem = problem or "Enter how many at the same time, from 1 to 50."
        folder = self.folder_var.get().strip()
        if folder and not os.path.isabs(os.path.expandvars(folder)):
            problem = problem or "Choose a folder, or leave it empty."
        if problem:
            show_message(self, self.theme, "Rule for a site", problem, "warning")
            return
        conn = self.conn_var.get()
        self.result = {"site": site, "folder": folder, "limit": limit, "queue": self._queues.get(self.queue_var.get(), ""),
                       "connections": 0 if conn == self._usual else -1 if conn == AUTOMATIC else int(conn),
                       "at_once": 0 if once == self._any else int(once)}
        self.destroy()


def rule_text(rule: dict, queues: list[dict]) -> str:
    """What a rule does, in a few words."""
    from .dialogs import speed_label

    out = []
    if rule["folder"]:
        out.append(os.path.basename(rule["folder"].rstrip("\\/")) or rule["folder"])
    if rule["connections"]:
        out.append("automatic connections" if rule["connections"] < 0 else
                   f"{rule['connections']} connection{'s' if rule['connections'] != 1 else ''}")
    if rule["limit"]:
        out.append(speed_label(rule["limit"]))
    if rule["at_once"]:
        out.append(f"{rule['at_once']} at a time")
    name = next((q["name"] for q in queues if q["id"] == rule["queue"]), "")
    return " · ".join(out + ([name] if name else [])) or "Nothing different"


# ---------------------------------------------------------------------------------------- categories

class CategoryDialog(Dialog):
    """A category's name, file types and folder. show() gives it (as in Settings.categories), or None."""

    def __init__(self, master, theme, taken: set[str], name: str = "", exts: str = "", folder: str = ""):
        from .dialogs import _browse_folder

        super().__init__(master, theme, "Category")
        px, b = theme.px, self.body
        b.columnconfigure(1, weight=1)
        self._taken, self._fixed = taken, name if categories.usual(name) else ""
        _head(self, name or "New category", columns=3)
        self.name_var, self.exts_var, self.folder_var = (tk.StringVar(value=v) for v in (name, exts, folder))
        ttk.Label(b, text="Name").grid(row=2, column=0, sticky="w", padx=(0, px(12)), pady=px(3))
        box = ttk.Entry(b, textvariable=self.name_var, width=24)
        box.grid(row=2, column=1, sticky="w", pady=px(3))
        ttk.Label(b, text="File types").grid(row=3, column=0, sticky="w", padx=(0, px(12)), pady=px(3))
        types = ttk.Entry(b, textvariable=self.exts_var, width=44)
        types.grid(row=3, column=1, columnspan=2, sticky="we", pady=px(3))
        ttk.Label(b, text="Folder").grid(row=4, column=0, sticky="w", padx=(0, px(12)), pady=px(3))
        ttk.Entry(b, textvariable=self.folder_var).grid(row=4, column=1, sticky="we", pady=px(3))
        make_button(b, text="Browse…", command=lambda: _browse_folder(self, self.folder_var)).grid(row=4, column=2, padx=(px(8), 0))
        ttk.Label(b, text="Empty: a folder of the category's name, in the download folder.", style="Small.TLabel").grid(
            row=5, column=1, columnspan=2, sticky="w")
        if self._fixed:
            box.state(["disabled"])
        if name == categories.OTHER:
            types.state(["disabled"])
        self._first = types if self._fixed else box
        _foot(self, 6, "OK", self._ok, 3)

    def show(self, focus=None, wait=None):
        return super().show(focus=focus or self._first, wait=wait)

    def _ok(self):
        name = self._fixed or self.name_var.get().strip()
        if not name or any(c in name for c in '\\/:*?"<>|') or name.strip(". ") != name:
            problem = "Enter a name that can also be a folder's."
        elif name.lower() in self._taken:
            problem = "There's a category of that name already."
        else:
            problem = ""
        folder = self.folder_var.get().strip()
        if folder and not os.path.isabs(os.path.expandvars(folder)) and (".." in folder or ":" in folder):
            problem = problem or "Choose a folder, or give one inside the download folder."
        if problem:
            show_message(self, self.theme, "Category", problem, "warning")
            return
        exts = " ".join(dict.fromkeys(e.strip(" .").lower() for e in self.exts_var.get().replace(",", " ").split() if e.strip(" .")))
        self.result = {"name": name, "exts": exts, "folder": folder}
        self.destroy()


class CategoriesDialog(Dialog):
    """The categories. show() gives those that were changed or added (as in Settings.categories), or None."""

    def __init__(self, master, theme, own: list[dict]):
        super().__init__(master, theme, "Categories")
        px, b = theme.px, self.body
        self.own = {c["name"]: dict(c) for c in own}
        _head(self, "Categories", "Downloads are sorted into these by their file type.")
        self.list = ttk.Treeview(b, columns=("name", "types", "folder"), show="headings", height=9, selectmode="browse")
        self.list.said = True
        for col, title, width in (("name", "Name", 130), ("types", "File types", 250), ("folder", "Folder", 130)):
            self.list.heading(col, text=title, anchor="w")
            self.list.column(col, width=px(width))
        self.list.grid(row=2, column=0, sticky="nsew")
        side = ttk.Frame(b)
        side.grid(row=2, column=1, sticky="n", padx=(px(10), 0))
        self.buttons = {}
        for text, run in (("Add…", self._add), ("Edit…", self._edit), ("Remove", self._remove)):
            self.buttons[text] = make_button(side, text=text, command=run)
            self.buttons[text].pack(fill="x", pady=(0, px(6)))
        self.list.bind("<Double-1>", lambda e: self._edit())
        self.list.bind("<<TreeviewSelect>>", lambda e: self._sync())
        _foot(self, 3, "Save", self._ok)
        self._fill()

    def _names(self) -> list[str]:
        return [*categories.CATEGORIES, *[n for n in self.own if not categories.usual(n)], categories.OTHER]

    def _exts(self, name: str) -> str:
        return self.own[name]["exts"] if name in self.own and name != categories.OTHER else " ".join(categories.CATEGORIES.get(name, ()))

    def _fill(self, select: str = "") -> None:
        self.list.delete(*self.list.get_children())
        for name in self._names():
            folder = self.own.get(name, {}).get("folder", "")
            self.list.insert("", "end", iid=name, values=(name, self._exts(name) or "everything else", folder or name))
        self.list.selection_set(select or self._names()[0])
        self._sync()

    def _sync(self) -> None:
        """Remove takes away one's own; one that's always there goes back to how it was."""
        name = next(iter(self.list.selection()), "")
        remove = self.buttons["Remove"]
        remove.configure(text="Reset" if categories.usual(name) else "Remove")
        remove.state(["!disabled"] if name in self.own else ["disabled"])

    def _ask(self, name: str = "") -> None:
        taken = {n.lower() for n in self._names() if n != name}
        c = CategoryDialog(self, self.theme, taken, name, self._exts(name) if name else "", self.own.get(name, {}).get("folder", "")).show()
        if c is None:
            return
        if name and c["name"] != name:
            self.own.pop(name, None)
        self.own[c["name"]] = c
        if categories.usual(c["name"]) and not c["folder"] and c["exts"] == " ".join(categories.CATEGORIES.get(c["name"], ())):
            del self.own[c["name"]]  # (as it always was)
        self._fill(c["name"])

    def _add(self):
        if len([n for n in self.own if not categories.usual(n)]) < categories.MOST:
            self._ask()

    def _edit(self):
        chosen = self.list.selection()
        if chosen:
            self._ask(chosen[0])

    def _remove(self):
        for name in self.list.selection():
            self.own.pop(name, None)
            self._fill(name if categories.usual(name) else "")

    def _ok(self):
        self.result = list(self.own.values())
        self.destroy()


# ---------------------------------------------------------------------------------------- notifications

class NotificationsDialog(Dialog):
    """Where notifications appear, and their sounds. Changes the values given (Settings' names -> variables)."""

    def __init__(self, master, theme, values: dict[str, tk.Variable]):
        super().__init__(master, theme, "Notifications")
        self.values, px, b = values, theme.px, self.body
        b.columnconfigure(1, weight=1)
        _head(self, "Notifications", columns=4)
        self.corner_var = tk.StringVar(value=CORNERS[values["toast_corner"].get()])
        self.quiet_var = tk.BooleanVar(value=values["quiet_fullscreen"].get())
        ttk.Label(b, text="Where they appear").grid(row=2, column=0, sticky="w", padx=(0, px(12)), pady=px(3))
        ttk.Combobox(b, textvariable=self.corner_var, values=list(CORNERS.values()), state="readonly", width=16).grid(
            row=2, column=1, columnspan=3, sticky="w", pady=px(3))
        ttk.Checkbutton(b, text="None while a full-screen program, a game or a presentation is in front", variable=self.quiet_var).grid(
            row=3, column=0, columnspan=4, sticky="w", pady=(px(6), px(8)))
        self.sounds = {}
        for r, (name, label) in enumerate((("sound_done", "When one finishes"), ("sound_failed", "When one fails")), start=4):
            value = values[name].get()
            kind = tk.StringVar(value={"": "Windows' sound", "none": "No sound"}.get(value, "A sound file"))
            path = tk.StringVar(value=value if value not in ("", "none") else "")
            self.sounds[name] = (kind, path)
            ttk.Label(b, text=label).grid(row=r, column=0, sticky="w", padx=(0, px(12)), pady=px(3))
            ttk.Combobox(b, textvariable=kind, values=["Windows' sound", "No sound", "A sound file"], state="readonly", width=16).grid(
                row=r, column=1, sticky="w", pady=px(3))
            make_button(b, text="Choose…", command=lambda n=name: self._choose(n)).grid(row=r, column=2, padx=(px(8), 0))
            make_button(b, text="Play", command=lambda n=name: winapi.play_sound(self._sound(n))).grid(row=r, column=3, padx=(px(8), 0))
        self.note = ttk.Label(b, text="", style="Small.TLabel")
        self.note.grid(row=6, column=0, columnspan=4, sticky="w")
        self._sync()
        _foot(self, 7, "OK", self._ok, 4)

    def _sync(self):
        names = [os.path.basename(path.get()) for kind, path in self.sounds.values() if kind.get() == "A sound file" and path.get()]
        self.note.configure(text="Sound files: " + ", ".join(names) if names else "")

    def _choose(self, name: str):
        path = filedialog.askopenfilename(parent=self, title="Choose a sound", filetypes=[("Sounds", "*.wav")],
                                          initialdir=os.path.expandvars(r"%SystemRoot%\Media"))
        if path:
            kind, var = self.sounds[name]
            var.set(os.path.normpath(path))
            kind.set("A sound file")
            self._sync()

    def _sound(self, name: str) -> str:
        kind, path = self.sounds[name]
        return {"Windows' sound": "", "No sound": "none"}.get(kind.get(), path.get())

    def _ok(self):
        self.values["toast_corner"].set(_pick(CORNERS, self.corner_var.get(), "br"))
        self.values["quiet_fullscreen"].set(self.quiet_var.get())
        for name in self.sounds:
            self.values[name].set(self._sound(name))
        self.result = True
        self.destroy()


# ---------------------------------------------------------------------------------------- making way

class MeanwhileDialog(Dialog):
    """When the downloads wait, or go slower. Changes the values given (Settings' names -> variables)."""

    def __init__(self, master, theme, values: dict[str, tk.Variable]):
        from .dialogs import SPEED_PRESETS

        super().__init__(master, theme, "Waiting and slowing down")
        self.values, px, b = values, theme.px, self.body
        self.mine = {name: type(v)(value=v.get()) for name, v in values.items()}
        _head(self, "Waiting and slowing down", "A download you resume yourself goes all the same.", 3)
        ttk.Label(b, text="The queues wait", style="Bold.TLabel").grid(row=2, column=0, columnspan=3, sticky="w", pady=(0, px(4)))
        ttk.Checkbutton(b, text="While the internet connection is metered", variable=self.mine["pause_metered"]).grid(
            row=3, column=0, columnspan=3, sticky="w", pady=px(2))
        low = ttk.Frame(b)
        low.grid(row=4, column=0, columnspan=3, sticky="w", pady=px(2))
        ttk.Checkbutton(low, text="On battery, once it's down to", variable=self.mine["pause_battery"]).pack(side="left")
        ttk.Spinbox(low, from_=5, to=95, increment=5, textvariable=self.mine["battery_level"], width=5).pack(side="left", padx=px(8))
        ttk.Label(low, text="percent").pack(side="left")
        slow = ttk.Frame(b)
        slow.grid(row=5, column=0, columnspan=3, sticky="w", pady=(px(14), px(4)))
        ttk.Label(slow, text="Everything goes no faster than", style="Bold.TLabel").pack(side="left")
        ttk.Combobox(slow, textvariable=self.mine["yield_speed"], values=SPEED_PRESETS[1:], width=11).pack(side="left", padx=(px(8), 0))
        ttk.Checkbutton(b, text="While a game, a film or a presentation is full screen", variable=self.mine["yield_screen"]).grid(
            row=6, column=0, columnspan=3, sticky="w", pady=px(2))
        ttk.Checkbutton(b, text="While other programs on this PC download", variable=self.mine["yield_others"]).grid(
            row=7, column=0, columnspan=3, sticky="w", pady=px(2))
        _foot(self, 8, "OK", self._ok, 3)

    def _ok(self):
        from .dialogs import parse_speed

        try:
            if not parse_speed(self.mine["yield_speed"].get()):
                raise ValueError
        except ValueError:
            show_message(self, self.theme, "Waiting and slowing down", "Enter a speed such as 500 KB/s or 2 MB/s.", "warning")
            return
        for name, v in self.values.items():
            v.set(self.mine[name].get())
        self.result = True
        self.destroy()


# ---------------------------------------------------------------------------------------- a bookmark

# It sends the page it's clicked on to Downstream, which asks before it downloads (see install.parse_link).
BOOKMARK = "javascript:void(location.href='downstream://add?url='+encodeURIComponent(location.href))"


class BookmarkDialog(Dialog):
    def __init__(self, master, app: "App"):
        super().__init__(master, app.theme, "A bookmark")
        self.app, px, b = app, app.theme.px, self.body
        _head(self, "A bookmark", "One click in any browser sends the page you're on, or the file it shows, to Downstream's Add "
                                  "window. It needs no extension, and sees nothing until you click it.")
        b.columnconfigure(1, weight=1)
        for n, text in enumerate(("Copy its address with the button below.",
                                  "In your browser, add a bookmark to the bookmarks bar: right-click the bar, then Add page.",
                                  "Give it a name such as “Send to Downstream”, and paste the address over the one that's there."), 1):
            ttk.Label(b, text=f"{n}.", style="Muted.TLabel").grid(row=1 + n, column=0, sticky="nw", padx=(0, px(8)), pady=px(3))
            ttk.Label(b, text=text, justify="left", wraplength=px(410)).grid(row=1 + n, column=1, sticky="w", pady=px(3))
        usable = install.is_installed_copy()
        ttk.Label(b, style="Small.TLabel", justify="left", wraplength=px(440), text=(
            "The browser asks before it opens Downstream, the first time at least." if usable else
            "Only the installed copy of Downstream opens such links: get it with Help > Get the installer.")).grid(
            row=5, column=0, columnspan=2, sticky="w", pady=(px(8), 0))
        buttons = ttk.Frame(b)
        buttons.grid(row=6, column=0, columnspan=2, sticky="e", pady=(px(16), 0))
        make_button(buttons, text="Close", command=self.cancel).pack(side="left")
        self.copy = make_button(buttons, text="Copy its address", style="Accent.TButton", command=self._copy)
        self.copy.pack(side="left", padx=(px(8), 0))
        order_buttons(app.theme, buttons)

    def _copy(self):
        self.clipboard_clear()
        self.clipboard_append(BOOKMARK)
        self.app._last_clip = BOOKMARK
        self.copy.configure(text="Copied")


# ---------------------------------------------------------------------------------------- choosing from a list

class TickDialog(Dialog):
    """Boxes to tick. show() gives the keys that were (in order), or None. usual: the ones the Usual button ticks."""

    def __init__(self, master, theme, title: str, under: str, items: list[tuple[str, str]], chosen: list[str], usual: list[str],
                 most: int = 99, columns: int = 2):
        super().__init__(master, theme, title)
        px = theme.px
        self._most, self._usual = most, usual
        _head(self, title, under, columns)
        self.vars = {key: tk.BooleanVar(value=key in chosen) for key, _ in items}
        per = -(-len(items) // columns)
        for n, (key, label) in enumerate(items):
            ttk.Checkbutton(self.body, text=label, variable=self.vars[key]).grid(row=2 + n % per, column=n // per, sticky="w",
                                                                                 padx=(0, px(24)), pady=px(2))
        _foot(self, 2 + per, "OK", self._ok, columns, [("Usual", self._reset)])

    def _reset(self):
        for key, var in self.vars.items():
            var.set(key in self._usual)

    def _ok(self):
        chosen = [key for key, var in self.vars.items() if var.get()]
        if not chosen or len(chosen) > self._most:
            show_message(self, self.theme, self.title(), "Choose at least one." if not chosen else
                         f"Choose {self._most} at most: there's no room for more.", "warning")
            return
        self.result = chosen
        self.destroy()


# ---------------------------------------------------------------------------------------- keyboard shortcuts

class KeysDialog(Dialog):
    """The keyboard shortcuts, and changing them. show() gives the changed ones (as in Settings.keys), or None."""

    def __init__(self, app: "App", master=None):
        super().__init__(master or app.root, app.theme, "Keyboard shortcuts")
        self.app, px, b = app, app.theme.px, self.body
        self.changed = dict(app.settings.keys)
        self._asking = ""
        _head(self, "Keyboard shortcuts", "Choose one and press Change, then the new keys.")
        self.list = ttk.Treeview(b, columns=("what", "keys"), show="headings", height=10, selectmode="browse")
        self.list.said = True
        self.list.heading("what", text="What it does", anchor="w")
        self.list.heading("keys", text="Keys", anchor="w")
        self.list.column("what", width=px(330))
        self.list.column("keys", width=px(120))
        self.list.grid(row=2, column=0, sticky="nsew")
        bar = ttk.Scrollbar(b, orient="vertical", command=self.list.yview)
        bar.grid(row=2, column=1, sticky="ns")
        self.list.configure(yscrollcommand=bar.set)
        row = ttk.Frame(b)
        row.grid(row=3, column=0, columnspan=2, sticky="we", pady=(px(8), 0))
        self.change = make_button(row, text="Change", command=self._ask)
        self.change.pack(side="left")
        make_button(row, text="No keys", command=lambda: self._set("")).pack(side="left", padx=(px(8), 0))
        make_button(row, text="Usual keys for all", command=self._reset).pack(side="left", padx=(px(8), 0))
        self.note = ttk.Label(b, text="", style="Muted.TLabel")
        self.note.grid(row=4, column=0, columnspan=2, sticky="w", pady=(px(8), 0))
        _foot(self, 5, "Save", self._ok)
        self.unbind("<Return>")
        self.list.bind("<Double-1>", lambda e: self._ask())
        self.bind("<KeyPress>", self._pressed)
        self._fill()
        self.list.selection_set(next(iter(keymap.ACTIONS)))

    def _fill(self):
        now = keymap.current(self.changed)
        for action, (label, _) in keymap.ACTIONS.items():
            if self.list.exists(action):
                self.list.set(action, "keys", now[action] or "–")
            else:
                self.list.insert("", "end", iid=action, values=(label, now[action] or "–"))

    def _ask(self):
        chosen = self.list.selection()
        if chosen:
            self._asking = chosen[0]
            self.note.configure(text="Press the new keys. Esc leaves them as they are.")
            self.focus_set()

    def _pressed(self, event):
        if not self._asking:
            return None
        if event.keysym == "Escape":
            self._asking = ""
            self.note.configure(text="")
            return "break"
        keys = keymap.from_event(event)
        if not keys:
            return "break"
        if not keymap.valid(keys):
            self.note.configure(text=f"{keys} can't be used. Use Ctrl or Alt with a key, or F1 to F12.")
            return "break"
        if not keymap.allowed(self._asking, keys):
            self.note.configure(text="For any program, use two of Ctrl, Alt and Shift with a key: Ctrl+Alt+D, say.")
            return "break"
        self._set(keys, self._asking)
        return "break"

    def _set(self, keys: str, action: str = ""):
        action = action or next(iter(self.list.selection()), "")
        if not action:
            return
        now = keymap.current(self.changed)
        other = next((a for a, k in now.items() if keys and k == keys and a != action), "")
        if other:
            self.changed[other] = ""
        self.changed[action] = keys
        if keys == keymap.ACTIONS[action][1]:
            del self.changed[action]
        self._asking = ""
        self.note.configure(text=f"“{keymap.ACTIONS[other][0]}” has no keys now." if other else "")
        self._fill()

    def _reset(self):
        self.changed.clear()
        self._asking = ""
        self.note.configure(text="")
        self._fill()

    def _ok(self):
        if self._asking:
            return
        self.result = dict(self.changed)
        self.destroy()


# ---------------------------------------------------------------------------------------- backups

class BackupDialog(Dialog):
    def __init__(self, app: "App"):
        super().__init__(app.root, app.theme, "Back up")
        self.app, px, b = app, app.theme.px, self.body
        _head(self, "Back up settings and downloads", "The settings and the download list go in one file. The downloaded files "
                                                      "themselves don't.")
        self.kind = tk.StringVar(value="account")
        for r, (value, label, note) in enumerate((
                ("account", "For this Windows account", "Everything, logins too, encrypted. Only this account on this PC can read it."),
                ("portable", "For another PC", "Not encrypted: anyone with the file can read the addresses in it. Without logins, "
                                               "cookies, folders and the proxy.")), start=1):
            ttk.Radiobutton(b, text=label, value=value, variable=self.kind).grid(row=2 * r, column=0, columnspan=2, sticky="w")
            ttk.Label(b, text=note, style="Small.TLabel", justify="left", wraplength=px(400)).grid(
                row=2 * r + 1, column=0, columnspan=2, sticky="w", padx=(px(26), 0), pady=(0, px(10)))
        _foot(self, 6, "Save…", self._ok)

    def _ok(self):
        path = filedialog.asksaveasfilename(parent=self, title="Save the backup", defaultextension=".dsbackup",
                                            initialfile=f"{APP_NAME} {winapi.local_now():%Y-%m-%d}.dsbackup",
                                            filetypes=[("Downstream backups", "*.dsbackup")])
        if not path:
            return
        try:
            backup.save(path, self.app.manager, self.kind.get() == "account")
        except (backup.BackupError, OSError) as e:
            show_message(self, self.theme, "Back up", f"It couldn't be saved: {getattr(e, 'strerror', None) or e}", "error")
            return
        self.destroy()
        self.app.confirm(f"Saved {os.path.basename(path)}")


class RestoreDialog(Dialog):
    @classmethod
    def open(cls, app: "App", path: str):
        try:
            data = backup.read(path)
        except backup.BackupError as e:
            show_message(app.root, app.theme, "Restore a backup", f"{e}.", "warning")
            return None
        return cls(app, data).show()

    def __init__(self, app: "App", data: dict):
        super().__init__(app.root, app.theme, "Restore a backup")
        self.app, self.data, px, b = app, data, app.theme.px, self.body
        self.tasks = backup.tasks_from(data, app.manager)
        made = datetime.datetime.fromtimestamp(data["made"]) if data["made"] else None
        when = f"Made on {dates.long(made)}, by Downstream {str(data.get('version', ''))[:20]}." if made else ""
        _head(self, "Restore a backup", when)
        self.settings_var, self.tasks_var = tk.BooleanVar(value=True), tk.BooleanVar(value=bool(self.tasks))
        ttk.Checkbutton(b, text="The settings, in place of the ones now", variable=self.settings_var).grid(row=2, column=0, sticky="w", pady=px(2))
        n, there = len(self.tasks), len(data["tasks"]) - len(self.tasks)
        box = ttk.Checkbutton(b, text=f"{n} download{'s' if n != 1 else ''}, added to the list", variable=self.tasks_var)
        box.grid(row=3, column=0, sticky="w", pady=px(2))
        if not n:
            box.state(["disabled"])
        notes = [f"{there} {'is' if there == 1 else 'are'} in the list already." if there else "",
                 "Unfinished ones are added paused." if n else ""]
        ttk.Label(b, text=" ".join(x for x in notes if x), style="Small.TLabel").grid(row=4, column=0, sticky="w", padx=(px(26), 0))
        _foot(self, 5, "Restore", self._ok)

    def _ok(self):
        if not (self.settings_var.get() or self.tasks_var.get()):
            return
        app = self.app
        self.destroy()
        if self.settings_var.get():
            app.apply_settings(backup.settings_from(self.data, app.settings))
        if self.tasks_var.get() and self.tasks:
            with app.manager.lock:
                app.manager.tasks += self.tasks
            app.manager.mark_dirty()
        app.refresh()
        app.confirm("Restored the backup")


# ---------------------------------------------------------------------------------------- Settings > Window

def fill_window(d, frame: ttk.Frame, var) -> None:
    """The page. d: the Settings window, whose d.own keeps what's chosen until it's saved."""
    from .main_window import COLUMNS, TOOLBAR, USUAL_COLUMNS, USUAL_TOOLBAR

    app, s, px = d.app, d.app.settings, d.theme.px
    frame.columnconfigure(1, weight=1)

    def choice(r, label, name, labels, width=26):
        ttk.Label(frame, text=label).grid(row=r, column=0, sticky="w", padx=(0, px(16)), pady=px(2))
        d.own[name] = (tk.StringVar(value=labels[getattr(s, name)]), labels)
        ttk.Combobox(frame, textvariable=d.own[name][0], values=list(labels.values()), state="readonly", width=width).grid(
            row=r, column=1, columnspan=2, sticky="w", pady=px(2))
        return r + 1

    def ticks(title, under, items, name, usual, most=99):
        chosen = TickDialog(d, d.theme, title, under, items, d.lists[name] or usual, usual, most).show()
        if chosen is not None:
            d.lists[name] = [] if chosen == usual else chosen

    d.lists = {"columns": list(s.columns), "toolbar": list(s.toolbar)}
    r = d._group(frame, 0, "List")
    r = choice(r, "Rows", "density", DENSITIES)
    r = choice(r, "Double-clicking a finished one", "open_done", OPEN_DONE)
    r = choice(r, "Double-clicking another", "open_other", OPEN_OTHER)
    r = choice(r, "Show first", "start_view", VIEWS)
    row = ttk.Frame(frame)
    row.grid(row=r, column=0, columnspan=3, sticky="w", pady=(px(4), 0))
    every = app._toolbar_all()
    make_button(row, text="Columns…", command=lambda: ticks(
        "Columns", "The list's, beside the name. (Or right-click its headings.)", [(c[0], c[1]) for c in COLUMNS], "columns",
        USUAL_COLUMNS)).pack(side="left")
    make_button(row, text="Toolbar buttons…", command=lambda: ticks(
        "Toolbar buttons", "", [(k, every[k][2]) for group in TOOLBAR for k in group], "toolbar", USUAL_TOOLBAR, 12)).pack(
        side="left", padx=(px(8), 0))
    make_button(row, text="Keyboard shortcuts…", command=d._change_keys).pack(side="left", padx=(px(8), 0))
    r = d._group(frame, r + 1, "Parts of the window")
    d._check(frame, r, "Captions under the toolbar's buttons", var("toolbar_text"))
    side = var("show_sidebar")
    d._check(frame, r + 1, "Sidebar", side)
    inside = ttk.Frame(frame)
    inside.grid(row=r + 2, column=0, columnspan=3, sticky="w", padx=(px(24), 0))
    boxes = [ttk.Checkbutton(inside, text=text, variable=var(name)) for text, name in (("Categories", "sidebar_categories"),
                                                                                       ("Numbers", "sidebar_counts"))]
    bar = var("show_statusbar")
    d._check(frame, r + 3, "Status bar", bar)
    below = ttk.Frame(frame)
    below.grid(row=r + 4, column=0, columnspan=3, sticky="w", padx=(px(24), 0))
    d.status_vars = {key: tk.BooleanVar(value=key in s.status_items) for key in STATUS_ITEMS}
    shown = [ttk.Checkbutton(below, text=text, variable=d.status_vars[key]) for key, text in STATUS_ITEMS.items()]
    for group in (boxes, shown):
        for box in group:
            box.pack(side="left", padx=(0, px(14)))
    d._follow(side, *boxes)
    d._follow(bar, *shown)
    d._check(frame, r + 5, "Progress and speed in the window's title", var("title_progress"))
    if winapi.IS_WINDOWS:
        tray = d._check(frame, r + 6, "Minimizing hides it in the notification area", var("minimize_to_tray"))
        d._follow(d.v["tray_icon"], tray)
        choice(r + 7, "Clicking the icon there", "tray_click", TRAY_CLICKS)


def fill_colours(d, frame: ttk.Frame, r: int, var) -> int:
    """Settings > Appearance: a set of colours, and units."""
    s, px = d.app.settings, d.theme.px
    names = {key: label for key, (label, _) in accents.SETS.items()}
    custom = "My own colour"
    names_shown = [*names.values(), custom]
    ttk.Label(frame, text="Colours").grid(row=r, column=0, sticky="w", padx=(0, px(16)), pady=px(4))
    row = ttk.Frame(frame)
    row.grid(row=r, column=1, columnspan=2, sticky="w", pady=px(4))
    d.accent = s.accent
    d.accent_var = tk.StringVar(value=names.get(s.accent, custom))
    ttk.Combobox(row, textvariable=d.accent_var, values=names_shown, state="readonly", width=26).pack(side="left")
    swatch = tk.Canvas(row, width=px(54), height=px(22), highlightthickness=0, bd=0, bg=d.theme.c["bg"])
    swatch.pack(side="left", padx=(px(10), 0))

    def paint():
        three = accents.stops(d.accent) or (d.theme.c.get("grad_a", d.theme.c["accent"]), d.theme.c.get("grad_b", d.theme.c["accent"]),
                                            d.theme.c.get("grad_c", d.theme.c["accent_hover"]))
        if d.accent == "default":
            from .theme import MODERN_PALETTES, PALETTES

            p = (MODERN_PALETTES if d.theme.modern else PALETTES)[d.theme.name]
            three = (p.get("grad_a", p["accent"]), p.get("grad_b", p["accent"]), p.get("grad_c", p["accent_hover"]))
        swatch.delete("all")
        for n, colour in enumerate(three):
            swatch.create_rectangle(n * px(18), 0, (n + 1) * px(18), px(22), fill=colour, width=0)

    def chosen(_e=None):
        label = d.accent_var.get()
        if label == custom:
            base = accents.stops(d.accent)
            picked = colorchooser.askcolor(base[1] if base else d.theme.c["accent"], parent=d, title="Choose a colour")[1]
            if picked:
                d.accent = picked.lower()
        else:
            d.accent = _pick(names, label, "default")
        d.accent_var.set(names.get(d.accent, custom))
        paint()

    row.winfo_children()[0].bind("<<ComboboxSelected>>", chosen)
    paint()
    d._check(frame, r + 1, "The app's icon in these colours too", var("accent_icon"))
    return r + 2


def fill_units(d, frame: ttk.Frame, r: int) -> int:
    s, px = d.app.settings, d.theme.px
    r = d._group(frame, r, "Numbers")
    for label, name, labels in (("Speeds in", "speed_units", SPEED_UNITS), ("Sizes", "size_units", SIZE_UNITS)):
        ttk.Label(frame, text=label).grid(row=r, column=0, sticky="w", padx=(0, px(16)), pady=px(4))
        d.own[name] = (tk.StringVar(value=labels[getattr(s, name)]), labels)
        ttk.Combobox(frame, textvariable=d.own[name][0], values=list(labels.values()), state="readonly", width=30).grid(
            row=r, column=1, columnspan=2, sticky="w", pady=px(4))
        r += 1
    return r


def save(d, s) -> None:
    """Put what's chosen on these pages into the settings."""
    for name, (variable, labels) in d.own.items():
        setattr(s, name, _pick(labels, variable.get(), getattr(s, name)))
    s.columns, s.toolbar = list(d.lists["columns"]), list(d.lists["toolbar"])
    s.status_items = [key for key, v in d.status_vars.items() if v.get()]
    s.accent = d.accent
    s.keys = dict(d.own_keys)
    s.site_rules = [dict(r) for r in d._site_rules]
    s.categories = [dict(c) for c in d.own_categories]
    for name in ("toast_corner", "sound_done", "sound_failed"):
        setattr(s, name, d.notify[name].get())
    s.quiet_fullscreen = bool(d.notify["quiet_fullscreen"].get())
    for name in ("toolbar_text", "show_sidebar", "sidebar_categories", "sidebar_counts", "show_statusbar", "title_progress",
                 "minimize_to_tray", "drop_window", "delete_to_bin", "pause_metered", "pause_battery", "accent_icon", "test_archives",
                 "find_checksums", "yield_screen", "yield_others"):
        if name in d.v:
            setattr(s, name, bool(d.v[name].get()))
