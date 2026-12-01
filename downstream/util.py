"""Small helpers shared by the engine and the UI: formatting, file names, URL patterns."""

from __future__ import annotations

import math
import mimetypes
import datetime
import os
import re
import time
import urllib.parse
from pathlib import Path

PART_SUFFIX = ".dspart"

_UNITS = ("B", "KB", "MB", "GB", "TB", "PB")


_step = 1024  # (Settings > Appearance: sizes by 1024, as Windows shows them, or by 1000; speeds in bytes or bits)
_bits = False


def set_units(sizes: str = "1024", speeds: str = "bytes") -> None:
    global _step, _bits
    _step, _bits = 1000 if sizes == "1000" else 1024, speeds == "bits"


def human_size(n: int | float | None, precision: int = 1, step: int = 0) -> str:
    """step: what a unit is of the one below it (0: as it's set; 1024 for what's typed in again)."""
    if n is None or n < 0:
        return "Unknown"
    value, step = float(n), step or _step
    for unit in _UNITS:
        if value < step or unit == _UNITS[-1]:
            if unit == "B":
                return f"{int(value)} B"
            return f"{value:.{precision}f} {unit}"
        value /= step
    return f"{value:.{precision}f} PB"  # pragma: no cover


def human_speed(bps: float | None) -> str:
    if not bps or bps <= 0:
        return ""
    if _bits:  # (counted by 1000, as internet connections are sold)
        value = bps * 8.0
        for unit in ("b/s", "Kb/s", "Mb/s", "Gb/s"):
            if value < 1000 or unit == "Gb/s":
                return f"{int(value)} {unit}" if unit == "b/s" else f"{value:.1f} {unit}"
            value /= 1000
    return f"{human_size(bps)}/s"


def human_duration(seconds: float | None) -> str:
    if seconds is None or seconds < 0 or math.isinf(seconds) or math.isnan(seconds):
        return ""
    s = int(seconds + 0.5)
    if s < 60:
        return f"{s}s"
    m, s = divmod(s, 60)
    if m < 60:
        return f"{m}m {s:02d}s"
    h, m = divmod(m, 60)
    if h < 24:
        return f"{h}h {m:02d}m"
    d, h = divmod(h, 24)
    return f"{d}d {h}h"


_SIZE_RE = re.compile(r"\s*([\d.]+)\s*([kmgt]?)(?:i?b)?(?:/s|ps)?\s*", re.I)
_SIZE_MULT = {"": 1, "k": 1024, "m": 1024**2, "g": 1024**3, "t": 1024**4}


def parse_size(text: str) -> int:
    """Parse '512K', '1.5 MB', '2m/s', '0' or '' into bytes. Raises ValueError."""
    text = (text or "").strip()
    if not text or text.lower() in ("unlimited", "none", "off"):
        return 0
    m = _SIZE_RE.fullmatch(text)
    if not m:
        raise ValueError(f"Not a size: {text!r}")
    return int(float(m.group(1)) * _SIZE_MULT[m.group(2).lower()])


def format_timestamp(ts: float | None) -> str:
    if not ts:
        return ""
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(ts))


def day_and_time(ts: float, now: float, twelve: bool) -> tuple[str, str]:
    """A moment as people say it: ("today" | "yesterday", "4:35 AM"), ("Nov 28", "") this year, or
    ("Nov 28, 2025", "") before. The caller puts the words together (and into the interface's language)."""
    t, n = time.localtime(ts), time.localtime(now)
    hour = f"{t.tm_hour % 12 or 12}:{t.tm_min:02d} {'AM' if t.tm_hour < 12 else 'PM'}" if twelve else \
        f"{t.tm_hour:02d}:{t.tm_min:02d}"
    days = (datetime.date(n.tm_year, n.tm_mon, n.tm_mday) - datetime.date(t.tm_year, t.tm_mon, t.tm_mday)).days
    if days in (0, 1):
        return ("yesterday" if days else "today"), hour
    from . import dates

    return dates.short(datetime.date(t.tm_year, t.tm_mon, t.tm_mday), t.tm_year != n.tm_year), ""


# --------------------------------------------------------------------------- file names

_INVALID_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_BIDI_CONTROLS = re.compile("[؜‎‏‪-‮⁦-⁩]")
_RESERVED = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}
_DOUBLE_EXTS = (".tar.gz", ".tar.bz2", ".tar.xz", ".tar.zst", ".tar.lz")


