"""HTTP(S) transport: opening ranged streams and probing a URL for size, name and resume support."""

from __future__ import annotations

import _socket
import base64
import email.utils
import functools
import http.client
import http.cookiejar
import re
import socket
import ssl
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field

from ..util import guess_filename
from . import ftp, socks
from .errors import DownloadError, FatalDownloadError, RangeNotSatisfiable
from .socks import SocksError, SocksProxy

RETRYABLE_STATUS = {408, 425, 429, 500, 502, 503, 504, 507, 509, 520, 521, 522, 523, 524}

_FATAL_MESSAGES = {
    400: "Bad request (400)",
    401: "Authentication required (401) - add a username and password in the download's properties",
    403: "Access denied (403) - the link may have expired; try Refresh address",
    404: "File not found (404)",
    405: "Method not allowed (405)",
    410: "File no longer available (410)",
    451: "Unavailable for legal reasons (451)",
}


@dataclass
class TransportOptions:
    timeout: float = 30.0
    proxy_mode: str = "system"  # system | none | custom
    proxy: str = ""
    verify_tls: bool = True


# --------------------------------------------------------------------------- credentials
#
# A browser sends a site's cookies only to the hosts and paths they belong to, and never sends a
# password meant for one site to another. urllib, left alone, copies every header to wherever a
# redirect points, even another site or plain http. So: cookies live in a cookie jar that applies
# the browser's rules to every request, passwords and custom headers go only to the site the user
# gave, and a redirect from https down to http is refused.


class InsecureRedirect(FatalDownloadError):
    def __init__(self, url: str):
        host = urllib.parse.urlsplit(url).hostname or url
        super().__init__(f"The server tried to switch this download from secure https to insecure http ({host}), "
                         "where it could be tampered with on the way, so Downstream stopped")
        self.url = url


def origin_of(url: str) -> str:
    try:
        p = urllib.parse.urlsplit(url)
        scheme = p.scheme.lower()
        port = p.port or {"http": 80, "https": 443}.get(scheme)
    except ValueError:
        return ""
    return f"{scheme}://{(p.hostname or '').lower()}:{port}"


def referrer_for(referrer: str, url: str) -> str:
    """What a browser sends as Referer (its default policy, strict-origin-when-cross-origin)."""
    if not referrer:
        return ""
    try:
        r, u = urllib.parse.urlsplit(referrer), urllib.parse.urlsplit(url)
        host = r.hostname or ""
        netloc = (f"[{host}]" if ":" in host else host) + (f":{r.port}" if r.port else "")
    except ValueError:
        return ""
    if r.scheme not in ("http", "https") or not host:
        return ""
    if r.scheme == "https" and u.scheme != "https":
        return ""  # never leak an https page's address over plain http
    if origin_of(referrer) == origin_of(url):
        return urllib.parse.urlunsplit((r.scheme, netloc, r.path, r.query, ""))
    return f"{r.scheme}://{netloc}/"


def _cookie(name: str, value: str, domain: str, domain_cookie: bool, path: str, secure: bool):
    return http.cookiejar.Cookie(
        0, name, value, None, False, domain, domain_cookie, domain.startswith("."), path or "/", True, secure,
        None, True, None, None, {}, False,
    )


def _host_key(host: str) -> str:
    host = host.lower().lstrip(".")
    return host if "." in host else host + ".local"  # how cookiejar names dotless hosts such as localhost


def make_cookie_jar(url: str, header: str = "", browser_cookies: list | None = None):
    """Cookies with the scope the browser gave them, or a typed-in Cookie header scoped to this host."""
    policy = http.cookiejar.DefaultCookiePolicy(
        strict_ns_domain=http.cookiejar.DefaultCookiePolicy.DomainStrictNonDomain)  # host-only stays host-only
    jar = http.cookiejar.CookieJar(policy)
    try:
        parts = urllib.parse.urlsplit(url)
    except ValueError:
        return None
    if browser_cookies:
        for c in browser_cookies:
            try:
                domain = str(c["domain"]).lower()
                host_only = bool(c.get("hostOnly"))
                domain = _host_key(domain) if host_only else ("." + domain.lstrip("."))
                jar.set_cookie(_cookie(str(c["name"]), str(c["value"]), domain, not host_only,
                                       str(c.get("path") or "/"), bool(c.get("secure"))))
            except (KeyError, TypeError, AttributeError):
                continue
    elif header and parts.hostname:
        for piece in header.split(";"):
            name, sep, value = piece.strip().partition("=")
            if sep and name:
                jar.set_cookie(_cookie(name.strip(), value.strip(), _host_key(parts.hostname), False, "/",
                                       parts.scheme == "https"))
    return jar if len(jar) else None


