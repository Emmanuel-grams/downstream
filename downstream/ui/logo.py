"""Downstream's logo, "Fold": a down arrow folded from one ribbon. A blue shaft runs down behind two planes, violet
and cyan, the cyan one folded over the violet.

Drawn from its geometry at any size (the window's own pictures, and tools/make_icons.py for the .ico), on a grid of
48 units. design/icons/svg/4-fold.svg is the same drawing as a vector. Plain Python, without Tk.

It comes in two layers, the shaft (behind) and the planes (in front), so the startup animation can drop the shaft
in behind the planes. The shadows are part of whichever layer they fall on, so the two together are the logo.
"""

from __future__ import annotations

import math
import struct
import zlib

GRID = 48
SMALL = 22  # up to this many pixels: thicker shapes and no shadows

V1, V2, V3 = (0x9B, 0x78, 0xFF), (0x7C, 0x4D, 0xFF), (0x65, 0x39, 0xEA)  # violet
B1, B2, B3 = (0x4D, 0x8A, 0xFF), (0x3B, 0x6F, 0xF5), (0x30, 0x59, 0xDE)  # blue
C1, C2, C3 = (0x38, 0xD0, 0xF4), (0x0A, 0x94, 0xDA), (0x0B, 0x7C, 0xC6)  # cyan
SHADE = (0x0B, 0x12, 0x40)
USUAL = ((V1, V2, V3), (B1, B2, B3), (C1, C2, C3))

_R2 = math.sqrt(0.5)


class _Paint:
    """A gradient along a line, from (x0, y0) to (x1, y1): [(place 0-1, colour), ...]."""

    def __init__(self, x0, y0, x1, y1, *stops):
        self.x0, self.y0, self.dx, self.dy = x0, y0, x1 - x0, y1 - y0
        self.length2 = self.dx ** 2 + self.dy ** 2
        self.table = [self._mix(stops, i / 255) for i in range(256)]

    @staticmethod
    def _mix(stops, t):
        for (a, ca), (b, cb) in zip(stops, stops[1:]):
            if t <= b:
                k = max(0.0, (t - a) / (b - a))
                return tuple(p + (q - p) * k for p, q in zip(ca, cb))
        return stops[-1][1]

    def at(self, x, y):
        t = ((x - self.x0) * self.dx + (y - self.y0) * self.dy) / self.length2
        return self.table[0 if t <= 0 else 255 if t >= 1 else int(t * 255 + 0.5)]


class _Bar:
    """A rectangle with rounded corners, turned: centre, half length (along its own axis), half width, radius."""

    def __init__(self, cx, cy, length, width, radius, ux, uy):
        self.cx, self.cy, self.radius, self.ux, self.uy = cx, cy, radius, ux, uy
        self.a, self.b = length - radius, width - radius

    def distance(self, x, y):
        """To its edge, in units (negative inside)."""
        x, y = x - self.cx, y - self.cy
        p = abs(x * self.ux + y * self.uy) - self.a
        q = abs(y * self.ux - x * self.uy) - self.b
        if p <= 0 or q <= 0:
            return max(p, q) - self.radius
        return math.sqrt(p * p + q * q) - self.radius


def _blend(a, b, t):
    return tuple(p + (q - p) * t for p, q in zip(a, b))


def inks(stops):
    """The logo's colours: its own, or for a set of three (#rrggbb, as the modern look's gradient runs) the left plane in
    the first, the shaft in the second and the right plane in the third, each shaded as its own are."""
    if not stops:
        return USUAL
    white, black = (255, 255, 255), (0, 0, 0)
    a, b, c = (tuple(int(s[i:i + 2], 16) for i in (1, 3, 5)) for s in stops)
    deep = _blend(c, b, 0.35)
    return ((_blend(a, white, 0.22), a, _blend(a, black, 0.16)), (_blend(b, white, 0.14), b, _blend(b, black, 0.18)),
            (_blend(c, white, 0.12), _blend(deep, black, 0.08), _blend(deep, black, 0.22)))


def _shapes(size: int, colours=USUAL):
    """The shaft, the left and the right plane for this size: [(bar, paint), ...]. The shaft's sides and top are
    put on whole pixels, so it stays crisp."""
    (V1, V2, V3), (B1, B2, B3), (C1, C2, C3) = colours
    small = size <= SMALL
    unit = size / GRID

    def snap(v):
        return round(v * unit) / unit

    x0 = snap(18.5 if small else 18.6)
    top = snap(2.5 if small else 2.6)
    foot = 32.5 if small else 34.6
    shaft = _Bar(GRID / 2, (top + foot) / 2, (foot - top) / 2, GRID / 2 - x0, 2, 0, 1)
    if small:
        left, right = (_Bar(x, 29.9, 13.576 + 2, 4.525 + 2, 2, _R2, s * _R2) for x, s in ((17.6, 1), (30.4, -1)))
        return ((shaft, _Paint(0, 2, 0, 46, (0, B1), (1, B2))),
                (left, _Paint(11.24, 2, 36.76, 46, (0, V2), (1, V3))),
                (right, _Paint(42, 18, 20, 42, (0, C1), (.5, C2), (1, C3))))
    left, right = (_Bar(x, 30.7, 13.294 + 2, 4.384 + 2, 2, _R2, s * _R2) for x, s in ((17.7, 1), (30.3, -1)))
    return ((shaft, _Paint(0, 3, 0, 33, (0, B1), (.5, B2), (1, B3))),
            (left, _Paint(9.88, 16, 26.12, 45, (0, V1), (.5, V2), (1, V3))),
            (right, _Paint(41, 19, 20, 42, (0, C1), (.55, C2), (1, C3))))


