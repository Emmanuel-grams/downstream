"""SFTP downloads, shaped like http.Stream so the rest of the engine needs nothing new.

The secure connection is Windows' own OpenSSH Client (ssh.exe), which is part of Windows 10 and 11 and kept up to date
with it: Downstream brings no cryptography of its own for this. ssh.exe signs in and carries the bytes; what goes
through it is the SFTP protocol (version 3), which is small, and spoken here. Each piece of a file has an ssh.exe of
its own, so SFTP downloads get several connections, pausing and resuming as HTTP ones do.

- The server's identity is checked against keys the user has agreed to (known_hosts, beside the settings). One that
  isn't known yet, or has changed, stops the download, and the window shows its fingerprint to agree to. Nothing is
  sent to sign in before that.
- The sign-in: the one in the address (`sftp://user:password@host/path`), else the download's own, or a saved one for
  the site, with a password or a key file. Without either, ssh.exe tries the user's usual keys and key agent. Without
  a user name nothing is tried (ssh would send the Windows user's).
- The password reaches ssh.exe through SSH_ASKPASS: it starts Downstream itself to ask for it (see answer), which gets
  it from the running one over a connection on this PC, once. It's never on a command line, or in a file.
- The user's own ssh settings (~/.ssh/config) aren't read, so nothing there changes where a connection goes.
"""

from __future__ import annotations

import base64
import collections
import email.message
import email.utils
import hashlib
import hmac
import json
import mimetypes
import os
import posixpath
import re
import secrets
import socket
import stat
import struct
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
from pathlib import Path

from . import route
from .errors import DownloadError, FatalDownloadError

MOST = 8  # connections per download (servers often allow ten at once, for everyone)
BLOCK = 32 * 1024  # what one request asks for: what every server gives
AHEAD = 48  # requests on their way at once
ASK_ENV, PIPE_ENV = "DOWNSTREAM_ASK", "DOWNSTREAM_PIPE"


def is_sftp(url: str) -> bool:
    return url[:7].lower() == "sftp://"


# --------------------------------------------------------------------------- where the parts are

def ssh_program() -> str:
    """Windows' own ssh.exe (not whatever is on the PATH). "" if it isn't installed."""
    path = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "OpenSSH", "ssh.exe")
    return path if os.path.isfile(path) else ""


def known_hosts() -> Path:
    from ..config import data_dir

    return data_dir() / "known_hosts"


def _self_command() -> list[str]:
    """How to start this copy of Downstream as a helper."""
    if getattr(sys, "frozen", False):
        return [sys.executable]
    return [sys.executable, str(Path(__file__).resolve().parents[2] / "Downstream.pyw")]


_askpass_file = ""


def _askpass_program() -> str:
    """A program by itself, as SSH_ASKPASS wants. (From the source code, a script that starts Python.)"""
    global _askpass_file
    if getattr(sys, "frozen", False):
        return sys.executable
    if not _askpass_file or not os.path.exists(_askpass_file):
        fd, _askpass_file = tempfile.mkstemp(prefix="ds-ask-", suffix=".cmd")
        with os.fdopen(fd, "w") as f:
            f.write("@" + " ".join(f'"{part}"' for part in _self_command()) + " %1\n")
    return _askpass_file


# --------------------------------------------------------------------------- what's asked for

class Place:
    """Where an sftp address points."""

    def __init__(self, url: str, creds=None):
        try:
            p = urllib.parse.urlsplit(url)
            self.host, self.port = p.hostname or "", p.port or 22
        except ValueError:
            raise FatalDownloadError("That isn't an SFTP address") from None
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,252}|[0-9A-Fa-f:.]+(?:%[\w]+)?", self.host):
            raise FatalDownloadError("That isn't an SFTP address")
        self.user = urllib.parse.unquote(p.username or "")
        self.password = urllib.parse.unquote(p.password or "")
        path = urllib.parse.unquote(p.path) or "/"
        self.path = path[3:] if path.startswith("/~/") else path  # (/~/ is the user's own folder there)
        self.key_file = ""
        if creds is not None:
            auth = creds.headers.get("Authorization", "")
            if auth.startswith("Basic ") and not self.user:
                try:
                    self.user, _, self.password = base64.b64decode(auth[6:]).decode("utf-8").partition(":")
                except (ValueError, UnicodeDecodeError):
                    pass
            self.key_file = getattr(creds, "key_file", "") or ""
        if not self.user:
            raise FatalDownloadError("SFTP needs a user name: add it in the download's Properties, or as a saved login",
                                     problem="denied")
        if self.user.startswith("-") or any(ord(c) < 33 for c in self.user):
            raise FatalDownloadError("That user name can't be used")

    @property
    def site(self) -> str:
        """As known_hosts names it."""
        return self.host if self.port == 22 else f"[{self.host}]:{self.port}"


