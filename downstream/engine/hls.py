"""Streams given as playlists (HLS, .m3u8): reading them, and joining their pieces into one file.

Only ones that are there to be saved as they are: finished (not live) and without any encryption or copy protection.
Anything with a key is refused, whatever the key is for, and so are sites that don't allow their videos to be downloaded
(REFUSED). Nothing here decrypts anything.

The pieces are joined without another program: MPEG-TS and plain sound one after the other, and fragmented MP4 as mp4.py
does it. streams.py downloads them.
"""

from __future__ import annotations

import re
import urllib.parse
from dataclasses import dataclass, field

from .errors import FatalDownloadError

MAX_PLAYLIST = 8 * 1024 ** 2
MAX_PIECES = 60_000
TYPES = {"application/vnd.apple.mpegurl", "application/x-mpegurl", "audio/mpegurl", "audio/x-mpegurl", "vnd.apple.mpegurl"}
DASH_TYPES = {"application/dash+xml", "video/vnd.mpeg.dash.mpd"}

# Sites whose own terms don't allow it: they aren't helped along here.
REFUSED = ("youtube.com", "youtu.be", "googlevideo.com", "youtube-nocookie.com", "twitch.tv", "ttvnw.net", "jtvnw.net",
           "netflix.com", "nflxvideo.net", "disneyplus.com", "hulu.com", "primevideo.com", "spotify.com")


class StreamError(FatalDownloadError):
    pass


PROTECTED = "This stream is protected, so it can't be downloaded"


def looks_like_one(content_type: str, start: bytes) -> bool:
    """What a server answered is a stream's playlist. (Lists of songs or channels start the same way, but have none of the
    tags a stream's has.)"""
    if start:
        return start.lstrip(b"\xef\xbb\xbf \t\r\n").startswith(b"#EXTM3U") and \
            (b"#EXT-X-" in start or (len(start) < 200 and b"#EXTINF" not in start))  # (only its first line has come)
    return content_type.lower() in TYPES


def may_be_one(content_type: str, *urls: str) -> bool:
    """It's worth a look at how it starts."""
    kind = content_type.lower()
    return kind in TYPES or kind in DASH_TYPES or kind == "text/plain" or any(is_playlist_address(url) for url in urls)


LISTS = (".m3u8", ".m3u", ".mpd")  # what a playlist's name ends with


def is_playlist_address(url: str) -> bool:
    return urllib.parse.urlsplit(url).path.lower().endswith(LISTS)


def allowed(url: str) -> None:
    host = (urllib.parse.urlsplit(url).hostname or "").lower()
    if any(host == site or host.endswith("." + site) for site in REFUSED):
        raise StreamError("That site doesn't allow its videos to be downloaded")


@dataclass
class Track:
    """A sound, or subtitles, to choose from."""

    url: str = ""  # its playlist's address...
    name: str = ""
    language: str = ""
    default: bool = False
    media: "Media | None" = None  # ...or its pieces, where they're known

    @property
    def key(self) -> str:
        return f"{self.language}|{self.name}"[:120]

    @property
    def label(self) -> str:
        return self.name or self.language or "The usual one"


@dataclass
class Variant:
    """One quality of a stream."""

    url: str
    bandwidth: int = 0  # bits a second
    width: int = 0
    height: int = 0
    audio: str = ""  # its sound's own playlist ("" if the sound is in it)
    codecs: str = ""
    sounds: list[Track] = field(default_factory=list)  # the sounds there are to choose from, where they're apart
    texts: list[Track] = field(default_factory=list)  # and the subtitles
    media: "Media | None" = None  # its pieces, where they're known

    def sound(self, key: str) -> Track | None:
        """The sound chosen (by its key, or else its language), or the usual one."""
        if not self.sounds:
            return None
        return next((t for t in self.sounds if t.key == key), None) or \
            next((t for t in self.sounds if key and t.language and t.language == key.split("|")[0]), None) or \
            next((t for t in self.sounds if t.default), self.sounds[0])

    @property
    def sound_only(self) -> bool:
        return bool(self.codecs) and not self.height and not re.search(r"avc|hvc|hev|vp0?[89]|av01|dvh|mp4v", self.codecs)

    @property
    def label(self) -> str:
        rate = self.bandwidth
        return " · ".join(x for x in (
            f"{self.height}p" if self.height else "",
            f"{rate / 1e6:.1f} Mb/s" if rate >= 1e6 else f"{rate // 1000} kb/s" if rate else "") if x)


@dataclass
class Piece:
    url: str
    seconds: float = 0.0
    start: int | None = None  # its bytes, where several pieces share a file
    length: int | None = None


