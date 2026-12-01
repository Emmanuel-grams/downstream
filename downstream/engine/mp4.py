"""Fragmented MP4, as streams send it: putting tracks together, and making an ordinary MP4 of the whole.

A stream's pieces are fragments: each says in a `moof` where the samples in its `mdat` are. Once they're all in one file,
complete() writes one index for all of them (a `moov`) at its end and marks the fragments' own as free space. Nothing is
decoded, and no sample moves or changes.
"""

from __future__ import annotations

import os
import struct
from array import array
from dataclasses import dataclass, field

BRANDS = b"isom\0\0\2\0isomiso2iso5iso6mp41mp42"
DROPPED = {b"moof", b"styp", b"sidx", b"ssix", b"emsg", b"prft", b"mfra"}
GAP = 60  # seconds: a longer one is a clock that was set anew, not something missing


class Mp4Error(Exception):
    """It isn't made the way that can be put together."""


def boxes(data, start: int = 0, end: int | None = None):
    """(kind, where it starts, where its contents start, where it ends) of each box in order."""
    end = len(data) if end is None else end
    at = start
    while at + 8 <= end:
        size, kind = struct.unpack_from(">I4s", data, at)
        inside = at + 8
        if size == 1:
            if at + 16 > end:
                raise Mp4Error("cut short")
            size, = struct.unpack_from(">Q", data, at + 8)
            inside = at + 16
        elif size == 0:
            size = end - at
        if size < inside - at or at + size > end:
            raise Mp4Error("cut short")
        yield kind, at, inside, at + size
        at += size
    if at != end:
        raise Mp4Error("cut short")


def box(kind: bytes, *parts: bytes) -> bytes:
    body = b"".join(parts)
    return struct.pack(">I4s", len(body) + 8, kind) + body


def full(kind: bytes, *parts: bytes, version: int = 0, flags: int = 0) -> bytes:
    return box(kind, struct.pack(">I", version << 24 | flags), *parts)


def find(data, kind: bytes, start: int, end: int) -> tuple[int, int, int]:
    for k, at, inside, stop in boxes(data, start, end):
        if k == kind:
            return at, inside, stop
    raise Mp4Error(f"no {kind.decode()}")


def track_number(data, inside: int) -> tuple[int, int]:
    """(where a tkhd's track number is, what it is)"""
    at = inside + (4 + 16 if data[inside] == 1 else 4 + 8)
    return at, struct.unpack_from(">I", data, at)[0]


# ---------------------------------------------------------------------------------------- putting pieces in a file

def start_of(data: bytes) -> bytes:
    """What a stream's file starts with: its own start, without anything that's only about its pieces."""
    at, _, stop = find(data, b"moov", 0, len(data))
    return box(b"ftyp", BRANDS) + data[at:stop]


def join_starts(video: bytes, sound: bytes) -> bytes:
    """One start for a file with both: the video's, with the sound's track as its second."""
    parts = []
    for data, number in ((video, 1), (sound, 2)):
        _, moov, moov_end = find(data, b"moov", 0, len(data))
        track = None
        for kind, at, inside, stop in boxes(data, moov, moov_end):
            if kind == b"trak":
                if track is not None:
                    raise Mp4Error("more than one track")
                t = bytearray(data[at:stop])
                _, head, _ = find(t, b"tkhd", inside - at, len(t))
                where, _ = track_number(t, head)
                struct.pack_into(">I", t, where, number)
                track = bytes(t)
        if track is None:
            raise Mp4Error("no track")
        _, mvex, mvex_end = find(data, b"mvex", moov, moov_end)
        at, inside, stop = find(data, b"trex", mvex, mvex_end)
        t = bytearray(data[at:stop])
        struct.pack_into(">I", t, inside - at + 4, number)
        parts.append((data, moov, moov_end, track, bytes(t)))
    data, moov, moov_end, track, trex = parts[0]
    at, inside, stop = find(data, b"mvhd", moov, moov_end)
    head = bytearray(data[at:stop])
    struct.pack_into(">I", head, len(head) - 4, 3)  # the next free track number
    return box(b"ftyp", BRANDS) + box(b"moov", bytes(head), track, parts[1][3], box(b"mvex", trex, parts[1][4]))


