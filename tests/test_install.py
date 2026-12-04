"""Installing for this Windows account, updating that and uninstalling, all in throwaway folders and a throwaway part of
the registry."""

import ctypes
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from downstream import __main__ as entry
from downstream import install, jumplist, updates
from downstream.integration import server as server_module
from downstream.config import Settings
from downstream.ui import alone, dialogs, installer, main_window, uninstaller, widgets

from .test_looks import WindowTests as _WindowTests

TEST_KEY = r"Software\Downstream tests"
WINDOWS = sys.platform == "win32"


class Trial(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="ds-install-"))
        self.root = self.tmp / "Programs (x)" / "Downstream"
        env = mock.patch.dict(os.environ, {"DOWNSTREAM_INSTALL_DIR": str(self.root), "DOWNSTREAM_TEST_REGISTRY": TEST_KEY})
        env.start()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.addCleanup(env.stop)
        install.use(None)
        self.addCleanup(install.use, None)
        if WINDOWS:
            self.addCleanup(install._delete, "Classes")
            self.addCleanup(install._delete, "Microsoft")

    def carried(self, version: str) -> Path:
        """What a Downstream.exe of that version unpacks."""
        source = self.tmp / f"unpacked-{version}"
        (source / "app").mkdir(parents=True)
        (source / "downstream" / "locales").mkdir(parents=True)
        (source / "app" / install.EXE).write_text(f"program {version}")
        (source / "python313.dll").write_text(f"python {version}")
        (source / "downstream" / "locales" / "de.json").write_text(version)
        (source / f"only-{version}.dll").write_text("x")
        return source

    def there(self) -> dict[str, str]:
        return {str(f.relative_to(self.root)).replace("\\", "/"): f.read_text() for f in self.root.rglob("*") if f.is_file()}


class PlacingTests(Trial):
    def test_a_first_install_and_an_update(self):
        install.place(self.carried("1"), self.root, check=False)
        self.assertEqual(self.there(), {"Downstream.exe": "program 1", "_internal/python313.dll": "python 1",
                                        "_internal/downstream/locales/de.json": "1", "_internal/only-1.dll": "x"})
        (self.root / "my notes.txt").write_text("mine")
        install.place(self.carried("2"), self.root, check=False)
        there = self.there()
        self.assertEqual(there["Downstream.exe"], "program 2")
        self.assertNotIn("_internal/only-1.dll", there, "nothing of the old one is left")
        self.assertEqual(there["my notes.txt"], "mine", "other files aren't touched")
        self.assertFalse((self.root / install.NEW).exists() or (self.root / install.OLD).exists())

    def test_one_that_does_not_start_changes_nothing(self):
        install.place(self.carried("1"), self.root, check=False)
        before = self.there()
        with self.assertRaises(install.InstallError) as caught:
            install.place(self.carried("2"), self.root)  # (it isn't really a program)
        self.assertIn("nothing was changed", str(caught.exception))
        self.assertEqual(self.there(), before)

    def test_a_copy_still_in_use_is_kept(self):
        install.place(self.carried("1"), self.root, check=False)
        before = self.there()
        real = os.replace

        def replace(a, b):
            if str(a).endswith("_internal") and install.NEW in str(a):
                raise PermissionError(13, "in use")
            real(a, b)

        with mock.patch.object(install.os, "replace", replace), mock.patch.object(install, "_move", wraps=lambda a, b: replace(a, b)):
            with self.assertRaises(install.InstallError) as caught:
                install.place(self.carried("2"), self.root, check=False)
        self.assertIn("the old one was kept", str(caught.exception))
        self.assertEqual(self.there(), before)

    def test_an_interrupted_one_before_is_cleared(self):
        for name in (install.NEW, install.OLD):
            (self.root / name).mkdir(parents=True)
            (self.root / name / "half").write_text("x")
        install.place(self.carried("1"), self.root, check=False)
        self.assertEqual(self.there()["Downstream.exe"], "program 1")
        self.assertFalse((self.root / install.NEW).exists())
        (self.root / install.UPDATE).mkdir()
        install.tidy(1)
        self.assertFalse((self.root / install.UPDATE).exists())

    def test_where_it_goes(self):
        with mock.patch.dict(os.environ, {"LOCALAPPDATA": r"C:\Users\x\AppData\Local"}):
            os.environ.pop("DOWNSTREAM_INSTALL_DIR")
            self.assertEqual(install.root(), Path(r"C:\Users\x\AppData\Local") / "Programs" / "Downstream")
        self.assertIsNone(install.carried(), "the source code carries nothing")
        self.assertFalse(install.is_installed_copy())
        self.assertIsNone(install.installed_version())
        self.assertEqual(install.version_text((1, 26, 0, 0)), "1.26.0")
        self.assertEqual(install.version_text((1, 26, 0, 3)), "1.26.0.3")
        with self.assertRaises(install.InstallError):
            install.install(check=False)