@dataclass
class Media:
    """A playlist of pieces."""

    pieces: list[Piece] = field(default_factory=list)
    map: Piece | None = None  # what fragmented MP4 starts with
    breaks: bool = False  # it isn't all one recording (advertisements, say)
    index: tuple[str, int, int] | None = None  # where in which file the list of its pieces is (DASH)
    lasts: float = 0.0  # how long it is, where that's known before its pieces are

    @property
    def seconds(self) -> float:
        return sum(p.seconds for p in self.pieces) or self.lasts


def _attributes(text: str) -> dict[str, str]:
    return {k: v.strip('"') for k, v in re.findall(r'([A-Z0-9-]+)=("[^"]*"|[^",]*)', text)}


def _lines(text: str) -> list[str]:
    lines = [line.strip() for line in text.lstrip("﻿").splitlines()]
    if not lines or not lines[0].startswith("#EXTM3U"):
        raise StreamError("That isn't a stream's playlist")
    return [line for line in lines[1:] if line]


def _address(base: str, uri: str, plain: bool) -> str:
    """plain: an http address may stay one (its own was http to begin with)."""
    url = urllib.parse.urljoin(base, uri)
    if not url.lower().startswith(("http://", "https://")) or any(ord(c) < 33 for c in url) or "{$" in uri:
        raise StreamError("The stream's playlist has an address that can't be used")
    if not plain and base.lower().startswith("https://") and url.lower().startswith("http://"):
        try:  # (as browsers do with a secure page's videos)
            if urllib.parse.urlsplit(url).port not in (None, 80):
                raise ValueError
        except ValueError:
            raise StreamError("The stream switches from secure https to insecure http, so it wasn't downloaded") from None
        parts = urllib.parse.urlsplit(url)
        url = urllib.parse.urlunsplit(("https", parts.netloc.removesuffix(":80"), *parts[2:]))
    allowed(url)
    return url


def _whole(text: str) -> int:
    return int(text) if re.fullmatch(r"\d{1,15}", text or "") else 0


def is_master(text: str) -> bool:
    return any(line.startswith("#EXT-X-STREAM-INF") for line in _lines(text))


def variants(text: str, base: str, plain: bool = False) -> list[Variant]:
    """A master playlist's qualities, the best first."""
    def tracks(group: list[dict]) -> list[Track]:
        # (A sound without an address is the one that's in with the picture.)
        return [Track(_address(base, a["URI"], plain) if a.get("URI") else "", a.get("NAME", "")[:60],
                      a.get("LANGUAGE", "")[:20], a.get("DEFAULT") == "YES") for a in group[:60]]

    sounds: dict[str, list[dict]] = {}
    subtitles: dict[str, list[dict]] = {}
    found: list[Variant] = []
    coming: dict | None = None
    for line in _lines(text):
        if line.startswith(("#EXT-X-SESSION-KEY", "#EXT-X-KEY")) and _attributes(line).get("METHOD", "NONE") != "NONE":
            raise StreamError(PROTECTED)
        if line.startswith("#EXT-X-MEDIA:"):
            a = _attributes(line)
            if a.get("TYPE") == "AUDIO":
                sounds.setdefault(a.get("GROUP-ID", ""), []).append(a)
            elif a.get("TYPE") == "SUBTITLES" and a.get("URI"):
                subtitles.setdefault(a.get("GROUP-ID", ""), []).append(a)
        elif line.startswith("#EXT-X-STREAM-INF:"):
            coming = _attributes(line)
        elif not line.startswith("#") and coming is not None:
            size = re.fullmatch(r"(\d{1,5})x(\d{1,5})", coming.get("RESOLUTION", ""))
            group = sounds.get(coming.get("AUDIO", ""), [])
            choice = next((a for a in group if a.get("DEFAULT") == "YES"), group[0] if group else {})
            found.append(Variant(_address(base, line, plain), _whole(coming.get("BANDWIDTH", "")), int(size[1]) if size else 0,
                                 int(size[2]) if size else 0, _address(base, choice["URI"], plain) if choice.get("URI") else "",
                                 coming.get("CODECS", ""), tracks(group), tracks(subtitles.get(coming.get("SUBTITLES", ""), []))))
            coming = None
            if len(found) > 200:
                break
    if not found:
        raise StreamError("The stream's playlist has nothing in it")
    unique = {(v.height, v.bandwidth, v.url): v for v in found}
    return sorted(unique.values(), key=lambda v: (v.height, v.bandwidth), reverse=True)


def choose(found: list[Variant], bandwidth: int) -> Variant:
    """The one that was chosen (by its bandwidth, as addresses change), or the best."""
    if not bandwidth:
        return found[0]
    return min(found, key=lambda v: abs(v.bandwidth - bandwidth))


