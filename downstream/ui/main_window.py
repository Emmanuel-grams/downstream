"""The main window."""

from __future__ import annotations

import collections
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

from .. import APP_NAME, VERSION, clock, commands, dates, i18n, incoming, install, jumplist, metalink, shortcuts, speech, taskbar, updates, winapi
from ..browsers import ContactLog
from ..i18n import N_, ntr, tr
from .. import categories, config, util
from ..config import Settings, data_dir
from ..engine import DownloadManager, Status
from ..engine.task import ACTIVE_STATUSES, PREVIEWABLE, DownloadTask
from ..hotkey import Hotkey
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
from . import access, chrome, feeds, fx, library, motion, raised, wording
from . import shelf
from .dropwindow import DropWindow
from .shelf import Shelf
from .feeds import FeedsDialog
from .images import app_icon, pie_image
from . import menus, reader
from .menus import PopupMenu
from .opening import Opening
from .reader import Reader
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
from . import appicon
from . import keys as keymap
from .customize import KeysDialog, StartAtDialog
from .drops import FILES as DROP_FILES
from .drops import DropTarget, link_in_file, links_in
from .touches import RowDrag, RowGlow, SpeedGraph, appear
from .widgets import (
    Dialog,
    MainMenu,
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
    side_slider,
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
    # (these only once they're chosen: right-click the headings)
    ("finished", N_("Finished"), 116, "w", False),
    ("site", N_("Site"), 130, "w", False),
    ("category", N_("Category"), 96, "w", False),
    ("queue", N_("Queue"), 104, "w", False),
    ("folder", N_("Folder"), 180, "w", False),
    ("priority", N_("Priority"), 76, "w", False),
    ("tags", N_("Tags"), 130, "w", False),
    ("note", N_("Note"), 180, "w", False),
]
PRIORITIES = {1: N_("High"), 0: N_("Normal"), -1: N_("Low")}
USUAL_COLUMNS = ["size", "progress", "speed", "eta", "status", "added"]
SPARE_COLUMNS = ("note", "tags", "folder", "priority", "queue", "category", "site", "finished", "added", "eta", "size")  # what makes way first
# The modern look's widths, for its larger type.
MODERN_WIDTHS = {"size": 92, "progress": 68, "speed": 100, "eta": 92, "status": 230, "added": 148, "finished": 148, "site": 150,
                 "category": 112, "queue": 120, "folder": 200, "priority": 88, "tags": 140, "note": 200}
# The toolbar's buttons, in groups, and the ones that are usually there.
TOOLBAR = (("add", "batch", "grab"), ("resume", "pause", "remove", "undo"), ("queue", "pause_all", "resume_all", "retry"),
           ("schedule", "stats", "folder", "settings"))
USUAL_TOOLBAR = ["add", "batch", "resume", "pause", "remove", "queue", "pause_all", "schedule", "settings"]
PIE_STEPS = 24

STATUS_GAP = "\u2002"  # an en space: Status stands clear of the column before it, which is set to the right
DETAILS_HEIGHT = 250  # the details pane, in the modern look and Modernized

# The looks, as the menus and Settings call them.
LOOK_NAMES = {"modernized": N_("Modernized"), "modern": N_("Modern"), "legacy": N_("Legacy (the original look)")}

SORT_LABELS = {
    None: N_("Queue order"), "name": N_("Name"), "size": N_("Size"), "progress": N_("Progress"),
    "speed": N_("Speed"), "eta": N_("Time left"), "status": N_("Status"), "added": N_("Date added"),
    "finished": N_("Date finished"), "site": N_("Site"), "category": N_("Category"), "queue": N_("Queue"),
    "folder": N_("Folder"), "priority": N_("Priority"), "tags": N_("Tags"), "note": N_("Note"),
}

