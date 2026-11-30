"""Extracting a finished zip or tar archive into a folder beside it.

Each archive goes into a new folder named after it (never over an existing one). Entries that would land
outside that folder (`../`, absolute paths, and in tar files links pointing out or device files) are
skipped: Python's zip reader cleans names, and tar files go through its "data" filter. The space the
contents need is checked first. Every extracted file gets the archive's downloaded-from-the-internet
mark, as Windows Explorer does, so SmartScreen and Office's Protected View still apply to them.
Password-protected zips aren't opened (they need 7-Zip, which isn't part of Downstream yet).
"""

from __future__ import annotations

import datetime as _dt
import os
import shutil
import tarfile
import time
import zipfile

from ..quarantine import read_mark

_TAR_SUFFIXES = (".tar", ".tar.gz", ".tgz", ".tar.bz2", ".tbz2", ".tbz", ".tar.xz", ".txz")
MAX_ENTRIES = 200_000
RESERVE = 256 * 1024 ** 2  # free space left after extracting, as for downloads


class ExtractError(Exception):
    pass


def archive_kind(name: str) -> str | None:
    low = name.lower()
    if low.endswith(".zip"):
        return "zip"
    if low.endswith(_TAR_SUFFIXES):
        return "tar"
    return None


def _folder_name(name: str) -> str:
    low = name.lower()
    for suffix in (".zip", *sorted(_TAR_SUFFIXES, key=len, reverse=True)):
        if low.endswith(suffix):
            return name[: -len(suffix)] or "extracted"
    return name


def _unique_dir(parent: str, name: str) -> str:
    candidate, i = os.path.join(parent, name), 1
    while os.path.exists(candidate):
        candidate = os.path.join(parent, f"{name} ({i})")
        i += 1
    return candidate


def _inside(root: str, path: str) -> bool:
    root, path = os.path.normcase(os.path.abspath(root)), os.path.normcase(os.path.abspath(path))
    return path == root or path.startswith(root + os.sep)


def _check_space(parent: str, needed: int) -> None:
    try:
        free = shutil.disk_usage(parent).free
    except OSError:
        return
    if needed + RESERVE > free:
        from ..util import human_size

        raise ExtractError(f"Not enough disk space to extract it: it needs {human_size(needed)}, "
                           f"{human_size(free)} is free")


def extract(path: str, delete: bool = False) -> tuple[str, int, int]:
    """Extract an archive into a new folder beside it. Returns (the folder, files extracted, entries skipped
    as unsafe). ExtractError if it can't be done; nothing is left half-made then, unless the disk failed."""
    kind = archive_kind(path)
    if kind is None:
        raise ExtractError("It isn't a zip or tar archive")
    parent = os.path.dirname(os.path.abspath(path))
    dest = _unique_dir(parent, _folder_name(os.path.basename(path)))
    mark = read_mark(path)
    times: list[tuple[str, float]] = []  # set last: writing the mark changes a file's modified time
    try:
        if kind == "zip":
            count, skipped = _zip(path, dest, times)
        else:
            count, skipped = _tar(path, dest)
    except ExtractError:
        shutil.rmtree(dest, ignore_errors=True)
        raise
    except (OSError, zipfile.BadZipFile, tarfile.TarError, EOFError, ValueError) as e:
        shutil.rmtree(dest, ignore_errors=True)
        raise ExtractError(f"It couldn't be extracted: {getattr(e, 'strerror', None) or e}") from e
    if mark:
        for folder, _, files in os.walk(dest):
            for name in files:
                file = os.path.join(folder, name)
                try:
                    stamp = os.stat(file).st_mtime  # (tar sets the dates itself)
                    with open(file + ":Zone.Identifier", "w", encoding="utf-8", newline="\r\n") as f:
                        f.write(mark)
                    os.utime(file, (stamp, stamp))
                except OSError:
                    pass
    for file, when in times:
        try:
            os.utime(file, (when, when))
        except OSError:
            pass
    if delete:
        try:
            os.remove(path)
        except OSError:
            pass
    return dest, count, skipped


def _zip(path: str, dest: str, times: list[tuple[str, float]]) -> tuple[int, int]:
    with zipfile.ZipFile(path) as zf:
        infos = zf.infolist()
        if len(infos) > MAX_ENTRIES:
            raise ExtractError(f"It holds more than {MAX_ENTRIES:,} entries")
        if any(i.flag_bits & 0x1 for i in infos):
            raise ExtractError("It's protected with a password")
        _check_space(os.path.dirname(dest), sum(i.file_size for i in infos))
        os.makedirs(dest)
        count = skipped = 0
        for info in infos:
            target = os.path.join(dest, *[p for p in info.filename.replace("\\", "/").split("/") if p not in ("", ".")])
            if ".." in info.filename.replace("\\", "/").split("/") or not _inside(dest, target):
                skipped += 1
                continue
            written = zf.extract(info, dest)  # (zipfile cleans the name too)
            if not info.is_dir():
                count += 1
                try:
                    times.append((written, time.mktime(_dt.datetime(*info.date_time).timetuple())))
                except (OverflowError, ValueError):
                    pass
    return count, skipped


def _tar(path: str, dest: str) -> tuple[int, int]:
    with tarfile.open(path) as tf:
        members, safe, skipped = tf.getmembers(), [], 0
        if len(members) > MAX_ENTRIES:
            raise ExtractError(f"It holds more than {MAX_ENTRIES:,} entries")
        for m in members:
            if not (m.isfile() or m.isdir()):
                skipped += 1  # links above all: what's written through one can land outside the folder
                continue
            try:
                safe.append(tarfile.data_filter(m, dest))
            except tarfile.FilterError:
                skipped += 1
        _check_space(os.path.dirname(dest), sum(m.size for m in safe if m.isfile()))
        os.makedirs(dest)
        tf.extractall(dest, members=safe, filter="data")
    return sum(1 for m in safe if m.isfile()), skipped
