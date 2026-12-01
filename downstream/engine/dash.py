"""Streams given as DASH manifests (.mpd): read into the same qualities, sounds and pieces as HLS playlists (see hls.py), which
streams.py then downloads the same way.

Only finished ones without any protection, as there. The XML is read with Python's own parser, which doesn't fetch external
entities and limits entity expansion.
"""

from __future__ import annotations

import math
import re
import struct
import xml.etree.ElementTree as ET
from dataclasses import dataclass

from . import hls


def looks_like_one(start: bytes) -> bool:
    return re.match(rb"(?:\xef\xbb\xbf)?\s*(?:<\?xml[^>]*\?>\s*)?(?:<!--.*?-->\s*)*<(?:\w+:)?MPD[\s>]", start, re.S) is not None


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _children(node, name: str) -> list:
    return [c for c in node if _local(c.tag) == name]


def _child(node, name: str):
    return next(iter(_children(node, name)), None)


def seconds(text: str) -> float:
    """An ISO 8601 duration's."""
    m = re.fullmatch(r"P(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+(?:\.\d+)?)S)?)?", (text or "").strip())
    if not m:
        return 0.0
    d, h, mi, s = (float(x or 0) for x in m.groups())
    return d * 86400 + h * 3600 + mi * 60 + s


def _whole(text, usual: int = 0) -> int:
    return int(text) if re.fullmatch(r"\d{1,18}", text or "") else usual


def _range(text: str) -> tuple[int, int] | None:
    m = re.fullmatch(r"(\d{1,18})-(\d{1,18})", (text or "").strip())
    return (int(m[1]), int(m[2])) if m and int(m[2]) >= int(m[1]) else None


def _fill(template: str, rep, number: int = 0, time: int = 0) -> str:
    values = {"RepresentationID": rep.get("id", ""), "Number": number, "Bandwidth": _whole(rep.get("bandwidth")), "Time": time}

    def put(m):
        if m[0] == "$$":
            return "$"
        value = values.get(m[1])
        if value is None:
            return m[0]
        width = int(m[2]) if m[2] else 0
        return str(value).rjust(min(width, 20), "0") if isinstance(value, int) else str(value)

    return re.sub(r"\$(?:(\w+)(?:%0(\d+)d)?)?\$", put, template)


@dataclass
class _Place:
    """What a Representation has from the levels above it."""

    base: str
    template: dict
    timeline: object
    part: object  # its SegmentList or SegmentBase


def _descend(place: _Place, node, plain: bool) -> _Place:
    base, template, timeline, part = place.base, dict(place.template), place.timeline, place.part
    b = _child(node, "BaseURL")
    if b is not None and (b.text or "").strip():
        base = hls._address(base, b.text.strip(), plain)
    t = _child(node, "SegmentTemplate")
    if t is not None:
        template.update(t.attrib)
        line = _child(t, "SegmentTimeline")
        timeline = line if line is not None else timeline
    for name in ("SegmentList", "SegmentBase"):
        p = _child(node, name)
        part = p if p is not None else part
    return _Place(base, template, timeline, part)


def _media(place: _Place, rep, length: float, plain: bool) -> hls.Media:
    out = hls.Media()
    address = lambda uri: hls._address(place.base, uri, plain)  # noqa: E731
    t = place.template
    if t.get("media"):
        scale = max(1, _whole(t.get("timescale"), 1))
        number = _whole(t.get("startNumber"), 1)
        if t.get("initialization"):
            out.map = hls.Piece(address(_fill(t["initialization"], rep)))
        if place.timeline is not None:
            at = 0
            for s in _children(place.timeline, "S"):
                at = _whole(s.get("t"), at)
                last = _whole(s.get("d"))
                again = int(s.get("r", "0")) if re.fullmatch(r"-?\d{1,9}", s.get("r", "0")) else 0
                if again < 0:  # (to the end)
                    again = max(0, math.ceil((length * scale - at) / last) - 1) if last else 0
                for _ in range(min(again + 1, hls.MAX_PIECES + 1)):
                    out.pieces.append(hls.Piece(address(_fill(t["media"], rep, number, at)), last / scale))
                    number, at = number + 1, at + last
                    if len(out.pieces) > hls.MAX_PIECES:
                        raise hls.StreamError("The stream has too many pieces")
        else:
            each = _whole(t.get("duration")) / scale
            if not each or not length:
                raise hls.StreamError("The stream's playlist can't be read")
            n = math.ceil(length / each - 1e-6)
            if n > hls.MAX_PIECES:
                raise hls.StreamError("The stream has too many pieces")
            out.pieces = [hls.Piece(address(_fill(t["media"], rep, number + i, round(i * each * scale))), each) for i in range(n)]
    elif place.part is not None and _local(place.part.tag) == "SegmentList":
        scale = max(1, _whole(place.part.get("timescale"), 1))
        each = _whole(place.part.get("duration")) / scale
        start = _child(place.part, "Initialization")
        if start is not None:
            out.map = hls.Piece(address(start.get("sourceURL") or ""))
            r = _range(start.get("range"))
            if r:
                out.map.start, out.map.length = r[0], r[1] - r[0] + 1
        for s in _children(place.part, "SegmentURL")[:hls.MAX_PIECES]:
            piece = hls.Piece(address(s.get("media") or ""), each)
            r = _range(s.get("mediaRange"))
            if r:
                piece.start, piece.length = r[0], r[1] - r[0] + 1
            out.pieces.append(piece)
    else:  # one file, with an index of its pieces (or without, and then it's one piece)
        index = _range(place.part.get("indexRange")) if place.part is not None else None
        start = _child(place.part, "Initialization") if place.part is not None else None
        first = _range(start.get("range")) if start is not None else None
        if index:
            out.index, out.lasts = (place.base, *index), length
            out.map = hls.Piece(place.base, 0.0, first[0] if first else 0, (first[1] - first[0] + 1) if first else index[0])
        else:
            out.pieces = [hls.Piece(place.base, length)]
    if not out.pieces and not out.index:
        raise hls.StreamError("The stream's playlist has nothing in it")
    return out


