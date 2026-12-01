"""HTTP(S) transport: opening ranged streams and probing a URL for size, name and resume support."""

from __future__ import annotations

import _socket
import base64
import calendar
import email.utils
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
from . import ftp, route, sftp, signin
from .errors import DownloadError, FatalDownloadError, RangeNotSatisfiable
from .socks import SocksError

RETRYABLE_STATUS = {408, 425, 429, 500, 502, 503, 504, 507, 509, 520, 521, 522, 523, 524}

# The ones a site uses to say "not now": it's busy, or allows fewer downloads or connections at once.
REFUSING_STATUS = {429, 503, 509}

_RETRYABLE_MESSAGES = {
    408: "The server gave up waiting (408)",
    425: "The server isn't ready yet (425)",
    429: "The site says there were too many requests (429)",
    503: "The site is busy or limits downloads (503)",
    504: "The site's server took too long (504)",
    507: "The site's server is out of space (507)",
    509: "The site has used up its bandwidth (509)",
    520: "The site's server isn't answering properly (520)",
    521: "The site's server is down (521)",
    522: "The site's server isn't answering (522)",
    523: "The site's server can't be reached (523)",
    524: "The site's server took too long (524)",
}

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
    hide: str = "none"  # what hides this PC's address: none | tor | proxy | vpn (see route.py)
    adapter: str = ""  # the network connection to use, and no other ("vpn")
    guard_local: bool = True  # a download from the internet isn't led to a device on this network
    public_only: bool = False  # ...and this one is known to be from the internet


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
    key_file: str = ""  # an SSH key, for SFTP
    login: tuple[str, str] | None = None  # the user and the password, for a site that asks another way (see signin.py)

    @classmethod
    def build(cls, url: str, cookies: str = "", browser_cookies: list | None = None, user: str = "",
              password: str = "", headers: dict | None = None, key_file: str = "") -> "Credentials":
        private: dict[str, str] = {}
        if user:
            private["Authorization"] = "Basic " + base64.b64encode(f"{user}:{password}".encode("utf-8")).decode()
        private.update(headers or {})
        return cls(origin_of(url), private, make_cookie_jar(url, cookies, browser_cookies), key_file,
                   (user, password) if user else None)


class _SafeRedirects(urllib.request.HTTPRedirectHandler):
    def __init__(self, creds: Credentials | None, referrer: str, guard: route.Guard | None = None):
        self.creds = creds
        self.referrer = referrer
        self.guard = guard

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        new = super().redirect_request(req, fp, code, msg, headers, newurl)
        if new is None:
            return None
        if urllib.parse.urlsplit(req.full_url).scheme == "https" and \
                urllib.parse.urlsplit(new.full_url).scheme != "https":
            fp.close()
            raise InsecureRedirect(new.full_url)
        here, there = (urllib.parse.urlsplit(r.full_url).hostname or "" for r in (req, new))
        if self.guard is not None and self.guard.on and route.is_local_name(there) and not route.is_local_name(here):
            fp.close()
            raise route.LocalAddress(there)
        private = {k.lower() for k in (self.creds.headers if self.creds else {})}
        for name in list(new.headers):
            if name.lower() in private or name.lower() == "referer":
                del new.headers[name]
        if self.creds is not None and origin_of(new.full_url) == self.creds.origin:
            for k, v in self.creds.headers.items():
                new.add_header(k, v)
            new._ds_login = self.creds.login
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
        ctx = _new_tls_context()
        if not verify:
            ctx.check_hostname = False
            ctx.verify_mode = ssl.CERT_NONE
        _TLS[verify] = ctx
    return ctx


def _new_tls_context() -> ssl.SSLContext:
    """Python's usual one, except that expired certificates in Windows' stores are left out."""
    certs = _windows_certificates() if sys.platform == "win32" else []
    if not certs:
        return ssl.create_default_context()
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)  # (checks certificates and names)
    for der in certs:
        try:
            ctx.load_verify_locations(cadata=der)
        except ssl.SSLError:
            pass  # (one it can't read)
    ctx.set_default_verify_paths()
    return ctx


