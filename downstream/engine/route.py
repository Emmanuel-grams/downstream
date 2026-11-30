"""How downloads leave this PC: straight to the site, through a proxy or Tor, or only over one network connection
(a VPN's). When an address is to be hidden and the way chosen isn't there, nothing goes out another way instead.

Hiding: a site sees where a connection comes from, so it takes someone else's computer in between (Tor's, a proxy's
or a VPN's) to hide that. Downstream uses the one it's told to; it has none of its own.
"""

from __future__ import annotations

import ctypes
import ipaddress
import socket
import struct
import sys
import threading
import time
import urllib.parse
import urllib.request
from dataclasses import dataclass

from . import socks
from .errors import FatalDownloadError
from .socks import SocksProxy

IS_WINDOWS = sys.platform == "win32"
WAYS = ("none", "tor", "proxy", "vpn")  # what hides this PC's address (Settings.hide_with)


class RouteError(OSError):
    """The way out that was chosen isn't there (for now)."""

    def __str__(self) -> str:
        return self.args[0]


# --------------------------------------------------------------------------- Tor

TOR_PORTS = (9050, 9150)  # the Tor service's, and Tor Browser's
TOR_MOST = 4  # connections per download: Tor's relays are run by volunteers
_tor_found: tuple[float, int] = (0.0, 0)


def tor() -> SocksProxy:
    """Tor on this PC, which looks up the sites' names too."""
    global _tor_found
    when, port = _tor_found
    if port and time.monotonic() - when < 10.0:
        return SocksProxy("127.0.0.1", port)
    for port in TOR_PORTS:
        try:
            with socket.create_connection(("127.0.0.1", port), 1.0) as s:
                s.sendall(b"\x05\x01\x00")
                if s.recv(2) == b"\x05\x00":
                    _tor_found = (time.monotonic(), port)
                    return SocksProxy("127.0.0.1", port)
        except OSError:
            continue
    _tor_found = (0.0, 0)
    raise RouteError("Tor isn't running. Open Tor Browser (or start the Tor service) and leave it open")


# --------------------------------------------------------------------------- network connections

@dataclass(frozen=True)
class Adapter:
    """A network connection, as Windows names it."""

    name: str
    description: str = ""
    index: int = 0
    index6: int = 0
    addresses: tuple[str, ...] = ()
    up: bool = False
    loopback: bool = False

    def address(self, family: int) -> str:
        wanted = 4 if family == socket.AF_INET else 6
        return next((a for a in self.addresses if ipaddress.ip_address(a).version == wanted), "")

    @property
    def vpn(self) -> bool:
        """It looks like a VPN's."""
        text = f"{self.name} {self.description}".lower()
        return any(word in text for word in ("vpn", "wireguard", "wintun", "tap-", "tunnel", "nordlynx", "proton",
                                             "mullvad", "openvpn", "tailscale", "ppp"))


_adapters_lock = threading.Lock()
_adapters: tuple[float, list[Adapter]] = (0.0, [])


def adapters() -> list[Adapter]:
    """This PC's network connections (looked up at most every two seconds)."""
    global _adapters
    with _adapters_lock:
        when, found = _adapters
        if not when or time.monotonic() - when > 2.0:
            found = _read_adapters() if IS_WINDOWS else []
            _adapters = (time.monotonic(), found)
        return found


