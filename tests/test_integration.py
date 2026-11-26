import http.client
import json
import os
import shutil
import socket
import sys
import tempfile
import unittest
from pathlib import Path

from downstream.integration import pairing
from downstream.integration.server import IntegrationServer, call_running_instance, find_running_instance

KEY = "ab" * 32
EXT = {"X-Downstream-Client": "extension", "Origin": "chrome-extension://abc"}


def free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


class IntegrationServerTests(unittest.TestCase):
    def setUp(self):
        self.port = free_port()
        self.received = []
        self.contacts = []
        self.allow_extensions = True
        self.server = IntegrationServer(self.port, lambda k, p: self.received.append((k, p)),
                                        lambda: self.allow_extensions, on_contact=self.contacts.append, key=KEY)
        self.assertTrue(self.server.start(), self.server.error)

    def tearDown(self):
        self.server.stop()

    def request(self, method, path, body=None, headers=None, host=None, key=KEY):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        h = {"Content-Type": "application/json"}
        if key:
            h["X-Downstream-Key"] = key
        h.update(headers or {})
        conn.putrequest(method, path, skip_host=True)
        conn.putheader("Host", host or f"127.0.0.1:{self.port}")
        data = json.dumps(body).encode() if body is not None else b""
        for k, v in h.items():
            conn.putheader(k, v)
        conn.putheader("Content-Length", str(len(data)))
        conn.endheaders(data)
        resp = conn.getresponse()
        payload = json.loads(resp.read() or b"{}")
        conn.close()
        return resp.status, payload

    def test_ping_proves_the_key_without_revealing_it(self):
        nonce = "0123456789abcdef0123456789abcdef"
        status, payload = self.request("GET", f"/ping?nonce={nonce}", headers={"X-Downstream-Client": "t"}, key="")
        self.assertEqual(status, 200)
        self.assertEqual(payload["app"], "Downstream")
        self.assertEqual(payload["proof"], pairing.proof(KEY, nonce))
        self.assertNotIn(KEY, json.dumps(payload))
        self.assertTrue(find_running_instance(self.port, KEY))
        self.assertFalse(find_running_instance(self.port, "cd" * 32))  # someone else's Downstream / an impostor

    def test_requires_client_header(self):
        status, _ = self.request("GET", "/ping")
        self.assertEqual(status, 403)
        status, _ = self.request("POST", "/add", {"items": ["https://x.org/a.zip"]})
        self.assertEqual(status, 403)
        self.assertEqual(self.received, [])

    def test_web_pages_are_refused(self):
        status, _ = self.request("POST", "/add", {"items": ["https://x.org/a.zip"]},
                                 headers={"X-Downstream-Client": "x", "Origin": "https://evil.example"})
        self.assertEqual(status, 403)
        status, _ = self.request("OPTIONS", "/add", headers={"Origin": "https://evil.example"})
        self.assertEqual(status, 403)
        self.assertEqual(self.received, [])

    def test_dns_rebinding_host_is_refused(self):
        status, _ = self.request("POST", "/add", {"items": ["https://x.org/a.zip"]},
                                 headers={"X-Downstream-Client": "x"}, host=f"evil.example:{self.port}")
        self.assertEqual(status, 403)

    def test_the_key_is_required(self):
        # Other programs, other Windows users and other extensions don't have it.
        for key in ("", "cd" * 32):
            self.assertEqual(self.request("POST", "/add", {"items": ["https://x.org/a.zip"]}, headers=EXT,
                                          key=key)[0], 403)
            self.assertEqual(self.request("POST", "/add", {"items": ["https://x.org/a.zip"]},
                                          headers={"X-Downstream-Client": "cli"}, key=key)[0], 403)
            self.assertEqual(self.request("POST", "/show", {}, headers={"X-Downstream-Client": "cli"}, key=key)[0],
                             403)
            self.assertEqual(self.request("GET", "/hello", headers=EXT, key=key)[0], 403)
        self.assertEqual(self.received, [])
        self.assertEqual(self.contacts, [])

    def test_extension_add(self):
        cookie = {"name": "s", "value": "1", "domain": ".x.org", "hostOnly": False, "path": "/", "secure": True,
                  "extra": "ignored"}
        body = {"items": [{"url": "https://x.org/a.zip", "referer": "https://x.org/", "cookies": "s=1",
                           "cookie_list": [cookie, {"name": 5}], "filename": "a.zip"},
                          "https://x.org/b.zip", {"nope": 1}], "batch": True}
        status, payload = self.request("POST", "/add", body, headers=EXT)
        self.assertEqual(status, 200)
        self.assertEqual(payload["count"], 2)
        kind, got = self.received[0]
        self.assertEqual(kind, "add")
        self.assertEqual(got["client"], "extension")
        self.assertTrue(got["batch"])
        self.assertEqual(got["items"][0]["cookies"], "s=1")
        self.assertEqual(got["items"][0]["cookie_list"], [{k: v for k, v in cookie.items() if k != "extra"}])
        self.assertEqual(got["items"][1]["url"], "https://x.org/b.zip")

    @unittest.skipUnless(sys.platform == "win32", "process lookup is Windows-only")
    def test_paired_extension_requests_name_the_browser(self):
        # The "browser" here is this test process: its connection is found in the TCP table.
        self.request("GET", "/ping?nonce=00112233445566778899aabbccddeeff", headers=EXT, key="")
        self.assertEqual(self.contacts, [])  # anyone can ping; only a paired extension counts
        self.assertEqual(self.request("GET", "/hello", headers=EXT)[0], 200)
        self.assertEqual([os.path.normcase(p) for p in self.contacts], [os.path.normcase(sys.executable)])
        call_running_instance(self.port, "/show", {}, key=KEY)  # a second launch isn't a browser
        self.assertEqual(len(self.contacts), 1)
        # Chromium sends no Origin on an extension's GET; the client header still identifies it.
        self.assertEqual(self.request("GET", "/hello", headers={"X-Downstream-Client": "extension"})[0], 200)
        self.assertEqual(len(self.contacts), 2)
        self.allow_extensions = False
        self.assertEqual(self.request("GET", "/hello", headers={"X-Downstream-Client": "extension"})[0], 403)

    def test_extension_refused_when_integration_off(self):
        self.allow_extensions = False
        status, _ = self.request("POST", "/add", {"items": ["https://x.org/a.zip"]}, headers=EXT)
        self.assertEqual(status, 403)
        # A second launch of the app (no Origin) still works.
        reply = call_running_instance(self.port, "/add", {"items": ["https://x.org/a.zip"]}, key=KEY)
        self.assertEqual(reply, {"ok": True, "count": 1})
        self.assertEqual(self.received[-1][1]["client"], "local")

    def test_bad_input(self):
        h = {"X-Downstream-Client": "x"}
        self.assertEqual(self.request("POST", "/add", {"items": "nope"}, headers=h)[0], 400)
        self.assertEqual(self.request("POST", "/add", {"items": []}, headers=h)[0], 400)
        self.assertEqual(self.request("POST", "/nothing", {}, headers=h)[0], 404)

    def test_show(self):
        self.assertEqual(call_running_instance(self.port, "/show", {}, key=KEY), {"ok": True})
        self.assertEqual(self.received[-1][0], "show")

    def test_port_is_exclusive(self):
        other = IntegrationServer(self.port, lambda k, p: None, lambda: True)
        self.assertFalse(other.start())
        self.assertIn("in use", other.error)


class PairingTests(unittest.TestCase):
    def setUp(self):
        self.home = Path(tempfile.mkdtemp(prefix="ds-pair-"))

    def tearDown(self):
        shutil.rmtree(self.home, ignore_errors=True)

    def test_key_is_made_once_and_kept(self):
        key = pairing.load_or_create_key(self.home)
        self.assertRegex(key, r"^[0-9a-f]{64}$")
        self.assertEqual(pairing.load_or_create_key(self.home), key)
        (self.home / "pairing.key").write_text("garbage")
        self.assertNotEqual(pairing.load_or_create_key(self.home), key)  # a broken key is replaced

    def test_extension_copy_holds_the_key_and_is_repaired(self):
        key = pairing.load_or_create_key(self.home)
        folder = pairing.prepare_extension(self.home, key)
        self.assertIn(key, (folder / "key.js").read_text())
        self.assertTrue((folder / "manifest.json").is_file())
        (folder / "background.js").write_text("// tampered")
        pairing.prepare_extension(self.home, key)
        self.assertNotIn("tampered", (folder / "background.js").read_text())


if __name__ == "__main__":
    unittest.main()