class HostKeyError(FatalDownloadError):
    """The server's identity isn't one the user has agreed to."""

    def __init__(self, place: Place, changed: bool):
        super().__init__("The server's identity has changed. Someone may be posing as it" if changed else
                         "The server's identity isn't known yet", problem="hostkey")
        self.site, self.changed = place.site, changed


# --------------------------------------------------------------------------- servers' identities

# What servers showed that wasn't agreed to yet, by site: the lines known_hosts would get.
_shown: dict[str, list[str]] = {}


def shown_key(site: str) -> list[tuple[str, str]]:
    """What the server showed: [(kind of key, its fingerprint)]."""
    return [(kind, fingerprint(key)) for _, kind, key in (line.split(" ", 2) for line in _shown.get(site, ()))]


def known_key(site: str) -> list[tuple[str, str]]:
    """What has been agreed to for it, in the same form."""
    return [(kind, fingerprint(key)) for name, kind, key in _known() if name == site]


def fingerprint(key: str) -> str:
    """As ssh shows it: SHA256:…"""
    try:
        raw = base64.b64decode(key.split()[0], validate=True)
    except (ValueError, IndexError):
        return ""
    return "SHA256:" + base64.b64encode(hashlib.sha256(raw).digest()).decode().rstrip("=")


def _known() -> list[tuple[str, str, str]]:
    try:
        lines = known_hosts().read_text(encoding="ascii", errors="replace").splitlines()
    except OSError:
        return []
    return [tuple(line.split(" ", 2)) for line in lines if line.count(" ") >= 2 and not line.startswith("#")]


def trust(site: str) -> None:
    """The user agrees to what the server showed, in place of what was known of it."""
    new = _shown.pop(site, [])
    if not new:
        return
    kept = [" ".join(entry) for entry in _known() if entry[0] != site]
    path = known_hosts()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(kept + new) + "\n", encoding="ascii", newline="\n")


def _look_at(place: Place, opts) -> list[str]:
    """Have the server show its identity: a connection that stops before signing in."""
    with tempfile.TemporaryDirectory(prefix="ds-key-") as folder:
        seen = Path(folder) / "seen"
        env, extra = _way(opts)
        command = [*_options(place, opts, seen, "accept-new"), "-oBatchMode=yes", "-oPreferredAuthentications=none",
                   "-oPubkeyAuthentication=no", *extra, "-s", "--", place.host, "sftp"]
        try:
            subprocess.run(command, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           timeout=min(40.0, opts.timeout + 5), creationflags=_FLAGS)
            lines = seen.read_text(encoding="ascii", errors="replace").splitlines()
        except (OSError, subprocess.TimeoutExpired):
            return []
    return [line for line in lines if line.startswith(place.site + " ") and line.count(" ") >= 2]


# --------------------------------------------------------------------------- starting ssh.exe

_FLAGS = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0


def _file(path) -> str:
    """A path as ssh's options take it."""
    return '"' + str(path).replace("\\", "/") + '"'


def _options(place: Place, opts, hosts_file: Path, strict: str) -> list[str]:
    program = ssh_program()
    if not program:
        raise FatalDownloadError("SFTP needs Windows' OpenSSH Client. Add it in Windows' Settings > System > Optional "
                                 "features")
    return [program, "-F", "none", "-T", "-x", "-a", "-oLogLevel=ERROR", f"-oStrictHostKeyChecking={strict}",
            f"-oUserKnownHostsFile={_file(hosts_file)}", "-oGlobalKnownHostsFile=none", "-oUpdateHostKeys=no",
            "-oHashKnownHosts=no", "-oCheckHostIP=no", "-oClearAllForwardings=yes", "-oPermitLocalCommand=no",
            "-oControlMaster=no", "-oControlPath=none", "-oRequestTTY=no", "-oEscapeChar=none",
            f"-oConnectTimeout={max(5, int(opts.timeout))}", "-oServerAliveInterval=10", "-oServerAliveCountMax=3",
            "-oNumberOfPasswordPrompts=1", "-p", str(place.port), "-l", place.user]