class FolderTests(Trial):
    def test_what_a_picked_folder_means(self):
        empty, taken, there = self.tmp / "empty", self.tmp / "taken", self.tmp / "there"
        for d in (empty, taken, there):
            d.mkdir()
        (taken / "x.txt").write_text("x")
        (there / install.EXE).write_text("x")
        self.assertEqual(install.suggest(str(empty)), str(empty))
        self.assertEqual(install.suggest(str(self.tmp / "new")), str(self.tmp / "new"))
        self.assertEqual(install.suggest(str(taken)), str(taken / "Downstream"), "not among other files")
        self.assertEqual(install.suggest(str(there)), str(there))
        if WINDOWS:
            self.assertEqual(install.suggest("C:\\"), "C:\\Downstream", "not in a whole drive")
        mine = self.tmp / "Downstream"
        mine.mkdir()
        (mine / "x").write_text("x")
        self.assertEqual(install.suggest(str(mine)), str(mine), "(which says why it can't be)")

    @unittest.skipUnless(WINDOWS, "Windows' paths")
    def test_where_it_cannot_go(self):
        taken, there = self.tmp / "taken", self.tmp / "there"
        for d in (taken, there / "_internal"):
            d.mkdir(parents=True)
        (taken / "x.txt").write_text("x")
        (there / install.EXE).write_text("x")
        (self.tmp / "file").write_text("x")
        data = self.tmp / "data"
        with mock.patch.dict(os.environ, {"DOWNSTREAM_HOME": str(data)}):
            for good in (self.tmp / "new", self.tmp / "a" / "b" / "c", there, self.tmp / "with space (x)"):
                self.assertEqual(install.why_not(str(good)), "", good)
            for bad, words in (("", "on one of this PC's drives"), ("relative", "on one of this PC's drives"),
                               (r"\\server\share\x", "on one of this PC's drives"), ("C:\\", "not a whole drive"),
                               (str(self.tmp / "100%"), "characters"), (str(self.tmp / "a&b"), "characters"),
                               (str(self.tmp / ("x" * 200)), "too long"), (r"C:\Windows\Downstream", "admin rights"),
                               (os.path.join(os.environ["ProgramFiles"], "Downstream"), "admin rights"),
                               (str(taken), "other files"), (str(self.tmp / "file"), "a file"), (str(data / "x"), "its settings"),
                               (str(data), "its settings"), (r"Q:\nowhere\x" if not os.path.exists("Q:\\") else "", "drive")):
                self.assertIn(words, install.why_not(bad), bad)
        self.assertEqual(sorted(p.name for p in self.tmp.iterdir() if p.name.startswith(".")), [], "nothing left from looking")

    @unittest.skipUnless(WINDOWS, "Windows' permissions")
    def test_other_accounts_cannot_change_it(self):
        def who(folder):
            return subprocess.run(["icacls", str(folder)], capture_output=True, text=True).stdout

        place = self.tmp / "other drive"
        place.mkdir()
        before = who(place)
        with mock.patch.dict(os.environ, {"USERPROFILE": str(self.tmp)}):
            install.protect(place)
        self.assertEqual(who(place), before, "in the user's own folder it's left alone")
        short = ctypes.create_unicode_buffer(400)
        ctypes.windll.kernel32.GetShortPathNameW(str(place), short, 400)
        with mock.patch.dict(os.environ, {"USERPROFILE": os.path.realpath(self.tmp)}), mock.patch.object(install.subprocess, "run") as run:
            install.protect(Path(short.value or place))  # (by its short name)
        self.assertFalse(run.called)
        with mock.patch.dict(os.environ, {"USERPROFILE": r"C:\Users\nobody"}):
            install.protect(place)
        self.assertNotIn("Authenticated Users", who(place))
        self.assertIn(f"{os.environ['USERNAME']}:(OI)(CI)(F)", who(place))
        (place / "mine.txt").write_text("it's still mine")

    @unittest.skipUnless(WINDOWS, "Windows' registry")
    def test_installing_in_a_chosen_folder_and_then_another(self):
        first, second = self.tmp / "one" / "Downstream", self.tmp / "two"
        self.addCleanup(install.use, None)
        self.assertEqual(install.install({"menu": True}, source=self.carried("1"), check=False, to=first), first / install.EXE)
        install.use(None)
        self.assertEqual(install.root(), first, "found where Windows knows it is")
        self.assertEqual(install.installed_version(), (0, 0, 0, 0))
        (first / "mine.txt").write_text("mine")
        install.install({"menu": True}, source=self.carried("2"), check=False, to=second)
        self.assertEqual((second / install.EXE).read_text(), "program 2")
        self.assertEqual(os.listdir(first), ["mine.txt"], "the old place keeps nothing of Downstream's")
        self.assertEqual(install._read(install._HASH + r"\command"), f'"{second / install.EXE}" --hash "%1"')
        install.use(None)
        shutil.rmtree(second)
        self.assertEqual(install.root(), self.root, "gone: the usual place")


@unittest.skipUnless(WINDOWS, "Windows' registry")
class MovingTests(Trial):
    def setUp(self):
        super().setUp()
        self.addCleanup(install.use, None)
        install.install({"menu": True, "links": True}, source=self.carried("1"), check=False)
        install.use(None)
        self.to = self.tmp / "elsewhere" / "Downstream"
        self.running = [mock.patch.object(install, "is_installed_copy", return_value=True),
                        mock.patch.object(install.sys, "executable", str(self.root / install.EXE))]
        for patch in self.running:
            patch.start()
            self.addCleanup(patch.stop)

    def test_moving(self):
        (self.root / "mine.txt").write_text("mine")
        self.assertEqual(install.move(self.to, check=False), self.to / install.EXE)
        self.assertEqual((self.to / "_internal" / "python313.dll").read_text(), "python 1")
        self.assertEqual(install._read(install._UNINSTALL, "InstallLocation"), str(self.to))
        self.assertEqual(install._read(install._LINKS + r"\shell\open\command"), f'"{self.to / install.EXE}" --link "%1"')
        self.assertEqual((install.has_menu(), install.has_links()), (True, True))
        self.assertTrue((self.root / install.EXE).exists(), "the old one is still running")
        with mock.patch.object(install.sys, "executable", str(self.to / install.EXE)):  # (the moved one, once it has closed)
            install.remove_old(self.root)
        self.assertEqual(os.listdir(self.root), ["mine.txt"])

    def test_what_is_never_removed(self):
        other = self.tmp / "documents"
        other.mkdir()
        (other / "thesis.txt").write_text("x")
        install.remove_old(other)
        install.remove_old(self.root)  # its own
        self.assertEqual(os.listdir(other), ["thesis.txt"])
        self.assertTrue((self.root / install.EXE).exists())

    def test_where_it_cannot_move(self):
        for to, words in ((self.root, "there already"), (self.root / "inside", "inside the old one"),
                          (self.root.parent, "inside the old one"), (Path(r"C:\Windows\x"), "admin rights")):
            with self.assertRaisesRegex(install.InstallError, words):
                install.move(to, check=False)
        with mock.patch.object(install, "_starts", return_value=False), self.assertRaises(install.InstallError):
            install.move(self.to)
        self.assertFalse((self.to / install.EXE).exists())
        self.assertEqual(install._read(install._UNINSTALL, "InstallLocation"), str(self.root))

    def test_going_back_if_windows_cannot_be_told(self):
        real, calls = install.apply, []

        def apply(options):
            calls.append(install.root())
            if len(calls) == 1:
                raise install.InstallError("No.")
            real(options)

        with mock.patch.object(install, "apply", apply), self.assertRaises(install.InstallError):
            install.move(self.to, check=False)
        self.assertEqual(calls, [self.to, self.root])
        self.assertEqual(install._read(install._UNINSTALL, "InstallLocation"), str(self.root))
        self.assertFalse((self.to / install.EXE).exists())
        self.assertTrue((self.root / install.EXE).exists())


