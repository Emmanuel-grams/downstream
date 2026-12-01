"""What was downloaded, for longer than it's in the list: name, address, folder, size and when.

A file for each month, encrypted for this Windows user. Nothing is kept while it's off, or while requests are private; what's
there can be exported, or cleared.
"""

from __future__ import annotations

import csv
import io
import json
import logging
import re
import threading
import time
import uuid
from pathlib import Path

from .config import atomic_write_json
from .winapi import protect_secret, unprotect_secret

log = logging.getLogger(__name__)

MOST = 5000  # in a month
KEYS = {"id": str, "name": str, "url": str, "folder": str, "size": int, "at": float, "category": str, "referer": str}


def _clean(e) -> dict | None:
    if not isinstance(e, dict) or not isinstance(e.get("name"), str) or not isinstance(e.get("at"), (int, float)):
        return None
    out = {}
    for key, kind in KEYS.items():
        value = e.get(key)
        if kind is float and isinstance(value, int):
            value = float(value)
        out[key] = value if isinstance(value, kind) and not isinstance(value, bool) else kind()
    out["id"] = out["id"] or uuid.uuid4().hex[:12]
    return out if 0 < out["at"] < 1e11 else None


class History:
    def __init__(self, folder: Path):
        self.folder = folder
        self.lock = threading.RLock()
        self._months: dict[str, list[dict]] = {}
        self.version = 0

    # ---- the files

    def _path(self, month: str) -> Path:
        return self.folder / f"{month}.json"

    def _month(self, month: str) -> list[dict]:
        if month not in self._months:
            entries: list = []
            try:
                with open(self._path(month), encoding="utf-8") as f:
                    entries = json.loads(unprotect_secret(json.load(f)["entries"]) or "[]")
            except FileNotFoundError:
                pass
            except (OSError, ValueError, KeyError, TypeError) as e:
                log.warning("A month of the history couldn't be read: %s", e)
            self._months[month] = [e for e in map(_clean, entries if isinstance(entries, list) else []) if e]
        return self._months[month]

    def _save(self, month: str) -> None:
        self.version += 1
        path = self._path(month)
        try:
            if self._months[month]:
                self.folder.mkdir(parents=True, exist_ok=True)
                atomic_write_json(path, {"entries": protect_secret(json.dumps(self._months[month]))})
            else:
                path.unlink(missing_ok=True)
        except OSError as e:
            log.warning("The history couldn't be saved: %s", e)

    def months(self) -> list[str]:
        """The newest first."""
        try:
            names = [p.stem for p in self.folder.iterdir() if p.suffix == ".json" and re.fullmatch(r"\d{4}-\d\d", p.stem)]
        except OSError:
            names = []
        return sorted({*names, *(m for m, entries in self._months.items() if entries)}, reverse=True)

    # ---- what's in it

    def add(self, task) -> None:
        at = task.completed_at or time.time()
        entry = {"id": uuid.uuid4().hex[:12], "name": task.filename, "url": task.url, "folder": task.folder, "size": task.size or 0,
                 "at": float(at), "category": task.category, "referer": task.referer}
        month = time.strftime("%Y-%m", time.localtime(at))
        with self.lock:
            entries = self._month(month)
            # (one that's downloaded again is there once, as the last time)
            entries[:] = [e for e in entries if (e["url"], e["name"], e["folder"]) != (entry["url"], entry["name"], entry["folder"])]
            entries.append(entry)
            del entries[:-MOST]
            self._save(month)

    def entries(self) -> list[dict]:
        """All of them, the newest first."""
        with self.lock:
            return sorted((e for m in self.months() for e in self._month(m)), key=lambda e: e["at"], reverse=True)

    def remove(self, ids: set[str]) -> None:
        with self.lock:
            for month in self.months():
                entries = self._month(month)
                left = [e for e in entries if e["id"] not in ids]
                if len(left) != len(entries):
                    entries[:] = left
                    self._save(month)

    def clear(self) -> None:
        with self.lock:
            for month in self.months():
                self._months[month] = []
                self._save(month)
            self._months.clear()
            try:
                self.folder.rmdir()
            except OSError:
                pass


def search(entries: list[dict], text: str) -> list[dict]:
    words = text.casefold().split()
    return [e for e in entries if all(w in f"{e['name']}\n{e['url']}\n{e['folder']}".casefold() for w in words)]


def as_csv(entries: list[dict]) -> str:
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(["Name", "Address", "Folder", "Bytes", "Finished", "Category"])
    for e in entries:
        row = [e["name"], e["url"], e["folder"], e["size"], time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(e["at"])), e["category"]]
        # (a name that starts like this would be a formula in a spreadsheet)
        w.writerow([f"'{v}" if isinstance(v, str) and v[:1] in "=+-@\t\r" and v else v for v in row])
    return out.getvalue()
