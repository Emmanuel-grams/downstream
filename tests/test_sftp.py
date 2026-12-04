"""SFTP downloads: the protocol, the server's identity, signing in, and what goes wrong. ssh.exe is played by fake_ssh.py
(and, where Git has one, a real SFTP server speaks the protocol)."""

import json
import os
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

from downstream import __main__ as entry
from downstream import install
from downstream.config import is_encrypted
from downstream.engine import Status, http, route, sftp
from downstream.engine.errors import DownloadError, FatalDownloadError
from downstream.ui import dialogs, widgets
from tests.fake_server import payload
from tests.test_engine import EngineTestCase as _EngineTestCase
from tests.test_looks import WindowTests as _WindowTests

KEY = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIGvVRN5cD1qXz8zD7sG0W4vA9kq8r2rWlq0cW4i2H1xQ"
OTHER = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIHvVRN5cD1qXz8zD7sG0W4vA9kq8r2rWlq0cW4i2H1xQ"
REAL = r"C:\Program Files\Git\usr\lib\ssh\sftp-server.exe"


@unittest.skipUnless(sys.platform == "win32", "Windows' OpenSSH")
class SftpCase(_EngineTestCase):
    def setUp(self):
        super().setUp()
        base = Path(self.tmp)
        self.files = base / "server files"
        self.files.mkdir()
        self.log = base / "ssh.log"
        fake = base / "fake ssh.cmd"
        fake.write_text(f'@"{sys.executable}" "{Path(__file__).parent / "fake_ssh.py"}" %*\n')
        hosts = base / "a home" / "known_hosts"
        self.conf = {"root": str(self.files), "key": KEY, "log": str(self.log)}
        for patch in (mock.patch.object(sftp, "ssh_program", return_value=str(fake)),
                      mock.patch.object(sftp, "known_hosts", return_value=hosts),
                      mock.patch.dict(os.environ)):
            patch.start()
            self.addCleanup(patch.stop)
        sftp._shown.clear()
        hosts.parent.mkdir()
        self.hosts = hosts
        hosts.write_text(f"host.test {KEY}\n")
        self.set()

    def set(self, **changes):
        self.conf.update(changes)
        os.environ["FAKE_SSH"] = json.dumps(self.conf)

    def file(self, name, size, seed=1):
        data = payload(size, seed)
        (self.files / name).write_bytes(data)
        return data

    def started(self):
        return [json.loads(x) for x in self.log.read_text(encoding="utf-8").splitlines()] if self.log.exists() else []

    def get(self, path, user="me", timeout=40, host="host.test", **kw):
        task = self.mgr.create_task(f"sftp://{user + '@' if user else ''}{host}/{path}", **kw)
        self.mgr.add(task)
        self.wait(task, timeout)
        return task


