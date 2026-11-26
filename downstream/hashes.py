"""File hashes (MD5, SHA-256 and friends) and reading the hash a download page publishes.

compute_hashes reads a file once for any number of hash types, hashing on worker threads while the
next block is read, so MD5 and SHA-256 together take about as long as the slower of the two. Results
are remembered for files that haven't changed since (same size and modification time).
"""

from __future__ import annotations

import collections
import hashlib
import os
import re
import threading
from concurrent.futures import ThreadPoolExecutor
from typing import Callable, Iterable

NAMES = {"md5": "MD5", "sha1": "SHA-1", "sha256": "SHA-256", "sha512": "SHA-512"}
LENGTHS = {"md5": 32, "sha1": 40, "sha256": 64, "sha512": 128}
_KIND_BY_LENGTH = {n: kind for kind, n in LENGTHS.items()}

BLOCK = 4 * 1024 * 1024
_HEX_RUN = re.compile(r"(?<![0-9A-Fa-f])[0-9A-Fa-f]{32,128}(?![0-9A-Fa-f])")
# Words pages put next to a hash ("SHA256:", "MD5 checksum", "sha256sum"), removed before joining split groups.
_LABELS = re.compile(r"(?i)\b(?:md5|sha-?(?:1|256|512))(?:sum)?\b|\b(?:checksums?|hash(?:es)?|digest)\b")
_GROUP_GAPS = re.compile(r"[\s:\-]+")
_HEX = re.compile(r"[0-9A-Fa-f]+")


class Cancelled(Exception):
    """The stop event was set while hashing."""


_cache: collections.OrderedDict[tuple, dict[str, str]] = collections.OrderedDict()
_cache_lock = threading.Lock()
_CACHE_SIZE = 64


def parse_hash(text: str) -> tuple[str, str] | None:
    """Find the hash in text copied from a download page: (kind, lowercase hex), or None.

    Takes a bare hash, a line such as "SHA256: E3B0..." or "e3b0...  file.iso" (sha256sum's format),
    and hashes split into groups ("e3b0 c442 ..." or "E3:B0:C4..."). The kind comes from the length.
    """
    text = (text or "").strip()
    if not text:
        return None
    for run in _HEX_RUN.findall(text):
        kind = _KIND_BY_LENGTH.get(len(run))
        if kind:
            return kind, run.lower()
    # Groups: join neighbouring all-hex pieces, keeping the longest join that is a hash's length.
    tokens = _GROUP_GAPS.split(_LABELS.sub(" ", text))
    for start in range(len(tokens)):
        joined, best = "", ""
        for token in tokens[start:]:
            if not _HEX.fullmatch(token) or len(joined) + len(token) > max(LENGTHS.values()):
                break
            joined += token
            if len(joined) in _KIND_BY_LENGTH:
                best = joined
        if best:
            return _KIND_BY_LENGTH[len(best)], best.lower()
    return None


def _file_key(path: str) -> tuple:
    st = os.stat(path)
    return os.path.normcase(os.path.abspath(path)), st.st_size, st.st_mtime_ns


def known_hashes(path: str) -> dict[str, str]:
    """Hashes already worked out for this file, if it hasn't changed since."""
    try:
        key = _file_key(path)
    except OSError:
        return {}
    with _cache_lock:
        return dict(_cache.get(key, {}))


def compute_hashes(path: str, kinds: Iterable[str], progress: Callable[[int, int], None] | None = None,
                   stop: threading.Event | None = None, block: int = BLOCK) -> dict[str, str]:
    """Hex digests of a file for each kind ("md5", "sha256", ...), reading it once.

    progress(done, total) is called after each block; setting stop raises Cancelled.
    """
    key = _file_key(path)
    total = key[1]
    with _cache_lock:
        known = dict(_cache.get(key, {}))
    wanted = list(dict.fromkeys(kinds))
    hashers = {kind: hashlib.new(kind) for kind in wanted if kind not in known}
    if hashers:
        done = 0
        with open(path, "rb") as f, ThreadPoolExecutor(max_workers=len(hashers)) as pool:
            pending = []
            while True:
                if stop is not None and stop.is_set():
                    raise Cancelled
                data = f.read(block)  # read the next block while the hashers work on the last one
                for job in pending:
                    job.result()
                if not data:
                    break
                pending = [pool.submit(h.update, data) for h in hashers.values()]
                done += len(data)
                if progress is not None:
                    progress(done, total)
        known.update({kind: h.hexdigest() for kind, h in hashers.items()})
        try:
            unchanged = _file_key(path) == key
        except OSError:
            unchanged = False
        if unchanged:  # don't remember hashes of a file that was written to while we read it
            with _cache_lock:
                _cache[key] = dict(known)
                _cache.move_to_end(key)
                while len(_cache) > _CACHE_SIZE:
                    _cache.popitem(last=False)
    return {kind: known[kind] for kind in wanted}
