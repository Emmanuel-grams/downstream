"""Installing Downstream for this Windows account (no admin rights), updating that, and taking it away again.

Downstream-Setup.exe carries everything: what it unpacks when it starts is a folder build, less that build's own small
program, which is inside it too (app/Downstream.exe, see downstream.spec). Installing lays the two out in one folder, so
the installed copy starts without unpacking anything. An update is a newer Downstream-Setup.exe, signed like the
portable one (see updates.py), which lays itself out over the old version once that has quit. The portable
Downstream.exe doesn't carry that program, so it's smaller, and it can't install anything.

What's put in Windows: an entry in Settings > Apps, shortcuts, and, where they're wanted, the options on Explorer's
right-click menu and downstream:// links. All of it is for this account only, and uninstalling takes it all away.
"""

from __future__ import annotations

import ctypes
import logging
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.parse
from pathlib import Path

from . import APP_NAME, VERSION, shortcuts, winapi

log = logging.getLogger(__name__)

EXE = "Downstream.exe"
PARTS = (EXE, "_internal")  # what a copy is made of
NEW, OLD, UPDATE = ".new", ".old", "update"  # folders inside it, only there while it's being changed
PUBLISHER = APP_NAME
SCHEME = "downstream"

# Files whose menu gets "Download with Downstream" (they hold links).
LINK_FILES = (".url", ".txt", ".metalink", ".meta4")


class InstallError(Exception):
    """Something to tell the person, in a sentence."""


# --------------------------------------------------------------------------- where

_chosen: Path | None = None  # (see use)


def use(folder: Path | None) -> None:
    """From now on this is about the installation in that folder (None: wherever it's found)."""
    global _chosen
    _chosen = folder


def default_root() -> Path:
    """Where it's installed unless another folder is chosen. (DOWNSTREAM_INSTALL_DIR is for trying it out.)"""
    trial = os.environ.get("DOWNSTREAM_INSTALL_DIR")
    if trial:
        return Path(trial)
    return Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / "Programs" / APP_NAME


def root() -> Path:
    """The folder it's installed in: this copy's, the one Windows knows about, or the usual one."""
    if _chosen is not None:
        return _chosen
    if is_installed_copy():
        return Path(sys.executable).parent
    known = _read(_UNINSTALL, "InstallLocation") if winapi.IS_WINDOWS else ""
    if known and (Path(known) / EXE).is_file() and (Path(known) / "_internal").is_dir():
        return Path(known)
    return default_root()


def program() -> Path:
    return root() / EXE


def is_installed_copy() -> bool:
    """This is an installed copy running (rather than the portable one, or the source code): its parts are beside it."""
    unpacked = getattr(sys, "_MEIPASS", "")
    return bool(getattr(sys, "frozen", False) and unpacked) and \
        _same(Path(unpacked), Path(sys.executable).parent / "_internal")


def installed_version() -> tuple[int, ...] | None:
    """The version of the installed copy, if there is one."""
    if not program().is_file() or not (root() / "_internal").is_dir():
        return None
    found = winapi.file_version(str(program()))
    return tuple(found) if found else (0, 0, 0, 0)


def version_text(version: tuple[int, ...]) -> str:
    parts = list(version)
    while len(parts) > 3 and parts[-1] == 0:
        parts.pop()
    return ".".join(map(str, parts))


def carried() -> Path | None:
    """What Setup installs: the folder it unpacked itself to (None in any other copy)."""
    unpacked = getattr(sys, "_MEIPASS", "")
    if not getattr(sys, "frozen", False) or not unpacked:
        return None
    unpacked = Path(unpacked)
    return unpacked if (unpacked / "app" / EXE).is_file() else None


def _same(a: Path, b: Path) -> bool:
    return os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))


# --------------------------------------------------------------------------- laying it out

def place(source: Path, to: Path, check=True) -> None:
    """Put the version in `source` (see carried) in the folder `to`, in place of the one there. The old one is only
    touched once the new one is there whole and starts, and it's put back if anything goes wrong then."""
    _lay_out(source / "app" / EXE, source, to, check)