@unittest.skipUnless(WINDOWS, "Windows' registry")
class WindowsTests(Trial):
    def values(self, path):
        return install._read(path), install._read(path + r"\command")

    def test_what_windows_is_told(self):
        program = install.install({"menu": True, "links": True, "startup": True}, source=self.carried("1"), check=False)
        self.assertEqual(program, self.root / "Downstream.exe")
        get = lambda name: install._read(install._UNINSTALL, name)  # noqa: E731
        self.assertEqual((get("DisplayName"), get("UninstallString"), get("InstallLocation"), get("NoModify")),
                         ("Downstream", f'"{program}" --uninstall', str(self.root), "1"))
        self.assertEqual(self.values(install._HASH), ("Check MD5 / SHA-256", f'"{program}" --hash "%1"'))
        for ext in (".url", ".txt", ".metalink", ".meta4"):
            self.assertEqual(self.values(install._get_key(ext)), ("Download with Downstream", f'"{program}" --links "%1"'))
        self.assertEqual(install._read(install._LINKS + r"\shell\open\command"), f'"{program}" --link "%1"')
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, install._path(install._LINKS)) as key:
            self.assertEqual(winreg.QueryValueEx(key, "URL Protocol")[0], "")
        now = install.chosen()
        self.assertEqual((now["menu"], now["links"], now["startup"]), (True, True, True))
        self.assertEqual(install._read(r"Microsoft\Windows\CurrentVersion\Run", "Downstream"), f'"{program}" --minimized')

    RUN = r"Microsoft\Windows\CurrentVersion\Run"
    APPROVED = r"Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run"  # (Task Manager's Startup apps)

    def turned_off_in_task_manager(self):
        import winreg

        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, install._path(self.APPROVED), 0, winreg.KEY_WRITE) as key:
            winreg.SetValueEx(key, "Downstream", 0, winreg.REG_BINARY, b"\x03" + bytes(11))

    def test_a_new_install_starts_with_windows_and_an_update_keeps_the_choice(self):
        program = install.install(None, source=self.carried("1"), check=False)  # (as a quiet Setup, or winget, does)
        self.assertTrue(install.chosen()["startup"], "on, unless it's unticked")
        self.assertEqual(install._read(self.RUN, "Downstream"), f'"{program}" --minimized')
        install.apply({"startup": False})
        install.install(install.chosen(), source=self.carried("2"), check=False)  # (an update, as __main__ makes it)
        self.assertFalse(install.chosen()["startup"], "an update keeps it off")
        self.turned_off_in_task_manager()
        install.apply({"startup": True})
        self.assertEqual(install._read(self.APPROVED, "Downstream"), "", "turned on again: on in Task Manager too")

    def test_the_setting_is_what_windows_does(self):
        from downstream import winapi

        program = install.install(None, source=self.carried("1"), check=False)
        with mock.patch.object(winapi, "launch_target", lambda: (str(program), [])):
            self.assertTrue(winapi.launches_at_startup())
            self.turned_off_in_task_manager()
            self.assertFalse(winapi.launches_at_startup(), "turned off in Task Manager")
            winapi.set_launch_at_startup(True)  # (ticked in Settings)
            self.assertTrue(winapi.launches_at_startup(), "and on there again")
            self.assertEqual(install._read(self.RUN, "Downstream"), f'"{program}" --minimized')
            winapi.set_launch_at_startup(False)
            self.assertFalse(winapi.launches_at_startup())
            self.assertFalse(install.chosen()["startup"])
        install.apply({"startup": True})
        with mock.patch.object(winapi, "launch_target", lambda: (str(self.tmp / "elsewhere" / "Downstream.exe"), [])):
            self.assertFalse(winapi.launches_at_startup(), "another copy's entry isn't this one's")

    def test_turning_options_off_and_uninstalling(self):
        install.install({"menu": True, "links": True, "startup": True}, source=self.carried("1"), check=False)
        install.apply({"menu": False, "startup": False})
        now = install.chosen()
        self.assertEqual((now["menu"], now["links"], now["startup"]), (False, True, False))
        data = self.tmp / "data"
        data.mkdir()
        (data / "settings.json").write_text("{}")
        (self.root / "mine.txt").write_text("mine")
        with mock.patch.object(install.subprocess, "Popen") as later:
            install.uninstall()
            self.assertTrue(data.exists(), "kept unless asked")
            install.uninstall(data)
        self.assertFalse(data.exists())
        self.assertFalse(install.has_links() or install.has_menu())
        self.assertEqual(install._read(install._UNINSTALL, "DisplayName"), "")
        self.assertIn(str(self.root), later.call_args.args[0])

    def test_its_own_files_go_and_nothing_else(self):
        install.place(self.carried("1"), self.root, check=False)
        (self.root / "mine.txt").write_text("mine")
        install._remove_later(self.root)
        until = time.monotonic() + 20
        while (self.root / "_internal").exists() or (self.root / install.EXE).exists():
            self.assertLess(time.monotonic(), until)
            time.sleep(0.1)
        time.sleep(0.3)
        self.assertEqual(os.listdir(self.root), ["mine.txt"])
        (self.root / "mine.txt").unlink()
        install.place(self.tmp / "unpacked-1", self.root, check=False)
        install._remove_later(self.root)
        until = time.monotonic() + 20
        while self.root.exists():
            self.assertLess(time.monotonic(), until)
            time.sleep(0.1)
        with mock.patch.object(install.subprocess, "Popen") as later:
            install._remove_later(Path('C:\\a" & del /q *'))
            install._remove_later(Path("C:\\%TEMP%"))
            later.assert_not_called()

    def test_a_folder_that_is_not_settings_is_never_deleted(self):
        data = self.tmp / "something"
        data.mkdir()
        (data / "x.txt").write_text("x")
        with mock.patch.object(install.subprocess, "Popen"):
            install.uninstall(data)
        self.assertTrue((data / "x.txt").exists())

    def test_the_taskbar_list(self):
        self.assertTrue(jumplist.set_tasks(sys.executable, [("Add download", "--add"), ("Pause all", "--pause-all")],
                                           "Downstream.Tests"))
        jumplist.clear("Downstream.Tests")

    def test_a_copy_being_tried_out_leaves_the_real_taskbar_list_alone(self):
        with mock.patch.object(jumplist, "create_instance") as made:
            self.assertFalse(jumplist.set_tasks(sys.executable, [("Add download", "--add")]))
            jumplist.clear()
            made.assert_not_called()
            with mock.patch.dict(os.environ, {"DOWNSTREAM_TEST_REGISTRY": ""}):
                jumplist.clear()
            self.assertEqual(made.called, WINDOWS)  # (the real copy's own)