class Join:
    """Fragments, one after the other, in one file."""

    def __init__(self, sequence: int = 0):
        self.sequence = sequence

    def fragment(self, data: bytes, at: int, number: int = 0, was_at: int = 0) -> bytes:
        """A piece, with its fragments' numbers (and their track's, if it gets another) as they are in this file, for byte
        `at` of it. What isn't a fragment (an index, which wouldn't fit any more) is left out. was_at: where in its file
        on the server it starts."""
        out = bytearray()
        for kind, start, inside, stop in boxes(data):
            if kind == b"moof":
                moof = bytearray(data[start:stop])
                self.sequence += 1
                trafs = 0
                for k, a, i, s in boxes(moof, inside - start):
                    if k == b"mfhd":
                        struct.pack_into(">I", moof, i + 4, self.sequence)
                    elif k == b"traf":
                        trafs += 1
                        _, head, _ = find(moof, b"tfhd", i, s)
                        if number:
                            struct.pack_into(">I", moof, head + 4, number)
                        if moof[head + 3] & 1:  # where its samples are is counted from the file's start
                            was, = struct.unpack_from(">Q", moof, head + 8)
                            if was not in (start, was_at + start):
                                raise Mp4Error("its samples are elsewhere")
                            struct.pack_into(">Q", moof, head + 8, at + len(out))
                if number and trafs > 1:
                    raise Mp4Error("more than one track")
                out += moof
            elif kind == b"mdat":
                out += data[start:stop]
        return bytes(out)


def starts_at(data: bytes, start: bytes) -> float:
    """When a piece starts to play, in seconds (by its first fragment's time and its track's clock). -1 if unknown."""
    try:
        _, moov, moov_end = find(start, b"moov", 0, len(start))
        _, trak, trak_end = find(start, b"trak", moov, moov_end)
        _, mdia, mdia_end = find(start, b"mdia", trak, trak_end)
        _, mdhd, _ = find(start, b"mdhd", mdia, mdia_end)
        clock, = struct.unpack_from(">I", start, mdhd + (4 + 16 if start[mdhd] == 1 else 4 + 8))
        _, moof, moof_end = find(data, b"moof", 0, len(data))
        _, traf, traf_end = find(data, b"traf", moof, moof_end)
        _, when, _ = find(data, b"tfdt", traf, traf_end)
        time, = struct.unpack_from(">Q" if data[when] == 1 else ">I", data, when + 4)
        return time / clock if clock else -1.0
    except (Mp4Error, struct.error, IndexError):
        return -1.0


# ---------------------------------------------------------------------------------------- an ordinary file of it

@dataclass
class _Track:
    number: int
    clock: int
    trim: int  # how much of its start isn't played (its edit list's word for it)
    tkhd: bytes
    mdhd: bytes
    media: list[bytes]  # what's in its mdia besides mdhd and minf
    minf: list[bytes]  # and in its minf besides stbl
    stsd: bytes
    defaults: tuple[int, int, int, int]  # which description, duration, size, flags
    sizes: array = field(default_factory=lambda: array("I"))
    lasts: array = field(default_factory=lambda: array("I"))  # how long each sample plays
    shown: array = field(default_factory=lambda: array("i"))  # how much later than it's decoded it's shown
    plain: list[int] = field(default_factory=list)  # which samples playing can start at
    chunks: list[tuple[int, int, int]] = field(default_factory=list)  # where, how many samples, which description
    first: int | None = None
    time: int = 0
    shift: int = 0

    def begin(self, time: int | None) -> None:
        """A fragment starts at this time."""
        if time is None:
            self.first = 0 if self.first is None else self.first
            return
        time += self.shift
        if self.first is None:
            self.first = self.time = time
        delta = time - self.time
        if not delta:
            return
        if -self.clock // 2 <= delta <= GAP * self.clock and self.lasts:  # the sample before it fills the gap
            last = max(0, self.lasts[-1] + delta)
            self.time += last - self.lasts[-1]
            self.lasts[-1] = last
        else:  # its clock was set anew: it goes on from where it was
            self.shift -= delta


