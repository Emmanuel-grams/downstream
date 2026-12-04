"""Add download, batch add, settings (with the About page), properties, file hashes and countdown dialogs."""

from __future__ import annotations

import datetime
import functools
import os
import platform
import queue
import re
import shutil
import sys
import threading
import time
import tkinter as tk
import webbrowser
from pathlib import Path
from tkinter import filedialog, ttk
from typing import TYPE_CHECKING

from .. import APP_NAME, VERSION, browsers, clock, dates, grabber, licences, i18n, install, privacy, shortcuts, updates, winapi
from .. import categories, config
from ..categories import category_for
from ..config import PRIVATE_USER_AGENT, Settings, data_dir, is_encrypted, site_of
from ..engine import hls, http, route, sftp, streams
from ..engine.errors import DownloadError
from ..engine.task import CHECKSUM_TYPES, IDENTIFYING, WHEN_DONE, Status, compute_checksum
from ..engine.tuner import MOST, STEPS
from ..hashes import NAMES as HASH_NAMES
from ..hashes import Cancelled, compute_hashes, parse_hash
from ..i18n import N_
from ..integration import BROWSER_EXTENSION, aria2
from ..util import (
    cookies_in,
    existing_ancestor,
    expand_pattern,
    format_header_lines,
    format_timestamp,
    guess_filename,
    human_duration,
    human_size,
    human_speed,
    is_url,
    parse_header_lines,
    parse_size,
    sanitize_filename,
)
from ..winapi import protect_secret, unprotect_secret
from . import access, cards, customize, feeds, fx, library, motion
from .settings_search import SettingsSearch
from .widgets import Dialog, MessageDialog, SideNav, Tooltip, ask_yes_no, make_button, make_notebook, order_buttons, show_message

if TYPE_CHECKING:
    from .main_window import App

SPEED_PRESETS = ["Unlimited", "128 KB/s", "256 KB/s", "512 KB/s", "1 MB/s", "2 MB/s", "5 MB/s", "10 MB/s", "25 MB/s"]
CHECKSUM_LABELS = ["None", "MD5", "SHA-1", "SHA-256", "SHA-512"]
_CHECKSUM_TO_KIND = {"None": "", "MD5": "md5", "SHA-1": "sha1", "SHA-256": "sha256", "SHA-512": "sha512"}
_KIND_TO_CHECKSUM = {v: k for k, v in _CHECKSUM_TO_KIND.items()}
_CHECKSUM_LENGTHS = {"md5": 32, "sha1": 40, "sha256": 64, "sha512": 128}


def speed_label(bps: int) -> str:
    return "Unlimited" if not bps else f"{human_size(bps, step=1024)}/s"  # (as it's typed)


def parse_speed(text: str) -> int:
    return parse_size(text.replace("/s", "").replace("ps", ""))


def browser_name(exe: str) -> str:
    """A program on this PC, as people call it."""
    if not exe:
        return "a browser"
    for b in browsers.installed_browsers():
        if b.owns(exe):
            return b.name
    return Path(exe).stem.capitalize()


def release_date(iso: str) -> str:
    """GitHub's "2026-11-26T12:00:00Z" as "November 26, 2026" on this PC's calendar ("" if it can't be read)."""
    try:
        when = datetime.datetime.fromisoformat(iso.replace("Z", "+00:00")).astimezone()
    except (ValueError, AttributeError, OSError):
        return ""
    return dates.long(when)


def int_value(var: tk.Variable, lo: int, hi: int, default: int) -> int:
    try:
        return max(lo, min(hi, int(float(var.get()))))
    except (tk.TclError, ValueError):
        return default


# The number of connections, as it's chosen: a list to pick from, or any number typed in.
AUTOMATIC = "Automatic"
CONNECTION_CHOICES = [AUTOMATIC] + [str(n) for n in STEPS]


def connections_label(n: int) -> str:
    """As shown: 0 (or less) is automatic."""
    return str(n) if n > 0 else AUTOMATIC


def connections_choice(parent, var: tk.StringVar, width: int = 10) -> ttk.Combobox:
    return ttk.Combobox(parent, textvariable=var, values=CONNECTION_CHOICES, width=width)


def chosen_connections(var: tk.StringVar, default: int) -> int:
    """As chosen: 0 for automatic, or the number (the default, for anything else)."""
    if var.get().strip().lower() in (AUTOMATIC.lower(), "auto", "0"):
        return 0
    return int_value(var, 1, MOST, default)


def task_connections(chosen: int, setting: int) -> int:
    """What to keep for one download: 0 follows the setting, -1 is automatic whatever the setting."""
    return 0 if chosen == setting else chosen or -1


def http_only(url: str) -> bool:
    return is_url(url) and url.lower().startswith(("http://", "https://"))


def downloadable(url: str) -> bool:
    """A link Downstream can download: http(s), or ftp(s)."""
    return is_url(url) and url.lower().startswith(("http://", "https://", "ftp://", "ftps://", "sftp://"))


def request_parts(settings: Settings, url: str, referer: str, cookies: str, user: str, password: str, extra: dict,
                  browser_cookies: list | None = None, saved_login: bool = False) -> tuple[dict, http.Credentials]:
    """Public headers, and the credentials that only the right server gets (see engine.http). With private requests,
    only what was typed for this download (as in DownloadTask.credentials)."""
    if settings.private_requests:
        cookies, user = "" if browser_cookies else cookies, "" if saved_login else user
        extra = {k: v for k, v in extra.items() if not k.lower().startswith(IDENTIFYING)}
        return ({"User-Agent": PRIVATE_USER_AGENT, "Accept": "*/*"},
                http.Credentials.build(url, cookies, None, user, password, extra))
    h = {"User-Agent": settings.user_agent, "Accept": "*/*"}
    if referer:
        h["Referer"] = referer
    return h, http.Credentials.build(url, cookies, browser_cookies, user, password, extra)


def validate_checksum(kind: str, value: str) -> str | None:
    value = value.strip().lower()
    if not value:
        return None
    if not kind:
        return "Choose the checksum type for the value you entered."
    if not re.fullmatch(r"[0-9a-f]+", value) or len(value) != _CHECKSUM_LENGTHS[kind]:
        return f"A {kind.upper()} checksum is {_CHECKSUM_LENGTHS[kind]} hexadecimal characters."
    return None


@functools.cache
def _system() -> str:
    """Which Windows this is, for the About page: asked once (Python asks Windows' management service, which is slow)."""
    return f"Windows {platform.release()}, build {platform.version()}" if winapi.IS_WINDOWS else platform.platform()


class _ScrolledText(ttk.Frame):
    def __init__(self, master, theme, height=6, width=60, mono=False, readonly=False):
        super().__init__(master)
        self.text = tk.Text(self, height=height, width=width, wrap="none" if mono else "word", undo=True)
        theme.style_text(self.text)
        if mono:
            self.text.configure(font=theme.fonts["mono"])
        sb = ttk.Scrollbar(self, orient="vertical", command=self.text.yview)
        self.text.configure(yscrollcommand=sb.set)
        self.text.grid(row=0, column=0, sticky="nsew")
        sb.grid(row=0, column=1, sticky="ns")
        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=1)
        self.readonly = readonly
        if readonly:
            self.text.configure(state="disabled")

    def get(self) -> str:
        return self.text.get("1.0", "end-1c")

    def set(self, value: str):
        self.text.configure(state="normal")
        self.text.delete("1.0", "end")
        self.text.insert("1.0", value)
        if self.readonly:
            self.text.configure(state="disabled")


class _QueueChoice:
    """Which queue a download goes in. Shown only once there's more than the main queue; laid out on a grid
    row (`row`), or packed into a frame (`row` None)."""

    def __init__(self, app: "App", parent, row: int | None, current: str = ""):
        self.queues = [("", "Main queue")] + [(q["id"], q["name"]) for q in app.settings.queues]
        self.var = tk.StringVar(value=dict(self.queues).get(current, "Main queue"))
        self.shown = len(self.queues) > 1
        if not self.shown:
            return
        px = app.theme.px
        label = ttk.Label(parent, text="Queue")
        combo = ttk.Combobox(parent, textvariable=self.var, values=[name for _, name in self.queues], state="readonly",
                             width=20)
        if row is None:
            label.pack(side="left", padx=(px(18), px(8)))
            combo.pack(side="left")
        else:
            label.grid(row=row, column=0, sticky="w", padx=(0, px(12)), pady=px(4))
            combo.grid(row=row, column=1, columnspan=2, sticky="w", pady=px(4))

    def value(self) -> str:
        return next((qid for qid, name in self.queues if name == self.var.get()), "")

    def choose(self, qid: str) -> None:
        if qid in dict(self.queues):
            self.var.set(dict(self.queues)[qid])


class _WhenDoneRow:
    """What a download does once it's finished, and the folder or program that needs: for the Add download
    and Properties windows."""

    def __init__(self, parent, theme, action: str = "none", target: str = ""):
        px = theme.px
        self.frame = ttk.Frame(parent)
        self.frame.columnconfigure(1, weight=1)
        self.action_var = tk.StringVar(value=WHEN_DONE.get(action, WHEN_DONE["none"]))
        self.target_var = tk.StringVar(value=target)
        self.combo = ttk.Combobox(self.frame, textvariable=self.action_var, values=list(WHEN_DONE.values()),
                                  state="readonly", width=22)
        self.combo.grid(row=0, column=0, sticky="w")
        self.combo.bind("<<ComboboxSelected>>", lambda e: self._sync())
        self.entry = ttk.Entry(self.frame, textvariable=self.target_var)
        self.entry.grid(row=0, column=1, sticky="we", padx=(px(8), 0))
        self.browse = make_button(self.frame, text="Browse…", command=self._browse)
        self.browse.grid(row=0, column=2, padx=(px(8), 0))
        self._sync()

    @property
    def action(self) -> str:
        return next((k for k, label in WHEN_DONE.items() if label == self.action_var.get()), "none")

    def _sync(self):
        wanted = ["!disabled"] if self.action in ("move", "run") else ["disabled"]
        self.entry.state(wanted)
        self.browse.state(wanted)

    def _browse(self):
        top = self.frame.winfo_toplevel()
        if self.action == "move":
            _browse_folder(top, self.target_var)
        elif self.action == "run":
            path = filedialog.askopenfilename(parent=top, title="Choose the program to open it with",
                                              filetypes=[("Programs", "*.exe *.bat *.cmd"), ("All files", "*.*")])
            if path:
                self.target_var.set(os.path.normpath(path))

    def problem(self) -> str | None:
        action, target = self.action, self.target_var.get().strip()
        if action == "move" and not target:
            return "Choose the folder to move it to when it's done."
        if action == "run":
            if not target:
                return "Choose the program to open it with when it's done."
            if not os.path.isfile(os.path.expandvars(target)):
                return f"The program “{target}” wasn't found."
        return None

    def values(self) -> tuple[str, str]:
        action = self.action
        return action, self.target_var.get().strip() if action in ("move", "run") else ""


def _browse_folder(parent, var: tk.StringVar):
    initial = var.get() if os.path.isdir(var.get()) else str(existing_ancestor(var.get() or Path.home()))
    folder = filedialog.askdirectory(parent=parent, initialdir=initial, title="Choose a folder")
    if folder:
        var.set(os.path.normpath(folder))
        return True
    return False


# =========================================================================== Add download


class AddDialog(Dialog):
    def __init__(self, app: "App", url: str = "", referer: str = "", cookies: str = "", filename: str = "",
                 cookie_list: list | None = None, headers: dict | None = None):
        super().__init__(app.root, app.theme, "Add download", modal=False)
        self.app = app
        theme, px = app.theme, app.theme.px
        settings = app.manager.settings
        if not url:
            clip = app.read_clipboard()
            if clip and downloadable(clip):
                url = clip
        # Cookies from the browser keep their scope unless the Cookies box is edited.
        self._cookie_list = list(cookie_list or [])
        self._cookie_text = cookies
        self.url_var = tk.StringVar(value=url)
        self.name_var = tk.StringVar(value=sanitize_filename(filename) if filename else "")
        self.folder_var = tk.StringVar()
        self.cat_var = tk.StringVar()
        self.conn_var = tk.StringVar(value=connections_label(settings.connections))
        self.limit_var = tk.StringVar(value="Unlimited")
        self.referer_var = tk.StringVar(value=referer)
        self.cookies_var = tk.StringVar(value=cookies)
        self.user_var = tk.StringVar()
        self.pass_var = tk.StringVar()
        self.remember_var = tk.BooleanVar(value=False)
        self._login_from: str | None = None  # the site whose saved login fills the boxes (until edited)
        self._quiet_login = False
        self.sum_type_var = tk.StringVar(value="None")
        self.sum_var = tk.StringVar()
        self.quality_var = tk.StringVar()
        self._name_touched = bool(filename) and not hls.is_playlist_address("//a/" + filename)
        self._folder_touched = False
        self._cat_touched = False
        self._quiet = False
        self._probe_id = 0
        self._probe_after = None
        self._probe_size: int | None = None
        self._rule: dict | None = None  # the rule for its site that's filled in, and what it gave each box
        self._rule_gave: dict[str, str] = {}
        self._folder_ruled = False
        self._results: queue.Queue = queue.Queue()

        b = self.body
        b.columnconfigure(1, weight=1)
        ttk.Label(b, text="Add download", style="Title.TLabel").grid(row=0, column=0, columnspan=3, sticky="w")
        ttk.Label(b, text="Paste a link. Downstream checks it before you start.", style="Muted.TLabel").grid(
            row=1, column=0, columnspan=3, sticky="w", pady=(px(2), px(10)))

        ttk.Label(b, text="Address").grid(row=2, column=0, sticky="w", padx=(0, px(12)))
        url_entry = ttk.Entry(b, textvariable=self.url_var, width=56 if theme.modern_layout else 64)
        url_entry.grid(row=2, column=1, sticky="we", pady=px(4))
        make_button(b, text="Paste", command=self._paste).grid(row=2, column=2, sticky="we", padx=(px(8), 0))

        info = ttk.Frame(b)
        info.grid(row=3, column=1, columnspan=2, sticky="we", pady=(px(2), px(6)))
        self.info_icon = tk.Label(info, font=theme.fonts["icon_small"], bg=theme.c["bg"])
        self.info_icon.pack(side="left")
        self.info_label = ttk.Label(info, text="", style="Muted.TLabel")
        self.info_label.pack(side="left", padx=(px(6), 0))

        self.quality_label = ttk.Label(b, text="Quality")  # (only for a stream, once its playlist has been read)
        self.stream_row = ttk.Frame(b)
        self.quality_box = ttk.Combobox(self.stream_row, textvariable=self.quality_var, state="readonly")
        self.quality_box.pack(fill="x")
        self._qualities: list[int] = []
        more = self.tracks_row = ttk.Frame(self.stream_row)  # (and only where there's a choice)
        self.sound_var, self.text_var = tk.StringVar(), tk.StringVar()
        self._sounds: dict[str, str] = {}
        self._texts: dict[str, str] = {}
        self.sound_label = ttk.Label(more, text="Sound")
        self.sound_box = ttk.Combobox(more, textvariable=self.sound_var, state="readonly", width=18)
        self.text_label = ttk.Label(more, text="Subtitles")
        self.text_box = ttk.Combobox(more, textvariable=self.text_var, state="readonly", width=18)

        ttk.Label(b, text="Save as").grid(row=5, column=0, sticky="w", padx=(0, px(12)))
        ttk.Entry(b, textvariable=self.name_var).grid(row=5, column=1, columnspan=2, sticky="we", pady=px(4))

        ttk.Label(b, text="Save to").grid(row=6, column=0, sticky="w", padx=(0, px(12)))
        ttk.Entry(b, textvariable=self.folder_var).grid(row=6, column=1, sticky="we", pady=px(4))
        make_button(b, text="Browse…", command=self._browse).grid(row=6, column=2, sticky="we", padx=(px(8), 0))

        opts = ttk.Frame(b)
        opts.grid(row=7, column=1, columnspan=2, sticky="we", pady=px(4))
        ttk.Label(b, text="Category").grid(row=7, column=0, sticky="w", padx=(0, px(12)))
        cat = ttk.Combobox(opts, textvariable=self.cat_var, values=categories.names(), state="readonly", width=13)
        cat.pack(side="left")
        cat.bind("<<ComboboxSelected>>", self._category_chosen)
        ttk.Label(opts, text="Connections").pack(side="left", padx=(px(18), px(8)))
        connections_choice(opts, self.conn_var).pack(side="left")
        ttk.Label(opts, text="Speed limit").pack(side="left", padx=(px(18), px(8)))
        ttk.Combobox(opts, textvariable=self.limit_var, values=SPEED_PRESETS, width=11).pack(side="left")
        self.queue_choice = _QueueChoice(app, b, row=8, current=app.filter_key[6:]
                                         if app.filter_key.startswith("queue:") else "")

        self.adv_button = make_button(b, text="Show advanced options ▾", style="Link.TButton", command=self._toggle_adv)
        self.adv_button.grid(row=9, column=1, sticky="w", pady=(px(6), px(4)))
        self.adv = ttk.Frame(b)
        self.adv.columnconfigure(1, weight=1)
        self.adv.columnconfigure(3, weight=1)
        edge = theme.fonts["base"].measure(i18n.auto("When done")) + px(18)  # the same left edge for both halves of the form
        b.columnconfigure(0, minsize=edge)
        self.adv.columnconfigure(0, minsize=edge)
        r = 0
        for label, var, show in (("Referer", self.referer_var, ""), ("Cookies", self.cookies_var, "")):
            side = label == "Cookies"  # (beside Referer, as Password is beside Username)
            ttk.Label(self.adv, text=label).grid(row=r, column=2 if side else 0, sticky="w",
                                                 padx=(px(12), px(8)) if side else (0, px(12)), pady=px(3))
            ttk.Entry(self.adv, textvariable=var, show=show, width=18).grid(row=r, column=3 if side else 1, sticky="we",
                                                                           pady=px(3))
            r += 1 if side else 0
        ttk.Label(self.adv, text="Username").grid(row=r, column=0, sticky="w", padx=(0, px(12)), pady=px(3))
        ttk.Entry(self.adv, textvariable=self.user_var, width=18).grid(row=r, column=1, sticky="we", pady=px(3))
        ttk.Label(self.adv, text="Password").grid(row=r, column=2, sticky="w", padx=(px(12), px(8)))
        ttk.Entry(self.adv, textvariable=self.pass_var, show="•", width=18).grid(row=r, column=3, sticky="we", pady=px(3))
        r += 1
        login_row = ttk.Frame(self.adv)
        login_row.grid(row=r, column=1, columnspan=3, sticky="we")
        self.remember_box = ttk.Checkbutton(login_row, text="Remember this login for the site",
                                            variable=self.remember_var)
        self.remember_box.pack(side="left")
        self.login_note = ttk.Label(login_row, text="", style="Small.TLabel")
        self.login_note.pack(side="left", padx=(px(10), 0))
        make_button(login_row, text="Cookies from a file…", style="Link.TButton", command=self._cookies_file).pack(side="right")
        r += 1
        ttk.Label(self.adv, text="Headers").grid(row=r, column=0, sticky="nw", padx=(0, px(12)), pady=px(3))
        self.headers_text = _ScrolledText(self.adv, theme, height=2, width=50, mono=True)
        if headers:  # (from a browser extension)
            self.headers_text.set(format_header_lines(headers))
        self.headers_text.grid(row=r, column=1, columnspan=3, sticky="we", pady=px(3))
        r += 1
        ttk.Label(self.adv, text="One per line, e.g.  Authorization: Bearer …", style="Small.TLabel").grid(
            row=r, column=1, columnspan=3, sticky="w")
        r += 1
        ttk.Label(self.adv, text="Checksum").grid(row=r, column=0, sticky="w", padx=(0, px(12)), pady=px(3))
        ck = ttk.Frame(self.adv)
        ck.grid(row=r, column=1, columnspan=3, sticky="we", pady=px(3))
        ck.columnconfigure(1, weight=1)
        ttk.Combobox(ck, textvariable=self.sum_type_var, values=CHECKSUM_LABELS, state="readonly", width=9).grid(
            row=0, column=0)
        ttk.Entry(ck, textvariable=self.sum_var, font=theme.fonts["mono"]).grid(row=0, column=1, sticky="we",
                                                                                 padx=(px(8), 0))
        r += 1
        ttk.Label(self.adv, text="When done").grid(row=r, column=0, sticky="w", padx=(0, px(12)), pady=px(3))
        self.when_done = _WhenDoneRow(self.adv, theme)
        self.when_done.frame.grid(row=r, column=1, columnspan=3, sticky="we", pady=px(3))
        r += 1
        self.sequential_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(self.adv, text="Download it in order, so a video or song can be previewed while it downloads",
                        variable=self.sequential_var).grid(row=r, column=1, columnspan=3, sticky="w", pady=px(3))
        self._adv_shown = False

        buttons = ttk.Frame(b)
        buttons.grid(row=11, column=0, columnspan=3, sticky="e", pady=(px(18), 0))
        make_button(buttons, text="Cancel", command=self.cancel).pack(side="left")
        make_button(buttons, text="Later…", command=self._later).pack(side="left", padx=(px(8), 0))
        make_button(buttons, text="Add to queue", command=lambda: self._submit("queue")).pack(side="left", padx=(px(8), 0))
        self.start_button = make_button(buttons, text="Download now", style="Accent.TButton",
                                       command=lambda: self._submit("now"))
        self.start_button.pack(side="left", padx=(px(8), 0))
        order_buttons(self.theme, buttons)
        self.bind("<Return>", lambda e: self._submit("now") if not isinstance(e.widget, tk.Text) else None)

        self.url_var.trace_add("write", lambda *a: self._schedule_probe())
        self.name_var.trace_add("write", self._name_edited)
        self.folder_var.trace_add("write", self._folder_edited)
        for var in (self.referer_var, self.cookies_var):
            var.trace_add("write", lambda *a: self._schedule_probe(900))
        for var in (self.user_var, self.pass_var):
            var.trace_add("write", lambda *a: self._login_edited())
        self._set_quiet(self.cat_var, category_for(self.name_var.get()) if self.name_var.get() else "Other")
        self._set_quiet(self.folder_var, app.manager.default_folder(self.cat_var.get()))
        if referer or cookies:
            self._toggle_adv()
        self._poll()
        if url:
            self._schedule_probe(10)
        self.show(focus=url_entry)
        url_entry.icursor("end")

    # ---------------------------------------------------------------- field logic

    def _set_quiet(self, var, value):
        self._quiet = True
        try:
            var.set(value)
        finally:
            self._quiet = False

    def _name_edited(self, *_):
        if self._quiet:
            return
        self._name_touched = True
        self._sync_category()

    def _folder_edited(self, *_):
        if not self._quiet:
            self._folder_touched = True

    def _category_chosen(self, _e=None):
        self._cat_touched = True
        if not self._folder_touched:
            self._folder_ruled = False
            self._set_quiet(self.folder_var, self.app.manager.default_folder(self.cat_var.get(), self.url_var.get()))

    def _sync_category(self):
        if not self._cat_touched:
            self._set_quiet(self.cat_var, category_for(self.name_var.get()))
        if not self._folder_touched and not self._folder_ruled:
            self._set_quiet(self.folder_var, self.app.manager.default_folder(self.cat_var.get(), self.url_var.get()))

    def _paste(self):
        text = self.app.read_clipboard()
        if text:
            self.url_var.set(text.strip())

    def _browser_cookies(self) -> list | None:
        if self._cookie_list and self.cookies_var.get().strip() == self._cookie_text.strip():
            return self._cookie_list
        return None

    def _cookies_file(self):
        """The cookies for this address's site, from a cookies.txt a browser add-on saved."""
        host = site_of(self.url_var.get())
        if not host:
            show_message(self, self.theme, "Cookies from a file", "Enter the address first.", "warning")
            return
        path = filedialog.askopenfilename(parent=self, title="Choose a cookies.txt", filetypes=[("Cookie files", "*.txt"), ("All files", "*.*")])
        if not path:
            return
        try:
            with open(path, encoding="utf-8-sig", errors="replace") as f:
                found = cookies_in(f.read(4 * 1024 ** 2), host, time.time())
        except OSError as e:
            show_message(self, self.theme, "Cookies from a file", f"It can't be read: {e.strerror or e}", "error")
            return
        if not found:
            show_message(self, self.theme, "Cookies from a file", f"There are no cookies for {host} in that file.", "warning")
            return
        self._cookie_list = found
        self._cookie_text = "; ".join(f"{c['name']}={c['value']}" for c in found)
        self.cookies_var.set(self._cookie_text)

    def _browse(self):
        if _browse_folder(self, self.folder_var):
            self._folder_touched = True

    def _login_edited(self):
        if self._quiet_login:
            return
        if self._login_from is not None:  # typed over a saved login: it's the user's own now
            self._login_from = None
            self.login_note.configure(text="")
        self._schedule_probe(900)

    def _apply_saved_login(self, url: str):
        """Fill the login boxes from the login saved for this address's site, unless the user typed their own
        (and empty them again if the address changes to a site without one)."""
        if self._login_from is None and (self.user_var.get().strip() or self.pass_var.get()):
            return
        saved = self.app.manager.settings.login_for(url)
        user, password, site = (saved["user"], unprotect_secret(saved["secret"]), saved["site"]) if saved else \
            ("", "", None)
        self._quiet_login = True
        try:
            if self.user_var.get() != user:
                self.user_var.set(user)
            if self.pass_var.get() != password:
                self.pass_var.set(password)
        finally:
            self._quiet_login = False
        self._login_from = site
        kept_back = None if saved else self.app.manager.settings.login_for(url, withheld=True)
        self.login_note.configure(text=f"Your saved login for {site}" if site else
                                  f"Your saved login for {kept_back['site']} isn't sent unencrypted" if kept_back else "")

    def _apply_rule(self, url: str):
        """Fill in what the rule for its site says, unless that's been changed by hand (and take it out again for another)."""
        settings = self.app.manager.settings
        rule = settings.rule_for(url)
        if rule == self._rule:
            return
        before, self._rule = self._rule, rule
        usual_conn = connections_label(settings.connections)
        for var, usual, value in (
                (self.conn_var, usual_conn, connections_label(max(0, rule["connections"])) if rule and rule["connections"] else usual_conn),
                (self.limit_var, "Unlimited", speed_label(rule["limit"]) if rule else "Unlimited")):
            was = self._rule_gave.get(str(var), usual)
            if var.get() == was:
                var.set(value)
                self._rule_gave[str(var)] = value
        if rule and rule["folder"] and not self._folder_touched and not self._cat_touched:
            self._set_quiet(self.folder_var, os.path.expandvars(rule["folder"]))
            self._folder_ruled = True
        elif before and self._folder_ruled:
            self._folder_ruled = False
            self._sync_category()
        if rule and rule["queue"]:
            self.queue_choice.choose(rule["queue"])

    def _later(self):
        when = customize.StartAtDialog(self.app, master=self).show()
        if when:
            self._submit("later", when)

    def _toggle_adv(self):
        self._adv_shown = not self._adv_shown
        if self._adv_shown:
            self.adv.grid(row=10, column=0, columnspan=3, sticky="we", pady=(0, self.theme.px(4)))
            self.adv_button.configure(text="Hide advanced options ▴")
        else:
            self.adv.grid_remove()
            self.adv_button.configure(text="Show advanced options ▾")

    def _info(self, text: str, kind: str = "muted", glyph: str = ""):
        c = self.theme.c
        color = {"success": c["success"], "warning": c["warning"], "danger": c["danger"]}.get(kind, c["muted"])
        self.info_icon.configure(text=self.theme.glyph(glyph) if glyph else "", fg=color)
        self.info_label.configure(text=text, foreground=color)

    # ---------------------------------------------------------------- probing

    def _schedule_probe(self, delay: int = 450):
        if self._probe_after:
            self.after_cancel(self._probe_after)
        self._probe_after = self.after(delay, self._probe)

    def _probe(self):
        self._probe_after = None
        url = self.url_var.get().strip()
        self._probe_id += 1
        pid = self._probe_id
        self._probe_size = None
        self._offer_qualities(None)
        if not url:
            self._info("")
            return
        if not downloadable(url):
            self._info("Enter a link that starts with http://, https:// or ftp://", "warning", "warning")
            return
        self._apply_saved_login(url)
        self._apply_rule(url)
        if not self._name_touched:  # a name from the link now; the server may suggest a better one
            self._set_quiet(self.name_var, guess_filename(url))
            self._sync_category()
        self._info("Checking the link…", "muted", "refresh")
        headers, creds = request_parts(
            self.app.manager.settings, url, self.referer_var.get().strip(), self.cookies_var.get().strip(),
            self.user_var.get().strip(), self.pass_var.get(), parse_header_lines(self.headers_text.get()),
            self._browser_cookies(), self._login_from is not None,
        )
        opts = self.app.manager.transport_options()
        opts.timeout = min(opts.timeout, 20)

        def work():
            try:
                r = http.probe(url, headers, opts, keep_stream=True, creds=creds)
                try:
                    if r.url.lower().startswith("http") and hls.may_be_one(r.content_type, r.url, url) and \
                            streams.is_one(r.content_type, r.stream.peek(4096)):
                        out = ("stream", (r, streams.look(r, headers, opts, creds)))
                    else:
                        out = ("ok", r)
                finally:
                    r.close()
            except hls.StreamError as e:
                out = ("refused", str(e))
            except DownloadError as e:
                out = ("error", str(e))
            except Exception as e:  # noqa: BLE001 - report anything to the user
                out = ("error", f"{e.__class__.__name__}: {e}")
            self._results.put((pid, out))

        threading.Thread(target=work, daemon=True).start()

    def _poll(self):
        if not self.winfo_exists():
            return
        try:
            while True:
                pid, (kind, value) = self._results.get_nowait()
                if pid == self._probe_id:
                    self._show_probe(kind, value)
        except queue.Empty:
            pass
        self.after(120, self._poll)

    def _show_probe(self, kind, value):
        if kind == "error":
            self._info(f"{value}. You can still add it.", "danger", "error")
            return
        if kind == "refused":
            self._info(f"{value}.", "danger", "error")
            return
        if kind == "stream":
            r, found = value
            self._offer_qualities(found)
            parts = ["A stream", human_duration(found.seconds)]
            if len(found.variants) > 1:
                parts.append(f"{len(found.variants)} qualities")
            self._info(" · ".join(p for p in parts if p), "success", "check")
            if not self._name_touched:
                self._set_quiet(self.name_var, found.name)
                self._sync_category()
            return
        r: http.ProbeResult = value
        self._probe_size = r.size
        parts = [human_size(r.size) if r.size is not None else "Size unknown"]
        parts.append("resumable" if r.resumable else "can't be resumed if paused")
        if r.content_type:
            parts.append(r.content_type)
        n = self.app.manager.recommended_connections(self.url_var.get().strip(), r.size, r.resumable)
        parts.append(f"{n} connection{'s' if n != 1 else ''} recommended")
        if r.content_type.startswith("text/html"):
            self._info(" · ".join(parts) + " — this looks like a web page, not a file", "warning", "warning")
        else:
            self._info(" · ".join(parts), "success" if r.resumable else "warning", "check" if r.resumable else "warning")
        if not self._name_touched and r.filename:
            self._set_quiet(self.name_var, r.filename)
            self._sync_category()
        if r.size:
            try:
                free = shutil.disk_usage(existing_ancestor(self.folder_var.get() or ".")).free
                if r.size > free:
                    self._info(f"Not enough disk space: needs {human_size(r.size)}, {human_size(free)} free",
                               "danger", "error")
            except OSError:
                pass

    def _offer_qualities(self, found: streams.Look | None):
        """A stream's qualities to choose from, the best first (None: it isn't a stream)."""
        if found is None:
            if self._qualities:
                self._qualities = []
                self._sounds, self._texts = {}, {}
                self.quality_label.grid_remove()
                self.stream_row.grid_remove()
            return
        px = self.theme.px
        choices: dict[str, int] = {}
        for v in found.variants or [hls.Variant("")]:
            size = v.bandwidth * found.seconds / 8
            label = " · ".join(x for x in ("Sound only" if v.sound_only else "", v.label,
                                           i18n.tr("about {size}", size=human_size(size)) if size else "") if x)
            choices.setdefault(label or "As it is", v.bandwidth)
        choices["Only the playlist itself"] = streams.PLAYLIST_ITSELF
        self._qualities = list(choices.values())
        self.quality_box.configure(values=list(choices), height=min(14, len(choices)))
        self.quality_var.set(next(iter(choices)))
        self.quality_label.grid(row=4, column=0, sticky="nw", padx=(0, px(12)), pady=(px(10), 0))
        self.stream_row.grid(row=4, column=1, columnspan=2, sticky="we", pady=px(4))
        best = found.variants[0] if found.variants else hls.Variant("")
        usual = best.sound("")
        self._sounds = {t.label: t.key for t in best.sounds} if len(best.sounds) > 1 else {}
        self._texts = {"None": "", **({"All of them": "all"} if len(best.texts) > 1 else {}), **{t.label: t.key for t in best.texts}} \
            if best.texts else {}
        for widget in (self.sound_label, self.sound_box, self.text_label, self.text_box, self.tracks_row):
            widget.pack_forget()
        if self._sounds:
            self.sound_box.configure(values=list(self._sounds))
            self.sound_var.set(usual.label)
            self.sound_label.pack(side="left", padx=(0, px(8)))
            self.sound_box.pack(side="left", padx=(0, px(18)))
        if self._texts:
            self.text_box.configure(values=list(self._texts))
            self.text_var.set("None")
            self.text_label.pack(side="left", padx=(0, px(8)))
            self.text_box.pack(side="left")
        if self._sounds or self._texts:
            self.tracks_row.pack(fill="x", pady=(px(8), 0))

    def _quality(self) -> int:
        """(0 for the best, which is the first)"""
        i = self.quality_box.current() if self._qualities else 0
        return self._qualities[i] if i > 0 else 0

    # ---------------------------------------------------------------- submit

    def _submit(self, mode: str, start_at: float = 0.0):
        url = self.url_var.get().strip()
        if not downloadable(url):
            show_message(self, self.theme, "Check the address", "Enter a link that starts with http://, https:// or ftp://.",
                         "warning")
            return
        folder = self.folder_var.get().strip()
        if not folder:
            show_message(self, self.theme, "Choose a folder", "Choose where to save the file.", "warning")
            return
        try:
            limit = parse_speed(self.limit_var.get())
        except ValueError:
            show_message(self, self.theme, "Speed limit", "Enter a speed such as 500 KB/s or 2 MB/s.", "warning")
            return
        kind = _CHECKSUM_TO_KIND.get(self.sum_type_var.get(), "")
        problem = validate_checksum(kind, self.sum_var.get())
        if problem:
            show_message(self, self.theme, "Checksum", problem, "warning")
            return
        problem = self.when_done.problem()
        if problem:
            show_message(self, self.theme, "When done", problem, "warning")
            return
        when_done, when_done_target = self.when_done.values()
        manager = self.app.manager
        if manager.find_by_url(url) and not ask_yes_no(
            self, self.theme, "Already in your list", "This address is already in your download list. Add it again?",
            yes="Add again",
        ):
            return
        explicit_folder = self._folder_touched or self._cat_touched or self._folder_ruled
        task = manager.create_task(
            url,
            filename=self.name_var.get().strip() or None,
            folder=folder if explicit_folder else None,
            referer=self.referer_var.get().strip(),
            cookies=self.cookies_var.get().strip(),
            browser_cookies=self._browser_cookies(),
            headers=parse_header_lines(self.headers_text.get()),
            auth_user=self.user_var.get().strip(),
            auth_password=self.pass_var.get(),
            connections=task_connections(chosen_connections(self.conn_var, manager.settings.connections),
                                         manager.settings.connections),
            speed_limit=limit,
            checksum_type=kind,
            checksum_value=self.sum_var.get() if kind else "",
            when_done=when_done,
            when_done_target=when_done_target,
            queue=self.queue_choice.value(),
            sequential=self.sequential_var.get(),
            quality=self._quality(),
            sound=self._sounds.get(self.sound_var.get(), ""),
            subtitles=self._texts.get(self.text_var.get(), ""),
            rules=False,
        )
        if not explicit_folder and os.path.normcase(task.folder) != os.path.normcase(folder):
            task.folder = folder
        task.category = self.cat_var.get() or task.category
        task.login_saved = self._login_from is not None and bool(task.auth_user)
        saved = manager.settings.login_for(url) if task.login_saved else None
        if saved:
            task.auth_key = saved.get("key") or ""
        if self.remember_var.get() and self.user_var.get().strip():
            manager.settings.remember_login(url, self.user_var.get().strip(), self.pass_var.get())
            self.app._save_settings()
        manager.add(task, "queue" if mode == "later" else mode)
        if start_at:
            manager.start_later([task], start_at)
        self.app.after_add(task, mode)
        self.destroy()


