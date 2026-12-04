"""Streams given as DASH manifests (.mpd), and the choice of sounds and subtitles streams have."""

import os
import struct
import time
import unittest
from unittest import mock

from downstream.engine import Status, dash, hls, subtitles
from downstream.ui import dialogs

from . import fake_media as fm
from . import test_hls, test_looks
from .fake_server import FakeServer

BASE = "https://media.example.com/films/one/stream.mpd"


def mpd(inside: str, duration: str = "PT20S", kind: str = "static", more: str = "") -> str:
    return (f'<?xml version="1.0" encoding="utf-8"?>\n<MPD xmlns="urn:mpeg:dash:schema:mpd:2011" type="{kind}" '
            f'mediaPresentationDuration="{duration}">{more}<Period>{inside}</Period></MPD>')


def video(inside: str = "", rates=((800_000, 640, 360), (5_000_000, 1920, 1080)), template: str = "") -> str:
    template = template or ('<SegmentTemplate media="$RepresentationID$/$Number$.m4s" initialization="$RepresentationID$/i.mp4" '
                            'duration="4"/>')
    reps = "".join(f'<Representation id="v{h}" bandwidth="{r}" width="{w}" height="{h}" codecs="avc1.4d">{inside}</Representation>'
                   for r, w, h in rates)
    return f'<AdaptationSet contentType="video" mimeType="video/mp4">{template}{reps}</AdaptationSet>'


def sound(language: str = "en", name: str = "a", more: str = "", rate: int = 128_000) -> str:
    return (f'<AdaptationSet contentType="audio" mimeType="audio/mp4" lang="{language}">{more}'
            f'<SegmentTemplate media="{name}/$Number%03d$.m4s" initialization="{name}/i.mp4" duration="4"/>'
            f'<Representation id="{name}" bandwidth="{rate}" codecs="mp4a.40.2"/></AdaptationSet>')


ONE = ((1, 1, 1),)
SMALL = ((800_000, 640, 360),)