def _first_tracks(data: bytes) -> tuple[bytes, dict[int, _Track]]:
    """(mvhd, the tracks) of a stream's start."""
    _, moov, end = find(data, b"moov", 0, len(data))
    at, _, stop = find(data, b"mvhd", moov, end)
    mvhd = data[at:stop]
    defaults = {}
    _, mvex, mvex_end = find(data, b"mvex", moov, end)
    for kind, _, inside, _ in boxes(data, mvex, mvex_end):
        if kind == b"trex":
            number, *rest = struct.unpack_from(">5I", data, inside + 4)
            defaults[number] = tuple(rest)
    tracks = {}
    for kind, _, inside, stop in boxes(data, moov, end):
        if kind != b"trak":
            continue
        at, head, head_end = find(data, b"tkhd", inside, stop)
        number = track_number(data, head)[1]
        _, mdia, mdia_end = find(data, b"mdia", inside, stop)
        m_at, m_in, m_end = find(data, b"mdhd", mdia, mdia_end)
        _, minf, minf_end = find(data, b"minf", mdia, mdia_end)
        _, stbl, stbl_end = find(data, b"stbl", minf, minf_end)
        s_at, _, s_end = find(data, b"stsd", stbl, stbl_end)
        clock, = struct.unpack_from(">I", data, m_in + (20 if data[m_in] == 1 else 12))
        if number in tracks or number not in defaults or not clock:
            raise Mp4Error("its tracks don't add up")
        trim = 0
        for k, _, i, s in boxes(data, inside, stop):
            if k == b"edts":
                _, e, _ = find(data, b"elst", i, s)
                n, = struct.unpack_from(">I", data, e + 4)
                shape = ">QqI" if data[e] == 1 else ">IiI"
                for j in range(min(n, 16)):
                    when = struct.unpack_from(shape, data, e + 8 + j * struct.calcsize(shape))[1]
                    if when >= 0:
                        trim = when
        tracks[number] = _Track(
            number, clock, trim, data[at:head_end], data[m_at:m_end],
            [data[a:s] for k, a, _, s in boxes(data, mdia, mdia_end) if k not in (b"mdhd", b"minf")],
            [data[a:s] for k, a, _, s in boxes(data, minf, minf_end) if k != b"stbl"], data[s_at:s_end], defaults[number])
    if not tracks:
        raise Mp4Error("no track")
    return mvhd, tracks


def _numbers(data, at: int, n: int) -> array:
    out = array("I")
    out.frombytes(data[at:at + 4 * n])
    if len(out) != n:
        raise Mp4Error("cut short")
    out.byteswap()  # (they're big-endian, and Windows isn't)
    return out


