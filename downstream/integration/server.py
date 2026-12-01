"""Local HTTP API on 127.0.0.1, used by the browser extension, by extensions made for aria2 (aria2.py), and by a
second launch of the app.

Endpoints (all JSON):
    GET  /ping[?nonce=hex] -> {"app": "Downstream", "version": "...", "proof": HMAC(key, nonce)}
    GET  /hello  the extension saying it's working (shows the browser as connected)   [key]
    POST /add    {"items": [{"url", "referer", "cookies", "cookie_list", "filename"}], "batch": bool}  [key]
    POST /show   bring the window to the front                                         [key]
    POST /jsonrpc  aria2's JSON-RPC, from a browser extension that has its secret; off until it's turned on
    GET  /test/<nonce>/<name>  the file Settings > Browser tries a browser with, while it's doing that

Web pages must not be able to add downloads, so every request needs the X-Downstream-Client
header (a cross-origin page cannot send it without a CORS preflight, and we refuse every
preflight), the Host header must be our loopback address (stops DNS rebinding), and any
Origin header must belong to a browser extension.

Endpoints marked [key] also need the pairing key (see pairing.py), which only Downstream's own
extension copy and Downstream itself have: other programs, other Windows users' sessions and
other extensions can't add downloads. /ping answers anyone, but proves we hold the key without
revealing it, so the extension can tell us from an impostor before it sends anything private.

/jsonrpc can't ask for the client header (extensions made for aria2 don't send it), so it insists on the Origin
of a browser extension, which a web page can't have, and on a secret of its own in each call.
"""

from __future__ import annotations

import json
import os
import socket
import sys
import threading
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Callable

from .. import APP_NAME, VERSION, commands, winapi
from . import aria2
from .pairing import KEY_HEADER, NONCE_RE, key_matches, proof

CLIENT_HEADER = "X-Downstream-Client"
_EXTENSION_ORIGINS = ("chrome-extension://", "moz-extension://", "extension://", "safari-web-extension://")
_MAX_BODY = 4 * 1024 * 1024