class UpdatingTests(Trial):
    def test_each_kind_has_its_own_signed_file(self):
        secret = bytes(range(32))
        from downstream import ed25519

        public = ed25519.public_key(secret)
        for name in (updates.EXE, updates.SETUP):
            manifest = updates.make_manifest(secret, "9.0.0", 5, "ab" * 32, name)
            self.assertEqual(updates.check_manifest(manifest, "9.0.0", public, name), (5, "ab" * 32))
            other = updates.SETUP if name == updates.EXE else updates.EXE
            with self.assertRaises(updates.UpdateError):
                updates.check_manifest(manifest, "9.0.0", public, other)
            with self.assertRaises(updates.UpdateError):  # (renaming it doesn't make it the other)
                updates.check_manifest({**manifest, "file": other}, "9.0.0", public, other)
        portable = self.tmp / "portable" / "Downstream.exe"
        portable.parent.mkdir()
        with mock.patch.object(updates, "running_exe", return_value=portable):
            self.assertEqual(updates.wanted_file(), updates.EXE, "the portable copy takes the new one's place")
            with mock.patch.object(updates.os, "access", return_value=False):
                self.assertEqual(updates.wanted_file(), updates.SETUP, "unless its folder can't be changed")
            with mock.patch.object(install, "is_installed_copy", return_value=True):
                self.assertEqual(updates.wanted_file(), updates.SETUP)
        self.assertEqual(updates.wanted_file(), updates.SETUP, "(from the source code)")

    def test_an_installed_copy_hands_over_to_the_new_one(self):
        install.place(self.carried("1"), self.root, check=False)
        new = self.root / "Downstream-Setup.exe.new"
        new.write_text("the new Setup")
        started = []
        with mock.patch.object(install, "is_installed_copy", return_value=True), \
                mock.patch.object(install.sys, "executable", str(self.root / install.EXE)), \
                mock.patch.object(install, "start", lambda exe, *args: started.append((exe, args))):
            updates.install(new)
        ((exe, args),) = started
        self.assertEqual(exe, self.root / "update" / "Downstream.exe")
        self.assertEqual(exe.read_text(), "the new Setup")
        self.assertEqual(args, ("--install-update", "--at", str(self.root), "--after-update", str(os.getpid()),
                                "--updated-from", updates.VERSION))
        self.assertEqual(self.there()["Downstream.exe"], "program 1", "not until the old one has quit")

    @unittest.skipUnless(WINDOWS, "Windows")
    def test_a_copy_that_cant_take_its_place_updates_through_setup(self):
        """From the source code, say: Setup is started to update the installed copy, or to install one, once this one
        has quit (and then starts that)."""
        self.assertTrue(updates.can_install())
        for there in (True, False):
            with self.subTest(installed_before=there):
                shutil.rmtree(self.root, ignore_errors=True)
                if there:
                    install.place(self.carried("1" if not (self.tmp / "unpacked-1").exists() else "1b"), self.root,
                                  check=False)
                folder = updates.download_folder()
                self.assertEqual(folder, self.root)
                self.assertTrue(folder.is_dir(), "(made, where none was installed)")
                new = folder / "Downstream-Setup.exe.new"
                new.write_text("the new Setup")
                started = []
                with mock.patch.object(install, "start", lambda exe, *args: started.append((exe, args))):
                    updates.install(new)
                ((exe, args),) = started
                self.assertEqual(exe, self.root / "update" / "Downstream.exe")
                self.assertEqual(exe.read_text(), "the new Setup")
                self.assertEqual(args, ("--install-update", "--at", str(self.root), "--after-update", str(os.getpid()),
                                        "--updated-from", updates.VERSION))
        with mock.patch.object(updates.winapi, "IS_WINDOWS", False):
            self.assertFalse(updates.can_install())
            with self.assertRaisesRegex(updates.UpdateError, "git pull"):
                updates.install(new)

    def test_an_installed_copy_as_new_is_left_alone(self):
        """From the source code, an update isn't put over an installed copy that's already that version, or newer."""
        release = updates.Release("2.0.0", "", "", "", exe_url="https://example.invalid/Downstream-Setup.exe",
                                  manifest_url="https://example.invalid/Downstream-Setup-update.json", file=updates.SETUP)
        for there in ((2, 0, 0, 0), (2, 1, 0, 0)):
            with mock.patch.object(install, "installed_version", return_value=there), \
                    mock.patch.object(updates, "_fetch", side_effect=AssertionError("nothing is fetched")):
                with self.assertRaisesRegex(updates.UpdateError, r"Downstream 2\.\d\.0 is installed already"):
                    updates.download(release, self.tmp, updates.options())

    @unittest.skipUnless(WINDOWS, "Windows")
    def test_where_none_was_installed_the_update_installs_it(self):
        install.use(self.root)  # (as it's told with --at)
        with mock.patch.object(install, "carried", lambda: self.carried("2")), mock.patch.object(install, "_starts", return_value=True):
            self.assertEqual(install.finish_update(), self.root / "Downstream.exe")
        self.assertEqual(self.there()["Downstream.exe"], "program 2")
        self.assertTrue(install.has_menu() and install.has_links(), "as a new install has it")
        self.assertTrue(install.chosen()["startup"])

    @unittest.skipUnless(WINDOWS, "Windows")
    def test_the_new_one_takes_its_place(self):
        install.install({"menu": True}, source=self.carried("1"), check=False)
        with mock.patch.object(install, "carried", lambda: self.carried("2")), mock.patch.object(install, "_starts", return_value=True):
            self.assertEqual(install.finish_update(), self.root / "Downstream.exe")
        self.assertEqual(self.there()["Downstream.exe"], "program 2")
        self.assertTrue(install.has_menu())

    def test_who_the_old_copy_is(self):
        install.use(self.root)  # (as it's told with --at)
        self.assertTrue(updates.is_old_copy(str(self.root / "Downstream.exe"), self.root / "update" / "Downstream.exe"))
        self.assertFalse(updates.is_old_copy(r"C:\Windows\notepad.exe", self.root / "update" / "Downstream.exe"))

    def test_a_failed_update_starts_the_old_one_again(self):
        install.place(self.carried("1"), self.root, check=False)
        started, said = [], []
        with mock.patch.object(entry.updates, "after_update"), mock.patch.object(entry, "data_dir", lambda: self.tmp), \
                mock.patch.object(entry.logging, "basicConfig"), \
                mock.patch.object(install, "finish_update", side_effect=install.InstallError("No.")), \
                mock.patch.object(install, "start", lambda exe, *args: started.append((exe, args))), \
                mock.patch.object(entry.winapi, "message_box", lambda text, title: said.append(text)), \
                mock.patch.object(entry.logging.handlers, "RotatingFileHandler"):
            self.assertEqual(entry.main(["--install-update", "--after-update", "1", "--updated-from", "1.0"]), 0)
        self.assertEqual(started, [(self.root / "Downstream.exe", ())])
        self.assertIn("couldn't be installed", said[0])


