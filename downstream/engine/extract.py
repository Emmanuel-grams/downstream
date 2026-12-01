"""Extracting a finished archive (zip, tar, 7z or rar) into a folder beside it, and testing that it isn't damaged.

Each archive goes into a new folder named after it (never over an existing one). Entries that would land
outside that folder (`../`, absolute paths, and in tar files links pointing out or device files) are
skipped: Python's zip reader cleans names, and tar files go through its "data" filter. The space the
contents need is checked first. Every extracted file gets the archive's downloaded-from-the-internet
mark, as Windows Explorer does, so SmartScreen and Office's Protected View still apply to them.

7z and rar are read by the library Windows itself uses for them, in a process of its own (see libarchive.py). Archives with
a password, or in several parts, aren't opened.
"""

from __future__ import annotations

import datetime as _dt
import lzma
import os
import re
import shutil
import tarfile
import time
import zipfile
import zlib

from ..quarantine import read_mark
from . import libarchive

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
    if low.endswith((".7z", ".rar")) and libarchive.available():
        return "other"
    return None


def _in_parts(path: str) -> bool:
    return bool(re.search(r"\.part\d+\.rar$", path, re.I)) or os.path.exists(os.path.splitext(path)[0] + ".r00")


def _folder_name(name: str) -> str:
    low = name.lower()
    for suffix in (".zip", ".7z", ".rar", *sorted(_TAR_SUFFIXES, key=len, reverse=True)):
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
        raise ExtractError("It isn't an archive that can be extracted")
    parent = os.path.dirname(os.path.abspath(path))
    dest = _unique_dir(parent, _folder_name(os.path.basename(path)))
    mark = read_mark(path)
    times: list[tuple[str, float]] = []  # set last: writing the mark changes a file's modified time
    try:
        if kind == "zip":
            count, skipped = _zip(path, dest, times)
        elif kind == "tar":
            count, skipped = _tar(path, dest)
        else:
            count, skipped = _other(path, dest)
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
    if not hasattr(tarfile, "data_filter"):  # (Python before 3.11.4)
        raise ExtractError("Extracting tar files needs a newer Python")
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


def _other(path: str, dest: str) -> tuple[int, int]:
    if _in_parts(path):
        raise ExtractError("It's one of several parts, which can't be put together here")
    try:
        _check_space(os.path.dirname(dest), libarchive.run("look", path)["size"])
        os.makedirs(dest)
        try:
            room = max(0, shutil.disk_usage(dest).free - RESERVE)
        except OSError:
            room = 1 << 60
        out = libarchive.run("unpack", path, dest, str(room))
    except libarchive.Unreadable as e:
        raise ExtractError("It's protected with a password" if str(e) == "password" else f"It couldn't be extracted: {e}") from None
    return out["files"], out["skipped"]


# ---------------------------------------------------------------------------------------- testing

def test(path: str, stop=None) -> str:
    """What's wrong with an archive ("" if nothing is, or it can't be told: one with a password, say). Every file in it is
    read through and held against the check values it carries."""
    kind = archive_kind(path)
    stopped = stop.is_set if stop is not None else lambda: False
    try:
        if kind == "zip":
            with zipfile.ZipFile(path) as zf:
                for info in zf.infolist():
                    if info.flag_bits & 0x1 or info.is_dir():
                        continue
                    with zf.open(info) as f:
                        while f.read(1024 * 1024):
                            if stopped():
                                return ""
        elif kind == "tar":
            with tarfile.open(path) as tf:
                for m in tf:
                    f = tf.extractfile(m) if m.isfile() else None
                    while f is not None and f.read(1024 * 1024):
                        if stopped():
                            return ""
                while tf.fileobj.read(1024 * 1024):  # (to its very end, where the compressed stream's check value is)
                    pass
        elif kind == "other" and not _in_parts(path):
            try:
                libarchive.run("test", path, stop=stop)
            except libarchive.Unreadable as e:
                return "" if str(e) in ("password", "stopped") or "support" in str(e).lower() else str(e)
    except NotImplementedError:
        return ""  # a way of packing that isn't known here
    except (zipfile.BadZipFile, tarfile.TarError, EOFError, zlib.error, lzma.LZMAError, OSError, ValueError) as e:
        return str(getattr(e, "strerror", None) or e) or "it can't be read"
    return ""
