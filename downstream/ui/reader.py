"""What screen readers are told.

Tk says nothing of its controls to Windows: to a screen reader each is a window without a name. Windows lets a program say of its
own windows what they are (dynamic annotation, IAccPropServices), and that's done here: each control's role, name, value and state,
and that the keyboard has moved to it. Narrator, NVDA and others read that as they would any program's.

describe() says what there is to say, which the built-in voice (Settings > Accessibility) reads as well.
"""

from __future__ import annotations

import ctypes
import logging
import tkinter as tk
from dataclasses import dataclass
from tkinter import ttk
from typing import Callable

from .. import i18n
from ..i18n import N_, ntr, tr
from ..winapi import IS_WINDOWS

log = logging.getLogger(__name__)

LONGEST = 1000

# Roles and states, as oleacc.h numbers them.
BUTTON, CHECK, RADIO, TEXT, COMBO, SPIN, ITEM, LIST, TAB, BAR, LABEL, MENU_ITEM, ALERT, GROUP, PANE, LINK = (
    0x2B, 0x2C, 0x2D, 0x2A, 0x2E, 0x34, 0x22, 0x21, 0x25, 0x30, 0x29, 0x0C, 0x08, 0x14, 0x10, 0x1E)
UNAVAILABLE, SELECTED, FOCUSED, CHECKED, READ_ONLY, FOCUSABLE, SELECTABLE, PROTECTED, EXPANDED = (
    0x1, 0x2, 0x4, 0x10, 0x40, 0x100000, 0x200000, 0x20000000, 0x200)
_FOCUS, _SELECTION, _STATE, _NAME, _VALUE, _ALERT, _MENU_START, _MENU_END = 0x8005, 0x8006, 0x800A, 0x800C, 0x800E, 0x2, 0x4, 0x5

# What the built-in voice calls each.
_SPOKEN = {BUTTON: N_("button"), CHECK: N_("check box"), RADIO: N_("choice"), TEXT: N_("text field"), COMBO: N_("list to choose from"),
           SPIN: N_("number"), TAB: N_("tab"), MENU_ITEM: N_("menu item"), LINK: N_("link")}


@dataclass
class Said:
    role: int
    name: str
    value: str = ""
    state: int = 0
    more: str = ""  # (its description)

    def spoken(self) -> str:
        kind = _SPOKEN.get(self.role, "")
        parts = [self.name, tr(kind) if kind else "", self.value if not self.state & PROTECTED else ""]
        if self.role in (CHECK, RADIO):
            parts.append(tr("on") if self.state & CHECKED else tr("off"))
        if self.state & UNAVAILABLE:
            parts.append(tr("not available"))
        parts.append(self.more)
        return ". ".join(p for p in parts if p)[:LONGEST]


# --------------------------------------------------------------------------- what a control is

def _text(w) -> str:
    try:
        text = " ".join(str(w.cget("text")).split())
    except tk.TclError:
        return ""
    return "" if all(0xE000 <= ord(c) <= 0xF8FF or not c.isalnum() for c in text) else text  # (an icon of the icon font, say)


def _disabled(w) -> bool:
    try:
        return bool(w.instate(["disabled"]))
    except (AttributeError, tk.TclError):
        try:
            return str(w.cget("state")) == "disabled"
        except (AttributeError, tk.TclError):
            return False


def label_of(w: tk.Misc, depth: int = 0) -> str:
    """The words beside a field, or above it: its name."""
    own = getattr(w, "said_as", "")
    if own:
        return i18n.auto(own)
    master = w.master
    if master is None or depth > 3 or isinstance(w, (tk.Toplevel, tk.Tk)):
        return ""
    labels: list[str] = []
    info = {}
    try:
        info = w.grid_info()
    except tk.TclError:
        pass
    if info:
        row, column = int(info["row"]), int(info["column"])
        mates = [(int(m.grid_info()["column"]), m) for m in master.grid_slaves(row=row) if m is not w]
        for at, mate in sorted(mates, key=lambda x: -x[0]):
            if at < column and isinstance(mate, (ttk.Label, tk.Label, ttk.Checkbutton)) and _text(mate):
                labels.append(_text(mate))
                break
    else:
        before = ""
        for mate in master.pack_slaves():
            if mate is w:
                break
            if isinstance(mate, (ttk.Label, tk.Label, ttk.Checkbutton)) and _text(mate):
                before = _text(mate)
        if before:
            labels.append(before)
    if labels:
        return labels[0].rstrip(":")
    if not isinstance(master, (tk.Toplevel, tk.Tk, ttk.Notebook)):
        return label_of(master, depth + 1)
    return ""


