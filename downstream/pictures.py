"""A picture of each download, for its tile: Windows' own thumbnail of the finished file (as Explorer shows), the picture the
page it came from names for itself (og:image, as chat apps show for a link), or a podcast feed's artwork.

Pictures are read by Windows (its Imaging Component, and the shell for thumbnails) in a process of its own, which serves one
request after another while there are any: a picture that's made to break a reader breaks that process, not Downstream. What's
made of it is a plain PNG, which is all Tk is ever given.

They're kept in the data folder, encrypted for this Windows account (they show what was downloaded), and go with the download.
Nothing is fetched while requests are private, or with Settings > Automatic's "Fetch a picture…" off; the requests go the way the
downloads do (Tor, a proxy, the VPN), and a page on the internet can't lead to a picture on this network.
"""

from __future__ import annotations

import base64
import collections
import ctypes
import html.parser
import json
import logging
import os
import queue
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
import zlib
from pathlib import Path

from .winapi import IS_WINDOWS, protect_secret, unprotect_secret

log = logging.getLogger(__name__)

PAGE_MOST = 1536 * 1024  # bytes of a page that are read for its picture
IMAGE_MOST = 6 * 1024 ** 2
SMALLEST = 48  # pixels a picture's shorter side must have
ONE_REQUEST = 20.0  # seconds the reading process may take over one
IDLE = 60.0  # seconds it waits for more before it ends
AGAIN = 7 * 86400  # seconds before a page that had no picture is asked again
FILES_OF = ("Video", "Images", "Music", "Documents", "Programs")  # categories whose finished files Windows can show


# --------------------------------------------------------------------------- PNG

def png(width: int, height: int, rgba: bytes) -> bytes:
    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)

    stride = width * 4
    raw = b"".join(b"\x00" + rgba[y * stride:(y + 1) * stride] for y in range(height))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)) +
            chunk(b"IDAT", zlib.compress(raw, 6)) + chunk(b"IEND", b""))


def png_size(data: bytes) -> tuple[int, int] | None:
    if data[:8] != b"\x89PNG\r\n\x1a\n" or data[12:16] != b"IHDR":
        return None
    return struct.unpack(">II", data[16:24])


# --------------------------------------------------------------------------- reading pictures (in the reading process)

