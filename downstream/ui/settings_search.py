"""Finding a setting by typing, in the Settings window.

What can be found is read from the pages themselves (collect), so a new setting is found without listing it anywhere:
its label, the heading it's under, the choices in its list, the small print beside it, and its page's name. KEYWORDS adds
the words people use for things that don't say them. What's typed into fields (a secret, say) is never looked at.
"""

from __future__ import annotations

import re
import tkinter as tk
from dataclasses import dataclass
from tkinter import ttk
from typing import Callable

from .. import i18n
from ..i18n import N_
from .cards import ON_PANEL
from .theme import Theme

_PLAIN = {on: plain for plain, on in ON_PANEL.items()}  # a style on a Modernized card -> the style it stands for

# Words people might look for, by the setting (or the page) they mean.
KEYWORDS = {
    "General": "startup notifications",
    "Downloads": "files saving",
    "Appearance": "look theme design",
    "Accessibility": "ease of access disability vision hearing blind",
    "Connection": "internet network",
    "Limits": "speed data",
    "Sites and logins": "rules per site domain password username account sign in credentials saved login",
    "Window": "customize customise layout toolbar sidebar columns status bar list",
    "Rows": "density compact height spacing list size",
    "Double-clicking a finished one": "open action mouse",
    "Double-clicking another": "open action mouse pause resume",
    "Show first": "startup filter view last",
    "Columns…": "list headings size speed site folder added finished",
    "Toolbar buttons…": "icons customize actions",
    "Keyboard shortcuts…": "keys hotkeys bindings change",
    "Captions on the toolbar's buttons": "text labels icons only",
    "Sidebar": "categories filters hide panel",
    "Status bar": "bottom speed graph limit queue version hide",
    "Progress and speed in the window's title": "taskbar percent title bar",
    "Minimizing hides it in the notification area": "tray minimise",
    "Show a small window to drop links on, above the others": "floating basket drop target widget always on top drag",
    "Or use a bookmark…": "bookmarklet favorite favourite send page link browser button toolbar",
    "Clicking the icon there": "tray notification area action",
    "Where, and which sounds…": "notification corner position wav audio full screen game quiet do not disturb",
    "Colours": "accent color gradient theme palette custom",
    "The app's icon in these colours too": "logo taskbar tray shortcut color",
    "Speeds in": "bits bytes mbps megabits units",
    "Sizes": "units 1000 1024 decimal binary gb gib",
    "Categories…": "file types folders organise organize own custom extensions",
    "Inside those, by": "subfolder site month date organise organize",
    "Deleted files go to the Recycle Bin": "delete trash undo remove permanently",
    "Waiting and slowing down…": "metered mobile data hotspot roaming battery laptop low pause game full screen throttle other programs yield",
    "Check files with the checksum their site publishes, if it does": "sha256 hash verify integrity sha256sums",
    "Automatic": "by itself background watch",
    "Try it again": "retry failed later automatically hour minutes",
    "Add the links in files put in this folder to the queue": "watch watched folder hot folder import url txt metalink",
    "Fetch a picture of each download from the page it came from": "thumbnail image preview cover art og:image artwork",
    "Feeds…": "rss atom podcast subscribe news automatic",
    "Browser": "extension chrome edge comet",
    "Scheduler": "schedule timer",
    "Updates": "version upgrade",
    "About": "version information help",
    "Start Downstream when I sign in to Windows": "boot autostart automatically launch",
    "Start the queue when Downstream opens": "resume automatically downloads continue startup stopped",
    "Show Downstream in the notification area (system tray)": "icon taskbar minimise minimize",
    "Closing the window keeps Downstream running there": "background hide minimise minimize exit",
    "Put a shortcut on the desktop": "icon link",
    "Put a shortcut in the Start menu": "icon link",
    "Play a sound with them": "audio mute silent volume",
    "When a download finishes": "alert toast popup complete done notify",
    "When a download fails": "alert toast popup error notify",
    "Before quitting while downloads are running": "confirm warn exit close",
    "Before removing downloads": "confirm warn delete",
    "Keep the computer awake while downloading": "sleep standby battery",
    "Folder": "location path directory save where drive",
    "If the file exists": "duplicate same name already replace",
    "Sort them into category folders (Video, Music, …)": "organise organize type subfolder",
    "Give files the date the server reports": "timestamp modified time",
    "Extract zip, tar, 7z and rar archives when they finish": "unzip unpack decompress 7zip winrar",
    "Test them for damage when they finish": "archive zip corrupt verify crc check",
    "Offer to download links I copy": "clipboard paste watch monitor",
    "File types": "extensions clipboard watched",
    "Look": "appearance skin style interface design classic",
    "Theme": "appearance colour color mode night",
    "Moving gradients and effects": "animation motion performance",
    "Play the startup animation": "splash intro opening",
    "Size of text and buttons": "bigger larger zoom scale font magnify small",
    "Contrast": "colour color black white visibility",
    "Blue and orange instead of green and red, for colour blindness": "color blind deuteranopia protanopia",
    "Underline links": "hyperlinks",
    "Reduce movement": "motion animation effects fade still",
    "Show a thick outline around what the keyboard is on": "focus ring highlight tab key visible",
    "Keep them on screen": "time duration longer notification toast popup",
    "Read aloud what the keyboard is on": "speak speech voice narrator nvda jaws screen reader blind",
    "Read them aloud": "speak speech voice narrator screen reader blind notification",
    "Downloads at the same time": "simultaneous parallel concurrent maximum",
    "Connections per download": "threads segments parts faster speed automatic recommended",
    "Total speed limit": "bandwidth throttle cap slow maximum",
    "Retries": "attempts again error",
    "Give up waiting after": "timeout",
    "Connect through": "proxy socks vpn tor network",
    "Stop downloading after": "quota data cap monthly limit usage",
    "Accept downloads from the extension": "chrome edge comet brave opera aria2 catch capture integration",
    "Secret Key": "password token rpc",
    "Start and stop the queue on a schedule": "timer time night automatic",
    "When everything is done": "shut down turn off power exit",
    "Smallest piece": "segment part chunk split size",
    "User agent": "browser identity",
    "Privacy": "private anonymous hide mask identity security tracking",
    "Hide it with": "ip address mask anonymous tor vpn proxy location adapter network interface kill switch bind",
    "Check what sites see": "ip address test my current location provider compare leak",
    "Private requests": "anonymous cookies referer user agent fingerprint incognito",
    "Encrypt file names in the saved list too": "history list names",
    "Note in each file which site it came from, as browsers do": "mark of the web source zone identifier",
    "Name the file in notifications": "hide names privacy",
    "Try links that start with http:// over https first": "ssl tls security encrypted certificate",
    "Stop sites from leading downloads to devices on your own network": "router local security lan",
    "Local port": "network firewall",
    "Check for updates": "upgrade new version release",
    "Get the installer…": "install setup program windows app",
    "Check for updates once a day": "automatic upgrade new version",
    "Log file": "errors troubleshooting debug",
    "Settings and downloads": "data folder backup appdata",
}
# Buttons that say too little on their own.
_GENERIC = {"Browse…", "Copy", "Copied", "Add…", "Edit…", "Remove", "Open", "Show", "Stop", "Start"}
_DAYS = {"Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"}
_FIELDS = ("TEntry", "TCombobox", "TSpinbox")


