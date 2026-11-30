"""Making a release: sign Downstream.exe for the update check, and publish it on GitHub.

    python -m tools.release keygen                  once: make the release key; prints the public half,
                                                    which goes in downstream/updates.py (PUBLIC_KEY)
    python -m tools.release sign [exe]              write Downstream-update.json beside the exe
    python -m tools.release publish [--notes-file F]
                                                    create the GitHub release v<VERSION> with both files
    python -m tools.release backup FILE             write the key, unencrypted, to FILE (for safe keeping)
    python -m tools.release restore FILE            take the key back from a backup, on this PC and account

The key never goes near the project: it's kept in %LOCALAPPDATA%\\Downstream release\\update-signing.key,
encrypted for this Windows user. Keep a backup somewhere safe (a password manager, a USB stick). Without
the key no update can be signed, and copies already out there would need one update by hand, to a version
that trusts a new key.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from downstream import VERSION, ed25519, updates, winapi  # noqa: E402

KEY_FILE = Path(os.environ.get("DOWNSTREAM_SIGNING_KEY") or
                Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "Downstream release" / "update-signing.key")
DIST = ROOT / "dist"


class Problem(Exception):
    pass


def load_key() -> bytes:
    try:
        text = KEY_FILE.read_text(encoding="ascii").strip()
    except FileNotFoundError:
        raise Problem(f"No release key at {KEY_FILE}: make one with  python -m tools.release keygen") from None
    secret = bytes.fromhex(winapi.unprotect_secret(text))
    if len(secret) != 32:
        raise Problem(f"{KEY_FILE} can't be read (on another PC or Windows account, it can't be decrypted).")
    return secret


def keygen() -> None:
    if KEY_FILE.exists():
        raise Problem(f"There's already a release key at {KEY_FILE}. Delete it first if you mean to replace it "
                      "(copies of Downstream that trust it would then need one update by hand).")
    secret = ed25519.new_secret()
    KEY_FILE.parent.mkdir(parents=True, exist_ok=True)
    KEY_FILE.write_text(winapi.protect_secret(secret.hex()), encoding="ascii")
    print(f"Made the release key: {KEY_FILE}")
    print(f"Its public half, for PUBLIC_KEY in downstream/updates.py:\n{ed25519.public_key(secret).hex()}")


def sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def sign(exe: Path) -> Path:
    if not exe.is_file():
        raise Problem(f"No {exe}: build it first.")
    found = winapi.file_version(str(exe))
    if found is not None and found != updates.parse_version(VERSION):
        raise Problem(f"{exe.name} is version {'.'.join(map(str, found))}, but the source says {VERSION}: "
                      "build it again.")
    secret = load_key()
    if ed25519.public_key(secret) != updates.PUBLIC_KEY:
        raise Problem("This release key isn't the one in downstream/updates.py (PUBLIC_KEY).")
    manifest = updates.make_manifest(secret, VERSION, exe.stat().st_size, sha256_of(exe))
    updates.check_manifest(manifest, VERSION)  # as Downstream will check it
    out = exe.with_name(updates.MANIFEST)
    out.write_text(json.dumps(manifest, indent=1) + "\n", encoding="utf-8")
    print(f"Signed {exe.name} {VERSION} ({manifest['size']:,} bytes, SHA-256 {manifest['sha256']}): {out}")
    return out


def gh() -> str:
    found = shutil.which("gh") or r"C:\Program Files\GitHub CLI\gh.exe"
    if not Path(found).exists():
        raise Problem("The GitHub CLI (gh) isn't installed.")
    return found


def publish(exe: Path, notes_file: Path | None) -> None:
    manifest_path = exe.with_name(updates.MANIFEST)
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise Problem(f"Sign it first: python -m tools.release sign") from None
    size, digest = updates.check_manifest(manifest, VERSION)
    if exe.stat().st_size != size or sha256_of(exe) != digest:
        raise Problem(f"{exe.name} has changed since it was signed: sign it again.")
    command = [gh(), "release", "create", f"v{VERSION}", str(exe), str(manifest_path), "--repo", updates.REPO,
               "--title", f"Downstream {VERSION}"]
    command += ["--notes-file", str(notes_file)] if notes_file else ["--notes", ""]
    subprocess.run(command, check=True)


def backup(target: Path) -> None:
    if target.exists():
        raise Problem(f"{target} is already there.")
    target.write_text(load_key().hex() + "\n", encoding="ascii")
    print(f"Wrote the release key to {target}. It isn't encrypted: keep it somewhere only you can reach.")


def restore(source: Path) -> None:
    try:
        secret = bytes.fromhex(source.read_text(encoding="ascii").strip())
    except (OSError, ValueError) as e:
        raise Problem(f"{source} can't be read as a release key ({e}).") from None
    if len(secret) != 32 or ed25519.public_key(secret) != updates.PUBLIC_KEY:
        raise Problem(f"{source} isn't the key in downstream/updates.py (PUBLIC_KEY).")
    if KEY_FILE.exists():
        raise Problem(f"There's already a release key at {KEY_FILE}.")
    KEY_FILE.parent.mkdir(parents=True, exist_ok=True)
    KEY_FILE.write_text(winapi.protect_secret(secret.hex()), encoding="ascii")
    print(f"Restored the release key: {KEY_FILE}. Keep {source} somewhere only you can reach.")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="python -m tools.release", description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("keygen")
    p = sub.add_parser("sign")
    p.add_argument("exe", nargs="?", type=Path, default=DIST / updates.EXE)
    p = sub.add_parser("publish")
    p.add_argument("exe", nargs="?", type=Path, default=DIST / updates.EXE)
    p.add_argument("--notes-file", type=Path)
    for name in ("backup", "restore"):
        p = sub.add_parser(name)
        p.add_argument("file", type=Path)
    args = parser.parse_args(argv)
    try:
        if args.command == "keygen":
            keygen()
        elif args.command == "sign":
            sign(args.exe)
        elif args.command == "publish":
            publish(args.exe, args.notes_file)
        else:
            (backup if args.command == "backup" else restore)(args.file)
    except (Problem, updates.UpdateError) as e:
        print(e, file=sys.stderr)
        return 1
    except subprocess.CalledProcessError as e:
        return e.returncode or 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