def _way(opts) -> tuple[dict, list[str]]:
    """(the environment, more options) for going out the way the settings say. DownloadError if it isn't there."""
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("SSH_", "DOWNSTREAM_A", "DOWNSTREAM_P"))}
    env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    try:
        link, _ = route.way_out(opts)
        if link.adapter:
            source = route.adapter_named(link.adapter).address(socket.AF_INET)
            if not source:
                raise route.RouteError(f"“{link.adapter}” has no address SFTP can use")
            return env, ["-4", "-b", source]
    except route.RouteError as e:
        raise DownloadError(str(e), problem="route") from e
    if link.socks_proxy is not None:
        p = link.socks_proxy
        env[PIPE_ENV] = json.dumps([p.host, p.port, p.user, p.password])
        helper = " ".join(f'"{part}"' for part in _self_command())
        return env, [f"-oProxyCommand={helper} --pipe %h %p"]
    if opts.hide == "proxy" or (opts.proxy_mode == "custom" and opts.proxy.strip()):
        raise FatalDownloadError("SFTP can only go through a SOCKS5 proxy or Tor")
    return env, []


class _Asked:
    """Waits, on this PC only, for the helper that ssh.exe starts, and gives it the password once."""

    def __init__(self, password: str):
        self._password = password
        self._token = secrets.token_hex(24)
        self._server = socket.create_server(("127.0.0.1", 0))
        self._server.settimeout(90.0)
        self.address = f"{self._server.getsockname()[1]} {self._token}"
        threading.Thread(target=self._serve, daemon=True, name="ds-sftp-ask").start()

    def _serve(self) -> None:
        try:
            while True:
                conn, _ = self._server.accept()
                with conn:
                    conn.settimeout(5.0)
                    offered = b""
                    while not offered.endswith(b"\n") and len(offered) < 200:
                        piece = conn.recv(200)
                        if not piece:
                            break
                        offered += piece
                    if hmac.compare_digest(offered.strip(), self._token.encode()):
                        conn.sendall(self._password.encode("utf-8"))
                        return
        except OSError:
            pass
        finally:
            self.close()

    def close(self) -> None:
        try:
            self._server.close()
        except OSError:
            pass


def answer(argv: list[str]) -> int:
    """In the helper ssh.exe starts (SSH_ASKPASS): print the password it asks for. Only that: any other question gets
    no answer."""
    prompt = " ".join(argv).lower()
    if "password" not in prompt and "passphrase" not in prompt:
        return 1
    try:
        port, token = os.environ[ASK_ENV].split(" ")
        with socket.create_connection(("127.0.0.1", int(port)), 5.0) as s:
            s.sendall(token.encode() + b"\n")
            data = b""
            while piece := s.recv(4096):
                data += piece
    except (OSError, ValueError, KeyError):
        return 1
    _write_out(data + b"\n")
    return 0 if data else 1


def pipe(host: str, port: str) -> int:
    """In the helper ssh.exe starts (ProxyCommand): carry its bytes through the SOCKS proxy."""
    from . import socks

    try:
        proxy = socks.SocksProxy(*json.loads(os.environ[PIPE_ENV]), remote_dns=True)
        s = socks.connect(proxy, (host, int(port)), 30.0)
    except (OSError, ValueError, KeyError, TypeError) as e:
        sys.stderr and print(e, file=sys.stderr)
        return 1
    s.settimeout(None)

    def up():
        try:
            while data := _read_in(65536):
                s.sendall(data)
            s.shutdown(socket.SHUT_WR)
        except OSError:
            pass

    threading.Thread(target=up, daemon=True).start()
    try:
        while data := s.recv(65536):
            _write_out(data)
    except OSError:
        pass
    return 0


def _std(which: int) -> int:
    """Standard input (0) or output (1) as a file number. (A program without a console has none of Python's own.)"""
    if sys.platform != "win32":
        return which
    import ctypes
    import msvcrt

    kernel32 = ctypes.WinDLL("kernel32")
    kernel32.GetStdHandle.restype = ctypes.c_void_p
    handle = kernel32.GetStdHandle(-10 if which == 0 else -11)
    return msvcrt.open_osfhandle(handle, os.O_BINARY | (os.O_RDONLY if which == 0 else os.O_WRONLY))


