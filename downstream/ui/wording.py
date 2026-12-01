"""The windows' texts in the chosen language, where the code has them in plain English.

Every text a label, a button or a canvas shows passes one place in Tkinter on its way to Tk: that's where it's looked up (i18n.auto).
The code keeps the English, and so do the variables behind lists to choose from (a list shows its choices in the language; the
variable it was given has the English one). What's in the downloads' list is never looked up: those are names of files.

With English, nothing here is in the way.
"""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk

from .. import i18n

N_ = i18n.N_
# Words that are put into sentences, for tools/strings.py to find.
WORDS = (N_("today"), N_("yesterday"), N_("tomorrow"), N_("this month"), N_("started"), N_("stopped"), N_("add"), N_("remove"),
         N_("downloading"), N_("connections"), N_("just now"))

_installed = False
_OPTIONS = ("text", "label", "title")


def install() -> None:
    """(Once; it does nothing while the language is English.)"""
    global _installed
    if _installed:
        return
    _installed = True
    options = tk.Misc._options

    def translated(self, cnf, kw=None):
        if i18n.translating():
            both = tk._cnfmerge((cnf, kw)) if kw else tk._cnfmerge(cnf)
            if any(isinstance(both.get(o), str) for o in _OPTIONS):
                cnf, kw = {k: i18n.auto(v) if k in _OPTIONS and isinstance(v, str) else v for k, v in both.items()}, None
        return options(self, cnf, kw)

    tk.Misc._options = translated
    insert = ttk.Treeview.insert

    def inserted(self, parent, index, iid=None, **kw):
        if i18n.translating() and getattr(self, "said", False) and "values" in kw:  # (a list of ours, not of files)
            kw["values"] = [i18n.auto(v) if isinstance(v, str) else v for v in kw["values"]]
        return insert(self, parent, index, iid, **kw)

    ttk.Treeview.insert = inserted
    for cls, name in ((ttk.Treeview, "heading"), (ttk.Notebook, "add"), (ttk.Notebook, "tab")):
        _wrap(cls, name)
    _comboboxes()


def _wrap(cls, name: str) -> None:
    plain = getattr(cls, name)

    def method(self, *args, **kw):
        if i18n.translating() and isinstance(kw.get("text"), str):
            kw["text"] = i18n.auto(kw["text"])
        return plain(self, *args, **kw)

    setattr(cls, name, method)


def _comboboxes() -> None:
    cls = ttk.Combobox
    init, configure, get, put = cls.__init__, cls.configure, cls.get, cls.set

    def made(self, master=None, **kw):
        self._said = None
        if not i18n.translating():
            init(self, master, **kw)
            return
        variable = kw.pop("textvariable", None)
        self._own = variable if isinstance(variable, tk.Variable) else tk.StringVar(master)
        self._said = tk.StringVar(master, i18n.auto(str(self._own.get())))
        self._meant: dict[str, str] = {}
        values = kw.pop("values", ())
        init(self, master, textvariable=self._said, **kw)
        configure(self, values=_shown(self, values))
        busy = [False]

        def outward(*_):  # the code's variable was set: show it
            if not busy[0]:
                busy[0] = True
                try:
                    self._said.set(i18n.auto(str(self._own.get())))
                finally:
                    busy[0] = False

        def inward(*_):  # something was chosen, or typed
            if not busy[0]:
                busy[0] = True
                try:
                    said = self._said.get()
                    self._own.set(self._meant.get(said, said))
                finally:
                    busy[0] = False

        token = self._own.trace_add("write", outward)
        self._said.trace_add("write", inward)

        def gone(event, own=self._own):
            if event.widget is self:
                try:
                    own.trace_remove("write", token)
                except tk.TclError:
                    pass

        self.bind("<Destroy>", gone, add="+")

    def configured(self, cnf=None, **kw):
        if getattr(self, "_said", None) is not None and "values" in kw:
            kw["values"] = _shown(self, kw["values"])
        return configure(self, cnf, **kw)

    def got(self):
        said = get(self)
        return self._meant.get(said, said) if getattr(self, "_said", None) is not None else said

    def set_(self, value):
        if getattr(self, "_said", None) is not None:
            self._own.set(value)
        else:
            put(self, value)

    cls.__init__, cls.configure, cls.config, cls.get, cls.set = made, configured, configured, got, set_
    cls.__setitem__ = lambda self, key, value: configured(self, **{key: value})


def _shown(box, values) -> list[str]:
    values = box.tk.splitlist(values) if isinstance(values, str) else values
    out = []
    for v in values:
        said = i18n.auto(str(v))
        box._meant[said] = str(v)
        out.append(said)
    return out