@dataclass
class Item:
    text: str
    page: str  # its key
    page_name: str
    group: str
    widget: tk.Misc
    keywords: str = ""

    @property
    def is_page(self) -> bool:
        return self.text == self.page_name and not self.group

    @property
    def where(self) -> str:
        if self.is_page:
            return i18n.auto(N_("Page"))
        return f"{self.page_name}  ›  {self.group}" if self.group else self.page_name


def _text(w: tk.Misc) -> str:
    try:
        return str(w.cget("text"))
    except tk.TclError:
        return ""


def row_mates(w: tk.Misc) -> list[tk.Misc]:
    """What stands in the same row of the same grid, this included."""
    info = w.grid_info()
    if not info:
        return [w]
    return w.master.grid_slaves(row=info["row"])


def collect(page: str, page_name: str, frame: tk.Misc) -> list[Item]:
    """A page and the settings on it, in the order they're made, which is reading order."""
    def words(text):
        english = i18n.source(text)  # (which can be searched for as well)
        return KEYWORDS.get(english, "") + (f" {english}" if english != text else "")

    page_name = i18n.auto(page_name)
    items = [Item(page_name, page, page_name, "", frame, words(page_name))]
    group = ""

    def add(w, text):
        if text and text not in (i.text for i in items):
            items.append(Item(text, page, page_name, group, w, words(text)))

    def note(words):
        if words and page != "about":  # (whose description mentions everything)
            items[-1].keywords += " " + words

    def visit(w):
        nonlocal group
        kind, text = w.winfo_class(), _text(w)
        if kind == "TLabel":
            style = str(w.cget("style"))
            style = _PLAIN.get(style, style.removeprefix("Card."))  # (as it would be off a card: cards.py)
            if style in ("Bold.TLabel", "Title.TLabel"):
                group = text
            elif style == "Muted.TLabel" and len(text) > 2 and any(
                    m is not w and m.winfo_class() in (*_FIELDS, "TLabel") for m in row_mates(w)):
                add(w, text)  # (a label before a field or a fact)
            elif style in ("Small.TLabel", "Muted.TLabel") or len(text) > 60:
                note(text)
            elif not (w.grid_info().get("column", 0) and any(
                    m is not w and m.winfo_class() == "TLabel" for m in row_mates(w))):
                add(w, text.rstrip(":"))  # (not a fact beside its label)
        elif kind in ("TCheckbutton", "TRadiobutton"):
            note(text) if i18n.source(text) in _DAYS else add(w, text)
        elif kind == "TButton" or (kind == "Canvas" and text):
            if i18n.source(text) not in _GENERIC:
                add(w, text)
        elif kind == "TCombobox":
            note(" ".join(str(v) for v in w.cget("values")))
        for child in w.winfo_children():
            visit(child)

    visit(frame)
    return items


