"""Taking downloads from browser extensions made for aria2 (Aria2 Explorer and others).

Such an extension catches a download in the browser and hands it to whichever program its options name, with
aria2's JSON-RPC (https://aria2.github.io/manual/en/html/aria2c.html#rpc-interface): a POST of
{"method": "aria2.addUri", "params": ["token:<secret>", [url], {options}]} to http://localhost:<port>/jsonrpc.
This answers the part of it they need, on the local API's own port (see server.py). It's off until it's turned on
(Settings > Browser).

What a caller may do, and only with the secret, from a browser extension on this PC:
- add a download: its address, file name, referring page, cookies, user agent and other request headers. Not the
  folder, the speed or anything else aria2 takes: those options are ignored. Cookies and headers go only to the
  download's own site, like any typed in by hand.
- ask how many downloads are running and how fast, and how one it added is doing. Not see the list: the calls that
  ask for it get an empty one, so an extension's own window opens without errors.

The secret is made from the pairing key and a random salt kept in the settings, so it's nowhere in a file, it doesn't
give the key away, and a new salt makes a new secret.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import re
import secrets
import threading
import time
import urllib.parse
from typing import Callable

from .. import APP_NAME, VERSION

log = logging.getLogger(__name__)

PATH = "/jsonrpc"
TEST_NAME = "downstream-test.txt"
TEST_TEXT = (f"This is {APP_NAME}'s test file.\r\n\r\nYour browser downloaded it itself, so the extension didn't hand "
             f"it over. {APP_NAME}'s Settings > Browser says what to check.\r\n")
TEST_LIFE = 600.0  # seconds a test's link works
MAX_CALLS = 100  # in one request
MAX_HEADERS = 40

# Headers Downstream (or the connection) sets itself, or that have a place of their own.
_OWN_HEADERS = {"accept-encoding", "connection", "content-length", "cookie", "expect", "host", "if-range", "keep-alive",
                "proxy-authorization", "proxy-connection", "range", "referer", "te", "trailer", "transfer-encoding",
                "upgrade"}
_HEADER_NAME = re.compile(r"[!#$%&'*+.^_`|~0-9A-Za-z-]{1,100}")
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")
_SCHEMES = ("http", "https", "ftp", "ftps")


class RpcError(Exception):
    def __init__(self, message: str, code: int = 1):
        super().__init__(message)
        self.code = code


def new_salt() -> str:
    return secrets.token_hex(16)


def secret_for(key: str, salt: str) -> str:
    """The secret an extension is given. ("" without a key or a salt: then nothing matches it.)"""
    if not key or not salt:
        return ""
    return hmac.new(bytes.fromhex(key), b"downstream-aria2:" + salt.encode("ascii", "replace"),
                    hashlib.sha256).hexdigest()[:40]


def download_item(uris, options) -> dict:
    """What addUri asks for, as the local API's own "item": checked, and with anything else left out."""
    if not isinstance(uris, list) or not uris or not isinstance(uris[0], str):
        raise RpcError("No address to download.")
    url = uris[0].strip()
    try:
        parts = urllib.parse.urlsplit(url)
        host, _ = parts.hostname, parts.port
    except ValueError:
        raise RpcError("That address can't be read.") from None
    if parts.scheme.lower() not in _SCHEMES or not host or _CONTROL.search(url) or len(url) > 16384:
        raise RpcError(f"{APP_NAME} can't download that kind of address.")
    options = options if isinstance(options, dict) else {}
    item = {"url": url, "referer": "", "cookies": "", "filename": "", "headers": {}}

    def text(value, limit):
        return value if isinstance(value, str) and len(value) <= limit and not _CONTROL.search(value) else ""

    lines = options.get("header")
    for line in ([lines] if isinstance(lines, str) else lines if isinstance(lines, list) else [])[:MAX_HEADERS]:
        if not isinstance(line, str) or ":" not in line:
            continue
        name, value = (part.strip() for part in line.split(":", 1))
        value = text(value, 65536 if name.lower() == "cookie" else 8192)
        if not value or not _HEADER_NAME.fullmatch(name):
            continue
        if name.lower() == "cookie":
            item["cookies"] = value
        elif name.lower() == "referer":
            item["referer"] = value
        elif name.lower() not in _OWN_HEADERS:
            item["headers"][name] = value
    agent = text(options.get("user-agent"), 1024)
    if agent and not any(name.lower() == "user-agent" for name in item["headers"]):
        item["headers"]["User-Agent"] = agent
    item["referer"] = text(options.get("referer"), 8192) or item["referer"]
    if not item["referer"].lower().startswith(("http://", "https://")):
        item["referer"] = ""
    # (aria2 takes a path here: only its last part, the name, counts)
    item["filename"] = re.split(r"[\\/]", text(options.get("out"), 4096))[-1].strip()
    return item