class _Handler(BaseHTTPRequestHandler):
    server_version = f"{APP_NAME}/{VERSION}"

    def log_message(self, *args):
        pass

    def _reply(self, code: int, payload: dict | None = None) -> None:
        self._send(code, "application/json", json.dumps(payload or {}).encode("utf-8"))

    def _send(self, code: int, content_type: str, body: bytes, **headers: str) -> None:
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        for name, value in headers.items():
            self.send_header(name.replace("_", "-"), value)
        self.end_headers()
        self.wfile.write(body)

    def _right_host(self) -> bool:
        port = self.server.server_address[1]
        if self.headers.get("Host", "") in (f"127.0.0.1:{port}", f"localhost:{port}"):
            return True
        self._reply(403, {"error": "bad host"})
        return False

    def _rpc(self, body: bytes) -> None:
        """aria2's JSON-RPC, from a browser extension (see aria2.py)."""
        receiver = self.server.owner.receiver
        if not self._right_host():
            return
        if receiver is None or not (self.headers.get("Origin") or "").startswith(_EXTENSION_ORIGINS):
            self._reply(403, {"error": "origin not allowed"})
            return
        client_port, port = self.client_address[1], self.server.server_address[1]
        status, answer = receiver.handle(body, lambda: winapi.connection_owner(client_port, port) or "")
        self._send(status, "application/json", answer)

    def _allowed(self) -> str | None:
        """Returns the client kind ('extension' / 'local') or None after replying 403."""
        if not self._right_host():
            return None
        if not self.headers.get(CLIENT_HEADER):
            self._reply(403, {"error": "missing client header"})
            return None
        origin = self.headers.get("Origin")
        if origin and not origin.startswith(_EXTENSION_ORIGINS):
            self._reply(403, {"error": "origin not allowed"})
            return None
        # Chromium leaves Origin off an extension's GET requests (its host permissions make them
        # exempt from CORS), so the extension also names itself in the client header. A web page
        # can't send that header at all, so this doesn't let pages in.
        if origin or self.headers.get(CLIENT_HEADER) == "extension":
            if not self.server.owner.extensions_allowed():
                self._reply(403, {"error": "browser integration is turned off"})
                return None
            return "extension"
        return "local"

    def _paired(self, client: str) -> bool:
        """The pairing key is required for everything but /ping. Replies 403 when it's missing."""
        owner = self.server.owner
        if owner.key and not key_matches(owner.key, self.headers.get(KEY_HEADER)):
            self._reply(403, {"error": "not paired: load the extension from the folder Downstream shows"})
            return False
        if client == "extension":
            owner.note_extension_client(self.client_address[1])  # a real, paired browser
        return True

    def do_OPTIONS(self):
        self._reply(403, {"error": "preflight refused"})

    def do_GET(self):
        receiver = self.server.owner.receiver
        if self.path.startswith("/test/") and receiver is not None:
            if self._right_host():
                data = receiver.test_file(self.path)
                if data is None:
                    self._reply(404, {"error": "not found"})
                else:
                    self._send(200, "text/plain; charset=us-ascii", data,
                               Content_Disposition=f'attachment; filename="{aria2.TEST_NAME}"')
            return
        client = self._allowed()
        if client is None:
            return
        url = urllib.parse.urlsplit(self.path)
        if url.path == "/ping":
            reply = {"app": APP_NAME, "version": VERSION}
            nonce = dict(urllib.parse.parse_qsl(url.query)).get("nonce", "")
            if self.server.owner.key and NONCE_RE.match(nonce):
                reply["proof"] = proof(self.server.owner.key, nonce)
            self._reply(200, reply)
        elif url.path == "/hello":
            if self._paired(client):
                self._reply(200, {"ok": True})
        else:
            self._reply(404, {"error": "not found"})

    def do_POST(self):
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = -1
        if not 0 <= length <= _MAX_BODY:
            self.close_connection = True
            self._reply(413, {"error": "body too large"})
            return
        # Read the body before any refusal: closing with unread data makes Windows reset the
        # connection, and the caller would see a reset instead of our 403.
        body = self.rfile.read(length)
        if self.path == aria2.PATH:
            self._rpc(body)
            return
        client = self._allowed()
        if client is None or not self._paired(client):
            return
        try:
            payload = json.loads(body or b"{}")
            if not isinstance(payload, dict):
                raise ValueError
        except ValueError:
            self._reply(400, {"error": "invalid JSON"})
            return
        if self.path == "/add":
            items = payload.get("items")
            if not isinstance(items, list):
                self._reply(400, {"error": "items must be a list"})
                return
            clean = []
            for item in items[:5000]:
                if isinstance(item, str):
                    item = {"url": item}
                if isinstance(item, dict) and isinstance(item.get("url"), str):
                    entry = {k: str(item.get(k) or "") for k in ("url", "referer", "cookies", "filename")}
                    entry["cookie_list"] = _clean_cookies(item.get("cookie_list"))
                    clean.append(entry)
            if not clean:
                self._reply(400, {"error": "no valid URLs"})
                return
            what = {"items": clean, "batch": bool(payload.get("batch")), "client": client}
            options = commands.clean(payload.get("options")) if client == "local" else None  # (another start's command line)
            self.server.owner.handle("add", {**what, "options": options} if options else what)
            self._reply(200, {"ok": True, "count": len(clean)})
        elif self.path == "/show":
            self.server.owner.handle("show", {})
            self._reply(200, {"ok": True})
        elif self.path == "/command" and client == "local":  # the taskbar's list, Explorer's menu, the uninstaller
            command, target = payload.get("command"), payload.get("path") or ""
            if command not in COMMANDS or not isinstance(target, str) or len(target) > 32000:
                self._reply(400, {"error": "unknown command"})
                return
            self.server.owner.handle("command", {"command": command, "path": target})
            self._reply(200, {"ok": True})
        else:
            self._reply(404, {"error": "not found"})


# What another start of Downstream may ask the one that's running (with the key).
COMMANDS = ("add", "pause_all", "resume_all", "quit", "hash", "links", "start_queue", "stop_queue")