_fds: dict[int, int] = {}


def _fd(which: int) -> int:
    if which not in _fds:
        _fds[which] = _std(which)
    return _fds[which]


def _write_out(data: bytes) -> None:
    while data:
        data = data[os.write(_fd(1), data):]


def _read_in(n: int) -> bytes:
    return os.read(_fd(0), n)


# --------------------------------------------------------------------------- the protocol

INIT, VERSION, OPEN, CLOSE, READ, FSTAT = 1, 2, 3, 4, 5, 8
STATUS, HANDLE, DATA, ATTRS = 101, 102, 103, 105
EOF_, NO_FILE, DENIED = 1, 2, 3


def _text(data: bytes) -> bytes:
    return struct.pack(">I", len(data)) + data


class SftpStream:
    """One open file on the server, from `start` (to `end`)."""

    def __init__(self, url: str, opts, start: int = 0, end: int | None = None, creds=None):
        self.place = Place(url, creds)
        self.url, self.public, self.status = url, False, 200
        self.headers = email.message.Message()
        self._proc: subprocess.Popen | None = None
        self._asked: _Asked | None = None
        self._said: list[bytes] = []
        self._dead = False
        self._next_id = 0
        self._late: threading.Timer | None = None
        try:
            self._connect(opts)
            size, modified = self._open()
            self._start_reading(start, end, size)
        except BaseException:
            self.close()
            raise
        self.headers["Content-Type"] = mimetypes.guess_type(posixpath.basename(self.place.path))[0] or \
            "application/octet-stream"
        if modified:
            self.headers["Last-Modified"] = email.utils.formatdate(modified, usegmt=True)
        if size is not None:
            self.status = 206  # as an HTTP server answers a range: the piece, and the whole size
            self.headers["Content-Length"] = str(max(0, size - start))
            self.headers["Content-Range"] = f"bytes {start}-{max(start, size - 1)}/{size}"

    # ---- connecting

    def _connect(self, opts) -> None:
        place = self.place
        env, extra = _way(opts)
        command = _options(place, opts, known_hosts(), "yes") + extra
        if place.key_file:
            if not os.path.isfile(place.key_file):
                raise FatalDownloadError("The login's key file isn't there any more", problem="denied")
            command += ["-oIdentitiesOnly=yes", f"-oIdentityFile={_file(place.key_file)}"]
        if place.password:
            self._asked = _Asked(place.password)
            env.update({"SSH_ASKPASS": _askpass_program(), "SSH_ASKPASS_REQUIRE": "force", "DISPLAY": "downstream",
                        ASK_ENV: self._asked.address})
            if not place.key_file:
                command.append("-oPreferredAuthentications=password,keyboard-interactive")
        else:
            command += ["-oBatchMode=yes"]
        try:
            self._proc = subprocess.Popen([*command, "-s", "--", place.host, "sftp"], env=env, bufsize=0,
                                          stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                          creationflags=_FLAGS)
        except OSError as e:
            raise FatalDownloadError(f"Couldn't start Windows' OpenSSH: {e.strerror or e}") from e
        self._reader = threading.Thread(target=self._listen, args=(self._proc,), daemon=True, name="ds-sftp-says")
        self._reader.start()
        # (ssh.exe gives up connecting by itself; this is for one that gets stuck signing in)
        self._late = threading.Timer(opts.timeout + 60.0, self.abort)
        self._late.daemon = True
        self._late.start()
        try:
            self._send(INIT, struct.pack(">I", 3))
            kind, _ = self._packet()
        except (OSError, EOFError):
            raise self._why(opts) from None
        finally:
            if self._asked is not None:
                self._asked.close()
            self._late.cancel()
        if kind != VERSION:
            raise FatalDownloadError("The server doesn't answer as an SFTP server")

    def _listen(self, proc: subprocess.Popen) -> None:
        try:
            while data := proc.stderr.read(4096):
                if sum(map(len, self._said)) < 20_000:
                    self._said.append(data)
        except (OSError, ValueError):
            pass
        finally:
            proc.stderr.close()

    def _why(self, opts) -> DownloadError:
        """What went wrong before it was connected, from what ssh.exe said."""
        try:
            self._proc.wait(opts.timeout)  # (it may have more to say than the pipe's end)
        except subprocess.TimeoutExpired:
            pass
        self._reader.join(2.0)
        said = b"".join(self._said).decode("utf-8", "replace")
        low = said.lower()
        if "identification has changed" in low or "host key verification failed" in low or "host key is known" in low:
            seen = _look_at(self.place, opts)
            if not seen:
                return DownloadError("Couldn't see the server's identity", problem="network")
            _shown[self.place.site] = seen
            return HostKeyError(self.place, bool(known_key(self.place.site)))
        if "permission denied" in low or "too many authentication" in low:
            return FatalDownloadError("The server refused the sign-in", problem="denied")
        if "could not resolve" in low:
            return DownloadError("Could not resolve the server name (check your connection)", problem="network")
        if "subsystem request failed" in low:
            return FatalDownloadError("The server doesn't offer SFTP")
        if "bad permissions" in low or "unprotected private key" in low:
            return FatalDownloadError("Windows' OpenSSH won't use the key file: other accounts can read it", problem="denied")
        if "invalid format" in low or "error in libcrypto" in low:
            return FatalDownloadError("The key file can't be read as an SSH key", problem="denied")
        if "connection refused" in low:
            return DownloadError("Connection refused by the server", problem="reset")
        if "connection reset" in low or "connection closed" in low or "kex_exchange" in low:
            return DownloadError("The server hung up before signing in", problem="reset")
        if "timed out" in low:
            return DownloadError("Connection timed out", problem="network")
        if "no matching" in low:
            return FatalDownloadError("The server and Windows' OpenSSH have no way to encrypt in common")
        last = [line.strip() for line in said.splitlines() if line.strip()]
        return DownloadError(f"SFTP: {last[-1][:160]}" if last else "The SFTP connection closed", problem="network")

    # ---- packets

    def _send(self, kind: int, body: bytes) -> None:
        proc = self._proc
        if proc is None or proc.stdin is None:
            raise EOFError
        data = struct.pack(">IB", len(body) + 1, kind) + body
        view = memoryview(data)
        while view:
            view = view[proc.stdin.write(view) or 0:]

    def _exactly(self, n: int) -> bytes:
        proc = self._proc
        if proc is None or proc.stdout is None:
            raise EOFError
        parts, left = [], n
        while left:
            piece = proc.stdout.read(left)
            if not piece:
                raise EOFError
            parts.append(piece)
            left -= len(piece)
        return parts[0] if len(parts) == 1 else b"".join(parts)

    def _packet(self) -> tuple[int, bytes]:
        length, = struct.unpack(">I", self._exactly(4))
        if not 1 <= length <= 2 ** 20:
            raise DownloadError("The server's answer can't be read")
        data = self._exactly(length)
        return data[0], data[1:]

    def _ask(self, kind: int, body: bytes) -> tuple[int, bytes]:
        """Send a request and wait for its answer (with nothing else on its way)."""
        self._next_id += 1
        self._send(kind, struct.pack(">I", self._next_id) + body)
        kind, data = self._packet()
        return kind, data[4:]

    def _open(self) -> tuple[int | None, int | None]:
        """Open the file. (its size, when it was last changed)"""
        try:
            kind, data = self._ask(OPEN, _text(self.place.path.encode("utf-8")) + struct.pack(">II", 1, 0))
            if kind != HANDLE:
                raise _refused(data if kind == STATUS else b"")
            n, = struct.unpack_from(">I", data)
            self._handle = data[4:4 + n]
            kind, data = self._ask(FSTAT, _text(self._handle))
        except (OSError, EOFError, struct.error):
            raise DownloadError("The SFTP connection closed", problem="network") from None
        if kind != ATTRS:
            return None, None
        return _attributes(data)

    def _start_reading(self, start: int, end: int | None, size: int | None) -> None:
        self._at = start  # what the next request asks for
        self._stop = size if end is None else end + 1 if size is None else min(end + 1, size)
        self._waiting: collections.deque[int] = collections.deque()  # requests, in the order of the file
        self._asked_for: dict[int, tuple[int, int]] = {}  # request: (from, how much)
        self._got: dict[int, bytes] = {}
        self._over = False

    def _fill(self) -> None:
        while not self._over and len(self._waiting) < AHEAD and (self._stop is None or self._at < self._stop):
            n = BLOCK if self._stop is None else min(BLOCK, self._stop - self._at)
            self._request(self._at, n, last=True)
            self._at += n

    def _request(self, at: int, n: int, last: bool) -> None:
        self._next_id += 1
        self._asked_for[self._next_id] = (at, n)
        if last:
            self._waiting.append(self._next_id)
        else:
            self._waiting.appendleft(self._next_id)
        self._send(READ, struct.pack(">I", self._next_id) + _text(self._handle) + struct.pack(">QI", at, n))

    # ---- as http.Stream

    def read(self, n: int) -> bytes:
        try:
            self._fill()
            while self._waiting:
                first = self._waiting[0]
                data = self._got.pop(first, None)
                if data is None:
                    self._receive()
                    continue
                self._waiting.popleft()
                at, wanted = self._asked_for.pop(first)
                if not data:  # the end of the file
                    self._over = True
                    self._waiting.clear()
                    return b""
                if len(data) < wanted:  # (servers may give less than asked: the rest is asked for next)
                    self._request(at + len(data), wanted - len(data), last=False)
                if len(data) > n:
                    self._put_back(at + n, data[n:])
                    data = data[:n]
                return data
            return b""
        except (OSError, EOFError, ValueError, struct.error):
            raise DownloadError("The SFTP connection closed", problem="network") from None

    def _put_back(self, at: int, data: bytes) -> None:
        self._next_id += 1
        self._asked_for[self._next_id] = (at, len(data))
        self._got[self._next_id] = data
        self._waiting.appendleft(self._next_id)

    def _receive(self) -> None:
        kind, data = self._packet()
        which, = struct.unpack_from(">I", data)
        if which not in self._asked_for:
            return
        if kind == DATA:
            n, = struct.unpack_from(">I", data, 4)
            self._got[which] = data[8:8 + n]
        elif kind == STATUS and struct.unpack_from(">I", data, 4)[0] == EOF_:
            self._got[which] = b""
        else:
            raise _refused(data[4:] if kind == STATUS else b"")

    def peek(self, n: int) -> bytes:
        return b""

    def set_timeout(self, seconds: float) -> None:
        pass

    def content_range(self) -> tuple[int, int, int | None] | None:
        m = re.match(r"bytes (\d+)-(\d+)/(\d+)", self.headers.get("Content-Range") or "")
        return (int(m.group(1)), int(m.group(2)), int(m.group(3))) if m else None

    def content_length(self) -> int | None:
        value = self.headers.get("Content-Length")
        return int(value) if value and value.isdigit() else None

    def abort(self) -> None:
        """Unblock a read in progress on another thread."""
        self._dead = True
        proc = self._proc
        if proc is not None:
            try:
                proc.kill()
            except OSError:
                pass

    def close(self) -> None:
        if self._late is not None:
            self._late.cancel()
        if self._asked is not None:
            self._asked.close()
        proc, self._proc = self._proc, None
        if proc is None:
            return
        try:
            proc.kill()
        except OSError:
            pass
        for part in (proc.stdin, proc.stdout):
            try:
                part.close()
            except (OSError, ValueError):
                pass
        try:
            proc.wait(5.0)
        except subprocess.TimeoutExpired:
            pass


