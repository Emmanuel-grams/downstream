"""Signing in with Digest and with NTLM, and cookies from a file."""

import base64
import hashlib
import hmac
import os
import struct
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from downstream.engine import Status, signin
from downstream.util import cookies_in

from .fake_server import payload
from .test_engine import EngineTestCase

DATA = payload(300_000, seed=9)


def md4(data: bytes) -> bytes:
    """(Windows' password hash is one; OpenSSL has dropped it.)"""
    m = 0xFFFFFFFF
    data += b"\x80" + b"\0" * (-(len(data) + 9) % 64) + struct.pack("<Q", len(data) * 8)
    h = [0x67452301, 0xEFCDAB89, 0x98BADCFE, 0x10325476]
    rot = lambda v, s: ((v << s) | (v >> (32 - s))) & m  # noqa: E731
    for i in range(0, len(data), 64):
        x, (a, b, c, d) = struct.unpack("<16I", data[i:i + 64]), h
        for k in range(16):
            a, b, c, d = d, rot((a + ((b & c) | (~b & d)) + x[k]) & m, (3, 7, 11, 19)[k % 4]), b, c
        for n, k in enumerate((0, 4, 8, 12, 1, 5, 9, 13, 2, 6, 10, 14, 3, 7, 11, 15)):
            a, b, c, d = d, rot((a + ((b & c) | (b & d) | (c & d)) + x[k] + 0x5A827999) & m, (3, 5, 9, 13)[n % 4]), b, c
        for n, k in enumerate((0, 8, 4, 12, 2, 10, 6, 14, 1, 9, 5, 13, 3, 11, 7, 15)):
            a, b, c, d = d, rot((a + (b ^ c ^ d) + x[k] + 0x6ED9EBA1) & m, (3, 9, 11, 15)[n % 4]), b, c
        h = [(p + q) & m for p, q in zip(h, (a, b, c, d))]
    return struct.pack("<4I", *h)


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    signed_in = False

    def log_message(self, *a):
        pass

    def deny(self, *asked):
        body = b"<html>Sign in</html>"
        self.send_response(401)
        for value in asked:
            self.send_header("WWW-Authenticate", value)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        auth = self.headers.get("Authorization", "")
        self.server.seen.append((self.path, auth.split(" ", 1)[0], self.client_address[1]))
        if self.path.startswith("/digest"):
            asked = f'Digest realm="place", nonce="{self.server.nonce}", qop="auth", algorithm={self.server.algorithm}, opaque="o"'
            p = signin.parameters(auth[7:]) if auth.startswith("Digest ") else {}
            good = signin.digest(asked, "me", "pass:wörd", "GET", self.path, p.get("cnonce", "x"))
            if not p or signin.parameters(good[7:])["response"] != p.get("response") or p.get("nonce") != self.server.nonce:
                return self.deny('Basic realm="place"', asked)
        elif self.path.startswith("/ntlm") and not self.signed_in:
            token = base64.b64decode(auth[5:]) if auth.startswith("NTLM ") else b""
            if not token:
                return self.deny("Negotiate", "NTLM") if "both" in self.path else self.deny("NTLM")
            if token[8] == 1:
                return self.deny("NTLM " + base64.b64encode(self.challenge()).decode())
            if not self.right(token):
                return self.deny("NTLM")
            self.signed_in = True
        start, end = 0, len(DATA) - 1
        rng = self.headers.get("Range")
        if rng:
            a, b = rng[6:].split("-")
            start, end = int(a), int(b) if b else end
        self.send_response(206 if rng else 200)
        if rng:
            self.send_header("Content-Range", f"bytes {start}-{end}/{len(DATA)}")
        self.send_header("Content-Length", str(end - start + 1))
        self.end_headers()
        try:
            self.wfile.write(DATA[start:end + 1])
        except OSError:
            self.close_connection = True

    def challenge(self) -> bytes:
        self.nonce = os.urandom(8)
        name = "TESTS".encode("utf-16-le")
        info = struct.pack("<HH", 2, len(name)) + name + struct.pack("<HH", 1, len(name)) + name + struct.pack("<HHQ", 7, 8, int((time.time() + 11644473600) * 10 ** 7)) + bytes(4)
        flags = 0x00800000 | 0x00080000 | 0x00008000 | 0x00000200 | 0x00000001 | 0x00010000 | 0x00000004 | 0x20000000 | 0x02000000
        at = 56
        return (b"NTLMSSP\0" + struct.pack("<I", 2) + struct.pack("<HHI", len(name), len(name), at) + struct.pack("<I", flags) + self.nonce + bytes(8) +
                struct.pack("<HHI", len(info), len(info), at + len(name)) + b"\x0a\0\x63\x45\0\0\0\x0f" + name + info)

    def right(self, token: bytes) -> bool:
        def field(at):
            n, _, where = struct.unpack_from("<HHI", token, at)
            return token[where:where + n]

        nt, domain, user = field(20), field(28).decode("utf-16-le"), field(36).decode("utf-16-le")
        self.server.names.append((domain, user))
        key = hmac.new(md4("s3cret".encode("utf-16-le")), (user.upper() + domain).encode("utf-16-le"), hashlib.md5).digest()
        return hmac.compare_digest(hmac.new(key, self.nonce + nt[16:], hashlib.md5).digest(), nt[:16])