class ManifestTests(unittest.TestCase):
    def refused(self, text: str, base: str = BASE) -> str:
        with self.assertRaises(hls.StreamError) as caught:
            dash.variants(text, base)
        return str(caught.exception)

    def test_what_is_one(self):
        for start in (b"<MPD ", b'<?xml version="1.0"?>\n<MPD>', b"\xef\xbb\xbf<?xml version='1.0'?><!-- made by us -->\n<MPD\n",
                      b"  <ns:MPD "):
            self.assertTrue(dash.looks_like_one(start), start)
        for start in (b"", b"<html>", b"<?xml version='1.0'?><rss>", b"#EXTM3U", b"MPD", b"<MPDX>"):
            self.assertFalse(dash.looks_like_one(start), start)

    def test_numbered_pieces(self):
        found = dash.variants(mpd(video() + sound()), BASE)
        self.assertEqual([v.label for v in found], ["1080p · 5.0 Mb/s", "360p · 800 kb/s"])
        m = found[0].media
        self.assertEqual(m.map.url, "https://media.example.com/films/one/v1080/i.mp4")
        self.assertEqual([p.url.rsplit("/", 2)[1:] for p in m.pieces], [["v1080", f"{n}.m4s"] for n in range(1, 6)])
        self.assertEqual(m.seconds, 20.0)
        (track,) = found[0].sounds
        self.assertEqual((track.language, track.default, track.media.pieces[2].url[-9:]), ("en", True, "a/003.m4s"))

    def test_a_length_that_is_not_whole_pieces(self):
        (v,) = dash.variants(mpd(video(rates=ONE), "PT0H0M21.5S"), BASE)
        self.assertEqual(len(v.media.pieces), 6)
        t = '<SegmentTemplate media="$Number$.m4s" timescale="1000" duration="3999" startNumber="0"/>'
        (v,) = dash.variants(mpd(video(rates=ONE, template=t), "P1DT1S"), BASE)
        self.assertEqual((len(v.media.pieces), v.media.pieces[0].url[-5:]), (21606, "0.m4s"))

    def test_a_timeline(self):
        t = ('<SegmentTemplate media="t-$Time$.m4s" initialization="i.mp4" timescale="10"><SegmentTimeline>'
             '<S t="5" d="20" r="2"/><S d="10"/><S d="40" r="-1"/></SegmentTimeline></SegmentTemplate>')
        (v,) = dash.variants(mpd(video(rates=ONE, template=t)), BASE)
        self.assertEqual([p.url.rsplit("-")[-1] for p in v.media.pieces],
                         ["5.m4s", "25.m4s", "45.m4s", "65.m4s", "75.m4s", "115.m4s", "155.m4s", "195.m4s"])

    def test_a_list_and_one_file_with_an_index(self):
        inside = ('<SegmentList duration="4"><Initialization sourceURL="i.mp4" range="0-99"/>'
                  '<SegmentURL media="a.m4s"/><SegmentURL media="all.mp4" mediaRange="200-299"/></SegmentList>')
        (v,) = dash.variants(mpd(video(inside, ONE, " ")), BASE)
        self.assertEqual((v.media.map.start, v.media.map.length), (0, 100))
        self.assertEqual([(p.start, p.length) for p in v.media.pieces], [(None, None), (200, 100)])
        inside = '<BaseURL>big.mp4</BaseURL><SegmentBase indexRange="900-1099"><Initialization range="0-899"/></SegmentBase>'
        (v,) = dash.variants(mpd(video(inside, ONE, " ")), BASE)
        url = "https://media.example.com/films/one/big.mp4"
        self.assertEqual((v.media.index, v.media.map, v.media.seconds), ((url, 900, 1099), hls.Piece(url, 0.0, 0, 900), 20.0))

    def test_the_index(self):
        def index(version, sizes, first=0):
            head = struct.pack(">II", 1, 1000) + (struct.pack(">II", 0, first) if version == 0 else struct.pack(">QQ", 0, first))
            return fm.full(b"sidx", head, struct.pack(">HH", 0, len(sizes)),
                           *(struct.pack(">III", s, 4000, 0x90000000) for s in sizes), version=version)

        for version in (0, 1):
            pieces = dash.pieces_in_index(index(version, [100, 250, 70], 10), "https://a/b", 1000)
            self.assertEqual([(p.start, p.length, p.seconds) for p in pieces], [(1010, 100, 4.0), (1110, 250, 4.0), (1360, 70, 4.0)])
        for bad in (b"", b"nothing", index(0, []), index(0, [0x80000010]), index(0, [1, 2])[:-6]):
            with self.assertRaises(hls.StreamError):
                dash.pieces_in_index(bad, "https://a/b", 0)

    def test_what_is_refused(self):
        protection = '<ContentProtection schemeIdUri="urn:mpeg:dash:mp4protection:2011" value="cenc"/>'
        for text, why in ((mpd(video(protection)), hls.PROTECTED),
                          (mpd(video().replace("<SegmentTemplate", protection + "<SegmentTemplate", 1)), hls.PROTECTED),
                          (mpd(video(), kind="dynamic"), "live stream"),
                          (mpd(video() + "</Period><Period>" + video()), "changes its format midway"),
                          (mpd(""), "nothing in it"),
                          ("<MPD/>", "nothing in it"), ("<MPD", "can't be read"), ("<rss/>", "isn't a stream's playlist"),
                          (mpd(video().replace("video/mp4", "video/webm")), "aren't video or sound"),
                          (mpd(video(), more="<BaseURL>https://rr1.googlevideo.com/</BaseURL>"), "doesn't allow"),
                          (mpd(video(), more="<BaseURL>file:///c:/</BaseURL>"), "can't be used"),
                          (mpd(video(), "PT9000000S"), "too many pieces"),
                          (mpd(video(), ""), "can't be read")):
            self.assertIn(why, self.refused(text), text[:300])

    def test_names_that_grow(self):
        text = "<!DOCTYPE MPD [<!ENTITY a '" + "a" * 60 + "'>" + "".join(
            f"<!ENTITY {chr(98 + i)} '{('&' + chr(97 + i) + ';') * 20}'>" for i in range(8)) + "]><MPD>&i;</MPD>"
        self.assertIn("can't be read", self.refused(text))

    def test_https_stays_https(self):
        (v,) = dash.variants(mpd(video(rates=ONE), more="<BaseURL>http://cdn.example.com/x/</BaseURL>"), BASE)
        self.assertTrue(v.media.pieces[0].url.startswith("https://cdn.example.com/x/"))

    def test_templates(self):
        rep = {"id": "a b", "bandwidth": "900"}
        for template, filled in (("$RepresentationID$-$Bandwidth$", "a b-900"), ("$Number%05d$.m4s", "00007.m4s"),
                                 ("$$x$Time$", "$x42"), ("$Other$", "$Other$")):
            self.assertEqual(dash._fill(template, rep, 7, 42), filled)