def _read_adapters() -> list[Adapter]:
    from ctypes import wintypes as w

    class SocketAddress(ctypes.Structure):
        _fields_ = [("sockaddr", ctypes.c_void_p), ("length", ctypes.c_int)]

    class Unicast(ctypes.Structure):
        pass

    Unicast._fields_ = [("Length", w.ULONG), ("Flags", w.DWORD), ("Next", ctypes.POINTER(Unicast)),
                        ("Address", SocketAddress)]

    class Entry(ctypes.Structure):
        pass

    Entry._fields_ = [
        ("Length", w.ULONG), ("IfIndex", w.DWORD), ("Next", ctypes.POINTER(Entry)), ("AdapterName", ctypes.c_char_p),
        ("FirstUnicast", ctypes.POINTER(Unicast)), ("FirstAnycast", ctypes.c_void_p),
        ("FirstMulticast", ctypes.c_void_p), ("FirstDns", ctypes.c_void_p), ("DnsSuffix", w.LPWSTR),
        ("Description", w.LPWSTR), ("FriendlyName", w.LPWSTR), ("PhysicalAddress", ctypes.c_ubyte * 8),
        ("PhysicalAddressLength", w.DWORD), ("Flags", w.DWORD), ("Mtu", w.DWORD), ("IfType", w.DWORD),
        ("OperStatus", ctypes.c_int), ("Ipv6IfIndex", w.DWORD),
    ]
    iphlpapi = ctypes.WinDLL("iphlpapi")
    size = w.ULONG(32 * 1024)
    for _ in range(4):
        buf = ctypes.create_string_buffer(size.value)
        result = iphlpapi.GetAdaptersAddresses(0, 0x0002 | 0x0004 | 0x0008, None, buf, ctypes.byref(size))
        if result != 111:  # (111: it needs a bigger buffer)
            break
    if result != 0:
        return []
    out, entry = [], ctypes.cast(buf, ctypes.POINTER(Entry))
    while entry:
        e = entry.contents
        found, unicast = [], e.FirstUnicast
        while unicast:
            sa = unicast.contents.Address
            family = ctypes.c_ushort.from_address(sa.sockaddr).value
            if family == socket.AF_INET:
                found.append(socket.inet_ntop(socket.AF_INET, ctypes.string_at(sa.sockaddr + 4, 4)))
            elif family == socket.AF_INET6:
                text = socket.inet_ntop(socket.AF_INET6, ctypes.string_at(sa.sockaddr + 8, 16))
                if not ipaddress.ip_address(text).is_link_local:
                    found.append(text)
            unicast = unicast.contents.Next
        out.append(Adapter(e.FriendlyName or "", e.Description or "", e.IfIndex, e.Ipv6IfIndex, tuple(found),
                           e.OperStatus == 1, e.IfType == 24))
        entry = e.Next
    return out


def adapter_named(name: str) -> Adapter:
    found = next((a for a in adapters() if a.name == name), None)
    if not name:
        raise RouteError("No network connection is chosen to download over (Settings > Privacy)")
    if found is None or not found.up or not found.addresses:
        raise RouteError(f"“{name}” isn't connected")
    return found


def connect_over(name: str, address: tuple[str, int], timeout=None) -> socket.socket:
    """A socket that goes out over that network connection, or not at all."""
    adapter = adapter_named(name)
    host, port = address
    problem: OSError | None = None
    for family, kind, proto, _, where in socket.getaddrinfo(host, port, 0, socket.SOCK_STREAM):
        source = adapter.address(family)
        if not source:
            continue
        sock = socket.socket(family, kind, proto)
        try:
            sock.settimeout(timeout if isinstance(timeout, (int, float)) else None)
            if IS_WINDOWS and not adapter.loopback:  # IP_UNICAST_IF: 31, for both (one wants network byte order)
                if family == socket.AF_INET:
                    sock.setsockopt(socket.IPPROTO_IP, 31, struct.pack("!I", adapter.index))
                else:
                    sock.setsockopt(socket.IPPROTO_IPV6, 31, struct.pack("@I", adapter.index6))
            sock.bind((source, 0))
            sock.connect(where)
            return sock
        except OSError as e:
            problem = e
            sock.close()
    raise problem or RouteError(f"{host} can't be reached over “{name}”")


# --------------------------------------------------------------------------- devices on the home network

class LocalAddress(FatalDownloadError):
    def __init__(self, host: str):
        super().__init__(f"A site tried to send this download to a device on your own network ({host}), so Downstream "
                         "stopped")


_LOCAL_ENDINGS = (".localhost", ".local", ".lan", ".home", ".internal", ".intranet", ".home.arpa", ".localdomain")