def _lay_out(exe: Path, internal: Path, to: Path, check: bool) -> None:
    new, old = to / NEW, to / OLD
    try:
        fresh = not to.exists()
        to.mkdir(parents=True, exist_ok=True)
        if fresh:
            protect(to)
        for leftover in (new, old):
            _clear(leftover)
        new.mkdir()
        shutil.copytree(internal, new / "_internal",
                        ignore=lambda folder, names: {"app"} if _same(Path(folder), internal) else set())
        shutil.copy2(exe, new / EXE)
    except OSError as e:
        _clear(new, quiet=True)
        raise InstallError(f"Couldn't copy Downstream to {to}: {e.strerror or e}") from None
    if check and not _starts(new / EXE):
        _clear(new, quiet=True)
        raise InstallError("The copy doesn't start on this PC, so nothing was changed. Your antivirus may have "
                           "stopped it.")
    moved: list[tuple[Path, Path]] = []
    try:
        old.mkdir()
        for name in PARTS:
            if (to / name).exists():
                _move(to / name, old / name)
                moved.append((old / name, to / name))
        for name in PARTS:
            _move(new / name, to / name)
            moved.append((to / name, new / name))
    except OSError as e:
        for now, was in reversed(moved):
            try:
                os.replace(now, was)
            except OSError:
                log.exception("Putting %s back", was)
        _clear(new, quiet=True)
        raise InstallError(f"Couldn't put the new version in place, so the old one was kept: {e.strerror or e}") from None
    _clear(new, quiet=True)
    _clear(old, quiet=True)


def protect(folder: Path) -> None:
    """Let only this account (and administrators) change what's in a new folder, where others could: folders made on
    other drives usually let every account. Left alone inside the user's own folder, and on drives without
    permissions (FAT)."""
    def plain(path) -> str:  # (a folder can be given by its short name, such as RUNNER~1)
        return os.path.normcase(os.path.realpath(path))

    if not winapi.IS_WINDOWS or plain(folder).startswith(plain(os.environ.get("USERPROFILE") or Path.home()) + os.sep):
        return
    icacls = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "icacls.exe")
    user = "\\".join(filter(None, (os.environ.get("USERDOMAIN"), os.environ.get("USERNAME"))))
    grants = [f"{who}:(OI)(CI){what}" for who, what in ((user, "F"), ("*S-1-5-32-544", "F"), ("*S-1-5-18", "F"),
                                                      ("*S-1-5-32-545", "RX"))]
    try:
        subprocess.run([icacls, str(folder), "/inheritance:r", "/grant:r", *grants], timeout=30, check=False,
                       stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                       creationflags=subprocess.CREATE_NO_WINDOW)
    except (OSError, subprocess.TimeoutExpired):
        log.info("Couldn't limit who can change %s", folder)


SPACE = 120 * 1024 ** 2  # room an installation needs while it's being put in place


def suggest(folder: str) -> str:
    """The folder to install in, for one the user picked: a folder of Downstream's own inside it, unless it's empty or
    one already."""
    path = Path(folder)
    try:
        taken = path.is_dir() and any(path.iterdir()) and not (path / EXE).is_file()
    except OSError:
        taken = True
    if path.name.lower() != APP_NAME.lower() and (taken or path.parent == path):
        path = path / APP_NAME
    return str(path)


def why_not(folder: str) -> str:
    """Why it can't be installed in that folder ("" if it can)."""
    text = folder.strip()
    path = Path(text)
    if not text or not path.is_absolute() or text.startswith("\\\\"):
        return "Choose a folder on one of this PC's drives."
    path = Path(os.path.abspath(text))
    if path.parent == path:
        return "Choose a folder, not a whole drive."
    if any(c in str(path) for c in '"%^&|<>!*?\r\n') or len(str(path)) > 150:
        return "That folder's name is too long, or has characters Windows' own tools can't handle (such as % or &)."
    for name in ("SystemRoot", "ProgramFiles", "ProgramFiles(x86)"):
        base = os.environ.get(name)
        if base and os.path.normcase(str(path) + os.sep).startswith(os.path.normcase(base) + os.sep):
            return "That folder needs admin rights. Choose one of your own."
    from .config import data_dir

    if _inside(path, data_dir()):
        return "Downstream keeps its settings there. Choose another folder."
    if path.exists():
        if not path.is_dir():
            return "That's a file, not a folder."
        try:
            names = os.listdir(path)
        except OSError:
            return "That folder can't be opened."
        if names and not ((path / EXE).is_file() and (path / "_internal").is_dir()):
            return "That folder has other files in it. Choose an empty one, or a new one."
    above = path
    while not above.exists() and above.parent != above:
        above = above.parent
    if not above.is_dir():
        return "That drive isn't there."
    probe = above / f".downstream-{os.getpid()}"
    try:
        probe.mkdir()
        probe.rmdir()
        if shutil.disk_usage(above).free < SPACE:
            return "There isn't enough space there."
    except OSError:
        return "Downstream can't put files there. Choose another folder."
    return ""