# =========================================================================== Batch


class BatchDialog(Dialog):
    def __init__(self, app: "App", items: list[dict] | None = None, text: str = ""):
        super().__init__(app.root, app.theme, "Add several downloads", modal=False, resizable=True)
        self.app = app
        theme, px = app.theme, app.theme.px
        settings = app.manager.settings
        self._items = {i["url"]: i for i in (items or []) if i.get("url")}
        self.folder_var = tk.StringVar(value=settings.download_dir)
        self.sort_var = tk.BooleanVar(value=settings.category_subfolders)
        self.conn_var = tk.StringVar(value=connections_label(settings.connections))
        self.referer_var = tk.StringVar()
        self.mode_var = tk.StringVar(value="start")
        self._after = None

        b = self.body
        b.columnconfigure(1, weight=1)
        b.rowconfigure(2, weight=1)
        ttk.Label(b, text="Add several downloads", style="Title.TLabel").grid(row=0, column=0, columnspan=3, sticky="w")
        ttk.Label(
            b, style="Muted.TLabel", justify="left",
            text="One link per line. A pattern such as https://site.com/photo[001-120].jpg expands to 120 links;\n"
                 "letters work too: disc[a-d].iso",
        ).grid(row=1, column=0, columnspan=3, sticky="w", pady=(px(2), px(10)))
        self.text = _ScrolledText(b, theme, height=12, width=86, mono=True)
        self.text.grid(row=2, column=0, columnspan=3, sticky="nsew")
        initial = text or "\n".join(self._items)
        if not initial:
            clip = app.read_clipboard()
            if clip and any(downloadable(line.strip()) for line in clip.splitlines()):
                initial = clip
        self.text.set(initial)
        self.count_label = ttk.Label(b, text="", style="Muted.TLabel")
        self.count_label.grid(row=3, column=0, columnspan=3, sticky="w", pady=(px(6), px(10)))

        ttk.Label(b, text="Save to").grid(row=4, column=0, sticky="w", padx=(0, px(12)))
        ttk.Entry(b, textvariable=self.folder_var).grid(row=4, column=1, sticky="we", pady=px(3))
        make_button(b, text="Browse…", command=lambda: _browse_folder(self, self.folder_var)).grid(
            row=4, column=2, padx=(px(8), 0))
        ttk.Checkbutton(b, text="Put each file in a category folder (Video, Music, …) inside it",
                        variable=self.sort_var).grid(row=5, column=1, columnspan=2, sticky="w", pady=px(3))
        ttk.Label(b, text="Referer").grid(row=6, column=0, sticky="w", padx=(0, px(12)))
        ttk.Entry(b, textvariable=self.referer_var).grid(row=6, column=1, columnspan=2, sticky="we", pady=px(3))
        opts = ttk.Frame(b)
        opts.grid(row=7, column=1, columnspan=2, sticky="w", pady=px(3))
        ttk.Label(b, text="Connections").grid(row=7, column=0, sticky="w", padx=(0, px(12)))
        connections_choice(opts, self.conn_var).pack(side="left")
        self.queue_choice = _QueueChoice(app, opts, None, app.filter_key[6:] if app.filter_key.startswith("queue:")
                                         else "")
        ttk.Label(b, text="Then").grid(row=8, column=0, sticky="nw", padx=(0, px(12)), pady=(px(8), 0))
        modes = ttk.Frame(b)
        modes.grid(row=8, column=1, columnspan=2, sticky="w", pady=(px(8), 0))
        for value, label in (("start", "Start the queue"), ("queue", "Add to the queue without starting"),
                             ("paused", "Add them paused")):
            ttk.Radiobutton(modes, text=label, value=value, variable=self.mode_var).pack(side="left", padx=(0, px(16)))

        buttons = ttk.Frame(b)
        buttons.grid(row=9, column=0, columnspan=3, sticky="e", pady=(px(18), 0))
        make_button(buttons, text="Cancel", command=self.cancel).pack(side="left")
        self.add_button = make_button(buttons, text="Add", style="Accent.TButton", command=self._submit)
        self.add_button.pack(side="left", padx=(px(8), 0))
        order_buttons(self.theme, buttons)
        self.text.text.bind("<<Modified>>", self._modified)
        self._recount()
        self.show(focus=self.text.text)
        self.minsize(self.winfo_width(), self.winfo_height())

    def _modified(self, _e=None):
        self.text.text.edit_modified(False)
        if self._after:
            self.after_cancel(self._after)
        self._after = self.after(250, self._recount)

    def _links(self) -> tuple[list[str], list[str]]:
        links, bad = [], []
        seen = set()
        for raw in self.text.get().splitlines():
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            try:
                expanded = expand_pattern(line)
            except ValueError as e:
                bad.append(f"{line[:60]} ({e})")
                continue
            for url in expanded:
                if downloadable(url):
                    if url not in seen:
                        seen.add(url)
                        links.append(url)
                else:
                    bad.append(url[:60])
        return links, bad

    def _recount(self):
        self._after = None
        links, bad = self._links()
        text = f"{len(links)} link{'s' if len(links) != 1 else ''} ready"
        if bad:
            text += f" · {len(bad)} line{'s' if len(bad) != 1 else ''} skipped (not http, https or ftp links)"
        self.count_label.configure(text=text)
        self.add_button.configure(text=f"Add {len(links)}" if links else "Add", state="normal" if links else "disabled")

    def _submit(self):
        links, _ = self._links()
        if not links:
            return
        base = self.folder_var.get().strip()
        if not base:
            show_message(self, self.theme, "Choose a folder", "Choose where to save the files.", "warning")
            return
        if len(links) > 500 and not ask_yes_no(self, self.theme, "Add many downloads?",
                                               f"You are about to add {len(links)} downloads.", yes="Add them"):
            return
        manager = self.app.manager
        setting = manager.settings.connections
        conns = task_connections(chosen_connections(self.conn_var, setting), setting)
        mode = self.mode_var.get()
        referer = self.referer_var.get().strip()
        last = None
        for url in links:
            item = self._items.get(url, {})
            name = item.get("filename") or None
            category = category_for(name or guess_filename(url))
            folder = os.path.join(base, category) if self.sort_var.get() else base
            if os.path.normcase(base) == os.path.normcase(manager.settings.download_dir) and                     self.sort_var.get() == manager.settings.category_subfolders:  # (as the settings have it: rules included)
                rule = manager.settings.rule_for(url)
                folder = os.path.expandvars(rule["folder"]) if rule and rule["folder"] else manager.default_folder(category, url)
            task = manager.create_task(url, filename=name, folder=folder, referer=item.get("referer") or referer,
                                       cookies=item.get("cookies", ""), browser_cookies=item.get("cookie_list"),
                                       connections=conns, queue=self.queue_choice.value())
            task.folder_auto = False
            last = manager.add(task, "paused" if mode == "paused" else "queue")
        if mode == "start":
            manager.start_queue(self.queue_choice.value())
        self.app.after_add(last, mode, count=len(links))
        self.destroy()


# =========================================================================== Grab links from a page


class GrabDialog(Dialog):
    """Lists the files a web page links to (see grabber.py), so you can pick which to download: they go to
    the Batch window, for the folder and the queue, each with its page as the Referer."""

    KINDS = ["Compressed", "Video", "Music", "Documents", "Programs", "Images", "Other", "Page"]

    def __init__(self, app: "App", url: str = ""):
        super().__init__(app.root, app.theme, "Grab links from a page", modal=False, resizable=True)
        self.app = app
        theme, px = app.theme, app.theme.px
        if not url:
            clip = (app.read_clipboard() or "").strip()
            if http_only(clip):
                url = clip
        self.url_var = tk.StringVar(value=url)
        self.depth_var = tk.StringVar(value="0")
        self.filter_var = tk.StringVar()
        self.kind_vars = {k: tk.BooleanVar(value=k != "Page") for k in self.KINDS}
        self._kind_boxes: dict[str, ttk.Checkbutton] = {}
        self._found: list[grabber.Found] = []
        self._shown: list[grabber.Found] = []
        self._results: queue.Queue = queue.Queue()
        self._stop: threading.Event | None = None
        self._search = 0

        b = self.body
        b.columnconfigure(1, weight=1)
        b.rowconfigure(5, weight=1)
        ttk.Label(b, text="Grab links from a page", style="Title.TLabel").grid(row=0, column=0, columnspan=3, sticky="w")
        ttk.Label(b, text="Lists the files a web page links to, so you can pick which to download. Links a page "
                          "builds with JavaScript can't be seen.", style="Muted.TLabel").grid(
            row=1, column=0, columnspan=3, sticky="w", pady=(px(2), px(12)))
        ttk.Label(b, text="Page").grid(row=2, column=0, sticky="w", padx=(0, px(12)))
        url_entry = ttk.Entry(b, textvariable=self.url_var, width=70)
        url_entry.grid(row=2, column=1, sticky="we", pady=px(3))
        self.find_button = make_button(b, text="Find links", style="Accent.TButton", command=self._find_or_stop)
        self.find_button.grid(row=2, column=2, sticky="we", padx=(px(8), 0))
        deep = ttk.Frame(b)
        deep.grid(row=3, column=1, columnspan=2, sticky="w", pady=px(3))
        ttk.Label(deep, text="Also look in the pages it links to on the same site,").pack(side="left")
        ttk.Spinbox(deep, from_=0, to=grabber.MAX_DEPTH, textvariable=self.depth_var, width=3).pack(
            side="left", padx=px(6))
        ttk.Label(deep, text="levels deep").pack(side="left")

        kinds = ttk.Frame(b)
        kinds.grid(row=4, column=0, columnspan=3, sticky="we", pady=(px(10), px(6)))
        for k in self.KINDS:
            box = ttk.Checkbutton(kinds, text="Pages" if k == "Page" else k, variable=self.kind_vars[k],
                                  command=self._refill)
            box.pack(side="left", padx=(0, px(10)))
            self._kind_boxes[k] = box
        ttk.Entry(kinds, textvariable=self.filter_var, width=18).pack(side="right")
        ttk.Label(kinds, text="Containing").pack(side="right", padx=(0, px(6)))
        self.filter_var.trace_add("write", lambda *a: self._refill())

        table = ttk.Frame(b)
        table.grid(row=5, column=0, columnspan=3, sticky="nsew")
        table.columnconfigure(0, weight=1)
        table.rowconfigure(0, weight=1)
        self.list = ttk.Treeview(table, columns=("name", "kind", "address"), show="headings",
                                 height=8 if app.theme.modern_layout else 10,
                                 selectmode="extended")
        for col, title, width in (("name", "Name", 230), ("kind", "Type", 100), ("address", "Address", 420)):
            self.list.heading(col, text=title, anchor="w")
            self.list.column(col, width=px(width), stretch=col == "address")
        bar = ttk.Scrollbar(table, orient="vertical", command=self.list.yview)
        self.list.configure(yscrollcommand=bar.set)
        self.list.grid(row=0, column=0, sticky="nsew")
        bar.grid(row=0, column=1, sticky="ns")
        self.list.bind("<<TreeviewSelect>>", lambda e: self._sync_button())
        self.status = ttk.Label(b, text="", style="Muted.TLabel")
        self.status.grid(row=6, column=0, columnspan=3, sticky="w", pady=(px(6), 0))

        buttons = ttk.Frame(b)
        buttons.grid(row=7, column=0, columnspan=3, sticky="e", pady=(px(16), 0))
        make_button(buttons, text="Close", command=self.cancel).pack(side="left")
        make_button(buttons, text="Select all", command=self._select_all).pack(side="left", padx=(px(8), 0))
        self.add_button = make_button(buttons, text="Add…", style="Accent.TButton", command=self._add)
        self.add_button.pack(side="left", padx=(px(8), 0))
        order_buttons(self.theme, buttons)
        self.add_button.why = "Find the links on a page first, then pick the ones to download."
        url_entry.bind("<Return>", lambda e: self._find_or_stop())
        self._sync_button()
        self._poll()
        self.show(focus=url_entry)
        self.minsize(self.winfo_width(), self.winfo_height())
        if url:
            self.after(50, self._find_or_stop)

    def destroy(self):
        if self._stop is not None:
            self._stop.set()
        super().destroy()

    # ---- searching

    def _find_or_stop(self):
        if self._stop is not None:  # searching: this is the Stop button
            self._stop.set()
            return
        url = self.url_var.get().strip()
        if not http_only(url):
            self._say("Enter the address of a web page, starting with http:// or https://", "Warning.TLabel")
            return
        settings = self.app.manager.settings
        opts = self.app.manager.transport_options()
        opts.timeout = min(opts.timeout, 20)
        depth = int_value(self.depth_var, 0, grabber.MAX_DEPTH, 0)
        stop = self._stop = threading.Event()
        self._search += 1
        search, results = self._search, self._results

        def headers_for(address):
            saved = settings.login_for(address)
            user, password = (saved["user"], unprotect_secret(saved["secret"])) if saved else ("", "")
            return request_parts(settings, address, "", "", user, password, {}, None, True)

        def work():
            try:
                found, problems = grabber.grab(url, headers_for, opts, depth, stop,
                                               progress=lambda pages, files: results.put((search, "progress",
                                                                                          (pages, files))))
                results.put((search, "done", (found, problems)))
            except DownloadError as e:
                results.put((search, "error", str(e)))
            except Exception as e:  # noqa: BLE001 - say what happened, whatever it was
                results.put((search, "error", f"{e.__class__.__name__}: {e}"))

        self.find_button.configure(text="Stop")
        self._say("Reading the page…")
        threading.Thread(target=work, daemon=True, name="ds-grab").start()

    def _poll(self):
        if not self.winfo_exists():
            return
        try:
            while True:
                search, kind, value = self._results.get_nowait()
                if search == self._search:
                    self._result(kind, value)
        except queue.Empty:
            pass
        self.after(100, self._poll)

    def _result(self, kind: str, value):
        if kind == "progress":
            pages, files = value
            self._say(f"Reading pages… {pages} read, {files} file{'s' if files != 1 else ''} found so far")
            return
        stopped = self._stop is not None and self._stop.is_set()
        self._stop = None
        self.find_button.configure(text="Find links")
        if kind == "error":
            self._say(f"{value}.", "Danger.TLabel")
            return
        found, problems = value
        self._found = found
        files = sum(1 for f in found if not f.is_page)
        pages = {f.page for f in found}
        text = f"Found {files} file{'s' if files != 1 else ''}"
        text += f" on {len(pages)} page{'s' if len(pages) != 1 else ''}" if pages else ""
        if stopped:
            text += " (stopped early)"
        if problems:
            text += f" · {len(problems)} page{'s' if len(problems) != 1 else ''} couldn't be read"
        self._say(text, "Muted.TLabel" if files else "Warning.TLabel")
        counts = {k: 0 for k in self.KINDS}
        for f in found:
            counts[f.category if f.category in counts else "Other"] += 1
        for k, box in self._kind_boxes.items():
            box.configure(text=f"{'Pages' if k == 'Page' else k} ({counts[k]})")
        self._refill()

    def _say(self, text: str, style: str = "Muted.TLabel"):
        self.status.configure(text=text, style=style)

    # ---- choosing

    def _refill(self):
        words = self.filter_var.get().strip().lower()
        wanted = {k for k, v in self.kind_vars.items() if v.get()}
        self._shown = [f for f in self._found
                       if (f.category if f.category in self.kind_vars else "Other") in wanted
                       and (not words or words in f.url.lower() or words in f.text.lower())]
        self.list.delete(*self.list.get_children())
        for i, f in enumerate(self._shown):
            self.list.insert("", "end", iid=str(i), values=(f.name, "Page" if f.is_page else f.category, f.url))
        self._sync_button()

    def _select_all(self):
        self.list.selection_set(self.list.get_children())

    def _chosen(self) -> list:
        picked = [self._shown[int(i)] for i in self.list.selection()]
        return picked or list(self._shown)

    def _sync_button(self):
        picked, shown = len(self.list.selection()), len(self._shown)
        n = picked or shown
        self.add_button.configure(text=f"Add {n}…" if n else "Add…")
        self.add_button.state(["!disabled"] if n else ["disabled"])

    def _add(self):
        chosen = self._chosen()
        if not chosen:
            return
        self.app.batch_dialog(items=[{"url": f.url, "referer": f.page} for f in chosen])
        self.destroy()


