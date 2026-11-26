"""SOCKS5 proxies (RFC 1928), with a username and password if the proxy wants one (RFC 1929).

A SOCKS proxy only relays a connection: the request inside it, and TLS for https, go end to end as
usual. `socks5h://` lets the proxy look up the site's name (nothing about the site leaves through your
own DNS, as with Tor); `socks5://` looks it up here, as curl does.
"""

from __future__ import annotations

import ipaddress
import socket
import struct
import urllib.parse
from dataclasses import dataclass


class SocksError(OSError):
    """fatal: retrying won't help (the proxy refused us, or isn't a SOCKS5 proxy)."""

    def __init__(self, message: str, fatal: bool = False):
        super().__init__(message)
        self.fatal = fatal

    def __str__(self) -> str:
        return self.args[0]


@dataclass(frozen=True)
class SocksProxy:
    host: str
    port: int = 1080
    user: str = ""
    password: str = ""
    remote_dns: bool = True

    @classmethod
    def parse(cls, address: str) -> "SocksProxy | None":
        """`socks5://[user:password@]host[:port]` or `socks5h://...`; None for anything else."""
        address = address.strip()
        scheme = address.split("://", 1)[0].lower() if "://" in address else ""
        if scheme not in ("socks5", "socks5h"):
            return None
        try:
            p = urllib.parse.urlsplit(address)
            port = p.port or 1080
        except ValueError:
            return None
        if not p.hostname:
            return None
        return cls(p.hostname, port, urllib.parse.unquote(p.username or ""), urllib.parse.unquote(p.password or ""),
                   remote_dns=scheme == "socks5h")


_REPLIES = {
    1: "it failed",
    2: "its rules don't allow that connection",
    3: "the network can't be reached from it",
    4: "the site can't be reached from it",
    5: "the site refused the connection",
    6: "the connection timed out",
    7: "it doesn't support connecting",
    8: "it doesn't support that kind of address",
}


def connect(proxy: SocksProxy, address: tuple[str, int], timeout=None, source_address=None) -> socket.socket:
    """A socket connected to `address` through the proxy (the same call as socket.create_connection)."""
    host, port = address
    try:
        sock = socket.create_connection((proxy.host, proxy.port), timeout, source_address)
    except OSError as e:
        raise SocksError(f"Could not reach the SOCKS proxy at {proxy.host}:{proxy.port} "
                         f"({e.strerror or e})") from e
    try:
        _handshake(sock, proxy, host, port)
    except BaseException:
        sock.close()
        raise
    return sock


def _recv(sock: socket.socket, n: int) -> bytes:
    data = b""
    while len(data) < n:
        chunk = sock.recv(n - len(data))
        if not chunk:
            raise SocksError("The SOCKS proxy closed the connection")
        data += chunk
    return data


def _address(proxy: SocksProxy, host: str, port: int) -> bytes:
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        ip = None
    if ip is None and not proxy.remote_dns:
        try:
            ip = ipaddress.ip_address(socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)[0][4][0])
        except (OSError, IndexError, ValueError) as e:
            raise SocksError(f"Could not look up {host}") from e
    if ip is None:
        name = host.encode("idna")
        if len(name) > 255:
            raise SocksError("The site's name is too long for a SOCKS proxy", fatal=True)
        return b"\x03" + bytes([len(name)]) + name
    return (b"\x01" if ip.version == 4 else b"\x04") + ip.packed


def _handshake(sock: socket.socket, proxy: SocksProxy, host: str, port: int) -> None:
    methods = b"\x00\x02" if proxy.user else b"\x00"  # no sign-in, or a username and password
    sock.sendall(b"\x05" + bytes([len(methods)]) + methods)
    try:
        version, method = _recv(sock, 2)
    except TimeoutError:  # (a web server or an HTTP proxy waits for the rest of a line that never comes)
        raise SocksError(f"{proxy.host}:{proxy.port} doesn't answer as a SOCKS5 proxy (no reply): check the "
                         "address and port in Settings > Connection", fatal=True) from None
    if version != 5:
        raise SocksError(f"{proxy.host}:{proxy.port} doesn't answer as a SOCKS5 proxy", fatal=True)
    if method == 0xFF:
        raise SocksError("The SOCKS proxy wants a username and password (add them to the proxy address in "
                         "Settings > Connection)" if not proxy.user else
                         "The SOCKS proxy accepts none of the ways Downstream can sign in", fatal=True)
    if method == 2:
        user, password = proxy.user.encode("utf-8"), proxy.password.encode("utf-8")
        if len(user) > 255 or len(password) > 255:
            raise SocksError("The SOCKS username or password is too long", fatal=True)
        sock.sendall(b"\x01" + bytes([len(user)]) + user + bytes([len(password)]) + password)
        _, status = _recv(sock, 2)
        if status != 0:
            raise SocksError("The SOCKS proxy refused the username or password", fatal=True)
    elif method != 0:
        raise SocksError("The SOCKS proxy asked for a way of signing in that Downstream doesn't support", fatal=True)
    sock.sendall(b"\x05\x01\x00" + _address(proxy, host, port) + struct.pack(">H", port))
    _, reply, _, kind = _recv(sock, 4)
    if reply != 0:
        raise SocksError(f"The SOCKS proxy couldn't connect to {host}: {_REPLIES.get(reply, f'error {reply}')}")
    length = {1: 4, 4: 16}.get(kind)
    if length is None:
        length = _recv(sock, 1)[0] if kind == 3 else 0
    _recv(sock, length + 2)  # the address the proxy connected from, which nothing here needs
