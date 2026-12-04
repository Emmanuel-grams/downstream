"""A dialog on its own, without Downstream's window: for Setup and the uninstaller."""

from __future__ import annotations

import time
import tkinter as tk

from .. import APP_NAME, winapi
from ..config import Settings, data_dir
from ..integration.pairing import load_or_create_key
from ..integration.server import call_running_instance, find_running_instance
from . import access
from .theme import Theme

QUIT_PATIENCE = 90.0  # seconds for the Downstream that's open to quit: it may have something to ask first


def open_root(settings: Settings, app_id: str) -> tuple[tk.Tk, Theme]:
    """A root window that stays hidden. (Its dialogs don't belong to it: they'd be hidden with it.)"""
    winapi.enable_dpi_awareness()
    winapi.set_app_user_model_id(app_id)
    root = tk.Tk(className=APP_NAME)
    root.withdraw()
    root._ds_alone = True
    shown = winapi.shown_theme(settings.theme)
    theme = Theme(root, shown, settings.look, shade=settings.dark_shade)
    theme.switch(shown, settings.look, access.from_settings(settings, theme.dpi_scale))
    if theme.modern_layout:
        from .modern import logo_image

        root._app_icons = tuple(logo_image(root, size) for size in (48, 32, 16))
    else:
        from .images import app_icon

        root._app_icons = (app_icon(root, theme.px(32), theme.c["accent"]), app_icon(root, 16, theme.c["accent"]))
    root.iconphoto(True, *root._app_icons)
    return root, theme


def open_copy_quits(settings: Settings) -> bool:
    """Have the Downstream that's open quit, if one is (it asks first if a download would be lost). False if it's
    still there."""
    key = load_or_create_key(data_dir())
    if not find_running_instance(settings.server_port, key):
        return True
    call_running_instance(settings.server_port, "/command", {"command": "quit"}, key=key)
    until = time.monotonic() + QUIT_PATIENCE
    while find_running_instance(settings.server_port, key):
        if time.monotonic() > until:
            return False
        time.sleep(0.5)
    time.sleep(1.0)  # (it lets go of its files)
    return True


def settings_here() -> Settings:
    return Settings.load(data_dir() / "settings.json")