FIRST = ("WEBVTT\nX-TIMESTAMP-MAP=LOCAL:00:00:00.000,MPEGTS:900000\n\nSTYLE\n::cue {}\n\n1\n00:01.000 --> 00:02.500 align:start\n"
         "<v Ann>Hello &amp; <i>welcome</i></v>\nsecond line\n\n00:00:03.000 --> 00:00:06.000\nOver the edge\n")
SECOND = ("WEBVTT\r\nX-TIMESTAMP-MAP=MPEGTS:1260000,LOCAL:00:00:00.000\r\n\r\n00:00:02.000 --> 00:00:03.000\r\nOver the edge\r\n\r\n"
          "00:00:04.000 --> 00:00:05.000\r\nLast\r\n")


class SubtitleTests(unittest.TestCase):
    def test_one_file(self):
        (a, b), offset = subtitles.cues(FIRST)
        self.assertEqual((a, b, offset), ((1.0, 2.5, "Hello & welcome\nsecond line"), (3.0, 6.0, "Over the edge"), 10.0))

    def test_pieces_are_put_on_one_clock(self):
        found = subtitles.join([FIRST, SECOND])
        self.assertEqual(found, [(1.0, 2.5, "Hello & welcome\nsecond line"), (3.0, 7.0, "Over the edge"), (8.0, 9.0, "Last")])
        self.assertEqual(subtitles.srt(found[:1]), "1\n00:00:01,000 --> 00:00:02,500\nHello & welcome\nsecond line\n")
        plain = "WEBVTT\n\n00:01.000 --> 00:02.000\nOnce\n"
        self.assertEqual(subtitles.join([plain, plain]), [(1.0, 2.0, "Once")])

    def test_what_makes_no_sense(self):
        for text in ("", "<tt/>", "WEBVTT", "WEBVTT\n\n00:01 --> 00:02\nNo\n", "\x00\x01"):
            self.assertEqual(subtitles.join([text]), [])


