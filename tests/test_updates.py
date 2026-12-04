"""Updates: the signature check, reading GitHub's answer, downloading and checking the exe, and putting it in place."""

import hashlib
import json
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from downstream import VERSION, ed25519, updates
from downstream.config import Settings
from downstream.engine.http import TransportOptions

from .fake_server import FakeServer

SECRET = bytes(range(32))  # a test key, not the release key
PUBLIC = ed25519.public_key(SECRET)
OPTS = TransportOptions(timeout=10, proxy_mode="none")


class SignatureTests(unittest.TestCase):
    def test_rfc_8032_examples(self):
        for secret, public, message, signature in (
            ("9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60",
             "d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a", "",
             "e5564300c360ac729086e2cc806e828a84877f1eb8e5d974d873e065224901555fb8821590a33bacc61e39701cf9b46bd25bf5"
             "f0595bbe24655141438e7a100b"),
            ("4ccd089b28ff96da9db6c346ec114e0f5b8a319f35aba624da8cf6ed4fb8a6fb",
             "3d4017c3e843895a92b70aa74d1b7ebc9c982ccf2ec4968cc0cd55f12af4660c", "72",
             "92a009a9f0d4cab8720e820b5f642540a2b27b5416503f8fb3762223ebdb69da085ac1e43e15996e458f3613d0f11d8c387b2e"
             "aeb4302aeeb00d291612bb0c00"),
        ):
            secret, public, message, signature = map(bytes.fromhex, (secret, public, message, signature))
            self.assertEqual(ed25519.public_key(secret), public)
            self.assertEqual(ed25519.sign(secret, message), signature)
            self.assertTrue(ed25519.verify(public, message, signature))
            self.assertFalse(ed25519.verify(public, message + b"!", signature))
            self.assertFalse(ed25519.verify(public, message, signature[:-1] + bytes([signature[-1] ^ 1])))
            self.assertFalse(ed25519.verify(public, message, signature[:63]))
            self.assertFalse(ed25519.verify(b"\xff" * 32, message, signature))

    def test_the_apps_key_is_a_real_key(self):
        self.assertEqual(len(updates.PUBLIC_KEY), 32)
        self.assertIsNotNone(ed25519._decompress(updates.PUBLIC_KEY))
        self.assertNotEqual(updates.PUBLIC_KEY, PUBLIC)


class VersionTests(unittest.TestCase):
    def test_versions(self):
        self.assertEqual(updates.parse_version("v1.20.0"), (1, 20, 0, 0))
        self.assertEqual(updates.parse_version("2"), (2, 0, 0, 0))
        for bad in ("", "latest", "v1.2.3-beta", "1..2", "1.2.3.4.5"):
            self.assertIsNone(updates.parse_version(bad), bad)
        self.assertTrue(updates.is_newer("1.10.0", "1.9.9"), "by number, not by letter")
        self.assertTrue(updates.is_newer("v1.20.1", "1.20"))
        self.assertFalse(updates.is_newer("1.20.0", "1.20.0"))
        self.assertFalse(updates.is_newer("1.19.0", "1.20.0"))
        self.assertFalse(updates.is_newer("nonsense", "1.0"))


class ManifestTests(unittest.TestCase):
    def test_a_signed_description(self):
        manifest = updates.make_manifest(SECRET, "9.0.0", 1234, "AB" * 32)
        self.assertEqual(updates.check_manifest(manifest, "v9.0.0", PUBLIC), (1234, "ab" * 32))

    def test_anything_changed_is_refused(self):
        good = updates.make_manifest(SECRET, "9.0.0", 1234, "ab" * 32)
        for change, why in (({"size": 1235}, "isn't signed"), ({"sha256": "cd" * 32}, "isn't signed"),
                            ({"version": "9.0.1"}, "isn't signed"), ({"signature": "AAAA"}, "isn't signed"),
                            ({"signature": "not base64!"}, "isn't signed"), ({"file": "other.exe"}, "can't be read"),
                            ({"size": "1234"}, "can't be read"), ({"size": True}, "can't be read"),
                            ({"sha256": "xyz"}, "can't be read")):
            with self.subTest(change):
                with self.assertRaisesRegex(updates.UpdateError, why):
                    updates.check_manifest({**good, **change}, "9.0.0", PUBLIC)
        with self.assertRaisesRegex(updates.UpdateError, "isn't signed"):
            updates.check_manifest(good, "9.0.0")  # signed with another key than the app's
        with self.assertRaisesRegex(updates.UpdateError, "signed as version 9.0.0"):
            updates.check_manifest(good, "9.1.0", PUBLIC)  # an older signed exe passed off as a newer release
        with self.assertRaisesRegex(updates.UpdateError, "can't be read"):
            updates.check_manifest(["a list"], "9.0.0", PUBLIC)

    def test_notes_preview(self):
        notes = "## What's new\r\n\r\n- **Mirrors**: [more](https://x)\n* `Ctrl+G` grabs links\n\n\n\nEnd"
        self.assertEqual(updates.notes_preview(notes), "What's new\n\n• Mirrors: more\n• Ctrl+G grabs links\n\nEnd")
        self.assertTrue(updates.notes_preview("word " * 500).endswith("…"))


