"""The logo's pictures for the film (film.js), drawn by the app's own downstream/ui/logo.py: the whole of it, small for
the title bars and large for the end; and the layers the opening moves, the tile and the arrow, with the water at each
step of its pour (ui/opening.py's poured). The opening card is filmed at 1.6 times its size, so these are too.

python pour.py   (from this folder; they go in frames/)
"""
import struct
import sys
import zlib
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from downstream.ui import logo  # noqa: E402
from downstream.ui.opening import poured  # noqa: E402

OUT = HERE / "frames"
SIZE = 128  # the opening's logo, 80 px at 1.6 times
POURS = 40  # steps of the pour (the film shows it over about a second)


def write(name: str, rows: list[bytearray]) -> None:
    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    size = len(rows)
    raw = b"".join(b"\0" + bytes(row) for row in rows)
    (OUT / f"{name}.png").write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0))
                                      + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))


OUT.mkdir(exist_ok=True)
write("logo-24", logo.rgba_rows(24))  # (a title bar's, at 150%)
write("logo-132", logo.rgba_rows(132, samples=2))
for part in ("tile", "arrow"):
    write(part, logo.rgba_rows(SIZE, part, samples=2))
for i in range(1, POURS + 1):
    write(f"water-{i:02d}", logo.rgba_rows(SIZE, "water", samples=2, **poured(i / POURS)))
print(f"wrote the logo, its layers and {POURS} steps of the pour in {OUT}")
