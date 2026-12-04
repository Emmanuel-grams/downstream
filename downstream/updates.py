"""Updates: new versions of Downstream come from its GitHub releases.

A release carries Downstream.exe and Downstream-update.json, which says the version, the exe's size and
SHA-256, signed with Downstream's release key (Ed25519, see tools/release.py). An update is installed only
if that signature checks out against the public key below, and the exe matches it byte for byte: so an
update can't come from anyone else, even someone who got into the GitHub account, or be an older
version passed off as new.

Installing: the running exe is renamed to Downstream.exe.old (Windows allows that), the new one takes its
place, and it's started with --after-update; it waits for this copy to quit, then carries on as usual and
deletes the old file. A copy that can't take the new version's place that way (the installed one, one running from
the source code, a portable one in a folder it can't change) gets the release's Downstream-Setup.exe instead, signed
the same way, which updates the installed copy (or installs one for this Windows account) and starts it.
"""

from __future__ import annotations

import base64
import dataclasses
import hashlib
import json
import logging
import os
import re
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from . import APP_NAME, VERSION, ed25519
from . import install as installed
from . import winapi
from .engine.errors import DownloadError
from .engine.http import TransportOptions, open_stream

log = logging.getLogger(__name__)

REPO = "Emmanuel-grams/downstream"
# The release key's public half (tools/release.py keeps the secret half, on the releaser's PC only).
PUBLIC_KEY = bytes.fromhex("ed5c0f08e153eb7756310b2b787ce2278aac58ababd33716b1ef2368cf26644f")
API = "https://api.github.com/repos/{repo}/releases/latest"
PAGE = "https://github.com/{repo}/releases/latest"
EXE = "Downstream.exe"  # the portable copy
SETUP = "Downstream-Setup.exe"  # what installs it, and updates an installed copy
MANIFESTS = {EXE: "Downstream-update.json", SETUP: "Downstream-Setup-update.json"}  # each one's signed description
CHECK_EVERY = 24 * 3600  # seconds between automatic checks
MAX_JSON = 1024 * 1024
MAX_EXE = 300 * 1024 * 1024
CHUNK = 256 * 1024
QUIT_PATIENCE = 20.0  # seconds the old copy has to quit (saving takes at most about 8)


class UpdateError(Exception):
    """Something to tell the person, in a sentence."""


@dataclass
class Release:
    version: str
    page: str
    notes: str
    published: str  # ISO date and time, from GitHub
    exe_url: str = ""
    exe_size: int = 0
    manifest_url: str = ""
    file: str = EXE

    @property
    def is_newer(self) -> bool:
        return is_newer(self.version, VERSION)


# --------------------------------------------------------------------------- versions

def parse_version(text: str) -> tuple[int, ...] | None:
    m = re.fullmatch(r"\s*v?(\d{1,6}(?:\.\d{1,6}){0,3})\s*", text or "")
    if not m:
        return None
    parts = tuple(int(p) for p in m.group(1).split("."))
    return parts + (0,) * (4 - len(parts))


def is_newer(candidate: str, current: str) -> bool:
    new, old = parse_version(candidate), parse_version(current)
    return new is not None and old is not None and new > old


def page_url(repo: str = "") -> str:
    return PAGE.format(repo=repo or REPO)


# --------------------------------------------------------------------------- the signed description

def signed_text(version: str, size: int, sha256: str, file: str = EXE) -> bytes:
    """What the release key signs: exactly these lines, so nothing else in the file counts."""
    return f"{APP_NAME} update\nversion {version}\nfile {file}\nsize {size}\nsha256 {sha256.lower()}\n".encode()


def make_manifest(secret: bytes, version: str, size: int, sha256: str, file: str = EXE) -> dict:
    signature = ed25519.sign(secret, signed_text(version, size, sha256, file))
    return {"version": version, "file": file, "size": size, "sha256": sha256.lower(),
            "signature": base64.b64encode(signature).decode("ascii")}