class SftpTests(SftpCase):
    def test_a_download_with_several_connections(self):
        data = self.file("big file.bin", 3_000_000, 51)
        self.set(rate=2_000_000)
        task = self.get("big%20file.bin", connections=4)
        self.assertDownloaded(task, data)
        self.assertTrue(task.resumable)
        self.assertGreaterEqual(len([s for s in self.started() if "args" in s]), 3)
        self.assertEqual(task.filename, "big file.bin")
        self.assertEqual(int(os.path.getmtime(task.path)), 1_445_412_480, "the date it has on the server")
        self.assertTrue(task.encrypted and is_encrypted(task.url))

    def test_servers_that_give_less_and_in_any_order(self):
        data = self.file("odd.bin", 700_001, 52)
        self.set(short=9_000, shuffle=True)
        self.assertDownloaded(self.get("odd.bin", connections=2), data)
        self.file("empty.txt", 0)
        self.set(short=0, shuffle=False)
        self.assertDownloaded(self.get("empty.txt"), b"")

    def test_pausing_and_hanging_up(self):
        data = self.file("pause.bin", 2_500_000, 53)
        self.set(rate=600_000)
        task = self.mgr.create_task("sftp://me@host.test/pause.bin", connections=2)
        self.mgr.add(task)
        end = time.monotonic() + 15
        while task.downloaded < 300_000 and time.monotonic() < end:
            time.sleep(0.02)
        start = time.monotonic()
        self.mgr.pause(task)
        self.wait(task)
        self.assertLess(time.monotonic() - start, 3.0)
        kept = task.downloaded
        self.assertGreater(kept, 0)
        self.set(rate=0, cut=900_000)  # and now each connection breaks off
        self.mgr.resume(task)
        self.wait(task, 60)
        self.assertDownloaded(task, data)

    @unittest.skipUnless(os.path.exists(REAL), "Git's SFTP server")
    def test_with_a_real_server(self):
        data = self.file("real one.bin", 1_500_000, 54)
        path = "/" + str(self.files / "real one.bin").replace("\\", "/").replace(":", "", 1).replace(" ", "%20")
        path = path[0] + path[1].lower() + path[2:]
        self.set(server=REAL)
        self.assertDownloaded(self.get(path.lstrip("/"), connections=3), data)
        self.assertIn("no such file", self.get("c/definitely/not/there.bin").error.lower())
        folder = path.rsplit("/", 1)[0].lstrip("/")
        self.assertIn("folder", self.get(folder).error)

    def test_what_the_server_will_not_give(self):
        self.file("secret.bin", 10)
        (self.files / "folder").mkdir()
        for name, words, problem in (("none.bin", "no such file", ""), ("secret.bin", "doesn't let this user", "denied"),
                                     ("folder", "That's a folder", "")):
            task = self.get(name)
            self.assertEqual(task.status, Status.FAILED)
            self.assertIn(words, task.error)
            self.assertEqual(task.problem, problem)

    def test_no_user_name_is_made_up(self):
        self.file("a.bin", 10)
        task = self.get("a.bin", user="")
        self.assertIn("needs a user name", task.error)
        self.assertEqual(self.started(), [], "nothing was sent")
        task = self.get("a.bin", user="", auth_user="me")
        self.assertEqual(task.status, Status.COMPLETED)

    def test_how_ssh_is_started(self):
        self.file("a.bin", 10)
        (self.files.parent / "id key").write_text("key")
        task = self.mgr.create_task("sftp://host.test:2222/a.bin", auth_user="me")
        task.auth_key = str(self.files.parent / "id key")
        self.hosts.write_text(f"[host.test]:2222 {KEY}\n")
        self.mgr.add(task)
        self.wait(task)
        args = self.started()[0]["args"]
        self.assertEqual(args[args.index("-F") + 1], "none", "the user's own ssh settings aren't read")
        self.assertEqual((args[args.index("-p") + 1], args[args.index("-l") + 1], args[-2:]), ("2222", "me", ["host.test", "sftp"]))
        text = " ".join(args)
        for option in ("StrictHostKeyChecking=yes", "ClearAllForwardings=yes", "IdentitiesOnly=yes", "BatchMode=yes",
                       "PermitLocalCommand=no", "GlobalKnownHostsFile=none"):
            self.assertIn(option, text)
        self.assertIn("id key", text)
        os.remove(task.auth_key)
        task = self.mgr.create_task("sftp://host.test:2222/a.bin", auth_user="me")
        task.auth_key = str(self.files.parent / "id key")
        self.mgr.add(task)
        self.wait(task)
        self.assertIn("key file isn't there", task.error)


