"""The checksum a site publishes beside a file: file.zip.sha256, or a SHA256SUMS in the same folder.

Asked for once a file has arrived, with what the download itself was asked with, and only for plain addresses over https (one
with a query is usually made for that one file). What a folder has is remembered, so a batch asks for it once.
"""

from __future__ import annotations

import posixpath
import re
import threading
import time
import urllib.parse

from . import http
from .errors import DownloadError

SMALLEST = 1024 ** 2  # files smaller than this aren't worth the questions
MOST = 2 * 1024 ** 2  # a list of checksums isn't longer
KEPT = 1800.0  # seconds a folder's list is remembered
_LINE = re.compile(r"^\\?([0-9a-fA-F]{64})(?:\s+[* ]?(.+?))?\s*$")
_BSD = re.compile(r"^SHA256 ?\((.+)\) ?= ?([0-9a-fA-F]{64})\s*$")


def parse(text: str) -> tuple[dict[str, str], list[str]]:
    """({file name: its SHA-256}, the ones that don't say which file)"""
    named, bare = {}, []
    for line in text.splitlines()[:50_000]:
        line = line.strip().lstrip("﻿")
        m = _BSD.match(line)
        if m:
            named[posixpath.basename(m[1].replace("\\", "/"))] = m[2].lower()
            continue
        m = _LINE.match(line)
        if m and m[2]:
            named[posixpath.basename(m[2].replace("\\", "/"))] = m[1].lower()
        elif m:
            bare.append(m[1].lower())
    return named, bare


class Finder:
    def __init__(self):
        self._lock = threading.Lock()
        self._folders: dict[str, tuple[float, dict[str, str]]] = {}

    def find(self, url: str, names: set[str], headers: dict, opts, creds) -> tuple[str, str]:
        """(the file's SHA-256, the address it's from), or two empty ones."""
        parts = urllib.parse.urlsplit(url)
        name = urllib.parse.unquote(posixpath.basename(parts.path))
        if parts.scheme != "https" or parts.query or not name:
            return "", ""
        names = {n for n in names | {name} if n}
        own = url + ".sha256"
        named, bare = parse(self._get(own, headers, opts, creds))
        for n in names:
            if n in named:
                return named[n], own
        if len(bare) == 1 and not named:
            return bare[0], own
        if len(named) == 1 and not bare:  # (it was renamed since)
            return next(iter(named.values())), own
        folder = urllib.parse.urlunsplit((parts.scheme, parts.netloc, posixpath.dirname(parts.path) + "/SHA256SUMS", "", ""))
        listed = self._folder(folder, headers, opts, creds)
        found = next((listed[n] for n in names if n in listed), "")
        return (found, folder) if found else ("", "")

    def _folder(self, url: str, headers, opts, creds) -> dict[str, str]:
        with self._lock:
            kept = self._folders.get(url)
            if kept is not None and time.monotonic() - kept[0] < KEPT:
                return kept[1]
        named, _ = parse(self._get(url, headers, opts, creds))
        with self._lock:
            if len(self._folders) > 200:
                self._folders.clear()
            self._folders[url] = (time.monotonic(), named)
        return named

    @staticmethod
    def _get(url: str, headers: dict, opts, creds) -> str:
        try:
            stream = http.open_stream(url, headers, opts, creds=creds)
        except DownloadError:
            return ""
        try:
            kind = (stream.headers.get("Content-Type") or "").split(";")[0].strip().lower()
            if kind == "text/html" or (stream.content_length() or 0) > MOST:
                return ""
            data = b""
            while len(data) <= MOST:
                piece = stream.read(64 * 1024)
                if not piece:
                    break
                data += piece
            return data.decode("utf-8", "replace") if len(data) <= MOST else ""
        except DownloadError:
            return ""
        finally:
            stream.close()
