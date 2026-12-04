"""Streams given as playlists (.m3u8): reading them, refusing protected ones, fetching the pieces and joining them."""

import io
import os
import struct
import time
import tkinter as tk
import unittest
from unittest import mock

from downstream.engine import Status, hls, mp4, route, streams
from downstream.engine.task import DownloadTask
from downstream.ui import dialogs

from . import fake_media as fm
from .fake_server import FakeServer, payload
from .test_engine import EngineTestCase
from .test_looks import WindowTests as _WindowTests

BASE = "https://media.example.com/films/one/index.m3u8"


class PlaylistTests(unittest.TestCase):
    def refused(self, text, base=BASE, read=hls.media):
        with self.assertRaises(hls.StreamError) as c:
            read(text.decode() if isinstance(text, bytes) else text, base)
        self.assertFalse(c.exception.retryable)
        return str(c.exception)

    def test_what_is_one(self):
        for start, kind, is_one in (
            (b"#EXTM3U\n#EXT-X-VERSION:3", "text/plain", True),
            (b"\xef\xbb\xbf#EXTM3U\r\n#EXT-X-STREAM-INF:BANDWIDTH=1", "", True),
            (b"#EXTM3U\n#EXTINF:12,A song\nsong.mp3\n", "audio/x-mpegurl", False),  # (a list of songs)
            (b"#EXTM3U x-tvg-url=x\n#EXTINF:-1 tvg-id=1,A channel\nhttp://x/1.ts\n", "", False),
            (b"<!doctype html>#EXT-X-", "application/vnd.apple.mpegurl", False),
            (b"", "Application/VND.apple.mpegurl", True),
            (b"", "video/mp4", False),
            (b"#EXTM3U\r\n", "application/vnd.apple.mpegurl", True),  # (the rest hasn't come yet)
        ):
            self.assertEqual(hls.looks_like_one(kind, start), is_one, start)

    def test_qualities_best_first(self):
        text = fm.master("800000,640x360,low.m3u8", "5200000,1920x1080,/hi/a.m3u8?t=1", "128000,,sound.m3u8",
                         "2500000,1280x720,https://other.example.net/mid.m3u8").decode()
        text = text.replace("BANDWIDTH=128000", 'BANDWIDTH=128000,CODECS="mp4a.40.2"')
        self.assertTrue(hls.is_master(text))
        found = hls.variants(text, BASE)
        self.assertEqual([v.label for v in found], ["1080p · 5.2 Mb/s", "720p · 2.5 Mb/s", "360p · 800 kb/s", "128 kb/s"])
        self.assertEqual([v.sound_only for v in found], [False, False, False, True])
        self.assertEqual(found[0].url, "https://media.example.com/hi/a.m3u8?t=1")
        self.assertEqual(found[2].url, "https://media.example.com/films/one/low.m3u8")
        for wanted, height in ((0, 1080), (2_500_000, 720), (2_400_000, 720), (700_000, 360)):
            self.assertEqual(hls.choose(found, wanted).height, height)
        (v,) = hls.variants(fm.master("900000,,v.m3u8", sound="a/s.m3u8").decode(), BASE)
        self.assertEqual((v.audio, v.sound_only, v.label), ("https://media.example.com/films/one/a/s.m3u8", False, "900 kb/s"))

    def test_pieces(self):
        m = hls.media(fm.playlist(["a.ts", "b.ts?x=1", "/c.ts"], 4.5).decode(), BASE)
        self.assertEqual([p.url.rsplit("/", 1)[1] for p in m.pieces], ["a.ts", "b.ts?x=1", "c.ts"])
        self.assertEqual((m.seconds, m.map, m.breaks), (13.5, None, False))
        text = ('#EXTM3U\n#EXT-X-MAP:URI="all.mp4",BYTERANGE="700@0"\n#EXTINF:4\n#EXT-X-BYTERANGE:1000@700\nall.mp4\n'
                '#EXTINF:4\n#EXT-X-BYTERANGE:500\nall.mp4\n#EXT-X-DISCONTINUITY\n#EXT-X-GAP\n#EXTINF:4\ngone.mp4\n#EXTINF:4\n'
                'last.mp4\n#EXT-X-ENDLIST')
        m = hls.media(text, BASE)
        self.assertEqual((m.map.start, m.map.length), (0, 700))
        self.assertEqual([(p.start, p.length) for p in m.pieces], [(700, 1000), (1700, 500), (None, None)])
        self.assertEqual((len(m.pieces), m.breaks, m.seconds), (3, True, 12.0))

    def test_anything_with_a_key_is_refused(self):
        for key in ('METHOD=AES-128,URI="k.bin"', 'METHOD=SAMPLE-AES,URI="skd://x",KEYFORMAT="com.apple.streamingkeydelivery"',
                    'METHOD=SAMPLE-AES-CTR,KEYFORMAT="urn:uuid:edef8ba9-79d6-4ace-a3c8-27dcd51d21ed"', "METHOD=NEW-THING"):
            self.assertEqual(self.refused(fm.playlist(["a.ts"], more="#EXT-X-KEY:" + key)), hls.PROTECTED)
            self.assertEqual(self.refused(fm.master("1,1x1,a.m3u8", more="#EXT-X-SESSION-KEY:" + key), read=hls.variants),
                             hls.PROTECTED)
        hls.media(fm.playlist(["a.ts"], more="#EXT-X-KEY:METHOD=NONE").decode(), BASE)

    def test_what_else_is_refused(self):
        self.assertIn("live", self.refused(fm.playlist(["a.ts"], live=True)))
        self.assertIn("nothing in it", self.refused(fm.playlist([])))
        self.assertIn("isn't a stream's playlist", self.refused("<html>"))
        self.assertIn("can't be used", self.refused(fm.playlist(["file:///c:/x.ts"])))
        self.assertIn("can't be used", self.refused(fm.playlist(["{$base}/x.ts"])))
        text = fm.playlist(["a.mp4"], start="i.mp4").decode().replace("#EXT-X-ENDLIST",
                                                                       '#EXT-X-MAP:URI="j.mp4"\n#EXTINF:4\nb.mp4\n#EXT-X-ENDLIST')
        self.assertIn("changes its format", self.refused(text))

    def test_sites_that_do_not_allow_it(self):
        for url in ("https://www.youtube.com/a.m3u8", "https://manifest.googlevideo.com/x.m3u8", "https://youtu.be/x",
                    "https://usher.ttvnw.net/vod/1.m3u8", "https://TWITCH.tv/x"):
            self.assertIn("doesn't allow", self.refused(fm.playlist(["a.ts"]), url), url)
        self.assertIn("doesn't allow", self.refused(fm.playlist(["https://r1.googlevideo.com/a.ts"])))
        self.assertIn("doesn't allow", self.refused(fm.master("1,1x1,https://x.ttvnw.net/a.m3u8"), read=hls.variants))
        hls.allowed("https://notyoutube.com/a.m3u8")

    def test_https_stays_https(self):
        m = hls.media(fm.playlist(["http://cdn.example.com/a.ts", "http://cdn.example.com:80/b.ts"]).decode(), BASE)
        self.assertEqual([p.url for p in m.pieces], ["https://cdn.example.com/a.ts", "https://cdn.example.com/b.ts"])
        self.assertIn("insecure", self.refused(fm.playlist(["http://cdn.example.com:8080/a.ts"])))
        m = hls.media(fm.playlist(["http://cdn.example.com:8080/a.ts"]).decode(), BASE, True)
        self.assertEqual(m.pieces[0].url, "http://cdn.example.com:8080/a.ts")

    def test_names(self):
        for url, name in (
            ("https://x.example.com/films/big-buck/index.m3u8", "big-buck"),
            ("https://x.example.com/films/Big%20Buck.mp4/playlist.m3u8", "Big Buck"),
            ("https://x.example.com/films/one/hls/master_v2.m3u8", "films"),
            ("https://x.example.com/v/1080p/chunklist_w12345.m3u8", "x.example.com"),
            ("https://x.example.com/v/bigbuckbunny.m3u8", "bigbuckbunny"),
            ("https://x.example.com/v/main-street.m3u8", "main-street"),
            ("https://x.example.com/index.m3u8", "x.example.com"),
        ):
            got = streams.name_for(url, url.rsplit("/", 1)[1])
            if url.endswith("one/hls/master_v2.m3u8"):
                name = "one"
            self.assertEqual(got, name, url)
        self.assertEqual(streams.name_for(BASE, "My film.txt"), "My film")


