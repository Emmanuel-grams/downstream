"""Backups of the settings and the download list, in one file.

Two kinds. One is for this Windows account only: everything, logins and cookies too, encrypted by Windows so that only this
account can read it (or could have made it). The other is for another PC, as plain text: without logins, cookies, passwords,
or anything about this PC (its folders, its window, its proxy), and nothing in it can make a program run.
"""

from __future__ import annotations

import json
import os
import time
from dataclasses import asdict, fields
from pathlib import Path

from . import VERSION
from .config import Settings, atomic_write_json, portable
from .engine.task import DownloadTask, Status
from .util import sanitize_filename
from .winapi import IS_WINDOWS, protect_secret, unprotect_secret

KIND = "downstream_backup"
MAX_BYTES = 64 * 1024 ** 2

# What another PC isn't given: secrets, what's about this PC, and what decides how safe it is.
PRIVATE = {"site_logins", "aria2_salt", "aria2_enabled", "proxy", "proxy_mode", "hide_with", "vpn_adapter", "download_dir",
           "geometry", "drop_at", "launch_at_startup", "server_port", "update_checked", "update_seen", "tray_hint_shown", "guard_local",
           "https_first", "mark_source", "encrypt_names", "private_requests", "browser_integration", "on_queue_complete",
           "sound_done", "sound_failed", "keep_history", "feeds", "watch_folder", "watch_dir", "icon_file", "user_agent", "settings_version"}
TASK_KEYS = ("url", "filename", "category", "queue", "connections", "speed_limit", "checksum_type", "checksum_value",
             "sequential", "mirrors", "quality", "referer", "size", "created", "completed_at", "priority", "tags", "note")


class BackupError(Exception):
    pass


def make(manager, account: bool) -> dict:
    """account: for this Windows account only."""
    with manager.lock:
        tasks = list(manager.tasks)
    out = {KIND: 1, "version": VERSION, "made": time.time(), "downloads": len(tasks), "kind": "account" if account else "portable"}
    if account:
        data = {"settings": asdict(manager.settings), "tasks": [t.to_dict() for t in tasks]}
        secret = protect_secret(json.dumps(data))
        if IS_WINDOWS and not secret.startswith("dpapi:"):
            raise BackupError("Windows couldn't encrypt it")
        return {**out, "data": secret}
    s = manager.settings
    settings = {k: v for k, v in asdict(s).items() if k not in PRIVATE}
    settings["categories"] = [{**c, "folder": "" if os.path.isabs(os.path.expandvars(c["folder"])) else c["folder"]} for c in s.categories]
    settings["site_rules"] = [{**r, "folder": ""} for r in s.site_rules]
    entries = []
    for t in tasks:
        entry = {k: getattr(t, k) for k in TASK_KEYS}
        try:
            inside = os.path.relpath(t.folder, s.download_dir)
        except ValueError:
            inside = ".."
        entry["in"] = "" if inside == "." or inside.startswith("..") else inside
        entry["done"] = t.status == Status.COMPLETED
        entries.append(entry)
    return {**out, "settings": settings, "tasks": entries}


def save(path: str | Path, manager, account: bool) -> None:
    atomic_write_json(Path(path), make(manager, account))


def read(path: str | Path) -> dict:
    """A backup's contents: {"kind", "version", "made", "settings", "tasks"}."""
    try:
        if os.path.getsize(path) > MAX_BYTES:
            raise BackupError("That file is too large to be a backup")
        with open(path, encoding="utf-8-sig") as f:
            data = json.load(f)
    except OSError as e:
        raise BackupError(f"It can't be read: {e.strerror or e}") from e
    except (ValueError, RecursionError):
        raise BackupError("That isn't a backup made by Downstream") from None
    if not isinstance(data, dict) or data.get(KIND) != 1 or data.get("kind") not in ("account", "portable"):
        raise BackupError("That isn't a backup made by Downstream")
    if data["kind"] == "account":
        secret = data.get("data")
        plain = ""
        if isinstance(secret, str) and (secret.startswith("dpapi:") or not IS_WINDOWS):
            plain = unprotect_secret(secret)
        if not plain:
            raise BackupError("That backup is for another Windows account: only the account that made it can read it")
        try:
            inside = json.loads(plain)
        except ValueError:
            raise BackupError("That backup is damaged") from None
        data = {**data, "settings": inside.get("settings"), "tasks": inside.get("tasks")}
    if not isinstance(data.get("settings"), dict) or not isinstance(data.get("tasks"), list):
        raise BackupError("That backup is damaged")
    made = data.get("made")
    data["made"] = float(made) if isinstance(made, (int, float)) and not isinstance(made, bool) and 0 < made < 1e11 else 0.0
    return data