def split_ext(name: str) -> tuple[str, str]:
    lower = name.lower()
    for ext in _DOUBLE_EXTS:
        if lower.endswith(ext) and len(name) > len(ext):
            return name[: -len(ext)], name[-len(ext):]
    root, ext = os.path.splitext(name)
    return root, ext


# Files Windows acts on when their folder is merely opened (their icon or layout can come from another computer, which
# then learns who's signed in here), or that start something while looking like a document. Browsers rename these too.
_RISKY_NAMES = {"desktop.ini", "thumbs.db", "autorun.inf", "folder.htt"}
_RISKY_EXTS = {".lnk", ".scf", ".url", ".pif", ".local", ".library-ms", ".searchconnector-ms", ".search-ms",
               ".settingcontent-ms", ".website", ".appref-ms", ".theme", ".themepack", ".contact", ".diagcab"}


def make_safe_name(name: str) -> str:
    """The name, so that Windows only takes it for a file."""
    root, ext = os.path.splitext(name)
    if name.lower() in _RISKY_NAMES:
        return "_" + name
    if ext.lower() in _RISKY_EXTS or re.fullmatch(r"\.\{[0-9a-fA-F-]{36}\}", ext):  # (an ending like that is a kind)
        return name + ".download"
    return name


def sanitize_filename(name: str, fallback: str = "download") -> str:
    # Invisible direction marks can make "photo‮gpj.exe" display as "photoexe.jpg": drop them.
    name = _BIDI_CONTROLS.sub("", name or "")
    name = _INVALID_CHARS.sub("_", name)
    name = re.sub(r"\s+", " ", name).strip().rstrip(". ")
    if not name or set(name) <= {"_", "."}:
        name = fallback
    if name.split(".")[0].upper() in _RESERVED:
        name = "_" + name
    if len(name) > 200:
        root, ext = split_ext(name)
        ext = ext[:20]
        name = root[: 200 - len(ext)].rstrip(". ") + ext
    return make_safe_name(name)


def _fix_mojibake(value: str) -> str:
    """http.client decodes headers as latin-1; servers often send raw UTF-8."""
    try:
        return value.encode("latin-1").decode("utf-8")
    except (UnicodeEncodeError, UnicodeDecodeError):
        return value


def parse_content_disposition(value: str | None) -> str | None:
    if not value:
        return None
    m = re.search(r"filename\*\s*=\s*([^;]+)", value, re.I)
    if m:
        raw = m.group(1).strip().strip('"')
        if "''" in raw:
            charset, _, encoded = raw.partition("''")
            try:
                return urllib.parse.unquote(encoded, encoding=charset or "utf-8", errors="replace")
            except LookupError:
                return urllib.parse.unquote(encoded)
        return urllib.parse.unquote(raw)
    m = re.search(r'filename\s*=\s*"((?:[^"\\]|\\.)*)"', value, re.I)
    if m:
        return _fix_mojibake(re.sub(r"\\(.)", r"\1", m.group(1)))
    m = re.search(r"filename\s*=\s*([^;]+)", value, re.I)
    if m:
        return _fix_mojibake(m.group(1).strip())
    return None


def filename_from_url(url: str) -> str:
    try:
        path = urllib.parse.urlsplit(url).path
    except ValueError:
        return ""
    return urllib.parse.unquote(path.rstrip("/").rsplit("/", 1)[-1]) if path else ""