def check_manifest(manifest, release_version: str, public: bytes | None = None, file: str = EXE) -> tuple[int, str]:
    """The exe's size and SHA-256, once the manifest's signature is shown to be the release key's."""
    if not isinstance(manifest, dict):
        raise UpdateError("The update's description can't be read.")
    version, size, digest = manifest.get("version"), manifest.get("size"), manifest.get("sha256")
    if (not isinstance(version, str) or not isinstance(size, int) or isinstance(size, bool)
            or not isinstance(digest, str) or not re.fullmatch(r"[0-9a-fA-F]{64}", digest)
            or manifest.get("file") != file or not 0 < size <= MAX_EXE):
        raise UpdateError("The update's description can't be read.")
    try:
        signature = base64.b64decode(manifest.get("signature") or "", validate=True)
    except (ValueError, TypeError):
        signature = b""
    if not ed25519.verify(public or PUBLIC_KEY, signed_text(version, size, digest, file), signature):
        raise UpdateError("The update isn't signed with Downstream's release key, so it wasn't installed.")
    if parse_version(version) != parse_version(release_version):
        raise UpdateError(f"The update is signed as version {version}, but the release says {release_version}.")
    return size, digest.lower()


# --------------------------------------------------------------------------- talking to GitHub

def options(base: TransportOptions | None = None) -> TransportOptions:
    """The same way out as downloads, but certificates always checked."""
    base = base or TransportOptions()
    return dataclasses.replace(base, timeout=min(base.timeout, 30.0), verify_tls=True, guard_local=True,
                               public_only=False)


def _headers(accept: str) -> dict[str, str]:
    return {"User-Agent": f"{APP_NAME}/{VERSION}", "Accept": accept}


def _fetch(url: str, opts: TransportOptions, limit: int, accept: str) -> bytes:
    stream = open_stream(url, _headers(accept), opts)
    try:
        data = bytearray()
        while True:
            piece = stream.read(CHUNK)
            if not piece:
                return bytes(data)
            data += piece
            if len(data) > limit:
                raise UpdateError("GitHub's answer was far too long.")
    finally:
        stream.close()


def replaces_itself() -> bool:
    """This is the portable Downstream.exe, in a folder it can change: the new version takes its place."""
    exe = running_exe()
    return exe is not None and not installed.is_installed_copy() and os.access(exe.parent, os.W_OK)


def wanted_file() -> str:
    """Which of a release's files this copy updates from: the portable exe, for a portable copy that can take its
    place; otherwise Setup, which updates the installed copy, or installs one for this Windows account."""
    return EXE if replaces_itself() else SETUP


def download_folder() -> Path:
    """Where the update goes while it's downloaded and checked: beside the portable exe, or in the installed copy's
    folder (made, if Setup is to install one there)."""
    if replaces_itself():
        return running_exe().parent
    folder = installed.root()
    try:
        folder.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        raise UpdateError(f"Couldn't make the folder to install it in: {e.strerror or e}") from None
    return folder


def latest(opts: TransportOptions, repo: str = "", api: str = "") -> Release:
    """The newest published release (not drafts or pre-releases)."""
    url = api or API.format(repo=repo or REPO)
    try:
        body = _fetch(url, opts, MAX_JSON, "application/vnd.github+json")
    except DownloadError as e:
        status = getattr(e, "status", None)
        if status == 404:
            raise UpdateError("No release has been published yet.") from None
        if status in (403, 429):
            raise UpdateError("GitHub is limiting checks from this network for now. Try again in an hour.") from None
        raise UpdateError(f"Couldn't reach GitHub: {e}") from None
    try:
        data = json.loads(body.decode("utf-8"))
        version = parse_version(data["tag_name"]) and data["tag_name"].strip().lstrip("v")
        assets = {a["name"]: a for a in data.get("assets") or [] if isinstance(a, dict) and "name" in a}
    except (ValueError, KeyError, TypeError, AttributeError):
        raise UpdateError("GitHub's answer can't be read.") from None
    if not version:
        raise UpdateError(f"The latest release's tag ({data.get('tag_name')!r}) isn't a version number.")
    file = wanted_file()
    exe, manifest = assets.get(file) or {}, assets.get(MANIFESTS[file]) or {}
    return Release(version=version, page=str(data.get("html_url") or page_url(repo)),
                   notes=str(data.get("body") or "").strip(), published=str(data.get("published_at") or ""),
                   exe_url=str(exe.get("browser_download_url") or ""),
                   exe_size=exe.get("size") if isinstance(exe.get("size"), int) else 0,
                   manifest_url=str(manifest.get("browser_download_url") or ""), file=file)


