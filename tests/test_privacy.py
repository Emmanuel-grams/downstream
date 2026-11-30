"""Hiding this PC's address, what sites are told, what's kept on this PC, and keeping sites off the home network."""

import io
import json
import os
import socket
import sys
import tarfile
import tempfile
import time
import unittest
import urllib.request
from pathlib import Path
from unittest import mock

from downstream import privacy, winapi
from downstream.config import PRIVATE_USER_AGENT, Settings, is_encrypted
from downstream.engine import DownloadManager, Status, extract, http, route
from downstream.engine.errors import DownloadError, FatalDownloadError
from downstream.engine.task import DownloadTask
from downstream.util import sanitize_filename
from tests.fake_server import payload
from tests.ftp_server import FtpServer
from tests.socks_server import SocksServer
from tests.test_engine import EngineTestCase as _EngineTestCase


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class HidingTests(_EngineTestCase):
    def setUp(self):
        super().setUp()
        route._tor_found = (0.0, 0)
        for patch in (mock.patch("downstream.engine.task.ROUTE_WAIT", 0.3), mock.patch.object(route, "TOR_PORTS", ())):
            patch.start()
            self.addCleanup(patch.stop)

    def asked(self, name):
        return [h for path, h in self.server.httpd.seen if f"/{name}" in path]

    def until(self, what, seconds=8.0):
        deadline = time.monotonic() + seconds
        while not what() and time.monotonic() < deadline:
            time.sleep(0.02)
        self.assertTrue(what())

    def test_tor_is_waited_for_and_nothing_goes_out_without_it(self):
        self.settings.hide_with = "tor"
        data = payload(900_000, seed=41)
        task = self.mgr.create_task(self.server.url("/file/900000/tor.bin?seed=41", host="localhost"), connections=16)
        self.mgr.add(task)
        self.until(lambda: task.problem == "route" and task.retry_at)
        self.assertIn("Tor isn't running", task.error)
        time.sleep(1.2)  # (several looks)
        self.assertEqual(self.asked("tor.bin"), [])
        self.assertEqual(sum("Waiting" in line for _, line in task.log_lines), 1, "said once")
        self.assertEqual((task.connection_limit(), task.attempt), (route.TOR_MOST, 0))
        with SocksServer() as proxy, mock.patch.object(route, "TOR_PORTS", (free_port(), proxy.port)):
            self.wait(task)
            self.assertDownloaded(task, data)
            self.assertTrue(proxy.seen and all(kind == 3 for kind, *_ in proxy.seen), "names are looked up by Tor")
            self.assertLessEqual(len(self.asked("tor.bin")), 4 + 3)

    def test_when_tor_goes_away_halfway(self):
        self.settings.hide_with = "tor"
        data = payload(3_000_000, seed=46)
        with SocksServer() as proxy, mock.patch.object(route, "TOR_PORTS", (proxy.port,)):
            task = self.mgr.create_task(self.server.url("/file/3000000/half.bin?seed=46&rate=400000"), connections=3)
            self.mgr.add(task)
            self.until(lambda: task.downloaded > 500_000)
            with mock.patch.object(route, "TOR_PORTS", ()):
                route._tor_found = (0.0, 0)
                for w in list(task._workers):  # (Tor drops what it carried)
                    w.kick()
                self.until(lambda: task.problem == "route" and task.retry_at)
                before = len(self.asked("half.bin"))
                time.sleep(0.8)
                self.assertEqual(len(self.asked("half.bin")), before, "nothing straight")
                self.assertGreater(task.downloaded, 0, "what it has is kept")
            self.wait(task)
            self.assertDownloaded(task, data)
            host = self.mgr.network.hosts.get("127.0.0.1")
            self.assertTrue(host is None or host.allowed(time.monotonic()) == 32, "the site isn't blamed for it")

    def test_it_can_be_stopped_while_waiting(self):
        self.settings.hide_with = "tor"
        task = self.mgr.create_task(self.server.url("/file/5000/stop.bin"))
        self.mgr.add(task)
        self.until(lambda: task.problem == "route")
        self.mgr.pause(task)
        self.wait(task)
        self.assertEqual(task.status, Status.PAUSED)

    def test_something_else_on_tors_port_is_not_tor(self):
        with mock.patch.object(route, "TOR_PORTS", (self.server.port,)), self.assertRaises(route.RouteError):
            route.tor()

    def test_a_proxy_to_hide_behind(self):
        self.settings.hide_with = "proxy"
        opts = self.mgr.transport_options()
        with self.assertRaises(route.RouteError):
            route.way_out(opts)
        opts.proxy_mode, opts.proxy = "custom", "socks5://127.0.0.1:9"
        link, handler = route.way_out(opts)
        self.assertTrue(link.socks_proxy.remote_dns, "names are looked up at its end, as hiding needs")
        self.assertEqual(handler.proxies, {})
        opts.hide = "none"
        self.assertFalse(route.way_out(opts)[0].socks_proxy.remote_dns, "as it's written, otherwise")

    @unittest.skipUnless(sys.platform == "win32", "Windows' network connections")
    def test_only_over_one_connection(self):
        loop = next(a for a in route.adapters() if a.loopback)
        self.assertIn("127.0.0.1", loop.addresses)
        self.assertTrue(any(not a.loopback and a.name and a.index for a in route.adapters()))
        self.settings.hide_with, self.settings.vpn_adapter = "vpn", "No such connection"
        data = payload(700_000, seed=42)
        task = self.mgr.create_task(self.server.url("/file/700000/vpn.bin?seed=42"), connections=4)
        self.mgr.add(task)
        self.until(lambda: task.problem == "route")
        self.assertIn("“No such connection” isn't connected", task.error)
        self.assertEqual(self.asked("vpn.bin"), [])
        self.settings.vpn_adapter = loop.name
        self.wait(task)
        self.assertDownloaded(task, data)
        down = route.Adapter("VPN", up=False, addresses=("10.0.0.2",))
        with mock.patch.object(route, "adapters", lambda: [down]), self.assertRaises(route.RouteError):
            route.connect_over("VPN", ("127.0.0.1", self.server.port), 2)

    @unittest.skipUnless(sys.platform == "win32", "Windows' network connections")
    def test_an_address_that_connection_cannot_reach(self):
        # (bound to the connection's own address, it can't slip out over another)
        loop = next(a for a in route.adapters() if a.loopback)
        bound = []
        real = socket.socket.bind
        with mock.patch.object(socket.socket, "bind", lambda s, a: (bound.append(a), real(s, a))[1]):
            route.connect_over(loop.name, ("127.0.0.1", self.server.port), 2).close()
        self.assertEqual(bound, [("127.0.0.1", 0)])
        with self.assertRaises(OSError):
            route.connect_over(loop.name, ("192.0.2.1", 80), 1.0)

    def test_ftp(self):
        with FtpServer({"/a.bin": b"x" * 5000}) as ftp:
            for way in ("tor", "proxy"):
                self.settings.hide_with = way
                task = self.download_url(ftp.url("/a.bin"))
                self.assertEqual(task.status, Status.FAILED)
                self.assertIn("FTP downloads can't go through Tor or a proxy", task.error)
            self.settings.hide_with, self.settings.proxy_mode = "none", "system"
            with mock.patch.object(route, "windows_proxy", return_value="http://proxy:80"):
                self.assertIn("can't go through a proxy yet", self.download_url(ftp.url("/a.bin")).error)

    def download_url(self, url):
        task = self.mgr.create_task(url)
        self.mgr.add(task)
        self.wait(task)
        return task

    def test_changing_it_takes_effect_at_once(self):
        task = self.mgr.create_task(self.server.url("/file/4000000/move.bin?seed=43&rate=600000"), connections=2)
        stuck = self.mgr.create_task(self.server.url("/file/4000000/stuck.bin?seed=44&rate=600000&norange=1"))
        for t in (task, stuck):
            self.mgr.add(t)
        self.until(lambda: task.downloaded > 200_000 and stuck.downloaded > 200_000)
        with SocksServer() as proxy:
            before = self.mgr.way_out()
            self.settings.proxy_mode, self.settings.proxy = "custom", f"socks5h://127.0.0.1:{proxy.port}"
            self.settings.hide_with = "proxy"
            self.assertNotEqual(self.mgr.way_out(), before)
            kept_so_far = task.downloaded
            self.assertEqual(self.mgr.reroute(), 1, "the one that can't resume goes on")
            self.until(lambda: len(proxy.seen) > 0)
            self.until(lambda: task.is_running and task.status == Status.DOWNLOADING and task.via == "proxy")
            self.assertGreaterEqual(task.downloaded, kept_so_far)
            for t in (task, stuck):
                self.mgr.pause(t)
                self.wait(t)

    def test_connections_are_not_reused_another_way(self):
        data = payload(50_000, seed=45)
        self.assertDownloaded(self.download("/file/50000/one.bin?seed=45"), data)
        with SocksServer() as proxy:
            self.settings.proxy_mode, self.settings.proxy = "custom", f"socks5h://127.0.0.1:{proxy.port}"
            self.assertDownloaded(self.download("/file/50000/two.bin?seed=45"), data)
            self.assertTrue(proxy.seen)

    def test_updates_and_checks_go_the_same_way(self):
        from downstream import updates

        self.settings.hide_with, self.settings.vpn_adapter = "vpn", "X"
        opts = updates.options(self.mgr.transport_options())
        self.assertEqual((opts.hide, opts.adapter, opts.verify_tls), ("vpn", "X", True))
        with self.assertRaises(DownloadError) as caught:
            privacy.what_sites_see(self.mgr.transport_options())
        self.assertEqual(caught.exception.problem, "route")

    def test_what_sites_see(self):
        class Answer:
            def __init__(self, data):
                self.data = data

            def read(self, n):
                data, self.data = self.data[:n], self.data[n:]
                return data

            def close(self):
                pass

        full = (b'{"ip":"203.0.113.9","city":"Dallas","country":"US","org":"AS64500 Example <b>Cable</b>, Inc."}')
        six, tor, not_tor = b'{"ip":"2001:db8::1"}', b'{"IsTor":true,"IP":"203.0.113.9"}', b'{"IsTor":false,"IP":"203.0.113.8"}'

        def look(hide="none", **answers):
            asked = []

            def answer(url, headers, opts):
                asked.append({privacy.ABOUT: "about", privacy.ABOUT6: "six", privacy.TOR: "tor"}[url])
                self.assertTrue(opts.verify_tls)
                self.assertEqual(set(headers), {"User-Agent", "Accept"})
                data = answers.get(asked[-1])
                if data is None:
                    raise DownloadError("no answer")
                return Answer(data)

            with mock.patch.object(privacy, "open_stream", answer):
                return privacy.what_sites_see(http.TransportOptions(hide=hide)), sorted(asked)

        s, asked = look(about=full, six=six)
        self.assertEqual((s.ip, s.ip6, s.place, s.provider, s.tor, s.way),
                         ("203.0.113.9", "2001:db8::1", "Dallas, US", "Example bCable/b, Inc.", None, "none"))
        self.assertEqual(asked, ["about", "six"])
        self.assertEqual(s.lines(), ["203.0.113.9 · Dallas, US · Example bCable/b, Inc.", "2001:db8::1"])
        s, asked = look("tor", about=full, tor=tor)
        self.assertEqual((s.ip6, s.tor, asked), ("", True, ["about", "tor"]))
        s, asked = look("proxy", about=full)
        self.assertEqual((s.tor, asked), (None, ["about"]))
        s, asked = look(tor=not_tor)  # the first doesn't answer
        self.assertEqual((s.ip, s.place, s.tor), ("203.0.113.8", "", False))
        s, _ = look(about=six)
        self.assertEqual((s.ip, s.ip6, s.lines()), ("", "2001:db8::1", ["No IPv4 address", "2001:db8::1"]))
        for bad in (b"", b"<html>", b'{"ip":"<b>"}', b"[]", b'{"city":"x"}'):
            with self.assertRaises(DownloadError):
                look(about=bad, six=bad, tor=bad)

    def test_comparing(self):
        S = privacy.Sighting
        own, vpn = S("203.0.113.1", "2001:db8::1", at=1), S("198.51.100.7", "", way="vpn", at=2)
        self.assertIsNone(privacy.before([]))
        self.assertIsNone(privacy.before([own]))
        self.assertIs(privacy.before([own, vpn]), own)
        again = S("198.51.100.7", "", way="vpn", at=3)
        self.assertIs(privacy.before([own, vpn, again]), own, "still compared with what's different")
        self.assertIs(privacy.before([own, S("203.0.113.1", "2001:db8::1", at=2)]), own)
        for now, then, words, good in (
            (own, None, "To compare: connect your VPN", True),
            (vpn, own, "Different from before", True),
            (own, own, "The same as before", True),
            (S("203.0.113.1", "2001:db8::1", way="vpn"), own, "The same as before", False),
            (S("198.51.100.7", "2001:db8::1"), own, "changed, but not your IPv6 one", False),
            (S("203.0.113.1", "2001:db8::2"), own, "changed, but not your IPv4 one", False),
            (S("198.51.100.7", way="tor", tor=False), own, "isn't one of Tor's", False),
            (S("198.51.100.7", way="tor", tor=True), None, "It's one of Tor's", True),
        ):
            text, ok = privacy.compare(now, then)
            self.assertIn(words, text)
            self.assertEqual(ok, good, text)
            for address in ("203.0.113", "198.51", "2001:"):
                self.assertNotIn(address, text)