def _inside(path: Path, folder: Path) -> bool:
    a, b = (os.path.normcase(os.path.abspath(p)) for p in (path, folder))
    return a == b or a.startswith(b + os.sep) or b.startswith(a + os.sep)


def move(to: Path, check: bool = True) -> Path:
    """Copy the installed copy that's running to another folder, and have Windows know it there. Returns the program to
    start, which takes the old one away (see remove_old). Nothing changes if it can't be done."""
    if not is_installed_copy():
        raise InstallError("Only an installed copy can be moved.")
    old = root()
    if _same(old, to):
        raise InstallError("It's there already.")
    if _inside(to, old):
        raise InstallError("Choose a folder that isn't inside the old one.")
    problem = why_not(str(to))
    if problem:
        raise InstallError(problem)
    options = chosen()
    _lay_out(old / EXE, old / "_internal", to, check)
    try:
        use(to)
        apply(options)
    except InstallError:
        use(old)
        try:
            apply(options)
        except InstallError:
            log.exception("Going back to %s", old)
        use(None)
        remove_old(to)
        raise
    return program()


def remove_old(folder: Path, patience: float = 20.0) -> None:
    """Take away the parts of a copy that has moved (nothing else there), once it has closed."""
    if _same(folder, Path(sys.executable).parent) or not (folder / "_internal").is_dir():
        return
    until = time.monotonic() + patience
    while True:
        shutil.rmtree(folder / "_internal", ignore_errors=True)
        try:
            (folder / EXE).unlink(missing_ok=True)
        except OSError:
            pass
        if not (folder / "_internal").exists() and not (folder / EXE).exists():
            break
        if time.monotonic() > until:
            log.warning("Parts of the old copy are still in %s", folder)
            return
        time.sleep(0.5)
    for name in (NEW, OLD, UPDATE):
        _clear(folder / name, quiet=True)
    try:
        folder.rmdir()  # (only if it's empty)
    except OSError:
        pass


def _move(a: Path, b: Path, patience: float = 6.0) -> None:
    """Rename, waiting for an antivirus (or a copy that's still closing) to let go of it."""
    until = time.monotonic() + patience
    while True:
        try:
            os.replace(a, b)
            return
        except PermissionError:
            if time.monotonic() > until:
                raise
            time.sleep(0.3)


def _clear(folder: Path, quiet: bool = False) -> None:
    if not folder.exists():
        return
    shutil.rmtree(folder, ignore_errors=quiet)


def _starts(exe: Path) -> bool:
    """It can be run here, with all its parts (see --self-check in __main__)."""
    try:
        done = subprocess.run([str(exe), "--self-check"], env=clean_env(), timeout=90, stdin=subprocess.DEVNULL,
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, cwd=str(exe.parent))
    except (OSError, subprocess.TimeoutExpired):
        return False
    return done.returncode == 0


def clean_env() -> dict[str, str]:
    """For starting another copy: it's to unpack itself, not use this one's files."""
    return {**os.environ, "PYINSTALLER_RESET_ENVIRONMENT": "1"}


def start(exe: Path, *args: str) -> None:
    flags = (subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP) if winapi.IS_WINDOWS else 0
    try:
        subprocess.Popen([str(exe), *args], env=clean_env(), close_fds=True, creationflags=flags, cwd=str(exe.parent))
    except OSError as e:
        raise InstallError(f"Couldn't start {exe}: {e.strerror or e}") from None


def tidy(tries: int = 12) -> None:
    """Delete what installing or updating left behind (called as the installed copy starts: what put it there may
    still be closing)."""
    for _ in range(tries):
        left = [root() / name for name in (NEW, OLD, UPDATE) if (root() / name).exists()]
        if not left:
            return
        for folder in left:
            _clear(folder, quiet=True)
        time.sleep(1.0)


# --------------------------------------------------------------------------- the registry

# Everything is under here, for this account. (The variable is for trying it out, away from the real thing.)
_HIVE_PREFIX = "Software"