def download(release: Release, folder: Path, opts: TransportOptions, progress=None,
             stop: threading.Event | None = None, public: bytes | None = None) -> Path:
    """Fetch and check the release's file. Returns its path (Downstream.exe.new in folder, say)."""
    if not release.exe_url or not release.manifest_url:
        raise UpdateError(f"Version {release.version} has no signed {release.file} to install. Get it from the release page.")
    if release.file == SETUP and not installed.is_installed_copy():  # (Setup would put it over the installed copy)
        there = installed.installed_version()
        if there and there >= (parse_version(release.version) or ()):
            raise UpdateError(f"{APP_NAME} {installed.version_text(there)} is installed already: start that copy.")
    try:
        manifest = json.loads(_fetch(release.manifest_url, opts, 64 * 1024, "application/octet-stream"))
    except DownloadError as e:
        raise UpdateError(f"Couldn't download the update: {e}") from None
    except ValueError:
        raise UpdateError("The update's description can't be read.") from None
    size, digest = check_manifest(manifest, release.version, public, release.file)
    if release.exe_size and release.exe_size != size:
        raise UpdateError("The update on GitHub isn't the size its signature says.")
    part = folder / (release.file + ".download")
    done = folder / (release.file + ".new")
    sha = hashlib.sha256()
    got = 0
    try:
        stream = open_stream(release.exe_url, _headers("application/octet-stream"), opts)
        try:
            with open(part, "wb") as f:
                while True:
                    if stop is not None and stop.is_set():
                        raise UpdateError("Stopped.")
                    piece = stream.read(CHUNK)
                    if not piece:
                        break
                    got += len(piece)
                    if got > size:
                        raise UpdateError("The update is bigger than its signature says.")
                    sha.update(piece)
                    f.write(piece)
                    if progress is not None:
                        progress(got, size)
                f.flush()
                os.fsync(f.fileno())
        finally:
            stream.close()
        if got != size:
            raise UpdateError("The update's download was cut short. Try again.")
        if sha.hexdigest() != digest:
            raise UpdateError("The downloaded update doesn't match its signature, so it wasn't installed.")
        found = winapi.file_version(str(part))
        if winapi.IS_WINDOWS and found is not None and found != parse_version(release.version):
            raise UpdateError("The update's file is a different version from the one it's signed as.")
        os.replace(part, done)
    except DownloadError as e:
        _remove(part)
        raise UpdateError(f"Couldn't download the update: {e}") from None
    except OSError as e:
        _remove(part)
        raise UpdateError(f"Couldn't save the update: {e.strerror or e}") from None
    except BaseException:
        _remove(part)
        raise
    return done


# --------------------------------------------------------------------------- installing

def running_exe() -> Path | None:
    """This copy's Downstream.exe, if it runs as one (not from the source code)."""
    return Path(sys.executable) if getattr(sys, "frozen", False) else None


def can_install() -> bool:
    """Whether this copy can get the new version itself (on Windows, any can: see wanted_file)."""
    return winapi.IS_WINDOWS or replaces_itself()