@dataclass
class Credentials:
    """What only the right server may see."""

    origin: str = ""  # scheme://host:port of the address the user gave
    headers: dict = field(default_factory=dict)  # Authorization and custom headers, sent only to `origin`
    jar: http.cookiejar.CookieJar | None = None  # cookies, each sent only where the browser would send it

    @classmethod
    def build(cls, url: str, cookies: str = "", browser_cookies: list | None = None, user: str = "",
              password: str = "", headers: dict | None = None) -> "Credentials":
        private: dict[str, str] = {}
        if user:
            private["Authorization"] = "Basic " + base64.b64encode(f"{user}:{password}".encode("utf-8")).decode()
        private.update(headers or {})
        return cls(origin_of(url), private, make_cookie_jar(url, cookies, browser_cookies))


class _SafeRedirects(urllib.request.HTTPRedirectHandler):
    def __init__(self, creds: Credentials | None, referrer: str):
        self.creds = creds
        self.referrer = referrer

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        new = super().redirect_request(req, fp, code, msg, headers, newurl)
        if new is None:
            return None
        if urllib.parse.urlsplit(req.full_url).scheme == "https" and \
                urllib.parse.urlsplit(new.full_url).scheme != "https":
            fp.close()
            raise InsecureRedirect(new.full_url)
        private = {k.lower() for k in (self.creds.headers if self.creds else {})}
        for name in list(new.headers):
            if name.lower() in private or name.lower() == "referer":
                del new.headers[name]
        if self.creds is not None and origin_of(new.full_url) == self.creds.origin:
            for k, v in self.creds.headers.items():
                new.add_header(k, v)
        ref = referrer_for(self.referrer, new.full_url)
        if ref:
            new.add_header("Referer", ref)
        return new


_TLS: dict[bool, ssl.SSLContext] = {}


def tls_context(verify: bool) -> ssl.SSLContext:
    """One TLS set-up for every connection, made once: making one loads Windows' certificate store, about
    20 ms each time. (A certificate added to Windows while Downstream runs counts from its next start.)"""
    ctx = _TLS.get(verify)
    if ctx is None:
        ctx = ssl.create_default_context()
        if not verify:
            ctx.check_hostname = False
            ctx.verify_mode = ssl.CERT_NONE
        _TLS[verify] = ctx
    return ctx


# --------------------------------------------------------------------------- keep-alive
#
# urllib opens a new connection for every request and asks the server to close it after. Here a
# connection whose response was read to its end goes back to a pool instead, and the next request to
# the same place (the next piece of a download, or the next file from that server) reuses it, skipping
# the TCP and TLS set-up: two or three round trips each. Everything else about a request (cookies,
# redirects, proxies, what each server may see) still goes through urllib's handlers as before.


class _Pool:
    IDLE = 15.0  # seconds an idle connection is kept (servers drop theirs after 5 to 60)
    PER_PLACE = 32

    def __init__(self):
        self._lock = threading.Lock()
        self._idle: dict[tuple, list[tuple[http.client.HTTPConnection, float]]] = {}

    def take(self, key: tuple) -> http.client.HTTPConnection | None:
        now, stale, found = time.monotonic(), [], None
        with self._lock:
            kept = self._idle.get(key)
            while kept:
                conn, since = kept.pop()
                if now - since < self.IDLE:
                    found = conn
                    break
                stale.append(conn)
        for conn in stale:
            conn.close()
        return found

    def give(self, key: tuple, conn: http.client.HTTPConnection) -> None:
        with self._lock:
            kept = self._idle.setdefault(key, [])
            if len(kept) < self.PER_PLACE:
                kept.append((conn, time.monotonic()))
                return
        conn.close()

    def close_all(self) -> None:
        with self._lock:
            idle, self._idle = self._idle, {}
        for kept in idle.values():
            for conn, _ in kept:
                conn.close()

    def count(self) -> int:
        with self._lock:
            return sum(len(kept) for kept in self._idle.values())