def media(text: str, base: str, plain: bool = False) -> Media:
    """A media playlist's pieces. StreamError if it can't be downloaded."""
    out, seconds, length, start = Media(), 0.0, None, None
    ended, gap, after = False, False, {}  # after: where the last piece of a shared file ended
    for line in _lines(text):
        if line.startswith("#EXT-X-KEY"):
            if _attributes(line).get("METHOD", "NONE") != "NONE":
                raise StreamError(PROTECTED)
        elif line.startswith("#EXTINF:"):
            m = re.match(r"#EXTINF:\s*(\d+(?:\.\d+)?)", line)
            seconds = min(86400.0, float(m.group(1))) if m else 0.0
        elif line.startswith("#EXT-X-BYTERANGE:"):
            m = re.match(r"#EXT-X-BYTERANGE:\s*(\d{1,15})(?:@(\d{1,15}))?", line)
            if not m:
                raise StreamError("The stream's playlist can't be read")
            length, start = int(m.group(1)), int(m.group(2)) if m.group(2) else None
        elif line.startswith("#EXT-X-MAP:"):
            a = _attributes(line)
            if "URI" not in a:
                raise StreamError("The stream's playlist can't be read")
            piece = Piece(_address(base, a["URI"], plain))
            m = re.fullmatch(r"(\d{1,15})@(\d{1,15})", a.get("BYTERANGE", ""))
            if m:
                piece.length, piece.start = int(m.group(1)), int(m.group(2))
            if out.map is not None and out.map != piece:
                raise StreamError("The stream changes its format midway, so it can't be joined into one file")
            out.map = piece
        elif line == "#EXT-X-ENDLIST":
            ended = True
        elif line == "#EXT-X-GAP":  # (a piece that isn't there, which players skip)
            gap = True
        elif line == "#EXT-X-DISCONTINUITY":
            out.breaks = out.breaks or bool(out.pieces)
        elif line.startswith("#EXT-X-STREAM-INF"):
            raise StreamError("The stream's playlist can't be read")
        elif not line.startswith("#"):
            piece = Piece(_address(base, line, plain), seconds)
            if length is not None:
                piece.start = start if start is not None else after.get(piece.url, 0)
                piece.length = length
                after[piece.url] = piece.start + length
            if not gap:
                out.pieces.append(piece)
            seconds, length, start, gap = 0.0, None, None, False
            if len(out.pieces) > MAX_PIECES:
                raise StreamError("The stream has too many pieces")
    if not ended:
        raise StreamError("This is a live stream. Only finished ones can be downloaded")
    if not out.pieces:
        raise StreamError("The stream's playlist has nothing in it")
    return out


# --------------------------------------------------------------------------- what the pieces are

def kind_of(data: bytes) -> str:
    """"ts", "mp4" or "sound" ("" for anything else), from a piece's start."""
    if data[:1] == b"\x47" and (len(data) < 189 or data[188:189] == b"\x47"):
        return "ts"
    if data[4:8] in (b"ftyp", b"styp", b"moof", b"moov", b"sidx", b"emsg", b"prft"):
        return "mp4"
    if data[:3] == b"ID3" or (len(data) > 1 and data[0] == 0xFF and data[1] & 0xE0 == 0xE0) or data[:2] == b"\x0b\x77":
        return "sound"
    return ""


def protected(data: bytes, kind: str) -> bool:
    """Its first pieces say it's copy-protected, whatever its playlist says."""
    if kind == "ts":  # (each packet says whether it's scrambled)
        return any(data[at + 3] & 0xC0 for at in range(0, len(data) - 188, 188) if data[at] == 0x47)
    if kind == "mp4":
        at = data.find(b"moov")
        return at >= 0 and any(data.find(mark, at) >= 0 for mark in (b"encv", b"enca", b"pssh"))
    return False


def ending(data: bytes, kind: str) -> str:
    """The ending of a file that starts like this."""
    if kind == "sound":
        return sound_ending(data)
    if kind == "mp4":
        at = data.find(b"moov")
        kinds = re.findall(rb"hdlr.{8}(vide|soun)", data[max(0, at):], re.S) if at >= 0 else []
        return ".m4a" if kinds and b"vide" not in kinds else ".mp4"
    return ".ts"


def sound_ending(data: bytes) -> str:
    """Plain sound's own ending: .aac, .mp3 or .ac3 (past an ID3 tag, which streams put first)."""
    if data[:3] == b"ID3" and len(data) > 10:
        size = (data[6] & 127) << 21 | (data[7] & 127) << 14 | (data[8] & 127) << 7 | data[9] & 127
        data = data[10 + size:]
    if data[:2] == b"\x0b\x77":
        return ".ac3"
    if len(data) > 1 and data[0] == 0xFF and data[1] & 0xE0 == 0xE0 and data[1] & 6:
        return ".mp3"
    return ".aac"