def install(new: Path, exe: Path | None = None, launch=True) -> None:
    """Put the downloaded exe in place of this one and start it; or start the downloaded Setup, to update the
    installed copy (or install one) once this one has quit, and start that. The caller then quits."""
    if exe is None and not replaces_itself():
        if not winapi.IS_WINDOWS:
            raise UpdateError("Downstream is running from its source code: get the update with git pull.")
        try:
            installed.update_from(new)
        except installed.InstallError as e:
            raise UpdateError(str(e)) from None
        return
    exe = exe or running_exe()
    if exe is None:
        raise UpdateError("Downstream is running from its source code: get the update with git pull.")
    old = exe.with_name(exe.name + ".old")
    _remove(old)
    try:
        os.replace(exe, old)  # a running program's file can be renamed, not overwritten
    except OSError as e:
        raise UpdateError(f"Couldn't replace {exe.name}: {e.strerror or e}") from None
    try:
        os.replace(new, exe)
    except OSError as e:
        os.replace(old, exe)
        raise UpdateError(f"Couldn't put the update in place: {e.strerror or e}") from None
    if not launch:
        return
    env = dict(os.environ)
    env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"  # a new, separate copy, not a child of this one
    flags = (subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP) if winapi.IS_WINDOWS else 0
    try:
        subprocess.Popen([str(exe), "--after-update", str(os.getpid()), "--updated-from", VERSION], env=env,
                         close_fds=True, creationflags=flags, cwd=str(exe.parent))
    except OSError as e:
        try:  # put this version back, so Downstream still starts next time
            os.replace(exe, new)
            os.replace(old, exe)
        except OSError:
            pass
        raise UpdateError(f"Couldn't start the new version: {e.strerror or e}") from None
    log.info("Installed the update; started %s", exe)


def after_update(pid: int, patience: float = QUIT_PATIENCE) -> None:
    """In the new copy, started by install(): let the old one finish quitting first. One that's stuck (1.20.0 could
    be, with Settings open) has saved everything by then, so it's ended rather than left running beside this one."""
    if winapi.wait_for_process(pid, patience):
        return
    path = winapi.process_path(pid) or ""
    if not is_old_copy(path, running_exe()):
        log.warning("Process %d hadn't quit after %.0f seconds, and isn't a copy of Downstream", pid, patience)
        return
    log.warning("The previous copy (process %d) hadn't quit after %.0f seconds: ending it", pid, patience)
    winapi.end_process(pid)
    winapi.wait_for_process(pid, 5.0)


def is_old_copy(path: str, exe: Path | None) -> bool:
    """Whether a running program is the copy an update replaced: the same file, or that file renamed to .old."""
    if exe is None or not path:
        return False
    old = os.path.normcase(os.path.abspath(path))
    return old in (os.path.normcase(str(exe)), os.path.normcase(str(exe) + ".old"),
                   os.path.normcase(os.path.abspath(installed.program())))


def tidy(exe: Path | None = None, tries: int = 10) -> threading.Thread | None:
    """Delete what an update leaves next to the exe. The old copy may still be closing: try for a while."""
    exe = exe or running_exe()
    if exe is None:
        return None

    def work():
        for name in (exe.name + ".download", exe.name + ".new", SETUP + ".download", SETUP + ".new"):
            _remove(exe.with_name(name))
        old = exe.with_name(exe.name + ".old")
        for _ in range(tries):
            if not old.exists() or _remove(old):
                return
            time.sleep(1.0)

    thread = threading.Thread(target=work, daemon=True, name="ds-update-tidy")
    thread.start()
    return thread


def _remove(path: Path) -> bool:
    try:
        path.unlink()
        return True
    except FileNotFoundError:
        return True
    except OSError:
        return False


# --------------------------------------------------------------------------- the daily check

def check_due(settings, now: float | None = None) -> bool:
    """Whether to look for an update now, on its own: once a day, from the exe only."""
    if not settings.check_updates or running_exe() is None:
        return False
    now = time.time() if now is None else now
    return not 0 <= now - settings.update_checked < CHECK_EVERY


def notes_preview(notes: str, limit: int = 600) -> str:
    """A release's notes as plain lines, for the window: Markdown's marks taken off, and cut short."""
    lines = []
    for line in notes.replace("\r\n", "\n").split("\n"):
        line = re.sub(r"^#+\s*", "", line.strip())
        line = re.sub(r"^[-*]\s+", "• ", line)
        line = re.sub(r"\*\*(.+?)\*\*|__(.+?)__", lambda m: m.group(1) or m.group(2), line)
        line = re.sub(r"`([^`]*)`", r"\1", line)
        line = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", line)
        if line or (lines and lines[-1]):
            lines.append(line)
    text = "\n".join(lines).strip()
    return text if len(text) <= limit else text[:limit].rsplit(" ", 1)[0] + "…"