def _row(tree: ttk.Treeview, iid: str) -> str:
    """A row as a sentence: its name, then what each column says."""
    show = str(tree.cget("show"))
    parts = [str(tree.item(iid, "text")).strip()] if "tree" in show else []
    columns = list(tree.cget("displaycolumns"))
    if columns in (["#all"], []):
        columns = list(tree.cget("columns"))
    for n, c in enumerate(columns):
        value = " ".join(str(tree.set(iid, c)).split())
        if value:
            heading = str(tree.heading(c, "text")).strip(" \u2002▲▼")
            parts.append(value if not parts and not n else f"{heading}: {value}" if heading else value)
    return ", ".join(p for p in parts if p)


def describe(w: tk.Misc) -> Said | None:
    """What a control is, None for what's only there for its looks."""
    try:
        return _describe(w)
    except (tk.TclError, ValueError, KeyError, IndexError):
        return None


def _describe(w) -> Said | None:
    own = getattr(w, "said_now", None)
    if callable(own):  # (a view that says what it is itself)
        return own()
    off = UNAVAILABLE if _disabled(w) else FOCUSABLE
    why = getattr(w, "why", None) if off == UNAVAILABLE else None
    why = i18n.auto(why() if callable(why) else why) if why else ""
    if isinstance(w, (ttk.Checkbutton, tk.Checkbutton)):
        on = w.instate(["selected"]) if isinstance(w, ttk.Checkbutton) else bool(w.getvar(str(w.cget("variable"))))
        return Said(CHECK, _text(w), "", off | (CHECKED if on else 0), why)
    if isinstance(w, (ttk.Radiobutton, tk.Radiobutton)):
        return Said(RADIO, _text(w), "", off | (CHECKED if w.instate(["selected"]) else 0))
    if isinstance(w, (ttk.Button, tk.Button)) or (isinstance(w, tk.Canvas) and hasattr(w, "invoke") and hasattr(w, "_text")):
        style = str(w.cget("style")) if isinstance(w, ttk.Button) else ""
        return Said(LINK if "Link" in style else BUTTON, _text(w), "", off, why)
    if isinstance(w, ttk.Combobox):
        return Said(COMBO, label_of(w), str(w.tk.call(w._w, "get")), off)
    if isinstance(w, ttk.Spinbox):
        return Said(SPIN, label_of(w), w.get(), off)
    if isinstance(w, (ttk.Entry, tk.Entry)):
        hidden = bool(str(w.cget("show")))
        read_only = isinstance(w, ttk.Entry) and w.instate(["readonly"])
        return Said(TEXT, label_of(w), "" if hidden else w.get()[:LONGEST],
                    off | (PROTECTED if hidden else 0) | (READ_ONLY if read_only else 0))
    if isinstance(w, tk.Text):
        return Said(TEXT, label_of(w), w.get("1.0", "end-1c")[:LONGEST], off | (READ_ONLY if str(w.cget("state")) == "disabled" else 0))
    if isinstance(w, ttk.Treeview):
        chosen = w.selection()
        at = w.focus() if w.focus() in chosen else (chosen[-1] if chosen else w.focus())
        rows = w.get_children()
        if not at or not w.exists(at):
            name = label_of(w) or tr("List")
            return Said(LIST, name, tr("empty") if not rows else ntr("{n} row", "{n} rows", len(rows)), off)
        place = tr("{n} of {count}", n=rows.index(at) + 1, count=len(rows)) if at in rows else ""
        more = tr("{n} chosen", n=len(chosen)) if len(chosen) > 1 else ""
        return Said(ITEM, _row(w, at), place, off | SELECTABLE | (SELECTED if at in chosen else 0), more)
    if isinstance(w, ttk.Notebook):
        here = w.index("current")
        return Said(TAB, str(w.tab(here, "text")), tr("{n} of {count}", n=here + 1, count=w.index("end")), off | SELECTED)
    if isinstance(w, (ttk.Progressbar,)):
        most = float(w.cget("maximum") or 100)
        return Said(BAR, label_of(w), f"{100 * float(w.cget('value')) / most:.0f}%", 0)
    if isinstance(w, (ttk.Label, tk.Label)) and not isinstance(w, tk.Button):
        text = _text(w)
        return Said(LABEL, text) if text else None
    said = getattr(w, "said_as", "")
    if said:
        return Said(GROUP, i18n.auto(said))
    return None


# --------------------------------------------------------------------------- telling Windows

def running() -> bool:
    """A screen reader is: Windows was told so by it, or it's Narrator (which doesn't say)."""
    if not IS_WINDOWS:
        return False
    on = ctypes.c_int()
    if ctypes.windll.user32.SystemParametersInfoW(0x46, 0, ctypes.byref(on), 0) and on.value:  # SPI_GETSCREENREADER
        return True
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Narrator\NoRoam") as key:
            return bool(winreg.QueryValueEx(key, "RunningState")[0])
    except OSError:
        return False


