"""Downloads from browser extensions made for aria2: what they may do, what they may not, and who's turned away."""

import http.client
import json
import threading
import time
import unittest
import urllib.request

from downstream.config import Settings
from downstream.integration import aria2
from downstream.integration.server import IntegrationServer

from .test_integration import free_port

KEY = "ab" * 32
SALT = "cd" * 16
SECRET = aria2.secret_for(KEY, SALT)
EXTENSION = "chrome-extension://mpkodccbngfoacfalldjimigbofkhgjn"


class ReceiverCase(unittest.TestCase):
    def setUp(self):
        self.on = True
        self.added = []
        self.receiver = aria2.Receiver(lambda: self.on, lambda: SECRET, self.added.append,
                                       stats=lambda: (2, 3, 4, 1500.7), status=lambda gid: ("active", 100, 40, 7.5))
        self.receiver.port = 7311

    def call(self, method, *params, secret=SECRET, call_id=1):
        body = {"jsonrpc": "2.0", "id": call_id, "method": method,
                "params": ([f"token:{secret}"] if secret is not None else []) + list(params)}
        status, answer = self.receiver.handle(json.dumps(body).encode(), lambda: r"C:\Browsers\comet.exe")
        return status, json.loads(answer)


class AddTests(ReceiverCase):
    def test_a_download_as_aria2_explorer_sends_it(self):
        status, answer = self.call("aria2.addUri", ["https://example.com/files/a.zip"], {
            "header": ["Cookie: sid=1; theme=dark", "User-Agent: Mozilla/5.0 Test"],
            "referer": "https://example.com/page", "out": "a.zip"}, call_id=7)
        self.assertEqual((status, answer["id"], answer["jsonrpc"]), (200, 7, "2.0"))
        self.assertRegex(answer["result"], r"^[0-9a-f]{16}$", "a GID, as aria2 gives")
        self.assertEqual(self.added, [{"url": "https://example.com/files/a.zip", "referer": "https://example.com/page",
                                       "cookies": "sid=1; theme=dark", "filename": "a.zip",
                                       "headers": {"User-Agent": "Mozilla/5.0 Test"}, "gid": answer["result"]}])
        self.assertEqual(self.receiver.last_taken[1], r"C:\Browsers\comet.exe")

    def test_only_what_a_download_needs(self):
        """The folder and everything else aria2 takes is ignored; so are headers that aren't the extension's to set."""
        self.call("aria2.addUri", ["https://example.com/x"], {
            "dir": r"C:\Windows\System32", "out": r"..\..\Startup\evil.exe", "on-download-complete": "calc.exe",
            "save-cookies": "x", "all-proxy": "http://evil", "check-certificate": "false", "referer": "javascript:alert(1)",
            "header": ["Host: internal", "Range: bytes=0-1", "Content-Length: 5", "Proxy-Authorization: x",
                       "Transfer-Encoding: chunked", "X-Fine: yes", "bad name: x", "X-Split: a\r\nInjected: 1", "no colon",
                       5, "Accept-Encoding: br", "Referer: https://example.com/from"]})
        self.assertEqual({k: v for k, v in self.added[0].items() if k != "gid"},
                         {"url": "https://example.com/x", "referer": "", "cookies": "", "filename": "evil.exe",
                          "headers": {"X-Fine": "yes"}})

    def test_other_shapes(self):
        self.call("aria2.addUri", ["https://example.com/x"])
        self.call("aria2.addUri", ["https://example.com/x"], {"header": "Cookie: only=one", "user-agent": "UA"})
        self.call("aria2.addUri", ["ftp://example.com/x"], "not options", 0)
        self.assertEqual([(i["cookies"], i["headers"]) for i in self.added], [("", {}), ("only=one", {"User-Agent": "UA"}),
                                                                             ("", {})])

    def test_addresses_that_arent(self):
        for uris in ([], "https://example.com", None, [5], ["file:///C:/Windows/win.ini"], ["javascript:alert(1)"],
                     ["data:text/plain,x"], ["magnet:?xt=1"], ["https://"], ["https://exa\nmple.com/"], ["http://[bad"],
                     ["https://example.com/" + "a" * 20000], ["https://example.com:99999999/"], [r"\\server\share\x"]):
            with self.subTest(str(uris)[:60]):
                status, answer = self.call("aria2.addUri", uris)
                self.assertEqual(status, 400)
                self.assertIn("error", answer)
        self.assertEqual(self.added, [])