class RequestTests(_EngineTestCase):
    def seen(self, name):
        return [h for path, h in self.server.httpd.seen if f"/{name}" in path][0]

    def test_private_requests(self):
        cookies = [{"domain": "127.0.0.1", "hostOnly": True, "name": "session", "value": "s3cret", "path": "/"}]
        about = {"referer": self.server.url("/page"), "browser_cookies": cookies,
                 "headers": {"User-Agent": "Mine/1", "Accept-Language": "nl", "Sec-Ch-Ua": "x", "X-Api-Key": "k3y"}}
        self.settings.remember_login("127.0.0.1", "bob", "hunter2")
        self.download("/file/5000/open.bin", **about)
        h = self.seen("open.bin")
        self.assertEqual((h["cookie"], h["user-agent"], h["accept-language"]), ("session=s3cret", "Mine/1", "nl"))
        self.assertIn("authorization", h)
        self.settings.private_requests = True
        self.download("/file/5000/private.bin", **about)
        h = self.seen("private.bin")
        for name in ("cookie", "referer", "authorization", "accept-language", "sec-ch-ua"):
            self.assertNotIn(name, h)
        self.assertEqual((h["user-agent"], h["x-api-key"]), (PRIVATE_USER_AGENT, "k3y"), "a typed header is meant")
        self.download("/file/5000/typed.bin", auth_user="me", auth_password="mine", cookies="typed=1")
        h = self.seen("typed.bin")
        self.assertIn("authorization", h, "typed for this download")
        self.assertEqual(h["cookie"], "typed=1")

    def test_the_windows_own_requests_are_as_private(self):
        from downstream.ui.dialogs import request_parts

        s = Settings(private_requests=True)
        headers, creds = request_parts(s, "https://example.com/a", "https://example.org/", "a=b", "bob", "pw",
                                       {"User-Agent": "Mine/1", "X-Api-Key": "k"}, [{"name": "a"}], True)
        self.assertEqual(headers, {"User-Agent": PRIVATE_USER_AGENT, "Accept": "*/*"})
        self.assertEqual((creds.headers, creds.jar), ({"X-Api-Key": "k"}, None))

    def test_saved_logins_are_only_sent_encrypted(self):
        s = self.settings
        s.remember_login("example.com", "bob", "pw")
        for url in ("https://example.com/a", "ftps://files.example.com/a"):
            self.assertEqual(s.login_for(url)["user"], "bob")
            self.assertIsNone(s.login_for(url, withheld=True))
        for url in ("http://example.com/a", "ftp://example.com/a", "http://files.example.com/a"):
            self.assertIsNone(s.login_for(url), url)
            self.assertEqual(s.login_for(url, withheld=True)["user"], "bob")
            self.assertEqual(self.mgr.create_task(url).auth_user, "")
        s.remember_login("http://old.example.org/x", "amy", "pw")  # remembered where it's typed for such an address
        self.assertEqual(s.login_for("http://old.example.org/y")["user"], "amy")
        self.assertTrue(is_encrypted("http://localhost:80/"), "it doesn't leave this PC")
        self.assertFalse(is_encrypted("http://192.168.1.4/"))

    def test_https_first(self):
        task = self.mgr.create_task("http://example.com/file.zip?x=1")
        asked = []

        def answer(url, headers, opts, **kw):
            asked.append((url, kw["creds"].origin))
            got = outcomes.pop(0)
            if isinstance(got, Exception):
                raise got
            return got

        def result(kind="application/zip"):
            return http.ProbeResult("u", 200, 5, True, "file.zip", kind, "", "")

        good = result()
        with mock.patch.object(http, "probe", answer):
            for outcomes, expected, https in (
                ([good], good, True),
                ([DownloadError("Connection refused by the server"), good], good, False),
                ([result("text/html"), good], good, False),
                ([FatalDownloadError("The site's certificate isn't valid", problem="certificate"), good], good, False),
            ):
                asked.clear()
                task._no_https, task._creds = False, task.credentials()
                task._headers, task._transport = {}, self.mgr.transport_options()
                self.assertIs(task._probe(), expected)
                self.assertEqual(asked[0], ("https://example.com/file.zip?x=1", "https://example.com:443"))
                self.assertEqual(len(asked), 1 if https else 2)
                self.assertEqual(task._creds.origin, "https://example.com:443" if https else "http://example.com:80")
            outcomes = [DownloadError("The site is busy", problem="busy")]
            task._no_https = False
            with self.assertRaises(DownloadError):  # it's there, only busy
                task._probe()
            for url, on in (("http://example.com:8080/a.zip", True), ("http://nas/a.zip", True),
                            ("http://192.168.0.2/a.zip", True), ("https://example.com/a.zip", True),
                            ("http://example.com/a.zip", False)):
                self.settings.https_first = on
                other = self.mgr.create_task(url)
                other._creds, other._headers, other._transport = other.credentials(), {}, self.mgr.transport_options()
                asked.clear()
                outcomes = [good]
                other._probe()
                self.assertEqual([u for u, _ in asked], [url])

    def test_whether_it_is_encrypted(self):
        for url, encrypted in (("https://example.com/a", True), ("http://example.com/a", False), ("http://nas/a", True),
                               ("ftp://example.com/a", False)):
            self.assertEqual(self.mgr.create_task(url).encrypted, encrypted, url)
        task = self.mgr.create_task("http://example.com/a")
        task.final_url = "https://example.com/a"
        self.assertTrue(task.encrypted)

    def test_a_certificate_is_skipped_for_one_download_only(self):
        seen = {}

        def answer(url, headers, opts, **kw):
            seen[url] = opts.verify_tls
            raise FatalDownloadError("no")

        a, b = self.mgr.create_task("https://a.example/"), self.mgr.create_task("https://b.example/")
        a.unchecked = True
        a.auth_user, a.login_saved = "bob", True
        with mock.patch.object(http, "probe", answer):
            for t in (a, b):
                self.mgr.add(t)
                self.wait(t)
        self.assertEqual(seen, {"https://a.example/": False, "https://b.example/": True})
        self.assertEqual(a.credentials().headers, {}, "a saved login isn't sent unchecked")
        self.assertFalse(DownloadTask.from_dict(a.to_dict()).unchecked, "until Downstream closes")