class HandedOverTests(Trial):
    def test_links_from_web_pages(self):
        good = "https://example.com/a%20b.zip?x=1&y=2"
        import urllib.parse

        def link(url, what="add"):
            return f"downstream://{what}?url=" + urllib.parse.quote(url, safe="")

        self.assertEqual(install.parse_link(link(good)), good)
        self.assertEqual(install.parse_link(link("ftp://example.com/a")), "ftp://example.com/a")
        self.assertEqual(install.parse_link("DOWNSTREAM:add?url=https%3A%2F%2Fexample.com%2Fa"), "https://example.com/a")
        for bad in ("", "https://example.com/", link("file:///C:/Windows/win.ini"), link("javascript:alert(1)"),
                    link(r"\\server\share\x"), link("https://example.com/a\r\nb"), link("https://example.com/a b"),
                    link(good, "run"), "downstream://add", "downstream://add?url=", link("https://e.com/" + "a" * 9000),
                    "downstream://add?url=https://e.com/\x00", "downstream://add?" + "&".join(f"a{i}=1" for i in range(9))):
            self.assertEqual(install.parse_link(bad), "", bad[:60])

    def run_main(self, argv, running=True):
        sent = []
        with mock.patch.object(entry, "find_running_instance", return_value=running), \
                mock.patch.object(entry, "call_running_instance", lambda port, path, payload, key="": sent.append((path, payload))), \
                mock.patch.object(entry, "data_dir", lambda: self.tmp), mock.patch.object(entry.logging, "basicConfig"), \
                mock.patch.object(entry.updates, "tidy"), mock.patch.object(entry.logging.handlers, "RotatingFileHandler"), \
                mock.patch.object(entry.winapi, "protect_dll_loading"):
            code = entry.main(argv)
        return code, sent

    def test_a_link_cannot_bring_options(self):
        self.assertEqual(self.run_main(["--link", "downstream://add?url=https%3A%2F%2Fexample.com%2Fa.zip"])[1],
                         [("/add", {"items": [{"url": "https://example.com/a.zip"}], "batch": False})])
        for argv in (["--link", "downstream://add?url=https%3A%2F%2Fe.com%2Fa", "--uninstall"], ["--link", "x"], ["--link"],
                     ["--link", "--uninstall"], ["--link", "downstream://add?url=x", "--hash", r"C:\x"]):
            self.assertEqual(self.run_main(argv), (0, [("/show", {})]), argv)

    def test_other_starts(self):
        here = os.path.abspath(__file__)
        for argv, sent in ((["--pause-all"], {"command": "pause_all"}), (["--resume-all"], {"command": "resume_all"}),
                           (["--add"], {"command": "add"}), (["--hash", here], {"command": "hash", "path": here}),
                           (["--links", here], {"command": "links", "path": here})):
            self.assertEqual(self.run_main(argv), (0, [("/command", sent)]))
        self.assertEqual(self.run_main(["--pause-all"], running=False), (0, []), "it isn't opened for that")

    def test_the_links_in_a_file(self):
        def file(name, data):
            path = self.tmp / name
            path.write_bytes(data)
            return str(path)

        self.assertEqual(install.links_in(file("a.url", b"[InternetShortcut]\r\nURL=https://example.com/x?a=1\r\nIconIndex=0\r\n")),
                         "https://example.com/x?a=1")
        self.assertEqual(install.links_in(file("b.url", "[InternetShortcut]\nURL=file:///C:/x\n".encode())), "")
        self.assertEqual(install.links_in(file("c.txt", b"one https://e.com/1.zip, then\n<http://e.com/2>\nhttps://e.com/1.zip,\nftp://e.com/3")),
                         "https://e.com/1.zip\nhttp://e.com/2\nftp://e.com/3")
        self.assertEqual(install.links_in(file("d.txt", "https://e.com/ü".encode("utf-16"))), "https://e.com/ü")
        self.assertEqual(install.links_in(file("e.txt", b"\x00\xff nothing here")), "")
        self.assertEqual(install.links_in(str(self.tmp / "none.txt")), "")


