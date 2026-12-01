"""Tags and notes, changing several downloads at once, and the history."""

from __future__ import annotations

import os
import re
import time
import tkinter as tk
from tkinter import filedialog, ttk
from typing import TYPE_CHECKING

from .. import history, i18n, winapi
from ..config import site_of
from ..engine import Status
from ..util import human_size
from .widgets import Dialog, ask_yes_no, make_button, order_buttons, same_width, show_message

if TYPE_CHECKING:
    from ..engine.task import DownloadTask
    from .main_window import App

MOST_TAGS = 12  # for one download, and in the sidebar
LONGEST_TAG = 30
AS_IS = "As they are"


# ---------------------------------------------------------------------------------------- tags

def tags_in(text: str, known: list[str] = ()) -> list[str]:
    """The tags typed, separated by commas, written as they are elsewhere."""
    spelled = {t.casefold(): t for t in known}
    out: list[str] = []
    for piece in text.split(","):
        tag = re.sub(r"\s+", " ", piece).strip().strip("#").strip()[:LONGEST_TAG]
        tag = spelled.get(tag.casefold(), tag)
        if tag and tag.casefold() not in {t.casefold() for t in out}:
            out.append(tag)
    return out[:MOST_TAGS]


def all_tags(tasks: list["DownloadTask"]) -> list[str]:
    """Every tag there is, the most used first."""
    count: dict[str, int] = {}
    for t in tasks:
        for tag in t.tags:
            count[tag] = count.get(tag, 0) + 1
    return sorted(count, key=lambda tag: (-count[tag], tag.casefold()))


class TagField(ttk.Frame):
    """Where tags are typed, with the ones there are already to click on."""

    def __init__(self, master, app: "App", tags: list[str], width: int = 40):
        super().__init__(master)
        px = app.theme.px
        self.known = all_tags(list(app.manager.tasks))
        self.var = tk.StringVar(value=", ".join(tags))
        self.entry = ttk.Entry(self, textvariable=self.var, width=width)
        self.entry.pack(fill="x")
        if self.known:
            row = ttk.Frame(self)
            row.pack(fill="x", pady=(px(4), 0))
            for tag in self.known[:6]:
                button = make_button(row, text=tag, style="Link.TButton", command=lambda t=tag: self.toggle(t))
                button.configure(width=0)
                button.pack(side="left", padx=(0, px(6)))

    def value(self) -> list[str]:
        return tags_in(self.var.get(), self.known)

    def toggle(self, tag: str):
        now = self.value()
        self.var.set(", ".join([t for t in now if t != tag] if tag in now else now + [tag]))


class TagDialog(Dialog):
    """Tags for some downloads. show() gives the ones to add, or None."""

    def __init__(self, app: "App", tasks: list["DownloadTask"]):
        super().__init__(app.root, app.theme, "Tags")
        px, b = app.theme.px, self.body
        n = len(tasks)
        ttk.Label(b, text="Tags", style="Title.TLabel").pack(anchor="w")
        ttk.Label(b, style="Muted.TLabel", justify="left", wraplength=px(400),
                  text=("For this download" if n == 1 else f"For {n} downloads: they keep the ones they have") +
                       ". Separate them with commas.").pack(anchor="w", pady=(px(2), px(12)))
        self.field = TagField(b, app, tasks[0].tags if n == 1 else [], 46)
        self.field.pack(fill="x")
        buttons = ttk.Frame(b)
        buttons.pack(anchor="e", pady=(px(16), 0))
        make_button(buttons, text="Cancel", command=self.cancel).pack(side="left")
        make_button(buttons, text="OK", style="Accent.TButton", command=self._ok).pack(side="left", padx=(px(8), 0))
        order_buttons(app.theme, buttons)
        self.bind("<Return>", lambda e: self._ok())

    def show(self, focus=None, wait=None):
        return super().show(focus=focus or self.field.entry, wait=wait)

    def _ok(self):
        self.result = self.field.value()
        self.destroy()


# ---------------------------------------------------------------------------------------- several at once