# =========================================================================== Settings


def browse_key(parent, var: tk.StringVar) -> None:
    folder = Path.home() / ".ssh"
    path = filedialog.askopenfilename(parent=parent, title="Choose an SSH key (the private one)",
                                      initialdir=str(folder if folder.is_dir() else Path.home()))
    if path:
        var.set(os.path.normpath(path))


class LicenceDialog(Dialog):
    """Downstream's licence, and the notices of what's in the program with it."""

    def __init__(self, master, theme):
        super().__init__(master, theme, "Licence")
        px, b = theme.px, self.body
        ttk.Label(b, text="Licence", style="Title.TLabel").pack(anchor="w")
        ttk.Label(b, style="Muted.TLabel", justify="left", wraplength=px(560),
                  text=f"{licences.COPYRIGHT}. Downstream is free software: you can share it and change it under the terms of the "
                       f"{licences.NAME}. It comes with no warranty. The program files also carry Python and the libraries in it, "
                       "each under its own licence, and the EG Tessel typeface, under the SIL Open Font License 1.1.").pack(
            anchor="w", pady=(px(2), px(12)))
        nb = make_notebook(b)
        nb.pack(fill="both", expand=True)
        for title, text in (("Downstream", licences.own()), ("Python and its libraries", licences.python()),
                            ("EG Tessel", licences.typeface())):
            page = ttk.Frame(nb, padding=px(8))
            nb.add(page, text=title)
            box = _ScrolledText(page, theme, height=16, width=78, mono=True, readonly=True)
            box.set(text)
            box.pack(fill="both", expand=True)
        buttons = ttk.Frame(b)
        buttons.pack(anchor="e", pady=(px(16), 0))
        make_button(buttons, text="Close", style="Accent.TButton", command=self.cancel).pack(side="left")


class LoginDialog(Dialog):
    """A login to save for a site. show() returns (site, user, password, whether it may be sent unencrypted, its key
    file), or None."""

    def __init__(self, master, theme):
        super().__init__(master, theme, "Save a login")
        px = theme.px
        b = self.body
        b.columnconfigure(1, weight=1)
        ttk.Label(b, text="Save a login", style="Title.TLabel").grid(row=0, column=0, columnspan=2, sticky="w")
        ttk.Label(b, text="Used for downloads from this site and its subdomains.", style="Muted.TLabel").grid(
            row=1, column=0, columnspan=2, sticky="w", pady=(px(2), px(12)))
        self.site_var, self.user_var, self.pass_var = tk.StringVar(), tk.StringVar(), tk.StringVar()
        first = None
        for r, (label, var, show) in enumerate((("Site", self.site_var, ""), ("Username", self.user_var, ""),
                                               ("Password", self.pass_var, "•")), start=2):
            ttk.Label(b, text=label).grid(row=r, column=0, sticky="w", padx=(0, px(12)), pady=px(3))
            entry = ttk.Entry(b, textvariable=var, show=show, width=36)
            entry.grid(row=r, column=1, sticky="we", pady=px(3))
            first = first or entry
        ttk.Label(b, text="e.g. files.example.com, or example.com for all of its subdomains", style="Small.TLabel").grid(
            row=5, column=1, sticky="w")
        self.key_var = tk.StringVar()
        ttk.Label(b, text="Key file").grid(row=6, column=0, sticky="w", padx=(0, px(12)), pady=px(3))
        keys = ttk.Frame(b)
        keys.grid(row=6, column=1, sticky="we", pady=px(3))
        ttk.Entry(keys, textvariable=self.key_var).pack(side="left", fill="x", expand=True)
        make_button(keys, text="Browse…", command=lambda: browse_key(self, self.key_var)).pack(side="left", padx=(px(8), 0))
        ttk.Label(b, text="For SFTP, instead of a password. The password is then the key's own.", style="Small.TLabel").grid(
            row=7, column=1, sticky="w")
        self.plain_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(b, text="Also send it unencrypted (http, ftp), where others could read it",
                        variable=self.plain_var).grid(row=8, column=0, columnspan=2, sticky="w", pady=(px(10), 0))
        buttons = ttk.Frame(b)
        buttons.grid(row=9, column=0, columnspan=2, sticky="e", pady=(px(16), 0))
        make_button(buttons, text="Cancel", command=self.cancel).pack(side="left")
        make_button(buttons, text="Save", style="Accent.TButton", command=self._ok).pack(side="left", padx=(px(8), 0))
        order_buttons(theme, buttons)
        self.bind("<Return>", lambda e: self._ok())
        self._first = first

    def show(self, focus=None, wait=None):
        return super().show(focus=focus or self._first, wait=wait)

    def _ok(self):
        site, user = site_of(self.site_var.get()), self.user_var.get().strip()
        if not site or not user:
            show_message(self, self.theme, "Save a login", "Enter the site and the username.", "warning")
            return
        self.result = (site, user, self.pass_var.get(), self.plain_var.get(), self.key_var.get().strip())
        self.destroy()


# What can hide this PC's address from sites (Settings.hide_with), and what each means.
HIDE_LABELS = {"none": "Nothing: sites see it", "tor": "Tor", "proxy": "The proxy in Connection",
               "vpn": "My VPN's connection only"}
HIDE_NOTES = {
    "none": "Sites see this PC's address, as they do in a browser.",
    "tor": "Through Tor on this PC, 4 connections at most. Downloads wait while it isn't open.",
    "proxy": "Through that proxy (a SOCKS one looks up names too), and no other way.",
    "vpn": "Downloads wait while it's down. Use a VPN that covers name lookups (DNS) too.",
}

THEME_LABELS = {"dark": "Dark", "light": "Light", "system": "Same as Windows"}

# The icons of the Settings pages.
PAGE_GLYPHS = {"general": "settings", "downloads": "download", "automatic": "bolt", "appearance": "paint", "window": "window", "accessibility": "person",
               "connection": "globe",
               "limits": "speed", "privacy": "shield", "logins": "lock", "browser": "link", "scheduler": "calendar", "advanced": "apps",
               "updates": "refresh", "about": "info"}


class _Filled(dict):
    """Settings' choices, by name: one asked for from a page not filled yet fills the pages left first (see
    SettingsDialog.build_all)."""

    def __init__(self, dialog: "SettingsDialog"):
        super().__init__()
        self.dialog = dialog

    def __missing__(self, key):
        if self.dialog.fill_rest() and key in self:
            return self[key]
        raise KeyError(key)