class WhoTests(ReceiverCase):
    def test_without_the_secret(self):
        for secret in (None, "", "wrong", SECRET[:-1], SECRET + "0", SECRET.upper(), "é" * 40):
            for method in ("aria2.addUri", "aria2.getVersion", "aria2.getGlobalStat", "system.listMethods", "nonsense"):
                status, answer = self.call(method, ["https://example.com/x"], secret=secret)
                self.assertEqual((status, answer["error"]["message"]), (400, "Unauthorized"), (secret, method))
        body = {"id": 1, "method": "aria2.addUri", "params": [SECRET, ["https://example.com/x"]]}
        self.assertIn("error", json.loads(self.receiver.handle(json.dumps(body).encode())[1]), "not as a token")
        self.assertEqual(self.added, [])
        self.assertEqual(self.receiver.last_refused[1], "secret")

    def test_no_secret_matches_none(self):
        empty = aria2.Receiver(lambda: True, lambda: "", self.added.append)
        for token in ("token:", "", "token"):
            body = {"id": 1, "method": "aria2.addUri", "params": [token, ["https://example.com/x"]]}
            self.assertIn("Unauthorized", empty.handle(json.dumps(body).encode())[1].decode())
        self.assertEqual(self.added, [])

    def test_turned_off(self):
        self.on = False
        status, answer = self.call("aria2.addUri", ["https://example.com/x"])
        self.assertEqual(status, 400)
        self.assertIn("isn't taking downloads", answer["error"]["message"])
        self.assertEqual((self.added, self.receiver.last_refused[1]), ([], "off"))
        self.receiver.trial = True  # (Settings is open, with the box ticked)
        self.assertEqual(self.call("aria2.addUri", ["https://example.com/x"])[0], 200)

    def test_secrets(self):
        self.assertRegex(SECRET, r"^[0-9a-f]{40}$")
        self.assertNotIn(KEY[:16], SECRET)
        self.assertNotEqual(SECRET, aria2.secret_for(KEY, "ee" * 16), "a new salt makes a new secret")
        self.assertNotEqual(SECRET, aria2.secret_for("ef" * 32, SALT))
        self.assertEqual((aria2.secret_for("", SALT), aria2.secret_for(KEY, "")), ("", ""))
        s = Settings()
        self.assertFalse(s.aria2_enabled, "off until it's turned on")
        for value, kept in ((SALT, SALT), ("short", ""), ("../x", ""), ("AB" * 16, "")):
            s.aria2_salt = value
            s.validate()
            self.assertEqual(s.aria2_salt, kept)


class OtherCallTests(ReceiverCase):
    def test_what_it_tells(self):
        stat = self.call("aria2.getGlobalStat")[1]["result"]
        self.assertEqual((stat["numActive"], stat["numWaiting"], stat["numStopped"], stat["downloadSpeed"]),
                         ("2", "3", "4", "1500"))
        gid = self.call("aria2.addUri", ["https://example.com/x"])[1]["result"]
        status = self.call("aria2.tellStatus", gid, ["status"])[1]["result"]
        self.assertEqual((status["status"], status["totalLength"], status["completedLength"]), ("active", "100", "40"))
        self.assertNotIn("example.com", json.dumps(status), "not the address")
        for method in ("aria2.tellActive", "aria2.tellWaiting", "aria2.tellStopped"):
            self.assertEqual(self.call(method, 0, 1000)[1]["result"], [], "nothing about the list")
        self.assertIn("error", self.call("aria2.tellStatus", "0123456789abcdef")[1], "only its own downloads")

    def test_what_it_wont_do(self):
        gid = self.call("aria2.addUri", ["https://example.com/x"])[1]["result"]
        for method in ("aria2.remove", "aria2.forceRemove", "aria2.pause", "aria2.pauseAll", "aria2.shutdown", "aria2.forceShutdown",
                       "aria2.addTorrent", "aria2.addMetalink", "aria2.changeOption", "aria2.saveSession",
                       "aria2.removeDownloadResult", "aria2.getFiles", "aria2.getUris", "__class__", "_call", ""):
            answer = self.call(method, gid)[1]
            self.assertEqual(answer["error"]["code"], -32601, method)
        self.assertEqual(self.call("aria2.changeGlobalOption", {"dir": "C:\\"})[1]["result"], "OK", "taken, and ignored")
        self.assertEqual(len(self.added), 1)

    def test_several_calls_at_once(self):
        ok = {"id": 1, "method": "aria2.addUri", "params": [f"token:{SECRET}", ["https://example.com/1"]]}
        bad = {"id": 2, "method": "aria2.addUri", "params": ["token:no", ["https://example.com/2"]]}
        status, answer = self.receiver.handle(json.dumps([ok, bad]).encode())
        answers = json.loads(answer)
        self.assertEqual((status, [a["id"] for a in answers], ["result" in a for a in answers]), (200, [1, 2], [True, False]))
        calls = [{"methodName": "aria2.addUri", "params": [f"token:{SECRET}", ["https://example.com/3"]]},
                 {"methodName": "aria2.addUri", "params": ["token:no", ["https://example.com/4"]]},
                 {"methodName": "system.multicall", "params": [[]]}, "nonsense"]
        answers = self.call("system.multicall", calls, secret=None)[1]["result"]
        self.assertEqual([isinstance(a, list) for a in answers], [True, False, False, False])
        self.assertEqual([i["url"][-1] for i in self.added], ["1", "3"], "each needs the secret itself")
        self.assertIn("error", self.call("system.multicall", [calls[0]] * 101, secret=None)[1])

    def test_nonsense(self):
        for body in (b"", b"{", b"null", b"5", b'"x"', b"[]", b"\xff\xfe", b'{"method": 5}', b'{"id": 1}',
                     b'{"id": {}, "method": "aria2.addUri", "params": {}}', b"[" * 5000, b'{"method": "x", "params": "y"}'):
            with self.subTest(body[:20]):
                status, answer = self.receiver.handle(body)
                self.assertEqual(status, 400)
                self.assertIn("error", json.loads(answer))
        self.assertEqual(json.loads(self.receiver.handle(b"[" + b"1," * 200 + b"1]")[1])["error"]["code"], -32600)

    def test_a_fault_inside_stays_inside(self):
        def broken(item):
            raise RuntimeError("secret details")

        receiver = aria2.Receiver(lambda: True, lambda: SECRET, broken)
        body = {"id": 1, "method": "aria2.addUri", "params": [f"token:{SECRET}", ["https://example.com/x"]]}
        with self.assertLogs("downstream.integration.aria2", "ERROR"):
            answer = receiver.handle(json.dumps(body).encode())[1].decode()
        self.assertNotIn("secret details", answer)
        self.assertIn("error", answer)


