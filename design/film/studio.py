"""Serve the film's page to the built-in browser on this PC, and put the frames it sends back together as one animated WebP."""
import struct
import sys
import urllib.parse
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
FONTS = HERE.parent.parent / "downstream" / "fonts"  # (EG Tessel, for the film's words: served as /fonts/...)
frames: list[tuple[int, int, int, int, int, bytes]] = []
fps = 25.0
PAGE = b'<!doctype html><meta charset="utf-8"><title>film</title><body style="background:#111;color:#ccc;font:14px sans-serif">Film<script src="film.js"></script>'


def u24(n):
    return struct.pack("<I", n)[:3]


def chunk(kind, data):
    return kind + struct.pack("<I", len(data)) + data + (b"\0" if len(data) % 2 else b"")


def picture(webp):
    """A still WebP's image chunk."""
    at = 12
    while at + 8 <= len(webp):
        kind, size = webp[at:at + 4], struct.unpack_from("<I", webp, at + 4)[0]
        if kind in (b"VP8 ", b"VP8L"):
            return chunk(kind, webp[at + 8:at + 8 + size])
        at += 8 + size + size % 2
    raise ValueError("no picture")


def assemble(total, w=1280, h=720, name="film.webp"):
    body = chunk(b"VP8X", b"\x02\0\0\0" + u24(w - 1) + u24(h - 1)) + chunk(b"ANIM", b"\x10\x0e\x0e\xff" + struct.pack("<H", 0))
    for n, (i, x, y, fw, fh, data) in enumerate(frames):
        end = frames[n + 1][0] if n + 1 < len(frames) else total
        ms = round(end * 1000 / fps) - round(i * 1000 / fps)
        body += chunk(b"ANMF", u24(x // 2) + u24(y // 2) + u24(fw - 1) + u24(fh - 1) + u24(ms) + b"\x02" + picture(data))  # (not blended)
    out = b"RIFF" + struct.pack("<I", len(body) + 4) + b"WEBP" + body
    (HERE / name).write_bytes(out)
    print(name, len(out), "bytes,", len(frames), "frames,", round(total / fps, 2), "s", flush=True)


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *a):
        super().__init__(*a, directory=str(HERE))

    def log_message(self, *a):
        pass

    def end_headers(self):
        self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def do_GET(self):
        if self.path == "/":
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(PAGE)))
            self.end_headers()
            self.wfile.write(PAGE)
        elif self.path.startswith("/fonts/") and (FONTS / Path(self.path).name).suffix == ".ttf":
            data = (FONTS / Path(self.path).name).read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "font/ttf")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        else:
            super().do_GET()

    def do_POST(self):
        global fps
        url = urllib.parse.urlsplit(self.path)
        q = dict(urllib.parse.parse_qsl(url.query))
        data = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        if url.path == "/snap":
            (HERE / "snaps").mkdir(exist_ok=True)
            (HERE / "snaps" / (Path(q["name"]).name + ".png")).write_bytes(data)
        elif url.path == "/still":
            (HERE / Path(q["name"]).name).write_bytes(data)
        elif url.path == "/start":
            frames.clear()
            fps = float(q["fps"])
        elif url.path == "/frame":
            frames.append((int(q["i"]), int(q["x"]), int(q["y"]), int(q["w"]), int(q["h"]), data))
        elif url.path == "/done":
            assemble(int(q["frames"]), name=q.get("name", "film.webp"))
        self.send_response(200)
        self.send_header("Content-Length", "0")
        self.end_headers()


if __name__ == "__main__":
    s = ThreadingHTTPServer(("127.0.0.1", int(sys.argv[1]) if len(sys.argv) > 1 else 8791), Handler)
    print("http://127.0.0.1:%d/" % s.server_port, flush=True)
    s.serve_forever()