def is_local_ip(text: str) -> bool:
    """An address on this PC or its own network, rather than on the internet."""
    try:
        ip = ipaddress.ip_address(text.split("%", 1)[0])
    except ValueError:
        return False
    ip = getattr(ip, "ipv4_mapped", None) or ip
    return ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_unspecified


def is_local_name(host: str) -> bool:
    """A host that's plainly on this PC or its own network, going by what it's called."""
    host = (host or "").lower().rstrip(".")
    if not host:
        return False
    try:
        ipaddress.ip_address(host.split("%", 1)[0])
        return is_local_ip(host)
    except ValueError:
        pass
    if all(c in "0123456789abcdefx." for c in host) and host[0].isdigit():
        try:  # (2130706433, 0x7f.1 and the like, which the system also takes for addresses)
            return is_local_ip(socket.inet_ntoa(socket.inet_aton(host)))
        except OSError:
            pass
    return "." not in host or host == "localhost" or host.endswith(_LOCAL_ENDINGS)


class Guard:
    """Keeps a download that starts on the internet off the home network: a redirect (or a name that suddenly means
    something else) could otherwise make Downstream ask a router for something."""

    def __init__(self, on: bool = True, public: bool = False):
        self.on = on
        self.public = public  # it's known to be on the internet
        self._first = True

    def check(self, local: bool, host: str) -> None:
        if local and self.public and self.on:
            raise LocalAddress(host)
        if self._first:
            self._first = False
            self.public = self.public or not local


# --------------------------------------------------------------------------- one download's way out

@dataclass
class Link:
    """What a connection goes through."""

    socks_proxy: SocksProxy | None = None
    adapter: str = ""
    guard: Guard | None = None

    @property
    def key(self) -> tuple:
        """Connections are only reused for downloads that go the same way."""
        return self.socks_proxy, self.adapter

    def connect(self, address, timeout=None, source_address=None) -> socket.socket:
        if self.socks_proxy is not None:
            return socks.connect(self.socks_proxy, address, timeout)
        if self.adapter:
            return connect_over(self.adapter, address, timeout)
        return socket.create_connection(address, timeout, source_address)


def way_out(opts) -> tuple[Link, urllib.request.BaseHandler | None]:
    """The way these options (http.TransportOptions) say, and urllib's proxy handler for it (None: Windows' own
    settings decide). RouteError if it isn't there."""
    guard = Guard(opts.guard_local, opts.public_only)
    none = urllib.request.ProxyHandler({})
    if opts.hide == "tor":
        return Link(socks_proxy=tor(), guard=guard), none
    if opts.hide == "vpn":
        adapter_named(opts.adapter)
        return Link(adapter=opts.adapter, guard=guard), none
    proxy = opts.proxy.strip() if opts.proxy_mode == "custom" else ""
    if opts.hide == "proxy" and not proxy:
        raise RouteError("There's no proxy to hide behind: give one in Settings > Connection")
    if opts.proxy_mode == "none":
        return Link(guard=guard), none
    if not proxy:
        return Link(guard=guard), PacProxies() if pac_url() else None
    parsed = SocksProxy.parse(proxy)
    if parsed is not None:
        if opts.hide == "proxy":  # names are looked up at its end too
            parsed = SocksProxy(parsed.host, parsed.port, parsed.user, parsed.password, True)
        return Link(socks_proxy=parsed, guard=guard), none
    if "://" not in proxy:
        proxy = "http://" + proxy
    return Link(guard=guard), urllib.request.ProxyHandler({"http": proxy, "https": proxy})


def hides(opts) -> str:
    """How an address is being hidden, in words ("" if it isn't)."""
    return {"tor": "Tor", "proxy": "proxy", "vpn": opts.adapter}.get(opts.hide, "")


def windows_proxy(scheme: str = "http") -> str:
    """The proxy Windows has set for everything, if there is one ("" otherwise)."""
    if pac_url():
        return pac_url()
    found = urllib.request.getproxies()
    return found.get(scheme) or found.get("http") or found.get("all") or ""