class SeveralDialog(Dialog):
    """Change several downloads at once: what isn't chosen stays as it is in each."""

    def __init__(self, app: "App", tasks: list["DownloadTask"]):
        from .dialogs import AUTOMATIC, SPEED_PRESETS, WHEN_DONE
        from .main_window import PRIORITIES

        super().__init__(app.root, app.theme, f"Change {len(tasks)} downloads")
        self.app, self.tasks = app, tasks
        px, b, m = app.theme.px, self.body, app.manager
        ttk.Label(b, text=f"Change {len(tasks)} downloads", style="Title.TLabel").grid(row=0, column=0, columnspan=3, sticky="w")
        ttk.Label(b, text="What you don't choose stays as it is in each of them.", style="Muted.TLabel").grid(
            row=1, column=0, columnspan=3, sticky="w", pady=(px(2), px(12)))
        self.vars: dict[str, tk.StringVar] = {}
        self._line = 2

        def same(values, shown=str):
            """What they all have, or that they differ."""
            values = list(values)
            return shown(values[0]) if len(set(values)) == 1 else AS_IS

        def row(key: str, label: str, values: list[str], now: str, readonly: bool = True, width: int = 24):
            ttk.Label(b, text=label).grid(row=self._line, column=0, sticky="w", padx=(0, px(12)), pady=px(4))
            self.vars[key] = v = tk.StringVar(value=AS_IS)
            line = ttk.Frame(b)
            line.grid(row=self._line, column=1, columnspan=2, sticky="we", pady=px(4))
            ttk.Combobox(line, textvariable=v, values=[AS_IS] + values, width=width,
                         state="readonly" if readonly else "normal").pack(side="left")
            if now != AS_IS:
                ttk.Label(line, text=i18n.tr("Now {what}", what=i18n.auto(now)), style="Small.TLabel").pack(side="left", padx=(px(12), 0))
            self._line += 1

        from .dialogs import connections_label, speed_label

        self._queues = {name: qid for qid, name in app._queue_list()}
        if len(self._queues) > 1:
            row("queue", "Queue", list(self._queues), same(m.queue_name(m.queue_of(t)) for t in tasks))
        self._priorities = {label: value for value, label in PRIORITIES.items()}
        row("priority", "Priority", list(self._priorities), same(PRIORITIES[t.priority] for t in tasks))
        setting = m.settings.connections
        row("connections", "Connections", [AUTOMATIC, "1", "2", "4", "8", "16", "32"],
            same((t.connections or setting for t in tasks), connections_label), readonly=False)
        row("limit", "Speed limit", SPEED_PRESETS, same((t.speed_limit for t in tasks), speed_label), readonly=False)
        row("order", "Download in order", ["Yes", "No"], same("Yes" if t.sequential else "No" for t in tasks))
        self._when = {label: key for key, label in WHEN_DONE.items() if key not in ("move", "run")}
        row("when", "When done", list(self._when), same(WHEN_DONE.get(t.when_done, "") for t in tasks))
        ttk.Label(b, text="Folder").grid(row=self._line, column=0, sticky="w", padx=(0, px(12)), pady=px(4))
        self.folder = tk.StringVar()
        self.fresh = [t for t in tasks if not t.is_running and t.status != Status.COMPLETED and not t.downloaded and not t.stream]
        entry = ttk.Entry(b, textvariable=self.folder, width=40)
        entry.grid(row=self._line, column=1, columnspan=1, sticky="we", pady=px(4))
        browse = make_button(b, text="Browse…", command=self._browse)
        browse.grid(row=self._line, column=2, sticky="w", padx=(px(12), 0))
        browse.why = "Only downloads that haven't begun can go to another folder."
        if not self.fresh:
            entry.state(["disabled"])
            browse.state(["disabled"])
        ttk.Label(b, style="Small.TLabel", text="None of them can go to another folder: they have begun." if not self.fresh else
                  f"For the {len(self.fresh)} that haven't begun." if len(self.fresh) < len(tasks) else "").grid(
            row=self._line + 1, column=1, columnspan=2, sticky="w")
        ttk.Label(b, text="Add tags").grid(row=self._line + 2, column=0, sticky="nw", padx=(0, px(12)), pady=px(8))
        self.tags = TagField(b, app, [], 40)
        self.tags.grid(row=self._line + 2, column=1, columnspan=2, sticky="we", pady=px(4))
        buttons = ttk.Frame(b)
        buttons.grid(row=self._line + 3, column=0, columnspan=3, sticky="e", pady=(px(16), 0))
        make_button(buttons, text="Cancel", command=self.cancel).pack(side="left")
        make_button(buttons, text="Change them", style="Accent.TButton", command=self._ok).pack(side="left", padx=(px(8), 0))
        order_buttons(app.theme, buttons)
        self.bind("<Return>", lambda e: self._ok())

    def _browse(self):
        chosen = filedialog.askdirectory(parent=self, initialdir=self.folder.get() or self.fresh[0].folder)
        if chosen:
            self.folder.set(os.path.normpath(chosen))

    def _chosen(self, key: str) -> str:
        value = self.vars[key].get().strip() if key in self.vars else AS_IS
        return "" if value == AS_IS else value

    def _ok(self):
        from .dialogs import chosen_connections, parse_speed, task_connections

        m, tasks = self.app.manager, [t for t in self.tasks if t in self.app.manager.tasks]
        limit = None
        if self._chosen("limit"):
            try:
                limit = parse_speed(self._chosen("limit"))
            except ValueError:
                show_message(self, self.theme, "Speed limit", "Enter a speed such as 500 KB/s or 2 MB/s.", "warning")
                return
        folder = os.path.expandvars(self.folder.get().strip())
        if folder and not os.path.isabs(folder):
            show_message(self, self.theme, "Folder", "Enter a whole path, such as D:\\Downloads.", "warning")
            return
        if self._chosen("queue"):
            m.move_to_queue(tasks, self._queues[self._chosen("queue")])
        if self._chosen("priority"):
            m.set_priority(tasks, self._priorities[self._chosen("priority")])
        if self._chosen("order"):
            m.set_sequential(tasks, self._chosen("order") == "Yes")
        tags = self.tags.value()
        for t in tasks:
            if self._chosen("connections"):
                t.connections = task_connections(chosen_connections(self.vars["connections"], m.settings.connections),
                                                 m.settings.connections)
            if limit is not None:
                t.set_speed_limit(limit)
            if self._chosen("when"):
                t.when_done, t.when_done_target = self._when[self._chosen("when")], ""
            if tags:
                t.tags = tags_in(", ".join([*t.tags, *tags]))
        for t in self.fresh if folder else ():
            if t in tasks and not t.is_running and not t.downloaded:
                t.folder, t.folder_auto = os.path.normpath(folder), False
                t.filename = m.unique_name(t.folder, t.filename, exclude=t)
        m.mark_dirty()
        self.result = True
        self.destroy()