def _take(moof: bytes, at: int, tracks: dict[int, _Track], size: int) -> None:
    """Note a fragment's samples. at: where it is in the file."""
    follows = at  # where the samples of one that doesn't say are: after the ones before
    _, inside, _ = next(((k, i, s) for k, _, i, s in boxes(moof)))
    for k, _, traf, traf_end in boxes(moof, inside):
        if k != b"traf":
            continue
        _, h, _ = find(moof, b"tfhd", traf, traf_end)
        flags, number = struct.unpack_from(">II", moof, h)
        flags &= 0xFFFFFF
        t = tracks.get(number)
        if t is None:
            raise Mp4Error("a fragment of another track")
        h += 8
        values = []
        for bit, shape, usual in ((1, ">Q", None), (2, ">I", t.defaults[0]), (8, ">I", t.defaults[1]),
                                  (16, ">I", t.defaults[2]), (32, ">I", t.defaults[3])):
            if flags & bit:
                usual, = struct.unpack_from(shape, moof, h)
                h += struct.calcsize(shape)
            values.append(usual)
        base, description, duration, length, kind = values
        if base is None:
            base = at if flags & 0x20000 else follows
        here = base
        time = None
        for k2, _, i, _ in boxes(moof, traf, traf_end):
            if k2 == b"tfdt":
                time, = struct.unpack_from(">Q" if moof[i] == 1 else ">I", moof, i + 4)
        t.begin(time)
        for k2, _, i, s in boxes(moof, traf, traf_end):
            if k2 != b"trun":
                continue
            run, n = struct.unpack_from(">II", moof, i)
            run &= 0xFFFFFF
            i += 8
            first_kind = kind
            if run & 1:
                here = base + struct.unpack_from(">i", moof, i)[0]
                i += 4
            if run & 4:
                first_kind, = struct.unpack_from(">I", moof, i)
                i += 4
            if not n:
                continue
            columns = [bit for bit in (0x100, 0x200, 0x400, 0x800) if run & bit]
            table = _numbers(moof, i, n * len(columns))
            column = {bit: table[j::len(columns)] for j, bit in enumerate(columns)}
            lasts = column.get(0x100) or array("I", [duration]) * n
            sizes = column.get(0x200) or array("I", [length]) * n
            total = sum(sizes)
            if here < 0 or here + total > size:
                raise Mp4Error("its samples are elsewhere")
            kinds = column.get(0x400)
            base_n = len(t.sizes)
            if kinds is not None:
                t.plain += [base_n + j for j, x in enumerate(kinds) if not x & 0x10000]
            elif not kind & 0x10000:
                t.plain += range(base_n, base_n + n)
            if run & 4 and kinds is None and bool(first_kind & 0x10000) != bool(kind & 0x10000):
                if first_kind & 0x10000:
                    t.plain.remove(base_n)
                else:
                    t.plain.append(base_n)
            t.lasts += lasts
            t.sizes += sizes
            if 0x800 in column:
                t.shown.frombytes(column[0x800].tobytes())  # (signed)
            else:
                t.shown += array("i", [0]) * n
            t.chunks.append((here, n, description))
            t.time += sum(lasts)
            here += total
        follows = here


def _runs(values) -> list[tuple[int, int]]:
    """(how many, of what), in order"""
    out: list[list[int]] = []
    for x in values:
        if out and out[-1][1] == x:
            out[-1][0] += 1
        else:
            out.append([1, x])
    return [(n, x) for n, x in out]


def _table(kind: bytes, rows: list[tuple], shape: str, version: int = 0) -> bytes:
    return full(kind, struct.pack(">I", len(rows)), b"".join(struct.pack(shape, *r) for r in rows), version=version)


def _with_duration(data: bytes, duration: int, before: int) -> bytes:
    """An mvhd, tkhd or mdhd with this duration, which comes after `before` bytes that follow the two dates."""
    version, = struct.unpack_from(">B", data, 8)
    wide = 8 if version == 1 else 4
    dates = [int.from_bytes(data[12 + j * wide:12 + (j + 1) * wide], "big") for j in range(2)]
    at = 12 + 2 * wide
    between, rest = data[at:at + before], data[at + before + wide:]
    v1 = duration > 0xFFFFFFFF or any(x > 0xFFFFFFFF for x in dates)
    head = bytes([1 if v1 else 0]) + data[9:12]
    return box(data[4:8], head, struct.pack(">QQ" if v1 else ">II", *dates), between, struct.pack(">Q" if v1 else ">I", duration), rest)