def _windows_certificates() -> list[bytes]:
    """What Windows trusts to vouch for servers, less what has expired. OpenSSL builds a chain with the first
    certificate that fits, so an old one left in a store fails a site whose own certificates are fine: many
    people's still hold an ISRG Root X2 that ended in 2025, which many of Let's Encrypt's sites chain to."""
    now, found = time.time(), {}
    for store in ("CA", "ROOT"):
        try:
            entries = ssl.enum_certificates(store)
        except OSError:
            continue
        for der, kind, trust in entries:
            if kind == "x509_asn" and (trust is True or ssl.Purpose.SERVER_AUTH.oid in trust):
                until = valid_until(der)
                if until is None or until > now:
                    found[der] = None
    return list(found)


def valid_until(der: bytes) -> float | None:
    """When a certificate ends (None if that can't be read)."""
    def part(at: int) -> tuple[int, int, int]:  # what kind it is, where its contents start, and where they end
        n, start = der[at + 1], at + 2
        if n & 0x80:
            start += n & 0x7F
            n = int.from_bytes(der[at + 2:start], "big")
        return der[at], start, start + n

    try:
        at = part(part(0)[1])[1]  # the signed part of it
        kind, _, end = part(at)
        if kind == 0xA0:  # its version, which the oldest don't have
            at = end
        for _ in range(3):  # its number, how it's signed, and by whom
            at = part(at)[2]
        at = part(part(at)[1])[2]  # from when to when: past the first of those
        kind, start, end = part(at)
        text = der[start:end].decode("ascii")
        if kind == 0x17:  # two digits for the year
            text = ("19" if text >= "50" else "20") + text
        return float(calendar.timegm(time.strptime(text, "%Y%m%d%H%M%SZ")))
    except (IndexError, ValueError):
        return None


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


def _connector(conn, link: route.Link, direct: bool):
    """How this connection connects: the way the link says, and (straight to a site) only where it may go."""
    def connect(address, timeout=None, source_address=None):
        sock = link.connect(address, timeout, source_address)
        if direct:
            try:
                conn._ds_local = route.is_local_ip(sock.getpeername()[0])
                link.guard.check(conn._ds_local, address[0])
            except BaseException:
                sock.close()
                raise
        return sock

    return connect


def _open_pooled(conn_class, req, place: tuple, link: route.Link, **conn_args):
    """urllib's do_open, with keep-alive: a kept connection to the same place is used when there is one."""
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
    login = getattr(req, "_ds_login", None)
    # (a connection that's signed in is only for that login)
    key = (place, host, req._tunnel_host, tuple(sorted(tunnel_headers.items())), req.timeout, link.key, login)
    # (through a proxy, what's connected to is the proxy: where it goes from there can't be seen)
    direct = link.guard is not None and link.socks_proxy is None and not (req._tunnel_host or req.has_proxy())
    conn = POOL.take(key)
    while True:
        reused = conn is not None
        if reused and direct:
            link.guard.check(getattr(conn, "_ds_local", False), host)
        if reused and conn.sock is not None:
            # A kept connection a router has quietly dropped would swallow the request: give it a short time to
            # answer, then try afresh, rather than wait out the whole timeout.
            conn.sock.settimeout(min(req.timeout or REUSED_WAIT, REUSED_WAIT))
        if conn is None:
            conn = conn_class(host, timeout=req.timeout, **conn_args)
            conn.response_class = _PooledResponse
            conn._create_connection = _connector(conn, link, direct)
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
            if resp.status == 401 and login is not None and not req.data:
                answered = signin.again(conn, resp, login, req.get_method(), req.selector, headers, host)
                resp = answered if answered is not None else resp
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
    def __init__(self, link: route.Link):
        super().__init__()
        self._ds_link = link

    def http_open(self, req):
        return _open_pooled(http.client.HTTPConnection, req, ("http",), self._ds_link)


class _KeepAliveHTTPS(urllib.request.HTTPSHandler):
    def __init__(self, context: ssl.SSLContext, link: route.Link):
        super().__init__(context=context)
        self._ds_context = context
        self._ds_link = link

    def https_open(self, req):
        return _open_pooled(http.client.HTTPSConnection, req, ("https", id(self._ds_context)), self._ds_link,
                            context=self._ds_context)