# --------------------------------------------------------------------------- a proxy set by a script (PAC)

def pac_url() -> str:
    """The address of Windows' proxy script ("Use setup script"), if it's on."""
    if not IS_WINDOWS:
        return ""
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Microsoft\Windows\CurrentVersion\Internet Settings") as k:
            value = winreg.QueryValueEx(k, "AutoConfigURL")[0]
    except OSError:
        return ""
    return value.strip() if isinstance(value, str) else ""


_pac_answers: dict[tuple[str, str], tuple[float, str]] = {}


def pac_proxy(url: str) -> str:
    """What the script says for this address: a proxy ("host:port"), or "" to connect straight."""
    script, parts = pac_url(), urllib.parse.urlsplit(url)
    if not script:
        return ""
    key = (script, f"{parts.scheme}://{parts.netloc}")
    when, answer = _pac_answers.get(key, (0.0, ""))
    if not when or time.monotonic() - when > 300.0:
        answer = first_proxy(_ask_windows(script, key[1] + "/"))
        if len(_pac_answers) > 500:
            _pac_answers.clear()
        _pac_answers[key] = (time.monotonic(), answer)
    return answer


def first_proxy(listed: str) -> str:
    """The first of the proxies Windows lists ("a:80;b:8080", perhaps "https=a:80 http=b:80")."""
    for item in listed.replace(";", " ").split():
        item = item.split("=", 1)[-1]
        if item:
            return item.split("://", 1)[-1]
    return ""


def _ask_windows(script: str, url: str) -> str:
    from ctypes import wintypes as w

    class Options(ctypes.Structure):
        _fields_ = [("dwFlags", w.DWORD), ("dwAutoDetectFlags", w.DWORD), ("lpszAutoConfigUrl", w.LPCWSTR),
                    ("lpvReserved", ctypes.c_void_p), ("dwReserved", w.DWORD), ("fAutoLogonIfChallenged", w.BOOL)]

    class Info(ctypes.Structure):
        _fields_ = [("dwAccessType", w.DWORD), ("lpszProxy", ctypes.c_void_p), ("lpszProxyBypass", ctypes.c_void_p)]

    try:
        dll = ctypes.WinDLL("winhttp", use_last_error=True)
    except OSError:
        return ""
    dll.WinHttpOpen.restype = ctypes.c_void_p
    dll.WinHttpOpen.argtypes = [w.LPCWSTR, w.DWORD, w.LPCWSTR, w.LPCWSTR, w.DWORD]
    dll.WinHttpGetProxyForUrl.argtypes = [ctypes.c_void_p, w.LPCWSTR, ctypes.POINTER(Options), ctypes.POINTER(Info)]
    dll.WinHttpCloseHandle.argtypes = [ctypes.c_void_p]
    free = ctypes.WinDLL("kernel32").GlobalFree
    free.argtypes = [ctypes.c_void_p]
    session = dll.WinHttpOpen("Downstream", 1, None, None, 0)  # (1: straight to where the script is)
    if not session:
        return ""
    info = Info()
    try:
        options = Options(2, 0, script, None, 0, False)  # (2: the script is at this address)
        if not dll.WinHttpGetProxyForUrl(session, url, ctypes.byref(options), ctypes.byref(info)):
            return ""  # (as browsers do, it connects straight when the script can't be had)
        return ctypes.wstring_at(info.lpszProxy) if info.dwAccessType == 3 and info.lpszProxy else ""
    finally:
        for text in (info.lpszProxy, info.lpszProxyBypass):
            if text:
                free(text)
        dll.WinHttpCloseHandle(session)


class PacProxies(urllib.request.ProxyHandler):
    """urllib's proxy handler, asking Windows' script about each address (redirects' too)."""

    def __init__(self):
        super().__init__({})

    def http_open(self, req):
        proxy = pac_proxy(req.full_url)
        return self.proxy_open(req, "http://" + proxy, "http") if proxy else None

    https_open = http_open