def _path(path: str) -> str:
    base = os.environ.get("DOWNSTREAM_TEST_REGISTRY") or _HIVE_PREFIX
    return base + "\\" + path


_UNINSTALL = r"Microsoft\Windows\CurrentVersion\Uninstall\Downstream"
_LINKS = rf"Classes\{SCHEME}"
_SFTP = r"Classes\sftp"
_HASH = r"Classes\*\shell\Downstream.Hash"


def _get_key(ext: str) -> str:
    return rf"Classes\SystemFileAssociations\{ext}\shell\Downstream.Get"


def _write(path: str, **values) -> None:
    """Set a key's values (default= for its unnamed one)."""
    import winreg

    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, _path(path), 0, winreg.KEY_WRITE) as key:
        for name, value in values.items():
            kind = winreg.REG_DWORD if isinstance(value, int) else winreg.REG_SZ
            winreg.SetValueEx(key, "" if name == "default" else name.replace("_", " "), 0, kind, value)


def _read(path: str, name: str = "") -> str:
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _path(path)) as key:
            value = winreg.QueryValueEx(key, name)[0]
    except OSError:
        return ""
    return value if isinstance(value, str) else str(value)


def _delete(path: str) -> None:
    """Delete a key of ours and what's in it."""
    import winreg

    full = _path(path)
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, full) as key:
            names = []
            while True:
                try:
                    names.append(winreg.EnumKey(key, len(names)))
                except OSError:
                    break
    except OSError:
        return
    for name in names:
        _delete(path + "\\" + name)
    try:
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, full)
    except OSError:
        pass


def _is_ours(path: str) -> bool:
    """That command starts the installed copy."""
    return _read(path + r"\command").lower().startswith(f'"{program()}"'.lower())


def has_links() -> bool:
    return winapi.IS_WINDOWS and _is_ours(_LINKS + r"\shell\open")


def has_sftp() -> bool:
    return winapi.IS_WINDOWS and _is_ours(_SFTP + r"\shell\open")


def has_menu() -> bool:
    return winapi.IS_WINDOWS and _is_ours(_HASH)


def set_links(on: bool, path: str = _LINKS, what: str = "URL:Downstream link") -> None:
    """downstream:// links open Downstream (which then asks: see parse_link)."""
    _delete(path)
    if on:
        exe = program()
        _write(path, default=what, URL_Protocol="")
        _write(path + r"\DefaultIcon", default=f'"{exe}",0')
        _write(path + r"\shell\open\command", default=f'"{exe}" --link "%1"')


def set_sftp(on: bool) -> None:
    """sftp:// links open Downstream too. (Another program's are only taken over, or given up, if they're ours.)"""
    if on or has_sftp():
        set_links(on, _SFTP, "URL:SFTP")


def set_menu(on: bool) -> None:
    """The options on Explorer's right-click menu."""
    exe = program()
    wanted = {_HASH: ("Check MD5 / SHA-256", "--hash")}
    wanted |= {_get_key(ext): ("Download with Downstream", "--links") for ext in LINK_FILES}
    for path, (text, option) in wanted.items():
        _delete(path)
        if on:
            _write(path, default=text, Icon=f'"{exe}",0')
            _write(path + r"\command", default=f'"{exe}" {option} "%1"')
    _tell_explorer()


def _tell_explorer() -> None:
    if winapi.IS_WINDOWS and not os.environ.get("DOWNSTREAM_TEST_REGISTRY"):
        ctypes.windll.shell32.SHChangeNotify(0x08000000, 0, None, None)  # SHCNE_ASSOCCHANGED


def register() -> None:
    """The entry in Settings > Apps."""
    to = root()
    size = sum(f.stat().st_size for f in to.rglob("*") if f.is_file()) // 1024
    _write(_UNINSTALL, DisplayName=APP_NAME, DisplayVersion=VERSION, Publisher=PUBLISHER,
           DisplayIcon=f"{program()},0", InstallLocation=str(to), UninstallString=f'"{program()}" --uninstall',
           QuietUninstallString=f'"{program()}" --uninstall --quiet', InstallDate=time.strftime("%Y%m%d"),
           EstimatedSize=min(size, 2 ** 31 - 1), NoModify=1, NoRepair=1,
           URLInfoAbout="https://github.com/Emmanuel-grams/downstream")