class HomeNetworkTests(_EngineTestCase):
    def test_which_addresses_are_local(self):
        for ip in ("127.0.0.1", "10.1.2.3", "192.168.1.1", "172.16.0.9", "169.254.1.1", "0.0.0.0", "::1", "fe80::1%4",
                   "fd00::1", "::ffff:192.168.1.1"):
            self.assertTrue(route.is_local_ip(ip), ip)
        for ip in ("8.8.8.8", "203.0.114.1", "2606:4700::1111", "nonsense", ""):
            self.assertFalse(route.is_local_ip(ip), ip)
        for name in ("localhost", "router", "nas.local", "printer.lan", "x.home.arpa", "192.168.0.1", "[::1]".strip("[]"),
                     "2130706433", "0x7f.1", "127.1", "LOCALHOST."):
            self.assertTrue(route.is_local_name(name), name)
        for name in ("example.com", "8.8.8.8", "1e100.net", "abc.de", "", "local.example.com"):
            self.assertFalse(route.is_local_name(name), name)

    def test_the_guard(self):
        g = route.Guard()
        g.check(False, "example.com")
        with self.assertRaises(route.LocalAddress):
            g.check(True, "router")
        g = route.Guard()
        g.check(True, "nas")  # the download is from the home network itself
        g.check(True, "nas2")
        g.check(False, "example.com")
        g.check(True, "nas")
        route.Guard(on=False, public=True).check(True, "router")
        with self.assertRaises(route.LocalAddress):
            route.Guard(public=True).check(True, "rebound.example.com")

    def test_a_redirect_into_the_home_network(self):
        # ("localhost" plays the router, and 127.0.0.1 a site on the internet)
        to = self.server.url("/file/5000/router.bin", host="localhost")
        path = "/redirect?to=" + urllib.request.quote(to, safe="")
        with mock.patch.object(route, "is_local_name", lambda h: h == "localhost"):
            task = self.download(path, filename="a.bin")
            self.assertEqual(task.status, Status.FAILED)
            self.assertIn("a device on your own network (localhost)", task.error)
            self.assertFalse(any(p.startswith("/file/5000/router.bin") for p, _ in self.server.httpd.seen))
            self.settings.guard_local = False
            self.assertDownloaded(self.download(path, filename="b.bin"), payload(5000))

    def test_a_name_that_comes_to_mean_a_device_here(self):
        opts = self.mgr.transport_options()
        opts.public_only = True
        with self.assertRaises(route.LocalAddress):
            http.open_stream(self.server.url("/file/5000/rebound.bin"), {}, opts)
        self.assertFalse(any("rebound.bin" in p for p, _ in self.server.httpd.seen), "not even asked")
        with mock.patch.object(route, "is_local_ip", lambda ip: False):
            http.POOL.close_all()
            stream = http.open_stream(self.server.url("/file/5000/ok.bin"), {}, self.mgr.transport_options())
            self.assertTrue(stream.public)
            stream.close()

    def test_a_web_page_linking_to_a_device_here(self):
        task = self.download("/file/5000/linked.bin", referer="https://example.com/page")
        self.assertIn("your own network", task.error)
        self.assertDownloaded(self.download("/file/5000/own.bin", referer="http://localhost/page"), payload(5000))


class OnThisPcTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="ds-priv-"))
        self.settings = Settings(download_dir=str(self.tmp))
        self.state = self.tmp / "downloads.json"
        os.environ.pop("DOWNSTREAM_HOME", None)

    def saved(self, **settings):
        for k, v in settings.items():
            setattr(self.settings, k, v)
        m = DownloadManager(self.settings, self.state)
        t = m.create_task("https://example.com/Secret%20Plans.pdf", checksum_type="md5", checksum_value="0" * 32,
                          auth_user="alice")
        m.add(t, "paused")
        m.save()
        return self.state.read_text(encoding="utf-8")

    def test_the_saved_list_gives_nothing_away(self):
        text = self.saved()
        for word in ("Secret", "example.com", "alice", "Documents", str(self.tmp).replace("\\", "\\\\"), "0" * 32):
            self.assertNotIn(word, text)
        again = DownloadManager(self.settings, self.state)
        again.load()
        (t,) = again.tasks
        self.assertEqual((t.filename, t.auth_user, t.category, t.checksum_value),
                         ("Secret Plans.pdf", "alice", "Documents", "0" * 32))

    def test_names_can_be_left_readable_and_are_on_a_stick(self):
        self.assertIn("Secret Plans.pdf", self.saved(encrypt_names=False))
        with mock.patch.dict(os.environ, {"DOWNSTREAM_HOME": str(self.tmp)}):
            self.assertIn("Secret Plans.pdf", self.saved(encrypt_names=True))

    def test_another_accounts_list_is_kept(self):
        text = self.saved()
        with mock.patch("downstream.engine.task.unprotect_secret", return_value=""):
            m = DownloadManager(self.settings, self.state)
            m.load()
        self.assertEqual(m.tasks, [])
        self.assertEqual((self.tmp / "downloads.unreadable.json").read_text(encoding="utf-8"), text)

    def test_lists_from_before_are_read(self):
        self.saved(encrypt_names=False)
        self.settings.encrypt_names = True
        m = DownloadManager(self.settings, self.state)
        m.load()
        self.assertEqual(m.tasks[0].filename, "Secret Plans.pdf")
        m.save()
        self.assertNotIn("Secret", self.state.read_text(encoding="utf-8"))

    def test_saved_logins_are_encrypted_whole(self):
        self.settings.remember_login("bank.example.com", "alice", "pw")
        path = self.tmp / "s.json"
        self.settings.save(path)
        text = path.read_text(encoding="utf-8")
        self.assertNotIn("bank.example.com", text)
        self.assertNotIn("alice", text)
        self.assertEqual(Settings.load(path).login_for("https://bank.example.com/")["user"], "alice")
        raw = json.loads(text)
        raw["site_logins"] = [{"site": "old.example.com", "user": "bob", "secret": ""}]  # as before 1.25
        path.write_text(json.dumps(raw))
        self.assertEqual(Settings.load(path).login_for("https://old.example.com/")["user"], "bob")
        raw["site_logins"] = "dpapi:broken"
        path.write_text(json.dumps(raw))
        self.assertEqual(Settings.load(path).site_logins, [])

    def test_names_windows_would_act_on(self):
        for name, safe in (("desktop.ini", "_desktop.ini"), ("Desktop.INI", "_Desktop.INI"), ("setup.lnk", "setup.lnk.download"),
                           ("x.scf", "x.scf.download"), ("a.library-ms", "a.library-ms.download"),
                           ("link.URL", "link.URL.download"), ("Thumbs.db", "_Thumbs.db"),
                           ("x.{21EC2020-3AEA-1069-A2DD-08002B30309D}", "x.{21EC2020-3AEA-1069-A2DD-08002B30309D}.download"),
                           ("report.pdf", "report.pdf"), ("a.url.zip", "a.url.zip"), ("my desktop.ini.txt", "my desktop.ini.txt"),
                           ("setup.exe", "setup.exe")):
            self.assertEqual(sanitize_filename(name), safe)
        self.assertEqual(sanitize_filename("setup.lnk . "), "setup.lnk.download", "however it's dressed up")

    def test_links_in_an_archive_are_left_out(self):
        path = self.tmp / "a.tar"
        with tarfile.open(path, "w") as tf:
            def add(name, kind=tarfile.REGTYPE, target="", data=b""):
                info = tarfile.TarInfo(name)
                info.type, info.linkname, info.size = kind, target, len(data)
                tf.addfile(info, io.BytesIO(data))
            add("inside", tarfile.SYMTYPE, "sub")  # (a link to a folder inside it, which the filter would allow)
            add("inside/../x.txt", data=b"1")
            add("hard", tarfile.LNKTYPE, "b.txt")
            add("sub", tarfile.DIRTYPE)
            add("sub/b.txt", data=b"2")
            add("pipe", tarfile.FIFOTYPE)
        dest, count, skipped = extract.extract(str(path))
        self.assertEqual(count, 2)
        self.assertEqual(skipped, 3)
        found = sorted(os.path.relpath(os.path.join(d, f), dest) for d, _, files in os.walk(dest) for f in files)
        self.assertEqual(found, [os.path.join("sub", "b.txt"), "x.txt"])
        self.assertEqual(sorted(os.listdir(self.tmp)), ["a", "a.tar"])

    @unittest.skipUnless(sys.platform == "win32", "Windows")
    def test_windows_own_libraries(self):
        self.assertIsInstance(winapi.private_clipboard(), bool)
        import subprocess

        code = ("from downstream import winapi; winapi.protect_dll_loading(); import ctypes, ctypes.wintypes as w; "
                "k = ctypes.WinDLL('kernel32'); k.GetModuleHandleW.restype = w.HMODULE; "
                "k.GetModuleFileNameW.argtypes = [w.HMODULE, w.LPWSTR, w.DWORD]; b = ctypes.create_unicode_buffer(300); "
                "k.GetModuleFileNameW(k.GetModuleHandleW('version.dll'), b, 300); print(b.value); "
                "import tkinter, ssl, sqlite3; print('ok')")
        out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60,
                             cwd=Path(__file__).parents[1]).stdout.split("\n")
        self.assertTrue(out[0].lower().endswith(r"\system32\version.dll"), out)
        self.assertEqual(out[1], "ok")