class Teller:
    """Says of a window what it is (IAccPropServices)."""

    _NAME, _VALUE, _MORE, _ROLE, _STATE = ("{608D3DF8-8128-4AA7-A428-F55E49267291}", "{123FE443-211A-4615-9527-C45A7E93717A}",
                                           "{4D48DFE4-BD3F-491F-A648-492D6F20C588}", "{CB905FF2-7BD1-4C05-B3C8-E6C241364D70}",
                                           "{A8D4D5B0-0A21-42D0-A5C0-514E984F457B}")
    # The same for UI Automation (which Narrator asks), by its own properties.
    _UIA_NAME, _UIA_TYPE, _UIA_HELP, _UIA_VALUE, _UIA_STATUS = (
        "{C3A6921B-4A99-44F1-BCA6-61187052C431}", "{CA774FEA-28AC-4BC2-94CA-ACEC6D6C10A3}", "{08555685-0977-45C7-A7A6-ABAF5684121A}",
        "{E95F5E64-269F-4A85-BA99-4092C3EA2986}", "{51DE0321-3973-43E7-8913-0B08E813C37F}")
    _TYPES = {BUTTON: 50000, CHECK: 50002, RADIO: 50013, TEXT: 50004, COMBO: 50003, SPIN: 50016, ITEM: 50007, LIST: 50008, TAB: 50019,
              BAR: 50012, LABEL: 50020, MENU_ITEM: 50011, ALERT: 50020, GROUP: 50026, PANE: 50033, LINK: 50005}
    CLIENT = 0xFFFFFFFC  # OBJID_CLIENT

    def __init__(self):
        from .. import com

        class VARIANT(ctypes.Structure):
            _fields_ = [("vt", ctypes.c_ushort), ("r", ctypes.c_ushort * 3), ("value", ctypes.c_longlong), ("more", ctypes.c_longlong)]

        self._variant = VARIANT
        ctypes.windll.ole32.CoInitializeEx(None, 2)
        self._services = com.create_instance("{B5F8350B-0548-48B1-A6EE-88BD00B4A5E7}", "{6E26E776-04F0-495D-80E4-3330352E3169}")
        self._guids = {g: com.guid(g) for g in (
            self._NAME, self._VALUE, self._MORE, self._ROLE, self._STATE, self._UIA_NAME, self._UIA_TYPE, self._UIA_HELP, self._UIA_VALUE,
            self._UIA_STATUS)}
        self._guid_type = com.GUID

    def _number(self, hwnd: int, prop: str, value: int) -> None:
        v = self._variant(3, (ctypes.c_ushort * 3)(), value & 0xFFFFFFFF, 0)  # VT_I4
        self._services.call(6, (ctypes.c_void_p, ctypes.c_ulong, ctypes.c_ulong, self._guid_type, self._variant), hwnd, self.CLIENT, 0,
                            self._guids[prop], v)

    def _words(self, hwnd: int, prop: str, value: str) -> None:
        self._services.call(7, (ctypes.c_void_p, ctypes.c_ulong, ctypes.c_ulong, self._guid_type, ctypes.c_wchar_p), hwnd, self.CLIENT, 0,
                            self._guids[prop], value)

    def say(self, hwnd: int, s: Said, focused: bool = False) -> None:
        self._number(hwnd, self._ROLE, s.role)
        self._number(hwnd, self._STATE, s.state | (FOCUSED if focused else 0))
        self._words(hwnd, self._NAME, s.name)
        self._words(hwnd, self._VALUE, s.value)
        self._words(hwnd, self._MORE, s.more)
        self._number(hwnd, self._UIA_TYPE, self._TYPES.get(s.role, 50033))
        self._words(hwnd, self._UIA_NAME, s.name)
        self._words(hwnd, self._UIA_VALUE, s.value)
        self._words(hwnd, self._UIA_HELP, s.more)
        state = tr("on") if s.state & CHECKED else tr("off") if s.role in (CHECK, RADIO) else s.value if s.role in (ITEM, TAB) else ""
        self._words(hwnd, self._UIA_STATUS, tr("not available") if s.state & UNAVAILABLE else state)

    @staticmethod
    def event(event: int, hwnd: int) -> None:
        ctypes.windll.user32.NotifyWinEvent(event, ctypes.c_void_p(hwnd), ctypes.c_long(-4), ctypes.c_long(0))


