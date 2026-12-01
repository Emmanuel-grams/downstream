"""Pieces of streams that look right (as containers: there's no picture or sound in them), and playlists of them."""

from __future__ import annotations

import random
import struct

VIDEO, SOUND = 1, 2
CLOCK = {VIDEO: 90_000, SOUND: 48_000}


def ts(packets: int = 40, seed: int = 1, scrambled: bool = False) -> bytes:
    """MPEG-TS: 188-byte packets."""
    r = random.Random(seed)
    return b"".join(bytes([0x47, 0x41, 0x00, (0x90 if scrambled else 0x10) | n % 16]) + r.randbytes(184) for n in range(packets))


def adts(frames: int = 60, seed: int = 1) -> bytes:
    """Plain AAC, after the ID3 tag streams put first."""
    r = random.Random(seed)
    tag = b"ID3\x04\x00\x00\x00\x00\x00\x0a" + b"PRIV\x00\x00\x00\x00\x00\x00"
    return tag + b"".join(b"\xff\xf1\x50\x80\x10\x1f\xfc" + r.randbytes(121) for _ in range(frames))


def box(kind: bytes, *parts: bytes) -> bytes:
    body = b"".join(parts)
    return struct.pack(">I4s", len(body) + 8, kind) + body


def full(kind: bytes, *parts: bytes, version: int = 0, flags: int = 0) -> bytes:
    return box(kind, struct.pack(">I", version << 24 | flags), *parts)


def mp4_start(track: int = VIDEO, number: int = 1, entry: bytes = b"") -> bytes:
    """What a track's fragmented MP4 starts with."""
    entry = entry or (b"avc1" if track == VIDEO else b"mp4a")
    handler = b"vide" if track == VIDEO else b"soun"
    stbl = box(b"stbl", full(b"stsd", struct.pack(">I", 1), box(entry, bytes(20))), full(b"stts", bytes(4)),
               full(b"stsc", bytes(4)), full(b"stsz", bytes(8)), full(b"stco", bytes(4)))
    trak = box(b"trak", full(b"tkhd", struct.pack(">III", 0, 0, number), bytes(68), flags=3),
               box(b"mdia", full(b"mdhd", struct.pack(">IIII", 0, 0, CLOCK[track], 0), bytes(4)),
                   full(b"hdlr", bytes(4), handler, bytes(13)), box(b"minf", stbl)))
    mvhd = full(b"mvhd", struct.pack(">IIII", 0, 0, 1000, 0), bytes(76), struct.pack(">I", number + 1))
    mvex = box(b"mvex", full(b"trex", struct.pack(">IIIII", number, 1, 0, 0, 0)))
    return box(b"ftyp", b"iso5\0\0\2\0iso5iso6mp41") + box(b"moov", mvhd, trak, mvex)


def mp4_piece(track: int, seconds: float, length: int = 5000, number: int = 1, seed: int = 1, at: int | None = None,
              index: bool = True) -> bytes:
    """A fragment that starts at so many seconds. at: where its file says it begins (older files count from there)."""
    data = random.Random(f"{track}{seconds}{seed}").randbytes(length)
    styp = box(b"styp", b"msdh\0\0\0\0msdh") + (full(b"sidx", bytes(28)) if index else b"")
    when = full(b"tfdt", struct.pack(">Q", int(seconds * CLOCK[track])), version=1)
    if at is None:
        head = full(b"tfhd", struct.pack(">I", number), flags=0x020000)
    else:
        head = full(b"tfhd", struct.pack(">IQ", number, at + len(styp)), flags=1)
    run = full(b"trun", struct.pack(">II", 1, 0), struct.pack(">I", length), flags=0x201)
    size = 8 + len(full(b"mfhd", bytes(4))) + 8 + len(head) + len(when) + len(run)
    run = full(b"trun", struct.pack(">II", 1, size + 8), struct.pack(">I", length), flags=0x201)
    moof = box(b"moof", full(b"mfhd", struct.pack(">I", 7)), box(b"traf", head, when, run))
    return styp + moof + box(b"mdat", data)


def playlist(names, seconds: float = 4.0, start: str = "", more: str = "", live: bool = False) -> bytes:
    lines = ["#EXTM3U", "#EXT-X-VERSION:7", "#EXT-X-TARGETDURATION:6", *([more] if more else []),
             *([f'#EXT-X-MAP:URI="{start}"'] if start else [])]
    for name in names:
        lines += [f"#EXTINF:{seconds:.3f},", name]
    return "\n".join(lines + ([] if live else ["#EXT-X-ENDLIST"])).encode()


def master(*entries: str, sound: str = "", more: str = "") -> bytes:
    """entries: "bandwidth,resolution,address" ("" for no resolution)."""
    lines = ["#EXTM3U", *([more] if more else [])]
    if sound:
        lines.append(f'#EXT-X-MEDIA:TYPE=AUDIO,GROUP-ID="a",NAME="English",DEFAULT=YES,URI="{sound}"')
    for e in entries:
        rate, size, address = e.split(",")
        lines += [f"#EXT-X-STREAM-INF:BANDWIDTH={rate}" + (f",RESOLUTION={size}" if size else "") +
                  (',AUDIO="a"' if sound else ""), address]
    return "\n".join(lines).encode()