class TryItTests(ReceiverCase):
    def test_caught(self):
        url = self.receiver.start_test()
        self.assertTrue(url.startswith("http://localhost:7311/test/"))
        path = url[len("http://localhost:7311"):]
        self.assertIsNone(self.receiver.test_state()["fetched"])
        self.assertIn(b"test file", self.receiver.test_file(path))
        self.assertIsNotNone(self.receiver.test_state()["fetched"])
        self.assertEqual(self.call("aria2.addUri", [url], {})[0], 200)
        state = self.receiver.test_state()
        self.assertTrue(state["caught"])
        self.assertEqual(state["program"], r"C:\Browsers\comet.exe")
        self.assertEqual(self.added, [], "the test isn't a download")

    def test_only_the_test_under_way(self):
        old = self.receiver.start_test()
        new = self.receiver.start_test()
        self.assertNotEqual(old, new)
        for path in (old[len("http://localhost:7311"):], "/test/", "/test/x/downstream-test.txt", "/test/../jsonrpc"):
            self.assertIsNone(self.receiver.test_file(path))
        self.call("aria2.addUri", [old], {})
        self.call("aria2.addUri", [new.replace("7311", "7312")], {})
        self.call("aria2.addUri", [new.replace("localhost", "example.com")], {})
        self.assertIsNone(self.receiver.test_state()["caught"])
        self.assertEqual(len(self.added), 3, "anything else is an ordinary download")
        self.receiver._test["started"] -= aria2.TEST_LIFE + 1
        self.assertIsNone(self.receiver.test_file(new[len("http://localhost:7311"):]), "and it doesn't last")

    def test_without_the_secret(self):
        url = self.receiver.start_test()
        self.call("aria2.addUri", [url], {}, secret="wrong")
        self.assertIsNone(self.receiver.test_state()["caught"])
        self.assertEqual(self.receiver.last_refused[1], "secret")


