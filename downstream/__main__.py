"""Entry point: python -m downstream [URL ...] [--minimized]"""

from __future__ import annotations

import argparse
import logging
import logging.handlers
import os
import sys
import threading
from pathlib import Path

from . import APP_NAME, VERSION, commands, install, updates, winapi
from .config import Settings, data_dir
from .engine import DownloadManager, sftp
from .integration.pairing import load_or_create_key
from .integration.server import call_running_instance, find_running_instance


def self_check() -> int:
    """Whether this copy has all it needs (run on a new one before it takes the old one's place)."""
    import ctypes
    import ssl
    import tkinter

    ssl.create_default_context()
    ctypes.c_int()
    tkinter.Tcl().eval("info patchlevel")
    from . import ui  # noqa: F401
    from .ui import theme

    # Modernized's type and its licence, which has to go wherever the type does
    return 0 if all((theme.type_folder() / name).is_file() for name in (*theme.TYPE_FILES, "OFL.txt")) else 1


def _command(args) -> dict | None:
    """What another start of Downstream is asked to do (see integration/server.py)."""
    for name in ("add", "pause_all", "resume_all"):
        if getattr(args, name):
            return {"command": name}
    for name in ("hash", "links"):
        path = getattr(args, name)
        if path:
            return {"command": name, "path": os.path.abspath(path)}
    for name in ("start_queue", "stop_queue"):
        if getattr(args, name) is not None:
            return {"command": name, "path": getattr(args, name)[:100]}
    return None


class _Parser(argparse.ArgumentParser):
    """Downstream has no console of its own: what it would print is shown in a message."""

    def _print_message(self, message, file=None):
        if message and (file or sys.stderr) is None:
            winapi.message_box(message, APP_NAME)
        else:
            super()._print_message(message, file)

    def error(self, message):
        if sys.stderr is None:
            winapi.message_box(message[:1].upper() + message[1:], APP_NAME)
            sys.exit(2)
        super().error(message)


def _setup(quiet: bool, at: str = "") -> int:
    if install.carried() is None:
        if not quiet:
            winapi.message_box("This is the portable Downstream. To install it, use Downstream-Setup.exe.",
                               f"Install {APP_NAME}")
        return 1
    if not quiet:
        from .ui.installer import run

        return run(at)
    if at and install.why_not(at):
        return 5
    there = install.installed_version()
    if there and there > updates.parse_version(VERSION):
        return 3
    settings = Settings.load(data_dir() / "settings.json")
    if find_running_instance(settings.server_port, load_or_create_key(data_dir())):
        return 4  # (it's open)
    try:
        install.install(install.chosen() if there else None, to=Path(at) if at else None)
    except install.InstallError:
        return 1
    return 0