def find(query: str, items: list[Item]) -> list[Item]:
    """The settings that have every word asked for, best first: in the setting's own words before the rest."""
    words = query.casefold().split()
    if not words:
        return []
    found = []
    for order, item in enumerate(items):
        own = item.text.casefold()
        rest = f"{item.group} {item.page_name} {item.keywords}".casefold()
        total = 0
        for word in words:
            at_start = re.compile(r"\b" + re.escape(word))
            whole = re.compile(r"\b" + re.escape(word) + r"\b")
            score = 5 if whole.search(own) else 4 if at_start.search(own) else 3 if word in own else 2 if at_start.search(rest) else \
                1 if word in rest and len(word) > 2 else 0
            if not score:
                break
            total += score
        else:
            found.append((-total, order, item))
    return [item for _, _, item in sorted(found, key=lambda f: f[:2])]


class SettingsSearch:
    """The search box over the list of pages, and its results over the page."""

    HINT = N_("Search settings")

    def __init__(self, dialog, theme: Theme, left: tk.Misc, notebook: ttk.Notebook, pages: list[tuple[str, str]],
                 show_title: Callable[[str | None], None]):
        """left: where the box goes. show_title(text): what the page's title says (None: the page's own name)."""
        self.dialog, self.theme, self.notebook, self.pages = dialog, theme, notebook, pages
        self._show_title = show_title
        self._items: list[Item] | None = None  # read when first needed: the pages are all there by then
        self.results: list[Item] = []
        self._outline: list[tk.Frame] = []
        px, c = theme.px, theme.c
        self.var = tk.StringVar()
        self.entry = ttk.Entry(left, textvariable=self.var, style="Search.TEntry", width=8)
        field = c["field"] if theme.modern_layout else c["surface2"]  # (the field's own fill: see Theme._apply_modern)
        self.hint = tk.Label(left, text=self.HINT, font=theme.fonts["base"], bg=field, fg=c["muted"], cursor="xterm",
                             bd=0, padx=0, pady=0)
        self.icon = tk.Label(left, text=theme.glyph("search"), font=theme.fonts["icon_small"], bg=field, fg=c["muted"])
        self.hint.bind("<Button-1>", lambda e: self.entry.focus_set())
        self.icon.bind("<Button-1>", lambda e: (self.close(), self.entry.focus_set()))
        self.icon.place(in_=self.entry, relx=1.0, rely=0.5, x=-px(8), anchor="e")
        # ---- the results, laid over the page
        self.box = ttk.Frame(notebook.master)
        self.box.columnconfigure(0, weight=1)
        self.box.rowconfigure(0, weight=1)
        tree = self.tree = ttk.Treeview(self.box, columns=("setting", "page"), show="headings", selectmode="browse")
        for col, title, width in (("setting", N_("Setting"), 330), ("page", N_("Where"), 190)):
            tree.heading(col, text=title, anchor="w")
            tree.column(col, width=px(width), anchor="w")
        tree.grid(row=0, column=0, sticky="nsew")
        bar = ttk.Scrollbar(self.box, orient="vertical", command=tree.yview)

        def scrolled(first, last):
            bar.set(first, last)
            bar.grid_remove() if float(first) <= 0.0 and float(last) >= 1.0 else bar.grid(row=0, column=1, sticky="ns")

        tree.configure(yscrollcommand=scrolled)
        self.nothing = tk.Label(tree, bg=c["surface"], fg=c["muted"], font=theme.fonts["base"], justify="center")
        # ---- typing, choosing
        self.var.trace_add("write", lambda *_: self._typed())
        self.entry.bind("<FocusIn>", lambda e: self._place_hint())
        self.entry.bind("<FocusOut>", lambda e: self._place_hint())
        self.entry.bind("<Return>", lambda e: self._enter())
        self.entry.bind("<Down>", lambda e: self._into_results())
        self.entry.bind("<Escape>", lambda e: self._escape())
        tree.bind("<Escape>", lambda e: (self.close(), self.entry.focus_set(), "break")[-1])
        tree.bind("<Return>", lambda e: self._open_selected())
        tree.bind("<ButtonRelease-1>", lambda e: tree.identify_row(e.y) and self._open_selected())
        tree.bind("<Up>", self._up)
        dialog.bind("<Control-f>", lambda e: self._focus())
        self._place_hint()

    @property
    def active(self) -> bool:
        return bool(self.var.get().strip())

    def items(self) -> list[Item]:
        if self._items is None:
            fill = getattr(self.dialog, "build_all", None)
            if fill is not None:  # (Settings fills its pages as they're needed: all of them, to search them)
                fill()
            self._items = []
            for (key, name), tab in zip(self.pages, self.notebook.tabs()):
                self._items += collect(key, name, self.notebook.nametowidget(tab))
        return self._items

    # ---- the box

    def _place_hint(self) -> None:
        px = self.theme.px
        if self.var.get() or self.entry.instate(["focus"]):
            self.hint.place_forget()
        else:
            self.hint.place(in_=self.entry, x=px(8), rely=0.5, anchor="w")
        glyph = self.theme.glyph("clear" if self.var.get() else "search")
        self.icon.configure(text=glyph, cursor="hand2" if self.var.get() else "xterm")

    def _focus(self):
        self.entry.focus_set()
        self.entry.selection_range(0, "end")
        return "break"

    def _escape(self):
        if self.var.get():
            self.close()
            return "break"  # (with nothing typed, Esc closes the window, as ever)
        return None

    def close(self) -> None:
        """Back to the page."""
        self.var.set("")

    def _typed(self) -> None:
        self._place_hint()
        self._clear_outline()
        tree = self.tree
        tree.delete(*tree.get_children())
        if not self.active:
            self.results = []
            self.box.place_forget()
            self._show_title(None)
            return
        self.results = find(self.var.get(), self.items())
        for i, item in enumerate(self.results):
            tree.insert("", "end", iid=str(i), values=(item.text, item.where))
        if self.results:
            self.nothing.place_forget()
            tree.selection_set("0")
        else:
            self.nothing.configure(text=i18n.tr("Nothing in Settings matches “{text}”.", text=self.var.get().strip()[:40]))
            self.nothing.place(relx=0.5, rely=0.4, anchor="center")
        self.box.place(in_=self.notebook, relwidth=1.0, relheight=1.0)
        self.box.tkraise()
        self._show_title("Search results")

    # ---- the results

    def _into_results(self):
        if self.results:
            self.tree.focus_set()
            self.tree.focus("0")
            self.tree.selection_set("0")
        return "break"

    def _up(self, _event):
        if self.tree.focus() in ("", "0"):
            self.entry.focus_set()
            return "break"
        return None

    def _enter(self):
        if self.results:
            self.open(self.results[0])
        return "break"

    def _open_selected(self):
        chosen = self.tree.selection()
        if chosen:
            self.open(self.results[int(chosen[0])])
        return "break"

    def open(self, item: Item) -> None:
        """Go to a setting: its page, outlined for a moment, with the keyboard on it."""
        self.close()
        self.notebook.select([key for key, _ in self.pages].index(item.page))
        self.dialog.update_idletasks()
        if item.is_page:
            self._clear_outline()
            return
        mates = row_mates(item.widget) if item.widget.winfo_class() == "TLabel" else [item.widget]
        field = next((m for m in mates if m.winfo_class() in _FIELDS), None)
        if field is None:  # (in a frame beside its label; or it's a check box, or a button)
            field = next((c for m in mates for c in m.winfo_children() if c.winfo_class() in _FIELDS), None)
        if field is None:
            field = item.widget if item.widget.winfo_class() in ("TCheckbutton", "TRadiobutton", "TButton", "Canvas") else None
        if field is not None:
            field.focus_set()
        self._point_out(mates)

    def _point_out(self, widgets: list[tk.Misc]) -> None:
        self._clear_outline()
        around = self.notebook.master  # (there's room beside the page for the outline)
        shown = [w for w in widgets if w.winfo_ismapped()]
        if not shown:
            return
        px = self.theme.px
        gap, line = px(5), max(2, px(2))
        x0 = min(w.winfo_rootx() for w in shown) - around.winfo_rootx() - gap
        y0 = min(w.winfo_rooty() for w in shown) - around.winfo_rooty() - gap
        x1 = max(w.winfo_rootx() + w.winfo_width() for w in shown) - around.winfo_rootx() + gap
        y1 = max(w.winfo_rooty() + w.winfo_height() for w in shown) - around.winfo_rooty() + gap
        for x, y, w, h in ((x0, y0, x1 - x0, line), (x0, y1 - line, x1 - x0, line), (x0, y0, line, y1 - y0),
                           (x1 - line, y0, line, y1 - y0)):
            side = tk.Frame(around, bg=self.theme.c["accent"])
            side.place(x=x, y=y, width=w, height=h, bordermode="ignore")  # (measured from its edge, not its padding)
            side.tkraise()
            self._outline.append(side)
        self.dialog.after(1800, self._clear_outline)

    def _clear_outline(self) -> None:
        for side in self._outline:
            try:
                side.destroy()
            except tk.TclError:
                pass
        self._outline = []