def samples_of(data: bytes) -> dict[int, list[tuple[float, bytes]]]:
    """Each track's samples, as an ordinary MP4's index has them: (when, in seconds, and the bytes)."""
    _, moov, end = mp4.find(data, b"moov", 0, len(data))
    out = {}
    for kind, _, i, s in mp4.boxes(data, moov, end):
        if kind != b"trak":
            continue
        def table(name, shape, within=None, head=8):
            at, inside, stop = mp4.find(data, name, *within)
            n, = struct.unpack_from(">I", data, inside + head - 4)
            return [struct.unpack_from(shape, data, inside + head + j * struct.calcsize(shape)) for j in range(n)]
        number = mp4.track_number(data, mp4.find(data, b"tkhd", i, s)[1])[1]
        waits = 0
        for k, _, e, e_end in mp4.boxes(data, i, s):
            if k == b"edts":
                for length, when, _ in table(b"elst", ">IiI", (e, e_end)):
                    waits += length / 1000 if when < 0 else 0
        _, mdia, mdia_end = mp4.find(data, b"mdia", i, s)
        _, mdhd, _ = mp4.find(data, b"mdhd", mdia, mdia_end)
        clock, = struct.unpack_from(">I", data, mdhd + 12)
        _, minf, minf_end = mp4.find(data, b"minf", mdia, mdia_end)
        _, stbl, stbl_end = mp4.find(data, b"stbl", minf, minf_end)
        w = (stbl, stbl_end)
        lasts = [x for n, x in table(b"stts", ">II", w) for _ in range(n)]
        sizes = [x for x, in table(b"stsz", ">I", w, 12)]
        groups = table(b"stsc", ">III", w)
        found, time, j = [], waits, 0
        for c, (at,) in enumerate(table(b"stco", ">I", w), 1):
            for _ in range([g for g in groups if g[0] <= c][-1][1]):
                found.append((round(time, 3), data[at:at + sizes[j]]))
                at, time, j = at + sizes[j], time + lasts[j] / clock, j + 1
        assert j == len(sizes) == len(lasts)
        out[number] = found
    return out


def mdat(piece: bytes) -> bytes:
    return piece[piece.index(b"mdat") + 4:]