def set_icon(path: str) -> bool:
    """Its icon in Settings > Apps ("": the program's own). False if it has that one."""
    wanted = path or f"{program()},0"
    if _read(_UNINSTALL, "DisplayIcon") in (wanted, ""):
        return False
    _write(_UNINSTALL, DisplayIcon=wanted)
    return True


def set_startup(on: bool) -> None:
    """Start with Windows: the installed copy."""
    path = r"Microsoft\Windows\CurrentVersion\Run"
    import winreg

    if on:
        _write(path, **{APP_NAME: f'"{program()}" --minimized'})
    # Task Manager's Startup apps keeps its own on/off mark beside the entry: chosen here, it goes (on there as well).
    for key_path in ((r"Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run",) if on else
                     (path, r"Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run")):
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _path(key_path), 0, winreg.KEY_SET_VALUE) as key:
                winreg.DeleteValue(key, APP_NAME)
        except OSError:
            pass


def set_shortcut(place_: str, on: bool) -> None:
    """A shortcut to the installed copy (or none), whichever copy it started before."""
    if os.environ.get("DOWNSTREAM_TEST_REGISTRY"):
        return  # (trying it out leaves the real ones alone)
    path = shortcuts.shortcut_path(place_)
    if on:
        shortcuts.write_shortcut(path, str(program()), "", str(root()), str(program()), shortcuts.DESCRIPTION,
                                 shortcuts.APP_ID)
    elif path.exists():
        found = shortcuts.read_shortcut(path)
        if found and _same(Path(found[0]), program()):
            path.unlink()


# --------------------------------------------------------------------------- the whole of it

# What a new install adds to Windows, unless it's told otherwise. It starts with Windows, waiting in the notification area
# for the browser and the queue's schedules; Setup's window and Settings can turn that off. (An update keeps what was chosen.)
OPTIONS = {"start_menu": True, "desktop": False, "startup": True, "menu": True, "links": True, "sftp": False}


def install(options: dict[str, bool] | None = None, source: Path | None = None, check: bool = True,
            to: Path | None = None) -> Path:
    """Install what this copy carries (or put it over the version there), in that folder if one is given: the one it
    was in before is then emptied. Returns the program to start."""
    if not winapi.IS_WINDOWS:
        raise InstallError("Installing is only for Windows.")
    source = source or carried()
    if source is None:
        raise InstallError("Only Downstream-Setup.exe can install it.")
    before = root()
    to = to or before
    place(source, to, check)
    use(to)
    apply({**OPTIONS, **(options or {})})
    if not _same(before, to):
        remove_old(before)
    return program()


def apply(options: dict[str, bool]) -> None:
    """Put the chosen options in Windows."""
    try:
        register()
        for name, value in options.items():
            if name in ("start_menu", "desktop"):
                set_shortcut(name, value)
            elif name == "startup":
                set_startup(value)
            elif name == "menu":
                set_menu(value)
            elif name == "links":
                set_links(value)
            elif name == "sftp":
                set_sftp(value)
    except OSError as e:
        raise InstallError(f"Downstream is there, but Windows couldn't be told about all of it: {e.strerror or e}") from None


def chosen() -> dict[str, bool]:
    """The options as they are now."""
    def shortcut(place_: str) -> bool:
        try:
            found = shortcuts.read_shortcut(shortcuts.shortcut_path(place_))
        except OSError:
            return False
        return bool(found) and _same(Path(found[0]), program())

    run = _read(r"Microsoft\Windows\CurrentVersion\Run", APP_NAME)
    return {"start_menu": shortcut("start_menu"), "desktop": shortcut("desktop"),
            "startup": run.lower().startswith(f'"{program()}"'.lower()), "menu": has_menu(), "links": has_links(),
            "sftp": has_sftp()}


def update_from(new: Path) -> None:
    """A newer Setup has been downloaded (its signature checked): start it to lay itself out over the installed copy
    once this one has quit, or to install one where none is (for a copy that isn't installed). The caller then quits."""
    folder = root() / UPDATE
    try:
        _clear(folder)
        folder.mkdir(parents=True)
        os.replace(new, folder / EXE)
    except OSError as e:
        raise InstallError(f"Couldn't get the update ready: {e.strerror or e}") from None
    start(folder / EXE, "--install-update", "--at", str(root()), "--after-update", str(os.getpid()), "--updated-from",
          VERSION)