def _index(mvhd: bytes, tracks: list[_Track]) -> bytes:
    """The moov of an ordinary file."""
    scale, = struct.unpack_from(">I", mvhd, 12 + (16 if mvhd[8] == 1 else 8))
    if not scale:
        raise Mp4Error("no clock")
    seen = {t.number: max(0.0, (t.first - t.trim) / t.clock) for t in tracks}  # when each starts to be seen or heard
    earliest = min(seen.values())
    out, longest = [], 0
    for t in tracks:
        trim = max(0, t.trim - t.first)
        length = t.time - t.first
        waits, plays = round((seen[t.number] - earliest) * scale), max(0, round((length - trim) * scale / t.clock))
        longest = max(longest, waits + plays)
        edits = ([(waits, -1, 0x10000)] if waits else []) + [(plays, trim, 0x10000)]
        wide = any(max(a, b) > 0x7FFFFFFF for a, b, _ in edits)
        edts = box(b"edts", _table(b"elst", edits, ">QqI" if wide else ">IiI", 1 if wide else 0)) if waits or trim else b""
        tables = [t.stsd, _table(b"stts", _runs(t.lasts), ">II")]
        if any(t.shown):
            below = min(t.shown) < 0
            tables.append(_table(b"ctts", _runs(t.shown), ">Ii" if below else ">II", 1 if below else 0))
        if len(t.plain) != len(t.sizes):
            tables.append(_table(b"stss", [(x + 1,) for x in sorted(t.plain)], ">I"))
        groups: list[tuple[int, int, int]] = []
        for j, (_, n, description) in enumerate(t.chunks, 1):
            if not groups or groups[-1][1:] != (n, description):
                groups.append((j, n, description))
        sizes = array("I", t.sizes)
        sizes.byteswap()
        where = [(at,) for at, _, _ in t.chunks]
        far = where and max(where)[0] > 0xFFFFFFFF
        tables += [_table(b"stsc", groups, ">III"), full(b"stsz", struct.pack(">II", 0, len(sizes)), sizes.tobytes()),
                   _table(b"co64", where, ">Q") if far else _table(b"stco", where, ">I")]
        out.append(box(b"trak", _with_duration(t.tkhd, waits + plays, 8), edts, box(
            b"mdia", _with_duration(t.mdhd, length, 4), *t.media, box(b"minf", *t.minf, box(b"stbl", *tables)))))
    return box(b"moov", _with_duration(mvhd, longest, 4), *out)


def _top(f, size: int):
    """(kind, where it starts, where it ends) of a file's boxes."""
    at = 0
    while at < size:
        f.seek(at)
        head = f.read(16)
        if len(head) < 8:
            raise Mp4Error("cut short")
        length, kind = struct.unpack_from(">I4s", head)
        if length == 1 and len(head) == 16:
            length, = struct.unpack_from(">Q", head, 8)
        elif length == 0:
            length = size - at
        if length < 8 or at + length > size:
            raise Mp4Error("cut short")
        yield kind, at, at + length
        at += length


def complete(f) -> bool:
    """Make a file of fragments (open for reading and writing) an ordinary MP4. Mp4Error, with nothing changed, if it
    can't be; False if it's one already."""
    size = f.seek(0, os.SEEK_END)
    top = list(_top(f, size))

    def read(at: int, stop: int) -> bytes:
        if stop - at > 256 * 1024 ** 2:
            raise Mp4Error("too large")
        f.seek(at)
        return f.read(stop - at)

    indexes = [(at, stop) for kind, at, stop in top if kind == b"moov"]
    if not indexes:
        raise Mp4Error("no moov")
    try:
        if not any(kind == b"moof" for kind, _, _ in top):
            return False
        last = read(*indexes[-1])
        if b"mvex" in [k for k, *_ in boxes(last, 8)]:  # (it isn't: Downstream was stopped midway through the below)
            mvhd, tracks = _first_tracks(read(*indexes[0]))
            for kind, at, stop in top:
                if kind == b"moof":
                    _take(read(at, stop), at, tracks, size)
            used = [t for t in tracks.values() if t.sizes]
            if not used:
                raise Mp4Error("there's nothing in it")
            moov = _index(mvhd, used)
            f.seek(size)
            f.write(moov)
            f.flush()
            os.fsync(f.fileno())
            obsolete = indexes
        else:
            obsolete = indexes[:-1]
    except (struct.error, IndexError, OverflowError, ValueError, StopIteration) as e:
        f.seek(size)
        f.truncate()
        raise Mp4Error("it can't be read") from e
    for at, _ in obsolete:
        f.seek(at + 4)
        f.write(b"free")
    for kind, at, _ in top:
        if kind in DROPPED:
            f.seek(at + 4)
            f.write(b"free")
    f.flush()
    return True