class OrdinaryTests(unittest.TestCase):
    """Fragmented MP4 becoming an ordinary one."""

    def make(self, *pieces: tuple[int, float], start=None) -> bytes:
        """Pieces (which track, when) after a start."""
        out = start or mp4.join_starts(fm.mp4_start(fm.VIDEO), fm.mp4_start(fm.SOUND))
        join = mp4.Join()
        for n, (track, when) in enumerate(pieces):
            out += join.fragment(fm.mp4_piece(track, when, 400 + n), len(out), track)
        return out

    def complete(self, data: bytes) -> bytes:
        f = io.BytesIO(data)
        with mock.patch.object(mp4, "os", mock.Mock(SEEK_END=2)):
            self.assertTrue(mp4.complete(Openable(f)))
        return f.getvalue()

    def test_every_sample_stays_where_it_was(self):
        data = self.make((1, 0), (2, 0), (1, 4), (2, 4), (1, 8), (2, 8))
        got = self.complete(data)
        self.assertEqual([k for k, *_ in mp4.boxes(got)], [b"ftyp", b"free"] + [b"free", b"mdat"] * 6 + [b"moov"])
        self.assertEqual(len(got) - len(data), len(got) - got.rindex(b"moov") + 4)  # (all that's added is its index)
        found = samples_of(got)
        self.assertEqual([w for w, _ in found[1]], [0, 4, 8])
        self.assertEqual([w for w, _ in found[2]], [0, 4, 8])
        for track, n in ((1, 0), (2, 1)):
            for i, (when, sample) in enumerate(found[track]):
                self.assertEqual(sample, mdat(fm.mp4_piece(track, int(when), 400 + n + 2 * i)))
        f = io.BytesIO(got)
        self.assertFalse(mp4.complete(f))  # it's one already
        self.assertEqual(f.getvalue(), got)

    def test_one_that_starts_late_and_one_that_has_a_gap(self):
        found = samples_of(self.complete(self.make((1, 100), (2, 100.5), (1, 104), (2, 104.5), (1, 120))))
        self.assertEqual([w for w, _ in found[1]], [0, 4, 20])
        self.assertEqual([w for w, _ in found[2]], [0.5, 4.5])

    def test_a_clock_that_starts_over(self):
        found = samples_of(self.complete(self.make((1, 0), (1, 4), (1, 8), (1, 0), (1, 4))))
        times = [w for w, _ in found[1]]
        self.assertEqual(times, sorted(times))
        self.assertEqual((times[:3], times[4] - times[3]), ([0, 4, 8], 4))

    def test_stopped_midway(self):
        data = self.make((1, 0), (2, 0), (1, 4), (2, 4))
        whole = self.complete(data)
        for stop in range(6):
            f = Openable(io.BytesIO(data), writes=stop)
            with mock.patch.object(mp4, "os", mock.Mock(SEEK_END=2)):
                with self.assertRaises(OSError):
                    mp4.complete(f)
                again = io.BytesIO(f.f.getvalue())
                mp4.complete(Openable(again))
            got = again.getvalue()
            self.assertEqual([k for k, *_ in mp4.boxes(got)], [b"ftyp", b"free"] + [b"free", b"mdat"] * 4 + [b"moov"], stop)
            self.assertEqual(samples_of(got), samples_of(whole))

    def test_what_makes_no_sense_stays_as_it_is(self):
        good = self.make((1, 0), (2, 0))
        for bad in (good[:-5], good.replace(b"trex", b"trez"), good.replace(b"tfhd", b"tfhz"), good[:40], b"", b"\x47" * 400,
                    good.replace(b"mdhd", b"mdhz"), good.replace(b"trun\0\0\2\1\0\0\0\1", b"trun\0\0\2\1\xff\xff\xff\xff")):
            f = io.BytesIO(bad)
            with self.assertRaises(mp4.Mp4Error):
                mp4.complete(f)
            self.assertEqual(f.getvalue(), bad)
        f = io.BytesIO(fm.mp4_start())
        self.assertFalse(mp4.complete(f))

    def test_long_and_large_ones(self):
        mvhd, tracks = mp4._first_tracks(fm.mp4_start())
        t = tracks[1]
        t.clock, t.first, t.time = 10_000_000, 0, 10_000_000 * 3600
        t.sizes.append(5)
        t.lasts.append(0)
        t.shown.append(-2)
        t.plain.append(0)
        t.chunks.append((5 * 1024 ** 3, 1, 1))
        got = mp4._index(mvhd, [t])
        _, i, _ = mp4.find(got, b"moov", 0, len(got))
        self.assertIn(struct.pack(">IQ", 1, 5 * 1024 ** 3), got[got.index(b"co64"):])
        at = got.index(b"mdhd") + 4
        self.assertEqual((got[at], struct.unpack_from(">Q", got, at + 24)[0]), (1, 36_000_000_000))
        at = got.index(b"mvhd") + 4
        self.assertEqual((got[at], struct.unpack_from(">I", got, at + 16)[0]), (0, 3_600_000))
        self.assertEqual(got[got.index(b"ctts") + 4], 1)
        self.assertNotIn(b"stss", got)

    def test_its_edit_list(self):
        """What's trimmed off the start (a sound encoder's silence, say) stays trimmed."""
        start = fm.mp4_start(fm.SOUND)
        edts = fm.box(b"edts", fm.full(b"elst", struct.pack(">IIiI", 1, 0, 2048, 0x10000)))
        at = start.index(b"trak") - 4
        size, = struct.unpack_from(">I", start, at)
        moov = start.index(b"moov") - 4
        whole, = struct.unpack_from(">I", start, moov)
        head_end = at + 8 + struct.unpack_from(">I", start, at + 8)[0]
        start = start[:moov] + struct.pack(">I", whole + len(edts)) + start[moov + 4:at] + struct.pack(">I", size + len(edts)) + \
            start[at + 4:head_end] + edts + start[head_end:]
        _, tracks = mp4._first_tracks(start)
        self.assertEqual(tracks[1].trim, 2048)
        got = self.complete(start + mp4.Join().fragment(fm.mp4_piece(fm.SOUND, 0), len(start)))
        at = got.rindex(b"elst") + 4
        self.assertEqual(struct.unpack_from(">IIiI", got, at + 4)[0], 1)
        self.assertEqual(struct.unpack_from(">IIiI", got, at + 4)[2], 2048)


class Openable:
    """A file in memory, which can fail after so many writes."""

    def __init__(self, f, writes=None):
        self.f, self.writes = f, writes

    def write(self, data):
        if self.writes is not None:
            if not self.writes:
                raise OSError("the PC went off")
            self.writes -= 1
        return self.f.write(data)

    def fileno(self):
        return 0

    def __getattr__(self, name):
        return getattr(self.f, name)