class DashTests(test_hls.StreamTests):
    def tracks(self, kind: str, name: str, n: int = 5) -> list[bytes]:
        track = fm.VIDEO if kind == "v" else fm.SOUND
        pieces = [fm.mp4_piece(track, 4 * i, 4000 if kind == "v" else 700, seed=sum(name.encode())) for i in range(n)]
        self.put(f"film/{name}/i.mp4", fm.mp4_start(track))
        for i, p in enumerate(pieces):
            self.put(f"film/{name}/{i + 1}.m4s" if kind == "v" else f"film/{name}/{i + 1:03d}.m4s", p)
        return pieces

    def test_picture_and_sound_become_one_film(self):
        small, large, sounds = self.tracks("v", "v360"), self.tracks("v", "v1080"), self.tracks("a", "a")
        self.put("film/stream.mpd", mpd(video() + sound()).encode())
        task = self.download(self.at("film/stream.mpd"))
        self.assertOrdinary(task, large, sounds)
        self.assertEqual((task.filename, task.stream["quality"], task.stream["seconds"]), ("film.mp4", "1080p · 5.0 Mb/s", 20.0))
        task = self.download(self.at("film/stream.mpd"), quality=800_000)
        self.assertOrdinary(task, small, sounds)

    def test_its_type_alone_gives_it_away(self):
        pieces = self.tracks("v", "v360")
        self.put("watch", mpd(video(rates=SMALL), more="<BaseURL>film/</BaseURL>").encode())
        for kind in ("application/dash%2Bxml", "text/plain"):
            self.assertOrdinary(self.download(self.at("watch") + "?ctype=" + kind), pieces)

    def test_another_sound(self):
        pieces, english, french = self.tracks("v", "v360"), self.tracks("a", "a"), self.tracks("a", "b")
        self.put("film/stream.mpd", mpd(video(rates=SMALL) + sound("en", "a") + sound("fr", "b")).encode())
        self.assertOrdinary(self.download(self.at("film/stream.mpd")), pieces, english)
        self.assertOrdinary(self.download(self.at("film/stream.mpd"), sound="fr|"), pieces, french)
        self.assertOrdinary(self.download(self.at("film/stream.mpd"), sound="de|"), pieces, english)  # (it has none)

    def test_one_file_with_an_index(self):
        start, pieces = fm.mp4_start(), [fm.mp4_piece(fm.VIDEO, 4 * i, 3000 + i, index=False) for i in range(5)]
        index = fm.full(b"sidx", struct.pack(">IIII", 1, 1000, 0, 0), struct.pack(">HH", 0, len(pieces)),
                        *(struct.pack(">III", len(p), 4000, 0x90000000) for p in pieces))
        self.put("film/big.mp4", start + index + b"".join(pieces))
        inside = (f'<BaseURL>big.mp4</BaseURL><SegmentBase indexRange="{len(start)}-{len(start) + len(index) - 1}">'
                  f'<Initialization range="0-{len(start) - 1}"/></SegmentBase>')
        self.put("film/stream.mpd", mpd(video(inside, SMALL, " ")).encode())
        task = self.download(self.at("film/stream.mpd"))
        self.assertOrdinary(task, pieces)
        self.assertEqual(task.stream["total"], 6)

    def test_protected_ones_are_refused_before_anything_is_saved(self):
        self.put("film/stream.mpd", mpd(video('<ContentProtection schemeIdUri="urn:x"/>')).encode())
        task = self.download(self.at("film/stream.mpd"))
        self.assertEqual((task.status, task.error), (Status.FAILED, hls.PROTECTED))
        self.assertFalse(os.path.exists(task.folder) and os.listdir(task.folder))

    def test_sounds_of_playlists(self):
        pieces = [fm.ts(20, seed=i) for i in range(3)]
        for i, p in enumerate(pieces):
            self.put(f"film/p{i}.ts", p)
        self.put("film/v.m3u8", fm.playlist([f"p{i}.ts" for i in range(3)]))
        for i in range(3):
            self.put(f"film/s{i}.aac", fm.adts(seed=i))
        self.put("film/s.m3u8", fm.playlist([f"s{i}.aac" for i in range(3)]))
        self.put("film/master.m3u8", (
            '#EXTM3U\n#EXT-X-MEDIA:TYPE=AUDIO,GROUP-ID="a",NAME="English",LANGUAGE="en",DEFAULT=YES\n'
            '#EXT-X-MEDIA:TYPE=AUDIO,GROUP-ID="a",NAME="Español",LANGUAGE="es",URI="s.m3u8"\n'
            '#EXT-X-STREAM-INF:BANDWIDTH=900000,AUDIO="a"\nv.m3u8\n').encode())
        task = self.download(self.at("film/master.m3u8"))
        self.assertDownloaded(task, b"".join(pieces))  # (the one that's in with the picture)
        self.assertEqual(self.leftovers(task), ["film.ts"])
        task = self.download(self.at("film/master.m3u8"), sound="es|Español")
        self.assertIn("film (1) (sound).aac", self.leftovers(task))

    def test_subtitles(self):
        self.make(3, name="film/v.m3u8")
        for n, text in enumerate((FIRST, SECOND)):
            self.put(f"film/t{n}.vtt", text.encode())
        self.put("film/t.m3u8", fm.playlist(["t0.vtt", "t1.vtt"]))
        self.put("film/master.m3u8", (
            '#EXTM3U\n#EXT-X-MEDIA:TYPE=SUBTITLES,GROUP-ID="s",NAME="English",LANGUAGE="en",URI="t.m3u8"\n'
            '#EXT-X-MEDIA:TYPE=SUBTITLES,GROUP-ID="s",NAME="English CC",LANGUAGE="en",URI="t.m3u8"\n'
            '#EXT-X-MEDIA:TYPE=SUBTITLES,GROUP-ID="s",NAME="Gone",LANGUAGE="xx",URI="gone.m3u8"\n'
            '#EXT-X-STREAM-INF:BANDWIDTH=900000,SUBTITLES="s"\nv.m3u8\n').encode())
        task = self.download(self.at("film/master.m3u8"))
        self.assertEqual(self.leftovers(task), ["film.ts"])  # (none were asked for)
        task = self.download(self.at("film/master.m3u8"), subtitles="en|English", filename="one")
        self.assertEqual(task.status, Status.COMPLETED, task.error)
        with open(os.path.join(task.folder, "one.en.srt"), "rb") as f:
            got = f.read()
        self.assertTrue(got.startswith(b"\xef\xbb\xbf1\r\n00:00:01,000 --> 00:00:02,500\r\nHello & welcome\r\n"), got[:200])
        self.assertIn(b"00:00:08,000 --> 00:00:09,000\r\nLast\r\n", got)
        self.assertTrue(os.path.exists(os.path.join(task.folder, "one.en.srt:Zone.Identifier")))
        task = self.download(self.at("film/master.m3u8"), subtitles="all", filename="two")
        self.assertEqual(task.status, Status.COMPLETED, task.error)  # (one of them can't be had)
        self.assertLessEqual({"two.en.srt", "two.en English CC.srt", "two.ts"}, set(self.leftovers(task)))
        self.assertTrue(any("(Gone) couldn't be saved" in line for _, line in task.log_lines))

    def test_subtitles_of_a_manifest(self):
        self.tracks("v", "v360")
        self.put("film/en.vtt", FIRST.encode())
        texts = ('<AdaptationSet contentType="text" mimeType="text/vtt" lang="en"><Representation id="t" bandwidth="1">'
                 '<BaseURL>en.vtt</BaseURL></Representation></AdaptationSet>')
        self.put("film/stream.mpd", mpd(video(rates=SMALL) + texts).encode())
        task = self.download(self.at("film/stream.mpd"), subtitles="all")
        self.assertEqual(self.leftovers(task), ["film.en.srt", "film.mp4"])

    def test_what_was_asked_for_is_kept(self):
        self.make(3)
        task = self.download(self.at("show/index.m3u8"), sound="es|", subtitles="all")
        kept = task.to_dict()
        self.assertEqual((kept["sound"], kept["subtitles"]), ("es|", "all"))


