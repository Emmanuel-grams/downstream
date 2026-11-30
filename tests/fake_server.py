"""A local HTTP server that behaves like the awkward servers a download manager meets in the wild.

GET /file/<size>[/<name>]?options
    seed=N        content seed (default 1)
    norange=1     ignore Range headers (always 200, whole body)
    onebyte=1     no Range support, and one from 0 on gets the first byte only (of what's said to be all)
    drop=N        the first request for this URL is cut off at byte N
    nolength=1    chunked transfer, no Content-Length
    rate=N        bytes per second per connection
    flaky=P       drop the connection with probability P per 16 KB chunk
    maxconn=N     answer 503 once more than N downloads are in flight
    hang=N        the first request for this URL goes silent at byte N (connection stays open)
    cd=...        Content-Disposition header
    etag=...      ETag header
    ctype=...     Content-Type header
    head=HEX      replace the first bytes of the body (to imitate a file type)
GET /html/<name>           a page put in server.pages (text/html)
GET /blob/<name>           bytes put in server.blobs (with the file options above)
GET /redirect?to=<path>    302 to path
GET /status/<code>         reply with that status
"""

from __future__ import annotations

import random
import re
import sys
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

_cache: dict[tuple[int, int], bytes] = {}
_cache_lock = threading.Lock()


def payload(size: int, seed: int = 1) -> bytes:
    with _cache_lock:
        key = (size, seed)
        if key not in _cache:
            _cache[key] = random.Random(seed).randbytes(size)
        return _cache[key]


def with_head(data: bytes, head_hex: str) -> bytes:
    """Overwrite the first bytes, e.g. head=377abcaf271c makes the body look like a 7-Zip archive."""
    head = bytes.fromhex(head_hex) if head_hex else b""
    return head + data[len(head):]


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):  # keep test output clean
        pass

    def do_GET(self):
        with self.server.lock:  # what each request carried, for tests about what leaks where
            self.server.seen.append((self.path, {k.lower(): v for k, v in self.headers.items()}))
        url = urllib.parse.urlsplit(self.path)
        q = dict(urllib.parse.parse_qsl(url.query))
        parts = [p for p in url.path.split("/") if p]
        if not parts:
            return self._simple(404)
        if parts[0] == "redirect":
            self.send_response(302)
            self.send_header("Location", q.get("to", "/"))
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if parts[0] == "status":
            return self._simple(int(parts[1]))
        if parts[0] == "file":
            return self._serve(with_head(payload(int(parts[1]), int(q.get("seed", 1))), q.get("head", "")), q)
        if parts[0] == "blob":
            data = self.server.blobs.get(url.path)
            return self._simple(404) if data is None else self._serve(data, q)
        if parts[0] == "html":
            page = self.server.pages.get(url.path)
            if page is None:
                return self._simple(404)
            body = page.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        return self._simple(404)

    def _simple(self, code: int):
        self.send_response(code)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _serve(self, data: bytes, q: dict):
        srv = self.server
        with srv.lock:
            srv.active += 1
            srv.requests += 1
            active = srv.active
        try:
            maxconn = int(q.get("maxconn", 0))
            if maxconn and active > maxconn:
                return self._simple(503)
            total = len(data)
            start, end, status = 0, total - 1, 200
            rng = self.headers.get("Range")
            if rng and not (q.get("norange") or q.get("onebyte")):
                m = re.match(r"bytes=(\d+)-(\d*)", rng)
                start = int(m.group(1))
                end = int(m.group(2)) if m.group(2) else total - 1
                if start >= total:
                    self.send_response(416)
                    self.send_header("Content-Range", f"bytes */{total}")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                end = min(end, total - 1)
                status = 206
            self.send_response(status)
            self.send_header("Content-Type", q.get("ctype", "application/octet-stream"))
            self.send_header("Last-Modified", "Wed, 21 Oct 2015 07:28:00 GMT")
            if "cd" in q:
                self.send_header("Content-Disposition", q["cd"])
            if "etag" in q:
                self.send_header("ETag", q["etag"])
            if status == 206:
                self.send_header("Content-Range", f"bytes {start}-{end}/{total}")
            if not (q.get("norange") or q.get("onebyte")):
                self.send_header("Accept-Ranges", "bytes")
            chunked = bool(q.get("nolength"))
            if chunked:
                self.send_header("Transfer-Encoding", "chunked")
            else:
                self.send_header("Content-Length", str(end - start + 1))
            self.end_headers()

            if q.get("onebyte") and rng:
                self.wfile.write(data[:1])
                self.close_connection = True
                return

            rate = int(q.get("rate", 0))
            drop = int(q.get("drop", -1))
            flaky = float(q.get("flaky", 0))
            hang = int(q.get("hang", -1))
            rnd = random.Random()
            pos = start
            while pos <= end:
                n = min(16384, end - pos + 1)
                if flaky and rnd.random() < flaky:
                    self.close_connection = True  # hang up mid-body
                    return
                if 0 <= drop <= pos:
                    with srv.lock:
                        first = self.path not in srv.hung
                        srv.hung.add(self.path)
                    if first:
                        self.close_connection = True
                        return
                if 0 <= hang <= pos:
                    with srv.lock:
                        first = self.path not in srv.hung
                        srv.hung.add(self.path)
                        if first:
                            srv.active -= 1  # (a silent connection doesn't count towards maxconn in later tests)
                    if first:  # go silent with the connection open, once per URL
                        try:
                            time.sleep(60)
                        finally:
                            with srv.lock:
                                srv.active += 1  # (the finally below takes it off again)
                        self.close_connection = True
                        return
                piece = data[pos: pos + n]
                if chunked:
                    self.wfile.write(f"{len(piece):x}\r\n".encode() + piece + b"\r\n")
                else:
                    self.wfile.write(piece)
                pos += n
                if rate:
                    time.sleep(n / rate)
            if chunked:
                self.wfile.write(b"0\r\n\r\n")
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
            self.close_connection = True
        finally:
            with srv.lock:
                srv.active -= 1