def _refused(status: bytes) -> DownloadError:
    code = struct.unpack_from(">I", status)[0] if len(status) >= 4 else 0
    if code == NO_FILE:
        return FatalDownloadError("There's no such file on the server")
    if code == DENIED:
        return FatalDownloadError("The server doesn't let this user read that file", problem="denied")
    text = ""
    if len(status) >= 8:
        n, = struct.unpack_from(">I", status, 4)
        text = re.sub(r"[^\x20-\x7e]", "", status[8:8 + n].decode("utf-8", "replace"))[:120]
    return DownloadError(f"The SFTP server says: {text}" if text else "The SFTP server refused that", problem="server")


def _attributes(data: bytes) -> tuple[int | None, int | None]:
    """(size, time) from a file's attributes. FatalDownloadError for a folder."""
    try:
        flags, = struct.unpack_from(">I", data)
        at, size, modified = 4, None, None
        if flags & 1:
            size, = struct.unpack_from(">Q", data, at)
            at += 8
        if flags & 2:
            at += 8
        if flags & 4:
            mode, = struct.unpack_from(">I", data, at)
            at += 4
            if stat.S_ISDIR(mode):
                raise FatalDownloadError("That's a folder on the server. Give the address of a file in it")
        if flags & 8:
            modified = struct.unpack_from(">II", data, at)[1]
    except struct.error:
        raise DownloadError("The server's answer can't be read") from None
    return size, modified
