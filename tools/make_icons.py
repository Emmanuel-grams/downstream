"""Draw Downstream's icon: assets/downstream.ico (the .exe, shortcuts and tray) and the browser extension's PNGs.

Pure Python, no image libraries:  python tools/make_icons.py

The drawing itself is downstream/ui/logo.py, which the window uses too. Every size is drawn for that size, with the
shaft on whole pixels, rather than scaled; 16 and 20 have thicker shapes and no shadows.
"""

from __future__ import annotations

import struct
import sys
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from downstream.ui import logo  # noqa: E402

# What Windows asks for at each scale (Microsoft's list for app icons, and 128 for large folder views).
SIZES = [16, 20, 24, 30, 32, 36, 40, 48, 60, 64, 72, 80, 96, 128, 256]


def png(size: int) -> bytes:
    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    rows = b"".join(b"\0" + bytes(row) for row in logo.rgba_rows(size, samples=3 if size <= 64 else 2))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(rows, 9)) + chunk(b"IEND", b""))


def ico(sizes: list[int]) -> bytes:
    """An .ico holding one PNG per size (supported by Windows Vista and later)."""
    images = [png(s) for s in sizes]
    header = struct.pack("<HHH", 0, 1, len(images))
    offset = len(header) + 16 * len(images)
    entries = b""
    for size, data in zip(sizes, images):
        dim = 0 if size >= 256 else size  # 0 means 256
        entries += struct.pack("<BBBBHHII", dim, dim, 0, 0, 1, 32, len(data), offset)
        offset += len(data)
    return header + entries + b"".join(images)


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