class ReleaseKeyTests(unittest.TestCase):
    def test_backing_up_and_restoring(self):
        from downstream import ed25519, updates
        from tools import release

        tmp, secret = Path(tempfile.mkdtemp(prefix="ds-key-")), bytes(range(1, 33))  # a test key
        with mock.patch.object(release, "KEY_FILE", tmp / "a" / "update-signing.key"), \
                mock.patch.object(updates, "PUBLIC_KEY", ed25519.public_key(secret)), mock.patch("builtins.print"):
            release.KEY_FILE.parent.mkdir()
            release.KEY_FILE.write_text(winapi.protect_secret(secret.hex()), encoding="ascii")
            self.assertEqual(release.main(["backup", str(tmp / "key.txt")]), 0)
            self.assertNotEqual(release.main(["restore", str(tmp / "key.txt")]), 0, "there's one already")
            release.KEY_FILE.unlink()
            for bad in ("", "xyz", "00" * 32):
                (tmp / "bad.txt").write_text(bad)
                self.assertNotEqual(release.main(["restore", str(tmp / "bad.txt")]), 0, bad)
                self.assertFalse(release.KEY_FILE.exists())
            self.assertEqual(release.main(["restore", str(tmp / "key.txt")]), 0)
            self.assertEqual(release.load_key(), secret)
            if sys.platform == "win32":
                self.assertNotIn(secret.hex(), release.KEY_FILE.read_text(), "kept encrypted")