class SettingsDialog(Dialog):
    def __init__(self, app: "App", tab: str = "general"):
        super().__init__(app.root, app.theme, "Settings")
        self.app = app
        s = app.manager.settings
        px = app.theme.px
        self.v: dict[str, tk.Variable] = _Filled(self)

        def var(name, value=None, kind=None):
            value = getattr(s, name) if value is None else value
            if kind is None:
                kind = tk.BooleanVar if isinstance(value, bool) else tk.StringVar
            v = kind(value=value if kind is tk.BooleanVar else str(value))
            self.v[name] = v
            return v

        self.own: dict[str, tuple] = _Filled(self)  # the choices on customize.py's pages: name -> (variable, its values' labels)
        self.own_keys, self.own_categories = dict(s.keys), [dict(c) for c in s.categories]
        self.notify = {"toast_corner": tk.StringVar(value=s.toast_corner), "quiet_fullscreen": tk.BooleanVar(value=s.quiet_fullscreen),
                       "sound_done": tk.StringVar(value=s.sound_done), "sound_failed": tk.StringVar(value=s.sound_failed)}
        tabs = {}
        pages = [("general", "General"), ("downloads", "Downloads"), ("automatic", "Automatic"), ("appearance", "Appearance"),
                 ("window", "Window"), ("accessibility", "Accessibility"), ("connection", "Connection"), ("limits", "Limits"),
                 ("privacy", "Privacy"), ("logins", "Sites and logins"), ("browser", "Browser"), ("scheduler", "Scheduler"), ("advanced", "Advanced"),
                 ("updates", "Updates"), ("about", "About")]
        nb = self.notebook = self._shell(pages)
        for key, label in pages:
            frame = ttk.Frame(nb)
            frame.columnconfigure(1, weight=1)
            nb.add(frame, text=label)
            tabs[key] = frame

        # The pages are filled as they're needed: the one asked for (and those before it) now, the rest a moment after
        # the window shows, a page at a time, so it opens at once. (Filling all fifteen took a second.)
        self._tabs, self._built, self._building, self._more = tabs, set(), False, None
        self._pages_left = self._build_pages(tabs, var)
        self._at_first = None
        self._build_until(tab if tab in tabs else "general")

        buttons = self._footer
        make_button(buttons, text="Cancel", command=self.cancel).pack(side="left")
        make_button(buttons, text="Save", style="Accent.TButton", command=self._save).pack(side="left", padx=(px(8), 0))
        order_buttons(self.theme, buttons)
        self._shortcuts_at_first = {place: bool(sv.get()) for place, sv in self.shortcut_vars.items()}
        self._first_values = self._values()
        self.protocol("WM_DELETE_WINDOW", self._close)
        self.bind("<Escape>", lambda e: self._close())
        nb.select(list(tabs).index(tab) if tab in tabs else 0)
        if tab == "updates":  # (Help > Check for updates)
            self.after(150, self._update_action)
        self.bind("<Motion>", lambda e: self.__dict__.__setitem__("_moved_at", time.perf_counter()), add="+")
        self._more = self.after(self.FILL_AFTER, self._build_more)
        self.show()

    # ---- filling the pages

    FILL_AFTER = 300  # ms after opening before the other pages are filled (the window has arrived by then)

    def _build_pages(self, tabs: dict, var):
        """Fill the pages, one at a time and in this order (a page may use what an earlier one made): yields each page's
        key once it's filled. See _build_until."""
        app, s, px = self.app, self.app.manager.settings, self.app.theme.px
        yield from self._fill_pages(tabs, var)
        customize.fill_window(self, tabs["window"], var)
        yield "window"
        self._fill_accessibility(tabs["accessibility"], var)
        yield "accessibility"
        self._fill_privacy(tabs["privacy"], var)
        yield "privacy"

        # ---- Limits: speed by time of day, and a data cap
        lm = tabs["limits"]
        lm.columnconfigure(0, weight=1)
        ttk.Label(lm, text="Speed by time of day", style="Bold.TLabel").grid(row=0, column=0, columnspan=2, sticky="w")
        ttk.Label(lm, justify="left", style="Small.TLabel", wraplength=px(500),
                  text="During these hours the total speed is limited to the speed given, instead of the usual "
                       "limit (Settings > Connection). The first rule that covers the time is used.").grid(
            row=1, column=0, columnspan=2, sticky="w", pady=(px(2), px(8)))
        self._rules = [dict(r) for r in s.speed_rules]
        self.rules_list = ttk.Treeview(lm, columns=("days", "hours", "limit"), show="headings",
                                       height=4,
                                       selectmode="browse")
        self.rules_list.configure(height=3)
        self.rules_list.said = True
        for col, title, width in (("days", "Days", 140), ("hours", "Hours", 160), ("limit", "Speed", 100)):
            self.rules_list.heading(col, text=title, anchor="w")
            self.rules_list.column(col, width=px(width))
        self.rules_list.grid(row=2, column=0, sticky="nsew")
        self._rules_note = self._empty_note(self.rules_list, "No speed limits by time of day yet.")
        side = ttk.Frame(lm)
        side.grid(row=2, column=1, sticky="n", padx=(px(10), 0))
        make_button(side, text="Add…", command=self._add_rule).pack(fill="x")
        make_button(side, text="Remove", command=self._remove_rule).pack(fill="x", pady=(px(6), 0))
        self._fill_rules()
        ttk.Separator(lm).grid(row=3, column=0, columnspan=2, sticky="we", pady=px(14))
        ttk.Label(lm, text="Data cap", style="Bold.TLabel").grid(row=4, column=0, columnspan=2, sticky="w")
        cap = ttk.Frame(lm)
        cap.grid(row=5, column=0, columnspan=2, sticky="w", pady=(px(6), 0))
        ttk.Checkbutton(cap, text="Stop downloading after", variable=var("cap_enabled")).pack(side="left")
        self.cap_var = tk.StringVar(value=human_size(s.cap_bytes, step=1024))
        ttk.Entry(cap, textvariable=self.cap_var, width=10).pack(side="left", padx=(px(8), px(8)))
        self.cap_period_var = tk.StringVar(value=CAP_PERIODS[s.cap_period])
        ttk.Combobox(cap, textvariable=self.cap_period_var, values=list(CAP_PERIODS.values()), state="readonly",
                     width=10).pack(side="left")
        used, cap_bytes, period, _ = app.manager.cap_status()
        so_far = f"{human_size(used)} so far {'today' if period == 'day' else 'this month'}. "
        ttk.Label(lm, justify="left", style="Small.TLabel", wraplength=px(500),
                  text=so_far + "Once the cap is reached, the queue waits for the next day or month; a download you "
                       "resume yourself still goes. Count it the way your provider does: this counts only what "
                       "Downstream downloads.").grid(row=6, column=0, columnspan=2, sticky="w", pady=(px(6), 0))
        ttk.Separator(lm).grid(row=7, column=0, columnspan=2, sticky="we", pady=px(12))
        ttk.Label(lm, text="Making way", style="Bold.TLabel").grid(row=8, column=0, columnspan=2, sticky="w")
        row = ttk.Frame(lm)
        row.grid(row=9, column=0, columnspan=2, sticky="we", pady=(px(6), 0))
        self.meanwhile = {name: var(name) for name in ("pause_metered", "pause_battery", "battery_level", "yield_screen", "yield_others")}
        self.meanwhile["yield_speed"] = tk.StringVar(value=speed_label(s.yield_speed))
        make_button(row, text="Waiting and slowing down…", command=lambda: customize.MeanwhileDialog(
            self, self.theme, self.meanwhile).show()).pack(side="left")
        ttk.Label(row, text="For metered internet, the battery, games, other programs.", style="Small.TLabel").pack(
            side="left", padx=(px(12), 0))
        yield "limits"

        # ---- Logins
        lg = tabs["logins"]
        lg.columnconfigure(0, weight=1)
        lg.columnconfigure(1, weight=0)
        ttk.Label(lg, text="Rules", style="Bold.TLabel").grid(row=0, column=0, columnspan=2, sticky="w")
        ttk.Label(lg, justify="left", style="Small.TLabel", wraplength=px(500),
                  text="A site's own folder, number of connections, speed limit, or how many of its downloads run at the same "
                       "time.").grid(row=1, column=0, columnspan=2, sticky="w", pady=(px(2), px(6)))
        self._site_rules = [dict(x) for x in s.site_rules]
        self.sites_list = ttk.Treeview(lg, columns=("site", "what"), show="headings", height=3, selectmode="browse")
        self.sites_list.said = True
        for col, title, width in (("site", "Site", 150), ("what", "What's different", 250)):
            self.sites_list.heading(col, text=title, anchor="w")
            self.sites_list.column(col, width=px(width))
        self.sites_list.grid(row=2, column=0, sticky="nsew")
        self.sites_list.bind("<Double-1>", lambda e: self._edit_site_rule())
        self._sites_note = self._empty_note(self.sites_list, "No rules for sites yet.")
        side = ttk.Frame(lg)
        side.grid(row=2, column=1, sticky="n", padx=(px(10), 0))
        for text, run in (("Add…", self._add_site_rule), ("Edit…", self._edit_site_rule), ("Remove", self._remove_site_rule)):
            make_button(side, text=text, command=run).pack(fill="x", pady=(0, px(6)))
        self._fill_site_rules()
        ttk.Label(lg, text="Saved logins", style="Bold.TLabel").grid(row=3, column=0, columnspan=2, sticky="w", pady=(px(10), 0))
        lg = ttk.Frame(lg)
        lg.grid(row=4, column=0, columnspan=2, sticky="nsew")
        lg.columnconfigure(0, weight=1)
        lg.rowconfigure(1, weight=1)
        ttk.Label(lg, justify="left", style="Small.TLabel", wraplength=px(500),
                  text="Used for downloads from its site and the site's subdomains, unless the download has its own. "
                       "Encrypted for your Windows account, and only sent encrypted unless you allow more.").grid(
            row=0, column=0, columnspan=2, sticky="w", pady=(px(2), px(6)))
        self._logins = [dict(e) for e in s.site_logins]
        self.logins_list = ttk.Treeview(lg, columns=("site", "user"), show="headings", height=3, selectmode="browse")
        self.logins_list.heading("site", text="Site", anchor="w")
        self.logins_list.heading("user", text="Username", anchor="w")
        self.logins_list.column("site", width=px(230))
        self.logins_list.column("user", width=px(170))
        self.logins_list.grid(row=1, column=0, sticky="nsew")
        self._logins_note = self._empty_note(self.logins_list, "No saved logins yet.")
        side = ttk.Frame(lg)
        side.grid(row=1, column=1, sticky="n", padx=(px(10), 0))
        make_button(side, text="Add…", command=self._add_login).pack(fill="x")
        make_button(side, text="Remove", command=self._remove_login).pack(fill="x", pady=(px(6), 0))
        self._fill_logins()
        yield "logins"

        # ---- Browser: extensions made for aria2, and Downstream's own (work in progress, off for now: see
        # integration/__init__.py)
        self._fill_catcher(tabs["browser"], var("aria2_enabled"), var("browser_show_dialog"))
        if BROWSER_EXTENSION:
            br = ttk.Frame(tabs["browser"])
            br.grid(row=30, column=0, columnspan=3, sticky="we", pady=(px(16), 0))
            br.columnconfigure(1, weight=1)
            ttk.Checkbutton(br, text="Accept downloads from the browser extension",
                            variable=var("browser_integration")).grid(row=0, column=0, columnspan=3, sticky="w")
            ttk.Separator(br).grid(row=4, column=0, columnspan=3, sticky="we", pady=px(12))
            ttk.Label(br, text="Your browsers", style="Bold.TLabel").grid(row=5, column=0, columnspan=3, sticky="w")
            ttk.Label(br, justify="left", style="Small.TLabel", wraplength=px(500),
                      text="Each browser needs the Downstream extension once. After that, every download you start in "
                           "it goes to Downstream, as long as Downstream is running.").grid(
                row=6, column=0, columnspan=3, sticky="w", pady=(px(2), px(8)))
            rows = ttk.Frame(br)
            rows.grid(row=7, column=0, columnspan=3, sticky="we")
            rows.columnconfigure(1, weight=1)
            self._fill_browsers(rows)
            ttk.Checkbutton(br, text="Start Downstream when I sign in to Windows, so it's always ready",
                            variable=self.v["launch_at_startup"]).grid(row=8, column=0, columnspan=3, sticky="w",
                                                                       pady=(px(10), 0))
            ttk.Separator(br).grid(row=9, column=0, columnspan=3, sticky="we", pady=px(12))
            ttk.Label(br, text="Extension folder").grid(row=10, column=0, sticky="w", padx=(0, px(12)))
            ext = str(app.extension_folder())
            self._ext_var = tk.StringVar(value=ext)  # kept on self: a freed StringVar empties its entry
            ttk.Entry(br, textvariable=self._ext_var, state="readonly", width=40).grid(row=10, column=1, sticky="we")
            make_button(br, text="Open folder", command=lambda: winapi.open_path(ext)).grid(row=10, column=2, padx=(px(8), 0))
            ttk.Label(br, justify="left", style="Small.TLabel", wraplength=px(500),
                      text="For another Chromium browser, load this folder from its extensions page with Developer "
                           "mode on. The extension also adds “Download with Downstream” to link menus, and sends the "
                           "page's cookies so downloads that need you to be signed in keep working.").grid(
                row=11, column=0, columnspan=3, sticky="w", pady=(px(8), 0))
        yield "browser"

        # ---- Scheduler
        sc = tabs["scheduler"]
        ttk.Checkbutton(sc, text="Start and stop the queue on a schedule", variable=var("sched_enabled")).grid(
            row=0, column=0, columnspan=3, sticky="w")
        ttk.Label(sc, text="Clock").grid(row=1, column=0, sticky="w", padx=(0, px(12)), pady=(px(10), px(3)))
        self.clock_labels = clock_labels()
        self.clock_var = tk.StringVar(value=self.clock_labels[s.clock])
        ttk.Combobox(sc, textvariable=self.clock_var, values=list(self.clock_labels.values()), state="readonly",
                     width=24).grid(row=1, column=1, columnspan=2, sticky="w", pady=(px(10), px(3)))
        self._twelve = clock.twelve_hour(s.clock)
        self.sched_vars: dict[str, tuple[tk.StringVar, tk.StringVar, ttk.Combobox]] = {}
        self._sched_hints: dict[str, ttk.Label] = {}
        for r, (kind, label, hint) in enumerate((("start", "Start the queue at", None),
                                                 ("stop", "Stop the queue at", "Leave empty to never stop")), start=2):
            ttk.Label(sc, text=label).grid(row=r, column=0, sticky="w", padx=(0, px(12)), pady=px(3))
            box = ttk.Frame(sc)
            box.grid(row=r, column=1, columnspan=2, sticky="w", pady=px(3))
            text, ampm = clock.split(getattr(s, f"sched_{kind}"), self._twelve)
            text_var, ampm_var = tk.StringVar(value=text), tk.StringVar(value=ampm or "AM")
            ttk.Entry(box, textvariable=text_var, width=8).pack(side="left")
            half = ttk.Combobox(box, textvariable=ampm_var, values=["AM", "PM"], state="readonly", width=4)
            self.sched_vars[kind] = (text_var, ampm_var, half)
            self._sched_hints[kind] = ttk.Label(box, text=hint or "", style="Small.TLabel")
            self._sched_hints[kind].pack(side="left", padx=(px(10), 0))
        self.clock_var.trace_add("write", lambda *_: self._change_clock())
        self._show_clock()
        ttk.Label(sc, text="On these days").grid(row=4, column=0, sticky="w", padx=(0, px(12)), pady=px(3))
        days = ttk.Frame(sc)
        days.grid(row=4, column=1, columnspan=2, sticky="w")
        self.day_vars = []
        for i, name in enumerate(("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")):
            dv = tk.BooleanVar(value=i in s.sched_days)
            ttk.Checkbutton(days, text=name, variable=dv).pack(side="left", padx=(0, px(8)))
            self.day_vars.append(dv)
        # The computer's own clock and time zone, live: the schedule runs by it.
        self.clock_note = ttk.Label(sc, style="Small.TLabel", wraplength=px(395), justify="left")
        self.clock_note.grid(row=5, column=1, columnspan=2, sticky="w", pady=(px(6), 0))
        self._tick_clock()
        ttk.Checkbutton(sc, text="Start the queue when Downstream opens", variable=var("queue_at_start")).grid(
            row=6, column=0, columnspan=3, sticky="w", pady=(px(12), 0))
        ttk.Separator(sc).grid(row=9, column=0, columnspan=3, sticky="we", pady=px(12))
        ttk.Label(sc, text="When everything is done").grid(row=10, column=0, sticky="w", padx=(0, px(12)))
        self.after_var = tk.StringVar(value=AFTER_LABELS[s.on_queue_complete])
        ttk.Combobox(sc, textvariable=self.after_var, values=list(AFTER_LABELS.values()), state="readonly",
                     width=28).grid(row=10, column=1, columnspan=2, sticky="w")
        ttk.Label(sc, style="Small.TLabel", wraplength=px(395), justify="left",
                  text="Sleep and shut down give you 60 seconds to cancel, then switch back to “Do nothing”.").grid(
            row=11, column=1, columnspan=2, sticky="w", pady=(px(6), 0))
        yield "scheduler"

        self._fill_updates(tabs["updates"], var("check_updates"))
        yield "updates"
        self._fill_about(tabs["about"])
        yield "about"

    @staticmethod
    def _startup_plays(look: str | None, kept: str) -> bool:
        """Whether the startup animation has a say: only the looks with one, and not while movement is kept to a
        minimum (kept: Reduce movement, as saved: system, on or off)."""
        less = not winapi.animations_on() if kept == "system" else kept == "on"
        return look in ("modernized", "modern") and not less

    def _build_until(self, key: str) -> None:
        """Fill the pages up to this one (with those before it: see _build_pages)."""
        while self._pages_left is not None and key not in self._built:
            self._build_next()

    def build_all(self) -> None:
        """Fill every page still empty (to search them all, or read what's chosen on them)."""
        while self._pages_left is not None:
            self._build_next()

    def _build_next(self) -> None:
        self._building = True
        try:
            key = next(self._pages_left, None)
        finally:
            self._building = False
        if key is None:
            self._pages_left = None
            if self._more is not None:
                self.after_cancel(self._more)
                self._more = None
            # (the settings as the pages read them: sizes and times rounded as shown. Unless something was changed
            # before the last page was filled: then whatever differs from the settings counts, see _changed)
            chosen = self._chosen(quiet=True)
            self._at_first = chosen if self._values(self._first_values) == self._first_values else None
            return
        self._built.add(key)
        cards.lay(self.theme, self._tabs[key])  # (Modernized: each group of settings on a card)
        first = self.__dict__.get("_first_values")
        if first is not None:  # (what this page holds as it's made, as for those made at first: see _close)
            for name, value in self._values().items():
                first.setdefault(name, value)

    STILL = 0.35  # s the pointer has been still before the next page is filled (filling one holds the window a moment)

    def _build_more(self) -> None:
        """Fill the next page while the window is open, and the pointer still: what's done with it never waits."""
        self._more = None
        if self._pages_left is None or not self.winfo_exists():
            return
        if time.perf_counter() - self.__dict__.get("_moved_at", 0.0) < self.STILL:
            self._more = self.after(120, self._build_more)
            return
        self._build_next()
        if self._pages_left is not None:
            self._more = self.after(30, self._build_more)  # (time to draw and answer in between)

    def _values(self, only: dict | None = None) -> dict:
        """What the pages hold now: each of their variables' value, and the lists changed in windows of their own."""
        found: dict[str, object] = {}

        def walk(x, depth: int) -> None:
            if isinstance(x, tk.Variable):
                try:
                    found[str(x)] = str(self.tk.globalgetvar(str(x)))
                except tk.TclError:
                    found[str(x)] = None
            elif depth < 3 and isinstance(x, dict):
                for y in x.values():
                    walk(y, depth + 1)
            elif depth < 3 and isinstance(x, (list, tuple)):
                for y in x:
                    walk(y, depth + 1)

        for name, value in list(self.__dict__.items()):
            if name in ("_logins", "_rules", "_site_rules", "own_keys", "own_categories"):
                found[name] = repr(value)
            elif name != "children" and isinstance(value, (tk.Variable, dict, list, tuple)):
                walk(value, 0)
        return found if only is None else {k: found.get(k) for k in only}

    def fill_rest(self) -> bool:
        """Fill the pages left, unless they're all filled or being filled now; whether it did."""
        d = self.__dict__
        if d.get("_pages_left") is None or d.get("_building"):
            return False
        self.build_all()
        return True

    def __getattr__(self, name: str):
        # Something on a page not filled yet: fill the rest, then look again. (Python only asks here for what isn't there;
        # what other windows look for on any window isn't on the pages.)
        if name.startswith(("__", "_ds", "_app_", "_timers")) or not self.fill_rest():
            raise AttributeError(name)
        return getattr(self, name)


    # ---- the window: the pages down the left, the one chosen on the right

    def _shell(self, pages: list[tuple[str, str]]) -> ttk.Notebook:
        """Build the frame of the window; returns the notebook (its own tabs hidden) the pages go in."""
        theme, px, c = self.theme, self.theme.px, self.theme.c
        self.body.configure(padding=0)
        self.body.columnconfigure(1, weight=1)
        self.body.rowconfigure(0, weight=1)
        left = tk.Frame(self.body, bg=c["surface"])
        left.grid(row=0, column=0, sticky="ns")
        left.rowconfigure(2, weight=1)
        ttk.Label(left, text="Settings", style="SurfacePage.TLabel").grid(row=0, column=0, sticky="w",
                                                                         padx=px(18), pady=(px(18), px(2)))
        order = [key for key, _ in pages]
        items = [(key, PAGE_GLYPHS[key], label) for key, label in pages]

        def choose(key):
            self.search.close()
            self._build_until(key)
            moved = nb.index("current") != order.index(key)
            self.notebook.select(order.index(key))
            if moved:
                self._page_moved()

        if theme.modern:
            from . import fx
            from .modern import ModernSidebar

            nav = ModernSidebar(left, theme, fx.clock_for(self), [("", items)], choose, width=px(200), reveal=self.reveal,
                                item_height=31)
            size = (570, 486)
        else:
            nav = SideNav(left, theme, items, choose, width=px(200 if theme.modern_layout else 176))
            tk.Frame(self.body, bg=c.get("line", c["border"]), width=1).grid(row=0, column=0, sticky="nse")
            # (Modernized: the modern look's room, and a little wider for the cards round each group of settings)
            size = (590, 486) if theme.modern_layout else (550, 420)
        if theme.access.zoom > 1:  # (letters don't all grow by exactly as much)
            size = (round(size[0] * 1.05), round(size[1] * 1.03))
        self.nav = nav
        nav.grid(row=2, column=0, sticky="ns", pady=(0 if theme.modern else px(10), 0))
        right = ttk.Frame(self.body, padding=(px(28), px(18), px(24), px(20)))
        right.grid(row=0, column=1, sticky="nsew")
        right.rowconfigure(1, weight=1)
        right.columnconfigure(0, weight=1)
        title = self.page_title = ttk.Label(right, style="Title.TLabel")
        title.grid(row=0, column=0, sticky="w", pady=(0, px(14)))
        # The page stands in a holder of its size, where it can rise the last few pixels into place when it's chosen
        # (motion.page_change); the footer, made after it, stays over it meanwhile.
        stage = self._stage = ttk.Frame(right)
        stage.grid(row=1, column=0, sticky="nsew")
        nb = ttk.Notebook(right, style="Bare.TNotebook", width=px(size[0]), height=px(size[1]))
        nb.place(in_=stage, x=0, y=0, relwidth=1, relheight=1)
        stage.configure(width=nb.winfo_reqwidth(), height=nb.winfo_reqheight())
        self._footer = ttk.Frame(right)
        self._footer.grid(row=2, column=0, sticky="e", pady=(px(16), 0))

        def show_title(text=None):
            title.configure(text=text or pages[nb.index("current")][1])

        def changed(_event=None):
            self._build_until(order[nb.index("current")])  # (chosen some other way than the list: Ctrl+Tab, say)
            if not self.search.active:
                show_title()
            nav.select(order[nb.index("current")])

        nb.bind("<<NotebookTabChanged>>", changed)
        self.search = SettingsSearch(self, theme, left, nb, pages, show_title)
        self.search.entry.grid(row=1, column=0, sticky="we", padx=px(10 if theme.modern else 12), pady=(px(10), 0))

        def step(by):  # Ctrl+Tab and Ctrl+Page Up/Down, as in any tabbed window
            self.search.close()
            to = (nb.index("current") + by) % len(order)
            self._build_until(order[to])
            nb.select(to)
            self._page_moved()
            return "break"

        for sequence, by in (("<Control-Tab>", 1), ("<Control-Shift-Tab>", -1), ("<Control-Next>", 1),
                             ("<Control-Prior>", -1)):
            self.bind(sequence, lambda e, by=by: step(by))
        return nb

    def _page_moved(self) -> None:
        """The page just chosen comes up into place out of the background (the EG apps' page change)."""
        motion.page_change(self._stage, self.theme.c["bg"], self.notebook)

    def _group(self, frame: ttk.Frame, row: int, title: str) -> int:
        """A heading over a group of settings; returns the next row."""
        px = self.theme.px
        ttk.Label(frame, text=title, style="Bold.TLabel").grid(row=row, column=0, columnspan=3, sticky="w",
                                                              pady=(px(18) if row else 0, px(4)))
        return row + 1

    def _check(self, frame: ttk.Frame, row: int, text: str, variable, indent: bool = False) -> ttk.Checkbutton:
        px = self.theme.px
        box = ttk.Checkbutton(frame, text=text, variable=variable)
        box.grid(row=row, column=0, columnspan=3, sticky="w", padx=(px(24) if indent else 0, 0), pady=px(1))
        return box

    def _follow(self, master: tk.BooleanVar, *widgets) -> None:
        """Widgets that only mean something while another setting is on."""
        def sync(*_):
            on = bool(master.get())
            for w in widgets:
                if isinstance(w, ttk.Label):
                    w.configure(foreground=self.theme.c["text" if on else "faint"])
                else:
                    w.state(["!disabled"] if on else ["disabled"])

        master.trace_add("write", sync)
        sync()

    def _open_feeds(self):
        feeds.FeedsDialog(self.app, self)
        self.feeds_note.configure(text=feeds.last_look(self.app.settings))

    def _fill_pages(self, tabs: dict, var):
        """General, Downloads, Automatic, Appearance, Connection and Advanced: yields each one's key once it's filled."""
        app, s, px = self.app, self.app.manager.settings, self.theme.px
        label_pad = {"sticky": "w", "padx": (0, px(16)), "pady": px(4)}

        # ---- General
        g = tabs["general"]
        r = self._group(g, 0, "Startup")
        tray = " (it waits in the notification area)" if s.tray_icon else ""
        self._check(g, r, "Start Downstream when I sign in to Windows" + tray, var("launch_at_startup"))
        r += 1
        if winapi.IS_WINDOWS:
            tray_var = var("tray_icon")
            self._check(g, r, "Show Downstream in the notification area (system tray)", tray_var)
            self._follow(tray_var, self._check(g, r + 1, "Closing the window keeps Downstream running there",
                                               var("close_to_tray"), indent=True))
            r += 2
        # Shortcuts aren't settings: the boxes show whether the shortcut is really there.
        self.shortcut_vars = {}
        if winapi.IS_WINDOWS:
            for place, label in (("desktop", "Put a shortcut on the desktop"),
                                 ("start_menu", "Put a shortcut in the Start menu")):
                self.shortcut_vars[place] = tk.BooleanVar(value=shortcuts.has_shortcut(place))
                self._check(g, r, label, self.shortcut_vars[place])
                r += 1
        # (Modernized's, see opening.py, and the retired modern look's: the box follows the look chosen, see sync_startup)
        self._startup_box = self._check(g, r, "Play the startup animation", var("startup_animation"))
        # (right from the start: Appearance, where the look is chosen, may not be filled yet)
        self._startup_box.state(["!disabled"] if self._startup_plays(s.look, s.reduce_motion) else ["disabled"])
        r += 1
        r = self._group(g, r, "Notifications")
        for name, label in (("notify_complete", "When a download finishes"), ("notify_failed", "When a download fails"),
                            ("sound", "Play a sound with them")):
            self._check(g, r, label, var(name))
            r += 1
        make_button(g, text="Where, and which sounds…", style="Link.TButton",
                    command=lambda: customize.NotificationsDialog(self, self.theme, self.notify).show()).grid(
            row=r - 1, column=1, columnspan=2, sticky="e")
        r = self._group(g, r, "Ask me first")
        for name, label in (("confirm_exit", "Before quitting while downloads are running"),
                            ("confirm_delete", "Before removing downloads")):
            self._check(g, r, label, var(name))
            r += 1
        r = self._group(g, r, "Power")
        self._check(g, r, "Keep the computer awake while downloading", var("prevent_sleep"))
        yield "general"

        # ---- Downloads
        d = tabs["downloads"]
        d.columnconfigure(1, weight=1)
        r = self._group(d, 0, "Where they go")
        ttk.Label(d, text="Folder").grid(row=r, column=0, **label_pad)
        folder = var("download_dir")
        ttk.Entry(d, textvariable=folder, width=36).grid(row=r, column=1, sticky="we", pady=px(4))
        make_button(d, text="Browse…", command=lambda: _browse_folder(self, folder)).grid(row=r, column=2,
                                                                                         padx=(px(8), 0))
        ttk.Label(d, text="If the file exists").grid(row=r + 1, column=0, **label_pad)
        self.exists_var = tk.StringVar(value="Rename the new file" if s.on_exists == "rename" else "Overwrite it")
        ttk.Combobox(d, textvariable=self.exists_var, values=["Rename the new file", "Overwrite it"],
                     state="readonly", width=26).grid(row=r + 1, column=1, sticky="w", pady=px(4))
        self._check(d, r + 2, "Sort them into category folders (Video, Music, …)", var("category_subfolders"))
        make_button(d, text="Categories…", command=self._change_categories).grid(row=r + 2, column=2, padx=(px(8), 0), sticky="e")
        ttk.Label(d, text="Inside those, by").grid(row=r + 3, column=0, **label_pad)
        self.own["folder_by"] = (tk.StringVar(value=customize.FOLDER_BY[s.folder_by]), customize.FOLDER_BY)
        ttk.Combobox(d, textvariable=self.own["folder_by"][0], values=list(customize.FOLDER_BY.values()), state="readonly",
                     width=22).grid(row=r + 3, column=1, sticky="w", pady=px(4))
        self._check(d, r + 4, "Give files the date the server reports", var("preserve_timestamp"))
        self._check(d, r + 5, "Deleted files go to the Recycle Bin", var("delete_to_bin"))
        self._check(d, r + 6, "Check files with the checksum their site publishes, if it does", var("find_checksums"))
        r = self._group(d, r + 7, "Archives")
        extract = var("auto_extract")
        self._check(d, r, "Test them for damage when they finish", var("test_archives"))
        self._check(d, r + 1, "Extract zip, tar, 7z and rar archives when they finish", extract)
        self._follow(extract, self._check(d, r + 2, "Then delete the archive", var("extract_delete"), indent=True))
        yield "downloads"

        # ---- Automatic: what comes by itself, and what's done again by itself
        a = tabs["automatic"]
        a.columnconfigure(1, weight=1)
        r = self._group(a, 0, "Links")
        watch = var("clipboard_monitor")
        self._check(a, r, "Offer to download links I copy", watch)
        types = ttk.Label(a, text="File types")
        types.grid(row=r + 1, column=0, sticky="w", padx=(px(24), px(16)), pady=px(4))
        entry = ttk.Entry(a, textvariable=var("clipboard_exts"))
        entry.grid(row=r + 1, column=1, columnspan=2, sticky="we", pady=px(4))
        self._follow(watch, types, entry)
        self._check(a, r + 2, "Show a small window to drop links on, above the others", var("drop_window"))
        r = self._group(a, r + 3, "A folder for links")
        watched = var("watch_folder")
        self._check(a, r, "Add the links in files put in this folder to the queue", watched)
        where = ttk.Label(a, text="Folder")
        where.grid(row=r + 1, column=0, sticky="w", padx=(px(24), px(16)), pady=px(4))
        watch_dir = var("watch_dir")
        entry = ttk.Entry(a, textvariable=watch_dir)
        entry.grid(row=r + 1, column=1, sticky="we", pady=px(4))
        browse = make_button(a, text="Browse…", command=lambda: _browse_folder(self, watch_dir))
        browse.grid(row=r + 1, column=2, padx=(px(8), 0))
        self._follow(watched, where, entry, browse)
        ttk.Label(a, text="Internet shortcuts (.url), text files and Metalink files. They move to its Added folder.",
                  style="Small.TLabel").grid(row=r + 2, column=0, columnspan=3, sticky="w", padx=(px(24), 0))
        r = self._group(a, r + 3, "Feeds")
        row = ttk.Frame(a)
        row.grid(row=r, column=0, columnspan=3, sticky="we")
        make_button(row, text="Feeds…", command=self._open_feeds).pack(side="left")
        self.feeds_note = ttk.Label(row, text=feeds.last_look(s), style="Small.TLabel")
        self.feeds_note.pack(side="left", padx=(px(12), 0))
        r = self._group(a, r + 1, "When a download fails")
        ttk.Label(a, text="Try it again").grid(row=r, column=0, **label_pad)
        self.own["retry_later"] = (tk.StringVar(value=customize.RETRIES[s.retry_later]), customize.RETRIES)
        ttk.Combobox(a, textvariable=self.own["retry_later"][0], values=list(customize.RETRIES.values()), state="readonly",
                     width=24).grid(row=r, column=1, columnspan=2, sticky="w", pady=px(3))
        ttk.Label(a, text="If the site was busy or out of reach. (Not if the file is gone, say.)", style="Small.TLabel").grid(
            row=r + 1, column=0, columnspan=3, sticky="w")
        yield "automatic"

        # ---- Appearance
        p = tabs["appearance"]
        r = self._group(p, 0, "Look and theme")
        self.look_var = tk.StringVar(value=LOOK_LABELS[s.look])
        self.theme_var = tk.StringVar(value=THEME_LABELS[s.theme])
        self.shade_var = tk.StringVar(value=SHADE_LABELS[s.dark_shade])
        ttk.Label(p, text="Look").grid(row=r, column=0, **label_pad)
        ttk.Combobox(p, textvariable=self.look_var, values=[LOOK_LABELS[k] for k in config.looks()],  # (config.MODERN_LOOK)
                     state="readonly", width=26).grid(row=r, column=1, sticky="w", pady=px(4))
        ttk.Label(p, text="Theme").grid(row=r + 1, column=0, **label_pad)
        both = ttk.Frame(p)
        both.grid(row=r + 1, column=1, columnspan=2, sticky="w", pady=px(4))
        ttk.Combobox(both, textvariable=self.theme_var, values=list(THEME_LABELS.values()), state="readonly",
                     width=26).pack(side="left")
        r += 2
        # A dark window's shade, beside the theme (Modernized's own): Near-black, Black or Soft grey.
        shade = ttk.Combobox(both, textvariable=self.shade_var, values=list(SHADE_LABELS.values()), state="readonly", width=12)
        shade.pack(side="left", padx=(px(8), 0))
        shade.said_as = "Dark background"
        Tooltip(shade, lambda: i18n.auto("Dark background"), self.theme)

        def sync_shade(*_):
            shade.configure(state="readonly" if self.look_var.get() == LOOK_LABELS["modernized"] else "disabled")

        self.look_var.trace_add("write", sync_shade)
        sync_shade()
        self.languages = [("auto", "Same as Windows")] + i18n.available()
        self.language_var = None
        if len(self.languages) > 2:  # (once there's a language besides English to choose: see i18n)
            names = dict(self.languages)
            self.language_var = tk.StringVar(value=names.get(s.language, names["auto"]))
            ttk.Label(p, text="Language").grid(row=r, column=0, **label_pad)
            ttk.Combobox(p, textvariable=self.language_var, values=[n for _, n in self.languages], state="readonly", width=26).grid(
                row=r, column=1, sticky="w", pady=px(4))
            r += 1
        r = customize.fill_colours(self, p, r, var)
        r = customize.fill_units(self, p, r)
        self._check(p, r, "Fetch a picture of each download from the page it came from", var("fetch_pictures"))
        r += 1
        self.motion_var = tk.StringVar(value=MOTION_LABELS[s.reduce_motion])
        if config.MODERN_LOOK:  # (the modern look's own)
            r = self._group(p, r, "Motion")
            motion = [self._check(p, r, "Moving gradients and effects", var("animations"))]
            still = ttk.Label(p, text="", style="Small.TLabel")
            still.grid(row=r + 1, column=0, columnspan=3, sticky="w", padx=(px(24), 0))

            def sync_motion(*_):  # only the modern look moves, and only if that's not to be kept to a minimum
                kept = {v: k for k, v in MOTION_LABELS.items()}[self.motion_var.get()]
                less = not winapi.animations_on() if kept == "system" else kept == "on"
                modern = self.look_var.get() == LOOK_LABELS["modern"]
                for box in motion:
                    box.state(["!disabled"] if modern and not less else ["disabled"])
                still.configure(text="Movement is kept to a minimum (see Accessibility)." if less else "")

            for variable in (self.look_var, self.motion_var):
                variable.trace_add("write", sync_motion)
            sync_motion()

        def sync_startup(*_):  # (the box on General follows what's chosen here)
            look = {v: k for k, v in LOOK_LABELS.items()}.get(self.look_var.get())
            kept = {v: k for k, v in MOTION_LABELS.items()}[self.motion_var.get()]
            self._startup_box.state(["!disabled"] if self._startup_plays(look, kept) else ["disabled"])

        for variable in (self.look_var, self.motion_var):
            variable.trace_add("write", sync_startup)
        sync_startup()
        yield "appearance"

        # ---- Connection
        c = tabs["connection"]
        c.columnconfigure(1, weight=0)
        c.columnconfigure(2, weight=1)

        def number(row, name, label, low, high, hint="", value=None):
            ttk.Label(c, text=label).grid(row=row, column=0, **label_pad)
            value = int(getattr(s, name)) if value is None else value
            ttk.Spinbox(c, from_=low, to=high, textvariable=var(name, str(value)), width=8).grid(row=row, column=1,
                                                                                                sticky="w", pady=px(3))
            if hint:
                ttk.Label(c, text=hint, style="Small.TLabel").grid(row=row, column=2, sticky="w", padx=(px(12), 0))

        r = self._group(c, 0, "Speed")
        number(r, "max_concurrent", "Downloads at the same time", 1, 50)
        ttk.Label(c, text="Connections per download").grid(row=r + 1, column=0, **label_pad)
        connections_choice(c, var("connections", connections_label(s.connections)), width=12).grid(
            row=r + 1, column=1, sticky="w", pady=px(3))
        lately = app.manager.network.speed
        ttk.Label(c, style="Small.TLabel", justify="left", text="Automatic fits the site and your speed"
                  + (f"\n({human_speed(lately)} at its fastest lately)" if lately else "")).grid(
            row=r + 1, column=2, sticky="w", padx=(px(12), 0))
        ttk.Label(c, text="Total speed limit").grid(row=r + 2, column=0, **label_pad)
        self.limit_var = tk.StringVar(value=speed_label(s.global_speed_limit))
        ttk.Combobox(c, textvariable=self.limit_var, values=SPEED_PRESETS, width=12).grid(
            row=r + 2, column=1, columnspan=2, sticky="w", pady=px(3))
        r = self._group(c, r + 3, "When a connection fails")
        number(r, "max_retries", "Retries", 0, 100)
        number(r + 1, "retry_delay", "First retry after", 1, 600, "seconds, then longer each time")
        number(r + 2, "timeout", "Give up waiting after", 5, 600, "seconds without an answer")
        r = self._group(c, r + 3, "Proxy")
        ttk.Label(c, text="Connect through").grid(row=r, column=0, **label_pad)
        self.proxy_mode_var = tk.StringVar(value={"system": "Use Windows settings", "none": "No proxy",
                                                  "custom": "Custom"}[s.proxy_mode])
        row = ttk.Frame(c)
        row.grid(row=r, column=1, columnspan=2, sticky="we", pady=px(3))
        ttk.Combobox(row, textvariable=self.proxy_mode_var, state="readonly", width=19,
                     values=["Use Windows settings", "No proxy", "Custom"]).pack(side="left")
        proxy = ttk.Entry(row, textvariable=var("proxy"), width=14)
        proxy.pack(side="left", padx=(px(8), 0), fill="x", expand=True)

        def sync_proxy(*_):
            proxy.state(["!disabled"] if self.proxy_mode_var.get() == "Custom" else ["disabled"])

        self.proxy_mode_var.trace_add("write", sync_proxy)
        sync_proxy()
        ttk.Label(c, text="e.g. 127.0.0.1:8080, http://user:pass@proxy:3128\nor socks5h://127.0.0.1:9050",
                  style="Small.TLabel", justify="left").grid(row=r + 1, column=1, columnspan=2, sticky="w")
        yield "connection"

        # ---- Advanced: what hardly anyone needs to change
        c = tabs["advanced"]  # (number() fills whichever page c is)
        c.columnconfigure(1, weight=0)
        c.columnconfigure(2, weight=1)
        r = self._group(c, 0, "Downloads")
        number(r, "min_segment_kb", "Smallest piece", 64, 1048576, "KB. Files are split into pieces down to this size")
        ttk.Label(c, text="User agent").grid(row=r + 1, column=0, **label_pad)
        ttk.Entry(c, textvariable=var("user_agent"), width=20).grid(row=r + 1, column=1, columnspan=2, sticky="we",
                                                                   pady=px(3))
        ttk.Label(c, text="The browser Downstream says it is.", style="Small.TLabel").grid(
            row=r + 2, column=1, columnspan=2, sticky="w")
        r = self._group(c, r + 3, "Security")
        self._check(c, r, "Try links that start with http:// over https first", var("https_first"))
        self._check(c, r + 1, "Stop sites from leading downloads to devices on your own network", var("guard_local"))
        # The local API: how a second launch hands its links to the Downstream already open (and the
        # browser extension, when it's part of the app).
        r = self._group(c, r + 2, "Opening links from other programs")
        number(r, "server_port", "Local port", 1024, 65535, app.server_status_text(), value=s.server_port)
        yield "advanced"

    def _change_keys(self):
        dialog = customize.KeysDialog(self.app, self)
        dialog.changed = dict(self.own_keys)
        dialog._fill()
        changed = dialog.show()
        if changed is not None:
            self.own_keys = changed

    def _change_categories(self):
        own = customize.CategoriesDialog(self, self.theme, self.own_categories).show()
        if own is not None:
            self.own_categories = own

    def _fill_site_rules(self):
        self.sites_list.delete(*self.sites_list.get_children())
        for x in self._site_rules:
            self.sites_list.insert("", "end", iid=x["site"], values=(x["site"], customize.rule_text(x, self.app.settings.queues)))
        self._show_note(self._sites_note, not self._site_rules)

    def _ask_site_rule(self, rule: dict | None = None):
        new = customize.SiteRuleDialog(self, self.theme, self.app, rule).show()
        if new is not None:
            gone = {new["site"], rule["site"] if rule else ""}
            self._site_rules = sorted([x for x in self._site_rules if x["site"] not in gone] + [new], key=lambda x: x["site"])
            self._fill_site_rules()

    def _add_site_rule(self):
        self._ask_site_rule()

    def _edit_site_rule(self):
        chosen = self.sites_list.selection()
        if chosen:
            self._ask_site_rule(next(x for x in self._site_rules if x["site"] == chosen[0]))

    def _remove_site_rule(self):
        chosen = set(self.sites_list.selection())
        if chosen:
            self._site_rules = [x for x in self._site_rules if x["site"] not in chosen]
            self._fill_site_rules()

    def destroy(self):
        more = self.__dict__.get("_more")
        if more is not None:  # (the pages still to be filled: not now)
            self.after_cancel(more)
            self._more = None
        stop = self.__dict__.get("_update_stop")
        if stop is not None:
            stop.set()  # an update being downloaded: closing Settings stops it
        self.app.aria2.trial = False
        try:
            self.withdraw()  # (gone from the screen at once: taking its hundreds of parts apart takes a moment)
        except tk.TclError:
            pass
        super().destroy()

    def _empty_note(self, tree: ttk.Treeview, text: str) -> tk.Label:
        """What an empty list says (shown by _show_note)."""
        c = self.theme.c
        return tk.Label(tree, text=text, bg=c["surface"], fg=c["muted"], font=self.theme.fonts["base"])

    @staticmethod
    def _show_note(note: tk.Label, empty: bool) -> None:
        note.place(relx=0.5, rely=0.55, anchor="center") if empty else note.place_forget()

    # ---- Accessibility

    def _fill_accessibility(self, a: ttk.Frame, var) -> None:
        app, s, px = self.app, self.app.manager.settings, self.theme.px
        a.columnconfigure(1, weight=0)
        a.columnconfigure(2, weight=1)

        def choice(row, label, variable, values, hint=""):
            ttk.Label(a, text=label).grid(row=row, column=0, sticky="w", padx=(0, px(16)), pady=px(3))
            ttk.Combobox(a, textvariable=variable, values=values, state="readonly", width=18).grid(
                row=row, column=1, sticky="w", pady=px(3))
            if hint:
                ttk.Label(a, text=hint, style="Small.TLabel").grid(row=row, column=2, sticky="w", padx=(px(12), 0))

        r = self._group(a, 0, "Seeing")
        sizes = access.sizes_that_fit(self.theme.dpi_scale)
        self.size_var = tk.StringVar(value=f"{max(x for x in sizes if x <= max(100, s.text_size))}%")
        choice(r, "Size of text and buttons", self.size_var, [f"{x}%" for x in sizes],
               f"Up to {sizes[-1]}% fits this screen" if sizes[-1] < access.SIZES[-1] else "")
        self.contrast_var = tk.StringVar(value=CONTRAST_LABELS[s.contrast])
        choice(r + 1, "Contrast", self.contrast_var, list(CONTRAST_LABELS.values()))
        self._check(a, r + 2, "Blue and orange instead of green and red, for colour blindness", var("safe_colors"))
        self._check(a, r + 3, "Underline links", var("underline_links"))
        r = self._group(a, r + 4, "Motion")
        choice(r, "Reduce movement", self.motion_var, list(MOTION_LABELS.values()), "No fades or moving colours")
        r = self._group(a, r + 1, "Keyboard")
        self._check(a, r, "Show a thick outline around what the keyboard is on", var("strong_focus"))
        self._check(a, r + 1, "Read aloud what the keyboard is on", var("read_focus"))
        line = ttk.Frame(a)
        line.grid(row=r + 2, column=0, columnspan=3, sticky="we", pady=px(2))
        make_button(line, text="Keyboard shortcuts…", style="Link.TButton", command=app.show_shortcuts).pack(side="left")
        ttk.Label(line, text="Narrator, NVDA and JAWS are noticed by themselves.", style="Small.TLabel").pack(side="right")
        r = self._group(a, r + 3, "Notifications")
        self.hold_var = tk.StringVar(value=HOLD_LABELS.get(s.notify_seconds, f"{s.notify_seconds} seconds"))
        choice(r, "Keep them on screen", self.hold_var, list(HOLD_LABELS.values()),
               "Esc in the main window closes them")
        row = ttk.Frame(a)
        row.grid(row=r + 1, column=0, columnspan=3, sticky="w")
        ttk.Checkbutton(row, text="Read them aloud", variable=var("speak")).pack(side="left")
        make_button(row, text="Hear it", style="Small.TButton", command=lambda: app.say(
            "Download complete", "This is how notifications sound.")).pack(side="left", padx=(px(12), 0))

    def _save_accessibility(self, s: Settings) -> None:
        s.text_size = int(self.size_var.get().rstrip("%"))
        for attr, variable, labels in (("contrast", self.contrast_var, CONTRAST_LABELS),
                                       ("reduce_motion", self.motion_var, MOTION_LABELS),
                                       ("notify_seconds", self.hold_var, HOLD_LABELS)):
            setattr(s, attr, next((k for k, label in labels.items() if label == variable.get()), getattr(s, attr)))

    # ---- privacy

    def _fill_privacy(self, p: ttk.Frame, var) -> None:
        s, px = self.app.manager.settings, self.theme.px
        p.columnconfigure(1, weight=1)

        def note(row, text, indent=False):
            label = ttk.Label(p, text=text, style="Small.TLabel", wraplength=px(500), justify="left")
            label.grid(row=row, column=0, columnspan=3, sticky="w", padx=(px(24) if indent else 0, 0))
            return label

        r = self._group(p, 0, "Your IP address")
        ttk.Label(p, text="Hide it with").grid(row=r, column=0, sticky="w", padx=(0, px(16)), pady=px(3))
        self.hide_var = tk.StringVar(value=HIDE_LABELS[s.hide_with])
        ways = ttk.Frame(p)
        ways.grid(row=r, column=1, columnspan=2, sticky="w", pady=px(3))
        ttk.Combobox(ways, textvariable=self.hide_var, values=list(HIDE_LABELS.values()), state="readonly",
                     width=24).pack(side="left")
        found = sorted((a for a in route.adapters() if not a.loopback and a.name), key=lambda a: (not a.vpn, not a.up,
                                                                                                a.name.lower()))
        names = [a.name for a in found]
        if s.vpn_adapter and s.vpn_adapter not in names:
            names.insert(0, s.vpn_adapter)
        likely = next((a.name for a in found if a.vpn), "")
        self.adapter_var = tk.StringVar(value=s.vpn_adapter or likely)
        adapter = self.adapter_box = ttk.Combobox(ways, textvariable=self.adapter_var, values=names, state="readonly",
                                                  width=18)
        self.hide_note = note(r + 2, "")
        row = ttk.Frame(p)
        row.grid(row=r + 3, column=0, columnspan=3, sticky="we", pady=(px(6), 0))
        self.see_button = make_button(row, text="Check what sites see", style="Small.TButton", command=self._look_up)
        self.see_button.pack(side="left")
        self.reveal_button = make_button(row, text="Reveal", style="Small.TButton", command=self._reveal)
        self.reveal_button.pack(side="left", padx=(px(6), 0))
        self.see_label = ttk.Label(row, text="Asks ipinfo.io (and for Tor, the Tor Project).", style="Small.TLabel",
                                   wraplength=px(300), justify="left")
        self.see_label.pack(side="left", padx=(px(12), 0))
        seen = ttk.Frame(p)
        seen.grid(row=r + 4, column=0, columnspan=3, sticky="we", pady=(px(4), 0))
        seen.columnconfigure(1, weight=1)
        self._revealed = False  # (each time Settings opens it's hidden again)
        self.seen_rows = []
        for i in range(2):
            name = ttk.Label(seen, style="Muted.TLabel")
            name.grid(row=i, column=0, sticky="nw", padx=(0, px(12)), pady=px(1))
            value = ttk.Label(seen, wraplength=px(380), justify="left")
            value.grid(row=i, column=1, sticky="w", pady=px(1))
            self.seen_rows.append((name, value))
        self._show_seen()

        def sync(*_):
            way = self._hiding()[0]
            if way == "vpn":  # which one
                adapter.pack(side="left", padx=(px(8), 0))
            else:
                adapter.pack_forget()
            self.hide_note.configure(text=HIDE_NOTES[way])

        self.hide_var.trace_add("write", sync)
        sync()
        r = self._group(p, r + 5, "What sites are told")
        self._check(p, r, "Private requests", var("private_requests"))
        note(r + 1, "No cookies, saved logins or referring page, and the browser name that every Tor Browser gives. "
                    "Downloads that need you signed in won't work, except with a login you type for them.", True)
        r = self._group(p, r + 2, "On this PC")
        self._check(p, r, "Encrypt file names in the saved list too", var("encrypt_names"))
        self._check(p, r + 1, "Note in each file which site it came from, as browsers do", var("mark_source"))
        self._check(p, r + 2, "Name the file in notifications", var("notify_names"))

    def _hiding(self) -> tuple[str, str]:
        """(what's to hide the address, the VPN's connection), as chosen on the page."""
        way = next((k for k, label in HIDE_LABELS.items() if label == self.hide_var.get()), "none")
        return way, self.adapter_var.get().strip()

    MASK = "•" * 14

    def _reveal(self):
        """Show the addresses, or hide them again. (With none yet, that looks it up first.)"""
        self._revealed = not self._revealed
        if self._revealed and not self.app.seen_by_sites:
            self._look_up()
        self._show_seen()

    def _show_seen(self):
        """What sites see now, and what they saw before to compare: dots until they're revealed."""
        seen = self.app.seen_by_sites
        now = seen[-1] if seen else None
        then = privacy.before(seen)
        for (name, value), label, sighting in zip(self.seen_rows, ("Now", "Before"), (now, then)):
            shown = now is not None and sighting is not None
            if label == "Now" and not shown:
                name.configure(text="Now")
                value.configure(text=self.MASK)
            elif shown:
                when = clock.show(time.strftime("%H:%M", time.localtime(sighting.at)),
                                  clock.twelve_hour(self.app.manager.settings.clock))
                name.configure(text=f"{label} ({when})")
                value.configure(text="\n".join(sighting.lines()) if self._revealed else self.MASK)
            if label == "Before":
                (name.grid if shown else name.grid_remove)()
                (value.grid if shown else value.grid_remove)()
        self.reveal_button.configure(text="Hide" if self._revealed else "Reveal")
        if now is not None:
            text, good = privacy.compare(now, then)
            self.see_label.configure(text=text, style="Small.TLabel" if good else "Danger.TLabel")

    def _look_up(self):
        """Ask what address sites see, the way the page is set now."""
        opts = self.app.manager.transport_options()
        opts.hide, opts.adapter = self._hiding()
        opts.proxy_mode = {"Use Windows settings": "system", "No proxy": "none", "Custom": "custom"}[
            self.proxy_mode_var.get()]
        opts.proxy = self.v["proxy"].get().strip()
        self.see_button.state(["disabled"])
        self.reveal_button.state(["disabled"])
        self.see_label.configure(text="Looking…", style="Small.TLabel")
        answers: queue.Queue = queue.Queue()

        def work():
            try:
                answers.put((True, privacy.what_sites_see(opts)))
            except Exception as e:  # noqa: BLE001 - say what happened, whatever it was
                answers.put((False, str(e) or e.__class__.__name__))

        def poll():
            if not self.winfo_exists():
                return
            try:
                ok, answer = answers.get_nowait()
            except queue.Empty:
                self.after(120, poll)
                return
            self.see_button.state(["!disabled"])
            self.reveal_button.state(["!disabled"])
            if ok:
                self.app.seen_by_sites = self.app.seen_by_sites[-19:] + [answer]
                self._show_seen()
            else:
                self._show_seen()
                self.see_label.configure(text=answer, style="Danger.TLabel")

        threading.Thread(target=work, daemon=True).start()
        poll()

    # ---- speed rules (kept here until Save)

    def _fill_rules(self):
        tree = self.rules_list
        tree.delete(*tree.get_children())
        self._show_note(self._rules_note, not self._rules)
        twelve = clock.twelve_hour(self.app.manager.settings.clock)
        for i, rule in enumerate(self._rules):
            hours = f"{clock.show(rule['start'], twelve)} – {clock.show(rule['end'], twelve)}"
            tree.insert("", "end", iid=str(i), values=(days_text(rule["days"]), hours, speed_label(rule["limit"])))

    def _add_rule(self):
        rule = SpeedRuleDialog(self, self.theme, clock.twelve_hour(self._clock_setting())).show()
        if rule:
            self._rules.append(rule)
            self._fill_rules()

    def _remove_rule(self):
        chosen = {int(i) for i in self.rules_list.selection()}
        if chosen:
            self._rules = [r for i, r in enumerate(self._rules) if i not in chosen]
            self._fill_rules()

    # ---- saved logins (kept here until Save)

    def _fill_logins(self):
        tree = self.logins_list
        tree.delete(*tree.get_children())
        self._show_note(self._logins_note, not self._logins)
        for entry in self._logins:
            tree.insert("", "end", iid=entry["site"], values=(entry["site"], entry["user"]))

    def _add_login(self):
        result = LoginDialog(self, self.theme).show()
        if result:
            site, user, password, plain, key = result
            self._logins = [e for e in self._logins if e["site"] != site]
            self._logins.append({"site": site, "user": user, "secret": protect_secret(password) if password else "",
                                 "plain": plain, **({"key": key} if key else {})})
            self._logins.sort(key=lambda e: e["site"])
            self._fill_logins()
            self.logins_list.selection_set(site)

    def _remove_login(self):
        chosen = set(self.logins_list.selection())
        if chosen:
            self._logins = [e for e in self._logins if e["site"] not in chosen]
            self._fill_logins()

    def _chosen(self, quiet: bool = False) -> tuple[Settings, dict[str, bool]] | None:
        """The settings as chosen on the pages, and the shortcuts wanted; None if something can't be used as it is (which is
        said, unless `quiet`)."""

        def refuse(title: str, text: str, kind: str = "warning") -> None:
            if not quiet:
                show_message(self, self.theme, title, text, kind)

        self.build_all()
        s = self.app.manager.settings.copy()
        v = self.v
        s.site_logins = [dict(e) for e in self._logins]
        s.speed_rules = [dict(r) for r in self._rules]
        s.cap_period = next((k for k, label in CAP_PERIODS.items() if label == self.cap_period_var.get()), "month")
        try:
            s.cap_bytes = parse_size(self.cap_var.get())
            if s.cap_bytes < 1024 ** 2:
                raise ValueError
        except ValueError:
            return refuse("Data cap", "Enter the cap as a size such as 50 GB or 800 MB.", "warning")
        for name in ("category_subfolders", "queue_at_start", "notify_complete", "notify_failed", "sound", "prevent_sleep",
                     "preserve_timestamp", "clipboard_monitor", "confirm_exit", "confirm_delete", "launch_at_startup",
                     "https_first", "guard_local", "private_requests", "mark_source", "encrypt_names",
                     "notify_names", "browser_integration", "browser_show_dialog", "sched_enabled", "tray_icon",
                     "close_to_tray", "animations", "startup_animation", "cap_enabled", "auto_extract",
                     "extract_delete", "check_updates", "aria2_enabled", "safe_colors", "underline_links",
                     "strong_focus", "speak", "read_focus", "watch_folder", "fetch_pictures"):
            if name in v:
                setattr(s, name, bool(v[name].get()))
        customize.save(self, s)
        s.battery_level = int_value(v["battery_level"], 5, 95, s.battery_level)
        try:
            s.yield_speed = parse_speed(self.meanwhile["yield_speed"].get()) or s.yield_speed
        except ValueError:
            pass
        s.download_dir = v["download_dir"].get().strip() or s.download_dir
        s.clipboard_exts = v["clipboard_exts"].get().strip()
        s.watch_dir = v["watch_dir"].get().strip()
        s.on_exists = "rename" if self.exists_var.get().startswith("Rename") else "overwrite"
        self._save_accessibility(s)
        s.hide_with, s.vpn_adapter = self._hiding()
        if s.hide_with == "vpn" and not s.vpn_adapter:
            return refuse("Privacy", "Choose which network connection is your VPN's.", "warning")
        s.theme = next(k for k, label in THEME_LABELS.items() if label == self.theme_var.get())
        s.look = next((k for k, label in LOOK_LABELS.items() if label == self.look_var.get()), s.look)
        s.dark_shade = next((k for k, label in SHADE_LABELS.items() if label == self.shade_var.get()), s.dark_shade)
        if self.language_var is not None:
            s.language = next((code for code, name in self.languages if name == self.language_var.get()), s.language)
        s.max_concurrent =int_value(v["max_concurrent"], 1, 50, s.max_concurrent)
        s.connections = chosen_connections(v["connections"], s.connections)
        s.min_segment_kb = int_value(v["min_segment_kb"], 64, 1048576, s.min_segment_kb)
        s.max_retries = int_value(v["max_retries"], 0, 100, s.max_retries)
        s.retry_delay = float(int_value(v["retry_delay"], 1, 600, int(s.retry_delay)))
        s.timeout = float(int_value(v["timeout"], 5, 600, int(s.timeout)))
        s.server_port = int_value(v["server_port"], 1024, 65535, s.server_port)
        s.proxy_mode = {"Use Windows settings": "system", "No proxy": "none", "Custom": "custom"}[self.proxy_mode_var.get()]
        s.proxy = v["proxy"].get().strip()
        s.user_agent = v["user_agent"].get().strip() or s.user_agent
        try:
            s.global_speed_limit = parse_speed(self.limit_var.get())
        except ValueError:
            return refuse("Speed limit", "Enter a speed such as 500 KB/s or 2 MB/s.", "warning")
        if s.hide_with == "proxy" and not (s.proxy_mode == "custom" and s.proxy):
            return refuse("Privacy", "To hide behind a proxy, give its address on the Connection page: choose Custom there.",
                          "warning")
        if s.proxy_mode == "custom" and not s.proxy:
            return refuse("Proxy", "Enter the proxy address, or choose another proxy option.", "warning")
        s.clock = self._clock_setting()
        for kind in ("start", "stop"):
            value = self._sched_time(kind)
            if value is None:
                example = "2:00 AM or 11:30 PM" if self._twelve else "02:00 or 23:30"
                return refuse("Scheduler", f"The {kind} time must look like {example}.", "warning")
            setattr(s, f"sched_{kind}", value)
        s.sched_days = [i for i, dv in enumerate(self.day_vars) if dv.get()]
        if s.sched_enabled and not s.sched_start and not s.sched_stop:
            return refuse("Scheduler", "Enter a start time or a stop time.", "warning")
        s.on_queue_complete = next(k for k, label in AFTER_LABELS.items() if label == self.after_var.get())
        s.validate()
        return s, {place: bool(sv.get()) for place, sv in self.shortcut_vars.items()}

    def _save(self):
        chosen = self._chosen()
        if chosen is None:
            return
        s, wanted = chosen
        try:
            os.makedirs(s.download_dir, exist_ok=True)
        except OSError as e:
            show_message(self, self.theme, "Download folder", f"Cannot use that folder: {e.strerror or e}", "error")
            return
        self.destroy()
        self.app.apply_settings(s)
        self.app.apply_shortcuts(wanted)

    def _changed(self) -> bool:
        """Whether anything's been changed on the pages."""
        chosen = self._chosen(quiet=True)
        if chosen is None:
            return True  # (something typed that can't be saved as it is)
        s, wanted = chosen
        return (self._at_first is None or chosen != self._at_first) and (
            s != self.app.manager.settings or wanted != self._shortcuts_at_first)

    def _close(self):
        """Closed with its X or Esc: what's been changed isn't lost without asking. (Cancel is a choice already.)"""
        if self._pages_left is not None and self._values() == self._first_values:
            # Closed before every page was filled, and nothing on those filled is changed: the rest hold the settings as
            # they are, so they needn't be filled to know (that took a second, and closing seemed to hang).
            self.cancel()
            return
        if not self._changed():
            self.cancel()
            return
        answer = MessageDialog(self, self.theme, "Save your changes?", "You've changed some settings and not saved them yet.",
                               kind="question", buttons=("Save", "Don't save", "Cancel")).show()
        if answer == 0:
            self._save()
        elif answer == 1:
            self.cancel()

    # ---- the scheduler's clock

    def _clock_setting(self) -> str:
        return next((k for k, label in self.clock_labels.items() if label == self.clock_var.get()), "system")

    def _sched_time(self, kind: str) -> str | None:
        """The start or stop time as typed, as "HH:MM"; "" for none, None if it can't be read."""
        text_var, ampm_var, _ = self.sched_vars[kind]
        return clock.parse(text_var.get(), ampm_var.get() if self._twelve else "")

    def _change_clock(self) -> None:
        """Show the times typed so far on the clock just chosen (one that can't be read is left alone)."""
        values = {kind: self._sched_time(kind) for kind in self.sched_vars}
        self._twelve = clock.twelve_hour(self._clock_setting())
        for kind, value in values.items():
            if value:
                text, ampm = clock.split(value, self._twelve)
                text_var, ampm_var, _ = self.sched_vars[kind]
                text_var.set(text)
                if ampm:
                    ampm_var.set(ampm)
        self._show_clock()
        self._tick_clock(again=False)

    def _show_clock(self) -> None:
        """AM/PM boxes on a 12-hour clock, and an example to match."""
        px = self.app.theme.px
        for kind, (_, _, half) in self.sched_vars.items():
            if self._twelve:
                half.pack(side="left", padx=(px(6), 0), before=self._sched_hints[kind])
            else:
                half.pack_forget()
        self._sched_hints["start"].configure(text="e.g. 2:00 AM" if self._twelve else "e.g. 02:00")

    def _tick_clock(self, again: bool = True) -> None:
        if not self.winfo_exists():
            return
        self.clock_note.configure(
            text=f"Your computer's clock says {clock.now_text(self._twelve)}, {clock.zone_text()}. The schedule "
                 "runs by it, so it keeps up with summer time and any change of time zone straight away.")
        if again:
            self.after(1000, self._tick_clock)

    # ---- about

    def about_details(self) -> list[tuple[str, str]]:
        """What's shown on the About page, and copied for a bug report."""
        app = self.app
        theme = app.theme
        if getattr(sys, "frozen", False):
            running = sys.executable
        else:
            running = f"Python source, {Path(__file__).resolve().parents[2]}"
        windows = _system()
        return [
            ("Version", VERSION),
            ("Look", f"{i18n.auto(LOOK_LABELS[theme.look].split(' (')[0])}, {i18n.auto(theme.name.capitalize()).lower()}"),
            ("Running from", running),
            ("Python", f"{platform.python_version()}, Tk {self.tk.call('info', 'patchlevel')}"),
            ("System", windows),
            ("Settings and downloads", str(data_dir())),
            ("Log file", str(data_dir() / "downstream.log")),
        ]

    def _logo(self, parent) -> tk.Widget:
        """The logo, drawn at a larger size: the modern look's (and Modernized's), or the original one in the legacy look."""
        theme, px = self.app.theme, self.app.theme.px
        size = px(64)
        if theme.modern_layout:
            from .modern import logo_image

            image = logo_image(self, size, stops=theme.logo_stops)
            logo = tk.Canvas(parent, width=size, height=size, highlightthickness=0, bd=0, bg=theme.c["bg"])
            logo.create_image(0, 0, anchor="nw", image=image)
            self._about_images = (image,)
        else:
            from .appicon import square
            from .images import app_icon

            colour = square(theme.logo_stops) if theme.logo_stops else theme.legacy["accent"]
            image = app_icon(self, size, colour, bg=theme.c["bg"])
            logo = tk.Label(parent, image=image, bg=theme.c["bg"], bd=0)
            self._about_images = (image,)
        return logo

    # ---- browser extensions made for aria2 (see integration/aria2.py)

    STORE = "https://chromewebstore.google.com/detail/aria2-explorer/mpkodccbngfoacfalldjimigbofkhgjn"
    TRY_WAIT = 6.0  # seconds after the browser has the test file, for the extension to hand it over

    def _fill_catcher(self, tab: ttk.Frame, on: tk.BooleanVar, show_dialog: tk.BooleanVar):
        app, px = self.app, self.app.theme.px
        if not app.settings.aria2_salt:
            app.new_aria2_secret()
        tab.columnconfigure(0, weight=1)
        f = ttk.Frame(tab)
        f.grid(row=0, column=0, sticky="we")
        f.columnconfigure(2, weight=1)
        wide = px(550 if app.theme.modern_layout else 530)  # (the page's width, near enough)
        ttk.Label(f, text="Catch downloads from your browser", style="Bold.TLabel").grid(
            row=0, column=0, columnspan=5, sticky="w")
        ttk.Label(f, style="Small.TLabel", justify="left", wraplength=wide, text=(
            f"{APP_NAME} can take over downloads in Chrome, Edge, Comet and other Chromium browsers, through Aria2 "
            f"Explorer, an extension made for another download program. It isn't part of {APP_NAME}. Like any "
            "extension that catches downloads, it can see the sites you visit and their cookies.")).grid(
            row=1, column=0, columnspan=5, sticky="w", pady=(px(2), px(8)))
        ttk.Checkbutton(f, text="Accept downloads from the extension", variable=on).grid(
            row=2, column=0, columnspan=5, sticky="w", pady=px(1))
        box = ttk.Checkbutton(f, text="Show the Add download window for each one", variable=show_dialog)
        box.grid(row=3, column=0, columnspan=5, sticky="w", padx=(px(24), 0), pady=px(1))
        ttk.Label(f, text="Set it up, once in each browser", style="Bold.TLabel").grid(
            row=4, column=0, columnspan=5, sticky="w", pady=(px(16), px(4)))

        def step(row, number, text):
            ttk.Label(f, text=f"{number}.", style="Muted.TLabel").grid(row=row, column=0, sticky="nw", padx=(0, px(8)),
                                                                      pady=px(4))
            ttk.Label(f, text=text, justify="left", wraplength=wide - px(30)).grid(row=row, column=1, columnspan=4,
                                                                                  sticky="w", pady=px(4))

        ttk.Label(f, text="1.", style="Muted.TLabel").grid(row=5, column=0, sticky="w", padx=(0, px(8)))
        row = ttk.Frame(f)
        row.grid(row=5, column=1, columnspan=4, sticky="we", pady=px(2))
        ttk.Label(row, text="Add the extension:").pack(side="left", padx=(0, px(10)))
        make_button(row, text="Open its page", command=lambda: webbrowser.open(self.STORE)).pack(side="left")
        self._copy_button(row, "Copy link", lambda: self.STORE).pack(side="left", padx=(px(8), 0))
        step(6, 2, "In its options (right-click its icon, then Options), put these in the first entry of its "
                   "Download Engine List:")
        self.rpc_url = tk.StringVar(value=f"http://localhost:{app.server.port}{aria2.PATH}")
        self.rpc_secret = tk.StringVar(value=app.aria2_secret())
        # The address runs on to its Copy; the secret's row has the button for a new one as well, at the same right edge.
        gap = {"padx": (px(8), 0), "pady": px(2)}
        for r, (label, variable, hidden, span) in enumerate((("RPC URL", self.rpc_url, "", 2),
                                                             ("Secret Key", self.rpc_secret, "•", 1)), start=7):
            ttk.Label(f, text=label, style="Muted.TLabel").grid(row=r, column=1, sticky="w", padx=(0, px(10)))
            ttk.Entry(f, textvariable=variable, state="readonly", show=hidden, width=16).grid(
                row=r, column=2, columnspan=span, sticky="we", pady=px(2))
            self._copy_button(f, "Copy", variable.get).grid(row=r, column=2 + span, sticky="we", **gap)
        make_button(f, text="Generate new secret", command=self._new_secret).grid(row=8, column=4, sticky="we", **gap)
        step(9, 3, "Set the download size it catches to 0 MB (it starts at 100), and press Save.")
        ttk.Label(f, text="4.", style="Muted.TLabel").grid(row=10, column=0, sticky="w", padx=(0, px(8)))
        row = ttk.Frame(f)
        row.grid(row=10, column=1, columnspan=4, sticky="we", pady=px(2))
        self.try_button = make_button(row, text="Try it", style="Accent.TButton", command=self._try_catcher)
        self.try_button.pack(side="left")
        self.try_button.why = "Tick “Accept downloads from the extension” first."
        self._copy_button(row, "Copy test link", self.app.aria2.start_test).pack(side="left", padx=(px(8), 0))
        make_button(row, text="Or use a bookmark…", style="Link.TButton",
                    command=lambda: customize.BookmarkDialog(self, self.app).show()).pack(side="right")
        self.catcher_status = ttk.Label(f, style="Muted.TLabel", justify="left", wraplength=wide)
        self.catcher_status.grid(row=11, column=0, columnspan=5, sticky="w", pady=(px(6), 0))

        def sync(*_):
            app.aria2.trial = bool(on.get())  # (it works while Settings is open, to try it before saving)
            box.state(["!disabled"] if on.get() else ["disabled"])
            self.try_button.state(["!disabled"] if on.get() else ["disabled"])

        self.catcher_on = on
        on.trace_add("write", sync)
        sync()
        self._poll_catcher()

    def _copy_button(self, parent, text: str, what):
        """A button that copies what() and says so for a moment."""
        def copy():
            value = what()
            self.clipboard_clear()
            self.clipboard_append(value)
            self.app._last_clip = value  # not a link to offer to download
            button.configure(text="Copied")
            self.after(1500, lambda: button.winfo_exists() and button.configure(text=text))

        button = make_button(parent, text=text, command=copy)
        return button

    def _try_catcher(self):
        webbrowser.open(self.app.aria2.start_test())

    def _new_secret(self):
        if ask_yes_no(self, self.theme, "Generate a new secret?",
                      "Extensions set up with the old one stop working until they're given the new one.",
                      yes="Generate"):
            self.app.new_aria2_secret()
            self.rpc_secret.set(self.app.aria2_secret())

    def _catcher_news(self, now: float) -> tuple[str, str]:
        """What to say about the extension just now, and in which style."""
        receiver = self.app.aria2
        if not self.app.server.running:
            return f"{APP_NAME} can't listen for the extension. {self.app.server.error}", "Warning.TLabel"
        test = receiver.test_state()
        refused = receiver.last_refused
        if test is not None and test["caught"]:
            return f"It works: {browser_name(test['program'])} handed the test download to {APP_NAME}.", "Success.TLabel"
        if refused is not None and refused[1] == "secret" and (
                receiver.last_taken is None or refused[0] > receiver.last_taken[0]):
            return ("An extension called with the wrong secret. Copy the Secret Key from here into its options, and "
                    "press Save there."), "Warning.TLabel"
        if test is not None and test["fetched"] and now - test["fetched"] > self.TRY_WAIT:
            return ("The browser downloaded the test file itself. In the extension's options, check that catching "
                    "downloads is on, that its size is 0 MB, and the RPC URL; then press Save there."), "Warning.TLabel"
        if test is not None and test["fetched"]:
            return "The browser has the test file. Waiting for the extension…", "Muted.TLabel"
        if test is not None and now - test["started"] < aria2.TEST_LIFE:
            return ("Waiting for the browser to open the test link. For a browser that isn't your usual one, copy the "
                    "test link into it."), "Muted.TLabel"
        if receiver.last_taken is not None:
            when, program = receiver.last_taken
            return f"Last download taken from {browser_name(program)}, {browsers.ago(now - when)}.", "Muted.TLabel"
        return "Nothing has come from an extension since Downstream started.", "Muted.TLabel"

    def _poll_catcher(self):
        text, style = self._catcher_news(time.time())
        if self.catcher_status.cget("text") != text:
            self.catcher_status.configure(text=text, style=style)
        self.after(500, self._poll_catcher)

    # ---- updates (from Downstream's GitHub releases: see updates.py)

    def _fill_updates(self, frame: ttk.Frame, daily: tk.BooleanVar):
        px = self.app.theme.px
        self._update_release: updates.Release | None = None
        self._update_state = "idle"  # idle | checking | found | downloading | installing
        self._update_checked = False
        self._update_results: queue.Queue = queue.Queue()
        self._update_stop = threading.Event()
        self._update_polling = False
        ttk.Label(frame, text=f"You have {APP_NAME} {VERSION}.", style="Bold.TLabel").grid(
            row=0, column=0, columnspan=3, sticky="w")
        row = ttk.Frame(frame)
        row.grid(row=1, column=0, columnspan=3, sticky="w", pady=(px(12), 0))
        self.update_button = make_button(row, text="Check for updates", style="Accent.TButton",
                                         command=self._update_action)
        self.update_button.pack(side="left")
        self.update_page = make_button(row, text="What's new", command=self._open_release_page)
        self.update_status = ttk.Label(frame, style="Muted.TLabel", wraplength=px(470), justify="left")
        self.update_status.grid(row=2, column=0, columnspan=3, sticky="w", pady=(px(10), 0))
        self.update_notes = ttk.Label(frame, style="Small.TLabel", wraplength=px(470), justify="left")
        self.update_notes.grid(row=3, column=0, columnspan=3, sticky="w", pady=(px(6), 0))
        ttk.Separator(frame).grid(row=4, column=0, columnspan=3, sticky="we", pady=px(14))
        ttk.Checkbutton(frame, text="Check for updates once a day", variable=daily).grid(
            row=5, column=0, columnspan=3, sticky="w")
        where = (f"Updates come from github.com/{updates.REPO}. Each one is checked against {APP_NAME}'s own "
                 "signature before it's installed; then Downstream restarts.")
        source = updates.running_exe() is None
        if source and updates.can_install():
            where += (" This copy runs from its source code, so the update is installed for your Windows account "
                      "(over the installed copy, if there is one), and that copy starts.")
        elif source:
            where += (" This copy runs from its source code, so it shows what's new but can't install it: "
                      "get the update with git pull.")
        elif updates.wanted_file() == updates.SETUP and not install.is_installed_copy():
            where += (" This copy's folder can't be changed, so the update is installed for your Windows account "
                      "(over the installed copy, if there is one), and that copy starts.")
        ttk.Label(frame, text=where, style="Small.TLabel", wraplength=px(470), justify="left").grid(
            row=6, column=0, columnspan=3, sticky="w", pady=(px(8), 0))
        installed = install.is_installed_copy()
        heading = ttk.Label(frame, text="On this PC", style="Bold.TLabel")
        heading.grid(row=7, column=0, columnspan=3, sticky="w", pady=(px(18), px(4)))
        there = install.installed_version()
        text = (f"{APP_NAME} is installed for your Windows account." if installed else
                f"This copy runs from its source code. {APP_NAME} {install.version_text(there)} is installed too."
                if source and there else
                "This copy runs from its source code." if source else
                f"This is the portable copy. {APP_NAME} {install.version_text(there)} is installed too." if there else
                "This is the portable copy, which needs no installing. An installed one starts faster and has its own "
                "place in Windows: get Downstream-Setup.exe from the release page.")
        about = ttk.Label(frame, text=text, style="Small.TLabel", wraplength=px(470), justify="left")
        about.grid(row=8, column=0, columnspan=3, sticky="w")
        self._install_words = (heading, about)  # (they make way for a release's notes)
        self.install_button = make_button(
            frame, text="Change or uninstall…" if installed else "Get the installer…",
            command=(lambda: InstallDialog(self.app, self)) if installed else self._open_release_page)
        if installed or not (there or source):
            self.install_button.grid(row=9, column=0, columnspan=3, sticky="w", pady=(px(8), 0))

    def _show_notes(self, text: str):
        self.update_notes.configure(text=text)
        for label in self._install_words:
            (label.grid_remove if text else label.grid)()

    def _update_action(self):
        state = self._update_state
        if state == "idle":
            self._check_for_update()
        elif state == "found":
            if not updates.can_install():
                self._open_release_page()
                return
            losing = self.app.losing()
            if losing:
                if self.app.ask_about_losing("Update and lose progress?", self.app.losing_text(losing),
                                             ("Not now", "Update anyway"), parent=self) != 1:
                    return
            elif self.app.manager.any_running() and not ask_yes_no(
                    self, self.theme, "Update and restart?",
                    "Downloads that are running " + ("pause, and carry on once Downstream has restarted."
                                                     if self.app.settings.queue_at_start else
                                                     "pause. They wait in the queue once Downstream has restarted, "
                                                     "until you start it."),
                    yes="Update and restart", no="Not now"):
                return
            self._download_update()
        elif state == "downloading":
            self._update_stop.set()

    def _check_for_update(self):
        self._set_update("checking", "Checking for updates…")
        opts = updates.options(self.app.manager.transport_options())
        results = self._update_results

        def work():
            try:
                results.put(("checked", updates.latest(opts)))
            except updates.UpdateError as e:
                results.put(("error", str(e)))
            except Exception as e:  # noqa: BLE001 - say what happened, whatever it was
                results.put(("error", f"{e.__class__.__name__}: {e}"))

        threading.Thread(target=work, daemon=True, name="ds-update-check").start()
        self._poll_updates()

    def _download_update(self):
        release = self._update_release
        opts = updates.options(self.app.manager.transport_options())
        results, stop = self._update_results, self._update_stop
        stop.clear()
        self._set_update("downloading", "Downloading the update…")

        def work():
            try:
                new = updates.download(release, updates.download_folder(), opts, stop=stop,
                                       progress=lambda got, size: results.put(("progress", (got, size))))
                results.put(("downloaded", new))
            except updates.UpdateError as e:
                results.put(("error", str(e)))
            except Exception as e:  # noqa: BLE001
                results.put(("error", f"{e.__class__.__name__}: {e}"))

        threading.Thread(target=work, daemon=True, name="ds-update-download").start()
        self._poll_updates()

    def _poll_updates(self):
        if self._update_polling:
            return
        self._update_polling = True

        def poll():
            if not self.winfo_exists():
                self._update_stop.set()  # Settings closed: stop a download that's under way
                return
            last_progress = None
            try:
                while True:
                    kind, value = self._update_results.get_nowait()
                    if kind == "progress":
                        last_progress = value  # (only the latest is worth showing)
                    else:
                        self._update_result(kind, value)
            except queue.Empty:
                pass
            if last_progress and self._update_state == "downloading":
                got, size = last_progress
                self.update_status.configure(
                    text=f"Downloading the update… {got * 100 // max(size, 1)}% of {human_size(size)}")
            if self._update_state in ("checking", "downloading") or not self._update_results.empty():
                self.after(100, poll)
            else:
                self._update_polling = False

        poll()

    def _update_result(self, kind: str, value):
        if kind == "checked":
            release: updates.Release = value
            self._update_release, self._update_checked = release, True
            s = self.app.manager.settings
            s.update_checked = time.time()
            if release.is_newer and (not s.update_seen or updates.is_newer(release.version, s.update_seen)):
                s.update_seen = release.version  # seen here: no need to announce it later
            if release.is_newer:
                when = release_date(release.published)
                self._set_update("found", f"{APP_NAME} {release.version} is available"
                                          + (f", released {when}." if when else "."))
                self._show_notes(updates.notes_preview(release.notes))
            else:
                newest = "" if not updates.is_newer(VERSION, release.version) else \
                    f" (The newest release is {release.version}.)"
                self._set_update("idle", f"You have the latest version.{newest}")
        elif kind == "downloaded":
            self._set_update("installing", "Installing the update…")
            try:
                updates.install(value)
            except updates.UpdateError as e:
                self._set_update("found", str(e), warning=True)
                return
            self.app.quit()  # the new version is starting, and takes over once this one has gone
        elif kind == "error":
            stopped = value == "Stopped."
            state = "found" if self._update_state == "downloading" else "idle"
            self._set_update(state, "The update was stopped." if stopped else value, warning=not stopped)

    def _set_update(self, state: str, text: str, warning: bool = False):
        self._update_state = state
        self.update_status.configure(text=text, style="Warning.TLabel" if warning else "Muted.TLabel")
        labels = {"idle": "Check again" if self._update_checked else "Check for updates",
                  "checking": "Checking…", "downloading": "Stop", "installing": "Installing…",
                  "found": "Update and restart" if updates.can_install() else "Open the download page"}
        self.update_button.configure(text=labels[state])
        self.update_button.state(["disabled"] if state in ("checking", "installing") else ["!disabled"])
        if state == "found" and updates.can_install():
            self.update_page.pack(side="left", padx=(self.app.theme.px(8), 0))
        elif state != "downloading":
            self.update_page.pack_forget()
        if state != "found" and state != "downloading":
            self.update_notes.configure(text="")

    def _open_release_page(self):
        release = self._update_release
        url = release.page if release and release.page.startswith("https://github.com/") else updates.page_url()
        webbrowser.open(url)

    def _fill_about(self, frame: ttk.Frame):
        px = self.app.theme.px
        head = ttk.Frame(frame)
        head.grid(row=0, column=0, columnspan=3, sticky="we")
        self._logo(head).pack(side="left", anchor="n", padx=(0, px(16)))
        words = ttk.Frame(head)
        words.pack(side="left", fill="x", expand=True)
        ttk.Label(words, text=APP_NAME, style="Title.TLabel").pack(anchor="w")
        ttk.Label(words, text=f"Version {VERSION}", style="Bold.TLabel").pack(anchor="w", pady=(px(2), 0))
        ttk.Label(words, style="Muted.TLabel", justify="left", wraplength=px(430),
                  text="A download manager with parallel connections, pause and resume, queues with schedules, "
                       "speed limits, file hashes and signed updates. Built entirely on the Python standard "
                       "library.").pack(anchor="w", pady=(px(6), 0))
        terms = ttk.Frame(words)
        terms.pack(anchor="w", fill="x", pady=(px(6), 0))
        ttk.Label(terms, style="Small.TLabel", justify="left", wraplength=px(330),
                  text=f"{licences.COPYRIGHT}. Free software under the GNU GPL, version 3, with no warranty.").pack(side="left")
        make_button(terms, text="Licence…", style="Link.TButton", command=lambda: LicenceDialog(self, self.app.theme).show()).pack(
            side="left", padx=(px(8), 0))
        ttk.Separator(frame).grid(row=1, column=0, columnspan=3, sticky="we", pady=px(14))
        details = self.about_details()[1:]  # (the version is said just above)
        folders = {"Settings and downloads": ("Open", winapi.open_path),
                   "Log file": ("Show", winapi.reveal_in_folder)}
        for r, (label, value) in enumerate(details, start=2):
            ttk.Label(frame, text=label, style="Muted.TLabel").grid(row=r, column=0, sticky="nw",
                                                                    padx=(0, px(16)), pady=px(2))
            shown = self._shortened(value, px(300)) if label in folders else value
            ttk.Label(frame, text=shown, wraplength=px(300), justify="left").grid(row=r, column=1, sticky="w", pady=px(2))
            if label in folders:
                text, action = folders[label]
                make_button(frame, text=text, style="Small.TButton",
                           command=lambda a=action, v=value: a(v)).grid(row=r, column=2, sticky="e", padx=(px(8), 0),
                                                                        pady=px(2))
        r = len(details) + 2
        ttk.Separator(frame).grid(row=r, column=0, columnspan=3, sticky="we", pady=px(14))
        row = ttk.Frame(frame)
        row.grid(row=r + 1, column=0, columnspan=3, sticky="w")
        self.about_copy = make_button(row, text="Copy these details", command=self._copy_about)
        self.about_copy.pack(side="left")
        make_button(row, text="Keyboard shortcuts", command=self._shortcuts).pack(side="left", padx=(px(8), 0))
        ttk.Label(frame, text="Paste the details into a bug report, so it says which version you have.",
                  style="Small.TLabel").grid(row=r + 2, column=0, columnspan=3, sticky="w", pady=(px(8), 0))

    def _shortened(self, path: str, width: int) -> str:
        """A path on one line: its middle folders left out if it's too long (Open and Copy still have all of it)."""
        measure, parts = self.theme.fonts["base"].measure, path.split("\\")
        head, tail, shown = parts[:2], parts[2:], path  # (the drive and first folder stay, and as much of the end as fits)
        while measure(shown) > width and len(tail) > 1:
            tail = tail[1:]
            shown = "\\".join([*head, "…", *tail])
        return shown

    def _shortcuts(self):
        self.app.show_shortcuts()  # its own modal window, which takes the grab...
        if self.winfo_exists():
            self.grab_set()  # ...so take it back: Settings is still open

    def _copy_about(self):
        text = "\n".join(f"{label}: {value}" for label, value in [(APP_NAME, VERSION)] + self.about_details()[1:])
        self.clipboard_clear()
        self.clipboard_append(text)
        self.app._last_clip = text  # not a link to offer to download
        self.about_copy.configure(text="Copied")
        self.after(1500, lambda: self.about_copy.winfo_exists() and self.about_copy.configure(
            text="Copy these details"))

    # ---- browsers

    def _fill_browsers(self, frame: ttk.Frame):
        px = self.app.theme.px
        found = browsers.installed_browsers()
        self._browser_labels: list[tuple[browsers.Browser, ttk.Label]] = []
        row = 0
        for b in found:
            ttk.Label(frame, text=b.name).grid(row=row, column=0, sticky="w", padx=(0, px(16)), pady=px(3))
            label = ttk.Label(frame)
            label.grid(row=row, column=1, sticky="w")
            if b.supported:
                make_button(frame, text="Set up…", command=lambda b=b: self._setup_browser(b)).grid(
                    row=row, column=2, sticky="e", padx=(px(12), 0), pady=px(1))
            self._browser_labels.append((b, label))
            row += 1
        for exe, last in self.app.contacts.others(found):  # portable browsers that have the extension
            ttk.Label(frame, text=Path(exe).stem.capitalize()).grid(row=row, column=0, sticky="w",
                                                                   padx=(0, px(16)), pady=px(3))
            ttk.Label(frame, text=f"Connected · last heard from {browsers.ago(time.time() - last)}",
                      style="Success.TLabel").grid(row=row, column=1, sticky="w")
            row += 1
        if not row:
            ttk.Label(frame, text="No browsers were found in Windows' list of installed browsers.",
                      style="Muted.TLabel").grid(row=0, column=0, columnspan=3, sticky="w")
        self._refresh_browsers()

    def _refresh_browsers(self):
        if not self.winfo_exists():
            return
        now = time.time()
        for b, label in self._browser_labels:
            if not b.supported:
                text, style = "Not supported yet (Firefox needs its own, Mozilla-signed extension)", "Muted.TLabel"
            else:
                last = self.app.contacts.last_contact(b)
                if last:
                    text, style = f"Connected · last heard from {browsers.ago(now - last)}", "Success.TLabel"
                else:
                    text, style = "Not set up yet", "Muted.TLabel"
            if label.cget("text") != text:
                label.configure(text=text, style=style)
        self.after(1000, self._refresh_browsers)

    def _setup_browser(self, browser: "browsers.Browser"):
        BrowserSetupDialog(self, self.app, browser).show()
        if self.winfo_exists():
            self.grab_set()  # the setup window took the grab; take it back