class IdentityTests(SftpCase):
    def test_a_server_not_met_before(self):
        self.file("a.bin", 5000)
        self.hosts.write_text("")
        self.set(password="s3cret")
        task = self.get("a.bin", user="me:s3cret")
        self.assertEqual((task.status, task.problem), (Status.FAILED, "hostkey"))
        self.assertIn("isn't known yet", task.error)
        self.assertFalse(any("offered" in x for x in self.started()), "no password was sent")
        ((kind, print_),) = sftp.shown_key("host.test")
        self.assertEqual(kind, "ssh-ed25519")
        self.assertRegex(print_, r"^SHA256:[A-Za-z0-9+/]{43}$")
        self.assertEqual(sftp.known_key("host.test"), [])
        sftp.trust("host.test")
        self.assertEqual(sftp.known_key("host.test"), [(kind, print_)])
        self.mgr.resume(task)
        self.wait(task)
        self.assertEqual(task.status, Status.COMPLETED, task.error)

    def test_a_server_that_changed(self):
        self.file("a.bin", 5000)
        self.hosts.write_text(f"other.test {OTHER}\nhost.test {OTHER}\n")
        task = self.get("a.bin")
        self.assertIn("has changed", task.error)
        self.assertEqual(task.problem, "hostkey")
        self.assertNotEqual(sftp.shown_key("host.test"), sftp.known_key("host.test"))
        sftp.trust("host.test")
        self.assertEqual(self.hosts.read_text(), f"other.test {OTHER}\nhost.test {KEY}\n", "only that one's")
        self.assertEqual(self.get("a.bin").status, Status.COMPLETED)
        sftp.trust("host.test")  # (nothing more was shown)
        self.assertIn(f"host.test {KEY}", self.hosts.read_text())

    def test_fingerprints(self):
        # (as `ssh-keygen -l` gives them)
        key = "AAAAC3NzaC1lZDI1NTE5AAAAIOMqqnkVzrm0SdG6UOoqKLsabgH5C9okWi0dh2l9GKJl"
        self.assertEqual(sftp.fingerprint(key), "SHA256:+DiY3wvvV6TuJJhbpZisF/zLDA0zPMSvHdkr4UvCOqU")
        self.assertEqual(sftp.fingerprint("!!"), "")


class SignInTests(SftpCase):
    def test_a_password_goes_the_safe_way(self):
        data = self.file("a.bin", 4000)
        odd = "p&ss %PATH% wörd \"^ 1"
        self.set(password=odd)
        task = self.get("a.bin", user="", auth_user="me", auth_password=odd)
        self.assertDownloaded(task, data)
        log = self.started()
        offered = [x for x in log if "offered" in x]
        self.assertTrue(offered and all(x["offered"] for x in offered))
        self.assertEqual({x["nosy"] for x in offered}, {""}, "only a password's question is answered")
        self.assertNotIn("wörd", self.log.read_text(encoding="utf-8"), "not on a command line")

    def test_refused(self):
        self.file("a.bin", 4000)
        self.set(password="right")
        task = self.get("a.bin", user="me:wrong")
        self.assertEqual((task.error, task.problem), ("The server refused the sign-in", "denied"))
        task = self.get("a.bin")
        self.assertIn("refused the sign-in", task.error)

    def test_the_helper_gives_the_password_once_and_to_nobody_else(self):
        import socket

        asked = sftp._Asked("hunter2")
        port, token = asked.address.split(" ")
        with socket.create_connection(("127.0.0.1", int(port)), 5) as s:
            s.sendall(b"0" * len(token) + b"\n")
            self.assertEqual(s.recv(100), b"")
        with socket.create_connection(("127.0.0.1", int(port)), 5) as s:
            s.sendall(token.encode() + b"\n")
            self.assertEqual(s.recv(100), b"hunter2")
        time.sleep(0.2)
        with self.assertRaises(OSError):
            socket.create_connection(("127.0.0.1", int(port)), 1).close()

    def test_the_helper_is_downstream_itself(self):
        with mock.patch.dict(os.environ, {sftp.ASK_ENV: "1 x"}), mock.patch.object(sftp, "answer", return_value=7) as answer:
            self.assertEqual(entry.main(["me@host's password: "]), 7)
        answer.assert_called_once_with(["me@host's password: "])
        with mock.patch.dict(os.environ, {sftp.PIPE_ENV: "[]"}), mock.patch.object(sftp, "pipe", return_value=8) as pipe:
            self.assertEqual(entry.main(["--pipe", "host.test", "22"]), 8)
        pipe.assert_called_once_with("host.test", "22")

    def test_saved_logins_with_a_key(self):
        self.settings.site_logins = [{"site": "host.test", "user": "amy", "secret": "", "plain": False, "key": "C:\\k"}]
        task = self.mgr.create_task("sftp://host.test/a.bin")
        self.assertEqual((task.auth_user, task.auth_key, task.login_saved), ("amy", "C:\\k", True))
        self.assertEqual(task.credentials().key_file, "C:\\k")
        self.settings.private_requests = True
        self.assertEqual(task.credentials().key_file, "", "private requests keep saved logins back")
        again = type(task).from_dict(task.to_dict())
        self.assertEqual(again.auth_key, "C:\\k")