class PieceTests(unittest.TestCase):
    def test_kinds(self):
        for data, kind, ending in (
            (fm.ts(), "ts", ".ts"), (fm.adts(), "sound", ".aac"), (fm.mp4_start(), "mp4", ".mp4"),
            (fm.mp4_start(fm.SOUND), "mp4", ".m4a"), (b"\xff\xfb\x90\x00" + bytes(200), "sound", ".mp3"),
            (b"\x0b\x77" + bytes(200), "sound", ".ac3"), (b"WEBVTT\n\n00:00.000 --> 00:01.000", "", None),
            (b"<html><body>Not found", "", None), (b"\x89PNG\r\n\x1a\n" + bytes(200), "", None),
        ):
            self.assertEqual(hls.kind_of(data), kind, data[:8])
            if ending:
                self.assertEqual(hls.ending(data, kind), ending)
                self.assertFalse(hls.protected(data, kind))
        self.assertEqual(hls.kind_of(fm.mp4_piece(fm.VIDEO, 0)), "mp4")

    def test_protection_the_playlist_does_not_mention(self):
        self.assertTrue(hls.protected(fm.ts(scrambled=True), "ts"))
        self.assertTrue(hls.protected(fm.mp4_start(entry=b"encv"), "mp4"))
        self.assertTrue(hls.protected(fm.mp4_start(fm.SOUND, entry=b"enca"), "mp4"))

    def test_joining_two_tracks(self):
        starts = fm.mp4_start(fm.VIDEO), fm.mp4_start(fm.SOUND)
        start = mp4.join_starts(*starts)
        self.assertEqual([k for k, *_ in mp4.boxes(start)], [b"ftyp", b"moov"])
        _, moov, end = mp4.find(start, b"moov", 0, len(start))
        inside = list(mp4.boxes(start, moov, end))
        self.assertEqual([k for k, *_ in inside], [b"mvhd", b"trak", b"trak", b"mvex"])
        numbers = [mp4.track_number(start, mp4.find(start, b"tkhd", i, s)[1])[1] for k, _, i, s in inside if k == b"trak"]
        self.assertEqual(numbers, [1, 2])
        _, mvex, mvex_end = mp4.find(start, b"mvex", moov, end)
        self.assertEqual([int.from_bytes(start[i + 4:i + 8], "big") for k, _, i, _ in mp4.boxes(start, mvex, mvex_end)], [1, 2])
        join, out = mp4.Join(), start
        for track, seconds in ((1, 0), (2, 0), (1, 4), (2, 4)):
            out += join.fragment(fm.mp4_piece(track, seconds, at=0 if track == 2 else None), len(out), track)
        kinds = [k for k, *_ in mp4.boxes(out)]
        self.assertEqual(kinds, [b"ftyp", b"moov"] + [b"moof", b"mdat"] * 4)  # (the indexes are gone)
        seen = []
        for k, at, i, s in mp4.boxes(out):
            if k == b"moof":
                _, mf, _ = mp4.find(out, b"mfhd", i, s)
                _, traf, traf_end = mp4.find(out, b"traf", i, s)
                _, head, _ = mp4.find(out, b"tfhd", traf, traf_end)
                flags = int.from_bytes(out[head + 1:head + 4], "big")
                seen.append((int.from_bytes(out[mf + 4:mf + 8], "big"), int.from_bytes(out[head + 4:head + 8], "big")))
                if flags & 1:
                    self.assertEqual(int.from_bytes(out[head + 8:head + 16], "big"), at)  # its samples are where it says
        self.assertEqual(seen, [(1, 1), (2, 2), (3, 1), (4, 2)])
        self.assertEqual(mp4.starts_at(fm.mp4_piece(fm.SOUND, 2.5), starts[1]), 2.5)
        self.assertEqual(mp4.starts_at(b"nonsense", starts[1]), -1)

    def test_files_that_make_no_sense(self):
        for bad in (b"", b"abc", b"\0\0\0\x04moov", b"\0\0\xff\xffmoov", fm.mp4_start()[:-9], fm.ts()):
            with self.assertRaises(mp4.Mp4Error):
                mp4.join_starts(bad, fm.mp4_start(fm.SOUND))


