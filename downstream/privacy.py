"""Looking up what sites see of this PC: its address, and the place and provider that go with it. Only when the user
presses a button: the answer comes from services that see the address too. What they say is kept in memory, to compare
with, and never saved."""

from __future__ import annotations

import dataclasses
import ipaddress
import json
import re
import threading
import time
from dataclasses import dataclass

from .config import PRIVATE_USER_AGENT
from .engine.errors import DownloadError
from .engine.http import TransportOptions, open_stream

ABOUT = "https://ipinfo.io/json"  # the address, its place and its provider
ABOUT6 = "https://v6.ipinfo.io/json"  # the same for IPv6, which a VPN may leave as it was
TOR = "https://check.torproject.org/api/ip"  # the Tor Project's: the address, and whether it's one of Tor's


@dataclass(frozen=True)
class Sighting:
    """What sites saw at some moment."""

    ip: str = ""
    ip6: str = ""
    place: str = ""
    provider: str = ""
    tor: bool | None = None  # it's one of Tor's (None: not asked)
    way: str = "none"  # what was to hide it
    at: float = 0.0

    def lines(self) -> list[str]:
        """In words: the address with what goes with it, and the IPv6 one if there is one."""
        first = [self.ip or "No IPv4 address", self.place, self.provider, "Tor" if self.tor else ""]
        return [" · ".join(x for x in first if x)] + ([self.ip6] if self.ip6 else [])


def _ask(url: str, opts: TransportOptions, timeout: float) -> dict:
    opts = dataclasses.replace(opts, timeout=min(opts.timeout, timeout), verify_tls=True, guard_local=True,
                               public_only=False)
    stream = open_stream(url, {"User-Agent": PRIVATE_USER_AGENT, "Accept": "application/json"}, opts)
    try:
        data = b""
        while len(data) < 65536 and (chunk := stream.read(65536 - len(data))):
            data += chunk
    finally:
        stream.close()
    try:
        answer = json.loads(data)
    except ValueError:
        answer = None
    if not isinstance(answer, dict):
        raise DownloadError("The answer couldn't be read")
    return answer


def _address(answer: dict, key: str) -> str:
    try:
        return str(ipaddress.ip_address(answer[key]))
    except (KeyError, ValueError, TypeError):
        raise DownloadError("The answer couldn't be read") from None


def _words(value) -> str:
    """Something a service says, fit to show."""
    return re.sub(r"[^\w .,&'()/+-]", "", value).strip()[:48] if isinstance(value, str) else ""


def what_sites_see(opts: TransportOptions) -> Sighting:
    """What sites see with these options. DownloadError if it can't be found out."""
    six: list[str] = []

    def ask6():
        try:
            six.append(_address(_ask(ABOUT6, opts, 8.0), "ip"))
        except DownloadError:
            pass  # there's no IPv6 that way (or no answer)

    # (not where there isn't one of its own: Tor and a proxy choose how to reach a site themselves)
    thread = threading.Thread(target=ask6, daemon=True) if opts.hide in ("none", "vpn") else None
    if thread is not None:
        thread.start()
    tor = None
    try:
        answer = _ask(ABOUT, opts, 20.0)
        ip = _address(answer, "ip")
    except DownloadError as e:
        if e.problem == "route":
            raise
        answer = {}
        other = _ask(TOR, opts, 20.0)  # (it says no more than the address)
        ip, tor = _address(other, "IP"), other.get("IsTor") is True
    if opts.hide == "tor" and tor is None:
        try:
            tor = _ask(TOR, opts, 20.0).get("IsTor") is True
        except DownloadError:
            pass
    if thread is not None:
        thread.join(9.0)
    ip6 = six[0] if six else ""
    if ":" in ip:
        ip, ip6 = "", ip6 or ip
    place = ", ".join(x for x in (_words(answer.get("city")), _words(answer.get("country"))) if x)
    provider = re.sub(r"^AS\d+\s+", "", _words(answer.get("org")))
    return Sighting(ip, ip6, place, provider, tor, opts.hide, time.time())


def before(seen: list[Sighting]) -> Sighting | None:
    """The one to compare the latest with: the last that was different, or the last there was."""
    if len(seen) < 2:
        return None
    now = seen[-1]
    return next((s for s in reversed(seen[:-1]) if (s.ip, s.ip6) != (now.ip, now.ip6)), seen[-2])


def compare(now: Sighting, then: Sighting | None) -> tuple[str, bool]:
    """(how they differ, in words; whether that's as it should be). Nothing in it gives an address away."""
    if now.way == "tor" and now.tor is False:
        return "That isn't one of Tor's addresses.", False
    if then is None:
        return ("It's one of Tor's addresses." if now.tor else
                "To compare: connect your VPN (or choose something above), then check again."), True
    if (now.ip, now.ip6) == (then.ip, then.ip6):
        return "The same as before: sites see the same address.", now.way == then.way
    if now.ip6 and now.ip6 == then.ip6:
        return "Your IPv4 address changed, but not your IPv6 one: many sites still see that.", False
    if now.ip and now.ip == then.ip:
        return "Your IPv6 address changed, but not your IPv4 one: sites still see that.", False
    return "Different from before: sites see another address now.", True