class Reader:
    """Keeps screen readers, and the built-in voice, told of where the keyboard is."""

    def __init__(self, root: tk.Tk, voice: Callable[[str], None]):
        self.root, self.voice = root, voice
        self.on = False  # screen readers are told
        self.aloud = False  # the built-in voice reads
        self._teller: Teller | None = None
        self._bound = False
        self._last = ""
        self._pending: str | None = None

    def configure(self, on: bool, aloud: bool) -> None:
        self.on, self.aloud = on and IS_WINDOWS, aloud
        if self.on and self._teller is None:
            try:
                self._teller = Teller()
            except OSError as e:
                log.warning("Windows can't be told what the controls are: %s", e)
                self.on = False
        if (self.on or self.aloud) and not self._bound:
            self._bound = True
            for sequence, run in (("<FocusIn>", self._focus), ("<<TreeviewSelect>>", self._changed), ("<<ComboboxSelected>>", self._changed),
                                  ("<<NotebookTabChanged>>", self._changed), ("<KeyRelease>", self._changed),
                                  ("<ButtonRelease-1>", self._changed), ("<Map>", self._mapped)):
                self.root.bind_all(sequence, run, add="+")
        if self.on:
            self.everything(self.root)

    # ---- telling

    def tell(self, w: tk.Misc, event: int = 0, focused: bool = False) -> Said | None:
        s = describe(w)
        if s is None:
            return None
        if self.on and self._teller is not None:
            try:
                hwnd = w.winfo_id()
                self._teller.say(hwnd, s, focused)
                w._ds_told = s
                if event:
                    self._teller.event(event, hwnd)
            except (OSError, tk.TclError) as e:
                log.info("A control couldn't be described: %s", e)
        return s

    def everything(self, w: tk.Misc) -> None:
        self.tell(w)
        for child in w.winfo_children():
            self.everything(child)

    def look_again(self) -> None:
        """What's on screen says something else by now (a status, say): screen readers are told."""
        if not self.on:
            return
        try:
            top = self.root.focus_displayof() or self.root
            top = top.winfo_toplevel()
        except (KeyError, tk.TclError):
            top = self.root
        todo = [top]
        while todo:
            w = todo.pop()
            try:
                if not w.winfo_ismapped() and w is not top:
                    continue
                todo += w.winfo_children()
            except tk.TclError:
                continue
            if getattr(w, "_ds_told", None) is not None or isinstance(w, (ttk.Label, tk.Label)):
                s = describe(w)
                if s is not None and s != getattr(w, "_ds_told", None):
                    self.tell(w, _NAME if s.role == LABEL else 0, s.state & FOCUSED != 0)

    def _speak(self, text: str) -> None:
        if self.aloud and text and text != self._last:
            self._last = text
            self.voice(text)

    # ---- what happens

    def _active(self) -> bool:
        return self.on or self.aloud

    def _focus(self, event) -> None:
        w = event.widget
        if not self._active() or isinstance(w, str):
            return
        s = self.tell(w, _FOCUS, True)
        if s is not None:
            self._last = ""
            self._speak(s.spoken())

    def _changed(self, event) -> None:
        w = event.widget
        if not self._active() or isinstance(w, str):
            return
        before = getattr(w, "_ds_said", None)
        s = describe(w)
        if s is None or s == before:
            return
        w._ds_said = s
        moved = s.role in (ITEM, TAB)
        try:
            has_focus = self.root.focus_get() is w
        except (KeyError, tk.TclError):
            has_focus = False
        self.tell(w, (_FOCUS if moved else _STATE if s.role in (CHECK, RADIO) else _VALUE) if has_focus or moved else 0, has_focus)
        if has_focus and (moved or s.role in (CHECK, RADIO, COMBO, SPIN)):
            self._speak(s.spoken())

    def _mapped(self, event) -> None:
        if self.on and not isinstance(event.widget, str):
            self.tell(event.widget)

    def menu(self, w: tk.Misc, label: str, keys: str = "", enabled: bool = True, state: str = "") -> None:
        """The item of a menu that's lit."""
        s = Said(MENU_ITEM, label, "", FOCUSABLE | SELECTED if enabled else UNAVAILABLE, ", ".join(x for x in (state, keys) if x))
        if self.on and self._teller is not None:
            try:
                self._teller.say(w.winfo_id(), s, True)
                self._teller.event(_FOCUS, w.winfo_id())
            except (OSError, tk.TclError):
                pass
        self._speak(s.spoken())

    def notification(self, w: tk.Misc, title: str, message: str) -> None:
        if self.on and self._teller is not None:
            try:
                self._teller.say(w.winfo_id(), Said(ALERT, f"{title}. {message}"))
                self._teller.event(_ALERT, w.winfo_id())
            except (OSError, tk.TclError):
                pass
