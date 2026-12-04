"""Downstream's licence, and the notices of what the program files carry with them (Python and the libraries in it, and
the EG Tessel typeface).

Downstream is free software: you can share it and change it under the terms of the GNU General Public License, version 3, as
published by the Free Software Foundation. It comes with no warranty. The licence is in the LICENSE file, and on the About page.
EG Tessel, Modernized's type, is free under the SIL Open Font License 1.1 (downstream/fonts/OFL.txt).
"""

from __future__ import annotations

import sys
from pathlib import Path

SPDX = "GPL-3.0-only"
NAME = "GNU General Public License, version 3"
COPYRIGHT = "Copyright © 2026 Emmanuel-grams"
URL = "https://github.com/Emmanuel-grams/downstream/blob/main/LICENSE"
OFL_URL = "https://openfontlicense.org"


def _bundled() -> Path | None:
    """Where the program files keep what they carry (None when it runs from the source)."""
    return Path(getattr(sys, "_MEIPASS", "")) if getattr(sys, "frozen", False) else None


def own() -> str:
    """The GPL's text."""
    place = _bundled() or Path(__file__).resolve().parent.parent
    return _read(place / "LICENSE")


def python() -> str:
    """Python's licence and those of the libraries Windows' Python carries (OpenSSL, Tcl/Tk, libffi, bzip2 and others)."""
    bundled = _bundled()
    return _read(bundled / "licenses" / "python" / "LICENSE.txt" if bundled else Path(sys.base_prefix) / "LICENSE.txt")


def typeface() -> str:
    """EG Tessel's copyright and licence, the SIL Open Font License 1.1."""
    bundled = _bundled()
    return _read((bundled / "downstream" if bundled else Path(__file__).resolve().parent) / "fonts" / "OFL.txt")


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        if path.name == "LICENSE":
            return f"It isn't in this copy. It's at {URL}"
        if path.name == "OFL.txt":
            return f"It isn't in this copy. It's at {OFL_URL}"
        return "It isn't in this copy."
