"""Keyboard shortcuts: what there is, what the keys are, and changing them.

A combination is written as it's shown ("Ctrl+Shift+N"); sequence() gives Tk's word for it.
"""

from __future__ import annotations

from ..i18n import N_

# What can be done: key -> (what it's called, the usual keys). "list" ones aren't for when text is being typed.
ACTIONS: dict[str, tuple[str, str]] = {
    "add": (N_("Add a download"), "Ctrl+N"),
    "batch": (N_("Add several downloads"), "Ctrl+B"),
    "grab": (N_("Grab links from a page"), "Ctrl+G"),
    "paste": (N_("Add the link on the clipboard (in the list)"), "Ctrl+V"),
    "resume": (N_("Resume selected"), "Ctrl+R"),
    "pause": (N_("Pause selected"), "Ctrl+P"),
    "retry": (N_("Retry all failed downloads"), "Ctrl+Shift+R"),
    "remove": (N_("Remove selected from the list"), "Delete"),
    "delete": (N_("Remove selected and delete the files"), "Shift+Delete"),
    "undo": (N_("Put back what was removed"), "Ctrl+Z"),
    "open": (N_("Open the file (or properties if not finished)"), "Enter"),
    "properties": (N_("Properties"), "Alt+Enter"),
    "hash": (N_("Check the file's MD5 and SHA-256"), "Ctrl+H"),
    "history": (N_("History"), "Ctrl+Shift+H"),
    "copy": (N_("Copy the address"), "Ctrl+C"),
    "up": (N_("Move up in the queue"), "Ctrl+Up"),
    "down": (N_("Move down in the queue"), "Ctrl+Down"),
    "select_all": (N_("Select all"), "Ctrl+A"),
    "search": (N_("Search"), "Ctrl+F"),
    "sidebar": (N_("Collapse or expand the sidebar"), "F9"),
    "settings": (N_("Settings"), "Ctrl+,"),
    "quit": (N_("Quit"), "Ctrl+Q"),
    "anywhere": (N_("Add the copied link, from any program"), ""),
}
FIXED = [("Esc", N_("Close the notifications"))]
ANYWHERE = {"add", "batch", "grab", "search", "settings", "quit", "history", "sidebar"}  # also while something is typed in a field

_TK = {"Enter": "Return", "Esc": "Escape", ",": "comma", ".": "period", "-": "minus", "=": "equal", "/": "slash",
       ";": "semicolon", "[": "bracketleft", "]": "bracketright", "PageUp": "Prior", "PageDown": "Next", "Space": "space",
       "Backspace": "BackSpace", "Ins": "Insert"}
_SHOWN = {v: k for k, v in _TK.items()}
_MODIFIERS = ("Ctrl", "Alt", "Shift")
_LONE = {"Delete", "Enter", "Insert", "Ins", "Backspace"} | {f"F{n}" for n in range(1, 13)}  # fine without Ctrl or Alt


def split(combination: str) -> tuple[list[str], str]:
    """(its modifiers, its key)"""
    parts = combination.split("+")
    if combination.endswith("++"):
        parts = [*combination[:-2].split("+"), "+"]
    return [m for m in _MODIFIERS if m in parts[:-1]], parts[-1]


def valid(combination: str) -> bool:
    modifiers, key = split(combination)
    if not key or len(modifiers) != len(combination.split("+")) - 1:
        return False
    if key in _LONE:
        return True
    return ("Ctrl" in modifiers or "Alt" in modifiers) and (len(key) == 1 and key.isprintable() and key not in "+ <>"
                                                             or key in _TK or key in ("Up", "Down", "Left", "Right", "Home", "End"))


def allowed(action: str, combination: str) -> bool:
    """Those for any program need two of Ctrl, Alt and Shift: one is what programs use themselves."""
    return valid(combination) and (action != "anywhere" or len(split(combination)[0]) >= 2)


def sequence(combination: str) -> str:
    """Tk's name for it."""
    modifiers, key = split(combination)
    tk_key = _TK.get(key, key)
    if len(tk_key) == 1 and tk_key.isalpha():
        tk_key = tk_key.upper() if "Shift" in modifiers else tk_key.lower()
    names = {"Ctrl": "Control", "Alt": "Alt", "Shift": "Shift"}
    return "<" + "-".join([names[m] for m in modifiers] + (["KeyPress"] if tk_key.isdigit() else []) + [tk_key]) + ">"


def from_event(event) -> str:
    """The combination a key press is ("" while only Ctrl, Alt or Shift are down)."""
    key = event.keysym
    if key in ("Control_L", "Control_R", "Shift_L", "Shift_R", "Alt_L", "Alt_R", "Caps_Lock", "Win_L", "Win_R", "??"):
        return ""
    modifiers = [name for name, bit in (("Ctrl", 0x4), ("Alt", 0x20000), ("Shift", 0x1)) if event.state & bit]
    key = _SHOWN.get(key, key)
    return "+".join([*modifiers, key.upper() if len(key) == 1 else key])


def current(changed: dict[str, str]) -> dict[str, str]:
    """Every action's keys, with what the user changed ("" for none). Keys given to two go to the one they were given to."""
    out = {action: usual for action, (_, usual) in ACTIONS.items()}
    own = {a: k for a, k in changed.items() if a in ACTIONS and (not k or allowed(a, k))}
    for action in out:
        if action not in own and out[action] in own.values():
            out[action] = ""
    out.update(own)
    return out