POOL = _Pool()
REUSED_WAIT = 10.0  # seconds a kept connection has to start answering before it's given up for a fresh one


class _PooledResponse(http.client.HTTPResponse):
    """Goes back to the pool when closed, if its body was read to the end and the connection is sound."""

    _ds_pool: tuple | None = None  # (key, connection)
    _ds_dead = False  # aborted from another thread: the socket is gone

    def close(self):
        # Read to its stated end (http.client then lets go of the socket). A body cut short by the server,
        # or one of unknown length, leaves the connection in no state to reuse.
        complete = self.fp is None and self.length == 0
        super().close()
        held, self._ds_pool = self._ds_pool, None
        if held is None:
            return
        key, conn = held
        if complete and not self._ds_dead and not self.will_close and conn.sock is not None:
            POOL.give(key, conn)
        else:
            conn.close()


def _open_pooled(conn_class, req, place: tuple, socks_proxy: SocksProxy | None = None, **conn_args):
    """urllib's do_open, with keep-alive: a kept connection to the same place is used when there is one.
    With a SOCKS proxy, each new connection is made through it."""
    host = req.host
    if not host:
        raise urllib.error.URLError("no host given")
    headers = dict(req.unredirected_hdrs)
    headers.update({k: v for k, v in req.headers.items() if k not in headers})
    headers = {name.title(): value for name, value in headers.items()}
    headers.pop("Connection", None)
    tunnel_headers = {}
    if req._tunnel_host and "Proxy-Authorization" in headers:
        tunnel_headers["Proxy-Authorization"] = headers.pop("Proxy-Authorization")  # for the proxy only
    key = (place, host, req._tunnel_host, tuple(sorted(tunnel_headers.items())), req.timeout, socks_proxy)
    conn = POOL.take(key)
    while True:
        reused = conn is not None
        if reused and conn.sock is not None:
            # A kept connection a router has quietly dropped would swallow the request: give it a short time to
            # answer, then try afresh, rather than wait out the whole timeout.
            conn.sock.settimeout(min(req.timeout or REUSED_WAIT, REUSED_WAIT))
        if conn is None:
            conn = conn_class(host, timeout=req.timeout, **conn_args)
            conn.response_class = _PooledResponse
            if socks_proxy is not None:
                conn._create_connection = functools.partial(socks.connect, socks_proxy)
            if req._tunnel_host:
                conn.set_tunnel(req._tunnel_host, headers=tunnel_headers)
        try:
            try:
                conn.request(req.get_method(), req.selector, req.data, headers,
                             encode_chunked=req.has_header("Transfer-encoding"))
            except OSError as e:
                raise urllib.error.URLError(e)
            resp = conn.getresponse()
            if reused and conn.sock is not None:
                conn.sock.settimeout(req.timeout)
        except (OSError, http.client.HTTPException, urllib.error.URLError):
            conn.close()
            if reused:  # the server had closed the kept connection: a GET is safe to send again, afresh
                conn = None
                continue
            raise
        except BaseException:
            conn.close()
            raise
        break
    resp._ds_pool = (key, conn)
    resp.url = req.get_full_url()
    resp.msg = resp.reason
    return resp


class _KeepAliveHTTP(urllib.request.HTTPHandler):
    def __init__(self, socks_proxy: SocksProxy | None = None):
        super().__init__()
        self._ds_socks = socks_proxy

    def http_open(self, req):
        return _open_pooled(http.client.HTTPConnection, req, ("http",), self._ds_socks)


class _KeepAliveHTTPS(urllib.request.HTTPSHandler):
    def __init__(self, context: ssl.SSLContext, socks_proxy: SocksProxy | None = None):
        super().__init__(context=context)
        self._ds_context = context
        self._ds_socks = socks_proxy

    def https_open(self, req):
        return _open_pooled(http.client.HTTPSConnection, req, ("https", id(self._ds_context)), self._ds_socks,
                            context=self._ds_context)