class BrowserSetupDialog(Dialog):
    """Step-by-step help for loading the extension into one browser, which turns green once it works."""

    def __init__(self, master, app: "App", browser: "browsers.Browser"):
        super().__init__(master, app.theme, f"Set up {browser.name}")
        self.app = app
        self.browser = browser
        self.before = app.contacts.last_contact(browser)
        px = app.theme.px
        wrap = px(460)
        b = self.body
        b.columnconfigure(1, weight=1)
        ttk.Label(b, text=f"Catch downloads in {browser.name}", style="Title.TLabel").grid(
            row=0, column=0, columnspan=3, sticky="w")
        ttk.Label(b, wraplength=wrap + px(30), justify="left", style="Muted.TLabel",
                  text=f"Browsers only let you add extensions yourself, so this takes a minute in {browser.name}. "
                       "You only do it once.").grid(row=1, column=0, columnspan=3, sticky="w", pady=(px(4), px(14)))

        def step(row: int, number: str, text: str, gap: int = 12):
            ttk.Label(b, text=number, style="Heading.TLabel").grid(row=row, column=0, sticky="nw", padx=(0, px(12)),
                                                                  pady=(0, px(gap)))
            ttk.Label(b, text=text, wraplength=wrap, justify="left").grid(row=row, column=1, columnspan=2, sticky="nw",
                                                                         pady=(0, px(gap)))

        def copy_row(row: int, text: str):
            var = tk.StringVar(value=text)
            self._vars.append(var)  # a StringVar that Python frees empties its entry
            ttk.Entry(b, textvariable=var, state="readonly").grid(row=row, column=1, sticky="we", pady=(0, px(16)))
            button = make_button(b, text="Copy")
            button.configure(command=lambda: self._copy(text, button))
            button.grid(row=row, column=2, padx=(px(8), 0), pady=(0, px(16)))

        self._vars: list[tk.StringVar] = []
        self.folder = str(app.extension_folder())
        # Browsers ignore chrome:// pages passed on their command line, so the address is pasted by hand.
        step(2, "1", f"In {browser.name}, open a new tab, paste this address and press Enter. It's already "
                     "copied.", gap=6)
        copy_row(3, browser.extensions_page)
        step(4, "2", f"Turn on Developer mode. {browser.developer_mode_hint}", gap=16)
        step(5, "3", "Click Load unpacked. Copy the folder below, click the address bar at the top of the folder "
                     "window, press Ctrl+V and Enter, then click Select Folder.", gap=6)
        copy_row(6, self.folder)
        private = browser.private_windows
        step(7, "4", f"Optional: to catch downloads in {private} windows too, click Details on the Downstream "
                     f"card and turn on Allow in {private}.")
        port = app.settings.server_port
        if port != DEFAULT_EXTENSION_PORT:
            step(8, "5", f"Downstream uses port {port}, not the usual {DEFAULT_EXTENSION_PORT}: click Details, "
                         f"then Extension options, and enter {port}.")
        self.status = ttk.Label(b, wraplength=wrap + px(30), justify="left")
        self.status.grid(row=9, column=0, columnspan=3, sticky="w", pady=(px(6), 0))
        row = ttk.Frame(b)
        row.grid(row=10, column=0, columnspan=3, sticky="e", pady=(px(16), 0))
        make_button(row, text="Close", style="Accent.TButton", command=self.cancel).pack(side="left")
        self._copy(browser.extensions_page)
        self._poll()

    def _copy(self, text: str, button=None):
        self.clipboard_clear()
        self.clipboard_append(text)
        if button is not None and self.app.theme.modern_layout:  # it says so for a moment (not in the legacy look)
            button.configure(text="Copied")
            self.after(fx.HOLD, lambda: button.winfo_exists() and button.configure(text="Copy"))

    def _poll(self):
        if not self.winfo_exists():
            return
        name = self.browser.name
        last = self.app.contacts.last_contact(self.browser)
        if not self.app.server.running or not self.app.settings.browser_integration:
            text = ("Downstream isn't accepting downloads from browsers right now, so the extension can't reach "
                    "it. Turn on “Accept downloads from the browser extension” in Settings > Browser.")
            style = "Warning.TLabel"
        elif last and (self.before is None or last > self.before):
            text, style = f"{name} is connected. Downloads you start in it now go to Downstream.", "Success.TLabel"
        elif last:
            text = f"{name} is already connected (last heard from {browsers.ago(time.time() - last)})."
            style = "Success.TLabel"
        else:
            text, style = f"Waiting for {name}… This turns green as soon as the extension is loaded.", "Muted.TLabel"
        if self.status.cget("text") != text:
            self.status.configure(text=text, style=style)
        self.after(500, self._poll)