# ---------------------------------------------------------------------------------------- the history

class HistoryDialog(Dialog):
    MOST = 2000  # shown at once

    def __init__(self, app: "App"):
        super().__init__(app.root, app.theme, "History", modal=False)
        self.app, self.history = app, app.manager.history
        px, b = app.theme.px, self.body
        b.columnconfigure(0, weight=1)
        b.rowconfigure(3, weight=1)
        ttk.Label(b, text="History", style="Title.TLabel").grid(row=0, column=0, columnspan=3, sticky="w")
        ttk.Label(b, style="Muted.TLabel", text="What finished, also once it's no longer in the list. Kept on this PC, encrypted for "
                                                "your Windows account.").grid(row=1, column=0, columnspan=3, sticky="w", pady=(px(2), px(10)))
        find = ttk.Frame(b)
        find.grid(row=2, column=0, columnspan=3, sticky="we", pady=(0, px(8)))
        ttk.Label(find, text="Search").pack(side="left", padx=(0, px(10)))
        self.search = tk.StringVar()
        self.entry = ttk.Entry(find, textvariable=self.search, width=40)
        self.entry.pack(side="left", fill="x", expand=True)
        self.count = ttk.Label(find, text="", style="Small.TLabel")
        self.count.pack(side="left", padx=(px(12), 0))
        self.list = ttk.Treeview(b, columns=("name", "size", "at", "site", "folder"), show="headings", height=14, selectmode="extended")
        for key, title, width in (("name", "Name", 270), ("size", "Size", 80), ("at", "Finished", 150), ("site", "Site", 140),
                                  ("folder", "Folder", 200)):
            self.list.heading(key, text=title, anchor="w")
            self.list.column(key, width=px(width), stretch=key in ("name", "folder"))
        self.list.grid(row=3, column=0, sticky="nsew")
        bar = ttk.Scrollbar(b, orient="vertical", command=self.list.yview)
        bar.grid(row=3, column=1, sticky="ns")
        self.list.configure(yscrollcommand=bar.set)
        self.list.bind("<<TreeviewSelect>>", lambda e: self._sync())
        self.list.bind("<Double-1>", lambda e: self._open())
        self.list.bind("<Delete>", lambda e: self._remove())
        side = ttk.Frame(b)
        side.grid(row=3, column=2, sticky="n", padx=(px(10), 0))
        self.one, self.some = [], []
        for text, command, group in (("Open", self._open, self.one), ("Show in folder", self._reveal, self.one),
                                     ("Download again", self._again, self.some), ("Copy address", self._copy, self.some),
                                     ("Remove", self._remove, self.some)):
            button = make_button(side, text=text, command=command)
            button.pack(fill="x", pady=(0, px(6)))
            group.append(button)
        same_width(self.one + self.some)
        foot = ttk.Frame(b)
        foot.grid(row=4, column=0, columnspan=3, sticky="we", pady=(px(16), 0))
        self.keep = tk.BooleanVar(value=app.settings.keep_history)
        ttk.Checkbutton(foot, text="Keep a history", variable=self.keep, command=self._keep).pack(side="left")
        make_button(foot, text="Close", style="Accent.TButton", command=self.cancel).pack(side="right")
        self.clear_button = make_button(foot, text="Clear…", command=self._clear)
        self.clear_button.pack(side="right", padx=(0, px(8)))
        self.export_button = make_button(foot, text="Export…", command=self._export)
        self.export_button.pack(side="right", padx=(0, px(8)))
        self._version = -1
        self._after = None
        self.search.trace_add("write", lambda *_: self._soon())
        self._watch()
        self.show(focus=self.entry)

    def _soon(self):
        if self._after:
            self.after_cancel(self._after)
        self._after = self.after(150, self._fill)

    def _watch(self):
        if not self.winfo_exists():
            return
        if self._version != self.history.version:
            self._version = self.history.version
            self._all = self.history.entries()
            self._fill()
        self.after(1000, self._watch)

    def _fill(self):
        self._after = None
        chosen = set(self.list.selection())
        found = history.search(self._all, self.search.get())
        self._shown = {e["id"]: e for e in found[:self.MOST]}
        self.list.delete(*self.list.get_children())
        for e in self._shown.values():
            self.list.insert("", "end", iid=e["id"], values=(e["name"], human_size(e["size"]) if e["size"] else "",
                                                             self.app._when(e["at"]), site_of(e["url"]), e["folder"]))
        self.list.selection_set([i for i in chosen if self.list.exists(i)])
        n = len(found)
        self.count.configure(text=(f"{n} download{'s' if n != 1 else ''}" + (f", the newest {self.MOST} shown" if n > self.MOST else ""))
                             if self._all else "Nothing yet")
        self._sync()

    def _chosen(self) -> list[dict]:
        return [self._shown[i] for i in self.list.selection() if i in self._shown]

    def _sync(self):
        chosen = self._chosen()
        there = len(chosen) == 1 and os.path.exists(self._path(chosen[0]))
        for button in self.one:
            button.state(["!disabled"] if there else ["disabled"])
            button.why = "The file isn't there any more." if len(chosen) == 1 else ""
        for button in self.some:
            button.state(["!disabled"] if chosen else ["disabled"])
        for button in (self.clear_button, self.export_button):
            button.state(["!disabled"] if self._all else ["disabled"])

    @staticmethod
    def _path(e: dict) -> str:
        return os.path.join(e["folder"], e["name"])

    def _open(self):
        chosen = self._chosen()
        if len(chosen) == 1 and os.path.isfile(self._path(chosen[0])):
            winapi.open_path(self._path(chosen[0]))

    def _reveal(self):
        chosen = self._chosen()
        if len(chosen) == 1 and os.path.exists(self._path(chosen[0])):
            winapi.reveal_in_folder(self._path(chosen[0]))

    def _again(self):
        chosen = [e for e in self._chosen() if e["url"]]
        if len(chosen) == 1:
            self.app.add_dialog(url=chosen[0]["url"], referer=chosen[0]["referer"], filename=chosen[0]["name"])
        elif chosen:
            for e in chosen:
                self.app.manager.add(self.app.manager.create_task(e["url"], referer=e["referer"], filename=e["name"]), "queue")
            self.app.refresh()
            self.app.confirm(f"{len(chosen)} added to the queue")

    def _copy(self):
        self.clipboard_clear()
        self.clipboard_append("\n".join(e["url"] for e in self._chosen()))
        self.app._last_clip = self.app.read_clipboard()  # (that's not a link to offer)

    def _remove(self):
        chosen = self._chosen()
        if chosen:
            self.history.remove({e["id"] for e in chosen})
            self._version = self.history.version
            self._all = self.history.entries()
            self._fill()

    def _clear(self):
        if ask_yes_no(self, self.theme, "Clear the history?", "The files stay, and so do the downloads in the list. This can't be "
                      "undone.", yes="Clear it", no="Keep it"):
            self.history.clear()
            self._version = self.history.version
            self._all = []
            self._fill()

    def _export(self):
        path = filedialog.asksaveasfilename(parent=self, title="Export the history", defaultextension=".csv",
                                            initialfile=f"Downstream history {time.strftime('%Y-%m-%d')}.csv",
                                            filetypes=[("Spreadsheets", "*.csv"), ("All files", "*.*")])
        if not path:
            return
        try:
            with open(path, "w", encoding="utf-8-sig", newline="") as f:
                f.write(history.as_csv(history.search(self._all, self.search.get())))
        except OSError as e:
            show_message(self, self.theme, "Export", f"It couldn't be saved: {e.strerror or e}", "error")
            return
        self.app.confirm("History exported")

    def _keep(self):
        self.app.settings.keep_history = bool(self.keep.get())
        self.app._save_settings()


__all__ = ["HistoryDialog", "SeveralDialog", "TagDialog", "TagField", "all_tags", "tags_in"]
