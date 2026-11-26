"""Draw Downstream's icon: assets/downstream.ico (for the .exe) and the browser extension's PNGs.

Pure Python, no image libraries:  python tools/make_icons.py
"""

from __future__ import annotations

import struct
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ACCENT = (0x4C, 0x8D, 0xFF)


def _inside_rounded_square(x: float, y: float, s: float, r: float) -> bool:
    dx = max(r - x, x - (s - r), 0)
    dy = max(r - y, y - (s - r), 0)
    return 0 <= x <= s and 0 <= y <= s and dx * dx + dy * dy <= r * r


def _pixel(x: float, y: float, s: float):
    """Rounded accent square with a white down arrow over a tray line (same shape as the window icon)."""
    if not _inside_rounded_square(x, y, s, s * 0.22):
        return None
    u, v = x / s, y / s
    shaft = 0.44 <= u <= 0.56 and 0.18 <= v <= 0.55
    head = 0.40 <= v <= 0.68 and abs(u - 0.5) <= (0.68 - v) * 1.05
    tray = 0.74 <= v <= 0.84 and 0.24 <= u <= 0.76
    return (255, 255, 255) if (shaft or head or tray) else ACCENT


def _rgba_rows(size: int, n: int = 4) -> bytes:
    rows = bytearray()
    for y in range(size):
        rows.append(0)  # PNG filter type: none
        for x in range(size):
            r = g = b = a = 0
            for j in range(n):
                for i in range(n):
                    c = _pixel(x + (i + 0.5) / n, y + (j + 0.5) / n, size)
                    if c:
                        r, g, b, a = r + c[0], g + c[1], b + c[2], a + 1
            rows += bytes((r // a, g // a, b // a, a * 255 // (n * n))) if a else b"\0\0\0\0"
    return bytes(rows)


def png(size: int) -> bytes:
    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(_rgba_rows(size), 9)) + chunk(b"IEND", b""))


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
    (assets / "downstream.ico").write_bytes(ico([16, 20, 24, 32, 40, 48, 64, 128, 256]))
    icons = ROOT / "browser_extension" / "icons"
    icons.mkdir(parents=True, exist_ok=True)
    for size in (16, 32, 48, 128):
        (icons / f"icon{size}.png").write_bytes(png(size))
    print("wrote assets/downstream.ico and browser_extension/icons/*.png")


if __name__ == "__main__":
    main()