class StreamTests(EngineTestCase):
    def put(self, name: str, data: bytes) -> None:
        self.server.httpd.blobs[f"/blob/{self.id()}/{name}"] = data

    def at(self, name: str) -> str:
        return f"/blob/{self.id()}/{name}"

    def make(self, n: int = 12, length: int = 40, name: str = "show/index.m3u8", query: str = "") -> bytes:
        """A stream of n pieces; gives what its file should be."""
        folder = name.rsplit("/", 1)[0] + "/" if "/" in name else ""
        pieces = [fm.ts(length, seed=i) for i in range(n)]
        for i, p in enumerate(pieces):
            self.put(f"{folder}p{i}.ts", p)
        self.put(name, fm.playlist([f"p{i}.ts{query}" for i in range(n)]))
        return b"".join(pieces)

    def asked(self, part: str) -> list[str]:
        return [path for path, _ in self.server.seen if self.id() in path and part in path]

    def leftovers(self, task) -> list[str]:
        return sorted(os.listdir(task.folder))

    def test_a_stream_becomes_one_file(self):
        whole = self.make()
        task = self.download(self.at("show/index.m3u8"))
        self.assertDownloaded(task, whole)
        self.assertEqual((task.filename, task.category, task.size, task.downloaded), ("show.ts", "Video", len(whole), len(whole)))
        self.assertEqual(self.leftovers(task), ["show.ts"])
        self.assertEqual((task.progress, task.stream["total"], task.stream["seconds"]), (1.0, 12, 48.0))
        self.assertEqual(len(self.asked("/p")), 12)
        with open(task.path + ":Zone.Identifier", encoding="utf-8") as f:  # (it's marked as from the internet, as any)
            self.assertIn("ZoneId=3", f.read())

    def test_its_type_alone_gives_it_away(self):
        whole = self.make(3)
        self.put("watch", fm.playlist([f"show/p{i}.ts" for i in range(3)]))
        for kind in ("application/vnd.apple.mpegurl", "text/plain", "audio/mpegurl"):
            task = self.download(self.at("watch") + "?ctype=" + kind)
            self.assertDownloaded(task, whole)
        self.assertTrue(task.filename.endswith(".ts"))

    def test_the_best_quality_or_the_chosen_one(self):
        small, large = self.make(3, 20, "s/low.m3u8"), self.make(3, 60, "l/high.m3u8")
        self.put("film/master.m3u8", fm.master("800000,640x360,../s/low.m3u8", "5000000,1920x1080,../l/high.m3u8"))
        task = self.download(self.at("film/master.m3u8"))
        self.assertDownloaded(task, large)
        self.assertEqual((task.filename, task.stream["quality"]), ("film.ts", "1080p · 5.0 Mb/s"))
        task = self.download(self.at("film/master.m3u8"), quality=800_000)
        self.assertDownloaded(task, small)
        self.assertEqual((task.filename, task.stream["quality"]), ("film (1).ts", "360p · 800 kb/s"))
        task = self.download(self.at("film/master.m3u8"), quality=streams.PLAYLIST_ITSELF, filename="list.m3u8")
        self.assertDownloaded(task, self.server.httpd.blobs[self.at("film/master.m3u8")])
        self.assertIsNone(task.stream)

    def test_a_chosen_name(self):
        whole = self.make(2)
        for name, saved in (("Holiday.mkv", "Holiday.ts"), ("Holiday 2.ts", "Holiday 2.ts"), ("v1.2 final", "v1.2 final.ts"),
                            ("index.m3u8", "show.ts")):
            task = self.download(self.at("show/index.m3u8"), filename=name)
            self.assertDownloaded(task, whole)
            self.assertEqual(task.filename, saved)

    def assertOrdinary(self, task, pieces, sounds=()):
        self.assertEqual(task.status, Status.COMPLETED, f"{task.error} {list(task.log_lines)[-6:]}")
        with open(task.path, "rb") as f:
            got = f.read()
        self.assertEqual(task.size, len(got))
        found = samples_of(got)
        self.assertEqual([s for _, s in found[1]], [mdat(p) for p in pieces])
        self.assertEqual([s for _, s in found.get(2, [])], [mdat(p) for p in sounds])
        self.assertNotIn(b"moof", [k for k, *_ in mp4.boxes(got)])
        return found

    def test_fragmented_mp4_and_its_start(self):
        self.put("f/i.mp4", fm.mp4_start())
        pieces = [fm.mp4_piece(fm.VIDEO, 4 * i) for i in range(5)]
        for i, p in enumerate(pieces):
            self.put(f"f/{i}.m4s", p)
        self.put("f/film.m3u8", fm.playlist([f"{i}.m4s" for i in range(5)], start="i.mp4"))
        task = self.download(self.at("f/film.m3u8"))
        self.assertOrdinary(task, pieces)
        self.assertEqual((task.filename, task.stream["total"]), ("film.mp4", 6))
        self.put("f/i.mp4", fm.mp4_start(fm.SOUND))
        task = self.download(self.at("f/film.m3u8"), filename="song.mp4")
        self.assertEqual((task.status, task.filename, task.category), (Status.COMPLETED, "song.m4a", "Music"))

    def test_pieces_that_share_a_file(self):
        start, pieces = fm.mp4_start(), [fm.mp4_piece(fm.VIDEO, 4 * i, 3000 + i) for i in range(6)]
        self.put("f/all.mp4", start + b"".join(pieces))
        lines = [f'#EXTM3U\n#EXT-X-VERSION:7\n#EXT-X-MAP:URI="all.mp4",BYTERANGE="{len(start)}@0"']
        for i, p in enumerate(pieces):
            where = f"@{len(start)}" if i == 0 else ""
            lines.append(f"#EXTINF:4,\n#EXT-X-BYTERANGE:{len(p)}{where}\nall.mp4")
        self.put("f/film.m3u8", "\n".join(lines + ["#EXT-X-ENDLIST"]).encode())
        task = self.download(self.at("f/film.m3u8"))
        self.assertOrdinary(task, pieces)
        self.put("f/film2.m3u8", "\n".join(lines + ["#EXT-X-ENDLIST"]).replace("all.mp4", "all.mp4?norange=1").encode())
        self.settings.max_retries = 1
        task = self.download(self.at("f/film2.m3u8"))
        self.assertEqual(task.status, Status.FAILED)
        self.assertIn("ignored the byte range", task.error)

    def two(self, sound_pieces, sound_start=None, seconds=4):
        self.put("i.mp4", fm.mp4_start())
        pieces = [fm.mp4_piece(fm.VIDEO, seconds * i) for i in range(len(sound_pieces))]
        for i, (v, a) in enumerate(zip(pieces, sound_pieces)):
            self.put(f"v{i}.m4s", v)
            self.put(f"a{i}.x", a)
        if sound_start:
            self.put("ai.mp4", sound_start)
        n = len(pieces)
        self.put("v.m3u8", fm.playlist([f"v{i}.m4s" for i in range(n)], start="i.mp4"))
        self.put("a.m3u8", fm.playlist([f"a{i}.x" for i in range(n)], start="ai.mp4" if sound_start else ""))
        self.put("movie/master.m3u8", fm.master("3000000,1280x720,../v.m3u8", sound="../a.m3u8"))
        return pieces

    def test_sound_of_its_own_is_put_together(self):
        sounds = [fm.mp4_piece(fm.SOUND, 4 * i + 0.1, 900) for i in range(4)]
        pieces = self.two(sounds, fm.mp4_start(fm.SOUND))
        task = self.download(self.at("movie/master.m3u8"))
        found = self.assertOrdinary(task, pieces, sounds)
        self.assertEqual(([w for w, _ in found[1]], [w for w, _ in found[2]]), ([0, 4, 8, 12], [0.1, 4.1, 8.1, 12.1]))
        self.assertEqual((task.filename, self.leftovers(task)), ("movie.mp4", ["movie.mp4"]))
        with open(task.path, "rb") as f:
            got = f.read()
        contents = [got[i:s] for k, _, i, s in mp4.boxes(got) if k == b"mdat"]
        self.assertEqual(contents, [mdat(p) for pair in zip(pieces, sounds) for p in pair])  # (in the order they play)

    def test_sound_that_cannot_be_put_in_is_kept_beside_it(self):
        sounds = [fm.adts(seed=i) for i in range(3)]
        pieces = self.two(sounds)
        task = self.download(self.at("movie/master.m3u8"))
        self.assertOrdinary(task, pieces)
        self.assertEqual(self.leftovers(task), ["movie (sound).aac", "movie.mp4"])
        with open(os.path.join(task.folder, "movie (sound).aac"), "rb") as f:
            self.assertEqual(f.read(), b"".join(sounds))
        self.assertTrue(any("sound is in movie (sound).aac" in line for _, line in task.log_lines))

    def test_protected_ones_are_refused_before_anything_is_saved(self):
        self.put("k/a.ts", fm.ts())
        self.put("k/index.m3u8", fm.playlist(["a.ts"], more='#EXT-X-KEY:METHOD=AES-128,URI="key.bin"'))
        task = self.download(self.at("k/index.m3u8"))
        self.assertEqual((task.status, task.error), (Status.FAILED, hls.PROTECTED))
        self.assertEqual((self.asked("a.ts"), self.asked("key.bin")), ([], []))
        for name, piece in (("ts", fm.ts(scrambled=True)), ("mp4", fm.mp4_start(entry=b"encv"))):
            self.put(f"{name}/a", piece)
            self.put(f"{name}/index.m3u8", fm.playlist(["a"]))
            task = self.download(self.at(f"{name}/index.m3u8"))
            self.assertEqual((task.status, task.error), (Status.FAILED, hls.PROTECTED), name)
            self.assertFalse(os.path.exists(task.path))

    def test_live_ones_and_other_things_are_refused(self):
        self.put("live/index.m3u8", fm.playlist(["a.ts"], live=True))
        task = self.download(self.at("live/index.m3u8"))
        self.assertIn("live stream", task.error)
        self.put("t/a.vtt", b"WEBVTT\n\n00:00.000 --> 00:01.000\nHello, and more of it")
        self.put("t/index.m3u8", fm.playlist(["a.vtt"]))
        task = self.download(self.at("t/index.m3u8"))
        self.assertIn("that can be joined", task.error)
        self.put("page/index.m3u8", b"<!doctype html><title>Sign in</title>")
        task = self.download(self.at("page/index.m3u8") + "?ctype=text/html")
        self.assertEqual((task.status, task.problem), (Status.FAILED, "page"))

    def test_a_list_of_songs_is_a_file(self):
        songs = b"#EXTM3U\n#EXTINF:12,A song\nhttp://127.0.0.1:9/a.mp3\n"
        self.put("songs.m3u8", songs)
        task = self.download(self.at("songs.m3u8"))
        self.assertDownloaded(task, songs)
        self.assertEqual(task.filename, "songs.m3u8")

    def test_pausing_and_going_on(self):
        whole = self.make(10, 400, query="?rate=150000")
        task = self.mgr.create_task(self.server.url(self.at("show/index.m3u8")), connections=2)
        self.mgr.add(task, "now")
        deadline = time.monotonic() + 15
        while task.status != Status.DOWNLOADING or task.stream["done"] < 3:
            self.assertLess(time.monotonic(), deadline, list(task.log_lines))
            time.sleep(0.02)
        self.assertEqual(task.lost_if_stopped, 0)
        total, stretches = task.segment_view()
        self.assertEqual(total, 10)
        self.assertGreaterEqual(sum(end - start + 1 for start, end, _, _ in stretches), 3)
        self.mgr.pause(task)
        self.wait(task)
        self.assertEqual(task.status, Status.PAUSED)
        done, progress, downloaded = task.stream["done"], task.progress, task.downloaded
        self.assertGreater(progress, 0.2)
        self.mgr.save()
        self.mgr.close()
        self.mgr = self.make_manager()  # Downstream closes and opens again
        task = self.mgr.tasks[0]
        self.assertEqual((task.status, task.stream["done"], task.progress), (Status.PAUSED, done, progress))
        self.assertAlmostEqual(task.downloaded, downloaded, delta=80_000)
        before = len(self.asked("/p"))
        self.mgr.resume(task)
        self.wait(task)
        self.assertDownloaded(task, whole)
        self.assertEqual(len(self.asked("/p")) - before, 10 - done, "only what was missing")
        self.assertEqual(self.leftovers(task), ["show.ts"])

    def paused_midway(self, **kw):
        whole = self.make(10, 400, query="?rate=150000")
        task = self.mgr.create_task(self.server.url(self.at("show/index.m3u8")), connections=2, **kw)
        self.mgr.add(task, "now")
        deadline = time.monotonic() + 15
        while task.status != Status.DOWNLOADING or task.stream["done"] < 3:
            self.assertLess(time.monotonic(), deadline, list(task.log_lines))
            time.sleep(0.02)
        self.mgr.pause(task)
        self.wait(task)
        return task, whole

    def test_a_crash_midway_through_joining(self):
        task, whole = self.paused_midway()
        with open(task.part_path, "ab") as f:  # half a piece more than it noted
            f.write(b"half a piece" * 1000)
        self.mgr.resume(task)
        self.wait(task)
        self.assertDownloaded(task, whole)

    def test_the_partial_file_is_gone(self):
        task, whole = self.paused_midway()
        os.remove(task.part_path)
        self.mgr.resume(task)
        self.wait(task)
        self.assertDownloaded(task, whole)
        self.assertTrue(any("what was in it is downloaded again" in line for _, line in task.log_lines))

    def test_the_stream_is_another_one_now(self):
        task, whole = self.paused_midway()
        whole = self.make(7, 30)
        self.mgr.resume(task)
        self.wait(task)
        self.assertDownloaded(task, whole)
        self.assertTrue(any("isn't the same any more" in line for _, line in task.log_lines))

    def test_removing_it_clears_up(self):
        task, whole = self.paused_midway()
        self.assertTrue(os.path.isdir(task.pieces_folder))
        self.mgr.remove([task])
        time.sleep(0.3)
        self.assertTrue(os.path.exists(task.part_path), "it can be put back for a while")
        self.mgr.forget_removed()
        deadline = time.monotonic() + 10
        while os.listdir(task.folder) and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertEqual(os.listdir(task.folder), [])

    def test_downloading_it_again(self):
        whole = self.make(4)
        task = self.download(self.at("show/index.m3u8"))
        self.assertDownloaded(task, whole)
        self.mgr.redownload(task)
        time.sleep(0.3)
        self.wait(task)
        self.assertEqual(task.status, Status.COMPLETED, task.error)
        self.assertEqual(len(self.asked("/p")), 8)

    def test_addresses_that_lapse(self):
        """The site gives out new addresses with the playlist: it's read again, and what's there is kept."""
        whole = self.make(6)
        url = self.at("show/index.m3u8")
        good = self.server.httpd.blobs[url]
        self.server.httpd.blobs[url] = good.replace(b"p4.ts", b"old4.ts")
        task = self.mgr.create_task(self.server.url(url))
        self.mgr.add(task, "now")
        deadline = time.monotonic() + 10
        while task.status != Status.CONNECTING or not task.retry_at:
            self.assertLess(time.monotonic(), deadline, (task.status, list(task.log_lines)))
            time.sleep(0.01)
        self.server.httpd.blobs[url] = good
        self.wait(task)
        self.assertDownloaded(task, whole)
        self.assertTrue(any("(404)" in line for _, line in task.log_lines))

    def test_large_pieces(self):
        whole = self.make(3, 900)
        with mock.patch.object(streams, "LARGE", 50_000):
            task = self.download(self.at("show/index.m3u8"))
        self.assertDownloaded(task, whole)
        self.put("f/i.mp4", fm.mp4_start())
        pieces = [fm.mp4_piece(fm.VIDEO, 4 * i, 90_000 if i else 900) for i in range(3)]
        for i, p in enumerate(pieces):
            self.put(f"f/{i}.m4s", p)
        self.put("f/film.m3u8", fm.playlist([f"{i}.m4s" for i in range(3)], start="i.mp4"))
        with mock.patch.object(streams, "LARGE", 50_000):
            task = self.download(self.at("f/film.m3u8"))
        self.assertOrdinary(task, pieces)

    def test_a_connection_that_was_given_up_on(self):
        """One that wakes up after the download went on without it doesn't touch what's there."""
        self.make(2)
        task = self.download(self.at("show/index.m3u8"))
        job = streams.StreamJob(task)
        job.media, job.items = [hls.Media([hls.Piece(self.server.url(self.at("show/p0.ts")))])], []
        os.makedirs(job.folder, exist_ok=True)
        job.halt.set()
        worker = streams.PieceWorker(job, 1)
        with self.assertRaises(Exception) as c:
            list(worker._fetch(streams.Item(0, 0, job.media[0].pieces[0])))
        self.assertEqual(str(c.exception), "Stopped")
        self.assertEqual(os.listdir(job.folder), [])
        job.close()
        job.items = [streams.Item(0, 0, job.media[0].pieces[0])]
        with open(os.path.join(job.folder, "0-000001"), "wb") as f:
            f.write(fm.ts())
        job._join_more()
        self.assertEqual((job.joined, os.listdir(job.folder)), (0, ["0-000001"]))

    def test_cut_off_pieces_are_fetched_again(self):
        whole = self.make(5, 200, query="?drop=20000")
        task = self.download(self.at("show/index.m3u8"))
        self.assertDownloaded(task, whole)
        self.assertEqual(len(self.asked("/p")), 10)

    def test_a_site_that_allows_few_connections(self):
        whole = self.make(14, 120, query="?maxconn=2&rate=300000")
        task = self.download(self.at("show/index.m3u8"), connections=8)
        self.assertDownloaded(task, whole)
        self.assertTrue(any("continuing with" in line for _, line in task.log_lines), list(task.log_lines))

    def test_a_silent_connection(self):
        whole = self.make(4, 300, query="?hang=30000")
        self.settings.timeout = 30
        start = time.monotonic()
        with mock.patch.object(DownloadTask, "stall_limit", lambda t: 1.0):
            task = self.download(self.at("show/index.m3u8"))
        self.assertDownloaded(task, whole)
        self.assertLess(time.monotonic() - start, 15)

    def test_its_speed_limit(self):
        self.make(6, 400)
        start = time.monotonic()
        task = self.download(self.at("show/index.m3u8"), speed_limit=200_000)
        self.assertEqual(task.status, Status.COMPLETED, task.error)
        self.assertGreater(time.monotonic() - start, 1.2)

    def test_a_clock_that_starts_over(self):
        self.put("f/i.mp4", fm.mp4_start())
        for i in range(4):
            self.put(f"f/{i}.m4s", fm.mp4_piece(fm.VIDEO, 4 * (i % 2)))
        text = fm.playlist([f"{i}.m4s" for i in range(4)], start="i.mp4").replace(
            b"#EXTINF:4.000,\n2.m4s", b"#EXT-X-DISCONTINUITY\n#EXTINF:4.000,\n2.m4s")
        self.put("f/film.m3u8", text)
        task = self.download(self.at("f/film.m3u8"))
        self.assertEqual(task.status, Status.COMPLETED, task.error)
        with open(task.path, "rb") as f:
            times = [w for w, _ in samples_of(f.read())[1]]
        self.assertEqual((len(times), times), (4, sorted(times)))

    def test_one_film_in_one_piece(self):
        whole = fm.mp4_start() + fm.mp4_piece(fm.VIDEO, 0, index=False) + fm.mp4_piece(fm.VIDEO, 4, index=False)
        self.put("f/film.mp4", whole)
        self.put("f/film.m3u8", fm.playlist(["film.mp4"]))
        task = self.download(self.at("f/film.m3u8"))
        self.assertOrdinary(task, [fm.mp4_piece(fm.VIDEO, 0), fm.mp4_piece(fm.VIDEO, 4)])
        self.put("f/two.m3u8", fm.playlist(["film.mp4", "film.mp4?2"]))
        task = self.download(self.at("f/two.m3u8"))
        self.assertIn("films of their own", task.error)

    def test_cookies_stay_with_their_site(self):
        self.make(2)
        with FakeServer() as other:  # the same PC by another name: another site
            other.httpd.blobs["/blob/p0.ts"] = fm.ts()
            self.put("far/index.m3u8", fm.playlist([other.url("/blob/p0.ts", "localhost"), "../show/p1.ts"]))
            task = self.download(self.at("far/index.m3u8"), cookies="session=secret", headers={"X-Token": "secret"},
                                 auth_user="me", auth_password="secret")
            self.assertEqual(task.status, Status.COMPLETED, task.error)
            ((_, sent),) = other.seen
            self.assertNotIn("secret", str(sent))
            self.assertNotIn("authorization", sent)
            near = next(h for path, h in self.server.seen if path.endswith("p1.ts") and self.id() in path)
            self.assertEqual((near["cookie"], near["x-token"]), ("session=secret", "secret"))

    def test_a_site_on_the_internet_does_not_get_at_this_network(self):
        job = streams.StreamJob(DownloadTask("https://media.example.com/a.m3u8", self.tmp, "a.ts"))
        job.task.manager = self.mgr
        for host in ("127.0.0.1", "localhost", "192.168.1.1", "router.local"):
            with self.assertRaises(route.LocalAddress):
                job._check_host(host)
        job._check_host("cdn.example.com")
        self.settings.guard_local = False
        job._check_host("192.168.1.1")

    def test_a_full_disk(self):
        self.make(4)
        real = streams.shutil.disk_usage
        with mock.patch("downstream.engine.task.SPACE_CHECK_EVERY", 1), \
                mock.patch.object(streams.shutil, "disk_usage", lambda p: real(p)._replace(free=1000)):
            task = self.download(self.at("show/index.m3u8"))
        self.assertEqual(task.status, Status.FAILED)
        self.assertIn("left on the disk", task.error)

    def test_what_is_kept_of_one_that_makes_no_sense(self):
        task = DownloadTask("https://x.example.com/a.m3u8", self.tmp, "a.ts")
        task.manager = self.mgr
        good = {"what": "3/12:", "quality": "720p", "total": 3, "done": 1, "bytes": 500, "joined": 400, "seconds": 12.0}
        for bad in ({"total": "many"}, {"done": 4}, {"total": 0, "done": 0}, {"total": 10 ** 9, "done": 10 ** 9}, {"bytes": -1},
                    {"seconds": None}, {"joined": []}):
            data = task.to_dict()
            data.update(stream={**good, **bad}, quality="best")
            again = DownloadTask.from_dict(data)
            self.assertEqual((again.stream, again.quality), (None, 0), bad)
        for bad in ([], "x", 5, {}):
            self.assertIsNone(DownloadTask.from_dict({**task.to_dict(), "stream": bad}).stream)
        again = DownloadTask.from_dict({**task.to_dict(), "stream": good, "quality": 2_500_000})
        self.assertEqual((again.stream, again.quality, again.downloaded, again.stream_done), (good, 2_500_000, 500, {0}))

    def test_preview_while_it_comes(self):
        task = DownloadTask("https://x.example.com/a.m3u8", self.tmp, "a.ts")
        task.manager, task.category = self.mgr, "Video"
        task.stream = {"total": 10, "done": 4, "bytes": 1, "joined": 1024}
        with open(task.part_path, "wb") as f:
            f.write(payload(1024))
        self.assertFalse(task.can_preview())
        task.stream["joined"] = 3 * 1024 ** 2
        self.assertTrue(task.can_preview())


