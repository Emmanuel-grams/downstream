"""Tools > Feeds: what's downloaded, or told of, as it comes out (see incoming.py)."""

from __future__ import annotations

import datetime
import os
import threading
import tkinter as tk
from tkinter import filedialog, ttk
from typing import TYPE_CHECKING

from .. import dates, i18n, incoming
from ..config import Settings
from .widgets import Dialog, ask_yes_no, make_button, order_buttons, same_width, show_message

if TYPE_CHECKING:
    from .main_window import App


class FeedDialog(Dialog):
    """One feed. show() gives it, or None."""

    def __init__(self, app: "App", feed: dict | None = None, master=None, url: str = ""):
        super().__init__(master or app.root, app.theme, "Change a feed" if feed else "Add a feed")
        self.app, px, b, s = app, app.theme.px, self.body, app.settings
        self.feed = feed or {"url": url, "name": "", "every": 60, "match": "", "folder": "", "queue": "", "add": True,
                             "titles": False, "on": True}
        f = self.feed
        ttk.Label(b, text=self.title(), style="Title.TLabel").grid(row=0, column=0, columnspan=3, sticky="w", pady=(0, px(2)))
        ttk.Label(b, style="Muted.TLabel", justify="left", wraplength=px(440),
                  text="A podcast's or a site's RSS or Atom feed. What's in it already isn't downloaded, only what comes out "
                       "from now on.").grid(row=1, column=0, columnspan=3, sticky="w", pady=(0, px(12)))
        self.vars = {k: tk.StringVar(value=f[k]) for k in ("url", "name", "match", "folder")}
        self.every = tk.StringVar(value=incoming.EVERY[f["every"]])
        self._queues = {name: qid for qid, name in app._queue_list()}
        self.queue = tk.StringVar(value=next((n for n, q in self._queues.items() if q == f["queue"]), next(iter(self._queues))))
        self.add, self.titles = tk.BooleanVar(value=f["add"]), tk.BooleanVar(value=f["titles"])

        def row(n: int, label: str, widget, **kw):
            ttk.Label(b, text=label).grid(row=n, column=0, sticky="w", padx=(0, px(12)), pady=px(4))
            widget.grid(row=n, column=1, pady=px(4), **{"columnspan": 2, "sticky": "we", **kw})
            return widget

        self._first = row(2, "Address", ttk.Entry(b, textvariable=self.vars["url"], width=52))
        row(3, "Name", ttk.Entry(b, textvariable=self.vars["name"]))
        row(4, "Look", ttk.Combobox(b, textvariable=self.every, values=list(incoming.EVERY.values()), state="readonly", width=22),
            sticky="w")
        row(5, "Only titles with", ttk.Entry(b, textvariable=self.vars["match"]))
        ttk.Label(b, style="Small.TLabel", text="Words separated by spaces; -word for one it mustn't have; commas between choices.").grid(
            row=6, column=1, columnspan=2, sticky="w", pady=(0, px(6)))
        row(7, "Folder", ttk.Entry(b, textvariable=self.vars["folder"]), columnspan=1)
        make_button(b, text="Browse…", command=self._browse).grid(row=7, column=2, padx=(px(8), 0))
        row(8, "Queue", ttk.Combobox(b, textvariable=self.queue, values=list(self._queues), state="readonly", width=22), sticky="w")
        ttk.Checkbutton(b, text="Add what's new to the queue (or else only tell me of it)", variable=self.add).grid(
            row=9, column=1, columnspan=2, sticky="w", pady=(px(6), px(2)))
        ttk.Checkbutton(b, text="Name the files after their titles", variable=self.titles).grid(
            row=10, column=1, columnspan=2, sticky="w", pady=px(2))
        b.columnconfigure(1, weight=1)
        buttons = ttk.Frame(b)
        buttons.grid(row=11, column=0, columnspan=3, sticky="e", pady=(px(16), 0))
        make_button(buttons, text="Cancel", command=self.cancel).pack(side="left")
        make_button(buttons, text="Save", style="Accent.TButton", command=self._ok).pack(side="left", padx=(px(8), 0))
        order_buttons(app.theme, buttons)
        self.bind("<Return>", lambda e: self._ok())
        self._usual = s.download_dir

    def show(self, focus=None, wait=None):
        return super().show(focus=focus or self._first, wait=wait)

    def _browse(self):
        chosen = filedialog.askdirectory(parent=self, initialdir=self.vars["folder"].get() or self._usual)
        if chosen:
            self.vars["folder"].set(os.path.normpath(chosen))

    def _ok(self):
        every = next(k for k, label in incoming.EVERY.items() if label == self.every.get())
        found = incoming.clean({**self.feed, **{k: v.get() for k, v in self.vars.items()}, "every": every,
                                "queue": self._queues.get(self.queue.get(), ""), "add": self.add.get(), "titles": self.titles.get()})
        if found is None:
            show_message(self, self.theme, self.title(), "Enter the feed's address, starting with http:// or https://.", "warning")
            return
        self.result = found
        self.destroy()