class SignInTests(EngineTestCase):
    def setUp(self):
        super().setUp()
        self.site = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.site.handle_error = lambda *a: None  # (connections are closed midway)
        self.site.daemon_threads = True
        self.site.seen, self.site.names, self.site.nonce, self.site.algorithm = [], [], "abc", "SHA-256"
        threading.Thread(target=self.site.serve_forever, daemon=True).start()
        self.addCleanup(self.site.server_close)
        self.addCleanup(self.site.shutdown)

    def get(self, path, user="me", password="pass:wörd", **kw):
        t = self.mgr.create_task(f"http://127.0.0.1:{self.site.server_address[1]}{path}", auth_user=user, auth_password=password, **kw)
        self.mgr.add(t, "now")
        self.wait(t)
        return t

    def test_digest(self):
        for algorithm in ("MD5", "SHA-256", "MD5-sess"):
            self.site.algorithm = algorithm
            t = self.get("/digest/a.bin?x=1&y=2", connections=3)
            self.assertDownloaded(t, DATA)
        self.assertIn("Digest", [s for _, s, _ in self.site.seen])

    def test_a_wrong_password(self):
        t = self.get("/digest/a.bin", password="wrong")
        self.assertEqual((t.status, t.problem), (Status.FAILED, "denied"))
        self.assertLess(len(self.site.seen), 8)

    @unittest.skipUnless(os.name == "nt", "Windows sign-in")
    def test_ntlm(self):
        for path, user, names in (("/ntlm/a.bin", "WORK\\me", ("WORK", "me")), ("/ntlm/b.bin", "me@work.example.com", None), ("/ntlm/both.bin", "WORK\\me", None)):
            self.site.names.clear()
            t = self.get(path, user=user, password="s3cret", connections=1)
            if path.endswith("both.bin") and t.status == Status.FAILED:
                continue  # (Negotiate can ask for Kerberos, which there's none of here)
            self.assertDownloaded(t, DATA)
            if names:
                self.assertEqual(self.site.names[0], names)
        t = self.get("/ntlm/c.bin", user="WORK\\me", password="wrong")
        self.assertEqual((t.status, t.problem), (Status.FAILED, "denied"))

    def test_nothing_is_answered_without_a_login(self):
        t = self.mgr.create_task(f"http://127.0.0.1:{self.site.server_address[1]}/ntlm/x.bin")
        self.mgr.add(t, "now")
        self.wait(t)
        self.assertEqual(t.status, Status.FAILED)
        self.assertEqual({s for _, s, _ in self.site.seen}, {""})


class DigestTests(unittest.TestCase):
    def test_the_examples_in_the_standard(self):
        asked = ('realm="http-auth@example.org", qop="auth, auth-int", algorithm={}, nonce="7ypf/xlj9XXwfDPEoM4URrv/xwf94BcCAzFZH4GiTo0v", '
                 'opaque="FQhe/qaU925kfnzjCev0ciny7QMkPqMAFRtzCUYo5tdS"')
        for algorithm, response in (("MD5", "8ca523f5e9506fed4657c9700eebdbec"),
                                    ("SHA-256", "753927fa0e85d155564e2e272a28d1802ca10daf4496794697cf8db5856cb6c1")):
            got = signin.digest(asked.format(algorithm), "Mufasa", "Circle of Life", "GET", "/dir/index.html",
                                "f2/wE4q74E6zIJEtWaHKaf5wv/H5QzzpXusqGemxURZJ")
            self.assertEqual(signin.parameters(got[7:])["response"], response)
        self.assertEqual(signin.digest('realm="x", nonce="y", algorithm=ODD', "a", "b", "GET", "/"), "")
        self.assertEqual(signin.digest('realm="x", nonce="y", qop="auth-int"', "a", "b", "GET", "/"), "")
        self.assertEqual(signin.digest('realm="x"', "a", "b", "GET", "/"), "")

    def test_challenges(self):
        self.assertEqual(signin.challenges(['Basic realm="a, b", Digest realm="c", nonce="d, e", qop="auth"', "NTLM", "Negotiate abc=="]),
                         [("basic", 'realm="a, b"'), ("digest", 'realm="c", nonce="d, e", qop="auth"'), ("ntlm", ""), ("negotiate", "abc==")])
        self.assertEqual(signin.challenges([]), [])


class CookieFileTests(unittest.TestCase):
    def test_only_the_ones_for_that_site(self):
        text = "\n".join(("# Netscape HTTP Cookie File", "", ".example.com\tTRUE\t/\tTRUE\t0\tid\tone two",
                          "#HttpOnly_files.example.com\tFALSE\t/dl\tFALSE\t9999999999\tkey\tv=1", "other.com\tFALSE\t/\tTRUE\t0\tx\ty",
                          "example.com\tFALSE\t/\tTRUE\t0\tonly\there", ".example.com\tTRUE\t/\tTRUE\t100\told\tgone", "bad line", "a\tb\tc"))
        got = cookies_in(text, "files.example.com", 1000.0)
        self.assertEqual([(c["name"], c["value"], c["domain"], c["hostOnly"], c["path"], c["secure"]) for c in got],
                         [("id", "one two", "example.com", False, "/", True), ("key", "v=1", "files.example.com", True, "/dl", False)])
        self.assertEqual([c["name"] for c in cookies_in(text, "example.com", 1000.0)], ["id", "only"])
        self.assertEqual(cookies_in(text, "notexample.com", 1000.0), [])


if __name__ == "__main__":
    unittest.main()