class GitHubTests(unittest.TestCase):
    """GitHub played by a local server: its release answer, and the release's files."""

    @classmethod
    def setUpClass(cls):
        cls.server = FakeServer()
        cls.server.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.stop()

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.folder = Path(self.dir.name)
        self.exe = b"MZ" + bytes(range(256)) * 400  # (a fake program: not a real one, so it has no version)
        self.publish("9.0.0", self.exe)
        portable = mock.patch.object(updates, "wanted_file", return_value=updates.EXE)  # (as the portable copy)
        portable.start()
        self.addCleanup(portable.stop)

    def publish(self, version, exe, manifest=None, tag=None):
        blobs = self.server.httpd.blobs
        blobs["/blob/Downstream.exe"] = exe
        if manifest is None:
            manifest = updates.make_manifest(SECRET, version, len(exe), hashlib.sha256(exe).hexdigest())
        blobs["/blob/Downstream-update.json"] = json.dumps(manifest).encode()
        blobs["/blob/latest.json"] = json.dumps({
            "tag_name": tag or f"v{version}", "html_url": "https://github.com/someone/downstream/releases/tag/v9",
            "body": "- New things", "published_at": "2026-11-26T12:00:00Z",
            "assets": [{"name": "Downstream.exe", "size": len(exe),
                        "browser_download_url": self.server.url("/blob/Downstream.exe")},
                       {"name": "Downstream-update.json", "size": 300,
                        "browser_download_url": self.server.url("/blob/Downstream-update.json")},
                       {"name": "notes.txt"}]}).encode()

    def latest(self):
        return updates.latest(OPTS, api=self.server.url("/blob/latest.json"))

    def test_reading_the_latest_release(self):
        release = self.latest()
        self.assertEqual((release.version, release.exe_size, release.notes), ("9.0.0", len(self.exe), "- New things"))
        self.assertTrue(release.is_newer)
        self.assertTrue(release.exe_url.endswith("/blob/Downstream.exe"))
        sent = [h for p, h in self.server.seen if p == "/blob/latest.json"][-1]
        self.assertEqual(sent["user-agent"], f"Downstream/{VERSION}", "nothing about the PC or the person")
        self.assertNotIn("cookie", sent)

    def test_what_github_can_say(self):
        with self.assertRaisesRegex(updates.UpdateError, "No release has been published"):
            updates.latest(OPTS, api=self.server.url("/status/404"))
        with self.assertRaisesRegex(updates.UpdateError, "limiting checks"):
            updates.latest(OPTS, api=self.server.url("/status/403"))
        self.server.httpd.blobs["/blob/odd.json"] = b"<html>not json"
        with self.assertRaisesRegex(updates.UpdateError, "can't be read"):
            updates.latest(OPTS, api=self.server.url("/blob/odd.json"))
        self.publish("9.0.0", self.exe, tag="nightly")
        with self.assertRaisesRegex(updates.UpdateError, "isn't a version number"):
            self.latest()

    def test_downloading_an_update(self):
        seen = []
        new = updates.download(self.latest(), self.folder, OPTS, progress=lambda got, size: seen.append((got, size)),
                               public=PUBLIC)
        self.assertEqual(new, self.folder / "Downstream.exe.new")
        self.assertEqual(new.read_bytes(), self.exe)
        self.assertEqual(seen[-1], (len(self.exe), len(self.exe)))
        self.assertEqual(sorted(p.name for p in self.folder.iterdir()), ["Downstream.exe.new"])

    def test_an_update_that_isnt_what_was_signed(self):
        signed = updates.make_manifest(SECRET, "9.0.0", len(self.exe), hashlib.sha256(self.exe).hexdigest())
        swapped = self.exe[:-1] + b"!"  # same size, other bytes
        for exe, manifest, why in (
            (swapped, signed, "doesn't match its signature"),
            (self.exe + b"more", signed, "isn't the size"),
            (self.exe, updates.make_manifest(bytes(32), "9.0.0", len(self.exe), hashlib.sha256(self.exe).hexdigest()),
             "isn't signed"),
        ):
            with self.subTest(why):
                self.publish("9.0.0", exe, manifest)
                with self.assertRaisesRegex(updates.UpdateError, why):
                    updates.download(self.latest(), self.folder, OPTS, public=PUBLIC)
                self.assertEqual(list(self.folder.iterdir()), [], "nothing is left behind")

    def test_bigger_than_signed_while_downloading(self):
        signed = updates.make_manifest(SECRET, "9.0.0", 100, hashlib.sha256(self.exe[:100]).hexdigest())
        self.publish("9.0.0", self.exe, signed)
        release = self.latest()
        release.exe_size = 0  # (GitHub's listing says nothing): the download itself shows it
        with self.assertRaisesRegex(updates.UpdateError, "bigger than its signature"):
            updates.download(release, self.folder, OPTS, public=PUBLIC)
        self.assertEqual(list(self.folder.iterdir()), [])

    def test_stopping_a_download(self):
        stop = threading.Event()
        stop.set()
        with self.assertRaisesRegex(updates.UpdateError, "Stopped"):
            updates.download(self.latest(), self.folder, OPTS, stop=stop, public=PUBLIC)
        self.assertEqual(list(self.folder.iterdir()), [])

    def test_a_release_without_a_signed_exe(self):
        release = self.latest()
        release.manifest_url = ""
        with self.assertRaisesRegex(updates.UpdateError, "no signed Downstream.exe"):
            updates.download(release, self.folder, OPTS, public=PUBLIC)


class InstallTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.folder = Path(self.dir.name)
        self.exe = self.folder / "Downstream.exe"
        self.exe.write_bytes(b"old version")
        self.new = self.folder / "Downstream.exe.new"
        self.new.write_bytes(b"new version")

    def test_putting_the_update_in_place(self):
        updates.install(self.new, self.exe, launch=False)
        self.assertEqual(self.exe.read_bytes(), b"new version")
        self.assertEqual((self.folder / "Downstream.exe.old").read_bytes(), b"old version")
        self.assertFalse(self.new.exists())
        (self.folder / "Downstream.exe.download").write_bytes(b"half")
        updates.tidy(self.exe, tries=1).join(5)
        self.assertEqual([p.name for p in self.folder.iterdir()], ["Downstream.exe"])

    def test_starting_the_new_version(self):
        with mock.patch.object(updates.subprocess, "Popen") as popen:
            updates.install(self.new, self.exe)
        args, kwargs = popen.call_args
        self.assertEqual(args[0][:2], [str(self.exe), "--after-update"])
        self.assertEqual(args[0][3:], ["--updated-from", VERSION])
        self.assertEqual(kwargs["env"]["PYINSTALLER_RESET_ENVIRONMENT"], "1", "its own copy, not this one's child")

    def test_if_it_cant_start_this_version_comes_back(self):
        with mock.patch.object(updates.subprocess, "Popen", side_effect=OSError("blocked")):
            with self.assertRaisesRegex(updates.UpdateError, "Couldn't start the new version"):
                updates.install(self.new, self.exe)
        self.assertEqual(self.exe.read_bytes(), b"old version")
        self.assertEqual(self.new.read_bytes(), b"new version")

    def test_an_old_copy_that_wont_quit_is_ended(self):
        exe = self.exe
        for path, ours in ((exe, True), (str(exe) + ".old", True), (str(exe).upper(), True),
                           (r"C:\Windows\notepad.exe", False), ("", False)):
            self.assertEqual(updates.is_old_copy(str(path), exe), ours, path)
        self.assertFalse(updates.is_old_copy(str(exe), None))
        for path, ended in ((str(exe) + ".old", [4321]), (r"C:\Windows\notepad.exe", [])):
            killed = []
            with mock.patch.object(updates.winapi, "wait_for_process", return_value=False), \
                    mock.patch.object(updates.winapi, "process_path", return_value=path), \
                    mock.patch.object(updates.winapi, "end_process", killed.append), \
                    mock.patch.object(updates, "running_exe", return_value=exe), \
                    self.assertLogs("downstream.updates", "WARNING"):
                updates.after_update(4321, patience=0)
            self.assertEqual(killed, ended, "only a copy of Downstream, never another program")
        with mock.patch.object(updates.winapi, "wait_for_process", return_value=True), \
                mock.patch.object(updates.winapi, "end_process") as end:
            updates.after_update(4321)
        end.assert_not_called()

    def test_waiting_for_and_ending_a_program(self):
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        try:
            self.assertFalse(updates.winapi.wait_for_process(child.pid, 0.2), "still running")
            self.assertTrue(updates.winapi.end_process(child.pid))
            self.assertTrue(updates.winapi.wait_for_process(child.pid, 5))
        finally:
            child.kill()
            child.wait()

    def test_from_the_source_code(self):
        """(On Windows it updates through Setup: see test_install.)"""
        self.assertIsNone(updates.running_exe())
        self.assertFalse(updates.replaces_itself())
        self.assertEqual(updates.wanted_file(), updates.SETUP)
        with mock.patch.object(updates.winapi, "IS_WINDOWS", False):
            self.assertFalse(updates.can_install())
            with self.assertRaisesRegex(updates.UpdateError, "git pull"):
                updates.install(self.new)

    def test_the_daily_check(self):
        s = Settings()
        self.assertTrue(s.check_updates)
        self.assertFalse(updates.check_due(s), "not from the source code")
        with mock.patch.object(updates.sys, "frozen", True, create=True):
            now = time.time()
            self.assertTrue(updates.check_due(s, now))
            s.update_checked = now - 3600
            self.assertFalse(updates.check_due(s, now), "once a day")
            s.update_checked = now - 25 * 3600
            self.assertTrue(updates.check_due(s, now))
            s.update_checked = now + 3600
            self.assertTrue(updates.check_due(s, now), "the clock was put back")
            s.check_updates = False
            self.assertFalse(updates.check_due(s, now))


if __name__ == "__main__":
    unittest.main()