# Python's mimetypes reads the Windows registry and misses many download types (on a PC without
# 7-Zip it has no entry for .7z), so the common ones are listed here.
MIME_EXTENSIONS = {
    "application/x-7z-compressed": ".7z", "application/zip": ".zip", "application/x-zip-compressed": ".zip",
    "application/vnd.rar": ".rar", "application/x-rar-compressed": ".rar", "application/x-rar": ".rar",
    "application/gzip": ".gz", "application/x-gzip": ".gz", "application/x-tar": ".tar",
    "application/x-bzip2": ".bz2", "application/x-xz": ".xz", "application/zstd": ".zst",
    "application/x-iso9660-image": ".iso", "application/x-cd-image": ".iso",
    "application/vnd.microsoft.portable-executable": ".exe", "application/x-msdownload": ".exe",
    "application/x-dosexec": ".exe", "application/x-msdos-program": ".exe", "application/x-msi": ".msi",
    "application/vnd.android.package-archive": ".apk", "application/x-apple-diskimage": ".dmg",
    "application/x-bittorrent": ".torrent", "application/pdf": ".pdf", "application/epub+zip": ".epub",
    "application/msword": ".doc", "application/vnd.ms-excel": ".xls", "application/vnd.ms-powerpoint": ".ppt",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": ".docx",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": ".xlsx",
    "application/vnd.openxmlformats-officedocument.presentationml.presentation": ".pptx",
    "application/json": ".json", "text/plain": ".txt", "text/csv": ".csv", "text/html": ".html",
    "video/mp4": ".mp4", "video/x-matroska": ".mkv", "video/webm": ".webm", "video/quicktime": ".mov",
    "video/x-msvideo": ".avi", "video/mp2t": ".ts", "video/x-flv": ".flv", "video/mpeg": ".mpg",
    "audio/mpeg": ".mp3", "audio/mp4": ".m4a", "audio/x-m4a": ".m4a", "audio/flac": ".flac", "audio/x-flac": ".flac",
    "audio/wav": ".wav", "audio/x-wav": ".wav", "audio/ogg": ".ogg", "audio/opus": ".opus", "audio/aac": ".aac",
    "image/jpeg": ".jpg", "image/png": ".png", "image/gif": ".gif", "image/webp": ".webp", "image/avif": ".avif",
    "image/svg+xml": ".svg", "image/bmp": ".bmp",
}

# Links like download.php or get.aspx name the script, not the file it sends.
SCRIPT_EXTS = {".php", ".asp", ".aspx", ".jsp", ".cgi", ".do", ".action"}


def extension_for_type(content_type: str | None) -> str:
    mime = (content_type or "").split(";")[0].strip().lower()
    if not mime or mime in ("application/octet-stream", "binary/octet-stream", "application/force-download"):
        return ""
    return MIME_EXTENSIONS.get(mime) or mimetypes.guess_extension(mime) or ""


def needs_extension(name: str) -> bool:
    ext = os.path.splitext(name)[1].lower()
    return not ext or ext in SCRIPT_EXTS


def with_extension(name: str, ext: str) -> str:
    root, old = os.path.splitext(name)
    return (root if old.lower() in SCRIPT_EXTS else name) + ext


def guess_filename(url: str, content_disposition: str | None = None, content_type: str | None = None) -> str:
    name = parse_content_disposition(content_disposition) or filename_from_url(url)
    name = os.path.basename(name.replace("\\", "/")) if name else ""
    if not name:
        host = urllib.parse.urlsplit(url).hostname or "download"
        name = host
    if needs_extension(name):
        ext = extension_for_type(content_type)
        if ext:
            name = with_extension(name, ext)
    return sanitize_filename(name)


# File signatures, for files that arrive with no name and a vague type (application/octet-stream).
_SIGNATURES = [
    (0x8001, b"CD001", ".iso"),
    (0, b"7z\xbc\xaf\x27\x1c", ".7z"),
    (0, b"Rar!\x1a\x07", ".rar"),
    (0, b"PK\x03\x04", ".zip"),
    (0, b"PK\x05\x06", ".zip"),
    (0, b"\x1f\x8b", ".gz"),
    (0, b"BZh", ".bz2"),
    (0, b"\xfd7zXZ\x00", ".xz"),
    (0, b"\x28\xb5\x2f\xfd", ".zst"),
    (0, b"MSCF", ".cab"),
    (257, b"ustar", ".tar"),
    (0, b"%PDF-", ".pdf"),
    (0, b"\x89PNG\r\n\x1a\n", ".png"),
    (0, b"\xff\xd8\xff", ".jpg"),
    (0, b"GIF8", ".gif"),
    (0, b"fLaC", ".flac"),
    (0, b"OggS", ".ogg"),
    (0, b"ID3", ".mp3"),
    (0, b"MZ", ".exe"),
]


def sniff_extension(path: str) -> str:
    """Work out a file's type from its first bytes. Returns '' when unsure."""
    try:
        with open(path, "rb") as f:
            head = f.read(0x8006)
    except OSError:
        return ""
    for offset, signature, ext in _SIGNATURES:
        if head[offset: offset + len(signature)] == signature:
            return ext
    if head[:4] == b"\x1aE\xdf\xa3":
        return ".webm" if b"webm" in head[:64] else ".mkv"
    if head[4:8] == b"ftyp":
        brand = head[8:12]
        return ".m4a" if brand in (b"M4A ", b"M4B ") else ".mov" if brand == b"qt  " else ".mp4"
    if head[:4] == b"RIFF":
        return {b"WAVE": ".wav", b"AVI ": ".avi", b"WEBP": ".webp"}.get(head[8:12], "")
    if head[:2] in (b"\xff\xfb", b"\xff\xf3", b"\xff\xf2"):
        return ".mp3"
    return ""