DEFAULT_EXTENSION_PORT = 7311  # the port in browser_extension/common.js


CAP_PERIODS = {"day": "a day", "month": "a month"}
_DAY_NAMES = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")


def days_text(days: list[int]) -> str:
    """[0, 1, 2, 3, 4] -> "Mon–Fri"; runs of three or more days are shown as a range."""
    days = sorted(set(days))
    if days == list(range(7)):
        return "Every day"
    if days == [5, 6]:
        return "Weekends"
    parts, i = [], 0
    names = [i18n.auto(name) for name in _DAY_NAMES]
    while i < len(days):
        j = i
        while j + 1 < len(days) and days[j + 1] == days[j] + 1:
            j += 1
        if j - i >= 2:
            parts.append(f"{names[days[i]]}–{names[days[j]]}")
        else:
            parts += [names[d] for d in days[i:j + 1]]
        i = j + 1
    return ", ".join(parts) or "No days"


class SpeedRuleDialog(Dialog):
    """A speed limit for certain hours. show() returns the rule (as in Settings.speed_rules), or None."""

    def __init__(self, master, theme, twelve: bool):
        super().__init__(master, theme, "Speed by time of day")
        px = theme.px
        b = self.body
        b.columnconfigure(1, weight=1)
        ttk.Label(b, text="Limit the speed at certain times", style="Title.TLabel").grid(
            row=0, column=0, columnspan=2, sticky="w", pady=(0, px(12)))
        ttk.Label(b, text="Days").grid(row=1, column=0, sticky="w", padx=(0, px(12)), pady=px(3))
        days = ttk.Frame(b)
        days.grid(row=1, column=1, sticky="w")
        self.day_vars = [tk.BooleanVar(value=i < 5) for i in range(7)]
        for name, dv in zip(_DAY_NAMES, self.day_vars):
            ttk.Checkbutton(days, text=name, variable=dv).pack(side="left", padx=(0, px(8)))
        ttk.Label(b, text="From").grid(row=2, column=0, sticky="w", padx=(0, px(12)), pady=px(3))
        hours = ttk.Frame(b)
        hours.grid(row=2, column=1, sticky="w", pady=px(3))
        self.start_var = tk.StringVar(value="9:00 AM" if twelve else "09:00")
        self.end_var = tk.StringVar(value="5:00 PM" if twelve else "17:00")
        first = ttk.Entry(hours, textvariable=self.start_var, width=10)
        first.pack(side="left")
        ttk.Label(hours, text="to").pack(side="left", padx=px(8))
        ttk.Entry(hours, textvariable=self.end_var, width=10).pack(side="left")
        ttk.Label(b, text="An end before the start runs through midnight.", style="Small.TLabel").grid(
            row=3, column=1, sticky="w")
        ttk.Label(b, text="Speed").grid(row=4, column=0, sticky="w", padx=(0, px(12)), pady=(px(8), px(3)))
        self.limit_var = tk.StringVar(value="1 MB/s")
        ttk.Combobox(b, textvariable=self.limit_var, values=SPEED_PRESETS, width=12).grid(
            row=4, column=1, sticky="w", pady=(px(8), px(3)))
        buttons = ttk.Frame(b)
        buttons.grid(row=5, column=0, columnspan=2, sticky="e", pady=(px(16), 0))
        make_button(buttons, text="Cancel", command=self.cancel).pack(side="left")
        make_button(buttons, text="Add", style="Accent.TButton", command=self._ok).pack(side="left", padx=(px(8), 0))
        order_buttons(theme, buttons)
        self.bind("<Return>", lambda e: self._ok())
        self._first = first

    def show(self, focus=None, wait=None):
        return super().show(focus=focus or self._first, wait=wait)

    def _ok(self):
        start, end = clock.parse(self.start_var.get()), clock.parse(self.end_var.get())
        days = [i for i, dv in enumerate(self.day_vars) if dv.get()]
        problem = None
        if not start or not end:
            problem = "Enter the times like 9:00 AM, 5 PM or 17:00."
        elif not days:
            problem = "Choose at least one day."
        else:
            try:
                limit = parse_speed(self.limit_var.get())
            except ValueError:
                problem = "Enter a speed such as 500 KB/s or 2 MB/s, or Unlimited."
        if problem:
            show_message(self, self.theme, "Speed by time of day", problem, "warning")
            return
        self.result = {"days": days, "start": start, "end": end, "limit": limit}
        self.destroy()