_STATUS_ORDER = {Status.DOWNLOADING: 0, Status.CONNECTING: 1, Status.VERIFYING: 2, Status.QUEUED: 3,
                 Status.PAUSED: 4, Status.FAILED: 5, Status.COMPLETED: 6}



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
        categories.configure(settings.categories)
        util.set_units(settings.size_units, settings.speed_units)
        self.keys = keymap.current(settings.keys)
        self.theme = Theme(root, winapi.shown_theme(settings.theme), settings.look, accent=settings.accent, density=settings.density,
                           accent_icon=settings.accent_icon, shade=settings.dark_shade)
        self._icon_path = settings.icon_file if os.path.isfile(settings.icon_file) else ""
        shortcuts.custom_icon = self._icon_path
        self.theme.access = access.from_settings(settings, self.theme.dpi_scale)
        self.theme.refresh()
        self.clock = fx.clock_for(root)
        self.clock.enabled = access.moving(settings)
        self.reveal = Reveal(root, self.theme, self.clock)  # button edges light up near the pointer (modern look)
        self.header: AuroraHeader | None = None  # the modern look's toolbar
        self.title_bar = chrome.make(root, self.theme)  # the toolbar's row in place of Windows' title bar (Windows 11)
        self.splash: Splash | Opening | None = None
        self._hover_row: str | None = None
        self._rebuilding = False
        self.ui_queue: queue.Queue = queue.Queue()
        self.toasts = ToastManager(root, self.theme)
        self.speaker = speech.Speaker()
        self.reader = Reader(root, self.speaker.say)
        self.toasts.told = self.reader.notification
        menus.said = self.reader.menu
        self._set_up_toasts()
        self.filter_key = settings.last_view if settings.start_view == "last" else settings.start_view
        self.sort_key: str | None = None
        self.sort_reverse = False
        self._row_cache: dict[str, tuple] = {}
        self._shown_ids: list[str] = []
        self._tk_widgets: list[tuple[tk.Widget, str, str]] = []
        self._awake = False
        self._quitting = False  # quit() has begun: the window is going, or gone
        self.speed_graph: SpeedGraph | None = None
        self.speed_history: collections.deque[float] = collections.deque(maxlen=shelf.HISTORY)  # (a second each)
        self.speed_peak = 0.0
        self.shelf: Shelf | None = None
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
        self._bound: list[str] = []
        self.incoming = incoming.Incoming(manager, settings_path.parent)
        self.drop_window: DropWindow | None = None
        self.hotkey: Hotkey | None = None
        self.drop: DropTarget | None = None
        self._drop_note: tk.Frame | None = None
        self._build()
        self._bind_keys()
        self.set_filter(self.filter_key)
        root.bind("<Unmap>", self._minimized, add="+")
        self._restore_geometry()
        self.theme.on_change(self._on_theme_change)
        root.protocol("WM_DELETE_WINDOW", self.close_window)
        self._last_clip = self.read_clipboard()
        root.update_idletasks()
        if self.title_bar is not None:
            self.title_bar.install()
        style_window(root, self.theme)
        self._shown = False
        play = ((self.theme.modern or self.theme.modernized) and settings.startup_animation and not start_minimized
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
        root.after(400, self._take_drops)
        root.after(2000, self._sync_icon)
        root.after(1200, self._apply_extras)
        root.after(2500, lambda: threading.Thread(target=shortcuts.look_ahead, daemon=True, name="ds-shortcuts").start())
        if updated_from:
            root.after(1500, lambda: self.toasts.show(
                f"{APP_NAME} was updated", f"You now have version {VERSION} (it was {updated_from}).", "success",
                duration=9000))
        self.incoming.start()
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
        """The startup animation, over the (still invisible) window: Modernized's (opening.py), or the retired modern
        look's own."""
        root = self.root
        try:
            root.update_idletasks()
            m = re.match(r"(\d+)x(\d+)\+?(-?\d+)\+?(-?\d+)", root.geometry())
            w, h, x, y = (int(v) for v in m.groups()) if m else (root.winfo_width(), root.winfo_height(), 0, 0)
            kind = Splash if self.theme.modern else Opening
            self.splash = kind(root, self.theme, (x, y, w, h), on_reveal=self._reveal, on_done=self._splash_done)
        except Exception:
            log.exception("Startup animation failed")
            self.splash = None
            self._set_alpha(1.0)

    def _reveal(self):
        """The animation hands over: the window fades in (on the animation's clock, which always runs)."""
        clock = self.splash.clock if self.splash is not None else fx.Clock(self.root)
        fade = type(self.splash).FADE if self.splash is not None else Opening.FADE
        fx.fade_window(clock, self.root, 0.0, 1.0, fade * 1000, done=lambda: self._set_alpha(1.0), key="reveal")
        self.root.after(int(fade * 1000) + 600, lambda: self._set_alpha(1.0))  # in case a frame was lost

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
        if self.theme.modern_layout:
            sizes = sorted({16, px(16), px(24), px(32)}, reverse=True)
            root._app_icons = tuple(logo_image(root, size, stops=self.theme.logo_stops) for size in sizes)
        else:
            stops = self.theme.logo_stops
            accent = appicon.square(stops) if stops else self.theme.legacy["accent"]
            root._app_icons = (app_icon(root, px(32), accent), app_icon(root, 16, accent))
        root.iconphoto(True, *root._app_icons)  # every window's from now on...
        root.iconphoto(False, *root._app_icons)  # ...and this one's itself, which is how the taskbar hears of a change

    def _make_dots(self):
        self._dots = {}  # drawn lazily by _pie: (state, step) -> image

    def _pie(self, state: str, step: int, marked: bool = False) -> tk.PhotoImage:
        """Row icon: a pie that fills as the download progresses, coloured by state. In the modern look a
        selected row's icon is marked (see _mark_selected). Modernized has the modern look's rings, in its accent."""
        marked = marked and self.theme.modern
        key = (state, step, marked)
        img = self._dots.get(key)
        if img is None and self.theme.modern_layout:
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

    def _colour(self, key: str) -> str:
        """A colour of the theme's. "line": a hairline between areas (Modernized's own; the edges' colour in the others)."""
        c = self.theme.c
        return c.get("line", c["border"]) if key == "line" else c[key]

    def _tk(self, widget, key: str = "bg", option: str = "bg"):
        """Register a plain tk widget so theme switches recolour it."""
        widget.configure(**{option: self._colour(key)})
        self._tk_widgets.append((widget, key, option))
        return widget

    def _build(self):
        root, px, theme = self.root, self.theme.px, self.theme
        root.columnconfigure(0, weight=1)
        root.rowconfigure(3, weight=1)
        self._make_dots()
        self.header = None
        self.__dict__.pop("_search_end", None)  # (the search box's ends are made again with it: see _build_search_ends)
        self.__dict__.pop("_hint_shown", None)  # (and its hint)

        # ---- the menus, behind the ☰ button at the left of the toolbar (Alt and a menu's letter, or F10, open them too)
        self.main_menu = MainMenu(root, theme, anchor=self._menu_anchor)
        for title, builder in ((tr("File"), self._menu_file), (tr("Downloads"), self._menu_downloads),
                               (tr("View"), self._menu_view), (tr("Tools"), self._menu_tools), (tr("Help"), self._menu_help)):
            self.main_menu.add(title, builder)

        if theme.modern:
            self._build_header()
            if self.title_bar is not None:
                self.title_bar.give_back()  # (its header is made to go under Windows' title bar)
        else:
            self._build_toolbar()
        self.main_menu.button = self.menu_button

        # ---- body: sidebar | list + details
        body = self._tk(tk.Frame(root))
        body.grid(row=3, column=0, sticky="nsew")
        body.columnconfigure(2, weight=1)
        body.rowconfigure(0, weight=1)
        self._side_kept = None  # (the sidebar's other form, kept while it's folded or not: see _swap_side)
        self._build_side(body)
        self.paned = ttk.Panedwindow(body, orient="vertical")
        self.shelf = None
        if self.settings.layout == "sections":  # (the list is made all the same: it's what's selected, and what the menus act on)
            self.shelf = Shelf(body, self)
            self.shelf.grid(row=0, column=2, sticky="nsew")
        else:
            self.paned.grid(row=0, column=2, sticky="nsew")
        if theme.modern_layout:
            # The list and the details stand on the backdrop as cards, so no line is needed between them and the
            # sidebar: raised (modern.Card), or flat with a hairline round them (Modernized: raised.Card).
            card = Card if theme.modern else raised.Card
            list_card = card(self.paned, theme, bottom=px(6))
            self._build_list(list_card.inner)
            self.details = card(self.paned, theme, inner_height=px(DETAILS_HEIGHT), top=px(4))
            self._build_details(self.details.inner)
            list_frame = list_card
            self.cards = [list_card, self.details] if theme.modern else []  # their edges light up while downloads run
            if not theme.modern:  # (the sidebar stands on its own panel: a hairline beside it, as in the EG apps)
                self._tk(tk.Frame(body, width=1), "line").grid(row=0, column=1, sticky="ns")
        else:
            self.cards = []
            self._tk(tk.Frame(body, width=1), "line").grid(row=0, column=1, sticky="ns")
            list_frame = self._tk(tk.Frame(self.paned), "surface")
            self._build_list(list_frame)
            self.details = self._tk(tk.Frame(self.paned), "surface")
            self._build_details(self.details)
        self.paned.add(list_frame, weight=4)
        if self.settings.show_details:
            self.paned.add(self.details, weight=0)

        # ---- status bar
        sb = self._tk(tk.Frame(root))
        if self.settings.show_statusbar:
            self._tk(tk.Frame(root, height=1), "line").grid(row=4, column=0, sticky="we")
            sb.grid(row=5, column=0, sticky="we")
        shown = self.settings.status_items
        self.status_left = self._status_label(sb, "")
        self.status_left.pack(side="left", padx=(px(12), 0), pady=px(4))
        # A passing word beside it, for actions that show nothing else (see confirm()).
        self.status_note = self._status_label(sb, "")
        # The version, at the far right; it opens the About page.
        self.status_version = self._status_label(sb, f"{APP_NAME} {VERSION}", clickable=True)
        self.status_version.bind("<Button-1>", lambda e: self.settings_dialog("about"))
        if "version" in shown:
            self.status_version.pack(side="right", padx=(px(6), px(12)))
            self._tk(tk.Frame(sb, width=1), "line").pack(side="right", fill="y", padx=px(6), pady=px(5))
        self.status_server = None
        if BROWSER_EXTENSION:
            self.status_server = self._status_label(sb, "", clickable=True)
            self.status_server.pack(side="right", padx=px(6))
            self.status_server.bind("<Button-1>", lambda e: self.settings_dialog("browser"))
        self.status_queue = self._status_label(sb, "", clickable=True)
        if "queue" in shown:
            self.status_queue.pack(side="right", padx=px(6))
        self.status_queue.bind("<Button-1>", lambda e: self.toggle_queue())
        self.status_limit = self._status_label(sb, "", clickable=True)
        if "limit" in shown:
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
        graph.bind("<Button-1>", lambda e: self.stats_dialog())
        Tooltip(graph, lambda: tr("The last minute, up to {speed}", speed=human_speed(self.speed_graph.top)), theme)

    def _build_side(self, body):
        """The sidebar: its filters with their names, or (collapsed) a narrow strip of their icons."""
        theme, px = self.theme, self.theme.px
        self._tags_shown = self._side_tags()
        folded = self.settings.sidebar_folded
        if theme.modern:
            cats = [(f"cat:{cat}", CATEGORY_GLYPHS.get(cat, "page"), tr(cat)) for cat in categories.names()]
            sections = [(tr("Downloads"), [(key, glyph, tr(text)) for key, glyph, text in FILTERS])]
            if self.settings.sidebar_categories:
                sections.append((tr("Categories"), cats))
            if self.settings.queues:  # (only once there's more than the main queue)
                sections.append((tr("Queues"), [(f"queue:{qid}", "queue", name) for qid, name in self._queue_list()]))
            if self._tags_shown:
                sections.append((tr("Tags"), [(f"tag:{tag}", "tag", tag) for tag in self._tags_shown]))
            side = ModernSidebar(body, theme, self.clock, sections, self.set_filter, reveal=self.reveal, folded=folded,
                                 width=px(ModernSidebar.FOLDED if folded else ModernSidebar.WIDTH))
            side.grid(row=0, column=0, sticky="ns")
            self.side_items = side.items
            if self.filter_key in self.side_items:
                side.select(self.filter_key)
        else:
            side = self._tk(tk.Frame(body, width=px(48 if folded else 206)), "surface")
            side.grid(row=0, column=0, sticky="ns")
            side.pack_propagate(False)
            # Its rows stand in a frame of their own, which can slide in from the edge as it opens (see fold_sidebar).
            inner = side._ds_inner = self._tk(tk.Frame(side), "surface")
            inner.place(x=0, y=0, relwidth=1, relheight=1)
            self._build_sidebar(inner, folded)
            side._ds_slider = inner._ds_slider
        self._side = side
        if not self.settings.show_sidebar:
            side.grid_remove()

    def _side_tags(self) -> list[str]:
        """The sidebar's: the most used ones, in alphabetical order."""
        with self.manager.lock:
            tasks = list(self.manager.tasks)
        return sorted(library.all_tags(tasks)[:library.MOST_TAGS], key=str.casefold)

    def _check_tags(self):
        """The sidebar again, when there's a tag more or less."""
        if self._side_tags() == self._tags_shown:
            return
        body = self._side.master
        kept, self._side_kept = getattr(self, "_side_kept", None), None
        self._drop_side(kept[1] if kept else None)
        self._side.destroy()
        self._tk_widgets = [w for w in self._tk_widgets if w[0].winfo_exists()]
        self._build_side(body)
        self.set_filter(self.filter_key)

    # Everything the toolbar can have: key, icon, caption, action, tooltip.
    def _toolbar_all(self) -> dict[str, tuple]:
        def tip(text, action):
            return f"{text} ({self.keys[action]})" if self.keys.get(action) else text

        items = [
            ("add", "add", tr("Add URL"), self.add_dialog, tip(tr("Add a download"), "add")),
            ("batch", "batch", tr("Batch"), self.batch_dialog, tip(tr("Add many links at once"), "batch")),
            ("grab", "link", tr("Grab"), self.grab_dialog, tip(tr("Grab links from a page"), "grab")),
            ("resume", "play", tr("Resume"), self.resume_selected, tip(tr("Resume the selected downloads"), "resume")),
            ("pause", "pause", tr("Pause"), self.pause_selected, tip(tr("Pause the selected downloads"), "pause")),
            ("remove", "delete", tr("Remove"), self.remove_selected, tip(tr("Remove the selected downloads"), "remove")),
            ("undo", "undo", tr("Undo"), self.undo_remove, tip(tr("Put back what was removed"), "undo")),
            ("queue", "stop", tr("Stop queue"), self.toggle_queue, tr("Start or stop processing the queue")),
            ("pause_all", "pause", tr("Pause all"), self.pause_all, tr("Pause every download")),
            ("resume_all", "play", tr("Resume all"), self.manager.resume_all, tr("Resume every paused or failed download")),
            ("retry", "refresh", tr("Retry failed"), self.retry_failed, tip(tr("Retry all failed downloads"), "retry")),
            ("schedule", "calendar", tr("Scheduler"), lambda: self.settings_dialog("scheduler"),
             tr("Start and stop the queue at set times")),
            ("stats", "chart", tr("Statistics"), self.stats_dialog, tr("How much was downloaded")),
            ("folder", "folder", tr("Folder"), lambda: self._open_dir(self.settings.download_dir),
             tr("Open the download folder")),
            ("settings", "settings", tr("Settings"), self.settings_dialog, tip(tr("Settings"), "settings")),
        ]
        return {item[0]: item for item in items}

    def _toolbar_items(self) -> list:
        """The ones that are shown (None marks a gap between groups)."""
        chosen, every, out = self.settings.toolbar or USUAL_TOOLBAR, self._toolbar_all(), []
        for group in TOOLBAR:
            shown = [every[key] for key in group if key in chosen]
            if shown and out:
                out.append(None)
            out += shown
        return out

    def _columns(self) -> list[str]:
        """The list's columns that are shown."""
        known = [c[0] for c in COLUMNS]
        return [c for c in known if c in (self.settings.columns or USUAL_COLUMNS)]

    def _build_header(self):
        """The modern look's toolbar: buttons and the search box on the aurora header."""
        theme, px, c = self.theme, self.theme.px, self.theme.c
        self.header = header = AuroraHeader(self.root, theme, self.clock, self.reveal, self.settings.toolbar_text)
        header.grid(row=1, column=0, sticky="we")
        self.menu_button = header.add_button("menu", "menu", "", self.open_main_menu, self._menu_tip())
        self.fold_button = header.add_button("fold", self._fold_glyph(), "", self.fold_sidebar, self._fold_tip())
        header.add_separator()
        self.buttons = {}
        for item in self._toolbar_items():
            if item is None:
                header.add_separator()
            else:
                self.buttons[item[0]] = header.add_button(*item, primary=item[0] == "add")
        why = {"resume": self._why_resume, "pause": self._why_pause, "pause_all": self._why_pause_all,
               "remove": tr("Select the downloads to remove first.")}
        for key, reason in why.items():
            if key in self.buttons:
                self.buttons[key].why = reason
        search = tk.Frame(header, bg=c["field"])
        icon = tk.Label(search, text=theme.glyph("search"), font=theme.fonts["icon_small"], bg=c["field"],
                        fg=c["muted"])
        icon.pack(side="left", padx=(0, px(6)))
        self._build_search_entry(search, c["field"])
        self._build_search_ends(search, lambda w, key, option="bg": w.configure(**{option: c[key]}), "field")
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
        self.search_entry.said_as = N_("Search downloads")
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
        """The toolbar (Modernized's and the legacy look's): the ☰ menu and the sidebar's button, the buttons with their
        captions beside their icons, and the search box at the right. (Where there's too little room, the captions go:
        see _fit_toolbar.) On Windows 11 it's the window's title bar too (see chrome.py): the title at its left, and
        the window's buttons at its right."""
        root, px, theme, bar = self.root, self.theme.px, self.theme, self.title_bar
        tb = self._toolbar = self._tk(tk.Frame(root))
        tb.grid(row=1, column=0, sticky="we", padx=px(6), pady=px(4))
        self.buttons: dict[str, ToolButton] = {}
        if bar is not None:
            bar.make_title(tb).pack(side="left", padx=(px(10), px(14)))

        def sep():
            line = self._tk(tk.Frame(tb, width=1), "line")
            line.pack(side="left", fill="y", padx=px(6), pady=px(8))

        self.menu_button = ToolButton(tb, theme, "menu", "", self.open_main_menu, self._menu_tip)
        self.menu_button.pack(side="left", padx=px(1))
        self.fold_button = ToolButton(tb, theme, self._fold_glyph(), "", self.fold_sidebar, self._fold_tip)
        self.fold_button.pack(side="left", padx=px(1))
        sep()
        for item in self._toolbar_items():
            if item is None:
                sep()
            else:
                key, glyph, text, command, tip = item
                b = ToolButton(tb, theme, glyph, text, command, tip, caption=self.settings.toolbar_text)
                b.pack(side="left", padx=px(1))
                self.buttons[key] = b

        if bar is not None:
            bar.make_room(tb).pack(side="right")
        search = self._tk(tk.Frame(tb, highlightthickness=1), "surface2")
        self._tk(search, "border", "highlightbackground")
        self._tk(search, "accent", "highlightcolor")
        search.pack(side="right", padx=(px(8), px(2)))
        self._search_box = search
        icon = self._search_icon = self._tk(tk.Label(search, text=theme.glyph("search"), font=theme.fonts["icon_small"]),
                                            "surface2")
        self._tk(icon, "muted", "fg")
        icon.pack(side="left", padx=(px(8), px(4)))
        self.search_var = tk.StringVar()
        self.search_entry = tk.Entry(search, textvariable=self.search_var, relief="flat", width=26,
                                     font=theme.fonts["base"], borderwidth=0)
        for key, opt in (("surface2", "bg"), ("text", "fg"), ("text", "insertbackground"),
                         ("select", "selectbackground"), ("text", "selectforeground")):
            self._tk(self.search_entry, key, opt)
        self.search_entry.said_as = N_("Search downloads")
        self.search_entry.pack(side="left", ipady=px(5), padx=(0, px(8)))
        self.search_hint = self._tk(tk.Label(search, text=tr("Search downloads"), font=theme.fonts["base"]), "surface2")
        self._tk(self.search_hint, "muted", "fg")
        self.search_hint.bind("<Button-1>", lambda e: self.search_entry.focus_set())
        self._build_search_ends(search, lambda w, key, option="bg": self._tk(w, key, option), "surface2")
        self._place_search_hint()
        self.search_var.trace_add("write", lambda *a: (self._place_search_hint(), self.refresh()))
        self.search_entry.bind("<FocusIn>", lambda e: (self._place_search_hint(glide=True), self._light_search(True)))
        self.search_entry.bind("<FocusOut>", lambda e: (self._place_search_hint(glide=True), self._light_search(False)))
        self.search_entry.bind("<Escape>", lambda e: (self.search_var.set(""), self.tree.focus_set()))
        tb.bind("<Configure>", lambda e: self._fit_toolbar(e.width))

        line = self._tk(tk.Frame(root, height=1), "line")
        line.grid(row=2, column=0, sticky="we")
        if bar is not None:
            bar.take(tb, line, [self.menu_button, self.fold_button, *self.buttons.values(), search])

    def _light_search(self, on: bool) -> None:
        """The search box lights while it's typed in: its edge and its icon fade to the accent colour (and back)."""
        c, clock = self.theme.c, self.clock
        parts = {(self._search_box, "highlightbackground"): c["accent"] if on else c["border"],
                 (self._search_icon, "fg"): c["accent"] if on else c["muted"]}
        try:
            starts = {key: str(key[0].cget(key[1])) for key in parts}
        except tk.TclError:
            return
        if not clock.enabled:
            for (part, option), colour in parts.items():
                part.configure(**{option: colour})
            return

        def step(t: float) -> None:
            for (part, option), colour in parts.items():
                if starts[(part, option)].startswith("#"):
                    part.configure(**{option: fx.mix(starts[(part, option)], colour, t)})

        def done() -> None:
            for (part, option), colour in parts.items():
                part.configure(**{option: colour})

        clock.tween((self, "search light"), motion.FAST if on else motion.NORMAL, step, done, ease=motion.enter)

    def _fit_toolbar(self, width: int) -> None:
        """The legacy look: the captions go where they don't fit (all but the main button's first), as in the modern
        look's toolbar (see modern.AuroraHeader.layout); the tooltips still name the buttons."""
        if width <= 1 or not self.buttons:
            return
        px = self.theme.px
        fixed = sum(b.winfo_reqwidth() + 2 * px(1) for b in (self.menu_button, self.fold_button))
        fixed += self._search_box.winfo_reqwidth() + px(10) + (sum(1 for i in self._toolbar_items() if i is None) + 1) * (
            1 + 2 * px(6)) + 2 * px(6)
        bar = self.title_bar
        if bar is not None and bar.title is not None and bar.room is not None:  # (the title, and the window's buttons)
            fixed += bar.title.winfo_reqwidth() + px(24) + bar.room.winfo_reqwidth()

        def need(level: int) -> int:
            total = fixed
            for key, b in self.buttons.items():
                shown = b.has_caption and (level == 0 or (level == 1 and key == "add"))
                total += b.icon.winfo_reqwidth() + 2 * px(10) + 2 * px(1) + (
                    b.caption.winfo_reqwidth() + px(12) - px(4) if shown else 0)
            return total

        level = next((n for n in (0, 1) if need(n) <= width), 2)
        for key, b in self.buttons.items():
            b.show_caption(level == 0 or (level == 1 and key == "add"))

    def _build_search_ends(self, box, paint, bg: str) -> None:
        """At the search box's right end: a button that clears it while something's typed, and otherwise (while it
        isn't being typed in) its shortcut, Ctrl+F. `paint(widget, colour key, option)` colours a part."""
        theme, px = self.theme, self.theme.px
        self.search_clear = tk.Label(box, text=theme.glyph("clear"), font=theme.fonts["icon_tiny"], cursor="hand2",
                                     padx=px(6), pady=px(4))
        self.search_clear.said_as = N_("Clear the search")
        paint(self.search_clear, bg)
        paint(self.search_clear, "muted", "fg")
        Tooltip(self.search_clear, tr("Clear the search") + " (Esc)", theme)
        self.search_clear.bind("<Button-1>", lambda e: (self.search_var.set(""), self.search_entry.focus_set()))
        self.search_clear.bind("<Enter>", lambda e: self.search_clear.configure(fg=theme.c["text"]))
        self.search_clear.bind("<Leave>", lambda e: self.search_clear.configure(fg=theme.c["muted"]))
        self.search_keys = tk.Label(box, text=self.keys.get("search", ""), font=theme.fonts["small"], padx=px(4))
        paint(self.search_keys, bg)
        paint(self.search_keys, "muted", "fg")  # (text, so 4.5:1 on the field: the faint grey isn't)
        self.search_keys.bind("<Button-1>", lambda e: self.search_entry.focus_set())
        # The box keeps its width: the shortcut fades while it's typed in (it isn't taken away), and the clear button
        # takes the shortcut's room (a wider place to click, too).
        self._clear_pad = 0
        extra = self.search_keys.winfo_reqwidth() - self.search_clear.winfo_reqwidth()
        if self.search_keys.cget("text") and extra > 0:
            self.search_clear.configure(padx=px(6) + extra // 2)
            self._clear_pad = extra % 2
        self._search_end = None
        self._place_search_hint()

    def _status_label(self, parent, text, clickable=False):
        label = self._tk(tk.Label(parent, text=text, font=self.theme.fonts["small"],
                                  cursor="hand2" if clickable else ""))
        self._tk(label, "muted", "fg")
        if clickable:
            label.bind("<Enter>", lambda e: label.configure(fg=self.theme.c["text"]))
            label.bind("<Leave>", lambda e: label.configure(fg=self.theme.c["muted"]))
        return label

    def _show_search_hint(self, shown: bool, glide: bool) -> None:
        """"Search downloads", in the box while it's empty and not typed in. As the box is clicked into, it fades out
        sliding a little to the right, out of the way, and the shortcut at the box's end fades with it; they come back
        the same way."""
        hint, clock, muted = self.search_hint, self.clock, self.theme.c["muted"]
        keys = self.search_keys if "_search_end" in self.__dict__ else None  # (the box's ends: made after the hint)
        was = self.__dict__.get("_hint_shown")
        if was == shown:
            return
        self._hint_shown = shown
        clock.stop((self, "search hint"))
        far = self.theme.px(8)
        try:
            bg, keys_bg = str(hint.cget("bg")), str(keys.cget("bg")) if keys is not None else ""
        except tk.TclError:
            return
        if not glide or was is None or not clock.enabled or not bg.startswith("#"):
            hint.configure(fg=muted)
            if keys is not None:
                keys.configure(fg=muted if shown else keys_bg)
            if shown:
                hint.place(in_=self.search_entry, x=0, rely=0.5, anchor="w")
            else:
                hint.place_forget()
            return
        if shown:
            hint.configure(fg=bg)
            hint.place(in_=self.search_entry, x=far, rely=0.5, anchor="w")

        def step(t: float) -> None:
            k = t if shown else 1 - t  # (how much of it shows)
            hint.place_configure(x=round(far * (1 - k)))
            hint.configure(fg=fx.mix(bg, muted, k))
            if keys is not None and keys_bg.startswith("#"):
                keys.configure(fg=fx.mix(keys_bg, muted, k))

        def done() -> None:
            hint.configure(fg=muted)
            if keys is not None:
                keys.configure(fg=muted if shown else keys_bg)
            if shown:
                hint.place_configure(x=0)
            else:
                hint.place_forget()

        clock.tween((self, "search hint"), motion.NORMAL if shown else motion.FAST, step, done, ease=motion.enter)

    def _place_search_hint(self, glide: bool = False):
        typed, focused = bool(self.search_var.get()), self.root.focus_get() is self.search_entry
        if not hasattr(self, "_search_end"):
            self._show_search_hint(not (typed or focused), glide and not typed)
            return  # (the ends aren't made yet)
        end = self.search_clear if typed else self.search_keys if self.search_keys.cget("text") else None
        if end is not self._search_end:
            if self._search_end is not None:
                self._search_end.pack_forget()
            if end is not None:
                pad = self._clear_pad if end is self.search_clear else 0
                end.pack(side="right", before=self.search_entry, padx=(0, self.theme.px(4) + pad))
            self._search_end = end
        self._show_search_hint(not (typed or focused), glide and not typed)

    def _build_sidebar(self, side, folded: bool = False):
        """The legacy look's. Folded: the icons alone, with a short line between the sections where their headings
        were."""
        px = self.theme.px
        self.side_items: dict[str, SidebarItem] = {}
        self._side_headings: list[tk.Label] = []

        def section(text):
            font = self.theme.fonts["small_bold"]
            if folded:  # (the same height as a heading, so the icons are where they were)
                gap = self._tk(tk.Frame(side, height=font.metrics("linespace")), "surface")
                if self.side_items:
                    self._tk(tk.Frame(gap, height=1), "line").place(relx=0, rely=0.5, relwidth=1, anchor="w")
                gap.pack(fill="x", padx=px(12), pady=(px(14), px(4)))
                return
            label = self._tk(tk.Label(side, text=text, font=font, anchor="w"), "surface")
            self._tk(label, "muted", "fg")
            self._side_headings.append(label)
            label.pack(fill="x", padx=px(16), pady=(px(14), px(4)))

        def add(key, glyph, text):
            item = SidebarItem(side, self.theme, key, glyph, text, self.set_filter, folded=folded)
            item.pack(fill="x")
            self.side_items[key] = item

        section(tr("Downloads"))
        for key, glyph, text in FILTERS:
            add(key, glyph, tr(text))
        if self.settings.sidebar_categories:
            section(tr("Categories"))
            for cat in categories.names():
                add(f"cat:{cat}", CATEGORY_GLYPHS.get(cat, "page"), tr(cat))
        if self.settings.queues:
            section(tr("Queues"))
            for qid, name in self._queue_list():
                add(f"queue:{qid}", "queue", name)
        if self._tags_shown:
            section(tr("Tags"))
            for tag in self._tags_shown:
                add(f"tag:{tag}", "tag", tag)
        if self.filter_key in self.side_items:
            self.side_items[self.filter_key].set_selected(True)
        side._ds_slider = side_slider(side, self.theme, self.side_items)
        side._ds_slider.show(self.filter_key)

    def _queue_list(self) -> list[tuple[str, str]]:
        """Every queue, main first: [(id, name)]."""
        return [("", tr("Main queue"))] + [(q["id"], q["name"]) for q in self.settings.queues]

    def _build_list(self, frame):
        px = self.theme.px
        frame.rowconfigure(0, weight=1)
        frame.columnconfigure(0, weight=1)
        cols = [c[0] for c in COLUMNS]
        self.tree = ttk.Treeview(frame, columns=cols, displaycolumns=self._columns(), show="tree headings",
                                 selectmode="extended", height=4)
        self.tree.said_as = N_("Downloads")
        prefix, zoom = self._width_prefix, self.theme.access.zoom
        widths = {k: round(v * zoom) for k, v in (self.settings.column_widths or {}).items()
                  if isinstance(v, (int, float))}
        self.tree.heading("#0", text=tr("Name"), anchor="w", command=lambda: self.sort_by("name"))
        self.tree.column("#0", width=widths.get(prefix + "#0", px(300)), minwidth=px(160), stretch=True, anchor="w")
        for key, heading, width, anchor, stretch in COLUMNS:
            if self.theme.modern_layout:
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
        if self.theme.modern_layout:
            # Rows light up under the pointer, and selected ones are marked (the modern look's).
            self.tree.bind("<<TreeviewSelect>>", lambda e: (self._set_hover_row(self._hover_row, force=True),
                                                            self._mark_selected(),
                                                            self.update_details(force=True)))
            self.tree.bind("<Motion>", lambda e: self._set_hover_row(self.tree.identify_row(e.y) or None))
            self.tree.bind("<Leave>", lambda e: self._set_hover_row(None))
        else:
            self.tree.bind("<<TreeviewSelect>>", lambda e: self.update_details(force=True))
        self.tree.bind("<Double-1>", self._on_double_click)
        self.tree.bind("<Button-3>", self._context_menu)
        self._bind_tree_keys()
        RowDrag(self.tree, self.theme, self._why_fixed_order, self._rows_dropped)

        # An empty list says what's missing and what to do about it, with a button that does it. (In the modern look and
        # Modernized, under the logo, faded.)
        self.empty_box = self._tk(tk.Frame(frame), "surface")
        if self.theme.modern_layout:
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
        shown = self._columns()
        for spare in SPARE_COLUMNS:
            need = px(160) + px(150 if "status" in shown else 0) + sum(tree.column(c, "width") for c in shown if c != "status")
            if need <= width:
                break
            if spare in shown:
                shown.remove(spare)
        wide = sum(tree.column(c, "width") for c in ["#0", *shown])
        if list(map(str, tree.cget("displaycolumns"))) != shown or wide > width + 2:
            tree.configure(displaycolumns=shown)
            # The name and the status share what's left (ttk doesn't work it out again for other columns).
            left = width - sum(tree.column(c, "width") for c in shown if c != "status")
            status = max(px(150), round(left * 0.45)) if "status" in shown else 0
            if status:
                tree.column("status", width=status)
            tree.column("#0", width=max(px(160), left - status))

    @property
    def _width_prefix(self) -> str:
        """Each look remembers its own column widths (their type differs): the legacy look's under plain names.
        They're kept as they'd be at the usual size of text."""
        return "modern:" if self.theme.modern_layout else ""  # (Modernized has the modern look's)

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
        if self.theme.modern_layout:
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
        d.configure(height=px(DETAILS_HEIGHT if theme.modern_layout else 236))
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
        self._details_art = quiet_logo(self.root, theme, px(40)) if theme.modern_layout else None
        self._d_buttons = btns
        self._d_status_full = ""
        Tooltip(self.d_status, lambda: self._d_status_full if self.d_status.cget("text") != self._d_status_full else "",
                theme)
        self._details_widgets = [self.d_icon, self.d_title, self.d_status, btns, bar, self.d_stats, seg_label,
                                 self.d_segments, info]

    # ================================================================== menus

    def _menu_file(self, m: PopupMenu):
        m.add_command(label=tr("Add download…"), accelerator=self.keys["add"], command=self.add_dialog)
        m.add_command(label=tr("Add several downloads…"), accelerator=self.keys["batch"], command=self.batch_dialog)
        m.add_command(label=tr("Grab links from a page…"), accelerator=self.keys["grab"], command=self.grab_dialog)
        m.add_separator()
        m.add_command(label=tr("Import links from a text file…"), command=self.import_links)
        m.add_command(label=tr("Open a Metalink file…"), command=self.open_metalink)
        m.add_command(label=tr("Export links…"), command=self.export_links)
        m.add_separator()
        m.add_command(label=tr("Back up settings and downloads…"), command=self.back_up)
        m.add_command(label=tr("Restore a backup…"), command=self.restore)
        m.add_separator()
        m.add_command(label=tr("Open the download folder"), command=lambda: self._open_dir(self.settings.download_dir))
        if winapi.IS_WINDOWS:
            m.add_command(label=tr("Add a shortcut to the desktop"), command=self.add_desktop_shortcut)
        m.add_separator()
        m.add_command(label=tr("Quit"), accelerator=self.keys["quit"], command=self.on_close)

    def _menu_downloads(self, m: PopupMenu):
        tasks = self.selected_tasks()
        has = "normal" if tasks else "disabled"
        m.add_command(label=tr("Resume"), accelerator=self.keys["resume"], command=self.resume_selected, state=has)
        m.add_command(label=tr("Pause"), accelerator=self.keys["pause"], command=self.pause_selected, state=has)
        m.add_command(label=tr("Download again from the start"), command=self.redownload_selected, state=has)
        m.add_command(label=tr("Start at a set time…"), command=self.start_selected_later,
                      state="normal" if self._can_start_later(tasks) else "disabled")
        m.add_separator()
        m.add_command(label=tr("Resume all"), command=self.manager.resume_all)
        m.add_command(label=tr("Pause all"), command=self.pause_all)
        m.add_command(label=tr("Retry all failed"), accelerator=self.keys["retry"], command=self.retry_failed,
                      state="normal" if self.manager.counts()["failed"] else "disabled")
        if self.settings.queues:
            m.add_cascade(label=tr("Start or stop a queue"), menu=self._queues_menu(m))
            if tasks:
                m.add_cascade(label=tr("Move to queue"), menu=self._move_to_queue_menu(m))
        else:
            m.add_command(label=tr("Stop the queue") if self.manager.queue_running else tr("Start the queue"),
                          command=self.toggle_queue)
        m.add_separator()
        m.add_command(label=tr("Remove from list"), accelerator=self.keys["remove"], command=self.remove_selected, state=has)
        m.add_command(label=tr("Remove and delete files"), accelerator=self.keys["delete"],
                      command=lambda: self.remove_selected(delete_files=True), state=has)
        m.add_command(label=tr("Clear completed from list"), command=self.clear_completed)
        m.add_command(label=self._undo_label(), accelerator=self.keys["undo"], command=self.undo_remove,
                      state="normal" if self.manager.removed else "disabled")
        m.add_separator()
        m.add_command(label=tr("Select all"), accelerator=self.keys["select_all"], command=self.select_all)
        m.add_command(label=tr("Check MD5 / SHA-256…"), accelerator=self.keys["hash"], command=self.hashes_selected,
                      state="normal" if len(tasks) == 1 and tasks[0].status == Status.COMPLETED else "disabled")
        m.add_command(label=tr("Change them…") if len(tasks) > 1 else tr("Properties"), accelerator=self.keys["properties"],
                      command=self.properties_selected, state=has)

    def _filter_menu(self, master) -> PopupMenu:
        """What the sidebar has, for the keyboard."""
        menu = self.theme.make_menu(master)
        self._filter_var = tk.StringVar(value=self.filter_key)
        groups = [[(key, tr(text)) for key, _, text in FILTERS], [(f"cat:{c}", tr(c)) for c in categories.names()]]
        if self.settings.queues:
            groups.append([(f"queue:{qid}", name) for qid, name in self._queue_list()])
        if self._tags_shown:
            groups.append([(f"tag:{tag}", tag) for tag in self._tags_shown])
        for n, group in enumerate(groups):
            if n:
                menu.add_separator()
            for key, label in group:
                menu.add_radiobutton(label=label, value=key, variable=self._filter_var, command=lambda k=key: self.set_filter(k))
        return menu

    def _menu_view(self, m: PopupMenu):
        m.add_cascade(label=tr("Only"), menu=self._filter_menu(m))
        self._layout_var = tk.StringVar(value=self.settings.layout)
        shown = self.theme.make_menu(m)
        for key, label in (("sections", N_("Sections")), ("list", N_("A list with columns"))):
            shown.add_radiobutton(label=tr(label), value=key, variable=self._layout_var, command=lambda k=key: self.set_layout(layout=k))
        m.add_cascade(label=tr("Show downloads as"), menu=shown)
        self._details_var = tk.BooleanVar(value=self.settings.show_details)
        m.add_checkbutton(label=tr("Details pane"), variable=self._details_var, command=self.toggle_details,
                          state="normal" if self.shelf is None else "disabled")
        self._drop_var = tk.BooleanVar(value=self.settings.drop_window)
        m.add_checkbutton(label=tr("Drop window"), variable=self._drop_var,
                          command=lambda: self.set_drop_window(self._drop_var.get()))
        s = self.settings
        self._side_var, self._sbar_var = tk.BooleanVar(value=s.show_sidebar), tk.BooleanVar(value=s.show_statusbar)
        m.add_checkbutton(label=tr("Sidebar"), variable=self._side_var,
                          command=lambda: (self.set_layout(show_sidebar=self._side_var.get()), self._show_fold_state()))
        self._fold_var = tk.BooleanVar(value=s.sidebar_folded)
        m.add_checkbutton(label=tr("Collapse the sidebar"), variable=self._fold_var, accelerator=self.keys.get("sidebar", ""),
                          command=lambda: self.fold_sidebar(self._fold_var.get()),
                          state="normal" if s.show_sidebar else "disabled")
        m.add_checkbutton(label=tr("Status bar"), variable=self._sbar_var,
                          command=lambda: self.set_layout(show_statusbar=self._sbar_var.get()))
        m.add_cascade(label=tr("Columns"), menu=self._columns_menu(m), state="normal" if self.shelf is None else "disabled")
        show = self.theme.make_menu(m)
        self._filter_var = tk.StringVar(value=self.filter_key)
        for key, _, label in FILTERS:
            show.add_radiobutton(label=tr(label), value=key, variable=self._filter_var, command=lambda k=key: self.set_filter(k))
        m.add_cascade(label=tr("Show"), menu=show)
        m.add_command(label=tr("Customize the window…"), command=lambda: self.settings_dialog("window"))
        m.add_separator()
        theme = self.theme.make_menu(m)
        self._look_var = tk.StringVar(value=self.settings.look)
        for look, name in ((k, LOOK_NAMES[k]) for k in config.looks()):  # (the modern look only while it isn't retired: see config.MODERN_LOOK)
            theme.add_radiobutton(label=tr(name), value=look, variable=self._look_var,
                                  command=lambda k=look: self.set_look(k))
        theme.add_separator()
        self._theme_var = tk.StringVar(value=self.settings.theme)
        for name, label in (("dark", N_("Dark")), ("light", N_("Light")), ("system", N_("Same as Windows"))):
            theme.add_radiobutton(label=tr(label), value=name, variable=self._theme_var,
                                  command=lambda n=name: self.set_theme(n))
        if config.MODERN_LOOK:  # (the modern look's own)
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
        m.add_command(label=tr("History…"), accelerator=self.keys["history"], command=self.history_dialog)
        m.add_command(label=tr("Queues…"), command=self.queues_dialog)
        m.add_command(label=tr("Feeds…"), command=self.feeds_dialog)
        m.add_separator()
        m.add_command(label=tr("Settings…"), accelerator=self.keys["settings"], command=self.settings_dialog)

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

    def _columns_menu(self, master) -> PopupMenu:
        menu = self.theme.make_menu(master)
        shown, self._column_vars = self._columns(), {}
        for key, label, *_ in COLUMNS:
            self._column_vars[key] = var = tk.BooleanVar(value=key in shown)
            menu.add_checkbutton(label=tr(label), variable=var, command=self._columns_chosen)
        menu.add_separator()
        menu.add_command(label=tr("The usual columns"), command=lambda: self.set_layout(columns=[]))
        return menu

    def _columns_chosen(self):
        chosen = [key for key, var in self._column_vars.items() if var.get()]
        self.set_layout(columns=[] if chosen == USUAL_COLUMNS else chosen or ["status"])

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

    def _priority_menu(self, master) -> PopupMenu:
        menu = self.theme.make_menu(master)
        tasks = self.selected_tasks()
        self._priority_var = tk.StringVar(value=str(tasks[0].priority) if len({t.priority for t in tasks}) == 1 else "")
        for value, label in PRIORITIES.items():
            menu.add_radiobutton(label=tr(label), value=str(value), variable=self._priority_var,
                                 command=lambda v=value: (self.manager.set_priority(self.selected_tasks(), v), self.refresh()))
        return menu

    def _tags_menu(self, master) -> PopupMenu:
        menu = self.theme.make_menu(master)
        tasks = self.selected_tasks()
        self._tag_vars = {}
        for tag in library.all_tags(list(self.manager.tasks))[:library.MOST_TAGS]:
            self._tag_vars[tag] = var = tk.BooleanVar(value=all(tag in t.tags for t in tasks))
            menu.add_checkbutton(label=tag, variable=var, command=lambda tag=tag, var=var: self.tag_selected(tag, var.get()))
        if self._tag_vars:
            menu.add_separator()
        menu.add_command(label=tr("New tag…"), command=self.new_tag)
        return menu

    def tag_selected(self, tag: str, on: bool):
        for t in self.selected_tasks():
            t.tags = library.tags_in(", ".join([*t.tags, tag])) if on else [x for x in t.tags if x != tag]
        self.manager.mark_dirty()
        self._row_cache.clear()
        self.refresh()

    def new_tag(self):
        tasks = self.selected_tasks()
        tags = library.TagDialog(self, tasks).show() if tasks else None
        if tags is None:
            return
        for t in tasks:
            t.tags = tags if len(tasks) == 1 else library.tags_in(", ".join([*t.tags, *tags]))
        self.manager.mark_dirty()
        self._row_cache.clear()
        self.refresh()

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
        if self.tree.identify_region(event.x, event.y) in ("heading", "separator"):
            self._columns_menu(self.root).popup(event.x_root, event.y_root)
            return
        iid = self.tree.identify_row(event.y)
        if iid and iid not in self.tree.selection():
            self.tree.selection_set(iid)
        self.task_menu(event.x_root, event.y_root)

    def task_menu(self, x_root: int, y_root: int):
        """The menu of what's selected (or of the list, with nothing selected)."""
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
            m.add_command(label=tr("Open"), accelerator=self.keys["open"], command=self.open_selected, state=st(can_open))
            if any(x.category in PREVIEWABLE and x.status != Status.COMPLETED for x in tasks):
                m.add_command(label=tr("Preview"), command=self.preview_selected, state=st(one and t.can_preview()))
                self._in_order_var = tk.BooleanVar(value=all(x.sequential for x in tasks))
                m.add_checkbutton(label=tr("Download in order (for previewing)"), variable=self._in_order_var,
                                  command=lambda: self.manager.set_sequential(self.selected_tasks(),
                                                                              self._in_order_var.get()))
            m.add_command(label=tr("Show in folder"), command=self.open_folder_selected, state=st(one))
            m.add_command(label=tr("Check MD5 / SHA-256…"), accelerator=self.keys["hash"], command=self.hashes_selected,
                          state=st(can_open))
            m.add_separator()
            m.add_command(label=tr("Resume"), accelerator=self.keys["resume"], command=self.resume_selected,
                          state=st(any(self._can_resume(x) for x in tasks)))
            m.add_command(label=tr("Pause"), accelerator=self.keys["pause"], command=self.pause_selected,
                          state=st(any(self._can_pause(x) for x in tasks)))
            m.add_command(label=tr("Download again from the start"), command=self.redownload_selected)
            m.add_command(label=tr("Start at a set time…"), command=self.start_selected_later, state=st(self._can_start_later(tasks)))
            m.add_separator()
            m.add_command(label=tr("Copy address"), accelerator=self.keys["copy"], command=self.copy_url)
            m.add_command(label=tr("Open its page in the browser"), command=lambda: self.open_in_browser(t),
                          state=st(one and bool(self.browser_address(t))))
            m.add_command(label=tr("Refresh address…"), command=lambda: PropertiesDialog(self, t), state=st(one))
            m.add_separator()
            move = self.theme.make_menu(m)
            move.add_command(label=tr("To the top"), command=lambda: self.move_selected("top"))
            move.add_command(label=tr("Up"), accelerator=self.keys["up"], command=lambda: self.move_selected("up"))
            move.add_command(label=tr("Down"), accelerator=self.keys["down"], command=lambda: self.move_selected("down"))
            move.add_command(label=tr("To the bottom"), command=lambda: self.move_selected("bottom"))
            m.add_cascade(label=tr("Move in queue"), menu=move)
            m.add_cascade(label=tr("Priority"), menu=self._priority_menu(m))
            m.add_cascade(label=tr("Tags"), menu=self._tags_menu(m))
            if self.settings.queues:
                m.add_cascade(label=tr("Move to queue"), menu=self._move_to_queue_menu(m))
            m.add_separator()
            m.add_command(label=tr("Remove from list"), accelerator=self.keys["remove"], command=self.remove_selected)
            m.add_command(label=tr("Remove and delete files"), accelerator=self.keys["delete"],
                          command=lambda: self.remove_selected(delete_files=True))
            m.add_separator()
            m.add_command(label=tr("Properties") if one else tr("Change them…"), accelerator=self.keys["properties"],
                          command=self.properties_selected)
        m.popup(x_root, y_root)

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
        actions = {
            "add": lambda: show("add", self.add_dialog), "batch": lambda: show("batch", self.batch_dialog),
            "grab": lambda: show("grab", self.grab_dialog), "quit": self.on_close, "search": self._find,
            "settings": lambda: show("settings", self.settings_dialog),
            "resume": lambda: show("resume", self.resume_selected), "pause": lambda: show("pause", self.pause_selected),
            "remove": lambda: show("remove", self.remove_selected), "retry": lambda: show("retry", self.retry_failed),
            "delete": lambda: show("remove", lambda: self.remove_selected(delete_files=True)),
            "undo": lambda: show("undo", self.undo_remove), "select_all": self.select_all, "copy": self.copy_url,
            "hash": self.hashes_selected, "history": self.history_dialog, "paste": self.add_from_clipboard,
            "up": lambda: self.move_selected("up"), "down": lambda: self.move_selected("down"),
            "sidebar": lambda: show("fold", self.fold_sidebar),
        }
        for sequence in self._bound:
            r.unbind(sequence)
        self._bound = []
        for action, run in actions.items():
            if self.keys.get(action):
                sequence = keymap.sequence(self.keys[action])
                r.bind(sequence, (lambda e, run=run: (run(), "break")[1]) if action in keymap.ANYWHERE else guard(run))
                self._bound.append(sequence)
        r.bind("<Escape>", lambda e: self.toasts.close_all(at_once=False))

    def _bind_tree_keys(self):
        """(Open and Properties are the list's own keys.)"""
        for sequence in getattr(self.tree, "_own_keys", ()):
            self.tree.unbind(sequence)
        self.tree._own_keys = []
        for action, run in (("open", self.open_selected), ("properties", self.properties_selected)):
            if self.keys.get(action):
                sequence = keymap.sequence(self.keys[action])
                self.tree.bind(sequence, lambda e, run=run: (run(), "break")[1])
                self.tree._own_keys.append(sequence)
                if self.shelf is not None:
                    self.shelf.canvas.bind(sequence, lambda e, run=run: (run(), "break")[1])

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

    def _menu_tip(self) -> str:
        return tr("Menu") + " (F10)"

    def _menu_anchor(self) -> tuple[int, int, int]:
        """Where the ☰ menu opens: under its button, lined up with its left edge."""
        px, b = self.theme.px, self.menu_button
        if self.header is not None and self.header.winfo_exists():
            x0, y0, _, y1 = b.box
            left, top = self.header.winfo_rootx() + x0, self.header.winfo_rooty()
            return left, top + y1 + px(4), top + y0
        return b.winfo_rootx(), b.winfo_rooty() + b.winfo_height() + px(2), b.winfo_rooty()

    def open_main_menu(self):
        self.main_menu.post()

    def _fold_glyph(self) -> str:
        return "unfold" if self.settings.sidebar_folded and self.settings.show_sidebar else "fold"

    def _fold_tip(self) -> str:
        key = self.keys.get("sidebar")
        text = tr("Expand the sidebar") if self.settings.sidebar_folded or not self.settings.show_sidebar else \
            tr("Collapse the sidebar")
        return f"{text} ({key})" if key else text

    def fold_sidebar(self, folded: bool | None = None):
        """Collapse the sidebar to a narrow strip of its icons, or expand it again (its button, F9, the View menu). The
        names fade out before it narrows, and fade in after it widens. (It isn't narrowed bit by bit: the page beside it
        would be laid out again at every step, which is too slow to look smooth.)"""
        s = self.settings
        if not s.show_sidebar:  # hidden altogether: its button brings it back, expanded
            s.sidebar_folded = False
            self.set_layout(show_sidebar=True)
            self._show_fold_state()
            return
        folded = not s.sidebar_folded if folded is None else bool(folded)
        if folded == s.sidebar_folded:
            return
        s.sidebar_folded = folded
        self._save_settings()
        self._show_fold_state()
        key = (self, "fold")

        def shown(t):
            if self._side.winfo_exists():
                if isinstance(self._side, ModernSidebar):
                    self._side.set_shown(t)
                else:
                    for item in self.side_items.values():
                        item.set_shown(t)
                    for label in self._side_headings:
                        label.configure(fg=fx.mix(self.theme.c["surface"], self.theme.c["muted"], t))

        def swap():
            self._swap_side(folded)
            if not folded and self.clock.enabled:  # (Keyrondo's panel: in from its edge, as its names fade in)
                shown(0.0)
                self.clock.tween(key, motion.NORMAL, lambda t: shown(motion.enter(t)), ease=fx.linear)
                inner = getattr(self._side, "_ds_inner", None)
                if inner is not None:
                    edge = -self.theme.px(24)
                    inner.place_configure(x=edge)
                    self.clock.tween((self, "slide"), motion.NORMAL,
                                     lambda t: inner.place_configure(x=round(edge * (1 - motion.enter(t)))),
                                     lambda: inner.winfo_exists() and inner.place_configure(x=0), ease=fx.linear)

        if folded and self.clock.enabled:
            self.clock.tween(key, fx.FAST, lambda t: shown(1 - t), swap, ease=fx.linear)
        else:
            self.clock.stop(key)
            swap()

    def _side_kind(self, folded: bool) -> tuple:
        """What a form of the sidebar was built for: when that's still so, it can be shown again as it is."""
        return (folded, tuple(self._tags_shown), self.settings.sidebar_categories, tuple(self._queue_list()))

    def _swap_side(self, folded: bool) -> None:
        """The sidebar's other form (its names, or its icons alone). The one it had is kept, hidden, for going back: built
        again each time, it took longer than the fold itself (Tk's windows are slow to make and to destroy)."""
        body = self._side.master
        if isinstance(self._side, ModernSidebar):  # (the retired look's own: made again)
            self._side.destroy()
            self._tk_widgets = [w for w in self._tk_widgets if w[0].winfo_exists()]
            self._build_side(body)
            self.set_filter(self.filter_key)
            return
        was = (self._side_kind(not folded), self._side, self.side_items, self._side_headings)
        kept, self._side_kept = getattr(self, "_side_kept", None), None
        self._side.grid_remove()
        if kept is not None and kept[0] == self._side_kind(folded) and kept[1].winfo_exists():
            _, self._side, self.side_items, self._side_headings = kept
            self._side.grid()
            slider = getattr(self._side, "_ds_slider", None)
            if slider is not None:  # (where it was when this form was put away is no guide)
                slider.show(self.filter_key, glide=False)
            self._update_sidebar()
        else:
            if kept is not None:
                self._drop_side(kept[1])
            self._build_side(body)
        self._side_kept = was
        self.set_filter(self.filter_key)

    def _drop_side(self, side) -> None:
        """A form of the sidebar that won't be wanted again."""
        if side is not None and side.winfo_exists():
            side.destroy()
        self._tk_widgets = [w for w in self._tk_widgets if w[0].winfo_exists()]

    def _show_fold_state(self):
        """The sidebar's button: what it does now."""
        b = getattr(self, "fold_button", None)
        if b is None:
            return
        b.set_glyph(self._fold_glyph())
        if hasattr(b, "tip"):
            b.tip = self._fold_tip()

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
        if key.startswith("tag:"):
            return key[4:] in t.tags
        return True

    def visible_tasks(self) -> list[DownloadTask]:
        with self.manager.lock:
            tasks = list(self.manager.tasks)
        q = self.search_var.get().strip().lower()
        out = [t for t in tasks if self._matches(t, self.filter_key)
               and (not q or q in t.filename.lower() or q in t.url.lower() or q in t.note.lower()
                    or any(q in tag.lower() for tag in t.tags))]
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
                "finished": lambda t: t.completed_at or 0.0,
                "site": lambda t: (t.site, t.filename.lower()),
                "category": lambda t: (t.category, t.filename.lower()),
                "queue": lambda t: (self.manager.queue_name(self.manager.queue_of(t)).lower(), t.filename.lower()),
                "folder": lambda t: (t.folder.lower(), t.filename.lower()),
                "priority": lambda t: (-t.priority, t.filename.lower()),
                "tags": lambda t: (not t.tags, ", ".join(t.tags).casefold(), t.filename.lower()),
                "note": lambda t: (not t.note, t.note.casefold(), t.filename.lower()),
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
            if t.start_at:
                return tr("Starts {when}", when=self._when(t.start_at))
            if t.force_start:
                return tr("Starting…")
            if self.manager.hold:
                return tr("Waiting · metered connection") if self.manager.hold == "metered" else tr("Waiting · low battery")
            if t.wanted:
                return tr("Waiting for room")
            if not self.manager.queue_running:
                return tr("Queued · queue stopped")
            return tr("Queued")
        if s == Status.PAUSED:
            if t.downloaded and t.resumable is False:
                return tr("Paused · will restart (no resume)")
            return tr("Paused")
        if s == Status.COMPLETED:
            if t.archive_ok is False:
                return tr("Completed · the archive is damaged")
            return tr("Completed · checksum OK") if t.checksum_ok else tr("Completed")
        if s == Status.FAILED:
            at = self.manager.retries_at(t)
            if at and t.error:
                return tr("Failed · {error} · tries again {when}", error=i18n.auto(t.error), when=self._when(at))
            return tr("Failed · {error}", error=i18n.auto(t.error)) if t.error else tr("Failed")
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
        category, queue_name = t.category, self.manager.queue_name(self.manager.queue_of(t))
        priority = PRIORITIES[t.priority]
        values = (
            size,
            self._progress_text(t),
            human_speed(t.speed) if running else "",
            human_duration(t.eta) if running else "",
            status,
            self._when(t.created),
            self._when(t.completed_at) if t.completed_at else "",
            t.site,
            tr(category),
            tr(queue_name),
            t.folder,
            tr(priority) if t.priority else "",
            ", ".join(t.tags),
            " ".join(t.note.split())[:200],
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
        if self.shelf is not None:
            self.shelf.refresh(tasks, None if tasks else self._empty_state())
        self._update_sidebar()
        self._update_toolbar()
        self._update_statusbar()
        self.update_details()

    def _empty_state(self) -> tuple[str, str, tuple | None]:
        """What an empty list says: (title, text, (what the button says, what it does) or None)."""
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
        return title, text, action

    def _update_empty(self, tasks):
        """An empty list: never just blank, and with the way on when there is one."""
        if tasks or self.shelf is not None:
            self.empty_box.place_forget()
            return
        title, text, action = self._empty_state()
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
        self._check_tags()
        with self.manager.lock:
            tasks = list(self.manager.tasks)
        for key, item in self.side_items.items():
            item.set_count(sum(1 for t in tasks if self._matches(t, key)) if self.settings.sidebar_counts else 0)

    def _update_toolbar(self):
        sel = self.selected_tasks()
        able = {
            "resume": lambda: any(self._can_resume(t) for t in sel), "pause": lambda: any(self._can_pause(t) for t in sel),
            "remove": lambda: bool(sel), "pause_all": lambda: any(self._can_pause(t) for t in self.manager.tasks),
            "undo": lambda: bool(self.manager.removed), "retry": lambda: self.manager.counts()["failed"] > 0,
        }
        for key, can in able.items():
            if key in self.buttons:
                self.buttons[key].set_enabled(can())
        running = self.manager.queue_running
        if "queue" in self.buttons:
            self.buttons["queue"].set_glyph("stop" if running else "play",
                                            tr("Stop queue") if running else tr("Start queue"))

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
        if self.shelf is not None:
            self.shelf.light(c["active"] > 0)  # (and the downloads page's panels')
        rule = self.manager.speed_rule
        limit = rule["limit"] if rule else self.settings.global_speed_limit
        text = (tr("Limit: {limit} (by time of day)", limit=speed_label(limit)) if rule else
                tr("Limit: {limit}", limit=speed_label(limit)))
        if self.manager.yielding:
            limit = speed_label(min(limit or self.settings.yield_speed, self.settings.yield_speed))
            text = tr("Limit: {limit} (something is full screen)", limit=limit) if self.manager.yielding == "screen" else \
                tr("Limit: {limit} (other programs download)", limit=limit)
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
        if self.manager.hold:
            q = tr("Waiting: metered connection") if self.manager.hold == "metered" else tr("Waiting: low battery")
        elif scheduled:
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

    def history_dialog(self):
        return library.HistoryDialog(self)

    def feeds_dialog(self):
        return FeedsDialog(self)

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
                f"Remove {what} from the list? You can put {'it' if len(tasks) == 1 else 'them'} back for 10 minutes "
                f"({self.keys['undo'] or 'Downloads > Undo'}); then unfinished parts are deleted.",
                kind="warning", buttons=("Remove", "Cancel"),
                checkbox="Also move the downloaded files to the Recycle Bin" if self.settings.delete_to_bin else
                "Also delete the downloaded files from disk",
                checkbox_value=delete_files, danger=True,
            )
            if dialog.show() != 0:
                return
            delete_files = dialog.check_var.get()
        index = min((self._shown_ids.index(t.id) for t in tasks if t.id in self._shown_ids), default=0)
        self.manager.remove(tasks, delete_files=delete_files)
        self.refresh()
        self._say_removed(len(tasks))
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
            self._say_removed(len(done), "Cleared", "finished download")

    def _say_removed(self, n: int, what: str = "Removed", of: str = "download"):
        undo = f". {self.keys['undo']} puts {'it' if n == 1 else 'them'} back" if self.keys["undo"] else ""
        self.confirm(f"{what} {n} {of}{'s' if n != 1 else ''}{undo}")

    def _undo_label(self) -> str:
        n = len(self.manager.removed[-1].tasks) if self.manager.removed else 0
        return ntr("Undo removing {n} download", "Undo removing {n} downloads", n) if n else tr("Undo removing")

    def undo_remove(self):
        back = self.manager.undo_remove()
        if not back:
            self.confirm("There's nothing to put back")
            return
        if not all(self._matches(t, self.filter_key) for t in back):
            self.set_filter("all")
        self.refresh()
        shown = [t.id for t in back if self.tree.exists(t.id)]
        if shown:
            self.tree.selection_set(shown)
            self.tree.see(shown[0])
            for t in back:
                self._glow(t, "accent")
        self.confirm(f"Put back {len(back)} download{'s' if len(back) != 1 else ''}")

    def retry_failed(self):
        n = self.manager.retry_failed()
        self.refresh()
        self.confirm(f"Trying {n} failed download{'s' if n != 1 else ''} again" if n else "No downloads have failed")

    @staticmethod
    def _can_start_later(tasks: list[DownloadTask]) -> bool:
        return any(t.status != Status.COMPLETED and not t.is_running for t in tasks)

    def start_selected_later(self):
        tasks = [t for t in self.selected_tasks() if t.status != Status.COMPLETED and not t.is_running]
        if not tasks:
            return
        when = StartAtDialog(self, next((t.start_at for t in tasks if t.start_at), 0.0)).show()
        if when is not None:
            self.manager.start_later(tasks, when)
            self.refresh()

    # ---- rows dragged to another place, and what's dropped on the window

    def _why_fixed_order(self, say: bool = False) -> str:
        """Why rows can't be put in another order by hand just now."""
        if self.sort_key is None:
            return ""
        why = f"They're sorted by {SORT_LABELS[self.sort_key].lower()}. Choose View > Sort by > Queue order to arrange them by hand"
        if say:
            self.confirm(why)
        return why

    def _rows_dropped(self, rows, before):
        tasks = [t for t in (self.manager.get(iid) for iid in rows) if t is not None]
        self.manager.move_before(tasks, self.manager.get(before) if before else None)
        self.refresh()

    def _take_drops(self):
        """What has been dragged over the window or dropped on it (see drops.py, which can't say so itself)."""
        if self._quitting:
            return
        if self.drop is None and self._shown and winapi.IS_WINDOWS:
            self.drop = DropTarget(winapi.top_window(self.root.winfo_id()))
        for kind, *what in self.drop.take() if self.drop is not None else ():
            if kind == "enter":
                self._show_drop_note(what[0])
            elif kind == "leave":
                self._show_drop_note(False)
            else:
                self._dropped(kind, what[0])
        small = self.drop_window
        for kind, *what in small.drop.take() if small is not None and small.drop is not None else ():
            if kind in ("enter", "leave"):
                small.over(kind == "enter" and what[0])
            else:
                self._dropped(kind, what[0])
        self.root.after(100, self._take_drops)

    def _show_drop_note(self, on: bool):
        if self._drop_note is not None:
            self._drop_note.destroy()
            self._drop_note = None
        if on:
            c, px = self.theme.c, self.theme.px
            note = self._drop_note = tk.Frame(self.root, bg=c["surface2"], highlightthickness=max(2, px(2)),
                                              highlightbackground=c["accent"])
            tk.Label(note, text=self.theme.glyph("download"), font=self.theme.fonts["icon_big"], bg=c["surface2"],
                     fg=c.get("link", c["accent"])).pack(padx=px(48), pady=(px(20), px(6)))
            tk.Label(note, text=tr("Drop to download"), font=self.theme.fonts["heading"], bg=c["surface2"],
                     fg=c["text"]).pack(padx=px(48), pady=(0, px(20)))
            note.place(relx=0.5, rely=0.5, anchor="center")
            note.lift()

    def _dropped(self, kind: str, things: list[str]):
        links, other = list(things) if kind == "links" else [], 0
        for path in things if kind == "files" else ():
            ext = os.path.splitext(path)[1].lower()
            if ext in (".metalink", ".meta4"):
                self.open_metalink(path)
            elif ext == ".dsbackup":
                self.restore(path)
            elif ext == ".url":
                links += links_in(link_in_file(path))
            elif ext == ".txt":
                try:
                    with open(path, encoding="utf-8-sig", errors="replace") as f:
                        links += links_in(f.read(4 * 1024 * 1024))
                except OSError:
                    other += 1
            else:
                other += 1
        links = list(dict.fromkeys(links))
        if len(links) == 1:
            self.bring_to_front()
            self.add_dialog(url=links[0])
        elif links:
            self.bring_to_front()
            self.batch_dialog(text="\n".join(links))
        elif other or not things:
            self.confirm("Drop links, or .url, .txt or Metalink files" if other else "There's no link in that")

    def _minimized(self, event):
        if event.widget is self.root and self.settings.minimize_to_tray and self.tray_running and not self._quitting:
            self.root.after(10, lambda: self.root.state() == "iconic" and self.hide_to_tray())

    # ---- backups

    def back_up(self):
        from .customize import BackupDialog

        BackupDialog(self).show()

    def restore(self, path: str = ""):
        from .customize import RestoreDialog

        if not path:
            path = filedialog.askopenfilename(parent=self.root, title="Restore a backup",
                                              filetypes=[("Downstream backups", "*.dsbackup"), ("All files", "*.*")])
        if path:
            RestoreDialog.open(self, path)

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
            self._row_cache.clear()
            self.refresh()
        elif tasks and library.SeveralDialog(self, tasks).show():
            self._row_cache.clear()
            self.refresh()
            self.confirm(tr("{n} downloads changed", n=len(tasks)))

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
        tasks = self.selected_tasks()
        if self.tree.identify_region(event.x, event.y) not in ("tree", "cell") or len(tasks) != 1:
            return
        self.activate(tasks[0])

    def activate(self, t: DownloadTask):
        """What double-clicking a download does (Settings > Window)."""
        what = self.settings.open_done if t.status == Status.COMPLETED else self.settings.open_other
        if what == "folder":
            self.open_folder_selected()
        elif what == "toggle":
            if self._can_pause(t):
                self.pause_selected()
            else:
                self.resume_selected()
        elif what == "properties":
            self.properties_selected()
        else:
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
        if key not in self.side_items and key not in [f[0] for f in FILTERS]:  # (a queue that's gone)
            key = "all"
        changed = key != self.filter_key
        self.filter_key = key
        for k, item in self.side_items.items():
            item.set_selected(k == key)
        slider = getattr(self._side, "_ds_slider", None)
        if slider is not None:
            slider.show(key)
        self.refresh()
        if changed:  # (the list comes out of the background, as a page does in the EG apps)
            area = self.shelf.canvas if self.shelf is not None else self.tree
            colour = self.theme.c["bg"] if self.shelf is not None else str(
                ttk.Style(self.root).lookup("Treeview", "fieldbackground") or self.theme.c["surface"])
            motion.page_change(area, colour)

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
        layout = (s.layout, s.accent, s.accent_icon, s.density, *map(tuple, (s.columns, s.toolbar, s.status_items)), s.toolbar_text, s.show_sidebar,
                  s.sidebar_categories, s.sidebar_counts, s.show_statusbar, tuple(categories.names()), tuple(sorted(self.keys.items())),
                  s.page_light, s.dark_shade)
        return winapi.shown_theme(s.theme), s.look, access.moving(s), access.from_settings(s, self.theme.dpi_scale), layout

    def set_language(self):
        """Have the window in the language the settings say."""
        before = i18n.current()
        if i18n.set_language(os.environ.get("DOWNSTREAM_LANGUAGE") or self.settings.language) != before:
            wording.install()
            self._fits.clear()
            self._rebuild()
            self._set_jump_list()

    def set_layout(self, **changes):
        """Change how the window is laid out (from its menus)."""
        old = self._appearance()
        for name, value in changes.items():
            setattr(self.settings, name, value)
        self.settings.validate()
        self._apply_appearance(old)
        self._save_settings()

    def _set_up_toasts(self):
        s = self.settings
        self.toasts.seconds, self.toasts.still = s.notify_seconds, access.still(s)
        self.toasts.speak = self.say if s.speak else None
        self.toasts.corner, self.toasts.quiet = s.toast_corner, s.quiet_fullscreen
        if not s.speak and not s.read_focus:
            self.speaker.stop()
        self.reader.configure(s.screen_reader == "on" or (s.screen_reader == "auto" and reader.running()), s.read_focus)

    def say(self, title: str, message: str):
        self.speaker.say(speech.spoken(title, message))

    def _apply_appearance(self, old: tuple):
        """Show the window as the settings now say; they said `old` (see _appearance)."""
        self._set_up_toasts()
        new = self._appearance()
        if new == old:
            return
        theme, look, moving, acc, layout = new
        self.clock.enabled = moving
        if not moving:
            self.clock.finish_all()
        if look == "legacy" and old[1] == "legacy" and acc == old[3] and layout == old[4]:
            self.theme.switch(theme, look)  # the legacy widgets recolour themselves, as they always have
        else:
            s = self.settings
            self._rebuild(lambda: self.theme.switch(theme, look, acc, s.accent, s.density, s.accent_icon, s.dark_shade))
        self._fits.clear()
        style_window(self.root, self.theme)
        self._sync_icon()
        self._apply_extras()

    def _sync_icon(self):
        """The icon in the notification area, and the shortcuts', in the same colours as the window's. (A file is made for
        them, off this thread; see appicon.)"""
        stops = self._icon_stops = self.theme.logo_stops
        if stops is None and not self.settings.icon_file:
            self._show_icon("")
            return

        def work():
            path = ""
            try:
                path = str(appicon.make(stops)) if stops else ""
            except OSError as e:
                log.warning("The icon couldn't be made: %s", e)
            if stops == self._icon_stops and not self._quitting:
                self.ui_queue.put(("icon", {"path": path}))

        threading.Thread(target=work, daemon=True, name="ds-icon").start()

    def _show_icon(self, path: str):
        self._icon_path = shortcuts.custom_icon = path
        if self.tray is not None:
            self.tray.set_icon(path)
        if not path and not self.settings.icon_file:
            return
        if path != self.settings.icon_file:
            self.settings.icon_file = path
            self._save_settings()
            self._set_jump_list()

        def work():
            appicon.dress(path)
            appicon.tidy(path)

        threading.Thread(target=work, daemon=True, name="ds-icon").start()

    def _rebuild(self, between=None):
        """Build the window's contents again (for a change of look), keeping what's shown and selected."""
        tree = self.tree
        state = {
            "filter": self.filter_key,
            "search": self.search_var.get(),
            "selection": tree.selection(),
            "focus": tree.focus(),
            "top": tree.yview()[0],
            # (Only while the list is shown: behind the page of sections the divider is at 0, which would leave the list no room.)
            "sash": self.paned.sashpos(0) if self.settings.show_details and self.paned.winfo_ismapped() else None,
        }
        scale = self.theme.scale
        self._remember_widths()
        self._rebuilding = True
        self.main_menu.destroy()  # (its keys are the window's: the new one binds them again)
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
        changed = KeysDialog(self).show()
        if changed is not None:
            new = self.settings.copy()
            new.keys = changed
            self.apply_settings(new)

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
        old_way, old_language = self.manager.way_out(), current.language
        for f in dataclasses.fields(Settings):
            if f.name not in ("geometry", "column_widths", "show_details", "icon_file", "sidebar_folded"):
                setattr(current, f.name, getattr(new, f.name))
        self.manager.global_limiter.set_rate(current.global_speed_limit)
        categories.configure(current.categories)
        util.set_units(current.size_units, current.speed_units)
        self.keys = keymap.current(current.keys)
        self._bind_keys()
        self._bind_tree_keys()
        self._row_cache.clear()
        self._apply_appearance(old_look)
        if current.language != old_language:
            self.set_language()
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
        self._apply_extras()
        self.incoming.wake()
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

    # ---- the drop window, and the keys for any program

    def _apply_extras(self):
        """Have them as the settings say."""
        if self._quitting:
            return
        wanted = self.settings.drop_window
        if self.drop_window is not None and (not wanted or not self.drop_window.winfo_exists() or
                                             self.drop_window.drawn != self._drop_look()):
            self.drop_window.close()
            self.drop_window = None
        if wanted and self.drop_window is None:
            self.drop_window = DropWindow(self)
            self.drop_window.drawn = self._drop_look()
        keys = self.keys.get("anywhere", "")
        if (self.hotkey.keys if self.hotkey is not None else "") != keys:
            if self.hotkey is not None:
                self.hotkey.stop()
                self.hotkey = None
            if keys:
                self.hotkey = Hotkey(keys, lambda: self.ui_queue.put(("hotkey", {})))
                if not self.hotkey.begin():
                    self.toasts.show("Those keys are taken", f"Another program has {keys}. Choose others in Settings > Window > "
                                     "Keyboard shortcuts.", "warning", duration=9000)

    def _drop_look(self) -> tuple:
        return self.theme.name, self.theme.look, self.theme.accent, self.theme.scale

    def set_drop_window(self, on: bool):
        self.settings.drop_window = on
        self._save_settings()
        self._apply_extras()

    # ================================================================== notification area

    @property
    def tray_running(self) -> bool:
        return self.tray is not None and self.tray.running

    def _apply_tray(self):
        want = winapi.IS_WINDOWS and self.settings.tray_icon
        if want and not self.tray_running:
            self.tray = TrayIcon(APP_NAME, lambda cmd: self.ui_queue.put(("tray", {"command": cmd})), self._icon_path)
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
        if command == "click":
            command = {"show": "show", "add": "add"}.get(self.settings.tray_click) or (
                "pause_all" if any(self._can_pause(t) for t in self.manager.tasks) else "resume_all")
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
        for widget, key, option in list(self._tk_widgets):
            try:
                widget.configure(**{option: self._colour(key)})
            except tk.TclError:
                self._tk_widgets.remove((widget, key, option))
        self._make_dots()
        self._make_icons()
        self._configure_tags()
        self._row_cache.clear()
        style_window(self.root, self.theme)
        if self.title_bar is not None:
            self.title_bar.recolor()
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
            done = taskbar.progress(list(self.manager.tasks))
            self.taskbar.show(*done)
            self._show_title(done[1] if done[0] in (taskbar.NORMAL, taskbar.PAUSED) else None)
            self._clip_tick += 1
            if self._clip_tick % 3 == 0:
                self._check_clipboard()
                self._update_tray()
                if self.drop_window is not None and self.drop_window.winfo_exists():
                    self.drop_window.show_progress()
                self.reader.look_again()
                if self.settings.screen_reader == "auto" and self._clip_tick % 12 == 0 and reader.running() != self.reader.on:
                    self.reader.configure(not self.reader.on, self.settings.read_focus)
                if self.settings.theme == "system" and winapi.shown_theme("system") != self.theme.name:
                    self._apply_appearance((self.theme.name, *self._appearance()[1:]))
            want = self.settings.prevent_sleep and self.manager.any_running()
            if want != self._awake:
                winapi.keep_system_awake(want)
                self._awake = want
        except Exception:  # pragma: no cover - never let the UI loop die
            log.exception("UI refresh failed")
        self.root.after(300, self._poll)

    def _show_title(self, fraction):
        title = APP_NAME
        if self.settings.title_progress and self.manager.any_running():
            speed = human_speed(self.manager.total_speed())
            parts = [f"{round(fraction * 100)}%" if isinstance(fraction, (int, float)) and 0 <= fraction <= 1 else "", speed]
            title = " · ".join(p for p in parts if p) + f" - {APP_NAME}" if any(parts) else APP_NAME
        if self.root.title() != title:
            self.root.title(title)

    def _show_speed(self):
        """The speed graph, once a second: in the status bar for as long as there's something in it."""
        now, graph = time.monotonic(), self.speed_graph
        if now - self._speed_at < 1.0 or graph is None or not graph.winfo_exists():
            return
        self._speed_at = now
        speed = self.manager.total_speed()
        self.speed_history.append(speed)
        self.speed_peak = max(self.speed_peak, speed)
        graph.add(speed)
        if "graph" not in self.settings.status_items:
            return
        if graph.busy and not graph.winfo_manager():
            graph.pack(side="right", after=self.status_speed, pady=self.theme.px(3))
            graph.draw()
        elif not graph.busy and graph.winfo_manager():
            graph.pack_forget()

    def _glow(self, t: DownloadTask, colour: str):
        """Something happened to it: its row lights up for a moment (once it's in the list)."""
        c = self.theme.c
        if self.shelf is not None:
            self.root.after(60, lambda: not self._quitting and self.shelf is not None and self.shelf.glow(t.id, c[colour]))
            return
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
                    winapi.play_sound(s.sound_done)
            if kind == "completed":
                self._when_done(task)
            elif kind == "extracted":
                where = task.extracted_to
                self.toasts.show("Extracted", f"{os.path.basename(where)}\n{task.log_lines[-1][1]}"
                                 if s.notify_names else self.named(task), "success",
                                 actions=[("Open folder", lambda p=where: winapi.open_path(p))])
            elif kind == "damaged":
                self.toasts.show("The archive is damaged", f"{self.named(task)}\nDownloading it again may help, unless it's "
                                 "damaged on the site too.", "warning",
                                 actions=[("Download again", lambda t=task: self.manager.redownload(t))], duration=12000)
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
                    winapi.play_sound(s.sound_failed)
            elif kind == "hold":
                self.toasts.show("Downloads wait", "This internet connection is metered. They go on once it isn't; resume one "
                                 "yourself to get it anyway." if task == "metered" else
                                 "The battery is low. They go on once this PC is plugged in; resume one yourself to get it "
                                 "anyway.", "warning", duration=9000)
            elif kind == "hold_over":
                self.toasts.show("Downloads go on", "The connection isn't metered any more." if task == "metered" else
                                 "The battery is charged enough again.", "info")
            elif kind == "start_missed":
                self.toasts.show("Its start time has passed", f"{self.named(task)} waits for you to start it.", "info")
            elif kind == "queue_finished":
                self._queue_finished()
            elif kind == "cap_reached":
                _, cap, period, until = self.manager.cap_status()
                when = "tomorrow" if period == "day" else dates.long(until, False)
                self.toasts.show("Data cap reached",
                                 f"{human_size(cap)} {'today' if period == 'day' else 'this month'}. The queue waits "
                                 f"until {when}; resume a download yourself to get it anyway.", "warning",
                                 duration=12000)
            elif kind == "feed":
                feeds.said(self, task)
            elif kind == "watched":
                name, tasks = task
                n = len(tasks)
                if n:
                    self.toasts.show("Added from your folder", f"{self.named(tasks[0])}" if n == 1 else
                                     f"{n} downloads" + (f" from {name}" if s.notify_names else ""), "info")
                else:
                    self.toasts.show("No links found", name if s.notify_names else "A file", "warning")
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
            elif kind == "icon":
                self._show_icon(payload["path"])
            elif kind == "command":
                self._command(payload["command"], payload.get("path", ""))
            elif kind == "hotkey":
                self.bring_to_front()
                self.add_from_clipboard()
            elif kind == "add" and payload.get("options"):
                self._add_as_told([i["url"] for i in payload["items"]], payload["options"])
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

    def _add_as_told(self, urls: list[str], options: dict):
        """Links from the command line, with what it said about them."""
        good = [u for u in urls if downloadable(u)]
        tasks, said = commands.add(self.manager, good, options)
        self.refresh()
        n = len(tasks)
        if n:
            self.toasts.show("Download added" if n == 1 else f"{n} downloads added", (self.named(tasks[0]) if n == 1 else "") +
                             (f"\n{said}" if said else ""), "warning" if said else "info")
        if n < len(urls):
            self.toasts.show("Not added", f"{len(urls) - n} of the links can't be downloaded.", "warning")

    def _queue_command(self, name: str, start: bool):
        found = next((qid for qid, label in self._queue_list() if label.casefold() == name.casefold()), None) if name else ""
        if found is None:
            self.toasts.show("No such queue", f"There's no queue called “{name}”.", "warning")
        elif start:
            self.manager.start_queue(found)
        else:
            self.manager.stop_queue(found)
        self.refresh()

    def _command(self, command: str, path: str):
        """What another start of Downstream was asked to do: from the taskbar's list, Explorer's menu, or the
        uninstaller (see __main__)."""
        if command in ("start_queue", "stop_queue"):
            self._queue_command(path, command == "start_queue")
        elif command == "hash":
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
        s.last_view = self.filter_key
        if self.drop is not None:
            self.drop.close()
        if self.drop_window is not None:
            self.drop_window.close()
        if self.hotkey is not None:
            self.hotkey.stop()
        self._save_settings()
        self.server.stop()
        if self.contacts is not None:
            self.contacts.save()
        if self.tray is not None:
            self.tray.stop()
            self.tray = None
        self.speaker.stop()
        self.taskbar.close()
        self.incoming.stop()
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
        command: dict | None = None, waiting: int = 0, options: dict | None = None) -> None:
    winapi.enable_dpi_awareness()
    winapi.stay_quick()
    winapi.set_app_user_model_id("Downstream.DownloadManager")
    # (DOWNSTREAM_LANGUAGE=pseudo tries the interface in a made-up language: see i18n)
    language = i18n.set_language(os.environ.get("DOWNSTREAM_LANGUAGE") or settings.language)
    if language != i18n.ENGLISH:
        wording.install()
        log.info("Interface language: %s", language)
    root = tk.Tk(className=APP_NAME)
    root.withdraw()
    app = App(root, settings, settings_path, manager, start_minimized=start_minimized, key=key,
              updated_from=updated_from)
    if initial_urls:
        app._api_request("add", {"items": [{"url": u} for u in initial_urls], "batch": len(initial_urls) > 1,
                                 "client": "local", "options": options})
    if command:
        app._api_request("command", command)
    root.after(3000, app._set_jump_list)
    if waiting:
        root.after(2500, lambda: app._say_waiting(waiting))
    root.mainloop()
