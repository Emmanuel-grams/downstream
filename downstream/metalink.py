"""Metalink files (.meta4, Metalink 4, RFC 5854; and .metalink, the older 3.0): a file's addresses on
several mirrors, its size and its checksums. File > Open a Metalink file adds each file in one as a
download, with the mirrors to share its connections between and the strongest checksum to check it with.

The XML is read with Python's own parser, which doesn't fetch external entities and limits entity expansion.
"""

from __future__ import annotations

import os
import posixpath
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field

from .util import sanitize_filename

NS4 = "urn:ietf:params:xml:ns:metalink"
NS3 = "http://www.metalinker.org/"
MAX_BYTES = 8 * 1024 * 1024
# The checksum to check with, strongest first: Metalink's names, and Downstream's.
_HASHES = (("sha-256", "sha256", 64), ("sha-512", "sha512", 128), ("sha-1", "sha1", 40), ("md5", "md5", 32))
_SCHEMES = ("http://", "https://", "ftp://", "ftps://")


class MetalinkError(Exception):
    pass


@dataclass
class MetaFile:
    name: str
    urls: list[str] = field(default_factory=list)  # best first
    size: int | None = None
    checksum_type: str = ""  # sha256, sha512, sha1 or md5 (as Downstream names them)
    checksum: str = ""


def read(path: str) -> list[MetaFile]:
    if os.path.getsize(path) > MAX_BYTES:
        raise MetalinkError("It's too big to be a Metalink file")
    with open(path, "rb") as f:
        return parse(f.read())


def parse(data: bytes) -> list[MetaFile]:
    try:
        root = ET.fromstring(data)
    except ET.ParseError as e:
        raise MetalinkError(f"It isn't a Metalink file the parser can read ({e})") from None
    if root.tag == f"{{{NS4}}}metalink":
        files = [_file4(f) for f in root.findall(f"{{{NS4}}}file")]
    elif root.tag == f"{{{NS3}}}metalink":
        files = [_file3(f) for f in root.iter(f"{{{NS3}}}file")]
    else:
        raise MetalinkError("It isn't a Metalink file")
    files = [f for f in files if f is not None and f.urls]
    if not files:
        raise MetalinkError("It lists no files with an http, https or ftp address")
    return files


def _name(raw: str | None) -> str:
    # A name may carry folders ("dir/file.iso"); only the file's own name is used, made safe for Windows.
    return sanitize_filename(posixpath.basename((raw or "").replace("\\", "/")).strip())


def _size(text: str | None) -> int | None:
    return int(text) if text and text.strip().isdigit() else None


def _hash(found: dict[str, str]) -> tuple[str, str]:
    found = {re.sub(r"^sha(\d)", r"sha-\1", k): v for k, v in found.items()}  # Metalink 3 writes "sha256"
    for meta_name, ours, length in _HASHES:
        value = found.get(meta_name, "").strip().lower()
        if re.fullmatch(rf"[0-9a-f]{{{length}}}", value):
            return ours, value
    return "", ""


def _file4(f: ET.Element) -> MetaFile | None:
    name = _name(f.get("name"))
    if not name:
        return None
    ranked = []
    for i, u in enumerate(f.findall(f"{{{NS4}}}url")):
        url = (u.text or "").strip()
        priority = int(u.get("priority")) if (u.get("priority") or "").isdigit() else 999_999
        if url.lower().startswith(_SCHEMES):
            ranked.append((priority, i, url))  # lower priority numbers first, then in the file's order
    hashes = {(h.get("type") or "").lower(): h.text or "" for h in f.findall(f"{{{NS4}}}hash")}
    kind, value = _hash(hashes)
    return MetaFile(name, [u for _, _, u in sorted(ranked)], _size(f.findtext(f"{{{NS4}}}size")), kind, value)


def _file3(f: ET.Element) -> MetaFile | None:
    name = _name(f.get("name"))
    if not name:
        return None
    ranked = []
    for i, u in enumerate(f.iter(f"{{{NS3}}}url")):
        url = (u.text or "").strip()
        preference = int(u.get("preference")) if (u.get("preference") or "").isdigit() else 0
        if url.lower().startswith(_SCHEMES):
            ranked.append((-preference, i, url))  # higher preference first
    hashes = {(h.get("type") or "").lower(): h.text or "" for h in f.iter(f"{{{NS3}}}hash")}
    kind, value = _hash(hashes)
    return MetaFile(name, [u for _, _, u in sorted(ranked)], _size(f.findtext(f"{{{NS3}}}size")), kind, value)