class QueueDialog(Dialog):
    """A queue's name, how many of its downloads run at once, and its schedule. show() returns the values
    (as in Settings.queues, without the id), or None."""

    def __init__(self, master, theme, twelve: bool, queue: dict | None = None, taken: set[str] = frozenset()):
        super().__init__(master, theme, "Queue")
        px = theme.px
        self.taken = taken  # the other queues' names, in lower case
        q = queue or {"name": "", "max": 0, "sched_enabled": False, "start": "", "stop": "", "days": list(range(7))}
        self.twelve = twelve
        b = self.body
        b.columnconfigure(1, weight=1)
        ttk.Label(b, text="Edit the queue" if queue else "A new queue", style="Title.TLabel").grid(
            row=0, column=0, columnspan=2, sticky="w", pady=(0, px(12)))
        ttk.Label(b, text="Name").grid(row=1, column=0, sticky="w", padx=(0, px(12)), pady=px(3))
        self.name_var = tk.StringVar(value=q["name"])
        first = ttk.Entry(b, textvariable=self.name_var, width=30)
        first.grid(row=1, column=1, sticky="w", pady=px(3))
        ttk.Label(b, text="At once").grid(row=2, column=0, sticky="w", padx=(0, px(12)), pady=px(3))
        at_once = ttk.Frame(b)
        at_once.grid(row=2, column=1, sticky="w", pady=px(3))
        self.max_var = tk.StringVar(value=str(q["max"]))
        ttk.Spinbox(at_once, from_=0, to=50, textvariable=self.max_var, width=4).pack(side="left")
        ttk.Label(at_once, text="downloads (0: as many as the overall limit allows)", style="Small.TLabel").pack(
            side="left", padx=(px(8), 0))
        self.sched_var = tk.BooleanVar(value=q["sched_enabled"])
        ttk.Checkbutton(b, text="Start and stop it on a schedule", variable=self.sched_var).grid(
            row=3, column=0, columnspan=2, sticky="w", pady=(px(12), px(3)))
        hours = ttk.Frame(b)
        hours.grid(row=4, column=1, sticky="w", pady=px(3))
        ttk.Label(b, text="Start at").grid(row=4, column=0, sticky="w", padx=(0, px(12)))
        self.start_var = tk.StringVar(value=clock.show(q["start"], twelve))
        self.stop_var = tk.StringVar(value=clock.show(q["stop"], twelve))
        ttk.Entry(hours, textvariable=self.start_var, width=10).pack(side="left")
        ttk.Label(hours, text="stop at").pack(side="left", padx=px(8))
        ttk.Entry(hours, textvariable=self.stop_var, width=10).pack(side="left")
        ttk.Label(hours, text="(leave empty to never stop)", style="Small.TLabel").pack(side="left", padx=(px(8), 0))
        ttk.Label(b, text="On").grid(row=5, column=0, sticky="w", padx=(0, px(12)))
        days = ttk.Frame(b)
        days.grid(row=5, column=1, sticky="w", pady=px(3))
        self.day_vars = [tk.BooleanVar(value=i in q["days"]) for i in range(7)]
        for name, dv in zip(_DAY_NAMES, self.day_vars):
            ttk.Checkbutton(days, text=name, variable=dv).pack(side="left", padx=(0, px(8)))
        buttons = ttk.Frame(b)
        buttons.grid(row=6, column=0, columnspan=2, sticky="e", pady=(px(16), 0))
        make_button(buttons, text="Cancel", command=self.cancel).pack(side="left")
        make_button(buttons, text="Save" if queue else "Add", style="Accent.TButton", command=self._ok).pack(
            side="left", padx=(px(8), 0))
        order_buttons(self.theme, buttons)
        self.bind("<Return>", lambda e: self._ok())
        self._first = first

    def show(self, focus=None, wait=None):
        return super().show(focus=focus or self._first, wait=wait)

    def _ok(self):
        name = self.name_var.get().strip()
        start, stop = clock.parse(self.start_var.get()), clock.parse(self.stop_var.get())
        days = [i for i, dv in enumerate(self.day_vars) if dv.get()]
        problem = None
        if not name:
            problem = "Give the queue a name."
        elif name.lower() == "main queue" or name.lower() in self.taken:
            problem = "There's already a queue with that name: choose another."
        elif start is None or stop is None:
            problem = "Enter the times like 11:00 PM, 6 AM or 23:00."
        elif self.sched_var.get() and not (start or stop):
            problem = "Enter a start time or a stop time."
        elif self.sched_var.get() and not days:
            problem = "Choose at least one day."
        if problem:
            show_message(self, self.theme, "Queue", problem, "warning")
            return
        self.result = {"name": name[:60], "max": int_value(self.max_var, 0, 50, 0), "sched_enabled": self.sched_var.get(),
                       "start": start, "stop": stop, "days": days or list(range(7))}
        self.destroy()


class QueuesDialog(Dialog):
    """Tools > Queues: the main queue and any others. Each has its own downloads, its own number running at
    once (within the overall limit) and its own schedule, and starts and stops on its own."""

    def __init__(self, app: "App"):
        super().__init__(app.root, app.theme, "Queues", modal=False)
        self.app = app
        px = app.theme.px
        b = self.body
        b.columnconfigure(0, weight=1)
        b.rowconfigure(2, weight=1)
        ttk.Label(b, text="Queues", style="Title.TLabel").grid(row=0, column=0, columnspan=2, sticky="w")
        ttk.Label(b, text="Each queue runs its own downloads, a set number at once, on its own schedule. Put a "
                          "download in a queue when adding it, or later with Move to queue.", style="Muted.TLabel",
                  wraplength=px(560), justify="left").grid(row=1, column=0, columnspan=2, sticky="w",
                                                           pady=(px(2), px(12)))
        self.list = ttk.Treeview(b, columns=("name", "at_once", "schedule", "state"), show="headings", height=7,
                                 selectmode="browse")
        for col, title, width in (("name", "Queue", 170), ("at_once", "At once", 150), ("schedule", "Schedule", 200),
                                  ("state", "Now", 80)):
            self.list.heading(col, text=title, anchor="w")
            self.list.column(col, width=px(width))
        self.list.grid(row=2, column=0, sticky="nsew")
        self.list.said = True
        self.list.bind("<<TreeviewSelect>>", lambda e: self._sync())
        self.list.bind("<Double-1>", lambda e: self._edit())
        side = ttk.Frame(b)
        side.grid(row=2, column=1, sticky="n", padx=(px(10), 0))
        make_button(side, text="Add…", command=self._add).pack(fill="x")
        self.edit_button = make_button(side, text="Edit…", command=self._edit)
        self.edit_button.pack(fill="x", pady=(px(6), 0))
        self.toggle_button = make_button(side, text="Stop", command=self._toggle)
        self.toggle_button.pack(fill="x", pady=(px(6), 0))
        self.remove_button = make_button(side, text="Remove", command=self._remove)
        self.remove_button.pack(fill="x", pady=(px(6), 0))
        self.remove_button.why = "The main queue stays: other queues can be removed."
        buttons = ttk.Frame(b)
        buttons.grid(row=3, column=0, columnspan=2, sticky="e", pady=(px(16), 0))
        make_button(buttons, text="Close", style="Accent.TButton", command=self.cancel).pack(side="left")
        self._fill()
        self.show()

    def _schedule_text(self, enabled: bool, start: str, stop: str, days: list[int]) -> str:
        if not enabled:
            return "—"
        twelve = clock.twelve_hour(self.app.settings.clock)
        hours = " – ".join(clock.show(t, twelve) for t in (start, stop) if t) if start and stop else \
            (f"starts {clock.show(start, twelve)}" if start else f"stops {clock.show(stop, twelve)}")
        return f"{days_text(days)}, {hours}"

    def _fill(self, select: str | None = None):
        s, manager = self.app.settings, self.app.manager
        chosen = select if select is not None else (self.list.selection() or ("main",))[0]
        self.list.delete(*self.list.get_children())
        rows = [("main", "Main queue", f"{s.max_concurrent} (the overall limit)",
                 self._schedule_text(s.sched_enabled, s.sched_start, s.sched_stop, s.sched_days), "")]
        rows += [(q["id"], q["name"], str(q["max"]) if q["max"] else "Up to the overall limit",
                  self._schedule_text(q["sched_enabled"], q["start"], q["stop"], q["days"]), q["id"]) for q in s.queues]
        for iid, name, at_once, schedule, qid in rows:
            state = "Running" if manager.queue_is_running(qid) else "Stopped"
            self.list.insert("", "end", iid=iid, values=(name, at_once, schedule, state))
        if self.list.exists(chosen):
            self.list.selection_set(chosen)
        self._sync()

    def _chosen(self) -> str | None:
        """The chosen queue's id ("" for the main one), or None."""
        sel = self.list.selection()
        return None if not sel else ("" if sel[0] == "main" else sel[0])

    def _sync(self):
        qid = self._chosen()
        running = qid is not None and self.app.manager.queue_is_running(qid)
        self.toggle_button.configure(text="Stop" if running else "Start")
        self.remove_button.state(["!disabled"] if qid else ["disabled"])

    def _taken(self, but: str = "") -> set[str]:
        return {q["name"].lower() for q in self.app.settings.queues if q["id"] != but}

    def _add(self):
        values = QueueDialog(self, self.theme, clock.twelve_hour(self.app.settings.clock), taken=self._taken()).show()
        if values:
            qid = self.app.manager.add_queue(values["name"], values["max"])
            self.app.manager.queue_settings(qid).update(values)
            self.app.queues_changed()
            self._fill(select=qid)

    def _edit(self):
        qid = self._chosen()
        if qid is None:
            return
        if not qid:  # the main queue: its settings are in Settings (the overall limit and the scheduler)
            self.app.settings_dialog("scheduler")
            return
        q = self.app.manager.queue_settings(qid)
        values = QueueDialog(self, self.theme, clock.twelve_hour(self.app.settings.clock), q,
                             taken=self._taken(qid)).show()
        if values:
            renamed = values["name"] != q["name"]
            q.update(values)
            self.app.queues_changed(rebuild=renamed)
            self._fill()

    def _toggle(self):
        qid = self._chosen()
        if qid is not None:
            self.app.toggle_queue(qid)
            self._fill()

    def _remove(self):
        qid = self._chosen()
        if not qid:
            return
        name = self.app.manager.queue_name(qid)
        if not ask_yes_no(self, self.theme, "Remove the queue?",
                          f"Remove “{name}”? Its downloads move to the main queue.", yes="Remove"):
            return
        self.app.manager.remove_queue(qid)
        self.app.queues_changed()
        self._fill(select="main")


AFTER_LABELS = {
    "none": "Do nothing",
    "exit": "Quit Downstream",
    "sleep": "Put the computer to sleep",
    "shutdown": "Shut down the computer",
}

LOOK_LABELS = {
    "modernized": "Modernized",
    "modern": "Modern",
    "legacy": "Legacy (the original look)",
}
# Modernized's dark windows (Settings.dark_shade).
SHADE_LABELS = {"dark": N_("Near-black"), "black": N_("Black"), "grey": N_("Soft grey")}


CONTRAST_LABELS = {"system": "Same as Windows", "normal": "Standard", "high": "Higher"}
MOTION_LABELS = {"system": "Same as Windows", "on": "Yes", "off": "No"}
HOLD_LABELS = {0: "As usual", 10: "10 seconds", 20: "20 seconds", -1: "Until I close them"}


def clock_labels() -> dict[str, str]:
    return {
        "system": f"Like Windows ({'12' if clock.twelve_hour('system') else '24'}-hour)",
        "12": "12-hour (2:30 PM)",
        "24": "24-hour (14:30)",
    }


# =========================================================================== Properties


class PropertiesDialog(Dialog):
    CAPTION = True  # (its heading is the file's name)

    def __init__(self, app: "App", task):
        super().__init__(app.root, app.theme, "Download properties")
        self.app, self.task = app, task
        theme, px = app.theme, app.theme.px
        running = task.is_running
        self.name_var = tk.StringVar(value=task.filename)
        self.url_var = tk.StringVar(value=task.url)
        self.referer_var = tk.StringVar(value=task.referer)
        self.cookies_var = tk.StringVar(value=task.cookies)
        self.user_var = tk.StringVar(value=task.auth_user)
        self.pass_var = tk.StringVar(value=unprotect_secret(task.auth_secret))
        self.conn_var = tk.StringVar(value=connections_label(task.connections or app.manager.settings.connections))
        self.limit_var = tk.StringVar(value=speed_label(task.speed_limit))
        self.sum_type_var = tk.StringVar(value=_KIND_TO_CHECKSUM.get(task.checksum_type, "None"))
        self.sum_var = tk.StringVar(value=task.checksum_value)
        self._results: queue.Queue = queue.Queue()

        ttk.Label(self.body, text=task.filename, style="Title.TLabel", wraplength=px(520)).pack(anchor="w")
        ttk.Label(self.body, text="\n".join(filter(None, (app.status_text(task), app.advice(task)))),
                  style="Muted.TLabel", wraplength=px(560), justify="left").pack(anchor="w", pady=(px(2), px(12)))
        nb = make_notebook(self.body)
        nb.pack(fill="both", expand=True)

        # ---- General
        g = ttk.Frame(nb, padding=px(16))
        g.columnconfigure(1, weight=1)
        nb.add(g, text="General")
        state = "disabled" if running else "normal"
        rows = [
            ("File name", ttk.Entry(g, textvariable=self.name_var, width=58, state=state)),
            ("Address", ttk.Entry(g, textvariable=self.url_var, state=state)),
            ("Referer", ttk.Entry(g, textvariable=self.referer_var, state=state)),
        ]
        for r, (label, widget) in enumerate(rows):
            ttk.Label(g, text=label).grid(row=r, column=0, sticky="w", padx=(0, px(12)), pady=px(3))
            widget.grid(row=r, column=1, sticky="we", pady=px(3))
        hint = ("Pause the download to change these." if running else
                "If a link expires, paste a fresh one here; progress is kept when it is the same file.")
        ttk.Label(g, text=hint, style="Small.TLabel").grid(row=3, column=1, sticky="w", pady=(0, px(8)))
        facts = [
            ("Folder", task.folder),
            ("Size", human_size(task.size) if task.size is not None else "Unknown"),
            ("Downloaded", human_size(task.downloaded)),
            ("Category", task.category),
            ("Resume", {True: "Supported", False: "Not supported by the server", None: "Not checked yet"}[task.resumable]),
            ("Type", task.content_type or "—"),
            ("Server address", task.final_url if task.final_url and task.final_url != task.url else "—"),
            ("Added", format_timestamp(task.created)),
            ("Finished", format_timestamp(task.completed_at) or "—"),
            ("Time downloading", human_duration(task.active_seconds) or "—"),
        ]
        if task.active_seconds > 1 and task.downloaded:
            facts.append(("Average speed", human_speed(task.downloaded / task.active_seconds)))
        self._facts_in_columns(g, facts)
        r = 5
        ttk.Label(g, text="When done").grid(row=r, column=0, sticky="w", padx=(0, px(12)), pady=(px(10), px(3)))
        self.when_done = _WhenDoneRow(g, theme, task.when_done, task.when_done_target)
        self.when_done.frame.grid(row=r, column=1, sticky="we", pady=(px(10), px(3)))
        self.queue_choice = _QueueChoice(app, g, r + 1, app.manager.queue_of(task))
        self.sequential_var = tk.BooleanVar(value=task.sequential)
        ttk.Checkbutton(g, text="Download it in order, so it can be previewed while it downloads",
                        variable=self.sequential_var).grid(row=r + 2, column=1, sticky="w", pady=px(3))

        # ---- Connection
        c = ttk.Frame(nb, padding=px(16))
        c.columnconfigure(1, weight=1)
        nb.add(c, text="Connection")
        ttk.Label(c, text="Connections").grid(row=0, column=0, sticky="w", padx=(0, px(12)), pady=px(3))
        conns = ttk.Frame(c)
        conns.grid(row=0, column=1, sticky="we")
        connections_choice(conns, self.conn_var).pack(side="left")
        if task.automatic:
            n = task.active_connections
            ttk.Label(conns, text=f"Using {n} now" if n else "As many as make it faster",
                      style="Small.TLabel").pack(side="left", padx=(px(10), 0))
        ttk.Label(c, text="Speed limit").grid(row=1, column=0, sticky="w", padx=(0, px(12)), pady=px(3))
        ttk.Combobox(c, textvariable=self.limit_var, values=SPEED_PRESETS, width=12).grid(row=1, column=1, sticky="w")
        ttk.Label(c, text="Speed limit and connections apply right away, even while downloading.",
                  style="Small.TLabel").grid(row=2, column=1, sticky="w", pady=(0, px(8)))
        ttk.Label(c, text="Cookies").grid(row=3, column=0, sticky="w", padx=(0, px(12)), pady=px(3))
        ttk.Entry(c, textvariable=self.cookies_var, state=state).grid(row=3, column=1, sticky="we")
        ttk.Label(c, text="Username").grid(row=4, column=0, sticky="w", padx=(0, px(12)), pady=px(3))
        ttk.Entry(c, textvariable=self.user_var, state=state).grid(row=4, column=1, sticky="we")
        ttk.Label(c, text="Password").grid(row=5, column=0, sticky="w", padx=(0, px(12)), pady=px(3))
        ttk.Entry(c, textvariable=self.pass_var, show="•", state=state).grid(row=5, column=1, sticky="we")
        ttk.Label(c, text="Headers").grid(row=6, column=0, sticky="nw", padx=(0, px(12)), pady=px(3))
        self.headers_text = _ScrolledText(c, theme, height=4, width=50, mono=True)
        self.headers_text.set(format_header_lines(task.headers))
        self.headers_text.grid(row=6, column=1, sticky="we", pady=px(3))
        ttk.Label(c, text="Mirrors").grid(row=7, column=0, sticky="nw", padx=(0, px(12)), pady=px(3))
        self.mirrors_text = _ScrolledText(c, theme, height=3, width=50, mono=True)
        self.mirrors_text.set("\n".join(task.mirrors))
        self.mirrors_text.grid(row=7, column=1, sticky="we", pady=px(3))
        ttk.Label(c, text="Other addresses for the same file, one per line: its connections are shared between them. "
                          "Logins and cookies still go only to the main address's site.", style="Small.TLabel",
                  wraplength=px(440), justify="left").grid(row=8, column=1, sticky="w")
        self.key_var = tk.StringVar(value=task.auth_key)
        if sftp.is_sftp(task.url):
            ttk.Label(c, text="Key file").grid(row=9, column=0, sticky="w", padx=(0, px(12)), pady=px(3))
            keys = ttk.Frame(c)
            keys.grid(row=9, column=1, sticky="we", pady=px(3))
            ttk.Entry(keys, textvariable=self.key_var, state=state).pack(side="left", fill="x", expand=True)
            browse = make_button(keys, text="Browse…", command=lambda: browse_key(self, self.key_var))
            browse.pack(side="left", padx=(px(8), 0))
            if running:
                browse.state(["disabled"])
        self.unchecked_var = tk.BooleanVar(value=task.unchecked)
        if not sftp.is_sftp(task.url) and (is_encrypted(task.url) or task.problem == "certificate"):
            box = ttk.Checkbutton(c, text="Don't check its site's certificate, until Downstream closes (saved logins "
                                          "aren't sent)", variable=self.unchecked_var)
            box.grid(row=9, column=1, sticky="w", pady=(px(8), 0))
            if running:
                box.state(["disabled"])
        if running:
            self.headers_text.text.configure(state="disabled")
            self.mirrors_text.text.configure(state="disabled")

        # ---- Notes
        n = ttk.Frame(nb, padding=px(16))
        n.columnconfigure(1, weight=1)
        n.rowconfigure(2, weight=1)
        nb.add(n, text="Notes")
        ttk.Label(n, text="Tags").grid(row=0, column=0, sticky="nw", padx=(0, px(12)), pady=px(6))
        self.tags = library.TagField(n, app, task.tags)
        self.tags.grid(row=0, column=1, sticky="we", pady=px(3))
        ttk.Label(n, text="Words of your own, separated by commas. The sidebar lists them.", style="Small.TLabel").grid(
            row=1, column=1, sticky="w", pady=(0, px(8)))
        ttk.Label(n, text="Note").grid(row=2, column=0, sticky="nw", padx=(0, px(12)), pady=px(6))
        self.note_text = _ScrolledText(n, theme, height=10, width=50)
        self.note_text.set(task.note)
        self.note_text.grid(row=2, column=1, sticky="nsew", pady=px(3))

        # ---- Checksum
        k = ttk.Frame(nb, padding=px(16))
        k.columnconfigure(1, weight=1)
        nb.add(k, text="Checksum")
        ttk.Label(k, text="Type").grid(row=0, column=0, sticky="w", padx=(0, px(12)), pady=px(3))
        ttk.Combobox(k, textvariable=self.sum_type_var, values=CHECKSUM_LABELS, state="readonly", width=10).grid(
            row=0, column=1, sticky="w")
        ttk.Label(k, text="Expected").grid(row=1, column=0, sticky="w", padx=(0, px(12)), pady=px(3))
        ttk.Entry(k, textvariable=self.sum_var, font=theme.fonts["mono"], width=60).grid(row=1, column=1, sticky="we")
        ttk.Label(k, text="Actual").grid(row=2, column=0, sticky="nw", padx=(0, px(12)), pady=px(3))
        self.actual_label = ttk.Label(k, text=task.checksum_actual or "—", font=theme.fonts["mono"],
                                      wraplength=px(440))
        self.actual_label.grid(row=2, column=1, sticky="w", pady=px(3))
        self.verify_label = ttk.Label(k, text="")
        self.verify_label.grid(row=3, column=1, sticky="w", pady=px(3))
        verify = make_button(k, text="Calculate now", command=self._verify_now)
        verify.grid(row=4, column=1, sticky="w", pady=(px(8), 0))
        verify.why = "The file's checksum can be worked out once the download is complete."
        if task.status != Status.COMPLETED and not (task.file_complete and os.path.exists(task.path)):
            verify.state(["disabled"])
            ttk.Label(k, text="Available once the download is complete.", style="Small.TLabel").grid(
                row=5, column=1, sticky="w")
        if task.checksum_ok is True:
            self.verify_label.configure(text="Matches the expected value", style="Success.TLabel")
        elif task.checksum_ok is False:
            self.verify_label.configure(text="Does not match the expected value", style="Danger.TLabel")

        # ---- Log
        lg = ttk.Frame(nb, padding=px(12))
        nb.add(lg, text="Log")
        log = _ScrolledText(lg, theme, height=14, width=80, mono=True, readonly=True)
        log.pack(fill="both", expand=True)
        log.set("\n".join(f"{time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(ts))}  {msg}"
                          for ts, msg in list(task.log_lines)))
        log.text.see("end")

        buttons = ttk.Frame(self.body)
        buttons.pack(anchor="e", pady=(px(16), 0))
        make_button(buttons, text="Cancel", command=self.cancel).pack(side="left")
        make_button(buttons, text="Save", style="Accent.TButton", command=self._save).pack(side="left", padx=(px(8), 0))
        order_buttons(self.theme, buttons)
        self.show()

    def _facts_in_columns(self, g: ttk.Frame, facts: list[tuple[str, str]]) -> None:
        """What's known about the download, two to a row (the long ones have a row each)."""
        px, measure = self.theme.px, self.theme.fonts["base"].measure
        edge = measure("Time downloading") + px(16)
        g.columnconfigure(0, minsize=edge)
        box = ttk.Frame(g)
        box.grid(row=4, column=0, columnspan=2, sticky="we")
        box.columnconfigure(0, minsize=edge)
        box.columnconfigure(2, minsize=edge)
        box.columnconfigure(1, weight=1, uniform="facts")
        box.columnconfigure(3, weight=1, uniform="facts")
        row = side = 0
        long = ("Folder", "Server address")  # these have a row to themselves, first
        for label, value in sorted(facts, key=lambda fact: fact[0] not in long):
            wide = label in long
            ttk.Label(box, text=label, style="Muted.TLabel").grid(row=row, column=2 * side, sticky="nw", pady=px(1))
            ttk.Label(box, text=value, justify="left", wraplength=px(430 if wide else 150)).grid(
                row=row, column=2 * side + 1, columnspan=3 if wide else 1, sticky="w", pady=px(1))
            if wide or side:
                row, side = row + 1, 0
            else:
                side = 1

    def _verify_now(self):
        kind = _CHECKSUM_TO_KIND.get(self.sum_type_var.get()) or "sha256"
        path = self.task.path
        self.verify_label.configure(text=f"Calculating {kind.upper()}…", style="Muted.TLabel")

        def work():
            try:
                self._results.put(("ok", kind, compute_checksum(path, kind)))
            except OSError as e:
                self._results.put(("error", kind, str(e)))

        threading.Thread(target=work, daemon=True).start()
        self._poll_verify()

    def _poll_verify(self):
        if not self.winfo_exists():
            return
        try:
            status, kind, value = self._results.get_nowait()
        except queue.Empty:
            self.after(150, self._poll_verify)
            return
        if status == "error":
            self.verify_label.configure(text=value, style="Danger.TLabel")
            return
        self.actual_label.configure(text=value)
        self.task.checksum_actual = value
        expected = self.sum_var.get().strip().lower()
        if self.sum_type_var.get() == "None":
            self.sum_type_var.set(_KIND_TO_CHECKSUM[kind])
        if expected:
            ok = expected == value
            self.verify_label.configure(text="Matches the expected value" if ok else "Does not match the expected value",
                                        style="Success.TLabel" if ok else "Danger.TLabel")
        else:
            self.verify_label.configure(text=f"{kind.upper()} calculated", style="Muted.TLabel")

    def _save(self):
        t = self.task
        manager = self.app.manager
        try:
            limit = parse_speed(self.limit_var.get())
        except ValueError:
            show_message(self, self.theme, "Speed limit", "Enter a speed such as 500 KB/s or 2 MB/s.", "warning")
            return
        kind = _CHECKSUM_TO_KIND.get(self.sum_type_var.get(), "")
        problem = validate_checksum(kind, self.sum_var.get())
        if problem:
            show_message(self, self.theme, "Checksum", problem, "warning")
            return
        problem = self.when_done.problem()
        if problem:
            show_message(self, self.theme, "When done", problem, "warning")
            return
        setting = manager.settings.connections
        t.connections = task_connections(chosen_connections(self.conn_var, setting), setting)
        t.set_speed_limit(limit)
        t.when_done, t.when_done_target = self.when_done.values()
        if self.queue_choice.shown:
            manager.move_to_queue([t], self.queue_choice.value())
        manager.set_sequential([t], self.sequential_var.get())
        t.tags, t.note = self.tags.value(), self.note_text.get().strip()
        t.checksum_type = kind
        t.checksum_value = self.sum_var.get().strip().lower() if kind else ""
        if not t.is_running:
            url = self.url_var.get().strip()
            if url != t.url:
                if not downloadable(url):
                    show_message(self, self.theme, "Check the address", "Enter a link that starts with http://, https:// or ftp://.",
                                 "warning")
                    return
                t.url = url
                t.final_url = ""
                t.log("Address changed")
                if t.status == Status.FAILED:
                    t.error = t.problem = ""
            t.referer = self.referer_var.get().strip()
            new_cookies = self.cookies_var.get().strip()
            if new_cookies != t.cookies:
                t.cookies = new_cookies
                t.browser_cookies = []  # edited by hand: these now apply to the download's own site only
            user, password = self.user_var.get().strip(), self.pass_var.get()
            if (user, password) != (t.auth_user, unprotect_secret(t.auth_secret) if t.auth_secret else ""):
                t.login_saved = False  # it's this download's own now
            t.auth_user, t.auth_secret = user, protect_secret(password) if password else ""
            t.unchecked = self.unchecked_var.get()
            if t.auth_key != self.key_var.get().strip():
                t.auth_key, t.login_saved = self.key_var.get().strip(), False
            t.headers = parse_header_lines(self.headers_text.get())
            mirrors = [line.strip() for line in self.mirrors_text.get().splitlines() if line.strip()]
            bad = [m for m in mirrors if not downloadable(m)]
            if bad:
                show_message(self, self.theme, "Mirrors", f"“{bad[0][:80]}” isn't an http, https or ftp address.",
                             "warning")
                return
            t.mirrors = [m for m in dict.fromkeys(mirrors) if m != t.url]
            new_name = sanitize_filename(self.name_var.get().strip()) if self.name_var.get().strip() else t.filename
            if new_name != t.filename and not self._rename(new_name):
                return
        manager.mark_dirty()
        self.destroy()

    def _rename(self, new_name: str) -> bool:
        t = self.task
        new_path = os.path.join(t.folder, new_name)
        if os.path.exists(new_path) or os.path.exists(new_path + ".dspart"):
            show_message(self, self.theme, "Rename", f"“{new_name}” already exists in that folder.", "warning")
            return False
        try:
            if os.path.exists(t.path) and (t.status == Status.COMPLETED or t.file_complete):
                os.rename(t.path, new_path)
            elif os.path.exists(t.part_path):
                os.rename(t.part_path, new_path + ".dspart")
        except OSError as e:
            show_message(self, self.theme, "Rename", f"Could not rename the file: {e.strerror or e}", "error")
            return False
        t.log(f"Renamed to {new_name}")
        t.filename = new_name
        t.name_locked = True
        t.category = category_for(new_name)
        return True


