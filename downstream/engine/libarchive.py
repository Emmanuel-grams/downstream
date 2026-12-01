"""Reading 7z and rar archives with the library Windows itself uses for them (archiveint.dll, which is libarchive).

It's native code reading whatever came from the internet, so it runs in a process of its own (run(): Downstream's own program
with --unpack), which can't take Downstream with it. The names in an archive are only ever used here, cleaned: nothing lands
outside the folder that's given, and links aren't made.
"""

from __future__ import annotations

import ctypes
import json
import os
import re
import subprocess
import sys
import tempfile

MAX_ENTRIES = 200_000
_FILE, _DIR = 0o100000, 0o040000
_BLOCK = 256 * 1024
_RESERVED = re.compile(r"(?i)(con|prn|aux|nul|com[0-9¹²³]|lpt[0-9¹²³])(\..*)?$")


class Unreadable(Exception):
    pass


def library_path() -> str:
    path = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "archiveint.dll")
    return path if os.name == "nt" and os.path.isfile(path) else ""


def available() -> bool:
    return bool(library_path())


def clean(name: str) -> str | None:
    """Where in the folder an entry goes ("" for the folder itself; None if it would be somewhere else)."""
    name = name.replace("\\", "/")
    if name.startswith("/") or re.match(r"[A-Za-z]:", name):
        return None
    parts = [p for p in name.split("/") if p not in ("", ".")]
    if ".." in parts:
        return None
    out = []
    for p in parts:
        p = re.sub(r'[\x00-\x1f<>:"|?*]', "_", p).rstrip(". ")
        if not p:
            return None
        out.append("_" + p if _RESERVED.match(p) else p)
    return os.path.join(*out) if out else ""


def _library():
    lib = ctypes.CDLL(library_path())
    p = ctypes.c_void_p
    for name, result, args in (
            ("archive_read_new", p, []), ("archive_read_free", ctypes.c_int, [p]), ("archive_read_support_filter_all", ctypes.c_int, [p]),
            ("archive_read_support_format_7zip", ctypes.c_int, [p]), ("archive_read_support_format_rar", ctypes.c_int, [p]),
            ("archive_read_support_format_rar5", ctypes.c_int, [p]),
            ("archive_read_open_filename_w", ctypes.c_int, [p, ctypes.c_wchar_p, ctypes.c_size_t]),
            ("archive_read_next_header", ctypes.c_int, [p, ctypes.POINTER(p)]),
            ("archive_read_data", ctypes.c_ssize_t, [p, p, ctypes.c_size_t]), ("archive_error_string", ctypes.c_char_p, [p]),
            ("archive_entry_pathname_w", ctypes.c_wchar_p, [p]), ("archive_entry_pathname_utf8", ctypes.c_char_p, [p]),
            ("archive_entry_size", ctypes.c_int64, [p]), ("archive_entry_filetype", ctypes.c_ushort, [p]),
            ("archive_entry_mtime", ctypes.c_int64, [p]), ("archive_entry_mtime_is_set", ctypes.c_int, [p]),
            ("archive_entry_is_encrypted", ctypes.c_int, [p]), ("archive_entry_hardlink_w", ctypes.c_wchar_p, [p])):
        fn = getattr(lib, name)
        fn.restype, fn.argtypes = result, args
    return lib


class _Archive:
    def __init__(self, path: str):
        self.lib = _library()
        self.a = self.lib.archive_read_new()
        for kind in ("7zip", "rar", "rar5"):
            getattr(self.lib, f"archive_read_support_format_{kind}")(self.a)
        if self.lib.archive_read_open_filename_w(self.a, path, _BLOCK):
            self._fail()

    def _fail(self):
        said = (self.lib.archive_error_string(self.a) or b"it can't be read").decode("utf-8", "replace")
        if "encrypt" in said.lower() or "passphrase" in said.lower():
            raise Unreadable("password")
        raise Unreadable(said[:200])

    def entries(self):
        """(name, what it is, its size, its date or None) of each, whose data read() then gives."""
        entry = ctypes.c_void_p()
        for n in range(MAX_ENTRIES + 1):
            got = self.lib.archive_read_next_header(self.a, ctypes.byref(entry))
            if got == 1:  # the end
                return
            if got not in (0, -20):  # (-20: a warning)
                self._fail()
            if n == MAX_ENTRIES:
                raise Unreadable(f"it holds more than {MAX_ENTRIES:,} entries")
            if self.lib.archive_entry_is_encrypted(entry):
                raise Unreadable("password")
            name = self.lib.archive_entry_pathname_w(entry)
            if name is None:
                raw = self.lib.archive_entry_pathname_utf8(entry)
                name = raw.decode("utf-8", "replace") if raw else ""
            kind = self.lib.archive_entry_filetype(entry)
            if self.lib.archive_entry_hardlink_w(entry):
                kind = 0
            when = self.lib.archive_entry_mtime(entry) if self.lib.archive_entry_mtime_is_set(entry) else None
            yield name, kind, max(0, self.lib.archive_entry_size(entry)), when

    def read(self):
        buffer = ctypes.create_string_buffer(_BLOCK)
        while True:
            n = self.lib.archive_read_data(self.a, buffer, _BLOCK)
            if n < 0:
                self._fail()
            if n == 0:
                return
            yield buffer.raw[:n]

    def close(self):
        if self.a:
            self.lib.archive_read_free(self.a)
            self.a = None