def _shadow(bar: _Bar, x, y, dy, blur, strength):
    """How dark a shape's blurred shadow is at a point (a close fit to a Gaussian blur of its outline), with the
    faint, tight contact shadow under it."""
    soft = 0.5 * math.erfc(bar.distance(x, y - dy) / (blur * math.sqrt(2))) * strength
    tight = 0.5 * math.erfc(bar.distance(x, y - dy - .15) / (.3 * math.sqrt(2))) * 0.22
    return 1 - (1 - soft) * (1 - tight)


def _darken(color, a):
    return tuple(p + (q - p) * a for p, q in zip(color, SHADE))


def rgba_rows(size: int, part: str = "all", samples: int = 1, alpha: float = 1.0, stops=None, pause=None) -> list[bytearray]:
    """The logo as rows of RGBA bytes. part: "shaft", "planes" or "all". samples: n x n points a pixel (1 is
    already smooth, as every edge is measured; more is for the icon files). alpha fades the whole of it. stops: its colours
    (see inks). pause is called after each row."""
    shaft, left, right = _shapes(size, inks(stops))
    scale = size / GRID
    sharp = scale * samples
    shadows = size > SMALL
    with_shaft, with_planes = part != "planes", part != "shaft"
    offsets = [(i + 0.5) / samples for i in range(samples)]
    rows = []
    for py in range(size):
        row = bytearray()
        ys = [(py + o) / scale for o in offsets]
        for px in range(size):
            r = g = b = total = 0.0
            for y in ys:
                for o in offsets:
                    x = (px + o) / scale
                    col, a = (0.0, 0.0, 0.0), 0.0  # colour times alpha, and alpha
                    d_left, d_right = left[0].distance(x, y), right[0].distance(x, y)
                    if with_shaft:
                        cover = 0.5 - shaft[0].distance(x, y) * sharp
                        if cover > 0:
                            a = min(1.0, cover)
                            c = shaft[1].at(x, y)
                            if shadows:
                                if d_left < 4:
                                    c = _darken(c, _shadow(left[0], x, y, -0.5, 1.2, 0.34))
                                if d_right < 5:
                                    c = _darken(c, _shadow(right[0], x, y, 0, 1.5, 0.45))
                            col = (c[0] * a, c[1] * a, c[2] * a)
                    if with_planes:
                        cover = 0.5 - d_left * sharp
                        if cover > 0:
                            k = min(1.0, cover)
                            c = left[1].at(x, y)
                            if shadows and d_right < 5:
                                c = _darken(c, _shadow(right[0], x, y, 0, 1.5, 0.45))
                            col = tuple(v * k + old * (1 - k) for v, old in zip(c, col))
                            a = k + a * (1 - k)
                        cover = 0.5 - d_right * sharp
                        if cover > 0:
                            k = min(1.0, cover)
                            c = right[1].at(x, y)
                            col = tuple(v * k + old * (1 - k) for v, old in zip(c, col))
                            a = k + a * (1 - k)
                    r, g, b, total = r + col[0], g + col[1], b + col[2], total + a
            if total <= 0.002:
                row += b"\0\0\0\0"
            else:
                row += bytes((min(255, int(r / total + 0.5)), min(255, int(g / total + 0.5)),
                              min(255, int(b / total + 0.5)),
                              min(255, int(255 * alpha * total / (samples * samples) + 0.5))))
        rows.append(row)
        if pause is not None:
            pause()
    return rows


def png(size: int, samples: int = 1, stops=None, pause=None) -> bytes:
    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    rows = b"".join(b"\0" + bytes(row) for row in rgba_rows(size, samples=samples, stops=stops, pause=pause))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(rows, 9)) + chunk(b"IEND", b""))


def ico(sizes: list[int], stops=None, samples=lambda size: 1, pause=None) -> bytes:
    """An .ico holding one PNG per size (supported by Windows Vista and later)."""
    images = [png(s, samples(s), stops, pause) for s in sizes]
    header = struct.pack("<HHH", 0, 1, len(images))
    offset = len(header) + 16 * len(images)
    entries = b""
    for size, data in zip(sizes, images):
        dim = 0 if size >= 256 else size  # 0 means 256
        entries += struct.pack("<BBBBHHII", dim, dim, 0, 0, 1, 32, len(data), offset)
        offset += len(data)
    return header + entries + b"".join(images)