class Receiver:
    """Answers /jsonrpc. All of it runs on the local API's threads, so what it's given must be safe to call there.

    enabled() and secret() say how things stand now; add(item) takes a download (with its "gid"); stats() gives
    (running, waiting, stopped, bytes a second); status(gid) gives a download's (state, size, done, speed), or None."""

    def __init__(self, enabled: Callable[[], bool], secret: Callable[[], str], add: Callable[[dict], None],
                 stats: Callable[[], tuple] = lambda: (0, 0, 0, 0), status: Callable[[str], tuple | None] = lambda g: None):
        self._enabled, self._secret, self._add, self._stats, self._status = enabled, secret, add, stats, status
        self.trial = False  # on for now, whatever the settings say: Settings is open, trying it
        self.port = 0  # the local API's (for recognising the test file's address)
        self._lock = threading.Lock()
        self._gids: dict[str, float] = {}  # given out, and when
        # For Settings > Browser: the last download taken, and the last call turned away.
        self.last_taken: tuple[float, str] | None = None  # (when, the program it came from)
        self.last_refused: tuple[float, str] | None = None  # (when, "secret" or "off")
        self._test: dict | None = None

    def is_on(self) -> bool:
        return self._enabled() or self.trial

    # ---- the test download (Settings > Browser > Try it)

    def start_test(self) -> str:
        """A fresh test; returns the address to open in a browser."""
        nonce = secrets.token_hex(16)
        with self._lock:
            self._test = {"nonce": nonce, "started": time.time(), "fetched": None, "caught": None, "program": ""}
            self.last_refused = None
        return f"http://localhost:{self.port}/test/{nonce}/{TEST_NAME}"

    def test_state(self) -> dict | None:
        with self._lock:
            return dict(self._test) if self._test else None

    def _is_test(self, path: str) -> bool:
        """(With the lock held.) Whether this path is the running test's file."""
        t = self._test
        return (t is not None and time.time() - t["started"] < TEST_LIFE
                and hmac.compare_digest(path.encode("utf-8", "replace"), f"/test/{t['nonce']}/{TEST_NAME}".encode()))

    def test_file(self, path: str) -> bytes | None:
        """The test file, for a browser that asks for it."""
        with self._lock:
            if not self._is_test(path):
                return None
            self._test["fetched"] = self._test["fetched"] or time.time()
            return TEST_TEXT.encode("ascii")

    def _caught_test(self, url: str, program: str) -> bool:
        parts = urllib.parse.urlsplit(url)
        if parts.hostname not in ("localhost", "127.0.0.1") or parts.port != self.port:
            return False
        with self._lock:
            if not self._is_test(parts.path):
                return False
            self._test.update(caught=time.time(), program=program)
            return True

    # ---- requests

    def handle(self, body: bytes, program: Callable[[], str] = lambda: "") -> tuple[int, bytes]:
        """Answer a request: (HTTP status, JSON). program() says which program on this PC sent it."""
        try:
            data = json.loads(body.decode("utf-8"))
        except (ValueError, RecursionError):
            return 400, self._error(None, -32700, "Parse error.")
        if isinstance(data, list):
            if not 0 < len(data) <= MAX_CALLS:
                return 400, self._error(None, -32600, "Invalid Request.")
            return 200, json.dumps([self._answer(call, program) for call in data]).encode()
        answer = self._answer(data, program)
        return (400 if "error" in answer else 200), json.dumps(answer).encode()  # (as aria2 does)

    @staticmethod
    def _error(call_id, code: int, message: str) -> bytes:
        return json.dumps({"jsonrpc": "2.0", "id": call_id, "error": {"code": code, "message": message}}).encode()

    def _answer(self, call, program) -> dict:
        call_id = call.get("id") if isinstance(call, dict) else None
        if not isinstance(call_id, (str, int, float, type(None))):
            call_id = None
        answer = {"jsonrpc": "2.0", "id": call_id}
        try:
            if not isinstance(call, dict) or not isinstance(call.get("method"), str):
                raise RpcError("Invalid Request.", -32600)
            params = call.get("params", [])
            if not isinstance(params, list):
                raise RpcError("Invalid params.", -32602)
            answer["result"] = self._call(call["method"], params, program)
        except RpcError as e:
            answer["error"] = {"code": e.code, "message": str(e)}
        except Exception:
            log.exception("aria2 call failed")
            answer["error"] = {"code": 1, "message": f"{APP_NAME} couldn't do that."}
        return answer

    def _call(self, method: str, params: list, program):
        if method == "system.multicall":  # (each call in it has its own token)
            calls = params[0] if params and isinstance(params[0], list) else []
            if len(calls) > MAX_CALLS:
                raise RpcError("Invalid params.", -32602)
            results = []
            for call in calls:
                try:
                    if not isinstance(call, dict) or call.get("methodName") == "system.multicall":
                        raise RpcError("Invalid Request.", -32600)
                    inner = call.get("params", [])
                    results.append([self._call(str(call.get("methodName")), inner if isinstance(inner, list) else [],
                                               program)])
                except RpcError as e:
                    results.append({"code": e.code, "message": str(e)})
            return results
        if not self.is_on():
            self.last_refused = (time.time(), "off")
            raise RpcError(f"{APP_NAME} isn't taking downloads from extensions (Settings > Browser turns it on).")
        params = self._checked(params)
        handler = self._METHODS.get(method)
        if handler is None:
            raise RpcError(f"No such method: {method[:80]}", -32601)
        return handler(self, params, program)

    def _checked(self, params: list) -> list:
        """The parameters after the token, which must be there and right."""
        secret = self._secret()
        token = params[0] if params and isinstance(params[0], str) else ""
        offered = token[len("token:"):] if token.startswith("token:") else ""
        if not secret or not hmac.compare_digest(offered.encode("utf-8", "replace"), secret.encode()):
            self.last_refused = (time.time(), "secret")
            raise RpcError("Unauthorized")  # (aria2's word for it, which extensions know)
        return params[1:]

    # ---- the calls

    def _add_uri(self, params, program):
        item = download_item(params[0] if params else None, params[1] if len(params) > 1 else None)
        gid = secrets.token_hex(8)
        who = program()
        if not self._caught_test(item["url"], who):
            with self._lock:
                self._gids[gid] = time.time()
                for old in sorted(self._gids, key=self._gids.get)[:-500]:
                    del self._gids[old]
            self._add({**item, "gid": gid})
        self.last_taken = (time.time(), who)
        return gid

    def _tell_status(self, params, program):
        gid = params[0] if params and isinstance(params[0], str) else ""
        with self._lock:
            known = gid in self._gids
        if not known:
            raise RpcError(f"GID {gid[:32]} is not found")
        state, size, done, speed = self._status(gid) or ("waiting", 0, 0, 0)
        return {"gid": gid, "status": state, "totalLength": str(size or 0), "completedLength": str(done),
                "downloadSpeed": str(int(speed)), "uploadSpeed": "0", "connections": "0", "dir": "", "files": []}

    def _global_stat(self, params, program):
        running, waiting, stopped, speed = self._stats()
        return {"downloadSpeed": str(int(speed)), "uploadSpeed": "0", "numActive": str(running),
                "numWaiting": str(waiting), "numStopped": str(stopped), "numStoppedTotal": str(stopped)}

    _METHODS = {
        "aria2.addUri": _add_uri,
        "aria2.tellStatus": _tell_status,
        "aria2.getGlobalStat": _global_stat,
        # (a version extensions know; what's really here is in the features)
        "aria2.getVersion": lambda self, params, program: {"version": "1.37.0",
                                                          "enabledFeatures": [f"{APP_NAME} {VERSION}"]},
        "aria2.getSessionInfo": lambda self, params, program: {"sessionId": "0" * 40},
        "aria2.getGlobalOption": lambda self, params, program: {},
        "aria2.changeGlobalOption": lambda self, params, program: "OK",  # taken, and ignored
        "aria2.tellActive": lambda self, params, program: [],
        "aria2.tellWaiting": lambda self, params, program: [],
        "aria2.tellStopped": lambda self, params, program: [],
        "system.listMethods": lambda self, params, program: sorted(Receiver._METHODS),
    }