class OverTheNetworkTests(unittest.TestCase):
    """Through the local API, as a browser's extension reaches it."""

    def setUp(self):
        self.added = []
        self.other = []
        self.receiver = aria2.Receiver(lambda: True, lambda: SECRET, self.added.append)
        self.port = free_port()
        self.server = IntegrationServer(self.port, lambda k, p: self.other.append((k, p)), lambda: False, key=KEY,
                                        receiver=self.receiver)
        self.assertTrue(self.server.start(), self.server.error)
        self.addCleanup(self.server.stop)

    def post(self, path="/jsonrpc", origin=EXTENSION, host=None, secret=SECRET, body=None, method="POST", **headers):
        data = body if body is not None else json.dumps({
            "jsonrpc": "2.0", "id": 0, "method": "aria2.addUri",
            "params": [f"token:{secret}", ["https://example.com/a.zip"], {"out": "a.zip"}]}).encode()
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        conn.putrequest(method, path, skip_host=True, skip_accept_encoding=True)
        conn.putheader("Host", host or f"localhost:{self.port}")
        if origin is not None:
            conn.putheader("Origin", origin)
        for name, value in {"Content-Type": "application/json", "Accept": "application/json", **headers}.items():
            conn.putheader(name, value)
        conn.putheader("Content-Length", str(len(data)))
        conn.endheaders(data)
        resp = conn.getresponse()
        raw, found = resp.read(), dict(resp.getheaders())
        conn.close()
        return resp.status, raw, found

    def test_from_an_extension(self):
        for origin in (EXTENSION, "moz-extension://0b1c", "extension://x"):
            status, raw, headers = self.post(origin=origin)
            self.assertEqual(status, 200, raw)
            self.assertRegex(json.loads(raw)["result"], r"^[0-9a-f]{16}$")
            self.assertNotIn("Access-Control-Allow-Origin", headers, "no web page may read the answer")
        self.assertEqual(len(self.added), 3)

    def test_from_anywhere_else(self):
        for origin in (None, "", "null", "https://evil.example", "http://localhost:7311", f"http://localhost:{self.port}",
                       "https://chrome-extension.example", "file://", "http://chrome-extension://x"):
            status, raw, _ = self.post(origin=origin)
            self.assertEqual(status, 403, origin)
        for host in ("evil.example", f"evil.example:{self.port}", "localhost", f"127.0.0.1:{self.port + 1}"):
            self.assertEqual(self.post(host=host)[0], 403, f"another host name ({host}): DNS rebinding")
        self.assertEqual(self.post(secret="wrong")[0], 400)
        self.assertEqual(self.post(method="OPTIONS", body=b"")[0], 403, "no preflight passes")
        self.assertNotEqual(self.post(method="GET", body=b"")[0], 200)
        self.assertEqual(self.post(path="/jsonrpc/")[0], 403)
        self.assertEqual(self.added, [])

    def test_the_secret_opens_nothing_else(self):
        for path in ("/add", "/show"):
            for key in (SECRET, f"token:{SECRET}"):
                status, _, _ = self.post(path, body=b'{"items": ["https://example.com/x"]}',
                                         **{"X-Downstream-Client": "extension", "X-Downstream-Key": key})
                self.assertEqual(status, 403)
        self.assertEqual(self.other, [])

    def test_too_big(self):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        conn.putrequest("POST", "/jsonrpc")
        conn.putheader("Origin", EXTENSION)
        conn.putheader("Content-Length", str(50 * 1024 * 1024))
        conn.endheaders()
        self.assertEqual(conn.getresponse().status, 413)
        conn.close()

    def test_without_a_receiver(self):
        server = IntegrationServer(free_port(), lambda k, p: None, lambda: False, key=KEY)
        self.assertTrue(server.start())
        self.addCleanup(server.stop)
        self.port = server.port
        self.assertEqual(self.post()[0], 403)
        self.assertEqual(self.post("/test/x/downstream-test.txt", method="GET", body=b"")[0], 403)

    def test_trying_it(self):
        """The whole way: the browser starts the test download, and its extension hands it over."""
        url = self.receiver.start_test()
        with urllib.request.urlopen(url, timeout=5) as resp:
            self.assertEqual(resp.headers["Content-Disposition"], 'attachment; filename="downstream-test.txt"')
            self.assertEqual(resp.headers["X-Content-Type-Options"], "nosniff")
            self.assertIn(b"test file", resp.read())
        path = url[url.index("/test/"):]
        self.assertEqual(self.post(path, host="evil.example", method="GET", body=b"")[0], 403)
        self.assertEqual(self.post("/test/guess/downstream-test.txt", method="GET", body=b"")[0], 404)
        self.post(body=json.dumps({"jsonrpc": "2.0", "id": 1, "method": "aria2.addUri", "params": [
            f"token:{SECRET}", [url], {"out": "downstream-test.txt"}]}).encode())
        self.assertTrue(self.receiver.test_state()["caught"])
        self.assertEqual(self.added, [])

    def test_many_at_once(self):
        def send():
            for _ in range(5):
                self.assertEqual(self.post()[0], 200)

        threads = [threading.Thread(target=send) for _ in range(8)]
        started = time.time()
        for t in threads:
            t.start()
        for t in threads:
            t.join(30)
        self.assertEqual(len(self.added), 40)
        self.assertEqual(len({i["gid"] for i in self.added}), 40)
        self.assertLess(time.time() - started, 20)


if __name__ == "__main__":
    unittest.main()