class UninstallerTests(Trial):
    def test_it_asks_the_open_one_to_quit_first(self):
        calls = []
        running = [True, True, False]
        with mock.patch.object(alone, "find_running_instance", lambda *a: running.pop(0) if running else False), \
                mock.patch.object(alone, "call_running_instance", lambda port, path, payload, key="": calls.append((path, payload))), \
                mock.patch.object(alone, "load_or_create_key", return_value="k"), mock.patch.object(alone.time, "sleep"), \
                mock.patch.object(uninstaller.jumplist, "clear"), mock.patch.object(uninstaller, "data_dir", lambda: self.tmp), \
                mock.patch.object(install, "uninstall") as gone:
            self.assertTrue(uninstaller.take_away(Settings(), True))
        self.assertEqual(calls, [("/command", {"command": "quit"})])
        gone.assert_called_once_with(self.tmp)

    def test_one_that_will_not_quit_is_left(self):
        with mock.patch.object(alone, "find_running_instance", return_value=True), \
                mock.patch.object(alone, "call_running_instance"), mock.patch.object(alone, "QUIT_PATIENCE", 0.0), \
                mock.patch.object(alone, "load_or_create_key", return_value="k"), \
                mock.patch.object(alone.time, "sleep"), mock.patch.object(install, "uninstall") as gone:
            self.assertFalse(uninstaller.take_away(Settings(), False))
        gone.assert_not_called()

    def test_the_question_is_really_shown(self):
        for look in ("modernized", "legacy"):
            shown = []

            def show(d, focus=None, wait=None):
                real(d, focus, False)
                d.update()
                shown.append((d.winfo_viewable(), d.winfo_width() > 100, [str(b.cget("text")) for b in d._buttons]))
                d.destroy()
                return 1

            real = widgets.Dialog.show
            with mock.patch.object(uninstaller.install, "is_installed_copy", return_value=True), \
                    mock.patch.object(alone, "settings_here", lambda: Settings(look=look, startup_animation=False)), \
                    mock.patch.object(widgets.MessageDialog, "show", show), mock.patch.object(install, "uninstall") as gone:
                try:
                    self.assertEqual(uninstaller.run(), 2)
                except alone.tk.TclError as e:
                    self.skipTest(str(e))
            self.assertEqual(shown, [(1, True, ["Uninstall", "Cancel"])])
            gone.assert_not_called()