# =========================================================================== File hashes


def _path_key(path: str) -> str:
    return os.path.normcase(os.path.abspath(path)) if path else ""


class HashDialog(Dialog):
    """A file's MD5 and SHA-256, worked out in one read, and a box for the hash its download page lists."""

    SHOWN = ("md5", "sha256")
    _windows: dict[str, "HashDialog"] = {}

    @classmethod
    def open(cls, app: "App", path: str, task=None) -> "HashDialog":
        """Bring back the window already checking this file, or open one."""
        win = cls._windows.get(_path_key(path))
        if win is not None and win.winfo_exists():
            win.deiconify()
            win.lift()
            win.focus_force()
            return win
        return cls(app, path, task)

    def __init__(self, app: "App", path: str, task=None):
        super().__init__(app.root, app.theme, "Check hashes", modal=False)
        self.app = app
        theme, px = app.theme, app.theme.px
        self.path = ""
        self.task = None
        self.size = 0
        self.kinds = list(self.SHOWN)
        self.results: dict[str, str] = {}
        self.rows: dict[str, dict] = {}
        self._job: tuple[threading.Event, queue.Queue] | None = None
        self._job_started = 0.0
        self._read_any = False
        self.expect_var = tk.StringVar()
        b = self.body
        b.columnconfigure(0, weight=1)

        self.title_label = ttk.Label(b, text="", style="Title.TLabel", wraplength=px(600))
        self.title_label.grid(row=0, column=0, columnspan=2, sticky="w")
        self.where_label = ttk.Label(b, text="", style="Muted.TLabel", wraplength=px(600), justify="left")
        self.where_label.grid(row=1, column=0, columnspan=2, sticky="w", pady=(px(2), px(12)))
        self.progress = ttk.Progressbar(b, maximum=1000)
        self.progress.grid(row=2, column=0, columnspan=2, sticky="we", pady=(0, px(4)))
        self.progress_label = ttk.Label(b, text="", style="Small.TLabel")
        self.progress_label.grid(row=3, column=0, columnspan=2, sticky="w", pady=(0, px(8)))
        self.hash_rows = ttk.Frame(b)
        self.hash_rows.grid(row=4, column=0, columnspan=2, sticky="we")
        self.hash_rows.columnconfigure(1, weight=1)

        ttk.Label(b, text="Compare with the hash from the download page", style="Bold.TLabel").grid(
            row=5, column=0, columnspan=2, sticky="w", pady=(px(18), px(6)))
        self.expect_entry = ttk.Entry(b, textvariable=self.expect_var, font=theme.fonts["mono"])
        self.expect_entry.grid(row=6, column=0, sticky="we")
        make_button(b, text="Paste", command=self._paste).grid(row=6, column=1, sticky="e", padx=(px(8), 0))
        result = ttk.Frame(b)
        result.grid(row=7, column=0, columnspan=2, sticky="we", pady=(px(8), 0))
        self.result_icon = tk.Label(result, text="", font=theme.fonts["icon_small"], bg=theme.c["bg"], width=2,
                                    anchor="w")
        self.result_icon.pack(side="left", anchor="n")
        self.result_text = ttk.Label(result, text="", wraplength=px(560), justify="left")
        self.result_text.pack(side="left", fill="x")
        self.hint = ttk.Label(b, text="", style="Small.TLabel", wraplength=px(600), justify="left")
        self.hint.grid(row=8, column=0, columnspan=2, sticky="w", pady=(px(6), 0))

        buttons = ttk.Frame(b)
        buttons.grid(row=9, column=0, columnspan=2, sticky="we", pady=(px(18), 0))
        make_button(buttons, text="Check another file…", command=self._choose_file).pack(side="left")
        make_button(buttons, text="Close", style="Accent.TButton", command=self.cancel).pack(side="right")
        self.bind("<Destroy>", lambda e: e.widget is self and self._closed(), add="+")

        self.load(path, task)
        self._prefill()
        self.expect_var.trace_add("write", lambda *_: self._compare())
        self._compare()
        self.show(focus=self.expect_entry)
        self.expect_entry.icursor("end")

    # ------------------------------------------------------------------ the file

    def load(self, path: str, task=None) -> None:
        self._stop_job()
        HashDialog._windows.pop(_path_key(self.path), None)
        self.path = os.path.normpath(path)
        HashDialog._windows[_path_key(self.path)] = self
        self.task = task if task is not None else self._task_for(self.path)
        self.results = {}
        self.kinds = list(self.SHOWN) + [k for k in self.kinds if k not in self.SHOWN]
        self.title_label.configure(text=os.path.basename(self.path))
        try:
            self.size = os.path.getsize(self.path)
            where = f"{os.path.dirname(self.path)}  ·  {human_size(self.size)}"
        except OSError:
            self.size = 0
            where = os.path.dirname(self.path)
        self.where_label.configure(text=where)
        self._build_rows()
        self._start()

    def _task_for(self, path: str):
        """The finished download this file came from, so a match can be noted on it."""
        key = _path_key(path)
        with self.app.manager.lock:
            tasks = list(self.app.manager.tasks)
        return next((t for t in tasks if t.status == Status.COMPLETED and _path_key(t.path) == key), None)

    def _prefill(self) -> None:
        """Start from the hash given when the download was added, or one that's on the clipboard."""
        text, note = "", ""
        if self.task is not None and self.task.checksum_value:
            text, note = self.task.checksum_value, "This is the hash you gave when you added the download. "
        else:
            clip = self.app.read_clipboard() or ""
            if len(clip) <= 1000 and parse_hash(clip):
                text, note = clip.strip(), "Filled in from your clipboard. "
        self.expect_var.set(text)
        self.hint.configure(text=note + "Paste the MD5 or SHA-256 the download page lists: Downstream tells which "
                                        "it is by its length. SHA-1 and SHA-512 work too.")

    def _choose_file(self) -> None:
        path = filedialog.askopenfilename(parent=self, title="Choose a file to check",
                                          initialdir=os.path.dirname(self.path) or None)
        if not path:
            return
        other = HashDialog._windows.get(_path_key(path))
        if other is not None and other is not self and other.winfo_exists():
            HashDialog.open(self.app, path)
            return
        self.load(path)
        self._compare()

    # ------------------------------------------------------------------ hash rows

    def _build_rows(self) -> None:
        px, c = self.theme.px, self.theme.c
        for child in self.hash_rows.winfo_children():
            child.destroy()
        self.rows = {}
        for r, kind in enumerate(self.kinds):
            var = tk.StringVar(value=self.results.get(kind, "Calculating…"))
            ttk.Label(self.hash_rows, text=HASH_NAMES[kind], style="Bold.TLabel").grid(
                row=r, column=0, sticky="w", padx=(0, px(12)), pady=px(3))
            entry = ttk.Entry(self.hash_rows, textvariable=var, font=self.theme.fonts["mono"], state="readonly",
                              width=66)
            entry.grid(row=r, column=1, sticky="we", pady=px(3))
            copy = make_button(self.hash_rows, text="Copy", style="Small.TButton",
                              command=lambda k=kind: self._copy(k))
            copy.grid(row=r, column=2, padx=(px(8), 0), pady=px(3))
            copy.why = f"Still working out the {HASH_NAMES[kind]}: it can be copied when it's done."
            if kind not in self.results:
                copy.state(["disabled"])
            mark = tk.Label(self.hash_rows, text="", font=self.theme.fonts["icon_small"], bg=c["bg"], width=2)
            mark.grid(row=r, column=3, padx=(px(6), 0))
            self.rows[kind] = {"var": var, "copy": copy, "mark": mark}

    def _copy(self, kind: str) -> None:
        value = self.results.get(kind)
        if not value:
            return
        self.clipboard_clear()
        self.clipboard_append(value)
        button = self.rows[kind]["copy"]
        button.configure(text="Copied")
        self.after(1500, lambda: button.winfo_exists() and button.configure(text="Copy"))

    def _paste(self) -> None:
        self.expect_var.set((self.app.read_clipboard() or "").strip())
        self.expect_entry.focus_set()
        self.expect_entry.icursor("end")

    # ------------------------------------------------------------------ working them out

    def _start(self) -> None:
        missing = [k for k in self.kinds if k not in self.results]
        if self._job is not None or not missing:
            return
        stop, results = threading.Event(), queue.Queue()
        path = self.path

        def work():
            try:
                values = compute_hashes(path, missing, progress=lambda done, total: results.put(("progress", done)),
                                        stop=stop)
                results.put(("done", values))
            except Cancelled:
                pass
            except OSError as e:
                results.put(("error", e))

        job = self._job = (stop, results)
        self._job_started = time.monotonic()
        self._read_any = False
        self.progress.configure(value=0)
        self.progress.grid()
        self.progress_label.configure(text="Reading the file…", style="Small.TLabel")
        threading.Thread(target=work, name="hashes", daemon=True).start()
        self.after(100, lambda: self._poll(job))

    def _poll(self, job) -> None:
        if self._job is not job or not self.winfo_exists():
            return  # cancelled, or replaced by a job for another file
        results = job[1]
        done = None
        while True:
            try:
                message = results.get_nowait()
            except queue.Empty:
                break
            if message[0] == "progress":
                done = message[1]
                self._read_any = True
            elif message[0] == "done":
                self._finished(message[1])
                return
            else:
                self._failed(message[1])
                return
        if done is not None:
            fraction = done / self.size if self.size else 1.0
            self.progress.configure(value=int(fraction * 1000))
            elapsed = time.monotonic() - self._job_started
            speed = f"  ·  {human_speed(done / elapsed)}" if elapsed > 0.5 else ""
            self.progress_label.configure(
                text=f"Reading the file: {human_size(done)} of {human_size(self.size)} ({fraction:.0%}){speed}")
        self.after(100, lambda: self._poll(job))

    def _finished(self, values: dict[str, str]) -> None:
        self._job = None
        self.results.update(values)
        for kind, value in values.items():
            if kind in self.rows:
                self.rows[kind]["var"].set(value)
                self.rows[kind]["copy"].state(["!disabled"])
        if any(k not in self.results for k in self.kinds):
            self._start()  # a hash type asked for while this one was running
        else:
            elapsed = time.monotonic() - self._job_started
            self.progress.grid_remove()
            if not self._read_any:
                text = "Worked out earlier; the file hasn't changed since."
            else:
                took = human_duration(elapsed) if elapsed >= 1 else "under a second"
                text = f"Read {human_size(self.size)} in {took}."
            self.progress_label.configure(text=text, style="Small.TLabel")
        self._compare()

    def _failed(self, error: OSError) -> None:
        self._job = None
        self.progress.grid_remove()
        if isinstance(error, FileNotFoundError):
            reason = "the file isn't there any more"
        else:
            reason = error.strerror or str(error)
        self.progress_label.configure(text=f"Can't read the file: {reason}.", style="Danger.TLabel")
        for kind, row in self.rows.items():
            if kind not in self.results:
                row["var"].set("—")

    def _stop_job(self) -> None:
        if self._job is not None:
            self._job[0].set()
            self._job = None

    def _closed(self) -> None:
        self._stop_job()
        if HashDialog._windows.get(_path_key(self.path)) is self:
            del HashDialog._windows[_path_key(self.path)]

    # ------------------------------------------------------------------ comparing

    def _compare(self) -> None:
        c = self.theme.c
        for row in self.rows.values():
            row["mark"].configure(text="")
        text = self.expect_var.get()
        if not text.strip():
            self._result("", "")
            return
        parsed = parse_hash(text)
        if parsed is None:
            typed = re.sub(r"\s", "", text)
            if re.fullmatch(r"[0-9A-Fa-f]{1,127}", typed):  # still typing, or a character short
                self._result(f"{len(typed)} characters so far: an MD5 has 32, a SHA-256 has 64.", "")
            else:
                self._result("That isn't a hash Downstream recognises. An MD5 is 32 letters and digits (0–9 and a–f), "
                             "a SHA-256 is 64.", "warning")
            return
        kind, expected = parsed
        if kind not in self.kinds:
            self.kinds.append(kind)
            self._build_rows()
            self._start()
        actual = self.results.get(kind)
        if actual is None:
            self._result(f"Comparing with the {HASH_NAMES[kind]} as soon as it's worked out…", "")
            return
        ok = actual == expected
        self.rows[kind]["mark"].configure(text=self.theme.glyph("check" if ok else "error"),
                                          fg=c["success"] if ok else c["danger"])
        if ok:
            self._result(f"Matches the {HASH_NAMES[kind]}: the file is complete and unchanged.", "success")
            self._note_match(kind, expected, actual)
        else:
            self._result(f"Doesn't match the {HASH_NAMES[kind]}. The file is damaged, or this hash is for a different "
                         f"file. If the hash is the right one, download the file again.", "danger")

    def _result(self, text: str, kind: str) -> None:
        c = self.theme.c
        glyph = {"success": "check", "danger": "error", "warning": "warning"}.get(kind)
        self.result_icon.configure(text=self.theme.glyph(glyph) if glyph else "", fg=c.get(kind, c["muted"]))
        self.result_text.configure(text=text, style={"success": "Success.TLabel", "danger": "Danger.TLabel",
                                                     "warning": "Warning.TLabel"}.get(kind, "Muted.TLabel"))

    def _note_match(self, kind: str, expected: str, actual: str) -> None:
        """Remember a match on the download, so the list shows "checksum OK"."""
        t = self.task
        if t is None or t.status != Status.COMPLETED or _path_key(t.path) != _path_key(self.path):
            return
        if t.checksum_ok and t.checksum_type == kind and t.checksum_value == expected:
            return
        t.checksum_type, t.checksum_value, t.checksum_actual, t.checksum_ok = kind, expected, actual, True
        t.log(f"{HASH_NAMES[kind]} matches the hash from the download page")
        self.app.manager.mark_dirty()
        self.app.refresh()

    def cancel(self):
        self._closed()
        super().cancel()


# =========================================================================== Countdown


INSTALL_LABELS = {
    "start_menu": "A shortcut in the Start menu",
    "desktop": "A shortcut on the desktop",
    "startup": "Start it when I sign in to Windows",
    "menu": "“Check MD5 / SHA-256” and “Download with Downstream” when I right-click files",
    "links": "Open downstream:// links (it always asks before downloading)",
    "sftp": "Open sftp:// links too",
}


class InstallDialog(Dialog):
    """What the installed copy adds to Windows, and uninstalling it. (Installing is Setup's: see installer.py.)"""

    def __init__(self, app: "App", settings_window: "SettingsDialog | None" = None):
        self.app, self.settings_window = app, settings_window
        title = "Installed copy"
        super().__init__(settings_window or app.root, app.theme, title)
        px, b = app.theme.px, self.body
        ttk.Label(b, text=title, style="Title.TLabel").pack(anchor="w")
        place = ttk.Frame(b)
        place.pack(fill="x", pady=(px(8), px(12)))
        ttk.Label(place, text="Folder").pack(side="left", padx=(0, px(10)))
        self.move_button = make_button(place, text="Move…", command=self._move)
        self.move_button.pack(side="right", padx=(px(8), 0))
        self.place_label = ttk.Label(place, text=str(install.root()), style="Muted.TLabel", wraplength=px(300),
                                     justify="left")
        self.place_label.pack(side="left")
        ttk.Label(b, text="What it adds to Windows", style="Bold.TLabel").pack(anchor="w", pady=(0, px(4)))
        now = install.chosen()
        self.vars = {}
        for name, label in INSTALL_LABELS.items():
            self.vars[name] = tk.BooleanVar(value=now[name])
            ttk.Checkbutton(b, text=label, variable=self.vars[name]).pack(anchor="w", pady=px(2))
        self.status = ttk.Label(b, style="Small.TLabel", wraplength=px(440), justify="left")
        self.status.pack(anchor="w", pady=(px(10), 0))
        row = ttk.Frame(b)
        row.pack(fill="x", pady=(px(14), 0))
        self.remove_button = make_button(row, text="Uninstall…", command=self._uninstall)
        self.remove_button.pack(side="left")
        self._busy = False
        self._results: queue.Queue = queue.Queue()
        buttons = ttk.Frame(row)
        buttons.pack(side="right")
        self.cancel_button = make_button(buttons, text="Cancel", command=self.cancel)
        self.cancel_button.pack(side="left")
        self.go = make_button(buttons, text="Save", style="Accent.TButton", command=self._go)
        self.go.pack(side="left", padx=(px(8), 0))
        order_buttons(app.theme, buttons)
        self.show(focus=self.go)

    def options(self) -> dict[str, bool]:
        return {name: bool(v.get()) for name, v in self.vars.items()}

    def cancel(self):
        if not self._busy:  # (it's done in a moment, one way or the other)
            super().cancel()

    def _move(self):
        folder = filedialog.askdirectory(parent=self, title="Where to move Downstream", mustexist=False,
                                         initialdir=str(install.root().parent))
        if folder:
            self.move_to(Path(install.suggest(os.path.normpath(folder))))

    def move_to(self, to: Path):
        """Move the program to that folder: Downstream closes, and opens again from there."""
        problem = install.why_not(str(to))
        if problem:
            self.status.configure(text=problem, style="Danger.TLabel")
            return
        losing = self.app.losing()
        if losing:
            if self.app.ask_about_losing("Move and lose progress?", self.app.losing_text(losing),
                                         ("Not now", "Move anyway"), parent=self) != 1:
                return
        elif not ask_yes_no(self, self.theme, "Move Downstream?",
                            f"The program moves to {to}. Downstream closes and opens again from there. Your settings, "
                            "list and downloads stay where they are.", yes="Move", no="Cancel"):
            return
        self._busy = True
        for button in (self.go, self.cancel_button, self.move_button, self.remove_button):
            button.state(["disabled"])
        self.status.configure(text="Moving…", style="Small.TLabel")
        old = install.root()

        def work():
            try:
                self._results.put(("ok", install.move(to)))
            except install.InstallError as e:
                self._results.put(("error", str(e)))
            except Exception as e:  # noqa: BLE001 - say what happened, whatever it was
                self._results.put(("error", f"{e.__class__.__name__}: {e}"))

        threading.Thread(target=work, daemon=True, name="ds-install-move").start()
        self._poll(old)

    def _poll(self, old: Path):
        if not self.winfo_exists():
            return
        try:
            kind, value = self._results.get_nowait()
        except queue.Empty:
            self.after(100, self._poll, old)
            return
        self._busy = False
        if kind == "ok":
            try:
                install.start(value, "--after-update", str(os.getpid()), "--moved-from", str(old))
                self.app.quit()
                return
            except install.InstallError as e:
                value = f"It has moved, but: {e}"
        for button in (self.go, self.cancel_button, self.move_button, self.remove_button):
            button.state(["!disabled"])
        self.status.configure(text=value, style="Danger.TLabel")

    def _go(self):
        try:
            install.apply(self.options())
        except install.InstallError as e:
            self.status.configure(text=str(e), style="Danger.TLabel")
            return
        s = self.app.settings
        if s.launch_at_startup != self.vars["startup"].get():
            s.launch_at_startup = bool(self.vars["startup"].get())
            self.app._save_settings()
        self.destroy()

    def _uninstall(self):
        try:
            install.start(install.program(), "--uninstall")
        except install.InstallError as e:
            self.status.configure(text=str(e), style="Danger.TLabel")
            return
        self.destroy()


class HostKeyDialog(Dialog):
    """An SFTP server whose identity isn't known, or has changed: its fingerprint, to agree to or not."""

    def __init__(self, app: "App", task):
        self.app, self.task = app, task
        try:
            self.site = sftp.Place(task.url, task.credentials()).site
        except DownloadError:
            self.site = ""
        shown, known = sftp.shown_key(self.site), sftp.known_key(self.site)
        self.changed = bool(known)
        title = "The server's identity has changed" if self.changed else "Is this the right server?"
        super().__init__(app.root, app.theme, title)
        px, b, c = app.theme.px, self.body, app.theme.c
        ttk.Label(b, text=title, style="Title.TLabel").pack(anchor="w")
        text = (f"{self.site} showed another identity than before. That can be a new server in its place, or someone "
                "posing as it to get your password. Ask whoever runs it before agreeing." if self.changed else
                f"{self.site} hasn't been used here before. Compare its fingerprint with the one its owner gives, so you "
                "know it's really that server. Nothing has been sent to sign in yet.")
        ttk.Label(b, text=text, style="Muted.TLabel", wraplength=px(460), justify="left").pack(anchor="w", pady=(px(4), px(12)))
        for label, keys in (("It was", known), ("It's now", shown)) if self.changed else (("Fingerprint", shown),):
            for kind, print_ in keys:
                ttk.Label(b, text=f"{label}  ({kind.removeprefix('ssh-').upper()})", style="Bold.TLabel").pack(anchor="w")
                entry = tk.Entry(b, font=app.theme.fonts["mono"], relief="flat", bd=0, readonlybackground=c["bg"],
                                 fg=c["text"], highlightthickness=0)
                entry.insert(0, print_)
                entry.configure(state="readonly", width=max(20, len(print_) + 1))
                entry.pack(anchor="w", pady=(px(1), px(8)))
        if not shown:
            ttk.Label(b, text="It isn't there any more: start the download again to see it.", style="Danger.TLabel").pack(anchor="w")
        buttons = ttk.Frame(b)
        buttons.pack(anchor="e", pady=(px(14), 0))
        stay = make_button(buttons, text="Don't connect", style="Accent.TButton", command=self.cancel)
        stay.pack(side="left")
        self.agree = make_button(buttons, text="Trust the new identity" if self.changed else "Trust it and download",
                                 command=self._trust)
        if shown:
            self.agree.pack(side="left", padx=(px(8), 0))
        order_buttons(app.theme, buttons)
        self.show(focus=stay)

    def _trust(self):
        try:
            sftp.trust(self.site)
        except OSError as e:
            show_message(self, self.theme, "Server's identity", f"It couldn't be saved: {e.strerror or e}", "error")
            return
        self.destroy()
        self.app.manager.resume(self.task)
        self.app.refresh()


class CountdownDialog(Dialog):
    def __init__(self, app: "App", action: str, seconds: int, on_confirm):
        super().__init__(app.root, app.theme, "All downloads finished", modal=False)
        self.app, self.action, self.remaining, self.on_confirm = app, action, seconds, on_confirm
        px = app.theme.px
        verb = {"exit": "Quitting Downstream", "sleep": "Putting the computer to sleep",
                "shutdown": "Shutting down the computer"}[action]
        self._verb = verb
        ttk.Label(self.body, text="All downloads finished", style="Title.TLabel").pack(anchor="w")
        self.label = ttk.Label(self.body, text="", style="Muted.TLabel")
        self.label.pack(anchor="w", pady=(px(6), px(10)))
        self.bar = ttk.Progressbar(self.body, maximum=seconds, value=seconds, length=px(380))
        self.bar.pack(fill="x")
        buttons = ttk.Frame(self.body)
        buttons.pack(anchor="e", pady=(px(16), 0))
        cancel = make_button(buttons, text="Cancel", style="Accent.TButton", command=self.cancel)
        cancel.pack(side="left")
        make_button(buttons, text="Do it now", command=self._fire).pack(side="left", padx=(px(8), 0))
        order_buttons(self.theme, buttons)
        self._tick()
        self.show(focus=cancel)

    def _tick(self):
        if not self.winfo_exists():
            return
        if self.remaining <= 0:
            self._fire()
            return
        self.label.configure(text=f"{self._verb} in {self.remaining} seconds.")
        self.bar.configure(value=self.remaining)
        self.remaining -= 1
        self.after(1000, self._tick)

    def _fire(self):
        if self.winfo_exists():
            self.destroy()
        self.on_confirm()


# =========================================================================== About


def show_about(app: "App"):
    """Help > About: the About page of Settings."""
    app.settings_dialog("about")
