"""The app's icon in the chosen colours, where Windows shows it: the notification area, shortcuts, the taskbar pin, and
Settings > Apps. (The window draws its own from the theme.) In the usual colours it's the program's own icon everywhere.

Windows takes the icon of a shortcut from a file, so one is made in the settings folder, named by its colours: a new name
is how Explorer notices that it's another picture.
"""

from __future__ import annotations

import logging
import os
import time
from pathlib import Path

from .. import install, shortcuts, winapi
from ..config import data_dir
from . import accents, logo

log = logging.getLogger(__name__)

SIZES = [16, 20, 24, 32, 40, 48, 64, 96, 128, 256]


def square(stops) -> str:
    """The legacy look's icon: the colour of its square (white stands on it)."""
    return accents.towards(stops[1], "#000000", lambda c: accents.contrast(c, "#ffffff") >= 3.4)


def folder() -> Path:
    return data_dir() / "icon"


def make(stops) -> Path:
    """The .ico file in these colours. (Made once; it takes a second, with pauses so the window isn't held up.)"""
    path = folder() / f"downstream-{'-'.join(c.lstrip('#') for c in stops)}.ico"
    if not path.is_file():
        data = logo.ico(SIZES, stops, pause=lambda: time.sleep(0.0015))
        path.parent.mkdir(parents=True, exist_ok=True)
        new = path.with_suffix(".new")
        new.write_bytes(data)
        os.replace(new, path)
    return path


def tidy(keep: str) -> None:
    """Earlier ones go."""
    try:
        for p in folder().glob("downstream-*.*"):
            if str(p) != keep:
                p.unlink()
        if not keep:
            folder().rmdir()
    except OSError:
        pass


def dress(path: str) -> int:
    """Give Downstream's shortcuts, its taskbar pin and its place in Settings > Apps this icon ("": the program's own).
    Returns how many changed. Only what starts this copy, and nothing where the settings are somewhere for trying things out."""
    if not winapi.IS_WINDOWS or os.environ.get("DOWNSTREAM_HOME"):
        return 0
    changed = 0
    for link in shortcuts.our_links():
        try:
            changed += shortcuts.set_icon(link, path or shortcuts.usual_icon())
        except OSError as e:
            log.info("The icon of %s stays as it is: %s", link.name, e)
    if install.is_installed_copy():
        changed += install.set_icon(path)
    if changed:
        winapi.icons_changed()
    return changed