class _CountingServer(ThreadingHTTPServer):
    """Counts the connections it accepts (requests can share one, with keep-alive)."""

    request_queue_size = 64  # (the default, 5, is soon full with many connections and mirrors at once)

    def process_request(self, request, client_address):
        with self.lock:
            self.connections += 1
        super().process_request(request, client_address)

    def handle_error(self, request, client_address):
        if isinstance(sys.exc_info()[1], (ConnectionResetError, ConnectionAbortedError, BrokenPipeError)):
            return  # a client closing a kept-alive connection while the server waited on it: normal
        super().handle_error(request, client_address)


class FakeServer:
    def __init__(self, port: int = 0):
        self.httpd = _CountingServer(("127.0.0.1", port), _Handler)
        self.httpd.daemon_threads = True
        self.httpd.lock = threading.Lock()
        self.httpd.active = 0
        self.httpd.requests = 0
        self.httpd.connections = 0
        self.httpd.pages = {}  # /html/... path -> the page served there
        self.httpd.blobs = {}  # /blob/... path -> the bytes served there (with ranges)
        self.httpd.hung = set()
        self.httpd.seen = []
        self.port = self.httpd.server_address[1]
        self._thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    def __enter__(self):
        self.start()
        return self

    def __exit__(self, *exc):
        self.stop()

    def start(self):
        self._thread.start()

    def stop(self):
        self.httpd.shutdown()
        self.httpd.server_close()

    def url(self, path: str, host: str = "127.0.0.1") -> str:
        return f"http://{host}:{self.port}{path}"

    @property
    def seen(self) -> list[tuple[str, dict]]:
        with self.httpd.lock:
            return list(self.httpd.seen)


if __name__ == "__main__":  # handy for trying the app by hand: python -m tests.fake_server
    import sys

    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8765
    server = FakeServer(port)
    print(f"Serving on http://127.0.0.1:{server.port}/file/50000000/big.bin?rate=2000000")
    server.httpd.serve_forever()
