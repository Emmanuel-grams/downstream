"""File categories, used for sorting downloads into folders and for the sidebar filter.

There are the usual ones; what Settings > Downloads > Categories changes about them, or adds, is put on top (configure()).
"""

from __future__ import annotations

import os

from .i18n import N_

# (The names are also the folders' names on disk, so they stay in English; the interface shows them translated.)
CATEGORIES: dict[str, tuple[str, ...]] = {
    N_("Compressed"): ("zip", "rar", "7z", "tar", "gz", "tgz", "bz2", "xz", "zst", "iso", "img", "cab", "lz", "lzma",
                       "arj"),
    N_("Documents"): ("pdf", "doc", "docx", "xls", "xlsx", "ppt", "pptx", "odt", "ods", "odp", "txt", "rtf", "csv",
                      "epub", "mobi", "md", "json", "xml"),
    N_("Music"): ("mp3", "flac", "wav", "aac", "m4a", "ogg", "opus", "wma", "aiff", "mid", "midi", "ape"),
    N_("Video"): ("mp4", "mkv", "avi", "mov", "wmv", "webm", "flv", "m4v", "mpg", "mpeg", "3gp", "ts", "m2ts", "vob",
                  "m3u8", "mpd"),
    N_("Programs"): ("exe", "msi", "msix", "msixbundle", "appx", "apk", "dmg", "pkg", "deb", "rpm", "appimage",
                     "jar"),
    N_("Images"): ("jpg", "jpeg", "png", "gif", "bmp", "webp", "svg", "tif", "tiff", "heic", "avif", "psd", "ico",
                   "raw"),
}

OTHER = N_("Other")
MOST = 24  # categories of one's own

DEFAULT_MONITORED_EXTS = " ".join(
    sorted(
        {
            *CATEGORIES["Compressed"], *CATEGORIES["Programs"], *CATEGORIES["Video"], *CATEGORIES["Music"],
            "pdf", "epub", "docx", "xlsx", "pptx", "torrent",
        }
    )
)

_names: list[str] = []
_by_ext: dict[str, str] = {}
_folders: dict[str, str] = {}


def configure(own: list[dict]) -> None:
    """Put on top of the usual ones what Settings.categories says."""
    exts = {name: list(those) for name, those in CATEGORIES.items()}
    _folders.clear()
    for c in own[:MOST + len(CATEGORIES)]:
        if c["name"] != OTHER:
            exts[c["name"]] = c["exts"].split()
        if c["folder"]:
            _folders[c["name"]] = c["folder"]
    _names[:] = [*exts, OTHER]
    _by_ext.clear()
    changed = {c["name"] for c in own}
    for name in [n for n in exts if n not in changed] + [n for n in exts if n in changed]:  # (the user's word counts last)
        _by_ext.update(dict.fromkeys(exts[name], name))


def names() -> list[str]:
    return list(_names)


def usual(name: str) -> bool:
    """It's one of those that are always there."""
    return name in CATEGORIES or name == OTHER


def extensions(name: str) -> list[str]:
    return [e for e, n in _by_ext.items() if n == name]


def folder_of(category: str) -> str:
    """The folder chosen for it ("" for one named after it)."""
    return _folders.get(category, "")


def category_for(filename: str) -> str:
    ext = os.path.splitext(filename or "")[1][1:].lower()
    return _by_ext.get(ext, OTHER)


configure([])
