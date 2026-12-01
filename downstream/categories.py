"""File categories, used for sorting downloads into folders and for the sidebar filter."""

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
                  "m3u8"),
    N_("Programs"): ("exe", "msi", "msix", "msixbundle", "appx", "apk", "dmg", "pkg", "deb", "rpm", "appimage",
                     "jar"),
    N_("Images"): ("jpg", "jpeg", "png", "gif", "bmp", "webp", "svg", "tif", "tiff", "heic", "avif", "psd", "ico",
                   "raw"),
}

OTHER = N_("Other")
CATEGORY_NAMES: list[str] = [*CATEGORIES, OTHER]

_EXT_TO_CATEGORY = {ext: cat for cat, exts in CATEGORIES.items() for ext in exts}

DEFAULT_MONITORED_EXTS = " ".join(
    sorted(
        {
            *CATEGORIES["Compressed"], *CATEGORIES["Programs"], *CATEGORIES["Video"], *CATEGORIES["Music"],
            "pdf", "epub", "docx", "xlsx", "pptx", "torrent",
        }
    )
)


def category_for(filename: str) -> str:
    ext = os.path.splitext(filename or "")[1][1:].lower()
    return _EXT_TO_CATEGORY.get(ext, OTHER)
