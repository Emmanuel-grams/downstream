"""Answering a site that asks to sign in another way than with Basic: Digest (RFC 7616), and Windows sign-in (NTLM and
Negotiate, through Windows' own security support).

Only ever with the login given for that site, and only when it asks. Digest doesn't send the password at all; NTLM signs in
the connection it's done on, so such connections are kept apart from others (see http._open_pooled).
"""

from __future__ import annotations

import base64
import ctypes
import hashlib
import os
import re
import urllib.parse

ROUNDS = 4
_HASHES = {"MD5": hashlib.md5, "SHA-256": hashlib.sha256, "SHA-512-256": lambda d: hashlib.new("sha512_256", d)}


def challenges(values: list[str]) -> list[tuple[str, str]]:
    """What a site asks for: [(scheme, the rest)], however they're split over header lines."""
    out: list[tuple[str, str]] = []
    for value in values:
        for m in re.finditer(r"(?:^|,\s*)(Digest|Basic|NTLM|Negotiate|Bearer)\b\s*((?:(?!,\s*(?:Digest|Basic|NTLM|Negotiate|Bearer)\b(?!\s*=)).)*)", value, re.I | re.S):
            out.append((m[1].lower(), m[2].strip()))
    return out


def parameters(text: str) -> dict[str, str]:
    return {m[1].lower(): m[2].replace('\\"', '"') if m[2] is not None else m[3] for m in
            re.finditer(r'([\w-]+)\s*=\s*(?:"((?:[^"\\]|\\.)*)"|([^,\s]+))', text)}


def digest(asked: str, user: str, password: str, method: str, uri: str, cnonce: str = "") -> str:
    """The answer to a Digest challenge ("" if it's one that can't be answered)."""
    p = parameters(asked)
    algorithm = p.get("algorithm", "MD5")
    session = algorithm.upper().endswith("-SESS")
    h = _HASHES.get(algorithm.upper().removesuffix("-SESS"))
    realm, nonce = p.get("realm", ""), p.get("nonce", "")
    if h is None or not nonce:
        return ""

    def hx(text: str) -> str:
        return h(text.encode("utf-8")).hexdigest()

    qops = [q.strip() for q in p.get("qop", "").split(",") if q.strip()]
    if qops and "auth" not in qops:
        return ""
    cnonce = cnonce or os.urandom(12).hex()
    a1 = hx(f"{user}:{realm}:{password}")
    if session:
        a1 = hx(f"{a1}:{nonce}:{cnonce}")
    a2 = hx(f"{method}:{uri}")
    nc = "00000001"
    response = hx(f"{a1}:{nonce}:{nc}:{cnonce}:auth:{a2}") if qops else hx(f"{a1}:{nonce}:{a2}")

    def quoted(text: str) -> str:
        return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'

    out = [f"username={quoted(user)}", f"realm={quoted(realm)}", f"nonce={quoted(nonce)}", f"uri={quoted(uri)}",
           f"response={quoted(response)}", f"algorithm={algorithm}"]
    if "opaque" in p:
        out.append(f"opaque={quoted(p['opaque'])}")
    if qops:
        out += ["qop=auth", f"nc={nc}", f"cnonce={quoted(cnonce)}"]
    return "Digest " + ", ".join(out)


class SignInError(Exception):
    pass


class _Handle(ctypes.Structure):
    _fields_ = [("lower", ctypes.c_void_p), ("upper", ctypes.c_void_p)]


class _Buffer(ctypes.Structure):
    _fields_ = [("cb", ctypes.c_ulong), ("kind", ctypes.c_ulong), ("data", ctypes.c_void_p)]


class _Buffers(ctypes.Structure):
    _fields_ = [("version", ctypes.c_ulong), ("count", ctypes.c_ulong), ("buffers", ctypes.POINTER(_Buffer))]


class _Identity(ctypes.Structure):
    _fields_ = [("user", ctypes.c_wchar_p), ("user_len", ctypes.c_ulong), ("domain", ctypes.c_wchar_p), ("domain_len", ctypes.c_ulong),
                ("password", ctypes.c_wchar_p), ("password_len", ctypes.c_ulong), ("flags", ctypes.c_ulong)]


