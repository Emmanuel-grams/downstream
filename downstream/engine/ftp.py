"""FTP and FTPS downloads, shaped like http.Stream so the rest of the engine needs nothing new.

A piece of a file is fetched with REST (restart at a byte) and RETR on a connection of its own, so FTP
downloads get several connections, pausing and resuming just as HTTP ones do, when the server supports
REST. A stream that starts with REST says so the way an HTTP server would (206 and Content-Range), and
reads stop at the end of its piece.

- The login: the one in the address (`ftp://user:password@host/…`), else the download's own (or a saved
  one for the site), else anonymous. Plain ftp:// sends it unencrypted, as FTP does; ftps:// (explicit
  TLS) encrypts the login and the data, with the same certificate checks as https.
- FTP can't go through a custom proxy here: rather than quietly go around it, such a download stops and
  says so.
"""

from __future__ import annotations

import base64
import email.message
import email.utils
import ftplib
import mimetypes
import posixpath
import re
import socket
import urllib.parse

from . import route
from .errors import DownloadError, FatalDownloadError


def is_ftp(url: str) -> bool:
    return url[:6].lower() == "ftp://" or url[:7].lower() == "ftps://"


def _login(url: str, creds) -> tuple[str, str]:
    p = urllib.parse.urlsplit(url)
    if p.username:
        return urllib.parse.unquote(p.username), urllib.parse.unquote(p.password or "")
    if creds is not None:
        auth = creds.headers.get("Authorization", "")
        if auth.startswith("Basic "):
            try:
                user, _, password = base64.b64decode(auth[6:]).decode("utf-8").partition(":")
                return user, password
            except (ValueError, UnicodeDecodeError):
                pass
    return "anonymous", "anonymous@"


def _ftp_error(e: Exception) -> DownloadError:
    text = str(e).strip()
    code = text[:3]
    if code == "530":
        return FatalDownloadError(f"The FTP server refused the login ({text})")
    if code in ("550", "553"):
        return FatalDownloadError(f"File not found on the FTP server ({text})")
    if isinstance(e, ftplib.error_temp) or code.startswith("4"):
        return DownloadError(f"FTP server busy or failing ({text})")
    return FatalDownloadError(f"FTP error ({text})")


class FtpStream:
    def __init__(self, url: str, opts, start: int = 0, end: int | None = None, creds=None):
        from . import http  # (http imports this module)

        source = None
        try:
            if opts.hide in ("tor", "proxy"):
                raise FatalDownloadError("FTP downloads can't go through Tor or a proxy, so this one isn't started "
                                         "while your address is hidden (Settings > Privacy)")
            if opts.hide == "vpn":
                source = (route.adapter_named(opts.adapter).address(socket.AF_INET), 0)
                if not source[0]:
                    raise route.RouteError(f"“{opts.adapter}” has no address FTP can use")
        except route.RouteError as e:
            raise DownloadError(str(e), problem="route") from e
        if opts.hide == "none" and ((opts.proxy_mode == "custom" and opts.proxy.strip())
                                    or (opts.proxy_mode == "system" and route.windows_proxy("ftp"))):
            raise FatalDownloadError("FTP downloads can't go through a proxy yet: choose “No proxy” in Settings > "
                                     "Connection to get this one straight from its server")
        p = urllib.parse.urlsplit(url)
        self.url = url
        self.public = False
        self.status = 200
        self.headers = email.message.Message()
        self._sock: socket.socket | None = None
        path = urllib.parse.unquote(p.path) or "/"
        secure = p.scheme.lower() == "ftps"
        user, password = _login(url, creds)
        try:
            if secure:
                self.ftp = ftplib.FTP_TLS(context=http.tls_context(opts.verify_tls), timeout=opts.timeout,
                                          source_address=source)
            else:
                self.ftp = ftplib.FTP(timeout=opts.timeout, source_address=source)
            self.ftp.connect(p.hostname or "", p.port or 21, timeout=opts.timeout)
            self.ftp.login(user, password)
            if secure:
                self.ftp.prot_p()  # the data too, not just the login
            self.ftp.voidcmd("TYPE I")
            size = self._size(path)
            modified = self._modified(path)
            resumes = size is not None and self._can_restart(start)
            if start and not resumes:
                raise DownloadError("The FTP server can't resume from the middle of a file")
            self._sock = self.ftp.transfercmd("RETR " + path, rest=start if resumes else None)
        except ftplib.all_errors as e:
            self.close()
            if isinstance(e, DownloadError):
                raise
            if isinstance(e, (ftplib.error_perm, ftplib.error_temp, ftplib.error_reply, ftplib.error_proto)):
                raise _ftp_error(e) from e
            from .http import describe_network_error

            raise describe_network_error(e) from e
        except DownloadError:
            self.close()
            raise
        kind = mimetypes.guess_type(posixpath.basename(path))[0] or "application/octet-stream"
        self.headers["Content-Type"] = kind
        if modified:
            self.headers["Last-Modified"] = modified
        if size is not None:
            self.headers["Content-Length"] = str(size - start)
            if resumes:
                self.status = 206  # as an HTTP server answers a range: the piece, and the whole size
                self.headers["Content-Range"] = f"bytes {start}-{max(start, size - 1)}/{size}"
        self._left = None if end is None else max(0, end - start + 1)

    def _size(self, path: str) -> int | None:
        try:
            return self.ftp.size(path)
        except (ftplib.error_perm, ftplib.error_reply, ValueError):
            return None

    def _modified(self, path: str) -> str:
        try:
            m = re.match(r"213 (\d{14})", self.ftp.voidcmd("MDTM " + path))
        except (ftplib.error_perm, ftplib.error_reply):
            return ""
        if not m:
            return ""
        import datetime as _dt

        try:
            when = _dt.datetime.strptime(m.group(1), "%Y%m%d%H%M%S").replace(tzinfo=_dt.timezone.utc)
        except ValueError:
            return ""
        return email.utils.format_datetime(when, usegmt=True)

    def _can_restart(self, start: int) -> bool:
        try:
            self.ftp.sendcmd(f"REST {start}")
            return True
        except (ftplib.error_perm, ftplib.error_reply):
            return False

    # ---- as http.Stream

    def read(self, n: int) -> bytes:
        if self._sock is None or self._left == 0:
            return b""
        if self._left is not None:
            n = min(n, self._left)
        try:
            data = self._sock.recv(n)
        except OSError as e:
            from .http import describe_network_error

            raise describe_network_error(e) from e
        if self._left is not None:
            self._left -= len(data)
        return data

    def abort(self) -> None:
        sock = self._sock
        if sock is not None:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                sock.close()
            except OSError:
                pass

    def close(self) -> None:
        sock, self._sock = self._sock, None
        if sock is not None:
            try:
                sock.close()
            except OSError:
                pass
        ftp = getattr(self, "ftp", None)
        if ftp is not None:
            try:
                ftp.close()  # (no QUIT: it may be mid-transfer, and the server tidies up on its own)
            except OSError:
                pass

    def content_range(self) -> tuple[int, int, int | None] | None:
        value = self.headers.get("Content-Range")
        m = re.match(r"\s*bytes\s+(\d+)-(\d+)/(\d+)", value or "")
        return (int(m.group(1)), int(m.group(2)), int(m.group(3))) if m else None

    def content_length(self) -> int | None:
        value = self.headers.get("Content-Length")
        return int(value) if value and value.isdigit() else None