def finish_update() -> Path:
    """In the new version, run by update_from: take the old one's place."""
    source = carried()
    if source is None:
        raise InstallError("It isn't a Setup program.")
    first = installed_version() is None  # (none was installed: the update of a copy that isn't, installed now)
    place(source, root())
    try:
        if first:
            apply(OPTIONS)
            return program()
        register()
        for name, value in chosen().items():  # (what they say may have changed since)
            if value and name in ("menu", "links", "sftp"):
                {"menu": set_menu, "links": set_links, "sftp": set_sftp}[name](True)
    except (OSError, InstallError):
        log.exception("Updating what Windows knows")
    return program()


def uninstall(data: Path | None = None) -> None:
    """Take everything away again. Files in use (this program's own) go a moment after it has quit. data: the folder
    with the settings and the list, to delete too."""
    for name in ("start_menu", "desktop"):
        try:
            set_shortcut(name, False)
        except OSError:
            pass
    if chosen()["startup"]:
        set_startup(False)
    if has_menu():
        set_menu(False)
    if has_links():
        set_links(False)
    set_sftp(False)
    _delete(_UNINSTALL)
    if data is not None and (data / "settings.json").is_file():
        shutil.rmtree(data, ignore_errors=True)
    for name in (NEW, OLD, UPDATE):
        _clear(root() / name, quiet=True)
    _remove_later(root())


def _remove_later(folder: Path) -> None:
    """Delete the copy's own parts (never anything else in there, and the folder only if it's then empty) once
    nothing uses them: for up to a minute, by Windows' command prompt, since a program can't delete itself."""
    quoted = str(folder)
    if any(c in quoted for c in '"%^&|<>!\r\n'):
        return  # (not a name to hand to the command prompt)
    once = (f'rd /s /q "{quoted}\\_internal" 2>nul & del /f /q "{quoted}\\{EXE}" 2>nul & rd "{quoted}" 2>nul')
    command = (f'for /l %i in (1,1,40) do @({once} & if not exist "{quoted}\\{EXE}" if not exist "{quoted}\\_internal" '
               'exit) & ping -n 2 127.0.0.1 >nul')
    comspec = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "cmd.exe")
    subprocess.Popen(f'"{comspec}" /d /s /c "{command}"', creationflags=subprocess.CREATE_NO_WINDOW,
                     cwd=os.environ.get("TEMP") or None, close_fds=True, env=clean_env())


# --------------------------------------------------------------------------- what's handed to it

_SCHEMES = ("http://", "https://", "ftp://", "ftps://", "sftp://")


def parse_link(link: str) -> str:
    """The address in a downstream://add?url=… link, "" if it isn't a good one. (Any web page can offer such a link:
    Downstream then shows its Add window, and starts nothing by itself.)"""
    if len(link) > 12000 or any(ord(c) < 32 or ord(c) == 127 for c in link):
        return ""
    try:
        parts = urllib.parse.urlsplit(link)
        query = urllib.parse.parse_qs(parts.query, max_num_fields=4)
    except ValueError:
        return ""
    if parts.scheme.lower() == "sftp":  # (a link of its own kind, where Downstream opens those)
        return link if parts.hostname and parts.path.strip("/") and len(link) <= 8000 and " " not in link else ""
    if parts.scheme.lower() != SCHEME or (parts.netloc.lower() or parts.path.strip("/").lower()) != "add":
        return ""
    url = (query.get("url") or [""])[0].strip()
    if not url.lower().startswith(_SCHEMES) or len(url) > 8000 or any(c.isspace() or ord(c) < 33 for c in url):
        return ""
    return url


def links_in(path: str) -> str:
    """The links in a file from Explorer, one per line ("" if there are none)."""
    try:
        if os.path.getsize(path) > 4 * 1024 ** 2:
            return ""
        raw = Path(path).read_bytes()
    except OSError:
        return ""
    text = raw.decode("utf-16" if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig", errors="replace")
    if path.lower().endswith(".url"):
        found = re.findall(r"(?mi)^URL=(\S+)\s*$", text)
    else:
        found = [u.rstrip(".,;:!?)]}") for u in re.findall(r"(?:https?|ftps?|sftp)://[^\s<>\"']+", text, re.I)]
    return "\n".join(dict.fromkeys(u for u in found if u.lower().startswith(_SCHEMES)))