def _clean_cookies(value) -> list[dict]:
    """The browser's cookies with their scope (domain, path, https-only), checked field by field."""
    out = []
    if isinstance(value, list):
        for c in value[:300]:
            if isinstance(c, dict) and all(isinstance(c.get(k), str) for k in ("name", "value", "domain")):
                out.append({"name": c["name"][:4096], "value": c["value"][:16384], "domain": c["domain"][:255],
                            "path": str(c.get("path") or "/")[:1024], "hostOnly": bool(c.get("hostOnly")),
                            "secure": bool(c.get("secure"))})
    return out


class _Server(ThreadingHTTPServer):
    daemon_threads = True
    # On Windows SO_REUSEADDR lets a second process bind the same port, which would break
    # single-instance detection; ask for exclusive use instead.
    allow_reuse_address = sys.platform != "win32"

    def server_bind(self):
        if sys.platform == "win32" and hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


class IntegrationServer:
    def __init__(self, port: int, on_request: Callable[[str, dict], None], extensions_allowed: Callable[[], bool],
                 on_contact: Callable[[str], None] | None = None, key: str = "",
                 receiver: aria2.Receiver | None = None):
        """on_contact(exe_path) is called, on the server thread, for each paired extension request with
        the program it came from, which tells the app which browsers have the extension working.
        key is the pairing key; without one (tests only) no key is required. receiver answers extensions made for
        aria2; without one they're refused."""
        self.port = port
        self.receiver = receiver
        if receiver is not None:
            receiver.port = port
        self.key = key
        self._on_request = on_request
        self._extensions_allowed = extensions_allowed
        self._on_contact = on_contact
        self._httpd: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self.error = ""

    @property
    def running(self) -> bool:
        return self._httpd is not None

    def start(self) -> bool:
        try:
            httpd = _Server(("127.0.0.1", self.port), _Handler)
        except OSError as e:
            self.error = f"Port {self.port} is in use ({e.strerror or e})"
            return False
        httpd.owner = self
        self._httpd = httpd
        self._thread = threading.Thread(target=httpd.serve_forever, daemon=True, name="ds-api")
        self._thread.start()
        self.error = ""
        return True

    def stop(self) -> None:
        if self._httpd is not None:
            self._httpd.shutdown()
            self._httpd.server_close()
            self._httpd = None

    def handle(self, kind: str, payload: dict) -> None:
        self._on_request(kind, payload)

    def extensions_allowed(self) -> bool:
        return self._extensions_allowed()

    def note_extension_client(self, client_port: int) -> None:
        if self._on_contact is None:
            return
        exe = winapi.connection_owner(client_port, self.port)
        if exe:
            try:
                self._on_contact(exe)
            except Exception:  # never fail a request over bookkeeping
                pass


def call_running_instance(port: int, path: str, payload: dict | None = None, timeout: float = 2.0, key: str = ""):
    """Talk to an already running Downstream. Returns the decoded reply or None.

    Send the key only after find_running_instance(port, key) has confirmed it's really ours."""
    data = None if payload is None else json.dumps(payload).encode("utf-8")
    headers = {"Content-Type": "application/json", CLIENT_HEADER: "cli"}
    if key:
        headers[KEY_HEADER] = key
    req = urllib.request.Request(
        f"http://127.0.0.1:{port}{path}",
        data=data,
        method="POST" if data is not None else "GET",
        headers=headers,
    )
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(req, timeout=timeout) as resp:
            reply = json.loads(resp.read() or b"{}")
    except Exception:
        return None
    return reply if isinstance(reply, dict) else None


def find_running_instance(port: int, key: str = "") -> bool:
    """True if our own Downstream answers on the port (with a key: one that proves it holds it)."""
    nonce = os.urandom(16).hex()
    reply = call_running_instance(port, f"/ping?nonce={nonce}", timeout=1.0)
    if not (reply and reply.get("app") == APP_NAME):
        return False
    return not key or reply.get("proof") == proof(key, nonce)