class _Windows:
    """Windows' Imaging Component, and the shell's thumbnails."""

    def __init__(self):
        from ctypes import wintypes

        from . import com

        self.com = com
        ctypes.windll.ole32.CoInitializeEx(None, 0x2)
        self.factory = com.create_instance("{CACAF262-9370-4615-A13B-9F5539DA4C0A}", "{EC5EC8A9-C395-4314-9C77-54D7A935FF70}")
        self.bgra = com.guid("{6FDDC324-4E03-4BFE-B185-3D77768DC90F}")  # GUID_WICPixelFormat32bppBGRA
        self.wintypes = wintypes

    def _out(self, index: int, *args, types=()) -> "object":
        p = ctypes.c_void_p()
        self.factory.call(index, (*types, ctypes.POINTER(ctypes.c_void_p)), *args, ctypes.byref(p))
        return self.com.ComPtr(p)

    def image(self, path: str):
        """A picture file's first frame."""
        decoder = self._out(3, path, None, 0x80000000, 0, types=(ctypes.c_wchar_p, ctypes.c_void_p, ctypes.c_ulong, ctypes.c_int))
        with decoder:
            frame = ctypes.c_void_p()
            decoder.call(13, (ctypes.c_uint, ctypes.POINTER(ctypes.c_void_p)), 0, ctypes.byref(frame))
        return self.com.ComPtr(frame)

    def thumbnail(self, path: str, size: int, icons: bool):
        """Explorer's thumbnail of a file (or its icon, with icons). (the picture, whether it's an icon)"""
        shell = ctypes.windll.shell32
        shell.SHCreateItemFromParsingName.argtypes = [ctypes.c_wchar_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
        item = ctypes.c_void_p()
        hr = shell.SHCreateItemFromParsingName(path, None, ctypes.byref(self.com.guid("{BCC18B79-BA16-442F-80C4-8A59C30C463B}")),
                                               ctypes.byref(item))
        if hr:
            raise OSError(f"no shell item ({hr & 0xFFFFFFFF:#x})")

        class SIZE(ctypes.Structure):
            _fields_ = [("cx", ctypes.c_long), ("cy", ctypes.c_long)]

        hbm = ctypes.c_void_p()
        icon = False
        with self.com.ComPtr(item) as factory:
            try:
                factory.call(3, (SIZE, ctypes.c_int, ctypes.POINTER(ctypes.c_void_p)), SIZE(size, size), 0x8 | 0x1, ctypes.byref(hbm))
            except OSError:
                if not icons:
                    raise
                factory.call(3, (SIZE, ctypes.c_int, ctypes.POINTER(ctypes.c_void_p)), SIZE(size, size), 0x4 | 0x1, ctypes.byref(hbm))
                icon = True
        try:
            source = self._out(21, hbm, None, 1 if icon else 2, types=(ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int))
        finally:
            ctypes.windll.gdi32.DeleteObject(hbm)
        return source, icon

    def size(self, source) -> tuple[int, int]:
        w, h = ctypes.c_uint(), ctypes.c_uint()
        source.call(3, (ctypes.POINTER(ctypes.c_uint), ctypes.POINTER(ctypes.c_uint)), ctypes.byref(w), ctypes.byref(h))
        return w.value, h.value

    def pixels(self, source, w: int, h: int, clip: tuple[int, int, int, int] | None = None) -> bytes:
        """Its pixels, in 32-bit BGRA, scaled to w x h (and then cut to the clip: x, y, width, height)."""
        with self._out(10) as converter:
            converter.call(8, (ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, ctypes.c_double, ctypes.c_int),
                           source.ptr, ctypes.byref(self.bgra), 0, None, 0.0, 0)
            with self._out(11) as scaler:
                scaler.call(8, (ctypes.c_void_p, ctypes.c_uint, ctypes.c_uint, ctypes.c_int), converter.ptr, w, h, 3)  # (Fant)

                class RECT(ctypes.Structure):
                    _fields_ = [("x", ctypes.c_int), ("y", ctypes.c_int), ("w", ctypes.c_int), ("h", ctypes.c_int)]

                x, y, cw, ch = clip or (0, 0, w, h)
                buf = ctypes.create_string_buffer(cw * ch * 4)
                scaler.call(7, (ctypes.c_void_p, ctypes.c_uint, ctypes.c_uint, ctypes.c_void_p), ctypes.byref(RECT(x, y, cw, ch)),
                            cw * 4, cw * ch * 4, buf)
                return buf.raw


def _rgba(bgra: bytes) -> bytearray:
    out = bytearray(bgra)
    out[0::4], out[2::4] = bgra[2::4], bgra[0::4]
    return out


def _round(rgba: bytearray, w: int, h: int, r: int) -> None:
    """Rounded corners, softened a pixel."""
    for cy in range(r):
        for cx in range(r):
            d = ((r - cx - 0.5) ** 2 + (r - cy - 0.5) ** 2) ** 0.5
            cover = max(0.0, min(1.0, r - d + 0.5))
            if cover >= 1.0:
                continue
            for x, y in ((cx, cy), (w - 1 - cx, cy), (cx, h - 1 - cy), (w - 1 - cx, h - 1 - cy)):
                i = (y * w + x) * 4 + 3
                rgba[i] = int(rgba[i] * cover)


def _fill(win: _Windows, source, w: int, h: int, icon: bool) -> bytearray:
    """The picture made w x h: a landscape one cut to fill it; a square one, or an icon, whole in the middle of its own
    colour."""
    sw, sh = win.size(source)
    if min(sw, sh) < (16 if icon else SMALLEST):
        raise ValueError("too small")
    if not icon and sw / sh >= 1.3:
        scale = max(w / sw, h / sh)
        tw, th = max(w, round(sw * scale)), max(h, round(sh * scale))
        return _rgba(win.pixels(source, tw, th, ((tw - w) // 2, (th - h) // 2, w, h)))
    side = round(h * (0.62 if icon else 1.0))
    scale = min(side / sh, w / sw)
    iw, ih = max(1, round(sw * scale)), max(1, round(sh * scale))
    inner = _rgba(win.pixels(source, iw, ih))
    n = iw * ih
    if icon:
        back = (0, 0, 0, 0)
    else:  # (the picture's own colour, darker, either side of it)
        r, g, b = (sum(inner[i::4]) // n for i in range(3))
        back = (int(r * 0.45), int(g * 0.45), int(b * 0.45), 255)
    out = bytearray(bytes(back) * (w * h))
    x0, y0 = (w - iw) // 2, (h - ih) // 2
    for y in range(ih):
        out[((y0 + y) * w + x0) * 4:((y0 + y) * w + x0 + iw) * 4] = inner[y * iw * 4:(y + 1) * iw * 4]
    return out


def serve(stdin, stdout) -> int:
    """The reading process: a request a line, an answer a line (JSON)."""
    win = _Windows()
    for line in stdin:
        try:
            ask = json.loads(line)
            if ask.get("kind") == "file":
                source, icon = win.thumbnail(ask["path"], int(ask.get("ask", 256)), bool(ask.get("icons")))
            else:
                source, icon = win.image(ask["path"]), False
            with source:
                answer = {"ok": True, "icon": icon, "pictures": {}}
                for w, h, r in ask["sizes"]:
                    rgba = _fill(win, source, int(w), int(h), icon)
                    if r:
                        _round(rgba, int(w), int(h), int(r))
                    answer["pictures"][f"{w}x{h}x{r}"] = base64.b64encode(png(int(w), int(h), bytes(rgba))).decode()
        except Exception as e:  # noqa: BLE001 - a picture that can't be read is only that
            answer = {"ok": False, "why": str(e)[:200]}
        stdout.write(json.dumps(answer) + "\n")
        stdout.flush()
    return 0


def main() -> int:
    """`--pictures`: serve on the handles this process was given."""
    import msvcrt

    k = ctypes.windll.kernel32
    k.GetStdHandle.restype = ctypes.c_void_p
    stdin = sys.stdin if sys.stdin is not None else os.fdopen(msvcrt.open_osfhandle(k.GetStdHandle(-10), os.O_RDONLY), "r", encoding="utf-8")
    stdout = sys.stdout if sys.stdout is not None else os.fdopen(msvcrt.open_osfhandle(k.GetStdHandle(-11), 0), "w", encoding="utf-8")
    return serve(stdin, stdout)


class Reader:
    """The parent's side: starts the reading process when there's something for it, and ends it when there isn't."""

    def __init__(self):
        self._p: subprocess.Popen | None = None
        self._last = 0.0
        self._lock = threading.Lock()

    def ask(self, request: dict) -> dict | None:
        with self._lock:
            for attempt in (1, 2):
                p = self._start()
                if p is None:
                    return None
                try:
                    p.stdin.write(json.dumps(request) + "\n")
                    p.stdin.flush()
                    answer = self._read(p)
                except (OSError, ValueError):
                    answer = None
                self._last = time.monotonic()
                if answer is not None:
                    return answer
                self._end()  # (it ended, or hung: it's started afresh for the next one)
                if attempt == 2 or not request.get("again", True):
                    return None
            return None

    def _read(self, p) -> dict | None:
        got: list = []
        reader = threading.Thread(target=lambda: got.append(p.stdout.readline()), daemon=True)
        reader.start()
        reader.join(ONE_REQUEST)
        if not got or not got[0]:
            return None
        return json.loads(got[0])

    def _start(self):
        if self._p is not None and self._p.poll() is None:
            return self._p
        self._end()  # (one that ended by itself: its pipes)
        if not IS_WINDOWS:
            return None
        from .winapi import launch_target

        exe, first = launch_target()
        here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        try:
            self._p = subprocess.Popen([exe, *first, "--pictures"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                       text=True, encoding="utf-8", creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                                       cwd=None if getattr(sys, "frozen", False) else here)
        except OSError as e:
            log.info("Pictures can't be read: %s", e)
            self._p = None
        return self._p

    def idle(self) -> None:
        with self._lock:
            if self._p is not None and time.monotonic() - self._last > IDLE:
                self._end()

    def _end(self) -> None:
        p, self._p = self._p, None
        if p is not None:
            try:
                p.stdin.close()
            except OSError:
                pass
            try:
                p.wait(1.0)
            except subprocess.TimeoutExpired:
                p.kill()
                p.wait(5.0)
            try:
                p.stdout.close()
            except OSError:
                pass

    close = _end


# --------------------------------------------------------------------------- a page's picture

class _Head(html.parser.HTMLParser):
    NAMES = ("og:image:secure_url", "og:image", "og:image:url", "twitter:image", "twitter:image:src")

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.found: dict[str, str] = {}
        self.done = False

    def handle_starttag(self, tag, attrs):
        if self.done:  # (what's in its body isn't the page's own)
            return
        a = {k.lower(): (v or "") for k, v in attrs}
        if tag == "meta":
            key = (a.get("property") or a.get("name") or a.get("itemprop") or "").lower()
            if key in self.NAMES or key in ("thumbnailurl", "image"):
                self.found.setdefault(key, a.get("content", ""))
        elif tag == "link" and "image_src" in a.get("rel", "").lower():
            self.found.setdefault("image_src", a.get("href", ""))
        elif tag == "body":
            self.done = True

    def handle_endtag(self, tag):
        if tag == "head":
            self.done = True


def page_picture(page: str, base: str) -> str:
    """The address of the picture a page names for itself ("" if none)."""
    head = _Head()
    try:
        for start in range(0, len(page), 32768):
            head.feed(page[start:start + 32768])
            if head.done:
                break
    except Exception:  # noqa: BLE001 - what's broken is only not read
        pass
    for key in (*_Head.NAMES, "image_src", "thumbnailurl", "image"):
        value = head.found.get(key, "").strip()
        if value:
            url = urllib.parse.urljoin(base, value)
            if url.lower().startswith(("http://", "https://")) and len(url) < 4000 and not any(ord(c) < 33 for c in url):
                return url
    return ""


def looks_like_a_picture(start: bytes) -> bool:
    return start[:8] == b"\x89PNG\r\n\x1a\n" or start[:3] == b"\xff\xd8\xff" or start[:6] in (b"GIF87a", b"GIF89a") or \
        (start[:4] == b"RIFF" and start[8:12] == b"WEBP") or start[:2] == b"BM" or start[4:12] in (b"ftypavif", b"ftypheic")


# --------------------------------------------------------------------------- what Downstream keeps

class Pictures:
    """The downloads' pictures: found when they're first wanted, kept, and forgotten with the download."""

    def __init__(self, manager, folder: Path):
        self.manager, self.folder = manager, folder
        self.reader = Reader()
        self.version = 0  # (goes up when there's a picture more)
        self._lock = threading.Lock()
        self._kept: collections.OrderedDict[str, dict | None] = collections.OrderedDict()  # (the last ones used)
        # id -> {"from", "icon", "pictures": {"WxHxR": png}, "tried": whether its file's own was tried} or {"none": when, "from"}
        self._asked: set[str] = set()
        self._jobs: queue.Queue = queue.Queue()
        self._thread: threading.Thread | None = None
        self._closed = False
        self._tidied = False

    # ---- asking

    def get(self, task, w: int, h: int, r: int) -> tuple[bytes, bool] | None:
        """Its picture at that size (PNG, whether it's an icon), or None for now (it's looked for, where it can be)."""
        kept = self._load(task.id)
        if kept and "pictures" in kept:
            if kept["from"] != "file" and not self._fetching():  # (turned off: a page's isn't shown either)
                return None
            data = kept["pictures"].get(f"{w}x{h}x{r}")
            if data is None or self._better_due(task, kept):
                self._want(task, (w, h, r))
            return (data, kept["icon"]) if data is not None else None
        sources = self._sources(task)
        if sources and (kept is None or "+".join(sources) != kept.get("from") or time.time() - kept.get("none", 0) > AGAIN):
            self._want(task, (w, h, r))
        return None

    def _better_due(self, task, kept: dict) -> bool:
        """Its file's own picture is still to be tried (it beats the page's)."""
        return kept["from"] != "file" and not kept.get("tried") and "file" in self._sources(task)

    def _fetching(self) -> bool:
        s = self.manager.settings
        return s.fetch_pictures and not s.private_requests  # (nothing is fetched while requests are private)

    def _sources(self, task) -> list[str]:
        """Where its picture could come from now, best first: "file" (Windows' thumbnail of it), "feed", "page"."""
        from .engine import Status

        out = []
        if task.status == Status.COMPLETED and task.category in FILES_OF and os.path.isfile(task.path):
            out.append("file")
        if self._fetching():
            if task.picture_url:
                out.append("feed")
            elif task.referer.lower().startswith(("http://", "https://")):
                out.append("page")
        return out

    def _want(self, task, size: tuple[int, int, int]) -> None:
        key = (task.id, size)
        with self._lock:
            if key in self._asked or self._closed:
                return
            self._asked.add(key)
            if self._thread is None or not self._thread.is_alive():
                self._thread = threading.Thread(target=self._work, daemon=True, name="ds-pictures")
                self._thread.start()
        self._jobs.put((task, size))

    def forget(self, task_id: str) -> None:
        with self._lock:
            self._kept.pop(task_id, None)
            self._asked = {k for k in self._asked if k[0] != task_id}
        try:
            (self.folder / f"{task_id}.dat").unlink(missing_ok=True)
        except OSError:
            pass

    def close(self) -> None:
        self._closed = True
        self._jobs.put(None)
        self.reader.close()

    # ---- finding

    def _work(self) -> None:
        if not self._tidied:
            self._tidied = True
            self._tidy()
        while not self._closed:
            try:
                job = self._jobs.get(timeout=IDLE / 2)
            except queue.Empty:
                self.reader.idle()
                continue
            if job is None:
                return
            task, size = job
            try:
                self._make(task, size)
            except Exception:  # noqa: BLE001 - one picture less, that's all
                log.exception("A download's picture")
            finally:
                with self._lock:
                    self._asked.discard((task.id, size))

    def _make(self, task, size: tuple[int, int, int]) -> None:
        if self.manager.get(task.id) is None:
            return
        kept = self._load(task.id)
        have = kept.get("pictures") if kept else None
        sizes = sorted({size} | {tuple(map(int, k.split("x"))) for k in (have or ()) if not k.endswith("x0")}, reverse=True)
        if have and self._better_due(task, kept):  # (its file's own, if Windows has one, in place of the page's)
            got = self._try(task, "file", sizes, icons=task.category == "Programs")
            if got is None:
                kept = {**kept, "tried": True}
                self._keep(task.id, kept)
                if "x".join(map(str, size)) in have:
                    return
                got = self._try(task, "kept", sizes, kept=kept)
        elif have:  # (another size of the one there is)
            got = self._try(task, "kept", sizes, kept=kept)
        else:
            sources = self._sources(task)
            got = None
            for source in sources:
                last = source == sources[-1]
                got = self._try(task, source, sizes, icons=source == "file" and (last or task.category == "Programs"))
                if got is not None:
                    break
            if got is None:
                if sources:
                    self._keep(task.id, {"none": time.time(), "from": "+".join(sources)})
                return
        if got is None:
            return
        source, icon, pictures = got
        if source == "kept":
            self._keep(task.id, {**kept, "pictures": {**kept["pictures"], **pictures}})
        else:
            self._keep(task.id, {"from": source, "icon": icon, "pictures": pictures, "tried": source == "file"})
        self.version += 1

    def _try(self, task, source: str, sizes: list, icons: bool = False, kept: dict | None = None):
        """Its pictures at those sizes, from that source: (source, whether it's an icon, {"WxHxR": png}), or None."""
        biggest = sizes[0]
        folder = Path(tempfile.mkdtemp(prefix="ds-picture-"))
        try:
            if source == "kept":  # (from the biggest one there is, without corners where there's one)
                plain = {k: v for k, v in kept["pictures"].items() if k.endswith("x0")} or kept["pictures"]
                _, data = max(plain.items(), key=lambda kv: int(kv[0].split("x")[0]))
                place = folder / "kept.png"
                place.write_bytes(data)
                request = {"kind": "image", "path": str(place)}
            elif source == "file":
                request = {"kind": "file", "path": task.path, "ask": max(256, biggest[0] * 2), "icons": icons}
            else:
                url = task.picture_url if source == "feed" else self._from_page(task.referer)
                place = self._fetch(url, task.referer or task.url, folder) if url else None
                if place is None:
                    return None
                request = {"kind": "image", "path": str(place)}
            request["sizes"] = [list(s) for s in sizes] + ([[biggest[0], biggest[1], 0]] if biggest[2] else [])
            answer = self.reader.ask(request)
        finally:
            shutil.rmtree(folder, ignore_errors=True)
        if not answer or not answer.get("ok"):
            return None
        got = answer.get("pictures") or {}
        pictures = {k: base64.b64decode(v) for k, v in got.items() if isinstance(v, str)}
        pictures = {k: v for k, v in pictures.items() if png_size(v) == tuple(map(int, k.split("x")[:2]))}
        return (source, bool(answer.get("icon")), pictures) if pictures else None

    def _transport(self):
        opts = self.manager.transport_options()
        opts.timeout = min(opts.timeout, 15)
        return opts

    def _headers(self, referer: str = "") -> dict:
        from .config import PRIVATE_USER_AGENT

        s = self.manager.settings
        h = {"User-Agent": PRIVATE_USER_AGENT if s.private_requests else s.user_agent, "Accept": "*/*"}
        if referer:
            h["Referer"] = referer
        return h

    def _from_page(self, page: str) -> str:
        from .engine import http
        from .engine.errors import DownloadError

        try:
            stream = http.open_stream(page, {**self._headers(), "Accept": "text/html,application/xhtml+xml"}, self._transport())
        except DownloadError:
            return ""
        try:
            kind = (stream.headers.get("Content-Type") or "").lower()
            if "html" not in kind:
                return ""
            data = b""
            while len(data) < PAGE_MOST:
                piece = stream.read(64 * 1024)
                if not piece:
                    break
                data += piece
                if re.search(rb"</head\s*>|<body[\s>]", data[-70 * 1024:], re.I):
                    break
            where = stream.url
        except DownloadError:
            return ""
        finally:
            stream.close()
        m = re.search(rb'charset=["\']?([\w-]{1,30})', data[:4096], re.I)
        try:
            text = data.decode(m.group(1).decode() if m else "utf-8", "replace")
        except LookupError:
            text = data.decode("utf-8", "replace")
        url = page_picture(text, where)
        return url if url and not self._local(where, url) else ""

    def _local(self, page: str, url: str) -> bool:
        from .engine.streams import is_local_for

        return self.manager.settings.guard_local and is_local_for(page, url)

    def _fetch(self, url: str, referer: str, folder: Path) -> Path | None:
        from .engine import http
        from .engine.errors import DownloadError

        if self._local(referer, url):
            return None
        try:
            stream = http.open_stream(url, {**self._headers(referer), "Accept": "image/*"}, self._transport())
        except DownloadError:
            return None
        place = folder / "picture"
        try:
            if not (stream.headers.get("Content-Type") or "image/").lower().startswith(("image/", "application/octet-stream")):
                return None
            if "svg" in (stream.headers.get("Content-Type") or "").lower() or (stream.content_length() or 0) > IMAGE_MOST:
                return None
            data = b""
            while len(data) <= IMAGE_MOST:
                piece = stream.read(64 * 1024)
                if not piece:
                    break
                data += piece
        except DownloadError:
            return None
        finally:
            stream.close()
        if len(data) > IMAGE_MOST or not looks_like_a_picture(data[:16]):
            return None
        place.write_bytes(data)
        return place

    # ---- keeping

    KEEP_AT_HAND = 300  # downloads whose pictures stay in memory

    def _load(self, task_id: str) -> dict | None:
        with self._lock:
            if task_id in self._kept:
                self._kept.move_to_end(task_id)
                return self._kept[task_id]
        kept = None
        path = self.folder / f"{task_id}.dat"
        try:
            raw = json.loads(unprotect_secret(path.read_text(encoding="ascii")) or "null")
            if isinstance(raw, dict) and "pictures" in raw:
                pics = {k: base64.b64decode(v) for k, v in raw["pictures"].items()
                        if re.fullmatch(r"\d{1,4}x\d{1,4}x\d{1,3}", k) and isinstance(v, str)}
                pics = {k: v for k, v in pics.items() if png_size(v) == tuple(map(int, k.split("x")[:2]))}
                kept = {"from": str(raw.get("from")), "icon": bool(raw.get("icon")), "pictures": pics,
                        "tried": bool(raw.get("tried"))} if pics else None
            elif isinstance(raw, dict) and isinstance(raw.get("none"), (int, float)):
                kept = {"none": float(raw["none"]), "from": str(raw.get("from"))}
        except (OSError, ValueError, TypeError):
            kept = None
        with self._lock:
            if task_id not in self._kept:
                self._remember(task_id, kept)
            return self._kept[task_id]

    def _remember(self, task_id: str, kept: dict | None) -> None:
        self._kept[task_id] = kept
        self._kept.move_to_end(task_id)
        while len(self._kept) > self.KEEP_AT_HAND:
            self._kept.popitem(last=False)

    def _keep(self, task_id: str, kept: dict) -> None:
        with self._lock:
            self._remember(task_id, kept)
        if self.manager.get(task_id) is None:  # (it was removed meanwhile)
            return
        raw = {**kept, **({"pictures": {k: base64.b64encode(v).decode() for k, v in kept["pictures"].items()}} if "pictures" in kept else {})}
        try:
            self.folder.mkdir(parents=True, exist_ok=True)
            path = self.folder / f"{task_id}.dat"
            tmp = path.with_suffix(".tmp")
            tmp.write_text(protect_secret(json.dumps(raw)), encoding="ascii")
            os.replace(tmp, path)
        except OSError as e:
            log.info("A picture couldn't be kept: %s", e)

    def _tidy(self) -> None:
        """The pictures of downloads that are gone (removed while it was elsewhere, say)."""
        try:
            names = [p for p in self.folder.iterdir() if p.suffix in (".dat", ".tmp")]
        except OSError:
            return
        known = {t.id for t in list(self.manager.tasks)}
        known |= {t.id for gone in list(getattr(self.manager, "removed", ())) for _, t, _ in gone.tasks}  # (they can be put back)
        for p in names:
            if p.stem not in known or p.suffix == ".tmp":
                try:
                    p.unlink()
                except OSError:
                    pass
