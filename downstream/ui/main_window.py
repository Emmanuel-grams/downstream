"""The main window."""

from __future__ import annotations

import dataclasses
import logging
import math
import os
import queue
import subprocess
import re
import sys
import threading
import time
import tkinter as tk
import webbrowser
from pathlib import Path
from tkinter import filedialog, ttk

from .. import APP_NAME, VERSION, clock, i18n, install, jumplist, metalink, shortcuts, speech, taskbar, updates, winapi
from ..browsers import ContactLog
from ..i18n import N_, ntr, tr
from ..categories import CATEGORY_NAMES
from ..config import Settings, data_dir
from ..engine import DownloadManager, Status
from ..engine.task import ACTIVE_STATUSES, PREVIEWABLE, DownloadTask
from ..integration import BROWSER_EXTENSION, aria2
from ..integration.pairing import load_or_create_key, prepare_extension
from ..integration.server import IntegrationServer
from ..taskbar import Taskbar
from ..tray import TrayIcon
from ..util import day_and_time, human_duration, human_size, human_speed, url_extension
from .dialogs import (
    SPEED_PRESETS,
    AddDialog,
    BatchDialog,
    CountdownDialog,
    GrabDialog,
    HashDialog,
    HostKeyDialog,
    InstallDialog,
    PropertiesDialog,
    QueuesDialog,
    SettingsDialog,
    downloadable,
    http_only,
    parse_speed,
    show_about,
    speed_label,
)
from . import access, fx
from .images import app_icon, pie_image
from .menus import PopupMenu
from .modern import (
    ACT_AFTER_MS,
    AuroraHeader,
    Card,
    GradientBar,
    GradientSegments,
    ModernSidebar,
    Reveal,
    RevealButton,
    Splash,
    logo_image,
    quiet_logo,
    ring_image,
    tile_image,
)
from .theme import CATEGORY_GLYPHS, Theme
from .touches import RowGlow, SpeedGraph, appear
from .widgets import (
    Dialog,
    MenuBar,
    MessageDialog,
    SegmentBar,
    SidebarItem,
    ToastManager,
    ToolButton,
    Tooltip,
    ask_yes_no,
    make_button,
    order_buttons,
    show_message,
    style_window,
)

log = logging.getLogger(__name__)

FILTERS = [
    ("all", "all", N_("All downloads")),
    ("active", "active", N_("Downloading")),
    ("queued", "clock", N_("Queued")),
    ("paused", "paused", N_("Paused")),
    ("completed", "done", N_("Completed")),
    ("failed", "failed", N_("Failed")),
]

COLUMNS = [
    # key, heading, width, anchor, stretch
    ("size", N_("Size"), 84, "e", False),
    ("progress", N_("Done"), 64, "e", False),
    ("speed", N_("Speed"), 88, "e", False),
    ("eta", N_("Time left"), 76, "e", False),
    ("status", N_("Status"), 220, "w", True),
    ("added", N_("Added"), 116, "w", False),
]
# The modern look's widths, for its larger type.
MODERN_WIDTHS = {"size": 92, "progress": 68, "speed": 100, "eta": 92, "status": 230, "added": 148}
PIE_STEPS = 24

STATUS_GAP = "\u2002"  # an en space: Status stands clear of the column before it, which is set to the right
DETAILS_HEIGHT = 250  # the modern look's details pane

SORT_LABELS = {
    None: N_("Queue order"), "name": N_("Name"), "size": N_("Size"), "progress": N_("Progress"),
    "speed": N_("Speed"), "eta": N_("Time left"), "status": N_("Status"), "added": N_("Date added"),
}

_STATUS_ORDER = {Status.DOWNLOADING: 0, Status.CONNECTING: 1, Status.VERIFYING: 2, Status.QUEUED: 3,
                 Status.PAUSED: 4, Status.FAILED: 5, Status.COMPLETED: 6}

SHORTCUTS = [
    ("Ctrl+N", N_("Add a download")),
    ("Ctrl+B", N_("Add several downloads")),
    ("Ctrl+G", N_("Grab links from a page")),
    ("Ctrl+V", N_("Add the link on the clipboard (in the list)")),
    ("Ctrl+R", N_("Resume selected")),
    ("Ctrl+P", N_("Pause selected")),
    ("Delete", N_("Remove selected from the list")),
    ("Shift+Delete", N_("Remove selected and delete the files")),
    ("Enter", N_("Open the file (or properties if not finished)")),
    ("Alt+Enter", N_("Properties")),
    ("Ctrl+H", N_("Check the file's MD5 and SHA-256")),
    ("Ctrl+C", N_("Copy the address")),
    ("Ctrl+Up / Ctrl+Down", N_("Move in the queue")),
    ("Ctrl+A", N_("Select all")),
    ("Ctrl+F", N_("Search")),
    ("Esc", N_("Close the notifications")),
    ("Ctrl+,", N_("Settings")),
    ("Ctrl+Q", N_("Quit")),
]