def settings_from(data: dict, now: Settings) -> Settings:
    """The settings, with the backup's put on top of them."""
    s = now.copy()
    for f in fields(Settings):
        if f.name not in data["settings"] or (data["kind"] == "portable" and f.name in PRIVATE):
            continue
        value, usual = data["settings"][f.name], getattr(s, f.name)
        if isinstance(usual, bool) != isinstance(value, bool):
            continue
        if isinstance(usual, float) and isinstance(value, int):
            value = float(value)
        if isinstance(value, type(usual)):
            setattr(s, f.name, value)
    if data["kind"] == "portable":
        for r in s.site_rules:
            if isinstance(r, dict):
                r["folder"] = ""
        s.categories = [c for c in s.categories if isinstance(c, dict)]
        for c in s.categories:
            folder = c.get("folder")
            if not isinstance(folder, str) or os.path.isabs(os.path.expandvars(folder)) or ".." in folder or ":" in folder:
                c["folder"] = ""
    s.geometry = now.geometry if data["kind"] == "portable" else s.geometry
    s.validate()
    return s


def tasks_from(data: dict, manager) -> list[DownloadTask]:
    """Its downloads that aren't in the list: the unfinished ones paused."""
    with manager.lock:
        there = {(t.url, t.filename) for t in manager.tasks}
        ids = {t.id for t in manager.tasks}
    out = []
    for item in data["tasks"]:
        try:
            if data["kind"] == "account":
                t = DownloadTask.from_dict(item)
            else:
                t = _portable_task(item, manager)
        except (KeyError, TypeError, ValueError, AttributeError):
            continue
        if t is None or (t.url, t.filename) in there:
            continue
        there.add((t.url, t.filename))
        if t.id in ids:
            t.id = type(t)(t.url, t.folder, t.filename).id
        ids.add(t.id)
        if t.status != Status.COMPLETED:
            t.status, t.start_at = Status.PAUSED, 0.0
        t.manager = manager
        t.log("Restored from a backup")
        out.append(t)
    return out


def _portable_task(item: dict, manager) -> DownloadTask | None:
    url = item["url"]
    if not isinstance(url, str) or not url.lower().startswith(("http://", "https://", "ftp://", "ftps://", "sftp://")):
        return None
    inside = item.get("in") if isinstance(item.get("in"), str) else ""
    parts = [sanitize_filename(p) for p in inside.replace("\\", "/").split("/") if p not in ("", ".", "..")]
    t = DownloadTask(url, os.path.join(manager.settings.download_dir, *parts), sanitize_filename(str(item["filename"])))
    plain = {"category": str, "queue": str, "connections": int, "speed_limit": int, "checksum_type": str, "checksum_value": str,
             "sequential": bool, "quality": int, "referer": str, "priority": int, "note": str, "created": (int, float), "completed_at": (int, float)}
    for key, kind in plain.items():
        value = item.get(key)
        if isinstance(value, kind) and (kind is bool or not isinstance(value, bool)):
            setattr(t, key, value)
    if isinstance(item.get("mirrors"), list):
        t.mirrors = [m for m in item["mirrors"] if isinstance(m, str)][:50]
    if isinstance(item.get("size"), int) and not isinstance(item["size"], bool) and item["size"] >= 0:
        t.size = item["size"]
    if isinstance(item.get("tags"), list):
        t.tags = [x for x in item["tags"] if isinstance(x, str)]
    t.sane()
    t.set_speed_limit(t.speed_limit)
    t.name_locked = True
    if item.get("done") is True:
        t.status, t.file_complete = Status.COMPLETED, True
        t.downloaded = t.size or 0
    else:
        t.status, t.size = Status.PAUSED, None
    return t


__all__ = ["BackupError", "make", "portable", "read", "save", "settings_from", "tasks_from"]