class AddWindowTests(_WindowTests):
    def open(self, look: str, url: str, **kw):
        app = self.make(look=look)
        d = dialogs.AddDialog(app, url=url, **kw)
        deadline = time.monotonic() + 10
        while not d.info_label.cget("text") or "Checking" in d.info_label.cget("text"):
            self.assertLess(time.monotonic(), deadline)
            self.pump(0.05)
        return app, d

    def test_choosing_the_quality(self):
        with FakeServer() as server:
            blobs = server.httpd.blobs
            blobs["/blob/film/master.m3u8"] = fm.master("800000,640x360,low.m3u8", "5000000,1920x1080,high.m3u8")
            for name in ("low", "high"):
                blobs[f"/blob/film/{name}.m3u8"] = fm.playlist([f"{name}{i}.ts" for i in range(100)], 6)
            for look in ("modernized", "legacy"):
                with self.subTest(look):
                    app, d = self.open(look, server.url("/blob/film/master.m3u8"))
                    self.assertEqual(d.info_label.cget("text"), "A stream · 10m 00s · 2 qualities")
                    self.assertEqual(d.name_var.get(), "film.ts")
                    self.assertEqual(list(d.quality_box.cget("values")),
                                     ["1080p · 5.0 Mb/s · about 357.6 MB", "360p · 800 kb/s · about 57.2 MB",
                                      "Only the playlist itself"])
                    self.assertEqual((d.quality_var.get()[:5], d._quality()), ("1080p", 0))
                    self.assertTrue(d.quality_box.winfo_ismapped())
                    d.quality_box.current(1)
                    with mock.patch.object(app.manager, "add") as add, mock.patch.object(app, "after_add"):
                        d._submit("queue")
                    task = add.call_args.args[0]
                    self.assertEqual((task.quality, task.filename, task.category), (800_000, "film.ts", "Video"))
                    app.quit()
                    self.app = None

    def test_the_box_goes_when_it_is_another_link(self):
        with FakeServer() as server:
            server.httpd.blobs["/blob/trip/index.m3u8"] = fm.playlist(["a.ts"], 90)
            app, d = self.open("modernized", server.url("/blob/trip/index.m3u8"), filename="index.m3u8")
            self.assertEqual((d.info_label.cget("text"), d.name_var.get()), ("A stream · 1m 30s", "trip.ts"))
            self.assertEqual(list(d.quality_box.cget("values")), ["As it is", "Only the playlist itself"])
            d.url_var.set(server.url("/file/2000/x.zip"))
            deadline = time.monotonic() + 10
            while "resumable" not in d.info_label.cget("text") and time.monotonic() < deadline:
                self.pump(0.05)
            self.assertFalse(d.quality_box.winfo_ismapped())
            self.assertEqual((d._quality(), d.name_var.get()), (0, "x.zip"))
            server.httpd.blobs["/blob/k/index.m3u8"] = fm.playlist(["a.ts"], more='#EXT-X-KEY:METHOD=AES-128,URI="k"')
            d.url_var.set(server.url("/blob/k/index.m3u8"))
            while "protected" not in d.info_label.cget("text") and time.monotonic() < deadline:
                self.pump(0.05)
            self.assertEqual(d.info_label.cget("text"), hls.PROTECTED + ".")

    def test_how_one_shows_in_the_list(self):
        for look in ("modernized", "legacy"):
            app = self.make(look=look)
            (t,) = self.add_tasks(1)
            t.stream = {"total": 8, "done": 2, "bytes": 3_000_000, "joined": 0, "quality": "720p · 2.5 Mb/s", "seconds": 32.0}
            t.stream_done, t.downloaded, t.status = {0, 5}, 3_000_000, Status.PAUSED
            app.tree.selection_set(t.id)
            app.refresh()
            self.pump(0.2)
            app.update_details()
            stats = app.d_stats.cget("text")
            for text in ("2.9 MB so far", "2 of 8 pieces", "720p · 2.5 Mb/s"):
                self.assertIn(text, stats)
            self.assertEqual(app._progress_text(t), "25%")
            self.assertEqual(t.segment_view(), (8, [(0, 0, 1, False), (5, 5, 6, False)]))
            t.status, t.joining = Status.DOWNLOADING, True
            self.assertEqual(app.status_text(t), "Joining the pieces…")
            app.quit()
            self.app = None


for name in [n for n in dir(_WindowTests) if n.startswith("test_")]:
    if name not in AddWindowTests.__dict__:
        setattr(AddWindowTests, name, None)

del _WindowTests  # (its own tests run in test_looks)


if __name__ == "__main__":
    unittest.main()
