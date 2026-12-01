"""A stream's subtitles (WebVTT, usually in pieces) as one .srt file, which every player reads."""

from __future__ import annotations

import html
import re

_TIME = re.compile(r"(?:(\d{1,3}):)?(\d{2}):(\d{2})[.,](\d{3})")
_CUE = re.compile(rf"^\s*({_TIME.pattern})\s+-->\s+({_TIME.pattern})")
MOST = 100_000


def _seconds(text: str) -> float:
    m = _TIME.match(text.strip())
    h, mi, s, ms = (int(x or 0) for x in m.groups())
    return h * 3600 + mi * 60 + s + ms / 1000


def cues(text: str) -> tuple[list[tuple[float, float, str]], float | None]:
    """(when each starts and ends and what it says, how its times relate to the stream's clock: None if it doesn't say)"""
    offset, out = None, []
    m = re.search(r"X-TIMESTAMP-MAP\s*=\s*(.+)", text)
    if m:
        mpeg = re.search(r"MPEGTS:(\d{1,12})", m[1])
        local = re.search(r"LOCAL:([\d:.]+)", m[1])
        if mpeg and local and _TIME.match(local[1]):
            offset = int(mpeg[1]) / 90000 - _seconds(local[1])
    for block in re.split(r"\n\s*\n", text.replace("\r\n", "\n").replace("\r", "\n").lstrip("﻿")):
        lines = block.split("\n")
        for i, line in enumerate(lines[:3]):
            c = _CUE.match(line)
            if c:
                said = "\n".join(x for x in (html.unescape(re.sub(r"<[^>]{0,200}>", "", l)).strip() for l in lines[i + 1:]) if x)
                if said:
                    out.append((_seconds(c[1]), _seconds(c[6]), said))
                break
        if len(out) >= MOST:
            break
    return out, offset


def join(texts: list[str]) -> list[tuple[float, float, str]]:
    """All the pieces', in order, each once (a cue that goes on over the end of a piece is in both)."""
    first: float | None = None
    found: dict[tuple[float, str], tuple[float, float, str]] = {}
    for text in texts:
        some, offset = cues(text)
        if offset is not None and first is None:
            first = offset
        shift = offset - first if offset is not None and first is not None else 0.0
        for start, end, said in some:
            key = (round(start + shift, 2), said)
            if key not in found or found[key][1] < end + shift:
                found[key] = (max(0.0, start + shift), max(0.0, end + shift), said)
    out: list[tuple[float, float, str]] = []
    for start, end, said in sorted(found.values()):
        if out and out[-1][2] == said and start - out[-1][1] < 0.05 and start >= out[-1][0]:
            out[-1] = (out[-1][0], max(out[-1][1], end), said)  # (cut in two where the pieces meet)
        else:
            out.append((start, end, said))
    return out


def _stamp(t: float) -> str:
    ms = round(t * 1000)
    return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}"


def srt(all_of_them: list[tuple[float, float, str]]) -> str:
    return "\n".join(f"{n}\n{_stamp(a)} --> {_stamp(b)}\n{said}\n" for n, (a, b, said) in enumerate(all_of_them, 1))