def unique_name(folder: str | os.PathLike, name: str, taken: set[str] | None = None, mine: str = "") -> str:
    """Return a file name that does not exist in folder and is not in taken (lower-cased names).

    mine is the asking download's own current name: its own partial file doesn't make the name taken.
    """
    taken = taken or set()
    root, ext = split_ext(name)
    candidate = name
    i = 1
    while (
        candidate.lower() in taken
        or os.path.exists(os.path.join(folder, candidate))
        or (os.path.exists(os.path.join(folder, candidate + PART_SUFFIX)) and candidate.lower() != mine.lower())
    ):
        candidate = f"{root} ({i}){ext}"
        i += 1
    return candidate


def cookies_in(text: str, host: str, now: float) -> list[dict]:
    """The cookies for a host in a cookies.txt (Netscape's format, as browser add-ons save them), each with its scope."""
    out, host = [], host.lower()
    for line in text.splitlines():
        if line.startswith("#HttpOnly_"):
            line = line[len("#HttpOnly_"):]
        elif not line.strip() or line.startswith("#"):
            continue
        parts = line.split("\t")
        if len(parts) != 7:
            continue
        domain, wide, path, secure, expires, name, value = (p.strip() for p in parts)
        bare = domain.lstrip(".").lower()
        host_only = wide.upper() != "TRUE" and not domain.startswith(".")
        if not bare or not name or (host != bare if host_only else not (host == bare or host.endswith("." + bare))):
            continue
        if re.fullmatch(r"\d{1,12}", expires) and 0 < int(expires) < now:
            continue
        out.append({"domain": bare, "hostOnly": host_only, "path": path or "/", "secure": secure.upper() == "TRUE", "name": name,
                    "value": value})
    return out[:300]


def existing_ancestor(path: str | os.PathLike) -> Path:
    p = Path(path).absolute()
    while not p.exists() and p.parent != p:
        p = p.parent
    return p


# --------------------------------------------------------------------------- URLs

_URL_RE = re.compile(r"^(?:https?|ftps?|sftp)://[^\s/$.?#][^\s]*$", re.I)


def is_url(text: str) -> bool:
    return bool(text) and len(text) < 8192 and bool(_URL_RE.match(text.strip()))


def url_extension(url: str) -> str:
    name = filename_from_url(url)
    _, ext = os.path.splitext(name)
    return ext[1:].lower()


_PATTERN_RE = re.compile(r"\[(\d+)-(\d+)(?::(\d+))?\]|\[([a-zA-Z])-([a-zA-Z])\]")


def expand_pattern(text: str, limit: int = 10000) -> list[str]:
    """Expand batch patterns: 'img[001-120].jpg', 'part[1-9:2]', 'disc[a-d]'. Several patterns multiply."""
    m = _PATTERN_RE.search(text)
    if not m:
        return [text]
    prefix, suffix = text[: m.start()], text[m.end():]
    if m.group(1) is not None:
        a, b = m.group(1), m.group(2)
        step = max(1, int(m.group(3) or 1))
        start, end = int(a), int(b)
        width = len(a) if (len(a) > 1 and a.startswith("0")) else 0
        rng = range(start, end + 1, step) if end >= start else range(start, end - 1, -step)
        values = [str(v).zfill(width) for v in rng]
    else:
        a, b = ord(m.group(4)), ord(m.group(5))
        values = [chr(c) for c in (range(a, b + 1) if b >= a else range(a, b - 1, -1))]
    if len(values) > limit:
        raise ValueError(f"Pattern expands to more than {limit} links")
    tails = expand_pattern(suffix, limit)
    if len(values) * len(tails) > limit:
        raise ValueError(f"Pattern expands to more than {limit} links")
    return [prefix + v + t for v in values for t in tails]


def parse_header_lines(text: str) -> dict[str, str]:
    headers: dict[str, str] = {}
    for line in (text or "").splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            k = k.strip()
            if k and re.fullmatch(r"[!#$%&'*+.^_`|~0-9A-Za-z-]+", k):
                headers[k] = v.strip()
    return headers


def format_header_lines(headers: dict[str, str]) -> str:
    return "\n".join(f"{k}: {v}" for k, v in (headers or {}).items())