class Windows:
    """Signing in with NTLM or Negotiate: step(what the site sent last, b"" at first) gives what it's sent next."""

    def __init__(self, package: str, host: str, user: str, password: str):
        if os.name != "nt":
            raise SignInError("Windows sign-in needs Windows")
        domain, sep, name = user.partition("\\")
        if not sep:
            domain, name = "", user  # (user@domain goes as it is)
        self._lib = ctypes.windll.secur32
        self._cred, self._ctx, self._started = _Handle(), _Handle(), False
        self._target = f"HTTP/{host}"
        self._identity = _Identity(name, len(name), domain, len(domain), password, len(password), 2)  # (as Unicode)
        expiry = ctypes.c_longlong()
        got = self._lib.AcquireCredentialsHandleW(None, ctypes.c_wchar_p(package), 2, None, ctypes.byref(self._identity), None, None,
                                                  ctypes.byref(self._cred), ctypes.byref(expiry))
        if got:
            raise SignInError(f"Windows can't sign in with {package} ({got & 0xFFFFFFFF:#x})")
        self.done = False

    def step(self, token: bytes) -> bytes:
        size = 48 * 1024
        space = ctypes.create_string_buffer(size)
        out_buffer = _Buffer(size, 2, ctypes.cast(space, ctypes.c_void_p))
        out = _Buffers(0, 1, ctypes.pointer(out_buffer))
        given, came = None, None
        if token:
            came = ctypes.create_string_buffer(token, len(token))
            in_buffer = _Buffer(len(token), 2, ctypes.cast(came, ctypes.c_void_p))
            given = _Buffers(0, 1, ctypes.pointer(in_buffer))
        attributes, expiry = ctypes.c_ulong(), ctypes.c_longlong()
        got = self._lib.InitializeSecurityContextW(
            ctypes.byref(self._cred), ctypes.byref(self._ctx) if self._started else None, ctypes.c_wchar_p(self._target), 0x800, 0, 0x10,
            ctypes.byref(given) if given is not None else None, 0, ctypes.byref(self._ctx), ctypes.byref(out), ctypes.byref(attributes),
            ctypes.byref(expiry)) & 0xFFFFFFFF
        if got not in (0, 0x90312, 0x90313, 0x90314):
            raise SignInError(f"Windows couldn't sign in ({got:#x})")
        self._started = True
        if got in (0x90313, 0x90314):  # (SEC_I_COMPLETE_NEEDED, SEC_I_COMPLETE_AND_CONTINUE)
            self._lib.CompleteAuthToken(ctypes.byref(self._ctx), ctypes.byref(out))
        self.done = got in (0, 0x90313)
        return space.raw[:out_buffer.cb]

    def close(self) -> None:
        if self._started:
            self._lib.DeleteSecurityContext(ctypes.byref(self._ctx))
            self._started = False
        self._lib.FreeCredentialsHandle(ctypes.byref(self._cred))


def again(conn, resp, login: tuple[str, str], method: str, selector: str, headers: dict, host: str):
    """The answer to a request a site wants signed in for: asked again on the same connection, signed in. The last answer it
    gives (which may be 401 still), or None if it asks for nothing that can be answered here."""
    user, password = login
    asked = challenges(resp.headers.get_all("WWW-Authenticate") or [])
    name = urllib.parse.urlsplit("//" + host).hostname or host

    def ask(value: str):
        resp.read()  # (the connection has to be at the end of its last answer)
        conn.request(method, selector, None, {**headers, "Authorization": value})
        return conn.getresponse()

    for scheme, rest in asked:
        if scheme == "digest":
            value = digest(rest, user, password, method, selector)
            if value:
                return ask(value)
    for scheme in ("negotiate", "ntlm"):
        if scheme not in [s for s, _ in asked] or os.name != "nt":
            continue
        try:
            windows = Windows({"negotiate": "Negotiate", "ntlm": "NTLM"}[scheme], name, user, password)
        except SignInError:
            continue
        try:
            token, shown = b"", scheme.upper() if scheme == "ntlm" else "Negotiate"
            for _ in range(ROUNDS):
                value = windows.step(token)
                if not value:
                    break
                resp = ask(f"{shown} {base64.b64encode(value).decode()}")
                if resp.status != 401:
                    return resp
                rest = next((r for s, r in challenges(resp.headers.get_all("WWW-Authenticate") or []) if s == scheme), "")
                try:
                    token = base64.b64decode(rest, validate=True) if rest else b""
                except ValueError:
                    token = b""
                if not token or windows.done:
                    return resp
        except SignInError:
            return resp
        finally:
            windows.close()
        return resp
    return None
