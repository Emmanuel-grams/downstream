"""Draw Downstream's icon: assets/downstream.ico (the .exe, shortcuts and tray) and the browser extension's PNGs.

Pure Python, no image libraries:  python tools/make_icons.py

The drawing itself is downstream/ui/logo.py, which the window uses too. Every size is drawn for that size rather than
scaled: below 48 pixels its parts are thicker and on whole pixels, and below 32 there are no bevels, shadows or glow.
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from downstream.ui import logo  # noqa: E402

# What Windows asks for at each scale (Microsoft's list for app icons, and 128 for large folder views).
SIZES = [16, 20, 24, 30, 32, 36, 40, 48, 60, 64, 72, 80, 96, 128, 256]


def samples(size: int) -> int:
    return 3 if size <= 64 else 2


def png(size: int) -> bytes:
    return logo.png(size, samples(size))


def ico(sizes: list[int]) -> bytes:
    return logo.ico(sizes, samples=samples)


def main() -> None:
    assets = ROOT / "assets"
    assets.mkdir(exist_ok=True)
    (assets / "downstream.ico").write_bytes(ico(SIZES))
    icons = ROOT / "browser_extension" / "icons"
    icons.mkdir(parents=True, exist_ok=True)
    for size in (16, 32, 48, 128):
        (icons / f"icon{size}.png").write_bytes(png(size))
    print("wrote assets/downstream.ico and browser_extension/icons/*.png")


if __name__ == "__main__":
    main()