class ProxyScriptTests(_EngineTestCase):
    def test_what_windows_says(self):
        for text, first in (("proxy:3128", "proxy:3128"), ("a:80;b:81", "a:80"), ("https=c:90 http=d:91", "c:90"),
                            ("http://e:92", "e:92"), ("", "")):
            self.assertEqual(route.first_proxy(text), first)

    def test_each_address_is_asked_about(self):
        route._pac_answers.clear()
        answers = {"http://127.0.0.1:%d/" % self.server.port: ""}
        asked = []

        def ask(script, url):
            asked.append(url)
            return answers.get(url, "127.0.0.1:9")

        with mock.patch.object(route, "pac_url", return_value="http://pac/x"), \
                mock.patch.object(route, "_ask_windows", ask):
            self.settings.proxy_mode = "system"
            task = self.download("/file/5000/pac.bin")
            self.assertDownloaded(task, payload(5000))
            self.assertEqual(asked, list(answers), "once per site")
            self.assertEqual(route.pac_proxy("http://elsewhere.example/a"), "127.0.0.1:9")
            self.assertTrue(route.windows_proxy("ftp"))
        route._pac_answers.clear()

    @unittest.skipUnless(sys.platform == "win32", "Windows' proxy scripts")
    def test_a_real_script(self):
        self.server.httpd.pages["/html/proxy.pac"] = (
            'function FindProxyForURL(url, host) { return host == "direct.example" ? "DIRECT" : "PROXY 10.9.8.7:3128"; }')
        script = self.server.url("/html/proxy.pac")
        if not route._ask_windows(script, "http://other.example/"):
            self.skipTest("Windows doesn't run scripts from here")
        self.assertEqual(route.first_proxy(route._ask_windows(script, "http://other.example/")), "10.9.8.7:3128")
        self.assertEqual(route._ask_windows(script, "http://direct.example/"), "")
        self.assertEqual(route._ask_windows(self.server.url("/status/404"), "http://x.example/"), "")


del _EngineTestCase

if __name__ == "__main__":
    unittest.main()