class SetupTests(Trial):
    def setup_dialog(self, look="modernized", size=100, there=None, then=lambda d: None):
        """Open Setup's window and hand it to `then`; run() goes on once that has closed it."""
        def show(d, focus=None, wait=None):
            real(d, focus, False)
            d.update()
            self.shown = d.winfo_viewable()
            then(d)
            if d.winfo_exists():
                d.destroy()

        real = widgets.Dialog.show
        with mock.patch.object(alone, "settings_here", lambda: Settings(look=look, text_size=size, launch_at_startup=True)), \
                mock.patch.object(install, "installed_version", return_value=there), \
                mock.patch.object(install, "chosen", return_value={**dict.fromkeys(install.OPTIONS, False), "links": True}), \
                mock.patch.object(widgets.Dialog, "show", show):
            try:
                return installer.run()
            except alone.tk.TclError as e:
                self.skipTest(str(e))

    def pump(self, d, until):
        end = time.monotonic() + 5
        while not until() and time.monotonic() < end:
            d.update()
            time.sleep(0.01)
        self.assertTrue(until())

    def test_it_is_shown_and_fits(self):
        for look in ("modernized", "legacy"):
            for size in (100, 150):
                with self.subTest(look=look, size=size):
                    def then(d):
                        self.assertEqual(str(d.go.cget("text")), "Install")
                        self.assertEqual(d.options(), {**install.OPTIONS, "startup": True}, "it starts with Windows, unless unticked")
                        for w in WindowTests.all_widgets(d):
                            self.assertLessEqual(w.winfo_rootx() + w.winfo_width(), d.winfo_rootx() + d.winfo_width() + 1)
                        self.assertLessEqual(d.winfo_reqheight(), 640 * d.theme.scale)

                    self.assertEqual(self.setup_dialog(look, size, then=then), 2)
                    self.assertTrue(self.shown, "there's no other window of Downstream's")

    def test_installing(self):
        order = []

        def then(d):
            ready = threading.Event()
            with mock.patch.object(alone, "open_copy_quits", lambda s: (order.append("closed"), True)[1]), \
                    mock.patch.object(install, "install", lambda options, to: (ready.wait(5), order.append((options, to)), Path("x"))[2]), \
                    mock.patch.object(install, "start", lambda exe, *a: order.append(("started", exe, a))):
                d.vars["desktop"].set(True)
                d.folder_var.set(r"C:\Windows\x")
                d.go.invoke()
                self.assertIn("admin rights", d.status.cget("text"))
                d.folder_var.set(str(self.tmp / "chosen"))
                d.go.invoke()
                d.cancel()
                self.assertTrue(d.winfo_exists(), "not halfway")
                ready.set()
                self.pump(d if d.winfo_exists() else d.master, lambda: len(order) == 3 and not d.winfo_exists())

        self.assertEqual(self.setup_dialog(then=then), 0)
        self.assertEqual(order, ["closed", ({**install.OPTIONS, "desktop": True, "startup": True}, self.tmp / "chosen"),
                                 ("started", Path("x"), ())])

    def test_what_can_go_wrong(self):
        def then(d):
            with mock.patch.object(alone, "open_copy_quits", return_value=False), mock.patch.object(install, "install") as go:
                d.go.invoke()
                self.pump(d, lambda: "still open" in d.status.cget("text"))
                go.assert_not_called()
            self.assertFalse(d.go.instate(["disabled"]), "it can be tried again")
            with mock.patch.object(alone, "open_copy_quits", return_value=True), \
                    mock.patch.object(install, "install", side_effect=install.InstallError("Not today.")):
                d.go.invoke()
                self.pump(d, lambda: d.status.cget("text") == "Not today.")

        self.assertEqual(self.setup_dialog(then=then), 2)

    def test_over_one_that_is_there(self):
        def update(d):
            self.assertEqual((str(d.go.cget("text")), d.options()["links"], d.options()["menu"]), ("Update", True, False))

        def newer(d):
            self.assertEqual((d.options(), d.go.winfo_manager(), str(d.cancel_button.cget("text"))), ({}, "", "Close"))

        self.setup_dialog(there=(1, 26, 0, 0), then=update)
        self.setup_dialog(there=(99, 0, 0, 0), then=newer)

    def test_setup_only_ever_installs(self):
        ran = []
        with mock.patch.object(install, "carried", return_value=Path("x")), mock.patch.object(installer, "run", lambda at: ran.append(1) or 0), \
                mock.patch.object(entry.winapi, "protect_dll_loading"), mock.patch.object(entry, "DownloadManager") as app:
            self.assertEqual(entry.main([]), 0)
            self.assertEqual(entry.main(["https://example.com/a.zip"]), 0)
        self.assertEqual(ran, [1, 1])
        app.assert_not_called()
        with mock.patch.object(entry.winapi, "message_box") as said, mock.patch.object(entry.winapi, "protect_dll_loading"):
            self.assertEqual(entry.main(["--install"]), 1)
        self.assertIn("Downstream-Setup.exe", said.call_args.args[0])

    def test_quietly(self):
        with mock.patch.object(install, "carried", return_value=Path("x")), mock.patch.object(entry.winapi, "protect_dll_loading"), \
                mock.patch.object(entry, "data_dir", lambda: self.tmp), mock.patch.object(entry, "find_running_instance", lambda *a: open_), \
                mock.patch.object(install, "installed_version", lambda: there), mock.patch.object(install, "install") as go, \
                mock.patch.object(install, "chosen", return_value={"menu": False}):
            for there, open_, code, options in ((None, False, 0, None), ((1, 0, 0, 0), False, 0, {"menu": False}),
                                                ((99, 0, 0, 0), False, 3, "not"), (None, True, 4, "not")):
                go.reset_mock()
                self.assertEqual(entry.main(["--install", "--quiet"]), code)
                if options == "not":
                    go.assert_not_called()
                else:
                    go.assert_called_once_with(options, to=None)
            there, open_ = None, False
            go.reset_mock()
            self.assertEqual(entry.main(["--install", "--quiet", "--at", str(self.tmp / "chosen")]), 0)
            go.assert_called_once_with(None, to=self.tmp / "chosen")
            self.assertEqual(entry.main(["--install", "--quiet", "--at", "relative"]), 5)

    def test_only_an_installed_copy(self):
        with mock.patch.object(uninstaller.winapi, "message_box") as said, mock.patch.object(install, "uninstall") as gone:
            self.assertEqual(uninstaller.run(), 1)
        said.assert_called_once()
        gone.assert_not_called()