def _build_opener(opts: TransportOptions, creds: Credentials | None = None,
                  referrer: str = "") -> urllib.request.OpenerDirector:
    handlers: list = [_SafeRedirects(creds, referrer)]
    if creds is not None and creds.jar is not None:
        handlers.append(urllib.request.HTTPCookieProcessor(creds.jar))
    socks_proxy = None
    if opts.proxy_mode == "none":
        handlers.append(urllib.request.ProxyHandler({}))
    elif opts.proxy_mode == "custom" and opts.proxy.strip():
        proxy = opts.proxy.strip()
        socks_proxy = SocksProxy.parse(proxy)
        if socks_proxy is not None:
            handlers.append(urllib.request.ProxyHandler({}))  # the connections themselves go through it
        else:
            if "://" not in proxy:
                proxy = "http://" + proxy
            handlers.append(urllib.request.ProxyHandler({"http": proxy, "https": proxy}))
    # "system": urllib's default ProxyHandler reads environment variables and Windows Internet Settings.
    handlers.append(_KeepAliveHTTP(socks_proxy))
    handlers.append(_KeepAliveHTTPS(tls_context(opts.verify_tls), socks_proxy))
    return urllib.request.build_opener(*handlers)


def parse_retry_after(value: str | None) -> float | None:
    if not value:
        return None
    value = value.strip()
    if value.isdigit():
        return float(value)
    try:
        when = email.utils.parsedate_to_datetime(value)
        return max(0.0, when.timestamp() - time.time())
    except (TypeError, ValueError):
        return None


def describe_network_error(err: BaseException) -> DownloadError:
    reason = getattr(err, "reason", err)
    if isinstance(reason, SocksError):
        return (FatalDownloadError if reason.fatal else DownloadError)(str(reason))
    if isinstance(reason, ssl.SSLCertVerificationError):
        return FatalDownloadError(
            f"TLS certificate check failed ({reason.verify_message}). "
            "If you trust this server, turn off certificate checks in Settings > Connection "
            "(they turn back on the next time Downstream starts)."
        )
    if isinstance(reason, socket.gaierror):
        return DownloadError("Could not resolve the server name (check your connection)")
    if isinstance(reason, (TimeoutError, socket.timeout)):
        return DownloadError("Connection timed out")
    if isinstance(reason, ConnectionRefusedError):
        return DownloadError("Connection refused by the server")
    if isinstance(reason, ConnectionResetError):
        return DownloadError("Connection reset by the server")
    if isinstance(reason, http.client.IncompleteRead):
        return DownloadError("Connection closed before the data was complete")
    if isinstance(reason, ssl.SSLError):
        return DownloadError(f"TLS error: {reason.reason or reason}")
    text = str(reason) or reason.__class__.__name__
    return DownloadError(f"Network error: {text}")


def _http_error(e: urllib.error.HTTPError) -> DownloadError:
    code = e.code
    retry_after = parse_retry_after(e.headers.get("Retry-After") if e.headers else None)
    if code == 416:
        return RangeNotSatisfiable("Requested range not satisfiable (416)", status=code)
    if code in RETRYABLE_STATUS:
        return DownloadError(f"Server busy or failing ({code} {e.reason})", retry_after=retry_after, status=code)
    return FatalDownloadError(_FATAL_MESSAGES.get(code, f"HTTP error {code} {e.reason}"), status=code)