def _install_update(args) -> int:
    """The new version of an installed copy: take the old one's place once it has quit, and start (see install.py)."""
    handler = logging.handlers.RotatingFileHandler(data_dir() / "downstream.log", maxBytes=1_000_000, backupCount=2,
                                                   encoding="utf-8")
    logging.basicConfig(level=logging.INFO, handlers=[handler],
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    log = logging.getLogger(__name__)
    if args.at:
        install.use(Path(args.at))
    updates.after_update(args.after_update)
    extra = ["--after-update", str(os.getpid()), "--updated-from", args.updated_from]
    try:
        program = install.finish_update()
        log.info("Installed version %s", VERSION)
    except install.InstallError as e:
        log.error("Updating: %s", e)
        winapi.message_box(f"The update couldn't be installed. {e}", f"{APP_NAME} update")
        program, extra = install.program(), []
        if not program.is_file():
            return 1
    try:
        install.start(program, *extra)
    except install.InstallError as e:
        winapi.message_box(str(e), APP_NAME)
        return 1
    return 0


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else list(argv)
    if os.environ.get(sftp.ASK_ENV):  # started by ssh.exe, to be asked for a password
        return sftp.answer(argv)
    if argv[:1] == ["--pipe"] and len(argv) == 3 and os.environ.get(sftp.PIPE_ENV):  # or to go through a proxy
        return sftp.pipe(argv[1], argv[2])
    if argv[:1] == ["--pictures"]:  # to read pictures, where that can't take Downstream with it (see pictures.py)
        from . import pictures

        winapi.protect_dll_loading()
        return pictures.main()
    if argv[:1] == ["--unpack"] and len(argv) >= 4:  # to read an archive, where that can't take Downstream with it
        from .engine import libarchive

        winapi.protect_dll_loading()
        return libarchive.main(argv[1:])
    parser = _Parser(prog="Downstream", description=f"{APP_NAME} download manager")
    parser.add_argument("urls", nargs="*", help="links to add")
    parser.add_argument("--minimized", action="store_true", help="start minimized")
    parser.add_argument("--add", action="store_true", help="open the Add window")
    parser.add_argument("--pause-all", action="store_true", help="pause every download")
    parser.add_argument("--resume-all", action="store_true", help="resume every download")
    parser.add_argument("--start-queue", nargs="?", const="", metavar="NAME", help="start a queue (the main one, without a name)")
    parser.add_argument("--stop-queue", nargs="?", const="", metavar="NAME", help="stop a queue")
    parser.add_argument("--hash", metavar="FILE", help="check a file's MD5 and SHA-256")
    parser.add_argument("--links", metavar="FILE", help="add the links in a file")
    parser.add_argument("--install", action="store_true", help="install for this Windows account")
    parser.add_argument("--uninstall", action="store_true", help="uninstall")
    parser.add_argument("--quiet", action="store_true", help="with --install or --uninstall: ask nothing")
    parser.add_argument("--self-check", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--install-update", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--at", default="", metavar="FOLDER", help="with --install: the folder to install in")
    parser.add_argument("--moved-from", default="", help=argparse.SUPPRESS)
    parser.add_argument("--version", action="version", version=f"{APP_NAME} {VERSION}")
    # Given by the copy that installed an update (see updates.py): wait for it to quit, then take over.
    parser.add_argument("--after-update", type=int, default=0, help=argparse.SUPPRESS)
    parser.add_argument("--updated-from", default="", help=argparse.SUPPRESS)
    if argv[:1] == ["--link"]:  # a downstream:// link, from a web page: nothing in it may count as an option
        url = install.parse_link(argv[1]) if len(argv) == 2 else ""
        argv = [url] if url else ["--show"]
    parser.add_argument("--show", action="store_true", help=argparse.SUPPRESS)
    commands.add_arguments(parser)
    args = parser.parse_args(argv)
    options, wrong = commands.given(args)
    if wrong:
        parser.error(wrong)

    winapi.protect_dll_loading()
    if args.self_check:
        return self_check()
    if args.uninstall:
        from .ui.uninstaller import run as uninstall

        return uninstall(args.quiet)
    if args.install_update:
        return _install_update(args)
    if args.install or install.carried() is not None:  # (Setup only ever installs)
        return _setup(args.quiet, args.at)
    home = data_dir()
    handler = logging.handlers.RotatingFileHandler(home / "downstream.log", maxBytes=1_000_000, backupCount=2,
                                                   encoding="utf-8")
    logging.basicConfig(level=logging.INFO, handlers=[handler],
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    if args.after_update:
        updates.after_update(args.after_update)
        logging.getLogger(__name__).info("Updated from %s", args.updated_from or "an earlier version")
    updates.tidy()  # what an update leaves beside the exe
    if install.is_installed_copy():
        threading.Thread(target=install.tidy, daemon=True, name="ds-install-tidy").start()
        if args.moved_from:
            threading.Thread(target=install.remove_old, args=(Path(args.moved_from),), daemon=True,
                             name="ds-install-moved").start()

    settings_path = home / "settings.json"
    settings = Settings.load(settings_path)
    # Starting with Windows is as Windows has it: Setup may have turned it on, or Task Manager off.
    settings.launch_at_startup = winapi.launches_at_startup()
    key = load_or_create_key(home)

    # Only one copy runs: hand our links (or a "show yourself") to the one already open, once it
    # has proved it's really ours.
    command = _command(args)
    if find_running_instance(settings.server_port, key):
        if command:
            call_running_instance(settings.server_port, "/command", command, key=key)
        elif args.urls:
            call_running_instance(settings.server_port, "/add", {"items": [{"url": u} for u in args.urls], "batch": len(args.urls) > 1,
                                                                 **({"options": options} if options else {})}, key=key)
        else:
            call_running_instance(settings.server_port, "/show", {}, key=key)
        return 0

    if command and command["command"] in ("pause_all", "stop_queue"):
        return 0  # (nothing is running)
    manager = DownloadManager(settings, home / "downloads.json")
    manager.load()
    waiting = manager.hold_queues()
    manager.start()
    logging.getLogger(__name__).info("%s %s started with %d downloads", APP_NAME, VERSION, len(manager.tasks))

    from .ui.main_window import run

    try:
        run(settings, settings_path, manager, start_minimized=args.minimized, initial_urls=args.urls, key=key,
            updated_from=args.updated_from if args.after_update else "", command=command, waiting=waiting,
            options=options)
    except Exception:
        logging.getLogger(__name__).exception("Fatal error")
        manager.close()
        raise
    return 0


if __name__ == "__main__":
    sys.exit(main())
