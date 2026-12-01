"""Mark finished downloads as coming from the internet, the way browsers do.

Windows' Attachment Manager (IAttachmentExecute::Save) writes the file's Zone.Identifier stream,
the "Mark of the Web", and asks the installed antivirus to scan the file. With the mark,
SmartScreen checks a downloaded program before it runs and Office opens downloaded documents in
Protected View. Chrome and Edge use the same call. If it isn't available, the stream is written
directly.
"""

from __future__ import annotations

import ctypes
import logging
import os
import urllib.parse

from .com import Apartment, create_instance
from .winapi import IS_WINDOWS

log = logging.getLogger(__name__)

_CLSID_ATTACHMENT_SERVICES = "{4125DD96-E03A-4103-8F70-E0597D803B9C}"
_IID_ATTACHMENT_EXECUTE = "{73DB1241-1E85-4581-8E4F-A81E1D0F8C57}"
_CLIENT_GUID = "{6C3B1E52-9C1F-4E4B-9B7E-2D3A5F4C1D11}"  # identifies Downstream to the Attachment Manager

_E_FAIL = -2147467259  # 0x80004005: the antivirus found a threat
_INET_E_SECURITY_PROBLEM = -2146697202  # 0x800C000E: blocked by security policy


class Blocked(Exception):
    """Windows security removed or refused the file. The message is for the user."""


def clean_url(url: str) -> str:
    """The address without anything personal in it: no user name or password, and nothing after a "?", where codes
    that are only for you go."""
    try:
        parts = urllib.parse.urlsplit(url)
    except ValueError:
        return ""
    if parts.scheme not in ("http", "https", "ftp", "ftps", "sftp"):
        return ""
    host = parts.hostname or ""
    if ":" in host:
        host = f"[{host}]"
    netloc = host + (f":{parts.port}" if parts.port else "")
    return urllib.parse.urlunsplit((parts.scheme, netloc, parts.path, "", ""))


def mark_downloaded(path: str, url: str, referrer: str = "", say_where: bool = True) -> None:
    """Tag the file and have it scanned. Raises Blocked if Windows security removed or refused it. say_where: with
    its address (otherwise only that it's from the internet, as in a browser's private window)."""
    if not IS_WINDOWS:
        return
    source, ref = (clean_url(url), clean_url(referrer)) if say_where else ("about:internet", "")
    try:
        _attachment_manager(path, source, ref)
        return
    except Blocked:
        raise
    except OSError as e:
        log.info("Attachment Manager unavailable (%s); writing the zone mark directly", e)
    _write_zone_stream(path, source, ref)


def _attachment_manager(path: str, source: str, referrer: str) -> None:
    from .com import GUID, W, guid

    with Apartment(), create_instance(_CLSID_ATTACHMENT_SERVICES, _IID_ATTACHMENT_EXECUTE) as ae:
        # IAttachmentExecute: SetClientGuid 4, SetLocalPath 5, SetSource 7, SetReferrer 8, Save 11
        client = guid(_CLIENT_GUID)
        ae.call(4, (ctypes.POINTER(GUID),), ctypes.byref(client))
        ae.call(5, (W,), path)
        if source:
            ae.call(7, (W,), source)
        if referrer:
            ae.call(8, (W,), referrer)
        try:
            ae.call(11, ())
        except OSError as e:
            code = e.winerror if e.winerror is not None else e.errno
            if code == _INET_E_SECURITY_PROBLEM:
                _remove(path)
                raise Blocked("Windows security policy blocked this file, so it was removed") from None
            if code == _E_FAIL or not os.path.exists(path):
                _remove(path)
                raise Blocked("Your antivirus found a threat in this file and removed it") from None
            raise


def _write_zone_stream(path: str, source: str, referrer: str) -> None:
    lines = ["[ZoneTransfer]", "ZoneId=3"]
    if referrer:
        lines.append(f"ReferrerUrl={referrer}")
    if source:
        lines.append(f"HostUrl={source}")
    try:
        with open(path + ":Zone.Identifier", "w", encoding="utf-8", newline="\r\n") as f:
            f.write("\n".join(lines) + "\n")
    except OSError as e:  # FAT32/exFAT drives have no alternate streams
        log.info("Could not mark %s as downloaded: %s", path, e)


def read_mark(path: str) -> str:
    """The file's Zone.Identifier text, or "" if it has none."""
    try:
        with open(path + ":Zone.Identifier", encoding="utf-8", errors="replace") as f:
            return f.read()
    except OSError:
        return ""


def _remove(path: str) -> None:
    try:
        os.remove(path)
    except OSError:
        pass