class TroubleTests(SftpCase):
    def test_what_ssh_says(self):
        self.settings.max_retries = 0
        for says, words, problem in (
            ("ssh: Could not resolve hostname host.test: No such host is known.", "resolve", "network"),
            ("ssh: connect to host host.test port 22: Connection refused", "refused by the server", "reset"),
            ("ssh: connect to host host.test port 22: Connection timed out", "timed out", "network"),
            ("kex_exchange_identification: Connection closed by remote host", "hung up", "reset"),
            ("subsystem request failed on channel 0", "doesn't offer SFTP", ""),
            ("Unable to negotiate with 1.2.3.4: no matching host key type found. Their offer: ssh-rsa", "in common", ""),
            ("Load key \"x\": invalid format\r\nme@host: Permission denied (publickey).", "refused the sign-in", "denied"),
            ("Load key \"x\": error in libcrypto", "can't be read as an SSH key", "denied"),
            ("Bad permissions. Try removing permissions for user: X\r\n", "other accounts can read it", "denied"),
            ("something nobody expected", "something nobody expected", "network"),
        ):
            self.set(says=says)
            task = self.get("a.bin")
            self.assertEqual(task.status, Status.FAILED, says)
            self.assertIn(words, task.error, says)
            self.assertEqual(task.problem, problem, says)

    def test_without_openssh(self):
        with mock.patch.object(sftp, "ssh_program", return_value=""):
            self.assertIn("OpenSSH Client", self.get("a.bin").error)

    def test_addresses(self):
        for url in ("sftp://me@-oProxyCommand=calc/x", "sftp://me@host name/x", "sftp://me@/x", "sftp://me@h:99999/x",
                    "sftp://-l@host/x", "sftp://a%20b@host/x"):
            with self.assertRaises(FatalDownloadError):
                sftp.Place(url)
        p = sftp.Place("sftp://me%40home:p%3Aw@files.example.com:2222/a%20b/%C3%BC.bin")
        self.assertEqual((p.host, p.port, p.user, p.password, p.path, p.site),
                         ("files.example.com", 2222, "me@home", "p:w", "/a b/ü.bin", "[files.example.com]:2222"))
        self.assertEqual(sftp.Place("sftp://me@h/~/notes.txt").path, "notes.txt", "in the user's own folder")
        self.assertEqual(sftp.Place("sftp://me@[2001:db8::1]/x").host, "2001:db8::1")

    def test_hiding_the_address(self):
        opts = self.mgr.transport_options()
        env, extra = sftp._way(opts)
        self.assertEqual(extra, [])
        self.assertFalse(any(k.startswith("SSH_") for k in env), "the user's own agent settings aside")
        opts.hide = "tor"
        with mock.patch.object(route, "TOR_PORTS", ()), self.assertRaises(DownloadError) as caught:
            route._tor_found = (0.0, 0)
            sftp._way(opts)
        self.assertEqual(caught.exception.problem, "route")
        with mock.patch.object(route, "tor", return_value=route.SocksProxy("127.0.0.1", 9050)):
            env, (proxy,) = sftp._way(opts)
        self.assertIn("--pipe %h %p", proxy)
        self.assertEqual(json.loads(env[sftp.PIPE_ENV]), ["127.0.0.1", 9050, "", ""])
        opts.hide, opts.adapter = "vpn", "Work VPN"
        with mock.patch.object(route, "adapters", lambda: [route.Adapter("Work VPN", addresses=("10.2.0.2",), up=True)]):
            self.assertEqual(sftp._way(opts)[1], ["-4", "-b", "10.2.0.2"])
        opts.hide, opts.proxy_mode, opts.proxy = "none", "custom", "http://proxy:3128"
        with self.assertRaises(FatalDownloadError):
            sftp._way(opts)

    def test_links(self):
        self.assertEqual(install.parse_link("sftp://me@host.test/a.bin"), "sftp://me@host.test/a.bin")
        self.assertEqual(install.parse_link("downstream://add?url=sftp%3A%2F%2Fhost%2Fa"), "sftp://host/a")
        for bad in ("sftp://host.test", "sftp:///a", "sftp://host/a b", "sftp://host/\r\n"):
            self.assertEqual(install.parse_link(bad), "")
        self.assertTrue(dialogs.downloadable("sftp://me@host.test/a.bin"))

    def test_how_many_connections(self):
        task = self.mgr.create_task("sftp://me@host.test/a.bin", connections=32)
        self.assertEqual(task.connection_limit(), sftp.MOST)