class App:
    def __init__(self, root: tk.Tk, settings: Settings, settings_path: Path, manager: DownloadManager,
                 start_minimized: bool = False, key: str = "", updated_from: str = ""):
        self.root = root
        self.key = key or load_or_create_key(data_dir())
        if BROWSER_EXTENSION:  # (work in progress, off for now: see integration/__init__.py)
            # Downstream's own copy of the extension, with the pairing key, is what browsers load.
            prepare_extension(data_dir(), self.key)
        self.settings_path = settings_path
        self.manager = manager
        self.theme = Theme(root, settings.theme, settings.look)
        self.theme.access = access.from_settings(settings, self.theme.dpi_scale)
        self.theme.refresh()
        self.clock = fx.clock_for(root)
        self.clock.enabled = access.moving(settings)
        self.reveal = Reveal(root, self.theme, self.clock)  # button edges light up near the pointer (modern look)
        self.header: AuroraHeader | None = None  # the modern look's toolbar
        self.splash: Splash | None = None
        self._hover_row: str | None = None
        self._rebuilding = False
        self.ui_queue: queue.Queue = queue.Queue()
        self.toasts = ToastManager(root, self.theme)
        self.speaker = speech.Speaker()
        self._set_up_toasts()
        self.filter_key = "all"
        self.sort_key: str | None = None
        self.sort_reverse = False
        self._row_cache: dict[str, tuple] = {}
        self._shown_ids: list[str] = []
        self._tk_widgets: list[tuple[tk.Widget, str, str]] = []
        self._awake = False
        self._quitting = False  # quit() has begun: the window is going, or gone
        self.speed_graph: SpeedGraph | None = None
        self._speed_at = 0.0  # when the graph last had a sample
        self._progress_to = 0  # where the legacy look's bar is going
        self.taskbar = Taskbar(root)
        self._asking = False  # about losing what's downloaded
        self.seen_by_sites: list = []  # the addresses looked up in Settings > Privacy, until Downstream closes
        self._last_clip = None
        self._clip_tick = 0
        self._details_task_id: str | None = None
        self._dots: dict[str, tk.PhotoImage] = {}
        self._fits: dict[tuple[str, int, str], str] = {}  # text cut to a column's width (see _fitted)
        self._fit_name = self._fit_status = 10_000
        self._now, self._twelve = time.time(), False

        root.title(APP_NAME)
        self._make_icons()
        self.contacts = ContactLog(data_dir() / "browsers.json") if BROWSER_EXTENSION else None
        self._aria2_tasks: dict[str, str] = {}  # what an extension knows a download as -> its id
        self.aria2 = aria2.Receiver(
            enabled=lambda: self.settings.aria2_enabled, secret=self.aria2_secret,
            add=lambda item: self._api_request("add", {"items": [item], "client": "aria2"}),
            stats=self._aria2_stats, status=self._aria2_status)
        self.server = self._make_server(settings.server_port)
        self.server.start()
        self.tray: TrayIcon | None = None
        self._apply_tray()
        self._build()
        self._bind_keys()
        self._restore_geometry()
        self.theme.on_change(self._on_theme_change)
        root.protocol("WM_DELETE_WINDOW", self.close_window)
        self._last_clip = self.read_clipboard()
        root.update_idletasks()
        style_window(root, self.theme)
        self._shown = False
        play = (self.theme.modern and settings.startup_animation and not start_minimized
                and not access.still(settings))
        if start_minimized and self.tray_running:
            pass  # started at sign-in: wait in the notification area, out of the taskbar
        elif start_minimized:
            root.iconify()
            self._shown = True
        else:
            if play:
                self._set_alpha(0.0)  # the window lays itself out unseen while the animation plays
            root.deiconify()
            self._shown = True
        self.refresh()
        root.after(60, self._fit_details)
        if play:
            self._play_splash()
        self._poll()
        if updated_from:
            root.after(1500, lambda: self.toasts.show(
                f"{APP_NAME} was updated", f"You now have version {VERSION} (it was {updated_from}).", "success",
                duration=9000))
        if updates.check_due(settings):
            root.after(20_000, self._check_for_update)  # once the start's own work has settled

    @property
    def settings(self) -> Settings:
        return self.manager.settings

    # ================================================================== startup animation

    def _set_alpha(self, value: float):
        try:
            self.root.attributes("-alpha", value)
        except tk.TclError:
            pass

    def _play_splash(self):
        """The modern look's startup animation, over the (still invisible) window."""
        root = self.root
        try:
            root.update_idletasks()
            m = re.match(r"(\d+)x(\d+)\+?(-?\d+)\+?(-?\d+)", root.geometry())
            w, h, x, y = (int(v) for v in m.groups()) if m else (root.winfo_width(), root.winfo_height(), 0, 0)
            self.splash = Splash(root, self.theme, (x, y, w, h), on_reveal=self._reveal, on_done=self._splash_done)
        except Exception:
            log.exception("Startup animation failed")
            self.splash = None
            self._set_alpha(1.0)

    def _reveal(self):
        """The animation hands over: the window fades in (on the animation's clock, which always runs)."""
        clock = self.splash.clock if self.splash is not None else fx.Clock(self.root)
        fx.fade_window(clock, self.root, 0.0, 1.0, Splash.FADE * 1000, done=lambda: self._set_alpha(1.0),
                       key="reveal")
        self.root.after(int(Splash.FADE * 1000) + 600, lambda: self._set_alpha(1.0))  # in case a frame was lost

    def _splash_done(self):
        self.splash = None
        if self.root.state() == "normal":
            self.root.lift()
            self.root.focus_force()

    # ================================================================== construction

    def _make_icons(self):
        """The window's own icon, in the title bar and on the taskbar: the logo, or the original one in the
        legacy look."""
        root, px = self.root, self.theme.px
        if self.theme.modern:
            sizes = sorted({16, px(16), px(24), px(32)}, reverse=True)
            root._app_icons = tuple(logo_image(root, size) for size in sizes)
        else:
            accent = self.theme.legacy["accent"]
            root._app_icons = (app_icon(root, px(32), accent), app_icon(root, 16, accent))
        root.iconphoto(True, *root._app_icons)

    def _make_dots(self):
        self._dots = {}  # drawn lazily by _pie: (state, step) -> image

    def _pie(self, state: str, step: int, marked: bool = False) -> tk.PhotoImage:
        """Row icon: a pie that fills as the download progresses, coloured by state. In the modern look a
        selected row's icon is marked (see _mark_selected)."""
        marked = marked and self.theme.modern
        key = (state, step, marked)
        img = self._dots.get(key)
        if img is None and self.theme.modern:
            px, c = self.theme.px, self.theme.c
            img = ring_image(self.root, self.theme, px(16), px(32), px(14), state, step / PIE_STEPS,
                             c["select"] if marked else c["surface"], marked=marked)
            self._dots[key] = img
        elif img is None:
            c, px = self.theme.c, self.theme.px
            color = {"active": c["accent"], "queued": c["warning"], "paused": c["faint"], "completed": c["success"],
                     "failed": c["danger"]}[state]
            img = pie_image(self.root, px(14), px(30), px(13), color, c["bar_bg"], c["surface"], step / PIE_STEPS,
                            check=c.get("mark", "#ffffff") if state == "completed" else None)
            self._dots[key] = img
        return img

    def _tk(self, widget, key: str = "bg", option: str = "bg"):
        """Register a plain tk widget so theme switches recolour it."""
        widget.configure(**{option: self.theme.c[key]})
        self._tk_widgets.append((widget, key, option))
        return widget

    def _build(self):
        root, px, theme = self.root, self.theme.px, self.theme
        root.columnconfigure(0, weight=1)
        root.rowconfigure(3, weight=1)
        self._make_dots()
        self.header = None

        # ---- menu bar
        self.menubar = MenuBar(root, theme)
        self.menubar.grid(row=0, column=0, sticky="we", padx=px(4), pady=(px(2), 0))
        self.menubar.add(tr("File"), self._menu_file)
        self.menubar.add(tr("Downloads"), self._menu_downloads)
        self.menubar.add(tr("View"), self._menu_view)
        self.menubar.add(tr("Tools"), self._menu_tools)
        self.menubar.add(tr("Help"), self._menu_help)

        if theme.modern:
            self._build_header()
        else:
            self._build_toolbar()

        # ---- body: sidebar | list + details
        body = self._tk(tk.Frame(root))
        body.grid(row=3, column=0, sticky="nsew")
        body.columnconfigure(2, weight=1)
        body.rowconfigure(0, weight=1)
        if theme.modern:
            cats = [(f"cat:{cat}", CATEGORY_GLYPHS[cat], tr(cat)) for cat in CATEGORY_NAMES]
            sections = [(tr("Downloads"), [(key, glyph, tr(text)) for key, glyph, text in FILTERS]),
                        (tr("Categories"), cats)]
            if self.settings.queues:  # (only once there's more than the main queue)
                sections.append((tr("Queues"), [(f"queue:{qid}", "queue", name) for qid, name in self._queue_list()]))
            side = ModernSidebar(body, theme, self.clock, sections, self.set_filter, width=px(206), reveal=self.reveal)
            side.grid(row=0, column=0, sticky="ns")
            self.side_items = side.items
            side.select(self.filter_key)
        else:
            side = self._tk(tk.Frame(body, width=px(206)), "surface")
            side.grid(row=0, column=0, sticky="ns")
            side.pack_propagate(False)
            self._build_sidebar(side)
        self.paned = ttk.Panedwindow(body, orient="vertical")
        self.paned.grid(row=0, column=2, sticky="nsew")
        if theme.modern:
            # The list and the details stand on the backdrop as raised cards (see modern.Card), so no line
            # is needed between them and the sidebar.
            list_card = Card(self.paned, theme, bottom=px(6))
            self._build_list(list_card.inner)
            self.details = Card(self.paned, theme, inner_height=px(DETAILS_HEIGHT), top=px(4))
            self._build_details(self.details.inner)
            list_frame = list_card
            self.cards = [list_card, self.details]  # their edges light up while downloads run
        else:
            self.cards = []
            self._tk(tk.Frame(body, width=1), "border").grid(row=0, column=1, sticky="ns")
            list_frame = self._tk(tk.Frame(self.paned), "surface")
            self._build_list(list_frame)
            self.details = self._tk(tk.Frame(self.paned), "surface")
            self._build_details(self.details)
        self.paned.add(list_frame, weight=4)
        if self.settings.show_details:
            self.paned.add(self.details, weight=0)

        # ---- status bar
        self._tk(tk.Frame(root, height=1), "border").grid(row=4, column=0, sticky="we")
        sb = self._tk(tk.Frame(root))
        sb.grid(row=5, column=0, sticky="we")
        self.status_left = self._status_label(sb, "")
        self.status_left.pack(side="left", padx=(px(12), 0), pady=px(4))
        # A passing word beside it, for actions that show nothing else (see confirm()).
        self.status_note = self._status_label(sb, "")
        # The version, at the far right; it opens the About page.
        self.status_version = self._status_label(sb, f"{APP_NAME} {VERSION}", clickable=True)
        self.status_version.pack(side="right", padx=(px(6), px(12)))
        self.status_version.bind("<Button-1>", lambda e: self.settings_dialog("about"))
        self._tk(tk.Frame(sb, width=1), "border").pack(side="right", fill="y", padx=px(6), pady=px(5))
        self.status_server = None
        if BROWSER_EXTENSION:
            self.status_server = self._status_label(sb, "", clickable=True)
            self.status_server.pack(side="right", padx=px(6))
            self.status_server.bind("<Button-1>", lambda e: self.settings_dialog("browser"))
        self.status_queue = self._status_label(sb, "", clickable=True)
        self.status_queue.pack(side="right", padx=px(6))
        self.status_queue.bind("<Button-1>", lambda e: self.toggle_queue())
        self.status_limit = self._status_label(sb, "", clickable=True)
        self.status_limit.pack(side="right", padx=px(6))
        self.status_limit.bind("<Button-1>", self._speed_popup)
        self.status_speed = self._status_label(sb, "")
        self.status_speed.configure(font=theme.fonts["bold"])
        self.status_speed.pack(side="right", padx=px(10))
        # The last minute's speed, beside it while there is any; a click opens the statistics.
        graph = SpeedGraph(sb, theme)
        if self.speed_graph is not None:
            graph.samples.extend(self.speed_graph.samples)  # (the window is being built again, in another look)
        self.speed_graph = graph
        graph.bind("<Button-1>", lambda e: self.show_stats())
        Tooltip(graph, lambda: tr("The last minute, up to {speed}", speed=human_speed(self.speed_graph.top)), theme)

    # The toolbar's buttons: key, icon, caption, action, tooltip (None marks a gap between groups).
    def _toolbar_items(self):
        return [
            ("add", "add", tr("Add URL"), self.add_dialog, tr("Add a download (Ctrl+N)")),
            ("batch", "batch", tr("Batch"), self.batch_dialog, tr("Add many links at once (Ctrl+B)")),
            None,
            ("resume", "play", tr("Resume"), self.resume_selected, tr("Resume the selected downloads (Ctrl+R)")),
            ("pause", "pause", tr("Pause"), self.pause_selected, tr("Pause the selected downloads (Ctrl+P)")),
            ("remove", "delete", tr("Remove"), self.remove_selected, tr("Remove the selected downloads (Delete)")),
            None,
            ("queue", "stop", tr("Stop queue"), self.toggle_queue, tr("Start or stop processing the queue")),
            ("pause_all", "pause", tr("Pause all"), self.pause_all, tr("Pause every download")),
            None,
            ("schedule", "calendar", tr("Scheduler"), lambda: self.settings_dialog("scheduler"),
             tr("Start and stop the queue at set times")),
            ("settings", "settings", tr("Settings"), self.settings_dialog, tr("Settings (Ctrl+,)")),
        ]

    def _build_header(self):
        """The modern look's toolbar: buttons and the search box on the aurora header."""
        theme, px, c = self.theme, self.theme.px, self.theme.c
        self.header = header = AuroraHeader(self.root, theme, self.clock, self.reveal)
        header.grid(row=1, column=0, sticky="we")
        self.buttons = {}
        for item in self._toolbar_items():
            if item is None:
                header.add_separator()
            else:
                self.buttons[item[0]] = header.add_button(*item, primary=item[0] == "add")
        why = {"resume": self._why_resume, "pause": self._why_pause, "pause_all": self._why_pause_all,
               "remove": tr("Select the downloads to remove first.")}
        for key, reason in why.items():
            self.buttons[key].why = reason
        search = tk.Frame(header, bg=c["field"])
        icon = tk.Label(search, text=theme.glyph("search"), font=theme.fonts["icon_small"], bg=c["field"],
                        fg=c["muted"])
        icon.pack(side="left", padx=(0, px(6)))
        self._build_search_entry(search, c["field"])
        header.set_search(search)
        self.search_entry.bind("<FocusIn>", lambda e: header.search_focus(True), add="+")
        self.search_entry.bind("<FocusOut>", lambda e: header.search_focus(False), add="+")

    def _build_search_entry(self, parent, bg: str):
        theme, px = self.theme, self.theme.px
        self.search_var = tk.StringVar()
        self.search_entry = tk.Entry(parent, textvariable=self.search_var, relief="flat", width=26,
                                     font=theme.fonts["base"], borderwidth=0, bg=bg, fg=theme.c["text"],
                                     insertbackground=theme.c["text"], selectbackground=theme.c["select"],
                                     selectforeground=theme.c["text"])
        self.search_entry.pack(side="left", ipady=px(5), fill="x", expand=True)
        self.search_hint = tk.Label(parent, text=tr("Search downloads"), font=theme.fonts["base"], bg=bg,
                                    fg=theme.c["muted"])
        self.search_hint.bind("<Button-1>", lambda e: self.search_entry.focus_set())
        self._place_search_hint()
        self.search_var.trace_add("write", lambda *a: (self._place_search_hint(), self.refresh()))
        self.search_entry.bind("<FocusIn>", lambda e: self._place_search_hint())
        self.search_entry.bind("<FocusOut>", lambda e: self._place_search_hint())
        self.search_entry.bind("<Escape>", lambda e: (self.search_var.set(""), self.tree.focus_set()))

    def _build_toolbar(self):
        """The legacy look's toolbar."""
        root, px, theme = self.root, self.theme.px, self.theme
        tb = self._tk(tk.Frame(root))
        tb.grid(row=1, column=0, sticky="we", padx=px(8), pady=(0, px(6)))
        self.buttons: dict[str, ToolButton] = {}

        def button(key, glyph, text, command, tip):
            b = ToolButton(tb, theme, glyph, text, command, tip)
            b.pack(side="left", padx=px(1))
            self.buttons[key] = b

        def sep():
            self._tk(tk.Frame(tb, width=1), "border").pack(side="left", fill="y", padx=px(8), pady=px(8))

        button("add", "add", tr("Add URL"), self.add_dialog, tr("Add a download (Ctrl+N)"))
        button("batch", "batch", tr("Batch"), self.batch_dialog, tr("Add many links at once (Ctrl+B)"))
        sep()
        button("resume", "play", tr("Resume"), self.resume_selected, tr("Resume the selected downloads (Ctrl+R)"))
        button("pause", "pause", tr("Pause"), self.pause_selected, tr("Pause the selected downloads (Ctrl+P)"))
        button("remove", "delete", tr("Remove"), self.remove_selected, tr("Remove the selected downloads (Delete)"))
        sep()
        button("queue", "stop", tr("Stop queue"), self.toggle_queue, tr("Start or stop processing the queue"))
        button("pause_all", "pause", tr("Pause all"), self.pause_all, tr("Pause every download"))
        sep()
        button("schedule", "calendar", tr("Scheduler"), lambda: self.settings_dialog("scheduler"),
               tr("Start and stop the queue at set times"))
        button("settings", "settings", tr("Settings"), self.settings_dialog, tr("Settings (Ctrl+,)"))

        search = self._tk(tk.Frame(tb, highlightthickness=1), "surface2")
        self._tk(search, "border", "highlightbackground")
        self._tk(search, "accent", "highlightcolor")
        search.pack(side="right", padx=(px(8), px(2)))
        icon = self._tk(tk.Label(search, text=theme.glyph("search"), font=theme.fonts["icon_small"]), "surface2")
        self._tk(icon, "muted", "fg")
        icon.pack(side="left", padx=(px(8), px(4)))
        self.search_var = tk.StringVar()
        self.search_entry = tk.Entry(search, textvariable=self.search_var, relief="flat", width=26,
                                     font=theme.fonts["base"], borderwidth=0)
        for key, opt in (("surface2", "bg"), ("text", "fg"), ("text", "insertbackground"),
                         ("select", "selectbackground"), ("text", "selectforeground")):
            self._tk(self.search_entry, key, opt)
        self.search_entry.pack(side="left", ipady=px(5), padx=(0, px(8)))
        self.search_hint = self._tk(tk.Label(search, text=tr("Search downloads"), font=theme.fonts["base"]), "surface2")
        self._tk(self.search_hint, "muted", "fg")
        self.search_hint.bind("<Button-1>", lambda e: self.search_entry.focus_set())
        self._place_search_hint()
        self.search_var.trace_add("write", lambda *a: (self._place_search_hint(), self.refresh()))
        self.search_entry.bind("<FocusIn>", lambda e: self._place_search_hint())
        self.search_entry.bind("<FocusOut>", lambda e: self._place_search_hint())
        self.search_entry.bind("<Escape>", lambda e: (self.search_var.set(""), self.tree.focus_set()))

        self._tk(tk.Frame(root, height=1), "border").grid(row=2, column=0, sticky="we")

    def _status_label(self, parent, text, clickable=False):
        label = self._tk(tk.Label(parent, text=text, font=self.theme.fonts["small"],
                                  cursor="hand2" if clickable else ""))
        self._tk(label, "muted", "fg")
        if clickable:
            label.bind("<Enter>", lambda e: label.configure(fg=self.theme.c["text"]))
            label.bind("<Leave>", lambda e: label.configure(fg=self.theme.c["muted"]))
        return label

    def _place_search_hint(self):
        if self.search_var.get() or self.root.focus_get() is self.search_entry:
            self.search_hint.place_forget()
        else:
            self.search_hint.place(in_=self.search_entry, x=0, rely=0.5, anchor="w")

    def _build_sidebar(self, side):
        px = self.theme.px
        self.side_items: dict[str, SidebarItem] = {}

        def section(text):
            label = self._tk(tk.Label(side, text=text, font=self.theme.fonts["small_bold"], anchor="w"), "surface")
            self._tk(label, "muted", "fg")
            label.pack(fill="x", padx=px(16), pady=(px(14), px(4)))

        section(tr("Downloads"))
        for key, glyph, text in FILTERS:
            item = SidebarItem(side, self.theme, key, glyph, tr(text), self.set_filter)
            item.pack(fill="x")
            self.side_items[key] = item
        section(tr("Categories"))
        for cat in CATEGORY_NAMES:
            item = SidebarItem(side, self.theme, f"cat:{cat}", CATEGORY_GLYPHS[cat], tr(cat), self.set_filter)
            item.pack(fill="x")
            self.side_items[f"cat:{cat}"] = item
        if self.settings.queues:
            section(tr("Queues"))
            for qid, name in self._queue_list():
                item = SidebarItem(side, self.theme, f"queue:{qid}", "queue", name, self.set_filter)
                item.pack(fill="x")
                self.side_items[f"queue:{qid}"] = item
        self.side_items["all"].set_selected(True)

    def _queue_list(self) -> list[tuple[str, str]]:
        """Every queue, main first: [(id, name)]."""
        return [("", tr("Main queue"))] + [(q["id"], q["name"]) for q in self.settings.queues]

    def _build_list(self, frame):
        px = self.theme.px
        frame.rowconfigure(0, weight=1)
        frame.columnconfigure(0, weight=1)
        cols = [c[0] for c in COLUMNS]
        self.tree = ttk.Treeview(frame, columns=cols, show="tree headings", selectmode="extended", height=4)
        prefix, zoom = self._width_prefix, self.theme.access.zoom
        widths = {k: round(v * zoom) for k, v in (self.settings.column_widths or {}).items()
                  if isinstance(v, (int, float))}
        self.tree.heading("#0", text=tr("Name"), anchor="w", command=lambda: self.sort_by("name"))
        self.tree.column("#0", width=widths.get(prefix + "#0", px(300)), minwidth=px(160), stretch=True, anchor="w")
        for key, heading, width, anchor, stretch in COLUMNS:
            if self.theme.modern:
                width = MODERN_WIDTHS[key]
            self.tree.heading(key, text=self._heading(key, heading), anchor=anchor, command=lambda k=key: self.sort_by(k))
            self.tree.column(key, width=widths.get(prefix + key, px(width)), minwidth=px(50), anchor=anchor,
                             stretch=stretch)
        ysb = ttk.Scrollbar(frame, orient="vertical", command=self.tree.yview)
        self.tree.grid(row=0, column=0, sticky="nsew")
        ysb.grid(row=0, column=1, sticky="ns")

        def scrolled(first, last):  # the scroll bar only when there's something to scroll
            ysb.set(first, last)
            if float(first) <= 0.0 and float(last) >= 1.0:
                ysb.grid_remove()
            else:
                ysb.grid()

        self.tree.configure(yscrollcommand=scrolled)
        self.tree.bind("<Configure>", lambda e: self._fit_columns(e.width))
        self._configure_tags()
        self._marked: set[str] = set()
        if self.theme.modern:
            # Rows light up under the pointer, and selected ones are marked.
            self.tree.bind("<<TreeviewSelect>>", lambda e: (self._set_hover_row(self._hover_row, force=True),
                                                            self._mark_selected(),
                                                            self.update_details(force=True)))
            self.tree.bind("<Motion>", lambda e: self._set_hover_row(self.tree.identify_row(e.y) or None))
            self.tree.bind("<Leave>", lambda e: self._set_hover_row(None))
        else:
            self.tree.bind("<<TreeviewSelect>>", lambda e: self.update_details(force=True))
        self.tree.bind("<Double-1>", self._on_double_click)
        self.tree.bind("<Button-3>", self._context_menu)
        self.tree.bind("<Return>", lambda e: self.open_selected())
        self.tree.bind("<Alt-Return>", lambda e: self.properties_selected())

        # An empty list says what's missing and what to do about it, with a button that does it. (In the modern look,
        # under the logo, faded.)
        self.empty_box = self._tk(tk.Frame(frame), "surface")
        if self.theme.modern:
            self._empty_art = quiet_logo(self.root, self.theme, px(64))
            self._tk(tk.Label(self.empty_box, image=self._empty_art, bd=0), "surface").pack()
        self.empty_title = ttk.Label(self.empty_box, style="SurfaceTitle.TLabel")
        self.empty_title.pack(pady=(px(8), px(4)))
        self.empty_text = ttk.Label(self.empty_box, style="SurfaceMuted.TLabel", justify="center", wraplength=px(380))
        self.empty_text.pack()
        if self.theme.modern:
            self.empty_button = RevealButton(self.empty_box, self.theme, self.clock, "", lambda: None, accent=True,
                                             reveal=self.reveal)
        else:
            self.empty_button = ttk.Button(self.empty_box, style="Accent.TButton")

    def _fit_columns(self, width: int) -> None:
        """In a narrow window (or with large text), the columns that matter least make way for the status."""
        if width < 50:
            return  # (not shown yet)
        px, tree = self.theme.px, self.tree
        shown = [c[0] for c in COLUMNS]
        for spare in ("added", "eta", "size"):
            need = px(160) + px(150) + sum(tree.column(c, "width") for c in shown if c != "status")
            if need <= width:
                break
            shown.remove(spare)
        if list(map(str, tree.cget("displaycolumns"))) != shown:
            tree.configure(displaycolumns=shown)
            # The name and the status share what's left (ttk doesn't work it out again for other columns).
            left = width - sum(tree.column(c, "width") for c in shown if c != "status")
            status = max(px(150), round(left * 0.45))
            tree.column("status", width=status)
            tree.column("#0", width=max(px(160), left - status))

    @property
    def _width_prefix(self) -> str:
        """Each look remembers its own column widths (their type differs): the legacy look's under plain names.
        They're kept as they'd be at the usual size of text."""
        return "modern:" if self.theme.modern else ""

    def _remember_widths(self) -> None:
        tree, prefix, zoom = self.tree, self._width_prefix, self.theme.access.zoom
        kept = {k: v for k, v in (self.settings.column_widths or {}).items()
                if k.startswith("modern:") != bool(prefix)}
        self.settings.column_widths = {**kept, **{prefix + col: round(tree.column(col, "width") / zoom)
                                                  for col in ["#0"] + [c[0] for c in COLUMNS]}}

    def _configure_tags(self):
        c = self.theme.c
        self.row_glow = RowGlow(self.tree, self.theme, self.clock)
        self.tree.tag_configure("failed", foreground=c["danger"])
        self.tree.tag_configure("paused", foreground=c["muted"])
        self.tree.tag_configure("completed", foreground=c["text"])
        self.tree.tag_configure("normal", foreground=c["text"])
        if self.theme.modern:
            self.tree.tag_configure("hover", background=c["hover"])

    def _tags(self, iid: str, tag: str) -> tuple:
        glow = self.row_glow.tags.get(iid)
        if iid == self._hover_row and iid not in self.tree.selection():
            return (tag, "hover", glow) if glow else (tag, "hover")
        return (tag, glow) if glow else (tag,)

    def _mark_selected(self):
        """The modern look: a selected row's icon carries a small gradient bar at the row's left end."""
        selected = set(self.tree.selection())
        for iid in selected ^ self._marked:
            cached = self._row_cache.get(iid)
            if cached is not None and self.tree.exists(iid):
                state, step = cached[2]
                self.tree.item(iid, image=self._pie(state, step, iid in selected))
        self._marked = selected

    def _set_hover_row(self, iid: str | None, force: bool = False):
        if iid == self._hover_row and not force:
            return
        old, self._hover_row = self._hover_row, iid
        for row in {old, iid}:
            if row and self.tree.exists(row):
                cached = self._row_cache.get(row)
                self.tree.item(row, tags=self._tags(row, cached[3] if cached else "normal"))

    def _build_details(self, d):
        px, theme = self.theme.px, self.theme
        # Fixed height: the pane's content changes with the selection and must not resize the list.
        d.configure(height=px(DETAILS_HEIGHT if theme.modern else 236))
        d.grid_propagate(False)
        d.columnconfigure(1, weight=1)
        pad = px(18)
        modern = theme.modern
        text_pad = (pad - px(2), pad)  # (labels start 2 in: so they line up with the bars)
        if modern:
            # The category's icon in white on a gradient tile.
            self._d_tile = tile_image(self.root, px(44), px(12), theme.gradient)
            self.d_icon = self._tk(tk.Label(d, image=self._d_tile, compound="center", font=theme.fonts["icon"],
                                            fg="#ffffff", bd=0), "surface")
        else:
            self.d_icon = self._tk(tk.Label(d, font=theme.fonts["icon_big"]), "surface")
            self._tk(self.d_icon, "accent", "fg")
        self.d_icon.grid(row=0, column=0, rowspan=2, sticky="nw", padx=(pad, px(12)), pady=(px(14), 0))
        self.d_title = ttk.Label(d, text="", style="SurfaceTitle.TLabel")
        self.d_title.grid(row=0, column=1, sticky="w", pady=(px(14), 0))
        self.d_status = ttk.Label(d, text="", style="SurfaceMuted.TLabel")
        self.d_status.grid(row=1, column=1, sticky="w")
        btns = self._tk(tk.Frame(d), "surface")
        btns.grid(row=0, column=2, rowspan=2, sticky="ne", padx=pad, pady=(px(14), 0))
        if modern:
            # Drawn on canvases, so their edges can light up as the pointer comes near (see modern.Reveal).
            def button(text, command, accent=False):
                return RevealButton(btns, theme, self.clock, text, command, accent=accent, reveal=self.reveal)
        else:
            def button(text, command, accent=False):
                return ttk.Button(btns, text=text, command=command, style="Accent.TButton" if accent else "TButton")
        self.d_open = button(tr("Open"), self._details_open)
        self.d_open.pack(side="left")
        self.d_folder = button(tr("Show in folder"), self.open_folder_selected)
        self.d_folder.pack(side="left", padx=(px(8), 0))
        self.d_hashes = button(tr("Check hashes"), self.hashes_selected)
        self.d_hashes.pack(side="left", padx=(px(8), 0))
        self.d_action = button(tr("Pause"), self._details_action, accent=True)
        self.d_action.pack(side="left", padx=(px(8), 0))
        self.d_open.why = tr("The file can be opened once it has finished downloading.")
        self.d_hashes.why = tr("Hashes can be checked once the download has finished.")

        bar = self._tk(tk.Frame(d), "surface")
        bar.grid(row=2, column=0, columnspan=3, sticky="we", padx=pad, pady=(px(14), px(4)))
        bar.columnconfigure(0, weight=1)
        if modern:
            self.d_progress = GradientBar(bar, theme, self.clock)
        else:
            self.d_progress = ttk.Progressbar(bar, maximum=1000)
        self.d_progress.grid(row=0, column=0, sticky="we")
        self.d_pct = ttk.Label(bar, text="", style="SurfaceBold.TLabel", width=7, anchor="e")
        self.d_pct.grid(row=0, column=1, padx=(px(10), 0))
        self.d_stats = ttk.Label(d, text="", style="Surface.TLabel")
        self.d_stats.grid(row=3, column=0, columnspan=3, sticky="w", padx=text_pad, pady=(px(2), px(8)))
        seg_label = ttk.Label(d, text=tr("Connections"), style="SurfaceSmall.TLabel")
        seg_label.grid(row=4, column=0, columnspan=3, sticky="w", padx=text_pad)
        self.d_segments = GradientSegments(d, theme) if modern else SegmentBar(d, theme)
        self.d_segments.grid(row=5, column=0, columnspan=3, sticky="we", padx=pad, pady=(px(3), px(10)))
        info = self._tk(tk.Frame(d), "surface")
        info.grid(row=6, column=0, columnspan=3, sticky="we", padx=text_pad, pady=(0, px(14)))
        info.columnconfigure(1, weight=1)
        self.d_url_var = tk.StringVar()
        self.d_path_var = tk.StringVar()
        for r, (label, var) in enumerate(((tr("Address"), self.d_url_var), (tr("Saved to"), self.d_path_var))):
            ttk.Label(info, text=label, style="SurfaceMuted.TLabel").grid(row=r, column=0, sticky="w",
                                                                          padx=(0, px(12)))
            e = tk.Entry(info, textvariable=var, relief="flat", borderwidth=0, font=theme.fonts["base"],
                         state="readonly")
            for key, opt in (("surface", "readonlybackground"), ("text", "fg"), ("select", "selectbackground"),
                             ("text", "selectforeground")):
                self._tk(e, key, opt)
            e.grid(row=r, column=1, sticky="we", pady=px(1))
        self.d_empty = ttk.Label(d, text="", style="SurfaceMuted.TLabel", justify="center")
        self._details_art = quiet_logo(self.root, theme, px(40)) if modern else None
        self._d_buttons = btns
        self._d_status_full = ""
        Tooltip(self.d_status, lambda: self._d_status_full if self.d_status.cget("text") != self._d_status_full else "",
                theme)
        self._details_widgets = [self.d_icon, self.d_title, self.d_status, btns, bar, self.d_stats, seg_label,
                                 self.d_segments, info]

    # ================================================================== menus

    def _menu_file(self, m: PopupMenu):
        m.add_command(label=tr("Add download…"), accelerator="Ctrl+N", command=self.add_dialog)
        m.add_command(label=tr("Add several downloads…"), accelerator="Ctrl+B", command=self.batch_dialog)
        m.add_command(label=tr("Grab links from a page…"), accelerator="Ctrl+G", command=self.grab_dialog)
        m.add_separator()
        m.add_command(label=tr("Import links from a text file…"), command=self.import_links)
        m.add_command(label=tr("Open a Metalink file…"), command=self.open_metalink)
        m.add_command(label=tr("Export links…"), command=self.export_links)
        m.add_separator()
        m.add_command(label=tr("Open the download folder"), command=lambda: self._open_dir(self.settings.download_dir))
        if winapi.IS_WINDOWS:
            m.add_command(label=tr("Add a shortcut to the desktop"), command=self.add_desktop_shortcut)
        m.add_separator()
        m.add_command(label=tr("Quit"), accelerator="Ctrl+Q", command=self.on_close)

    def _menu_downloads(self, m: PopupMenu):
        tasks = self.selected_tasks()
        has = "normal" if tasks else "disabled"
        m.add_command(label=tr("Resume"), accelerator="Ctrl+R", command=self.resume_selected, state=has)
        m.add_command(label=tr("Pause"), accelerator="Ctrl+P", command=self.pause_selected, state=has)
        m.add_command(label=tr("Download again from the start"), command=self.redownload_selected, state=has)
        m.add_separator()
        m.add_command(label=tr("Resume all"), command=self.manager.resume_all)
        m.add_command(label=tr("Pause all"), command=self.pause_all)
        if self.settings.queues:
            m.add_cascade(label=tr("Start or stop a queue"), menu=self._queues_menu(m))
            if tasks:
                m.add_cascade(label=tr("Move to queue"), menu=self._move_to_queue_menu(m))
        else:
            m.add_command(label=tr("Stop the queue") if self.manager.queue_running else tr("Start the queue"),
                          command=self.toggle_queue)
        m.add_separator()
        m.add_command(label=tr("Remove from list"), accelerator="Del", command=self.remove_selected, state=has)
        m.add_command(label=tr("Remove and delete files"), accelerator="Shift+Del",
                      command=lambda: self.remove_selected(delete_files=True), state=has)
        m.add_command(label=tr("Clear completed from list"), command=self.clear_completed)
        m.add_separator()
        m.add_command(label=tr("Select all"), accelerator="Ctrl+A", command=self.select_all)
        m.add_command(label=tr("Check MD5 / SHA-256…"), accelerator="Ctrl+H", command=self.hashes_selected,
                      state="normal" if len(tasks) == 1 and tasks[0].status == Status.COMPLETED else "disabled")
        m.add_command(label=tr("Properties"), accelerator="Alt+Enter", command=self.properties_selected,
                      state="normal" if len(tasks) == 1 else "disabled")

    def _menu_view(self, m: PopupMenu):
        self._details_var = tk.BooleanVar(value=self.settings.show_details)
        m.add_checkbutton(label=tr("Details pane"), variable=self._details_var, command=self.toggle_details)
        theme = self.theme.make_menu(m)
        self._look_var = tk.StringVar(value=self.settings.look)
        theme.add_radiobutton(label=tr("Modern"), value="modern", variable=self._look_var,
                              command=lambda: self.set_look("modern"))
        theme.add_radiobutton(label=tr("Legacy (the original look)"), value="legacy", variable=self._look_var,
                              command=lambda: self.set_look("legacy"))
        theme.add_separator()
        self._theme_var = tk.StringVar(value=self.settings.theme)
        for name, label in (("dark", N_("Dark")), ("light", N_("Light"))):
            theme.add_radiobutton(label=tr(label), value=name, variable=self._theme_var,
                                  command=lambda n=name: self.set_theme(n))
        theme.add_separator()
        modern = "normal" if self.theme.modern and not access.still(self.settings) else "disabled"
        self._anim_var = tk.BooleanVar(value=self.settings.animations)
        theme.add_checkbutton(label=tr("Moving gradients and effects"), variable=self._anim_var, state=modern,
                              command=lambda: self.set_animations(self._anim_var.get()))
        self._splash_var = tk.BooleanVar(value=self.settings.startup_animation)
        theme.add_checkbutton(label=tr("Startup animation"), variable=self._splash_var, state=modern,
                              command=lambda: self.set_startup_animation(self._splash_var.get()))
        m.add_cascade(label=tr("Theme"), menu=theme)
        m.add_command(label=tr("Accessibility…"), command=lambda: self.settings_dialog("accessibility"))
        sort = self.theme.make_menu(m)
        self._sort_var = tk.StringVar(value=self.sort_key or "")
        for key, label in SORT_LABELS.items():
            sort.add_radiobutton(label=tr(label), value=key or "", variable=self._sort_var,
                                 command=lambda k=key: self.set_sort(k))
        m.add_cascade(label=tr("Sort by"), menu=sort)

    def _menu_tools(self, m: PopupMenu):
        m.add_cascade(label=tr("Speed limit"), menu=self._speed_menu(m))
        m.add_command(label=tr("Scheduler…"), command=lambda: self.settings_dialog("scheduler"))
        if BROWSER_EXTENSION:
            m.add_command(label=tr("Browsers…"), command=lambda: self.settings_dialog("browser"))
        m.add_command(label=tr("Check any file's MD5 / SHA-256…"), command=self.check_file_hashes)
        m.add_command(label=tr("Statistics…"), command=self.stats_dialog)
        m.add_command(label=tr("Queues…"), command=self.queues_dialog)
        m.add_separator()
        m.add_command(label=tr("Settings…"), accelerator="Ctrl+,", command=self.settings_dialog)

    def _menu_help(self, m: PopupMenu):
        m.add_command(label=tr("Keyboard shortcuts"), command=self.show_shortcuts)
        if BROWSER_EXTENSION:
            m.add_command(label=tr("Catch downloads from my browsers"), command=lambda: self.settings_dialog("browser"))
        m.add_command(label=tr("Check for updates…"), command=lambda: self.settings_dialog("updates"))
        if install.is_installed_copy():
            m.add_command(label=tr("Installed copy…"), command=lambda: InstallDialog(self))
        elif not getattr(sys, "frozen", False) or install.installed_version() is None:
            m.add_command(label=tr("Get the installer…"), command=lambda: webbrowser.open(updates.page_url()))
        m.add_separator()
        m.add_command(label=tr("About {app}", app=APP_NAME), command=lambda: show_about(self))

    def _speed_menu(self, master) -> PopupMenu:
        menu = self.theme.make_menu(master)
        self._limit_var = tk.StringVar(value=speed_label(self.settings.global_speed_limit))
        current = self.settings.global_speed_limit
        presets = list(SPEED_PRESETS)
        if speed_label(current) not in presets:
            presets.insert(1, speed_label(current))
        for label in presets:
            menu.add_radiobutton(label=label, value=label, variable=self._limit_var,
                                 command=lambda l=label: self.set_global_limit(parse_speed(l)))
        menu.add_separator()
        menu.add_command(label=tr("Custom…"), command=self.custom_speed_limit)
        return menu

    def _speed_popup(self, event):
        self._speed_menu(self.root).popup(event.x_root, event.y_root - self.theme.px(10))

    def _queues_menu(self, master) -> PopupMenu:
        menu = self.theme.make_menu(master)
        for qid, name in self._queue_list():
            running = self.manager.queue_is_running(qid)
            menu.add_command(label=tr("Stop “{name}”", name=name) if running else tr("Start “{name}”", name=name),
                             command=lambda q=qid: self.toggle_queue(q))
        menu.add_separator()
        menu.add_command(label=tr("Queues…"), command=self.queues_dialog)
        return menu

    def _move_to_queue_menu(self, master) -> PopupMenu:
        menu = self.theme.make_menu(master)
        for qid, name in self._queue_list():
            menu.add_command(label=name, command=lambda q=qid: self.move_selected_to_queue(q))
        return menu

    def open_metalink(self, path: str = ""):
        """Add each file a Metalink file lists, with its mirrors and its checksum, to the queue."""
        path = path or filedialog.askopenfilename(parent=self.root, title="Open a Metalink file",
                                                  filetypes=[("Metalink", "*.meta4 *.metalink"), ("All files", "*.*")])
        if not path:
            return
        try:
            files = metalink.read(path)
        except (OSError, metalink.MetalinkError) as e:
            show_message(self.root, self.theme, "Metalink", f"Couldn't read {os.path.basename(path)}: "
                         f"{getattr(e, 'strerror', None) or e}", "warning")
            return
        last = None
        for f in files:
            task = self.manager.create_task(f.urls[0], filename=f.name, mirrors=f.urls[1:],
                                            checksum_type=f.checksum_type, checksum_value=f.checksum)
            last = self.manager.add(task, "queue")
            task.log(f"From the Metalink file {os.path.basename(path)}, with {len(f.urls) - 1} "
                     f"mirror{'s' if len(f.urls) != 2 else ''}" + (f" and its {f.checksum_type.upper()}"
                                                                     if f.checksum else ""))
        self.manager.start_queue()
        self.after_add(last, "start", count=len(files))

    def preview_selected(self):
        tasks = self.selected_tasks()
        if len(tasks) != 1 or not tasks[0].can_preview():
            return
        t = tasks[0]
        try:
            link = t.make_preview()
        except OSError as e:
            self.toasts.show("Can't preview it here", f"{e.strerror or e}. Previewing needs the download on an NTFS "
                             "drive (most are).", "warning", duration=9000)
            return
        t.log("Opened a preview")
        winapi.open_path(link)
        if not t.sequential:
            self.toasts.show("Previewing", "Only the start may play smoothly: tick “Download in order” on its "
                             "right-click menu to have the rest arrive in order too.", "info", duration=9000)

    def move_selected_to_queue(self, qid: str):
        self.manager.move_to_queue(self.selected_tasks(), qid)
        self.refresh()

    def _context_menu(self, event):
        iid = self.tree.identify_row(event.y)
        if iid and iid not in self.tree.selection():
            self.tree.selection_set(iid)
        tasks = self.selected_tasks()
        m = self.theme.make_menu(self.root)
        if not tasks:
            m.add_command(label=tr("Add download…"), command=self.add_dialog)
            m.add_command(label=tr("Add several downloads…"), command=self.batch_dialog)
        else:
            one = len(tasks) == 1
            t = tasks[0]
            can_open = one and t.status == Status.COMPLETED
            st = lambda ok: "normal" if ok else "disabled"  # noqa: E731
            m.add_command(label=tr("Open"), accelerator="Enter", command=self.open_selected, state=st(can_open))
            if any(x.category in PREVIEWABLE and x.status != Status.COMPLETED for x in tasks):
                m.add_command(label=tr("Preview"), command=self.preview_selected, state=st(one and t.can_preview()))
                self._in_order_var = tk.BooleanVar(value=all(x.sequential for x in tasks))
                m.add_checkbutton(label=tr("Download in order (for previewing)"), variable=self._in_order_var,
                                  command=lambda: self.manager.set_sequential(self.selected_tasks(),
                                                                              self._in_order_var.get()))
            m.add_command(label=tr("Show in folder"), command=self.open_folder_selected, state=st(one))
            m.add_command(label=tr("Check MD5 / SHA-256…"), accelerator="Ctrl+H", command=self.hashes_selected,
                          state=st(can_open))
            m.add_separator()
            m.add_command(label=tr("Resume"), accelerator="Ctrl+R", command=self.resume_selected,
                          state=st(any(self._can_resume(x) for x in tasks)))
            m.add_command(label=tr("Pause"), accelerator="Ctrl+P", command=self.pause_selected,
                          state=st(any(self._can_pause(x) for x in tasks)))
            m.add_command(label=tr("Download again from the start"), command=self.redownload_selected)
            m.add_separator()
            m.add_command(label=tr("Copy address"), accelerator="Ctrl+C", command=self.copy_url)
            m.add_command(label=tr("Open its page in the browser"), command=lambda: self.open_in_browser(t),
                          state=st(one and bool(self.browser_address(t))))
            m.add_command(label=tr("Refresh address…"), command=lambda: PropertiesDialog(self, t), state=st(one))
            m.add_separator()
            move = self.theme.make_menu(m)
            move.add_command(label=tr("To the top"), command=lambda: self.move_selected("top"))
            move.add_command(label=tr("Up"), accelerator="Ctrl+Up", command=lambda: self.move_selected("up"))
            move.add_command(label=tr("Down"), accelerator="Ctrl+Down", command=lambda: self.move_selected("down"))
            move.add_command(label=tr("To the bottom"), command=lambda: self.move_selected("bottom"))
            m.add_cascade(label=tr("Move in queue"), menu=move)
            if self.settings.queues:
                m.add_cascade(label=tr("Move to queue"), menu=self._move_to_queue_menu(m))
            m.add_separator()
            m.add_command(label=tr("Remove from list"), accelerator="Del", command=self.remove_selected)
            m.add_command(label=tr("Remove and delete files"), accelerator="Shift+Del",
                          command=lambda: self.remove_selected(delete_files=True))
            m.add_separator()
            m.add_command(label=tr("Properties"), accelerator="Alt+Enter", command=self.properties_selected,
                          state=st(one))
        m.popup(event.x_root, event.y_root)

    # ================================================================== keyboard

    def _bind_keys(self):
        r = self.root

        def guard(fn):
            def handler(event):
                if isinstance(event.widget, (tk.Entry, ttk.Entry, tk.Text, ttk.Combobox, ttk.Spinbox)):
                    return None
                fn()
                return "break"
            return handler

        show = self._on_toolbar
        r.bind("<Control-n>", lambda e: show("add", self.add_dialog))
        r.bind("<Control-b>", lambda e: show("batch", self.batch_dialog))
        r.bind("<Control-g>", lambda e: self.grab_dialog())
        r.bind("<Control-q>", lambda e: self.on_close())
        r.bind("<Control-comma>", lambda e: show("settings", self.settings_dialog))
        r.bind("<Control-f>", lambda e: self._find())
        r.bind("<Escape>", lambda e: self.toasts.close_all())
        r.bind("<Control-r>", guard(lambda: show("resume", self.resume_selected)))
        r.bind("<Control-p>", guard(lambda: show("pause", self.pause_selected)))
        r.bind("<Delete>", guard(lambda: show("remove", self.remove_selected)))
        r.bind("<Shift-Delete>", guard(lambda: show("remove", lambda: self.remove_selected(delete_files=True))))
        r.bind("<Control-a>", guard(self.select_all))
        r.bind("<Control-c>", guard(self.copy_url))
        r.bind("<Control-h>", guard(self.hashes_selected))
        r.bind("<Control-v>", guard(self.add_from_clipboard))
        r.bind("<Control-Up>", guard(lambda: self.move_selected("up")))
        r.bind("<Control-Down>", guard(lambda: self.move_selected("down")))

    def _on_toolbar(self, key: str, action) -> None:
        """A shortcut that's also a toolbar button. In the modern look the button presses in as if clicked
        (so you see what the shortcut did), and the action runs once that shows; if the button can't do
        anything just now, it shakes its head and says why instead."""
        header = self.header
        if header is None or not header.winfo_exists():
            action()  # the legacy look: as it always was
            return
        self._update_toolbar()  # (so it goes by the selection as it is this moment)
        if header.flash(key):
            self.root.after(ACT_AFTER_MS, action)

    def _find(self):
        if self.header is not None and self.header.winfo_exists() and self.header._search is not None:
            self.header.search_light.press(self.clock)  # the search box flashes as it takes the focus
        self.search_entry.focus_set()

    # Why a toolbar or details-pane button can't be used just now (said when it's clicked anyway).

    def _why_resume(self) -> str:
        sel = self.selected_tasks()
        if not sel:
            return tr("Select a paused, queued or failed download to resume it.")
        return (tr("The selected download is already running or finished.") if len(sel) == 1 else
                tr("The selected downloads are already running or finished."))

    def _why_pause(self) -> str:
        sel = self.selected_tasks()
        if not sel:
            return tr("Select a running or queued download to pause it.")
        return (tr("The selected download isn't running or queued.") if len(sel) == 1 else
                tr("None of the selected downloads is running or queued."))

    def _why_pause_all(self) -> str:
        return tr("Nothing is downloading or waiting in the queue.")

    # ================================================================== state → widgets

    def selected_tasks(self) -> list[DownloadTask]:
        out = []
        for iid in self.tree.selection():
            t = self.manager.get(iid)
            if t is not None:
                out.append(t)
        return out

    @staticmethod
    def _can_resume(t: DownloadTask) -> bool:
        return (not t.is_running and t.status in (Status.PAUSED, Status.FAILED, Status.QUEUED)) or t.stopping

    @staticmethod
    def _can_pause(t: DownloadTask) -> bool:
        return (t.is_running and not t.stopping) or t.status == Status.QUEUED

    def _matches(self, t: DownloadTask, key: str) -> bool:
        if key == "all":
            return True
        if key == "active":
            return t.is_running or t.status in ACTIVE_STATUSES
        if key == "queued":
            return t.status == Status.QUEUED and not t.is_running
        if key == "paused":
            return t.status == Status.PAUSED and not t.is_running
        if key == "completed":
            return t.status == Status.COMPLETED
        if key == "failed":
            return t.status == Status.FAILED and not t.is_running
        if key.startswith("cat:"):
            return t.category == key[4:]
        if key.startswith("queue:"):
            return self.manager.queue_of(t) == key[6:]
        return True

    def visible_tasks(self) -> list[DownloadTask]:
        with self.manager.lock:
            tasks = list(self.manager.tasks)
        q = self.search_var.get().strip().lower()
        out = [t for t in tasks if self._matches(t, self.filter_key)
               and (not q or q in t.filename.lower() or q in t.url.lower())]
        key = self.sort_key
        if key:
            keyfn = {
                "name": lambda t: t.filename.lower(),
                "size": lambda t: t.size if t.size is not None else -1,
                "progress": lambda t: t.progress if t.progress is not None else -1,
                "speed": lambda t: t.speed if t.is_running else -1,
                "eta": lambda t: t.eta if t.eta is not None else math.inf,
                "status": lambda t: (_STATUS_ORDER.get(t.status, 9), t.filename.lower()),
                "added": lambda t: t.created,
            }[key]
            out.sort(key=keyfn, reverse=self.sort_reverse)
        return out

    def status_text(self, t: DownloadTask) -> str:
        if t.stopping:
            return tr("Pausing…")
        s = t.status
        if s == Status.CONNECTING:
            at = t.retry_at
            if at:
                if t.problem == "route":
                    return tr("Waiting · {error}", error=t.error)
                seconds = max(0, int(at - time.time() + 0.5))
                return tr("Retrying in {seconds}s · {error}", seconds=seconds, error=t.error)
            return tr("Connecting…")
        if s == Status.DOWNLOADING:
            if t.joining:
                return tr("Joining the pieces…")
            return ntr("Downloading · {n} connection", "Downloading · {n} connections", t.active_connections)
        if s == Status.VERIFYING:
            return tr("Verifying checksum…")
        if s == Status.QUEUED:
            if t.force_start:
                return tr("Starting…")
            if not self.manager.queue_running:
                return tr("Queued · queue stopped")
            return tr("Queued")
        if s == Status.PAUSED:
            if t.downloaded and t.resumable is False:
                return tr("Paused · will restart (no resume)")
            return tr("Paused")
        if s == Status.COMPLETED:
            return tr("Completed · checksum OK") if t.checksum_ok else tr("Completed")
        if s == Status.FAILED:
            return tr("Failed · {error}", error=t.error) if t.error else tr("Failed")
        return s.value

    def advice(self, t: DownloadTask) -> str:
        """What can be done about a download that failed, or why its next try may do better."""
        waiting, failed = t.retry_at is not None, t.status == Status.FAILED
        if not waiting and not failed:
            return ""
        if t.problem in ("busy", "reset"):
            if waiting and t.automatic:
                n = t.allowed_connections()
                return ntr("The next try uses {n} connection.", "The next try uses at most {n} connections.", n)
            if not t.automatic and t.connection_limit() > 1:
                return tr("It may allow fewer connections: try Automatic, or 1, in Properties.")
            return tr("If it keeps happening, the site may want its downloads made in a browser.")
        if t.problem == "cut":
            return tr("If it keeps happening, the site may want its downloads made in a browser.")
        if t.problem == "route":
            return tr("Nothing goes out any other way meanwhile (Settings > Privacy).")
        if t.problem == "hostkey":
            return tr("Check that it's the right server, and it goes on. Nothing has been sent to sign in.")
        if t.problem == "certificate":
            return tr("If you trust the site anyway, its check can be turned off for this download in Properties.")
        if t.problem == "server":
            return tr("That's usually only for a while.")
        if t.problem == "network":
            return tr("Check your internet connection. If other sites work, this one may be down.")
        if t.problem == "page":
            return tr("It may want you to sign in, or to start the download in your browser.")
        return ""

    @staticmethod
    def browser_address(t: DownloadTask) -> str:
        """Where to send a browser for this download: the page it came from, if known."""
        return next((a for a in (t.referer, t.url) if a.lower().startswith(("http://", "https://"))), "")

    def open_in_browser(self, t: DownloadTask):
        address = self.browser_address(t)
        if address:
            webbrowser.open(address)

    @staticmethod
    def _wants_trust(t: DownloadTask) -> bool:
        return t.status == Status.FAILED and t.problem == "hostkey"

    def check_identity(self, t: DownloadTask):
        """An SFTP server showed an identity that isn't agreed to: show it, to agree to."""
        self.bring_to_front()
        HostKeyDialog(self, t)

    def _suits_browser(self, t: DownloadTask) -> bool:
        """It failed in a way a browser might not."""
        return (t.status == Status.FAILED and t.problem in ("page", "busy", "reset", "cut", "denied")
                and bool(self.browser_address(t)))

    def _details_open(self):
        sel = self.selected_tasks()
        if len(sel) == 1 and self._wants_trust(sel[0]):
            self.check_identity(sel[0])
        elif len(sel) == 1 and self._suits_browser(sel[0]):
            self.open_in_browser(sel[0])
        else:
            self.open_selected()

    def _progress_text(self, t: DownloadTask) -> str:
        p = t.progress
        if p is None:
            return ""
        return "100%" if p >= 1 else f"{min(99, round(p * 100))}%"  # (never 100% before it's done)

    def _dot_key(self, t: DownloadTask) -> str:
        if t.is_running or t.status in ACTIVE_STATUSES:
            return "active"
        return {Status.QUEUED: "queued", Status.PAUSED: "paused", Status.COMPLETED: "completed",
                Status.FAILED: "failed"}.get(t.status, "paused")

    def _row(self, t: DownloadTask) -> tuple:
        if t.size is not None:
            size = human_size(t.size)
        elif t.downloaded:
            size = f"{human_size(t.downloaded)}+"
        else:
            size = ""
        running = t.is_running and t.status == Status.DOWNLOADING
        name = self._fitted(t.filename, self._fit_name)
        status = STATUS_GAP + self._fitted(self.status_text(t), self._fit_status)
        values = (
            size,
            self._progress_text(t),
            human_speed(t.speed) if running else "",
            human_duration(t.eta) if running else "",
            status,
            self._when(t.created),
        )
        state = self._dot_key(t)
        fraction = 1.0 if state in ("failed", "completed") else (t.progress or 0)
        step = PIE_STEPS if fraction >= 1 else min(PIE_STEPS - 1, int(fraction * PIE_STEPS))
        tag = {"failed": "failed", "paused": "paused", "completed": "completed"}.get(state, "normal")
        return name, values, (state, step), tag

    def _when(self, ts: float) -> str:
        day, hour = day_and_time(ts, self._now, self._twelve)
        if day == "today":
            return tr("Today {time}", time=hour)
        return tr("Yesterday {time}", time=hour) if day == "yesterday" else day

    def _fitted(self, text: str, width: int, font: str = "base") -> str:
        """text, ending in an ellipsis if it's wider than its column (the list would cut it off mid-letter)."""
        key = (text, width, font)
        fitted = self._fits.get(key)
        if fitted is None:
            if len(self._fits) > 4000:
                self._fits.clear()
            fitted, measure = text, self.theme.fonts[font].measure
            if measure(text) > width:
                low, high = 0, len(text)
                while low < high:  # the most letters that fit
                    middle = (low + high + 1) // 2
                    low, high = (middle, high) if measure(text[:middle].rstrip() + "…") <= width else (low, middle - 1)
                fitted = text[:low].rstrip() + "…"
            self._fits[key] = fitted
        return fitted

    def refresh(self):
        tasks = self.visible_tasks()
        ids = [t.id for t in tasks]
        tree = self.tree
        px = self.theme.px
        self._fit_name = tree.column("#0", "width") - px(44)  # its icon, and the padding either side
        self._fit_status = tree.column("status", "width") - px(10) - self.theme.fonts["base"].measure(STATUS_GAP)
        self._now, self._twelve = time.time(), clock.twelve_hour(self.settings.clock)
        if ids != self._shown_ids:
            wanted = set(ids)
            for iid in tree.get_children():
                if iid not in wanted:
                    tree.delete(iid)
                    self._row_cache.pop(iid, None)
            existing = set(tree.get_children())
            for index, t in enumerate(tasks):
                if t.id not in existing:
                    row = self._row(t)
                    name, values, (state, step), tag = row
                    tree.insert("", index, iid=t.id, text=name, values=values,
                                image=self._pie(state, step, t.id in self._marked), tags=self._tags(t.id, tag))
                    self._row_cache[t.id] = row
                else:
                    tree.move(t.id, "", index)
            self._shown_ids = ids
        for t in tasks:
            row = self._row(t)
            if self._row_cache.get(t.id) != row:
                name, values, (state, step), tag = row
                tree.item(t.id, text=name, values=values, image=self._pie(state, step, t.id in self._marked),
                          tags=self._tags(t.id, tag))
                self._row_cache[t.id] = row
        self._update_empty(tasks)
        self._update_sidebar()
        self._update_toolbar()
        self._update_statusbar()
        self.update_details()

    def _update_empty(self, tasks):
        """An empty list: never just blank, and with the way on when there is one."""
        if tasks:
            self.empty_box.place_forget()
            return
        action = None
        if self.search_var.get().strip():
            title = tr("No downloads match your search")
            text = tr("Check the spelling, or look through all of your downloads.")
            action = (tr("Clear the search"), lambda: self.search_var.set(""))
        elif self.filter_key != "all":
            title = tr("Nothing here right now")
            text = tr("Downloads that belong here show up by themselves.")
            if self.manager.counts()["all"]:
                action = (tr("Show all downloads"), lambda: self.set_filter("all"))
        else:
            title = tr("No downloads yet")
            text = tr("Add a link to start. Or copy one in your browser, and Downstream offers to fetch it.")
            action = (tr("Add a download"), self.add_dialog)
        if self.empty_title.cget("text") != title:
            self.empty_title.configure(text=title)
            self.empty_text.configure(text=text)
            appear(self.clock, (self, "empty"), [self.empty_title, self.empty_text], self.theme.c["surface"], ms=fx.SLOW)
            if action is None:
                self.empty_button.pack_forget()
            else:
                self.empty_button.configure(text=action[0], command=action[1])
                self.empty_button.pack(pady=(self.theme.px(16), 0))
        if not self.empty_box.winfo_ismapped():
            self.empty_box.place(relx=0.5, rely=0.52, anchor="center")

    def _update_sidebar(self):
        with self.manager.lock:
            tasks = list(self.manager.tasks)
        for key, item in self.side_items.items():
            item.set_count(sum(1 for t in tasks if self._matches(t, key)))

    def _update_toolbar(self):
        sel = self.selected_tasks()
        self.buttons["resume"].set_enabled(any(self._can_resume(t) for t in sel))
        self.buttons["pause"].set_enabled(any(self._can_pause(t) for t in sel))
        self.buttons["remove"].set_enabled(bool(sel))
        running = self.manager.queue_running
        self.buttons["queue"].set_glyph("stop" if running else "play", tr("Stop queue") if running else tr("Start queue"))
        self.buttons["pause_all"].set_enabled(any(self._can_pause(t) for t in self.manager.tasks))

    def _update_statusbar(self):
        c = self.manager.counts()
        parts = []
        if c["active"]:
            parts.append(tr("{n} downloading", n=c["active"]))
        if c["queued"]:
            parts.append(tr("{n} queued", n=c["queued"]))
        if c["paused"]:
            parts.append(tr("{n} paused", n=c["paused"]))
        if c["failed"]:
            parts.append(tr("{n} failed", n=c["failed"]))
        if c["completed"]:
            parts.append(tr("{n} completed", n=c["completed"]))
        elif not parts:
            parts.append(tr("No downloads"))
        self._set_text(self.status_left, "   ·   ".join(parts))
        speed = self.manager.total_speed()
        self._set_text(self.status_speed, f"↓  {human_speed(speed)}" if speed > 0 else "")
        if self.header is not None:
            self.header.active = c["active"] > 0  # its light flows faster while downloads run
        for card in self.cards:
            card.light(c["active"] > 0)  # and the cards' edges light up
        rule = self.manager.speed_rule
        limit = rule["limit"] if rule else self.settings.global_speed_limit
        text = (tr("Limit: {limit} (by time of day)", limit=speed_label(limit)) if rule else
                tr("Limit: {limit}", limit=speed_label(limit)))
        if self.settings.cap_enabled:
            used, cap, period, _ = self.manager.cap_status()
            text += "   ·   " + (tr("{used} of {cap} today", used=human_size(used), cap=human_size(cap))
                                 if period == "day" else
                                 tr("{used} of {cap} this month", used=human_size(used), cap=human_size(cap)))
        self._set_text(self.status_limit, text)
        if self.settings.queues:
            queues = self._queue_list()
            running = sum(1 for qid, _ in queues if self.manager.queue_is_running(qid))
            q = tr("Queues: {running} of {count} running", running=running, count=len(queues))
            scheduled = self.settings.sched_enabled or any(x["sched_enabled"] for x in self.settings.queues)
        else:
            q = tr("Queue running") if self.manager.queue_running else tr("Queue stopped")
            scheduled = self.settings.sched_enabled
        if scheduled:
            q = tr("{queue} · scheduled", queue=q)
        self._set_text(self.status_queue, q)
        if self.status_server is not None:
            self._set_text(self.status_server, self.server_status_text(short=True))

    @staticmethod
    def _set_text(widget, text):
        if widget.cget("text") != text:
            widget.configure(text=text)

    def confirm(self, text: str) -> None:
        """A passing word in the status bar, such as "Copied", for an action that shows nothing else. It fades
        in beside the counts and away again a moment later; notifications stay for news."""
        note = self.status_note
        if note is None or not note.winfo_exists():
            return
        c = self.theme.c
        bg, colour = c["bg"], c["success"]
        timer = getattr(self, "_note_after", None)
        if timer is not None:
            self.root.after_cancel(timer)
        note.configure(text=f"✓  {text}")
        if not note.winfo_ismapped():
            note.configure(fg=bg)
            note.pack(side="left", after=self.status_left, padx=(self.theme.px(14), 0))
        start = str(note.cget("fg"))
        if not (start.startswith("#") and len(start) == 7):
            start = bg

        def fade(a, b, ms, done=None):
            self.clock.tween((self, "note"), ms, lambda t: note.configure(fg=fx.mix(a, b, t)), done, ease=fx.ease_out)

        def away():
            self._note_after = None
            if note.winfo_exists():
                fade(colour, bg, fx.SLOW, lambda: note.winfo_exists() and note.pack_forget())

        fade(start, colour, fx.NORMAL)
        self._note_after = self.root.after(fx.HOLD, away)

    def server_status_text(self, short: bool = False) -> str:
        if not self.server.running:
            return tr("Browser: off") if short else tr("Not listening: {error}", error=self.server.error)
        if BROWSER_EXTENSION and not self.settings.browser_integration:
            return tr("Browser: off") if short else tr("Browser integration is turned off")
        if short:
            return tr("Browser: ready (:{port})", port=self.server.port)
        return tr("Listening on 127.0.0.1:{port}", port=self.server.port)

    def update_details(self, force: bool = False):
        sel = self.selected_tasks()
        if len(sel) != 1:
            for w in self._details_widgets:
                w.grid_remove()
            if sel:
                size = sum(t.size or 0 for t in sel)
                text = tr("{n} downloads selected · {size}", n=len(sel), size=human_size(size))
            else:
                n = self.manager.counts()["all"]
                text = ntr("{n} download in your list. Select one to see its details.",
                           "{n} downloads in your list. Select one to see its details.", n) if n else \
                    tr("The download you select shows its details here.")
            if self._details_art is not None:  # the modern look: the logo, faded, over the words
                self.d_empty.configure(image=self._details_art if text else "", compound="top")
                text = "\n" + text if text else ""
            self.d_empty.configure(text=text)
            self.d_empty.grid(row=0, column=0, columnspan=3, rowspan=7, pady=self.theme.px(40))
            self._details_task_id = None
            self.d_segments.update_task(None)
            if isinstance(self.d_progress, GradientBar):
                self.d_progress.set(0, "idle", animate=False)  # stops its sweep while it's hidden
            return
        t = sel[0]
        switched = self._details_task_id != t.id or force
        if switched:
            self.d_empty.grid_remove()
            for w in self._details_widgets:
                w.grid()
            self._details_task_id = t.id
        self.d_icon.configure(text=self.theme.glyph(CATEGORY_GLYPHS.get(t.category, "page")))
        self._d_status_full = status = self.status_text(t)
        px = self.theme.px
        title, room = t.filename, self._d_buttons.master.winfo_width() - self.d_status.winfo_x() - px(42)
        if room > px(100):  # (once it's all laid out)
            buttons = (self.d_open, self.d_folder, self.d_hashes, self.d_action)
            widths = [b.winfo_reqwidth() + px(8) for b in buttons]
            spare = room - sum(widths) < px(190)  # the button needed least makes way (it's in the menus too)
            if spare and self.d_hashes.winfo_manager():
                self.d_hashes.pack_forget()
            elif not spare and not self.d_hashes.winfo_manager():
                self.d_hashes.pack(side="left", padx=(px(8), 0), before=self.d_action)
            room = max(px(60), room - sum(widths) + (widths[2] if spare else 0))
            title, status = self._fitted(title, room, "heading"), self._fitted(status, room)
        self._set_text(self.d_title, title)
        self._set_text(self.d_status, status)
        color = self.theme.c["danger"] if t.status == Status.FAILED else self.theme.c["muted"]
        if str(self.d_status.cget("foreground")) != color and not self.clock.running((self, "details")):
            self.d_status.configure(foreground=color)
        p = t.progress
        if isinstance(self.d_progress, GradientBar):
            if t.status in (Status.COMPLETED, Status.FAILED, Status.PAUSED):
                state = t.status.value
            else:
                state = "active" if t.is_running and t.status == Status.DOWNLOADING else "idle"
            self.d_progress.set(p or 0, state, animate=not switched)  # glide, but jump to a newly picked one
        else:
            self._ease_progress(int((p or 0) * 1000), jump=switched)
            self.d_progress.configure(
                mode="determinate",
                style={Status.COMPLETED: "Success.Horizontal.TProgressbar",
                       Status.FAILED: "Danger.Horizontal.TProgressbar",
                       Status.PAUSED: "Muted.Horizontal.TProgressbar"}.get(t.status, "Horizontal.TProgressbar"))
        self._set_text(self.d_pct, "" if p is None else ("100%" if p >= 1 else f"{p * 100:.1f}%"))
        stats = []
        if t.stream and t.status != Status.COMPLETED:
            stats.append(tr("{size} so far", size=human_size(t.downloaded)))
            stats.append(tr("{n} of {total} pieces", n=t.stream["done"], total=t.stream["total"]))
            if t.stream.get("quality"):
                stats.append(t.stream["quality"])
        elif t.size is not None:
            stats.append(tr("{done} of {size}", done=human_size(t.downloaded), size=human_size(t.size)))
        else:
            stats.append(tr("{done} of unknown size", done=human_size(t.downloaded)))
        if t.is_running and t.status == Status.DOWNLOADING:
            stats.append(tr("Speed {speed}", speed=human_speed(t.speed) or "—"))
            if t.eta is not None:
                stats.append(tr("{time} left", time=human_duration(t.eta)))
            n, limit = t.active_connections, t.connection_limit()
            if t.stream:
                stats.append(ntr("{n} connection", "{n} connections", n))
            else:
                stats.append(tr("{n} of {limit} connections (automatic)", n=n, limit=limit) if t.automatic else
                             tr("{n} of {limit} connections", n=n, limit=limit))
        elif t.status == Status.COMPLETED and t.active_seconds > 1:
            stats.append(tr("took {time}", time=human_duration(t.active_seconds)))
            stats.append(tr("average {speed}", speed=human_speed(t.downloaded / t.active_seconds)))
        if t.resumable is not None:
            stats.append(tr("resumable") if t.resumable else tr("no resume"))
        if t.speed_limit:
            stats.append(tr("limited to {speed}", speed=speed_label(t.speed_limit)))
        if t.status in ACTIVE_STATUSES and t.via:
            stats.append(tr("through {way}", way=t.via))
        if t.status in ACTIVE_STATUSES and not t.encrypted:
            stats.append(tr("not encrypted"))
        if t.error and status != self._d_status_full:  # cut short above: there's room for it here
            stats = [stats[0], t.error]
        advice = self.advice(t)
        if advice:
            stats.append(advice)
        self._set_text(self.d_stats, "   ·   ".join(stats))
        self.d_segments.update_task(t)
        if self.d_url_var.get() != t.url:
            self.d_url_var.set(t.url)
        path = t.path if (t.status == Status.COMPLETED or t.file_complete) else t.part_path
        if self.d_path_var.get() != path:
            self.d_path_var.set(path)
        in_browser, trust = self._suits_browser(t), self._wants_trust(t)
        self._set_text(self.d_open, tr("Check identity…") if trust else tr("Open in browser") if in_browser else tr("Open"))
        self.d_open.state(["!disabled"] if t.status == Status.COMPLETED or in_browser or trust else ["disabled"])
        self.d_hashes.state(["!disabled"] if t.status == Status.COMPLETED else ["disabled"])
        if self._can_pause(t):
            label = tr("Pause")
        elif t.status == Status.COMPLETED:
            label = tr("Download again")
        elif t.status == Status.FAILED:
            label = tr("Retry")
        else:
            label = tr("Resume")
        self._set_text(self.d_action, label)
        if switched and not force:
            appear(self.clock, (self, "details"), [self.d_title, self.d_status, self.d_stats, self.d_pct],
                   self.theme.c["surface"])

    def _ease_progress(self, value: int, jump: bool):
        """The legacy look's bar glides to each new value, as the modern one does (not to a newly picked download's)."""
        bar = self.d_progress
        if value == self._progress_to and not jump:
            return
        start, self._progress_to = float(bar.cget("value")), value
        if jump or not bar.winfo_viewable():
            self.clock.stop((self, "progress"))
            bar.configure(value=value)
            return
        self.clock.tween((self, "progress"), 380, lambda t: bar.configure(value=start + (value - start) * t), ease=fx.ease_out)

    def _details_action(self):
        sel = self.selected_tasks()
        if len(sel) != 1:
            return
        t = sel[0]
        if self._can_pause(t):
            self.pause([t])
        elif t.status == Status.COMPLETED:
            self.redownload_selected()
        else:
            self.manager.resume(t)
        self.refresh()

    # ================================================================== actions

    def add_dialog(self, url: str = "", **kw):
        AddDialog(self, url=url, **kw)

    def batch_dialog(self, items=None, text: str = ""):
        BatchDialog(self, items=items, text=text)

    def grab_dialog(self, url: str = ""):
        GrabDialog(self, url=url)

    def stats_dialog(self):
        from .stats import StatsDialog

        return StatsDialog(self)

    def queues_dialog(self):
        return QueuesDialog(self)

    def queues_changed(self, rebuild: bool = True):
        """After queues were added, renamed or removed: save, and rebuild the sidebar's list of them."""
        self._save_settings()
        self.manager.mark_dirty()
        if rebuild:
            self._rebuild()
        else:
            self.refresh()

    def settings_dialog(self, tab: str = "general"):
        SettingsDialog(self, tab)

    def add_from_clipboard(self):
        text = (self.read_clipboard() or "").strip()
        lines = [line.strip() for line in text.splitlines() if downloadable(line.strip())]
        if len(lines) > 1:
            self.batch_dialog(text="\n".join(lines))
        else:
            self.add_dialog(url=lines[0] if lines else "")

    def after_add(self, task: DownloadTask | None, mode: str, count: int = 1):
        if task is None:
            return
        if not self._matches(task, self.filter_key):
            self.set_filter("all")
        self.refresh()
        if self.tree.exists(task.id):
            self.tree.selection_set(task.id)
            self.tree.see(task.id)
        if mode == "queue" and not self.manager.queue_running:
            self.toasts.show("Added to the queue",
                             "The queue is stopped, so nothing starts yet. Start it from the toolbar or let the "
                             "scheduler start it.", "info")

    def resume_selected(self):
        for t in self.selected_tasks():
            if self._can_resume(t):
                self.manager.resume(t)
        self.refresh()

    def pause_selected(self):
        self.pause(self.selected_tasks())

    def pause_all(self):
        self.pause(list(self.manager.tasks))

    def pause(self, tasks: list[DownloadTask]):
        """Pause downloads, asking first about those that would have to start over."""
        tasks = [t for t in tasks if self._can_pause(t)]
        losing = self.losing(tasks)
        if losing:
            others = [t for t in tasks if t not in losing]
            choice = self.ask_about_losing(
                "Pause and lose progress?", self.losing_text(losing),
                ("Pause the others", "Pause all anyway", "Cancel") if others else ("Keep downloading", "Pause anyway"))
            if choice == 0 and others:
                tasks = others
            elif choice != 1:
                return
        for t in tasks:
            if self._can_pause(t):  # (it may have finished meanwhile)
                self.manager.pause(t)
        self.refresh()

    # ---- downloads whose site can't resume

    WORTH_ASKING = 1024 ** 2  # what's lost, below which it isn't worth a question

    def losing(self, tasks: list[DownloadTask] | None = None) -> list[DownloadTask]:
        """The downloads (of these, or of all) that would lose what they have if they stopped now."""
        return [t for t in (list(self.manager.tasks) if tasks is None else tasks)
                if t.lost_if_stopped >= self.WORTH_ASKING]

    @staticmethod
    def losing_text(losing: list[DownloadTask]) -> str:
        lost = human_size(sum(t.lost_if_stopped for t in losing))
        if len(losing) == 1:
            return (f"“{losing[0].filename}” can't be resumed, because its site only sends it from the start. "
                    f"The {lost} downloaded so far would be lost, and it would start over.")
        return (f"{len(losing)} of these downloads can't be resumed, because their sites only send them from the "
                f"start. The {lost} downloaded so far would be lost, and they would start over.")

    def ask_about_losing(self, title: str, text: str, buttons: tuple[str, ...], parent=None) -> int | None:
        """Ask, with the button that loses nothing first. Which one was pressed (None if none was)."""
        if self._asking:  # (from the tray, say, with the question already open)
            return None
        if self.root.state() in ("withdrawn", "iconic"):
            self.bring_to_front()  # the question belongs to the window
        self._asking = True
        try:
            return MessageDialog(parent or self.root, self.theme, title, text, kind="warning", buttons=buttons).show()
        finally:
            self._asking = False

    def redownload_selected(self):
        tasks = self.selected_tasks()
        if not tasks:
            return
        done = [t for t in tasks if t.status == Status.COMPLETED]
        if done and not ask_yes_no(self.root, self.theme, "Download again?",
                                   f"The downloaded file{'s' if len(done) > 1 else ''} will be deleted and "
                                   "downloaded again from the start.", yes="Download again", kind="warning"):
            return
        for t in tasks:
            self.manager.redownload(t)

    def remove_selected(self, delete_files: bool = False):
        tasks = self.selected_tasks()
        if not tasks:
            return
        if self.settings.confirm_delete or delete_files:
            what = f"“{tasks[0].filename}”" if len(tasks) == 1 else f"{len(tasks)} downloads"
            dialog = MessageDialog(
                self.root, self.theme, "Remove downloads",
                f"Remove {what} from the list? Unfinished parts are always deleted.",
                kind="warning", buttons=("Remove", "Cancel"), checkbox="Also delete the downloaded files from disk",
                checkbox_value=delete_files, danger=True,
            )
            if dialog.show() != 0:
                return
            delete_files = dialog.check_var.get()
        index = min((self._shown_ids.index(t.id) for t in tasks if t.id in self._shown_ids), default=0)
        self.manager.remove(tasks, delete_files=delete_files)
        self.refresh()
        children = self.tree.get_children()
        if children:
            iid = children[min(index, len(children) - 1)]
            self.tree.selection_set(iid)
            self.tree.focus(iid)

    def clear_completed(self):
        with self.manager.lock:
            done = [t for t in self.manager.tasks if t.status == Status.COMPLETED]
        if done:
            self.manager.remove(done, delete_files=False)
            self.refresh()
            self.confirm(f"Cleared {len(done)} finished download{'s' if len(done) != 1 else ''} from the list")

    def move_selected(self, where: str):
        tasks = self.selected_tasks()
        if tasks:
            if self.sort_key is not None:
                self.set_sort(None)
            self.manager.move(tasks, where)
            self.refresh()
            self.tree.see(tasks[0].id)

    def select_all(self):
        self.tree.selection_set(self.tree.get_children())

    def copy_url(self):
        tasks = self.selected_tasks()
        if tasks:
            text = "\n".join(t.url for t in tasks)
            self.root.clipboard_clear()
            self.root.clipboard_append(text)
            self._last_clip = text
            self.confirm("Copied the address" if len(tasks) == 1 else f"Copied {len(tasks)} addresses")

    def open_selected(self):
        tasks = self.selected_tasks()
        if len(tasks) != 1:
            return
        t = tasks[0]
        if t.status == Status.COMPLETED:
            if os.path.exists(t.path):
                try:
                    winapi.open_path(t.path)
                except OSError as e:
                    show_message(self.root, self.theme, "Can't open the file", str(e), "error")
            else:
                show_message(self.root, self.theme, "File not found",
                             f"{t.path} was moved or deleted. Use “Download again” to fetch it again.", "warning")
        else:
            PropertiesDialog(self, t)

    def open_folder_selected(self):
        tasks = self.selected_tasks()
        if tasks:
            t = tasks[0]
            path = t.path if os.path.exists(t.path) else t.part_path
            winapi.reveal_in_folder(path)

    def _open_dir(self, folder: str):
        try:
            os.makedirs(folder, exist_ok=True)
            winapi.open_path(folder)
        except OSError as e:
            show_message(self.root, self.theme, "Can't open the folder", str(e), "error")

    def properties_selected(self):
        tasks = self.selected_tasks()
        if len(tasks) == 1:
            PropertiesDialog(self, tasks[0])

    def hashes_selected(self):
        """MD5 and SHA-256 of the selected finished download, with a box to paste the published hash into."""
        tasks = self.selected_tasks()
        if len(tasks) != 1 or tasks[0].status != Status.COMPLETED:
            return
        t = tasks[0]
        if not os.path.exists(t.path):
            show_message(self.root, self.theme, "File not found",
                         f"{t.path} was moved or deleted. Use “Download again” to fetch it again.", "warning")
            return
        HashDialog.open(self, t.path, t)

    def check_file_hashes(self):
        """The same for any file on the computer."""
        folder = self.settings.download_dir if os.path.isdir(self.settings.download_dir) else None
        path = filedialog.askopenfilename(parent=self.root, title="Choose a file to check", initialdir=folder)
        if path:
            HashDialog.open(self, path)

    def _on_double_click(self, event):
        if self.tree.identify_region(event.x, event.y) in ("tree", "cell"):
            self.open_selected()

    def toggle_queue(self, qid: str = ""):
        if self.manager.queue_is_running(qid):
            losing = self.losing([t for t in list(self.manager.tasks) if self.manager.queue_of(t) == qid])
            if losing and self.ask_about_losing("Stop the queue and lose progress?", self.losing_text(losing),
                                                ("Keep downloading", "Stop anyway")) != 1:
                return
            self.manager.stop_queue(qid)
        else:
            self.manager.start_queue(qid)
        self.refresh()

    def set_filter(self, key: str):
        if key not in self.side_items:  # (a queue that's gone)
            key = "all"
        self.filter_key = key
        for k, item in self.side_items.items():
            item.set_selected(k == key)
        self.refresh()

    def sort_by(self, key: str):
        if self.sort_key == key:
            if self.sort_reverse == (key in ("name", "status", "eta")):
                self.sort_reverse = not self.sort_reverse
            else:
                self.set_sort(None)
                return
        else:
            self.sort_key = key
            self.sort_reverse = key in ("size", "progress", "speed", "added")
        self._update_headings()
        self.refresh()

    def set_sort(self, key: str | None):
        self.sort_key = key or None
        self.sort_reverse = key in ("size", "progress", "speed", "added")
        self._update_headings()
        self.refresh()

    @staticmethod
    def _heading(key: str, heading: str) -> str:
        return (STATUS_GAP if key == "status" else "") + tr(heading)

    def _update_headings(self):
        arrow = " ▼" if self.sort_reverse else " ▲"
        self.tree.heading("#0", text=tr("Name") + (arrow if self.sort_key == "name" else ""))
        for key, heading, *_ in COLUMNS:
            self.tree.heading(key, text=self._heading(key, heading) + (arrow if self.sort_key == key else ""))

    def toggle_details(self):
        show = not self.settings.show_details
        self.settings.show_details = show
        if show:
            self.paned.add(self.details, weight=0)
            self.root.after(30, self._fit_details)
        else:
            self.paned.forget(self.details)

    def _fit_details(self):
        """Give the details pane the height it asks for (the pane would otherwise start squashed)."""
        if not self.settings.show_details:
            return
        self.root.update_idletasks()
        total = self.paned.winfo_height()
        need = self.details.winfo_reqheight()
        if total > need + self.theme.px(140):
            self.paned.sashpos(0, total - need)

    def set_theme(self, name: str):
        self.set_appearance(theme=name)

    def set_look(self, look: str):
        self.set_appearance(look=look)

    def set_animations(self, on: bool):
        self.set_appearance(animations=on)

    def set_startup_animation(self, on: bool):
        self.settings.startup_animation = on
        self._save_settings()

    def set_appearance(self, theme: str | None = None, look: str | None = None, animations: bool | None = None):
        s = self.settings
        old = self._appearance()
        if theme is not None:
            s.theme = theme
        if look is not None:
            s.look = look
        if animations is not None:
            s.animations = animations
        s.validate()
        self._apply_appearance(old)
        self._save_settings()

    def _appearance(self) -> tuple:
        """What the settings say the window should look like."""
        s = self.settings
        return s.theme, s.look, access.moving(s), access.from_settings(s, self.theme.dpi_scale)

    def _set_up_toasts(self):
        s = self.settings
        self.toasts.seconds, self.toasts.still = s.notify_seconds, access.still(s)
        self.toasts.speak = self.say if s.speak else None
        if not s.speak:
            self.speaker.stop()

    def say(self, title: str, message: str):
        self.speaker.say(speech.spoken(title, message))

    def _apply_appearance(self, old: tuple):
        """Show the window as the settings now say; they said `old` (see _appearance)."""
        self._set_up_toasts()
        new = self._appearance()
        if new == old:
            return
        theme, look, moving, acc = new
        self.clock.enabled = moving
        if not moving:
            self.clock.finish_all()
        if look == "legacy" and old[1] == "legacy" and acc == old[3]:
            self.theme.switch(theme, look)  # the legacy widgets recolour themselves, as they always have
        else:
            self._rebuild(lambda: self.theme.switch(theme, look, acc))
        self._fits.clear()
        style_window(self.root, self.theme)

    def _rebuild(self, between=None):
        """Build the window's contents again (for a change of look), keeping what's shown and selected."""
        tree = self.tree
        state = {
            "filter": self.filter_key,
            "search": self.search_var.get(),
            "selection": tree.selection(),
            "focus": tree.focus(),
            "top": tree.yview()[0],
            "sash": self.paned.sashpos(0) if self.settings.show_details else None,
        }
        scale = self.theme.scale
        self._remember_widths()
        self._rebuilding = True
        try:
            for widget in self.root.winfo_children():
                if not isinstance(widget, tk.Toplevel):  # dialogs and notifications stay
                    widget.destroy()
            self._tk_widgets = []
            if between is not None:
                between()
        finally:
            self._rebuilding = False
        self._make_icons()
        for row in range(6):
            self.root.rowconfigure(row, weight=0)
        self._row_cache.clear()
        self._shown_ids = []
        self._details_task_id = None
        self._hover_row = None
        self.filter_key = state["filter"]
        self._build()
        self.search_var.set(state["search"])
        self.set_filter(self.filter_key)
        self._update_headings()
        selection = [iid for iid in state["selection"] if self.tree.exists(iid)]
        if selection:
            self.tree.selection_set(selection)
        if state["focus"] and self.tree.exists(state["focus"]):
            self.tree.focus(state["focus"])
        self.tree.yview_moveto(state["top"])
        self.refresh()
        self._set_minsize()
        if self.theme.scale != scale:
            self._grow(self.theme.scale / scale)
        self.root.update_idletasks()
        if state["sash"] is not None and self.theme.scale == scale:
            self.paned.sashpos(0, state["sash"])
        else:
            self._fit_details()

    def set_global_limit(self, bps: int):
        self.manager.set_global_speed_limit(bps)
        self._save_settings()
        self.refresh()

    def custom_speed_limit(self):
        d = Dialog(self.root, self.theme, "Speed limit")
        px = self.theme.px
        ttk.Label(d.body, text="Total speed limit", style="Heading.TLabel").pack(anchor="w")
        ttk.Label(d.body, text="For example 750 KB/s or 3 MB/s. Use 0 for no limit.", style="Muted.TLabel").pack(
            anchor="w", pady=(px(4), px(10)))
        var = tk.StringVar(value=speed_label(self.settings.global_speed_limit))
        entry = ttk.Entry(d.body, textvariable=var, width=24)
        entry.pack(anchor="w")

        def ok(_e=None):
            try:
                bps = parse_speed(var.get())
            except ValueError:
                show_message(d, self.theme, "Speed limit", "Enter a speed such as 500 KB/s or 2 MB/s.", "warning")
                return
            d.destroy()
            self.set_global_limit(bps)

        row = ttk.Frame(d.body)
        row.pack(anchor="e", pady=(px(16), 0))
        make_button(row, text="Cancel", command=d.destroy).pack(side="left")
        make_button(row, text="Set limit", style="Accent.TButton", command=ok).pack(side="left", padx=(px(8), 0))
        order_buttons(self.theme, row)
        d.bind("<Return>", ok)
        entry.select_range(0, "end")
        d.show(focus=entry)

    def import_links(self):
        path = filedialog.askopenfilename(parent=self.root, title="Import links",
                                          filetypes=[("Text files", "*.txt"), ("All files", "*.*")])
        if not path:
            return
        try:
            with open(path, encoding="utf-8", errors="replace") as f:
                text = f.read(5 * 1024 * 1024)
        except OSError as e:
            show_message(self.root, self.theme, "Import", f"Could not read the file: {e.strerror or e}", "error")
            return
        self.batch_dialog(text=text)

    def export_links(self):
        tasks = self.selected_tasks() or list(self.manager.tasks)
        if not tasks:
            show_message(self.root, self.theme, "Export", "There are no downloads to export.")
            return
        path = filedialog.asksaveasfilename(parent=self.root, title="Export links", defaultextension=".txt",
                                            initialfile="downloads.txt", filetypes=[("Text files", "*.txt")])
        if not path:
            return
        try:
            with open(path, "w", encoding="utf-8") as f:
                f.write("\n".join(t.url for t in tasks) + "\n")
        except OSError as e:
            show_message(self.root, self.theme, "Export", f"Could not write the file: {e.strerror or e}", "error")
            return
        self.toasts.show("Links exported", f"{len(tasks)} link{'s' if len(tasks) != 1 else ''} saved to "
                                           f"{os.path.basename(path)}", "success")

    def show_shortcuts(self):
        d = Dialog(self.root, self.theme, tr("Keyboard shortcuts"))
        px = self.theme.px
        ttk.Label(d.body, text=tr("Keyboard shortcuts"), style="Title.TLabel").grid(row=0, column=0, columnspan=2,
                                                                               sticky="w", pady=(0, px(10)))
        for i, (keys, what) in enumerate(SHORTCUTS, start=1):
            ttk.Label(d.body, text=keys, style="Bold.TLabel").grid(row=i, column=0, sticky="w", padx=(0, px(24)),
                                                                   pady=px(1))
            ttk.Label(d.body, text=tr(what)).grid(row=i, column=1, sticky="w")
        make_button(d.body, text=tr("Close"), style="Accent.TButton", command=d.destroy).grid(
            row=99, column=0, columnspan=2, sticky="e", pady=(px(14), 0))
        d.show()

    def extension_folder(self) -> Path:
        """Where browsers should load the extension from: Downstream's own copy, holding the pairing key."""
        return prepare_extension(data_dir(), self.key)  # also puts back any file that was changed

    def read_clipboard(self) -> str | None:
        try:
            return self.root.clipboard_get()
        except tk.TclError:
            return None

    def bring_to_front(self):
        if self.splash is not None:
            self.splash.finish()  # something needs the window now
        r = self.root
        hidden = r.state() == "withdrawn"
        r.deiconify()
        if hidden:
            r.update_idletasks()
            style_window(r, self.theme)  # a never-shown window had no frame to colour
            if not self._shown:
                r.after(60, self._fit_details)
        self._shown = True
        r.lift()
        r.attributes("-topmost", True)
        r.after(300, lambda: r.attributes("-topmost", False))
        r.focus_force()

    # ================================================================== settings

    def apply_settings(self, new: Settings):
        current = self.manager.settings
        old_look = self._appearance()
        old_port, old_startup = current.server_port, current.launch_at_startup
        old_way = self.manager.way_out()
        for f in dataclasses.fields(Settings):
            if f.name not in ("geometry", "column_widths", "show_details"):
                setattr(current, f.name, getattr(new, f.name))
        self.manager.global_limiter.set_rate(current.global_speed_limit)
        self._apply_appearance(old_look)
        if self.manager.way_out() != old_way:
            kept = self.manager.reroute()
            if kept:
                self.toasts.show("Some downloads go on as before",
                                 f"{kept} that can't be resumed keep their connection, without the new privacy settings. "
                                 "Pause them to stop that.", "warning", duration=12000)
        if current.server_port != old_port or not self.server.running:
            self.server.stop()
            self.server = self._make_server(current.server_port)
            if not self.server.start():
                show_message(self.root, self.theme, "Browser integration", self.server.error, "warning")
        self._apply_tray()
        if current.launch_at_startup != old_startup:
            try:
                winapi.set_launch_at_startup(current.launch_at_startup)
            except OSError as e:
                current.launch_at_startup = old_startup
                show_message(self.root, self.theme, "Start with Windows",
                             f"Could not change the startup setting: {e.strerror or e}", "error")
        self._save_settings()
        self.manager.wake()
        self.refresh()

    # ================================================================== notification area

    @property
    def tray_running(self) -> bool:
        return self.tray is not None and self.tray.running

    def _apply_tray(self):
        want = winapi.IS_WINDOWS and self.settings.tray_icon
        if want and not self.tray_running:
            self.tray = TrayIcon(APP_NAME, lambda cmd: self.ui_queue.put(("tray", {"command": cmd})))
            if not self.tray.start():
                log.warning("No tray icon; closing the window will quit")
                self.tray = None
        elif not want and self.tray is not None:
            self.tray.stop()
            self.tray = None

    def _update_tray(self):
        tray = self.tray
        if tray is None:
            return
        c = self.manager.counts()
        speed = self.manager.total_speed()
        if c["active"]:
            line = tr("{n} downloading", n=c["active"])
            if speed > 0:
                line += f" · {human_speed(speed)}"
        elif c["queued"] and self.manager.queue_running:
            line = tr("{n} waiting in the queue", n=c["queued"])
        else:
            line = tr("Nothing downloading")
        tray.set_tooltip(f"{APP_NAME}\n{line}")
        tray.state = {
            "can_pause": any(self._can_pause(t) for t in self.manager.tasks),
            "can_resume": bool(c["paused"] or c["failed"]),
            "queue_running": self.manager.queue_running,
        }
        if BROWSER_EXTENSION:
            tray.state["browser"] = self.settings.browser_integration

    def _tray_command(self, command: str):
        if command == "show":
            self.bring_to_front()
        elif command == "add":
            self.bring_to_front()
            self.add_dialog()
        elif command == "pause_all":
            self.pause_all()
        elif command == "resume_all":
            self.manager.resume_all()
        elif command == "toggle_queue":
            self.toggle_queue()
        elif command == "toggle_browser":
            self.settings.browser_integration = not self.settings.browser_integration
            self._save_settings()
            self.toasts.show("Browser downloads",
                             "Downloads from your browsers come to Downstream again."
                             if self.settings.browser_integration else
                             "Your browsers keep their own downloads until you turn this back on.", "info")
        elif command == "quit":
            self.on_close()
            if self._quitting:
                return  # the window is gone: nothing left to refresh
        self._update_tray()
        self.refresh()

    def close_window(self):
        """The window's X: hide to the notification area if that's set up, otherwise quit."""
        if self.tray_running and self.settings.close_to_tray:
            self.hide_to_tray()
        else:
            self.on_close()

    def hide_to_tray(self):
        if self.root.state() == "normal":
            self.settings.geometry = self.root.winfo_geometry()
        self.root.withdraw()
        if not self.settings.tray_hint_shown:
            self.settings.tray_hint_shown = True
            self._save_settings()
            keeps = "downloading and taking downloads from your browsers" if BROWSER_EXTENSION else "downloading"
            self.toasts.show("Downstream is still running",
                             f"It keeps {keeps}. Click its icon in the notification area to open it, or right-click "
                             "it to quit.", "info", duration=10000)

    def _make_server(self, port: int) -> IntegrationServer:
        return IntegrationServer(port, self._api_request,
                                 lambda: BROWSER_EXTENSION and self.manager.settings.browser_integration,
                                 on_contact=self.contacts.record if self.contacts else None, key=self.key,
                                 receiver=self.aria2)

    # ---- extensions made for aria2 (called on the local API's threads)

    def aria2_secret(self) -> str:
        try:
            return aria2.secret_for(self.key, self.settings.aria2_salt)
        except ValueError:
            return ""

    def new_aria2_secret(self) -> None:
        """(The UI thread.) A secret no extension has yet."""
        self.settings.aria2_salt = aria2.new_salt()
        self._save_settings()

    def _aria2_stats(self) -> tuple:
        c = self.manager.counts()
        return c["active"], c["queued"] + c["paused"], c["completed"] + c["failed"], self.manager.total_speed()

    def _aria2_status(self, gid: str) -> tuple | None:
        task = self.manager.get(self._aria2_tasks.get(gid, ""))
        if task is None:
            return None
        state = {Status.COMPLETED: "complete", Status.FAILED: "error", Status.PAUSED: "paused",
                 Status.QUEUED: "waiting"}.get(task.status, "active")
        return state, task.size or 0, task.downloaded, task.speed if task.is_running else 0

    def apply_shortcuts(self, wanted: dict[str, bool]) -> None:
        """Create or remove the desktop / Start menu shortcuts, as ticked in Settings."""
        for place, want in wanted.items():
            try:
                if want != shortcuts.has_shortcut(place):
                    shortcuts.set_shortcut(place, want)
            except OSError as e:
                where = "on the desktop" if place == "desktop" else "in the Start menu"
                show_message(self.root, self.theme, "Shortcut",
                             f"Could not {'add' if want else 'remove'} the shortcut {where}: {e.strerror or e}", "error")

    def add_desktop_shortcut(self):
        try:
            existed = shortcuts.has_shortcut("desktop")
            if not existed:
                shortcuts.set_shortcut("desktop", True)
        except OSError as e:
            show_message(self.root, self.theme, "Desktop shortcut", f"Could not add the shortcut: {e.strerror or e}",
                         "error")
            return
        self.toasts.show("Desktop shortcut",
                         "It's already on your desktop." if existed else "Downstream is now on your desktop.",
                         "success")

    def _save_settings(self):
        try:
            self.settings.save(self.settings_path)
        except OSError as e:
            log.warning("Could not save settings: %s", e)

    def _on_theme_change(self):
        if self._rebuilding:
            return  # the window is being built again in the new colours
        c = self.theme.c
        for widget, key, option in list(self._tk_widgets):
            try:
                widget.configure(**{option: c[key]})
            except tk.TclError:
                self._tk_widgets.remove((widget, key, option))
        self._make_dots()
        self._make_icons()
        self._configure_tags()
        self._row_cache.clear()
        style_window(self.root, self.theme)
        self.refresh()

    # ================================================================== polling

    def _poll(self):
        try:
            self._drain_events()
            self._drain_api()
            if self._quitting:  # (Quit from the tray menu, say)
                return
            self.refresh()
            self._show_speed()
            self.taskbar.show(*taskbar.progress(list(self.manager.tasks)))
            self._clip_tick += 1
            if self._clip_tick % 3 == 0:
                self._check_clipboard()
                self._update_tray()
            want = self.settings.prevent_sleep and self.manager.any_running()
            if want != self._awake:
                winapi.keep_system_awake(want)
                self._awake = want
        except Exception:  # pragma: no cover - never let the UI loop die
            log.exception("UI refresh failed")
        self.root.after(300, self._poll)

    def _show_speed(self):
        """The speed graph, once a second: in the status bar for as long as there's something in it."""
        now, graph = time.monotonic(), self.speed_graph
        if now - self._speed_at < 1.0 or graph is None or not graph.winfo_exists():
            return
        self._speed_at = now
        graph.add(self.manager.total_speed())
        if graph.busy and not graph.winfo_manager():
            graph.pack(side="right", after=self.status_speed, pady=self.theme.px(3))
            graph.draw()
        elif not graph.busy and graph.winfo_manager():
            graph.pack_forget()

    def _glow(self, t: DownloadTask, colour: str):
        """Something happened to it: its row lights up for a moment (once it's in the list)."""
        c = self.theme.c
        self.root.after(60, lambda: not self._quitting and self.row_glow.light(
            t.id, c[colour], c["danger"] if colour == "danger" else c["text"]))

    def _drain_events(self):
        s = self.settings
        while True:
            try:
                kind, task = self.manager.events.get_nowait()
            except queue.Empty:
                return
            if kind in ("completed", "failed"):
                self._glow(task, "success" if kind == "completed" else "danger")
            if kind == "completed" and s.notify_complete:
                path = task.path
                self.toasts.show("Download complete", self.named(task), "success", actions=[
                    ("Open", lambda p=path: os.path.exists(p) and winapi.open_path(p)),
                    ("Show in folder", lambda p=path: winapi.reveal_in_folder(p)),
                ])
                if s.sound:
                    winapi.message_beep()
            if kind == "completed":
                self._when_done(task)
            elif kind == "extracted":
                where = task.extracted_to
                self.toasts.show("Extracted", f"{os.path.basename(where)}\n{task.log_lines[-1][1]}"
                                 if s.notify_names else self.named(task), "success",
                                 actions=[("Open folder", lambda p=where: winapi.open_path(p))])
            elif kind == "extract_failed":
                last = task.log_lines[-1][1] if task.log_lines else ""
                self.toasts.show("Couldn't extract it", f"{self.named(task)}\n{last}", "warning", duration=9000)
            elif kind == "move_failed":
                last = task.log_lines[-1][1] if task.log_lines else "It stays where it was downloaded."
                self.toasts.show("Couldn't move the file", f"{self.named(task)}\n{last}" if s.notify_names else
                                 self.named(task), "warning", duration=9000)
            elif kind == "failed" and s.notify_failed:
                actions = [("Retry", lambda t=task: self.manager.resume(t))]
                if task.problem == "hostkey":
                    actions.insert(0, ("Check identity…", lambda t=task: self.check_identity(t)))
                if task.problem == "page" and self.browser_address(task):
                    actions.insert(0, ("Open in browser", lambda t=task: self.open_in_browser(t)))
                self.toasts.show("Download failed", f"{self.named(task)}\n{task.error}", "error",
                                 actions=actions, duration=9000)
                if s.sound:
                    winapi.message_beep()
            elif kind == "queue_finished":
                self._queue_finished()
            elif kind == "cap_reached":
                _, cap, period, until = self.manager.cap_status()
                when = "tomorrow" if period == "day" else f"{until:%B} {until.day}"
                self.toasts.show("Data cap reached",
                                 f"{human_size(cap)} {'today' if period == 'day' else 'this month'}. The queue waits "
                                 f"until {when}; resume a download yourself to get it anyway.", "warning",
                                 duration=12000)
            elif kind == "cap_lifted":
                self.toasts.show("Data cap", "A new day: the queue goes on." if self.settings.cap_period == "day"
                                 else "A new month: the queue goes on.", "info")
            elif kind in ("schedule_start", "schedule_stop"):
                which = f"“{task['name']}”" if isinstance(task, dict) else "The queue"
                self.toasts.show("Scheduler", f"{which} {'started' if kind == 'schedule_start' else 'stopped'} "
                                              "on schedule.", "info")
                self.refresh()

    def named(self, task: DownloadTask) -> str:
        """What a notification calls it."""
        return task.filename if self.settings.notify_names else "A download"

    def _when_done(self, task: DownloadTask):
        """What the download was set to do once finished (moving it already happened, in the engine)."""
        action, path = task.when_done, task.path
        if action == "none" or action == "move" or not os.path.exists(path):
            return
        try:
            if action == "open":
                winapi.open_path(path)
            elif action == "folder":
                winapi.reveal_in_folder(path)
            elif action == "run":
                program = os.path.expandvars(task.when_done_target.strip())
                # The program and the file as two separate arguments: no shell, so nothing in the file's
                # name can turn into a command.
                subprocess.Popen([program, path], cwd=task.folder, close_fds=True)
                task.log(f"Opened with {program}")
        except OSError as e:
            task.log(f"When done: {e.strerror or e}")
            self.toasts.show("Couldn't open the download", f"{self.named(task)}\n{e.strerror or e}", "warning",
                             duration=9000)

    def _queue_finished(self):
        action = self.settings.on_queue_complete
        if action == "none":
            return
        if action in ("sleep", "shutdown"):
            self.settings.on_queue_complete = "none"  # one-shot, so the PC doesn't shut down every time
            self._save_settings()
        seconds = 60 if action in ("sleep", "shutdown") else 15
        CountdownDialog(self, action, seconds, lambda: self._after_queue_action(action))

    def _after_queue_action(self, action: str):
        if action == "exit":
            self.quit()
        elif action == "sleep":
            self.manager.save()
            winapi.sleep_computer()
        elif action == "shutdown":
            self.manager.save()
            winapi.shutdown_computer(15)
            self.quit()

    def _api_request(self, kind: str, payload: dict):
        self.ui_queue.put((kind, payload))  # called on the server thread; handled on the UI thread

    def _drain_api(self):
        while not self._quitting:
            try:
                kind, payload = self.ui_queue.get_nowait()
            except queue.Empty:
                return
            if kind == "show":
                self.bring_to_front()
            elif kind == "update":
                self._update_checked(payload)
            elif kind == "tray":
                self._tray_command(payload["command"])
            elif kind == "command":
                self._command(payload["command"], payload.get("path", ""))
            elif kind == "add":
                items = payload["items"]
                batch = payload.get("batch") or len(items) > 1
                if (payload.get("client") in ("extension", "aria2") and not self.settings.browser_show_dialog
                        and not batch):
                    item = items[0]
                    task = self.manager.create_task(item["url"], filename=item.get("filename") or None,
                                                    referer=item.get("referer", ""), cookies=item.get("cookies", ""),
                                                    browser_cookies=item.get("cookie_list"),
                                                    headers=item.get("headers"))
                    self.manager.add(task, "now")
                    if item.get("gid"):
                        self._aria2_tasks[item["gid"]] = task.id
                    self.toasts.show("Download added", self.named(task), "info")
                    continue
                self.bring_to_front()
                if batch:
                    self.batch_dialog(items=items)
                else:
                    item = items[0]
                    self.add_dialog(url=item["url"], referer=item.get("referer", ""),
                                    cookies=item.get("cookies", ""), filename=item.get("filename", ""),
                                    cookie_list=item.get("cookie_list"), headers=item.get("headers"))

    def _command(self, command: str, path: str):
        """What another start of Downstream was asked to do: from the taskbar's list, Explorer's menu, or the
        uninstaller (see __main__)."""
        if command == "hash":
            if os.path.isfile(path):
                self.bring_to_front()
                HashDialog.open(self, path)
        elif command == "links":
            self.bring_to_front()
            if path.lower().endswith((".metalink", ".meta4")):
                self.open_metalink(path)
                return
            found = install.links_in(path)
            if found:
                self.batch_dialog(text=found)
            else:
                self.toasts.show("No links found", self.named_file(path), "warning")
        else:
            self._tray_command(command)

    def _say_waiting(self, n: int):
        """The queue was stopped as Downstream opened, with downloads in it that would have gone on."""
        if any(t.status == Status.QUEUED for t in self.manager.tasks) and not self.manager.queue_running:
            self.toasts.show(f"{n} download{'s' if n != 1 else ''} waiting", "The queue is stopped, so nothing starts yet.",
                             "info", duration=9000, actions=[("Start the queue", self._start_queues)])

    def _start_queues(self):
        for qid in {self.manager.queue_of(t) for t in self.manager.tasks if t.status == Status.QUEUED}:
            self.manager.start_queue(qid)
        self.refresh()

    def next_time(self) -> str:
        """What becomes of running downloads when Downstream closes."""
        return ("pause now and pick up where they left off the next time you open Downstream"
                if self.settings.queue_at_start else
                "pause now, and wait in the queue the next time you open Downstream until you start it")

    def named_file(self, path: str) -> str:
        return os.path.basename(path) if self.settings.notify_names else "A file"

    def _set_jump_list(self):
        """The taskbar icon's right-click list, for the installed copy."""
        if install.is_installed_copy():
            jumplist.set_tasks(sys.executable, [(tr("Add download…"), "--add"), (tr("Pause all"), "--pause-all"),
                                                (tr("Resume all"), "--resume-all")])

    def _check_for_update(self):
        """The daily look for a new version, in the background (see updates.py)."""
        opts = updates.options(self.manager.transport_options())
        put = self.ui_queue.put

        def work():
            try:
                put(("update", updates.latest(opts)))
            except updates.UpdateError as e:
                log.info("Update check: %s", e)  # tried again at the next start
            except Exception:
                log.exception("Update check failed")

        threading.Thread(target=work, daemon=True, name="ds-update-check").start()

    def _update_checked(self, release: updates.Release):
        s = self.settings
        s.update_checked = time.time()
        if release.is_newer and (not s.update_seen or updates.is_newer(release.version, s.update_seen)):
            s.update_seen = release.version  # announced once; Settings > Updates still has it
            self.toasts.show(f"{APP_NAME} {release.version} is available", "Install it from Settings > Updates.",
                             "info", duration=12000,
                             actions=[("Update…", lambda: (self.bring_to_front(), self.settings_dialog("updates")))])
        self._save_settings()

    def _check_clipboard(self):
        if not self.settings.clipboard_monitor or winapi.private_clipboard():
            return
        text = self.read_clipboard()
        if text is None or text == self._last_clip:
            return
        self._last_clip = text
        url = text.strip()
        if not downloadable(url) or url_extension(url) not in self.settings.monitored_extensions():
            return
        if self.manager.find_by_url(url):
            return
        name = url.rsplit("/", 1)[-1].split("?")[0][:60]
        self.toasts.show("Download this link?", name, "info",
                         actions=[("Download", lambda u=url: (self.bring_to_front(), self.add_dialog(url=u)))],
                         duration=8000)

    # ================================================================== geometry / exit

    def _grow(self, by: float):
        """Make the window as much bigger as what's in it now is, as far as the screen has room."""
        root, area = self.root, winapi.work_area()
        if root.state() != "normal" or not area:
            return
        edge = self.theme.px(16)
        w = min(round(root.winfo_width() * by), area[2] - area[0] - edge)
        h = min(round(root.winfo_height() * by), area[3] - area[1] - access.TITLE_BAR - edge)
        x = max(area[0], min(root.winfo_x(), area[2] - w - edge))
        y = max(area[1], min(root.winfo_y(), area[3] - h - access.TITLE_BAR - edge))
        root.geometry(f"{w}x{h}+{x}+{y}")

    def _set_minsize(self):
        """(Never more than the screen has, however big everything is.)"""
        px, area = self.theme.px, winapi.work_area()
        room = (area[2] - area[0], area[3] - area[1]) if area else (px(860), px(520))
        self.root.minsize(min(px(860), room[0]), min(px(520), room[1]))

    def _restore_geometry(self):
        px = self.theme.px
        geo = self.settings.geometry
        root = self.root
        self._set_minsize()
        if geo:
            try:
                size, _, pos = geo.partition("+")
                w, h = (int(v) for v in size.split("x"))
                x, y = (int(v) for v in pos.split("+"))
                if 0 <= x < root.winfo_screenwidth() - 100 and 0 <= y < root.winfo_screenheight() - 100:
                    root.geometry(geo)
                    return
                root.geometry(f"{w}x{h}")
                return
            except ValueError:
                pass
        w, h = px(1220), px(760)
        w = min(w, root.winfo_screenwidth() - px(40))
        h = min(h, root.winfo_screenheight() - px(80))
        x = (root.winfo_screenwidth() - w) // 2
        y = max(0, (root.winfo_screenheight() - h) // 3)
        root.geometry(f"{w}x{h}+{x}+{y}")

    def on_close(self):
        losing = self.losing()
        if losing:
            text = self.losing_text(losing)
            if any(t.is_running and t not in losing for t in self.manager.tasks):
                text += f" The other downloads {self.next_time()}."
            if self.ask_about_losing("Quit and lose progress?", text, ("Keep downloading", "Quit anyway")) != 1:
                return
        elif self.manager.any_running() and self.settings.confirm_exit:
            if self.root.state() != "normal":
                self.bring_to_front()  # the question belongs to the window, which may be hidden in the tray
            if not ask_yes_no(
                self.root, self.theme, "Quit Downstream?",
                f"Downloads are still running. They {self.next_time()}.",
                yes="Quit", no="Keep downloading",
            ):
                return
        self.quit()

    def quit(self):
        if self._quitting:
            return
        self._quitting = True
        s = self.settings
        if self.root.state() == "normal":
            s.geometry = self.root.winfo_geometry()
        self._remember_widths()
        self._save_settings()
        self.server.stop()
        if self.contacts is not None:
            self.contacts.save()
        if self.tray is not None:
            self.tray.stop()
            self.tray = None
        self.speaker.stop()
        self.taskbar.close()
        self.manager.close()
        winapi.keep_system_awake(False)
        self._take_down()

    def _take_down(self):
        """Close the window and whatever is open over it, so mainloop ends."""
        root = self.root
        self.toasts.close_all()
        try:  # nothing left to run: cancel every timer (the refresh poll, animations) before the window goes
            root.update_idletasks()  # (ttk's own theme-change notice included)
            for timer in root.tk.splitlist(root.tk.call("after", "info")):
                # Not after_cancel(): that also deletes the timer's command, which belongs to the widget that set
                # it. A dialog still open would then fail to delete it, and the window would never finish closing.
                root.tk.call("after", "cancel", timer)
        except tk.TclError:
            pass
        try:
            root.destroy()
        except tk.TclError:
            log.exception("Closing the window")
            root.quit()  # mainloop ends all the same: nothing must keep Downstream running unseen


def run(settings: Settings, settings_path: Path, manager: DownloadManager, start_minimized: bool = False,
        initial_urls: list[str] | None = None, key: str = "", updated_from: str = "",
        command: dict | None = None, waiting: int = 0) -> None:
    winapi.enable_dpi_awareness()
    winapi.stay_quick()
    winapi.set_app_user_model_id("Downstream.DownloadManager")
    # (DOWNSTREAM_LANGUAGE=pseudo tries the interface in a made-up language: see i18n)
    language = i18n.set_language(os.environ.get("DOWNSTREAM_LANGUAGE") or settings.language)
    if language != i18n.ENGLISH:
        log.info("Interface language: %s", language)
    root = tk.Tk(className=APP_NAME)
    root.withdraw()
    app = App(root, settings, settings_path, manager, start_minimized=start_minimized, key=key,
              updated_from=updated_from)
    if initial_urls:
        app._api_request("add", {"items": [{"url": u} for u in initial_urls], "batch": len(initial_urls) > 1,
                                 "client": "local"})
    if command:
        app._api_request("command", command)
    root.after(3000, app._set_jump_list)
    if waiting:
        root.after(2500, lambda: app._say_waiting(waiting))
    root.mainloop()
