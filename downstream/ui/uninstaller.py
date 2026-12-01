"""Uninstalling, from Settings > Apps (or Downstream's own Settings): a question, and then it's done (see install.py)."""

from __future__ import annotations

from .. import APP_NAME, install, jumplist, winapi
from ..config import data_dir
from . import alone
from .widgets import MessageDialog, show_message


def run(quiet: bool = False) -> int:
    if not install.is_installed_copy():
        if not quiet:
            winapi.message_box("This copy of Downstream isn't an installed one, so there's nothing to uninstall.",
                               f"Uninstall {APP_NAME}")
        return 1
    settings = alone.settings_here()
    if quiet:
        return 0 if take_away(settings, False) else 1
    root, theme = alone.open_root(settings, "Downstream.Uninstall")
    try:
        question = MessageDialog(
            root, theme, f"Uninstall {APP_NAME}?",
            "It's removed from this Windows account, with its shortcuts and right-click options. Files you've "
            "downloaded stay where they are.", kind="warning", buttons=("Uninstall", "Cancel"), danger=True,
            checkbox="Also delete its settings, download list and saved logins (this can't be undone)")
        if question.show() != 0:
            return 2
        if not take_away(settings, question.check_var.get()):
            show_message(root, theme, f"{APP_NAME} is still open",
                         "Quit it (right-click its icon by the clock), then uninstall again.", "warning")
            return 1
        show_message(root, theme, f"{APP_NAME} is uninstalled", "Its last files go in a moment.", "info")
        return 0
    finally:
        root.destroy()


def take_away(settings, with_data: bool) -> bool:
    if not alone.open_copy_quits(settings):
        return False
    jumplist.clear()
    install.uninstall(data_dir() if with_data else None)
    return True