class WindowTests(_WindowTests):
    """(With WindowTests' ways of opening a window; its own tests aren't run again here.)"""

    def test_agreeing_to_a_server(self):
        for look in ("modernized", "legacy"):
            for known in ([], [("ssh-ed25519", "SHA256:" + "o" * 43)]):
                with self.subTest(look=look, known=bool(known)):
                    app = self.make(look=look)
                    task = self.add_tasks(1)[0]
                    task.url, task.status, task.problem = "sftp://me@host.test/a.bin", Status.FAILED, "hostkey"
                    app.tree.selection_set(task.id)
                    app.refresh()
                    app.update_details(force=True)
                    self.assertEqual(str(app.d_open.cget("text")), "Check identity…")
                    self.assertIn("right server", app.advice(task))
                    real_show = widgets.Dialog.show
                    with mock.patch.object(widgets.Dialog, "show", lambda d, focus=None, wait=None: (real_show(d, focus, False), setattr(d, "first", focus))), \
                            mock.patch.object(sftp, "shown_key", return_value=[("ssh-ed25519", "SHA256:" + "n" * 43)]), \
                            mock.patch.object(sftp, "known_key", return_value=known), mock.patch.object(app, "bring_to_front"), \
                            mock.patch.object(dialogs.Dialog, "show", lambda d, focus=None, wait=None: (real_show(d, focus, False), setattr(d, "first", focus))):
                        opened = []
                        with mock.patch("downstream.ui.main_window.HostKeyDialog", lambda a, t: opened.append(dialogs.HostKeyDialog(a, t))):
                            app._details_open()
                    d = opened[0]
                    self.pump(0.1)
                    self.assertEqual(d.changed, bool(known))
                    self.assertEqual(str(d.first.cget("text")), "Don't connect", "Enter agrees to nothing")
                    texts = [w.get() for w in self.all_widgets(d) if w.winfo_class() == "Entry"]
                    self.assertIn("SHA256:" + "n" * 43, texts)
                    self.assertEqual(len(texts), 1 + len(known))
                    with mock.patch.object(sftp, "trust") as trust, mock.patch.object(app.manager, "resume") as resume:
                        d.agree.invoke()
                        self.pump(0.2)
                    trust.assert_called_once_with("host.test")
                    resume.assert_called_once_with(task)
                    app.quit()
                    self.app = None


for _name in [n for n in dir(_WindowTests) if n.startswith("test_")]:
    if _name not in WindowTests.__dict__:
        setattr(WindowTests, _name, None)
del _WindowTests, _EngineTestCase, SftpCase

if __name__ == "__main__":
    unittest.main()