class FeedsDialog(Dialog):
    def __init__(self, app: "App", master=None):
        super().__init__(master or app.root, app.theme, "Feeds", modal=master is not None)
        self.app, self.feeds = app, app.incoming.feeds
        px, b = app.theme.px, self.body
        b.columnconfigure(0, weight=1)
        b.rowconfigure(2, weight=1)
        b.rowconfigure(5, weight=2)
        ttk.Label(b, text="Feeds", style="Title.TLabel").grid(row=0, column=0, columnspan=3, sticky="w")
        ttk.Label(b, style="Muted.TLabel", justify="left", wraplength=px(600),
                  text="Podcasts and other RSS and Atom feeds. What's new in them goes to a queue, where it waits or starts as "
                       "everything there does.").grid(row=1, column=0, columnspan=3, sticky="w", pady=(px(2), px(12)))

        def table(row: int, columns, height: int, mode: str) -> ttk.Treeview:
            t = ttk.Treeview(b, columns=[c[0] for c in columns], show="headings", height=height, selectmode=mode)
            for key, title, width in columns:
                t.heading(key, text=title, anchor="w")
                t.column(key, width=px(width), stretch=key in ("name", "title"))
            t.grid(row=row, column=0, sticky="nsew")
            bar = ttk.Scrollbar(b, orient="vertical", command=t.yview)
            bar.grid(row=row, column=1, sticky="ns")
            t.configure(yscrollcommand=bar.set)
            return t

        self.list = table(2, (("name", "Feed", 250), ("every", "Looks", 150), ("state", "Last look", 190)), 4, "browse")
        self.list.said = True
        self.list.bind("<<TreeviewSelect>>", lambda e: self._chosen_changed())
        self.list.bind("<Double-1>", lambda e: self._edit())
        side = ttk.Frame(b)
        side.grid(row=2, column=2, sticky="n", padx=(px(10), 0))
        make_button(side, text="Add…", command=self._add).pack(fill="x")
        self.needs_one = []
        for text, command in (("Edit…", self._edit), ("Look now", self._look), ("Stop", self._toggle), ("Remove", self._remove)):
            button = make_button(side, text=text, command=command)
            button.pack(fill="x", pady=(px(6), 0))
            self.needs_one.append(button)
        self.toggle_button = self.needs_one[2]
        same_width(list(reversed(side.pack_slaves())))
        self.what = ttk.Label(b, text="", style="Bold.TLabel")
        self.what.grid(row=3, column=0, columnspan=3, sticky="w", pady=(px(14), px(4)))
        self.items = table(5, (("title", "Title", 340), ("when", "Date", 120), ("state", "", 130)), 7, "extended")
        self.items.bind("<<TreeviewSelect>>", lambda e: self._sync())
        self.items.bind("<Double-1>", lambda e: self._download())
        self.download_button = make_button(b, text="Download", command=self._download)
        self.download_button.grid(row=5, column=2, sticky="new", padx=(px(10), 0))
        buttons = ttk.Frame(b)
        buttons.grid(row=6, column=0, columnspan=3, sticky="e", pady=(px(16), 0))
        make_button(buttons, text="Close", style="Accent.TButton", command=self.cancel).pack(side="left")
        self._version = -1
        self._had = len(app.manager.tasks)
        self._fill()
        self._watch()
        self.show()

    # ---- what's shown

    def _chosen(self) -> dict | None:
        chosen = self.list.selection()
        return next((f for f in self.app.settings.feeds if chosen and f["id"] == chosen[0]), None)

    def _state(self, f: dict) -> str:
        kept = self.feeds.state.get(f["id"], {})
        if f["id"] in self.feeds.busy:
            return "Looking…"
        if kept.get("error"):
            return kept["error"]
        return self.app._when(kept["checked"]) if kept.get("checked") else "Not yet"

    def _fill(self, select: str = ""):
        feeds = self.app.settings.feeds
        chosen = select or next(iter(self.list.selection()), "")
        self.list.delete(*self.list.get_children())
        for f in feeds:
            self.list.insert("", "end", iid=f["id"], values=(self.feeds.title(f), incoming.EVERY[f["every"]] if f["on"] else "Stopped",
                                                             self._state(f)))
        if feeds:
            self.list.selection_set(chosen if chosen and self.list.exists(chosen) else feeds[0]["id"])
        else:
            self._chosen_changed()

    def _chosen_changed(self):
        f = self._chosen()
        self.items.delete(*self.items.get_children())
        self._shown = {}
        for n, item in enumerate(self.feeds.items.get(f["id"], [])) if f else ():
            self._shown[str(n)] = item
            day = datetime.datetime.fromtimestamp(item.when) if item.when else None
            self.items.insert("", "end", iid=str(n), values=(item.title, dates.short(day, True) if day else "", ""))
        self._mark()
        self.toggle_button.configure(text="Stop" if f is None or f["on"] else "Start")
        self._sync()

    def _mark(self):
        f = self._chosen()
        have = {t.url for t in self.app.manager.tasks}
        for iid, item in self._shown.items():
            new = item.id in self.feeds.fresh.get(f["id"], ()) if f else False
            self.items.set(iid, "state", i18n.auto("In the list" if item.url in have else "New" if new else ""))

    def _sync(self):
        f = self._chosen()
        for button in self.needs_one:
            button.state(["!disabled"] if f else ["disabled"])
        self.download_button.state(["!disabled"] if self.items.selection() else ["disabled"])
        n = len(self._shown)
        self.what.configure(text="" if not f else i18n.tr("In {feed}", feed=self.feeds.title(f)) if n else
                            ("There's nothing to download in it" if self.feeds.state.get(f["id"], {}).get("looked") and
                             f["id"] in self.feeds.items else "Look now shows what's in it"))

    def _watch(self):
        if not self.winfo_exists():
            return
        if self._version != self.feeds.version:
            self._version = self.feeds.version
            self._fill()
        if self._had != len(self.app.manager.tasks):
            self._had = len(self.app.manager.tasks)
            self._mark()
        self.after(400, self._watch)

    # ---- what can be done

    def _save(self, feeds: list[dict], select: str = ""):
        self.app.settings.feeds = feeds
        self.app._save_settings()
        self._fill(select)

    def _look(self, f: dict | None = None):
        f = f or self._chosen()
        if f:
            threading.Thread(target=self.feeds.check, args=(f,), daemon=True, name="ds-feed").start()

    def _add(self, url: str = ""):
        if len(self.app.settings.feeds) >= incoming.MOST_FEEDS:
            show_message(self, self.theme, "Feeds", f"There can be {incoming.MOST_FEEDS} feeds at most.", "warning")
            return
        f = FeedDialog(self.app, master=self, url=url).show()
        if f:
            self._save(self.app.settings.feeds + [f], f["id"])
            self._look(f)

    def _edit(self):
        f = self._chosen()
        changed = FeedDialog(self.app, f, self).show() if f else None
        if changed:
            if changed["url"] != f["url"]:  # (what another address has isn't new either)
                self.feeds.state.pop(f["id"], None)
                self.feeds.items.pop(f["id"], None)
            self._save([changed if x["id"] == f["id"] else x for x in self.app.settings.feeds], f["id"])

    def _toggle(self):
        f = self._chosen()
        if f:
            self._save([{**x, "on": not x["on"]} if x["id"] == f["id"] else x for x in self.app.settings.feeds], f["id"])

    def _remove(self):
        f = self._chosen()
        if f and ask_yes_no(self, self.theme, "Remove the feed?", f"“{self.feeds.title(f)}” isn't looked at any more. What was "
                            "downloaded from it stays.", yes="Remove", no="Cancel"):
            self._save([x for x in self.app.settings.feeds if x["id"] != f["id"]])
            self.feeds.save()

    def _download(self):
        f = self._chosen()
        chosen = [self._shown[i] for i in self.items.selection()]
        if f and chosen:
            tasks = self.feeds.take(f, chosen, tell=False)
            self.app.refresh()
            self._mark()
            self.app.confirm(f"{len(tasks)} added to the queue" if tasks else "It's in the list already")


def said(app: "App", what: tuple) -> None:
    """A notification of what a feed has."""
    title, items, feed, added = what
    n = len(items)
    names = app.settings.notify_names
    text = (f"{items[0].title}" + (f"\nand {n - 1} more" if n > 1 else "")) if names else f"{n} new"
    if added:
        app.toasts.show(f"New in {title}" if names else "New in a feed", text, "info")
    else:
        app.toasts.show(f"New in {title}" if names else "New in a feed", text, "info", duration=15000, actions=[
            ("Download", lambda: (app.incoming.feeds.take(feed, items, tell=False), app.refresh()))])


def last_look(settings: Settings) -> str:
    """For the Settings page."""
    n = len(settings.feeds)
    if not n:
        return "None yet: podcasts and other RSS and Atom feeds."
    return f"{n} feed{'s' if n != 1 else ''}" + (f", {sum(not f['on'] for f in settings.feeds)} stopped"
                                               if any(not f["on"] for f in settings.feeds) else "")