def look(path: str) -> dict:
    """{"size": of everything in it, "entries"}"""
    archive, total, n = _Archive(path), 0, 0
    try:
        for _, kind, size, _ in archive.entries():
            n += 1
            total += size if kind == _FILE else 0
    finally:
        archive.close()
    return {"size": total, "entries": n}


def unpack(path: str, dest: str, most: int) -> dict:
    """{"files", "skipped"}. most: bytes, at most (what there's room for)."""
    archive, files, skipped, written, dates = _Archive(path), 0, 0, 0, []
    try:
        for name, kind, _, when in archive.entries():
            inside = clean(name)
            if inside is None or kind not in (_FILE, _DIR):
                skipped += 1
                continue
            target = os.path.join(dest, inside)
            if kind == _DIR:
                os.makedirs(target, exist_ok=True)
                continue
            if not inside:
                skipped += 1
                continue
            os.makedirs(os.path.dirname(target), exist_ok=True)
            with open(target, "wb") as f:
                for data in archive.read():
                    written += len(data)
                    if written > most:
                        raise Unreadable("there isn't enough disk space")
                    f.write(data)
            files += 1
            if when is not None:
                dates.append((target, when))
    finally:
        archive.close()
    for target, when in dates:
        try:
            os.utime(target, (when, when))
        except (OSError, OverflowError, ValueError):
            pass
    return {"files": files, "skipped": skipped}


def test(path: str) -> dict:
    """Read it all through: its check values are held against it as it's read (but a rar's files that are only stored,
    without compression, aren't checked by the library)."""
    archive = _Archive(path)
    try:
        for _, kind, _, _ in archive.entries():
            if kind == _FILE:
                for _ in archive.read():
                    pass
    finally:
        archive.close()
    return {}


# ---------------------------------------------------------------------------------------- in a process of its own

def main(args: list[str]) -> int:
    """--unpack <what> <where the answer goes> <archive> [folder, most]"""
    what, answer, path, *rest = args
    try:
        out = {"look": lambda: look(path), "test": lambda: test(path), "unpack": lambda: unpack(path, rest[0], int(rest[1]))}[what]()
    except Unreadable as e:
        out = {"problem": str(e)}
    except OSError as e:
        out = {"problem": e.strerror or str(e)}
    with open(answer, "w", encoding="utf-8") as f:
        json.dump(out, f)
    return 0


def run(what: str, path: str, *rest: str, stop=None) -> dict:
    """Do it over there. Unreadable if it can't be ("password": it's protected by one)."""
    from ..winapi import launch_target

    exe, first = launch_target()
    fd, answer = tempfile.mkstemp(prefix="ds-archive-", suffix=".json")
    os.close(fd)
    try:
        here = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        p = subprocess.Popen([exe, *first, "--unpack", what, answer, os.path.abspath(path), *rest], stdin=subprocess.DEVNULL,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                             cwd=None if getattr(sys, "frozen", False) else here)
        while True:
            try:
                p.wait(0.5)
                break
            except subprocess.TimeoutExpired:
                if stop is not None and stop.is_set():
                    p.kill()
                    p.wait()
                    raise Unreadable("stopped") from None
        try:
            with open(answer, encoding="utf-8") as f:
                out = json.load(f)
        except (OSError, ValueError):
            raise Unreadable("it's damaged in a way that can't be read") from None  # (the process didn't get to its end)
    finally:
        try:
            os.remove(answer)
        except OSError:
            pass
    if "problem" in out:
        raise Unreadable(out["problem"])
    return out
