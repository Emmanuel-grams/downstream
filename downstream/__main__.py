"""Entry point: python -m downstream [URL ...] [--minimized]"""

from __future__ import annotations

import argparse
import logging
import logging.handlers
import sys

from . import APP_NAME, VERSION, updates
from .config import Settings, data_dir
from .engine import DownloadManager
from .integration.pairing import load_or_create_key
from .integration.server import call_running_instance, find_running_instance


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="downstream", description=f"{APP_NAME} download manager")
    parser.add_argument("urls", nargs="*", help="links to add")
    parser.add_argument("--minimized", action="store_true", help="start minimized")
    parser.add_argument("--version", action="version", version=f"{APP_NAME} {VERSION}")
    # Given by the copy that installed an update (see updates.py): wait for it to quit, then take over.
    parser.add_argument("--after-update", type=int, default=0, help=argparse.SUPPRESS)
    parser.add_argument("--updated-from", default="", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)

    home = data_dir()
    handler = logging.handlers.RotatingFileHandler(home / "downstream.log", maxBytes=1_000_000, backupCount=2,
                                                   encoding="utf-8")
    logging.basicConfig(level=logging.INFO, handlers=[handler],
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    if args.after_update:
        updates.after_update(args.after_update)
        logging.getLogger(__name__).info("Updated from %s", args.updated_from or "an earlier version")
    updates.tidy()  # what an update leaves beside the exe

    settings_path = home / "settings.json"
    settings = Settings.load(settings_path)
    key = load_or_create_key(home)

    # Only one copy runs: hand our links (or a "show yourself") to the one already open, once it
    # has proved it's really ours.
    if find_running_instance(settings.server_port, key):
        if args.urls:
            call_running_instance(settings.server_port, "/add",
                                  {"items": [{"url": u} for u in args.urls], "batch": len(args.urls) > 1}, key=key)
        else:
            call_running_instance(settings.server_port, "/show", {}, key=key)
        return 0

    reset = settings.reset_on_startup()
    if reset:
        logging.getLogger(__name__).info("Turned back on at startup: %s", ", ".join(reset))
        try:
            settings.save(settings_path)
        except OSError:
            pass

    manager = DownloadManager(settings, home / "downloads.json")
    manager.load()
    manager.start()
    logging.getLogger(__name__).info("%s %s started with %d downloads", APP_NAME, VERSION, len(manager.tasks))

    from .ui.main_window import run

    try:
        run(settings, settings_path, manager, start_minimized=args.minimized, initial_urls=args.urls, key=key,
            updated_from=args.updated_from if args.after_update else "")
    except Exception:
        logging.getLogger(__name__).exception("Fatal error")
        manager.close()
        raise
    return 0


if __name__ == "__main__":
    sys.exit(main())