class Stream:
    """An open HTTP response we can read from, and abort from another thread."""

    def __init__(self, resp):
        self._resp = resp
        self.status: int = resp.status
        self.headers = resp.headers
        self.url: str = resp.geturl()

    def read(self, n: int) -> bytes:
        """Up to n bytes, returning as soon as any arrive (one recv), so slow links still show progress."""
        try:
            return self._resp.read1(n)
        except (OSError, http.client.HTTPException, ValueError, AttributeError) as e:
            raise describe_network_error(e) from e

    def abort(self) -> None:
        """Unblock a read in progress on another thread.

        POSIX: shutdown() wakes the blocked reader. Windows: it does not (the reader sits in select()
        until the socket timeout); closing the handle does. socket.close() is deferred while the
        response's file object holds a reference, so close the underlying handle directly.
        """
        self._resp._ds_dead = True  # (never back into the pool)
        try:
            sock = self._resp.fp.raw._sock  # private, but the only way to reach the socket
        except AttributeError:
            return
        try:
            sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        if sys.platform == "win32":
            try:
                _socket.socket.close(sock)
            except OSError:
                pass

    def close(self) -> None:
        try:
            self._resp.close()
        except Exception:
            pass

    def content_range(self) -> tuple[int, int, int | None] | None:
        value = self.headers.get("Content-Range")
        if not value:
            return None
        m = re.match(r"\s*bytes\s+(\d+)-(\d+)/(\d+|\*)", value, re.I)
        if not m:
            return None
        total = None if m.group(3) == "*" else int(m.group(3))
        return int(m.group(1)), int(m.group(2)), total

    def content_length(self) -> int | None:
        value = self.headers.get("Content-Length")
        if value and value.strip().isdigit():
            return int(value.strip())
        return None


def open_stream(
    url: str,
    headers: dict[str, str],
    opts: TransportOptions,
    start: int | None = None,
    end: int | None = None,
    creds: Credentials | None = None,
) -> Stream:
    """headers are the public ones (User-Agent, Accept, Referer); creds decides what else each server sees."""
    if ftp.is_ftp(url):
        return ftp.FtpStream(url, opts, start or 0, end, creds)  # (FTP and FTPS: the same shape of stream)
    h = dict(headers)
    referrer = h.pop("Referer", "")
    ref = referrer_for(referrer, url)
    if ref:
        h["Referer"] = ref
    if creds is not None and creds.headers and origin_of(url) == creds.origin:
        h.update(creds.headers)
    h.setdefault("Accept-Encoding", "identity")
    if start is not None:
        h["Range"] = f"bytes={start}-" + (str(end) if end is not None and end >= 0 else "")
    try:
        req = urllib.request.Request(url, headers=h, method="GET")
    except ValueError as e:
        raise FatalDownloadError(f"Invalid address: {e}") from e
    try:
        resp = _build_opener(opts, creds, referrer).open(req, timeout=opts.timeout)
    except urllib.error.HTTPError as e:
        err = _http_error(e)
        e.close()
        raise err from None
    except ValueError as e:  # unknown url type, malformed
        raise FatalDownloadError(f"Invalid address: {e}") from e
    except (urllib.error.URLError, OSError, http.client.HTTPException) as e:
        raise describe_network_error(e) from e
    return Stream(resp)


@dataclass
class ProbeResult:
    url: str
    status: int
    size: int | None
    resumable: bool
    filename: str
    content_type: str
    etag: str
    last_modified: str
    stream: Stream | None = None  # open stream positioned at byte 0; caller owns it

    def close(self) -> None:
        if self.stream is not None:
            self.stream.close()
            self.stream = None


def probe(url: str, headers: dict[str, str], opts: TransportOptions, keep_stream: bool = False,
          creds: Credentials | None = None) -> ProbeResult:
    """GET with 'Range: bytes=0-' tells us size and range support in one round trip.

    Many servers mishandle HEAD, so we never use it.
    """
    try:
        stream = open_stream(url, headers, opts, start=0, creds=creds)
    except RangeNotSatisfiable:
        stream = open_stream(url, headers, opts, creds=creds)  # empty files answer 416 to any range
    size: int | None = None
    resumable = False
    cr = stream.content_range()
    if stream.status == 206 and cr:
        size = cr[2]
        resumable = size is not None and cr[0] == 0
    elif stream.status == 200:
        size = stream.content_length()
    filename = guess_filename(stream.url, stream.headers.get("Content-Disposition"), stream.headers.get("Content-Type"))
    result = ProbeResult(
        url=stream.url,
        status=stream.status,
        size=size,
        resumable=resumable,
        filename=filename,
        content_type=(stream.headers.get("Content-Type") or "").split(";")[0].strip(),
        etag=stream.headers.get("ETag") or "",
        last_modified=stream.headers.get("Last-Modified") or "",
        stream=stream,
    )
    if not keep_stream:
        result.close()
    return result