def _build_opener(opts: TransportOptions, creds: Credentials | None = None,
                  referrer: str = "") -> tuple[urllib.request.OpenerDirector, route.Link]:
    link, proxies = route.way_out(opts)
    handlers: list = [_SafeRedirects(creds, referrer, link.guard)]
    if creds is not None and creds.jar is not None:
        handlers.append(urllib.request.HTTPCookieProcessor(creds.jar))
    if proxies is not None:
        handlers.append(proxies)  # (without one, urllib's own reads the environment and Windows' Internet Settings)
    handlers.append(_KeepAliveHTTP(link))
    handlers.append(_KeepAliveHTTPS(tls_context(opts.verify_tls), link))
    return urllib.request.build_opener(*handlers), link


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
    if isinstance(reason, route.RouteError):
        return DownloadError(str(reason), problem="route")
    if isinstance(reason, SocksError):
        return (FatalDownloadError if reason.fatal else DownloadError)(str(reason))
    if isinstance(reason, ssl.SSLCertVerificationError):
        return FatalDownloadError(f"The site's certificate isn't valid ({reason.verify_message})",
                                  problem="certificate")
    if isinstance(reason, socket.gaierror):
        return DownloadError("Could not resolve the server name (check your connection)", problem="network")
    if isinstance(reason, (TimeoutError, socket.timeout)):
        return DownloadError("Connection timed out", problem="network")
    if isinstance(reason, ConnectionRefusedError):
        return DownloadError("Connection refused by the server", problem="reset")
    if isinstance(reason, (ConnectionResetError, ConnectionAbortedError)):  # (hanging up without an answer included)
        return DownloadError("Connection reset by the server", problem="reset")
    if isinstance(reason, http.client.IncompleteRead):
        return DownloadError("Connection closed before the data was complete", problem="network")
    if isinstance(reason, ssl.SSLError):
        return DownloadError(f"TLS error: {reason.reason or reason}", problem="network")
    text = str(reason) or reason.__class__.__name__
    return DownloadError(f"Network error: {text}", problem="network")


def _http_error(e: urllib.error.HTTPError) -> DownloadError:
    code = e.code
    retry_after = parse_retry_after(e.headers.get("Retry-After") if e.headers else None)
    if code == 416:
        return RangeNotSatisfiable("Requested range not satisfiable (416)", status=code)
    if code in RETRYABLE_STATUS:
        return DownloadError(_RETRYABLE_MESSAGES.get(code, f"The site's server has a problem ({code})"),
                             retry_after=retry_after, status=code,
                             problem="busy" if code in REFUSING_STATUS else "server")
    return FatalDownloadError(_FATAL_MESSAGES.get(code, f"HTTP error {code} {e.reason}"), status=code,
                              problem="denied" if code in (401, 403) else "")


class Stream:
    """An open HTTP response we can read from, and abort from another thread."""

    def __init__(self, resp):
        self._resp = resp
        self.status: int = resp.status
        self.headers = resp.headers
        self.url: str = resp.geturl()
        self.public = False  # it came straight from a server on the internet

    def set_timeout(self, seconds: float) -> None:
        try:
            self._resp.fp.raw._sock.settimeout(seconds)
        except (AttributeError, OSError):
            pass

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

    def peek(self, n: int) -> bytes:
        """The next bytes, without taking them (none if this kind of stream can't say)."""
        try:
            return self._resp.peek(n)[:n]
        except (OSError, http.client.HTTPException, ValueError, AttributeError):
            return b""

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
    if sftp.is_sftp(url):
        return sftp.SftpStream(url, opts, start or 0, end, creds)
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
        if creds is not None and origin_of(url) == creds.origin:
            req._ds_login = creds.login
    except ValueError as e:
        raise FatalDownloadError(f"Invalid address: {e}") from e
    try:
        opener, link = _build_opener(opts, creds, referrer)
        resp = opener.open(req, timeout=opts.timeout)
    except urllib.error.HTTPError as e:
        err = _http_error(e)
        e.close()
        raise err from None
    except ValueError as e:  # unknown url type, malformed
        raise FatalDownloadError(f"Invalid address: {e}") from e
    except (urllib.error.URLError, OSError, http.client.HTTPException) as e:
        raise describe_network_error(e) from e
    stream = Stream(resp)
    stream.public = link.guard is not None and link.guard.public
    return stream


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
          creds: Credentials | None = None, plain: bool = False) -> ProbeResult:
    """GET with 'Range: bytes=0-' tells us size and range support in one round trip.

    Many servers mishandle HEAD, so we never use it. plain: without the range, which a few mishandle too.
    """
    try:
        stream = open_stream(url, headers, opts, start=None if plain else 0, creds=creds)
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
