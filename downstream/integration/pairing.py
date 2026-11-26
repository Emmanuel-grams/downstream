"""Pairing between the app and its browser extension.

Downstream makes a random key once and writes it into its own copy of the extension (key.js).

- Before sending anything private, the extension asks the app to prove it knows the key
  (an HMAC of a fresh random challenge), so another program sitting on the port learns nothing.
- The app accepts downloads only from requests that carry the key, so other programs, other
  Windows users' sessions and other extensions can't add downloads.

Malware running as you could read the key, but such malware can already do anything you can.
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import re
import secrets
import sys
from pathlib import Path

log = logging.getLogger(__name__)

KEY_HEADER = "X-Downstream-Key"
_KEY_RE = re.compile(r"^[0-9a-f]{64}$")
NONCE_RE = re.compile(r"^[0-9a-f]{16,128}$")


def load_or_create_key(home: Path) -> str:
    path = Path(home) / "pairing.key"
    try:
        key = path.read_text(encoding="ascii").strip()
        if _KEY_RE.match(key):
            return key
    except (OSError, UnicodeDecodeError):
        pass
    key = secrets.token_hex(32)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(key, encoding="ascii")
    tmp.replace(path)
    return key


def proof(key: str, nonce: str) -> str:
    return hmac.new(bytes.fromhex(key), b"downstream-ping:" + nonce.encode("ascii"), hashlib.sha256).hexdigest()


def key_matches(key: str, offered: str | None) -> bool:
    return bool(key) and hmac.compare_digest(key.encode(), (offered or "").encode())


def extension_source() -> Path:
    if getattr(sys, "frozen", False):
        return Path(getattr(sys, "_MEIPASS", "")) / "browser_extension"
    return Path(__file__).resolve().parent.parent.parent / "browser_extension"


def prepare_extension(home: Path, key: str) -> Path:
    """Keep Downstream's own copy of the extension, with its key, in <data folder>\\browser_extension.

    Browsers load an unpacked extension from its folder every time they start, so this copy must
    last (the .exe unpacks to a temporary folder) and must hold the key. Files that differ from
    Downstream's own are put back each time Downstream starts.
    """
    source = extension_source()
    target = Path(home) / "browser_extension"
    try:
        for src in source.rglob("*"):
            if src.is_file():
                _write_if_different(target / src.relative_to(source), src.read_bytes())
        _write_if_different(target / "key.js", (
            "// Written by Downstream: pairs this extension with the Downstream on this PC. Keep it private.\n"
            f'self.DS_KEY = "{key}";\n').encode("ascii"))
    except OSError as e:
        log.warning("Could not prepare the browser extension in %s: %s", target, e)
    return target


def _write_if_different(path: Path, data: bytes) -> None:
    if path.exists() and path.read_bytes() == data:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