class ChoiceTests(test_looks.WindowTests):
    def test_choosing_the_sound_and_subtitles(self):
        with FakeServer() as server:
            texts = ('<AdaptationSet mimeType="text/vtt" lang="en"><Label>English</Label><Representation id="t"><BaseURL>e.vtt</BaseURL>'
                     '</Representation></AdaptationSet><AdaptationSet mimeType="text/vtt" lang="fr"><Representation id="u">'
                     '<BaseURL>f.vtt</BaseURL></Representation></AdaptationSet>')
            server.httpd.blobs["/blob/film/stream.mpd"] = mpd(
                video() + sound("en", "a", "<Label>English</Label>") + sound("fr", "b") + texts, "PT10M").encode()
            server.httpd.blobs["/blob/plain/stream.mpd"] = mpd(video(), "PT10M").encode()
            for look in ("modernized", "legacy"):
                with self.subTest(look):
                    app = self.make(look=look)
                    d = dialogs.AddDialog(app, url=server.url("/blob/film/stream.mpd"))
                    self.wait(d)
                    self.assertEqual(d.info_label.cget("text"), "A stream · 10m 00s · 2 qualities")
                    self.assertEqual((list(d.sound_box.cget("values")), d.sound_var.get()), (["English", "fr"], "English"))
                    self.assertEqual((list(d.text_box.cget("values")), d.text_var.get()),
                                     (["None", "All of them", "English", "fr"], "None"))
                    self.assertTrue(d.sound_box.winfo_ismapped() and d.text_box.winfo_ismapped())
                    self.assertLessEqual(d.winfo_reqwidth(), d.winfo_width())
                    d.sound_var.set("fr")
                    d.text_var.set("All of them")
                    with mock.patch.object(app.manager, "add") as add, mock.patch.object(app, "after_add"):
                        d._submit("queue")
                    task = add.call_args.args[0]
                    self.assertEqual((task.sound, task.subtitles), ("fr|", "all"))
                    d = dialogs.AddDialog(app, url=server.url("/blob/plain/stream.mpd"))
                    self.wait(d)
                    self.assertTrue(d.quality_box.winfo_ismapped())
                    self.assertFalse(d.tracks_row.winfo_ismapped())
                    app.quit()
                    self.app = None

    def wait(self, d) -> None:
        deadline = time.monotonic() + 10
        while not d.info_label.cget("text") or "Checking" in d.info_label.cget("text"):
            self.assertLess(time.monotonic(), deadline)
            self.pump(0.05)


for cls in (ChoiceTests, DashTests):  # (the tests of what they build on run where they're from)
    for name in [n for n in dir(cls) if n.startswith("test_")]:
        if name not in cls.__dict__:
            setattr(cls, name, None)
del cls


if __name__ == "__main__":
    unittest.main()