class WindowTests(_WindowTests):
    """(With WindowTests' ways of opening a window; its own tests aren't run again here.)"""

    def dialog(self, app):
        real_show = widgets.Dialog.show
        with mock.patch.object(widgets.Dialog, "show", lambda d, focus=None, wait=None: real_show(d, focus, False)), \
                mock.patch.object(install, "chosen", return_value={**dict.fromkeys(install.OPTIONS, False), "links": True}):
            d = dialogs.InstallDialog(app)
        self.pump(0.1)
        return d

    def test_changing_the_installed_copy(self):
        for look in ("modernized", "legacy"):
            app = self.make(look=look)
            d = self.dialog(app)
            self.assertEqual((str(d.go.cget("text")), d.options()["links"], d.options()["menu"]), ("Save", True, False))
            d.vars["startup"].set(True)
            with mock.patch.object(install, "apply", side_effect=install.InstallError("Not today.")):
                d.go.invoke()
            self.assertEqual(d.status.cget("text"), "Not today.")
            with mock.patch.object(install, "apply") as saved:
                d.go.invoke()
            self.assertEqual((saved.call_args.args[0]["links"], saved.call_args.args[0]["startup"]), (True, True))
            self.assertTrue(app.settings.launch_at_startup)
            d = self.dialog(app)
            with mock.patch.object(install, "start") as started:
                d._uninstall()
            self.assertEqual(started.call_args.args[1:], ("--uninstall",))
            app.quit()
            self.app = None

    def until(self, what):
        end = time.monotonic() + 4
        while not what() and time.monotonic() < end:
            self.pump(0.05)
        self.assertTrue(what())

    def test_moving_it(self):
        app = self.make()
        d = self.dialog(app)
        with mock.patch.object(install, "why_not", return_value="Not there."):
            d.move_to(self.home / "x")
        self.assertEqual(d.status.cget("text"), "Not there.")
        with mock.patch.object(install, "why_not", return_value=""), mock.patch.object(install, "move") as move:
            with mock.patch.object(dialogs, "ask_yes_no", return_value=False):
                d.move_to(self.home / "x")
            with mock.patch.object(app, "losing", return_value=[mock.Mock(filename="a", lost_if_stopped=5)]), \
                    mock.patch.object(app, "ask_about_losing", return_value=0):
                d.move_to(self.home / "x")
            move.assert_not_called()
            move.side_effect = install.InstallError("It's in use.")
            with mock.patch.object(dialogs, "ask_yes_no", return_value=True):
                d.move_to(self.home / "x")
                self.until(lambda: d.status.cget("text") == "It's in use.")
            self.assertFalse(d.move_button.instate(["disabled"]))
            ready = threading.Event()
            move.side_effect = lambda to: (ready.wait(5), to / "Downstream.exe")[1]
            with mock.patch.object(dialogs, "ask_yes_no", return_value=True), mock.patch.object(install, "start") as started, \
                    mock.patch.object(app, "quit") as leave, mock.patch.object(install, "root", return_value=self.home / "old"):
                d.move_to(self.home / "x")
                d.cancel()
                self.assertTrue(d.winfo_exists(), "not halfway")
                ready.set()
                self.until(lambda: leave.called)
            started.assert_called_once_with(self.home / "x" / "Downstream.exe", "--after-update", str(os.getpid()),
                                            "--moved-from", str(self.home / "old"))
        d.destroy()

    def test_the_updates_page_and_the_help_menu(self):
        exe = self.home / "portable" / "Downstream.exe"
        for state, text in (({}, "Get the installer…"), ({"there": (1, 25, 1, 0)}, None),
                            ({"installed": True, "there": (1, 26, 0, 0)}, "Change or uninstall…"),
                            ({"source": True}, None)):
            app = self.make()
            with mock.patch.object(install, "is_installed_copy", return_value=state.get("installed", False)), \
                    mock.patch.object(install, "installed_version", return_value=state.get("there")), \
                    mock.patch.object(updates, "running_exe", return_value=None if state.get("source") else exe):
                d = self.open_settings(app, "updates")
                shown = str(d.install_button.cget("text")) if d.install_button.winfo_manager() else None
                self.assertEqual(shown, text)
                if state.get("source"):
                    words = " ".join(str(w.cget("text")) for w in d.nametowidget(d.notebook.select()).winfo_children()
                                     if w.winfo_class() == "TLabel")
                    self.assertIn("installed for your Windows account", words, "an update from the source code")
                    self.assertIn("This copy runs from its source code.", words)
                page = d.nametowidget(d.notebook.select())
                self.assertLessEqual(page.winfo_reqheight(), d.notebook.winfo_height())
                d._show_notes(updates.notes_preview("\n".join(f"- Something new, number {i}, told at some length"
                                                              for i in range(40))))
                d.update_status.configure(text="Downstream 9.9.9 is available, released 1 January 2027.")
                self.pump(0.05)
                self.assertLessEqual(page.winfo_reqheight(), d.notebook.winfo_height(), "with a release's notes")
                d.destroy()
            app.quit()
            self.app = None

    def test_commands_from_other_starts(self):
        app = self.make()
        path = self.home / "links.txt"
        path.write_text("https://example.com/a.zip\nhttps://example.com/b.zip")
        with mock.patch.object(app, "bring_to_front"), mock.patch.object(app, "batch_dialog") as batch, \
                mock.patch.object(main_window.HashDialog, "open") as hashes, mock.patch.object(app, "pause_all") as pause, \
                mock.patch.object(app, "open_metalink") as metalink, mock.patch.object(app.toasts, "show") as toast:
            for command, target in (("links", str(path)), ("hash", str(path)), ("hash", str(self.home / "gone.bin")),
                                    ("pause_all", ""), ("links", "x.meta4"), ("links", str(self.home / "gone.txt"))):
                app._api_request("command", {"command": command, "path": target})
            app._drain_api()
            batch.assert_called_once_with(text="https://example.com/a.zip\nhttps://example.com/b.zip")
            hashes.assert_called_once_with(app, str(path))
            pause.assert_called_once()
            metalink.assert_called_once_with("x.meta4")
            self.assertEqual(toast.call_args.args[:2], ("No links found", "gone.txt"))

    def test_the_server_takes_commands_only_with_the_key(self):
        got = []
        server = server_module.IntegrationServer(0, lambda kind, payload: got.append((kind, payload)), lambda: True, key="k" * 64)
        import socket

        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            server.port = s.getsockname()[1]
        self.assertTrue(server.start())
        try:
            call = server_module.call_running_instance
            self.assertIsNone(call(server.port, "/command", {"command": "quit"}))
            self.assertIsNone(call(server.port, "/command", {"command": "quit"}, key="x" * 64))
            self.assertIsNone(call(server.port, "/command", {"command": "format"}, key="k" * 64))
            self.assertEqual(got, [])
            self.assertEqual(call(server.port, "/command", {"command": "hash", "path": "C:\\x"}, key="k" * 64), {"ok": True})
            self.assertEqual(got, [("command", {"command": "hash", "path": "C:\\x"})])
        finally:
            server.stop()


for _name in [n for n in dir(_WindowTests) if n.startswith("test_")]:
    if _name not in WindowTests.__dict__:
        setattr(WindowTests, _name, None)
del _WindowTests

if __name__ == "__main__":
    unittest.main()