def pieces_in_index(data: bytes, address: str, after: int) -> list[hls.Piece]:
    """The pieces a file's index (a sidx box) lists. after: where the index ends."""
    at = data.find(b"sidx")
    if at < 4:
        raise hls.StreamError("The stream's index can't be read")
    try:
        version = data[at + 4]
        scale, = struct.unpack_from(">I", data, at + 12)
        if version == 0:
            first, = struct.unpack_from(">I", data, at + 20)
            p = at + 24
        else:
            first, = struct.unpack_from(">Q", data, at + 24)
            p = at + 32
        count, = struct.unpack_from(">H", data, p + 2)
        p += 4
        out, where = [], after + first
        for _ in range(count):
            size, lasts, _ = struct.unpack_from(">III", data, p)
            if size >> 31:
                raise hls.StreamError("The stream's index can't be read")  # (an index of indexes)
            out.append(hls.Piece(address, lasts / max(1, scale), where, size & 0x7FFFFFFF))
            where, p = where + (size & 0x7FFFFFFF), p + 12
    except (struct.error, IndexError):
        raise hls.StreamError("The stream's index can't be read") from None
    if not out or len(out) > hls.MAX_PIECES:
        raise hls.StreamError("The stream's index can't be read")
    return out


def variants(text: str, base: str, plain: bool = False) -> list[hls.Variant]:
    """The qualities, the best first, each with its pieces, its sounds and its subtitles."""
    try:
        root = ET.fromstring(text.lstrip("﻿").encode("utf-8"))
    except (ET.ParseError, ValueError):
        raise hls.StreamError("The stream's playlist can't be read") from None
    if _local(root.tag) != "MPD":
        raise hls.StreamError("That isn't a stream's playlist")
    if root.get("type", "static") != "static":
        raise hls.StreamError("This is a live stream. Only finished ones can be downloaded")
    if any(_local(n.tag) == "ContentProtection" for n in root.iter()):
        raise hls.StreamError(hls.PROTECTED)
    periods = _children(root, "Period")
    if len(periods) != 1:
        raise hls.StreamError("The stream changes its format midway, so it can't be joined into one file" if periods else
                              "The stream's playlist has nothing in it")
    period = periods[0]
    length = seconds(period.get("duration", "")) or seconds(root.get("mediaPresentationDuration", ""))
    place = _descend(_descend(_Place(base, {}, None, None), root, plain), period, plain)
    pictures, sounds, texts, unusable = [], [], [], False
    for group in _children(period, "AdaptationSet"):
        inside = _descend(place, group, plain)
        for rep in _children(group, "Representation"):
            kind = (rep.get("mimeType") or group.get("mimeType") or "").lower()
            what = (group.get("contentType") or kind.split("/")[0]).lower()
            here = _descend(inside, rep, plain)
            language, label = group.get("lang", ""), _child(group, "Label")
            name = (label.text or "").strip() if label is not None else ""
            main = any(r.get("value") == "main" for r in _children(group, "Role"))
            if kind == "text/vtt":
                texts.append(hls.Track("", name, language, main, _media(here, rep, length, plain)))
            elif what in ("video", "audio") and kind in ("video/mp4", "audio/mp4"):
                m = _media(here, rep, length, plain)
                codecs = rep.get("codecs") or group.get("codecs") or ""
                rate = _whole(rep.get("bandwidth"))
                if what == "video":
                    pictures.append(hls.Variant("", rate, _whole(rep.get("width") or group.get("width")),
                                                _whole(rep.get("height") or group.get("height")), "", codecs, media=m))
                else:
                    sounds.append((rate, hls.Track("", name, language, main, m)))
            elif what in ("video", "audio"):
                unusable = True
    best: dict[tuple[str, str], tuple[int, hls.Track]] = {}
    for rate, track in sounds:  # (of each language, the best)
        key = (track.language, track.name)
        if key not in best or rate > best[key][0]:
            best[key] = (rate, track)
    tracks = [t for _, t in best.values()]
    if not pictures:
        pictures = [hls.Variant("", rate, 0, 0, "", "mp4a", media=t.media) for rate, t in sounds]
        tracks = []
    if not pictures:
        raise hls.StreamError("The stream's pieces aren't video or sound that can be joined" if unusable else
                              "The stream's playlist has nothing in it")
    if tracks and not any(t.default for t in tracks):
        tracks[0].default = True
    for v in pictures:
        v.sounds, v.texts = tracks, texts
    return sorted(pictures, key=lambda v: (v.height, v.bandwidth), reverse=True)
