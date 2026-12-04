"""Downstream's logo, "Level": an arrow drops into a ring that is filling with water, a download as a rising level. It's
one of the EG apps' icons, as Freepad's and EG Player's are: their dark tile with a soft orange glow and a light rim, and
one grey, one orange and one white part, each lit along its top and shaded along its foot, with a shadow under it.
(Until December 2026 it was "Fold", an arrow folded from a ribbon.)

Drawn from its geometry at any size (the window's own pictures, and tools/make_icons.py for the .ico), on a grid of 256
units, in plain Python without Tk. design/icons/eg/river/5-level.svg is the same drawing as a vector (made by
design/icons/make_eg_samples.py, which draws the EG family's way). Below 32 pixels there are no bevels, shadows or
glow, and below 48 the parts are thicker and on whole pixels, so they stay apart and crisp.

It comes in layers, so the startup animation can pour the water in: "tile" (the tile and the ring), "water" (which
can be drawn at any level, its wave anywhere along) and "arrow" (with its shadow). "body" is the tile with its water;
"all" is the three, one over another.
"""

from __future__ import annotations

import math
import struct
import zlib

GRID = 256
FX = 32  # from this many pixels: bevels, shadows and the glow
_N = 5  # the tile: a superellipse, |x|^5 + |y|^5 = a^5, as near as matters to the EG apps' continuous-curvature square
_R2 = 1 / math.sqrt(2)


def _rgb(s: str) -> tuple[float, float, float]:
    return tuple(float(int(s[i:i + 2], 16)) for i in (1, 3, 5))


WHITE, BLACK = (255.0, 255.0, 255.0), (0.0, 0.0, 0.0)
ORANGE = ("#ffb070", "#ff7a3d", "#ee4a1c")  # the water: EG's orange (#ff7a3d), lighter at the top, deeper below
USUAL = None  # (the usual colours: inks(None))


def _blend(a, b, t):
    return tuple(p + (q - p) * t for p, q in zip(a, b))


def inks(stops) -> dict:
    """The logo's colours that can change: its own, or, for a set of three (#rrggbb, as the modern look's gradient
    runs), the water from the first to the third, and its glow in the second."""
    if not stops:
        light, mid, deep = (_rgb(s) for s in ORANGE)
        return {"water": (light, mid, deep), "glow": _rgb("#ff6a2b"), "foot": _rgb("#8a1e00")}
    a, b, c = (_rgb(s) for s in stops)
    return {"water": (_blend(a, WHITE, 0.18), b, c), "glow": b, "foot": _blend(c, BLACK, 0.55)}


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


def _phi(d: float, blur: float) -> float:
    """How much of a shape, blurred by `blur`, covers a point `d` outside its edge (negative: inside)."""
    return 0.5 * math.erfc(d * _R2 / blur)


class _Part:
    """A shape (its distance function, negative inside), its paint and its bevel: a lit top edge, a shaded foot and two
    shadows under it (the EG icons' SVG filter, worked out from the distance)."""

    def __init__(self, distance, paint, foot, hi, lo, shadow, d=1.0, drop=6.0, blur=7.0):
        self.distance, self.paint, self.foot = distance, paint, foot
        self.hi, self.lo, self.shade, self.drop, self.blur = hi, lo, shadow, drop, blur
        self.soft = 1.3 * d  # (the bevel's blur)
        self.hx, self.hy, self.lx, self.ly = .6 * d, 2.4 * d, .6 * d, 3.12 * d
        self.deep = -(4 * self.soft + self.ly + 1)  # further inside than this, no bevel reaches
        self.far = 3.2 * blur + drop  # further outside than this, no shadow

    def shadow(self, x, y, d0):
        """How dark its shadows are at a point (it's d0 from the shape)."""
        if d0 > self.far or d0 < -1.5:
            return 0.0
        sa = self.shade * _phi(self.distance(x, y - self.drop), self.blur)
        sb = 0.7 * self.shade * _phi(self.distance(x, y - 1.6), 1.6)
        return 1 - (1 - sa) * (1 - sb)

    def colour(self, x, y, d0, bevel=True):
        c = self.paint.at(x, y)
        if not bevel or d0 < self.deep:
            return c
        lo = self.lo * (1 - _phi(self.distance(x + self.lx, y + self.ly), self.soft))
        hi = self.hi * (1 - _phi(self.distance(x - self.hx, y - self.hy), self.soft))
        f = self.foot
        c = (c[0] + (f[0] - c[0]) * lo, c[1] + (f[1] - c[1]) * lo, c[2] + (f[2] - c[2]) * lo)
        return (c[0] + (255 - c[0]) * hi, c[1] + (255 - c[1]) * hi, c[2] + (255 - c[2]) * hi)


def _box(x, y, x0, y0, x1, y1, r):
    """Distance to a rectangle with corners rounded by r."""
    hx, hy = (x1 - x0) / 2 - r, (y1 - y0) / 2 - r
    px, py = abs(x - (x0 + x1) / 2) - hx, abs(y - (y0 + y1) / 2) - hy
    if px <= 0 or py <= 0:
        return max(px, py) - r
    return math.sqrt(px * px + py * py) - r


def _triangle(pts):
    """Distance function of a triangle (corners in either order)."""
    edges = []
    for i in range(3):
        (ax, ay), (bx, by) = pts[i], pts[(i + 1) % 3]
        ex, ey = bx - ax, by - ay
        edges.append((ax, ay, ex, ey, ex * ex + ey * ey))
    turn = 1 if (pts[1][0] - pts[0][0]) * (pts[2][1] - pts[0][1]) - (pts[1][1] - pts[0][1]) * (pts[2][0] - pts[0][0]) > 0 else -1

    def distance(x, y):
        best, inside = 1e9, True
        for ax, ay, ex, ey, ee in edges:
            wx, wy = x - ax, y - ay
            t = max(0.0, min(1.0, (wx * ex + wy * ey) / ee))
            dx, dy = wx - ex * t, wy - ey * t
            best = min(best, dx * dx + dy * dy)
            if (ex * wy - ey * wx) * turn < 0:
                inside = False
        return -math.sqrt(best) if inside else math.sqrt(best)
    return distance


class _Drawing:
    """The logo at one size: its geometry put on whole pixels where that size needs it, and its parts."""

    def __init__(self, size: int, ink: dict, level: float = 1.0, wave: float = 0.0, swell: float = 1.0,
                 stream: float = 0.0, fall: float = 1.0):
        self.size = size
        u = self.u = GRID / size  # units a pixel
        small = size < 48
        self.fx = size >= FX
        # the tile
        inset = 12 if size >= 64 else (2 if size >= 48 else 1 if size >= 32 else 0) * u
        self.a = 128 - inset
        self.rim = max(3.0, u * (.75 if size > 24 else .9))  # (half the SVG's stroke, which the tile clips)
        self.tile_paint = _Paint(128, 10, 128, 246, (0, _rgb("#3a3a41")), (.45, _rgb("#222226")), (1, _rgb("#131315")))
        rim = (.62, .16, .10, .34) if size >= 48 else (.5, .22, .18, .34)
        self.rim_paint = _Paint(40, 10, 216, 246, *((t, (o, o, o)) for t, o in zip((0, .35 if size >= 48 else .4,
                                                                                         .65 if size >= 48 else .7, 1), rim)))
        self.glow_ink = ink["glow"]
        # Where it's small, its edges are put on whole pixels: the ring's at the top, foot and sides, the water's line,
        # the arrow's sides and the foot of its head (a pixel a step, so its slopes are clean)
        c = size / 2

        def edge(target):  # (a distance from the middle, in pixels, that ends on a pixel's edge)
            return round(c + target) - c

        if small:
            outer, thick = edge((84 + 9) / u), max(1, round(18 / u))
            R, h, rw = (outer - thick / 2) * u, thick / 2 * u, (outer - thick - 1) * u
            rest = round(142 / u) * u
            half = edge(max(1.0, 11 / u)) * u
            top = max(64.0, (round(c - (outer - thick)) + 1) * u)
            head = round(126 / u) * u
            wide = edge(max(4.0, 35 / u)) * u  # (wide enough to read as a head beside a shaft of two pixels)
            tip = head + max(3, round(42 / u)) * u
        else:
            R, h, rw, rest, half, top, head, wide, tip = 84.0, 9.0, 66.0, 142.0, 11.0, 64.0, 126.0, 35.0, 168.0
        # the ring
        self.R, self.h = R, h
        grey = [(0, _rgb("#8d8d98")), (1, _rgb("#5a5a64"))] if not small else [(0, _rgb("#a0a0ab")), (1, _rgb("#74747f"))]
        self.ring = _Part(lambda x, y: abs(math.hypot(x - 128, y - 128) - R) - h,
                          _Paint(128, 128 - R - h, 128, 128 + R + h, *grey), BLACK, .35, .45, .45)
        # the water: in a circle, under a wave; `level` 0 is empty, 1 where it rests
        self.rw = rw
        bottom = 128 + rw
        self.level = level
        self.surface = bottom - (bottom - rest) * level
        self.amp = (8.0 if size >= 48 else 6.0 if size >= 32 else 0.0) * swell
        self.step = 35.2
        self.x0 = -48 + wave * self.step
        light, mid, deep = ink["water"]
        water_paint = _Paint(98, rest - 6, 158, bottom, (0, light), (.45, mid), (1, deep))
        self.water = _Part(self._water, water_paint, ink["foot"], .75, .55, .5)
        # (and, while it's poured in, the stream from the arrow's point: `stream` wide either side, `fall` of the way down)
        self.stream = None
        if stream > 0:
            foot = tip + (bottom - tip) * max(0.0, min(1.0, fall))
            if level > 0:
                foot = min(foot, self.surface + 6)
            if foot > tip:
                self.stream = (128 - stream, tip - 10, 128 + stream, foot)
        # the arrow
        self.arrow_box = (128 - wide, top, 128 + wide, tip)
        round_by = 5.0 if not small else min(5.0, .3 * u)
        tri = _triangle(self._inset([(128 - wide, head), (128 + wide, head), (128, tip)], round_by))
        shaft = (128 - half, top, 128 + half, head + 6)
        white = [(0, WHITE), (1, _rgb("#c4c4cd") if not small else _rgb("#dcdce2"))]
        self.arrow = _Part(lambda x, y: min(_box(x, y, *shaft, 6.0 if not small else min(6.0, .3 * u)), tri(x, y) - round_by),
                           _Paint(128, top, 128, tip, *white), _rgb("#5c5c68"), .9, .5, .55, d=.7, drop=3, blur=4)

    @staticmethod
    def _inset(pts, r):
        """A triangle's corners moved in by r from each side (so rounding it by r keeps its size)."""
        (ax, ay), (bx, by), (cx, cy) = pts
        la, lb, lc = math.dist(pts[1], pts[2]), math.dist(pts[0], pts[2]), math.dist(pts[0], pts[1])
        p = la + lb + lc
        ix, iy = (la * ax + lb * bx + lc * cx) / p, (la * ay + lb * by + lc * cy) / p
        area = abs((bx - ax) * (cy - ay) - (cx - ax) * (by - ay)) / 2
        k = (2 * area / p - r) / (2 * area / p)
        return [(ix + (x - ix) * k, iy + (y - iy) * k) for x, y in pts]

    def _surface_at(self, x):
        """The water's top at x, and how steep it is there."""
        if not self.amp:
            return self.surface, 0.0
        k, t = divmod((x - self.x0) / self.step, 1.0)
        s = 1 if int(k) % 2 == 0 else -1
        return self.surface - 4 * self.amp * s * t * (1 - t), -4 * self.amp * s * (1 - 2 * t) / self.step

    def _water(self, x, y):
        d = 1e9
        if self.level > 0:
            top, slope = self._surface_at(x)
            d = max(math.hypot(x - 128, y - 128) - self.rw, (top - y) / math.sqrt(1 + slope * slope))
        if self.stream is not None:
            x0, y0, x1, y1 = self.stream
            d = min(d, _box(x, y, x0, y0, x1, y1, (x1 - x0) / 2))
        return d

    def tile(self, x, y):
        """Distance to the tile's edge (near it, along its slope)."""
        ax, ay = abs(x - 128), abs(y - 128)
        if max(ax, ay) < self.a - 60:
            return -60.0
        s = ax ** _N + ay ** _N
        r = s ** (1 / _N)
        k = s ** (1 / _N - 1)
        g = math.hypot(ax ** (_N - 1) * k, ay ** (_N - 1) * k) or 1.0
        return (r - self.a) / g

    def sample(self, x, y, sharp, tile, water, arrow):
        """The colour (times its alpha) and the alpha at a point, of the layers asked for."""
        dt = self.tile(x, y)
        clip = 0.5 - dt * sharp
        if clip <= 0:
            return 0.0, 0.0, 0.0, 0.0
        clip = min(1.0, clip)
        fx = self.fx
        r = g = b = a = 0.0
        if tile:
            r, g, b = self.tile_paint.at(x, y)
            lit = .10 * max(0.0, 1 - math.hypot(x - 96, y) / 190)  # (a soft light from the top)
            r, g, b = r + (255 - r) * lit, g + (255 - g) * lit, b + (255 - b) * lit
            if fx:
                e = (math.hypot((x - 128) / 62, (y - 168) / 66) - 1) * 64
                glow = .30 * _phi(e, 26)
                q = self.glow_ink
                r, g, b = r + (q[0] - r) * glow, g + (q[1] - g) * glow, b + (q[2] - b) * glow
            ring = self.ring
            d = ring.distance(x, y)
            if fx:
                s = ring.shadow(x, y, d)
                r, g, b = r * (1 - s), g * (1 - s), b * (1 - s)
            k = 0.5 - d * sharp
            if k > 0:
                k = min(1.0, k)
                c = ring.colour(x, y, d, fx)
                r, g, b = r + (c[0] - r) * k, g + (c[1] - g) * k, b + (c[2] - b) * k
            # the rim: light along the tile's edge
            k = min(1.0, 0.5 - (-dt - self.rim) * sharp)
            if k > 0:
                o = self.rim_paint.at(x, y)[0] * k
                r, g, b = r + (255 - r) * o, g + (255 - g) * o, b + (255 - b) * o
            a = 1.0
        if water and (self.level > 0 or self.stream is not None):
            part = self.water
            d = part.distance(x, y)
            if fx:
                s = part.shadow(x, y, d)
                r, g, b, a = r * (1 - s), g * (1 - s), b * (1 - s), a + s * (1 - a)
            k = 0.5 - d * sharp
            if k > 0:  # (colours here are times their alpha, so one over another is the same with or without the tile)
                k = min(1.0, k)
                c = part.colour(x, y, d, fx)
                r, g, b, a = r * (1 - k) + c[0] * k, g * (1 - k) + c[1] * k, b * (1 - k) + c[2] * k, k + a * (1 - k)
        if arrow:
            part = self.arrow
            d = part.distance(x, y)
            if fx:  # (its shadow, black, over what's under it: alone, just the shadow)
                s = part.shadow(x, y, d)
                r, g, b, a = r * (1 - s), g * (1 - s), b * (1 - s), a + s * (1 - a)
            k = max(0.0, min(1.0, 0.5 - d * sharp))
            if k > 0:
                c = part.colour(x, y, d, fx)
                r, g, b, a = r * (1 - k) + c[0] * k, g * (1 - k) + c[1] * k, b * (1 - k) + c[2] * k, k + a * (1 - k)
        return r * clip, g * clip, b * clip, a * clip

    def bounds(self, tile, water, arrow):
        """The rows and columns (in pixels) where the layers asked for can show."""
        if tile:
            return 0, 0, self.size, self.size
        boxes = []
        m = self.water.far + 2 if self.fx else 2  # (as far as its shadow reaches, which falls on the ring at its sides)
        if water and self.level > 0:
            top = self.surface - self.amp - 3
            boxes.append((128 - self.rw - m, top, 128 + self.rw + m, 128 + self.rw + m))
        if water and self.stream is not None:
            x0, y0, x1, y1 = self.stream
            boxes.append((x0 - m, y0 - m, x1 + m, y1 + m))
        if arrow:
            x0, y0, x1, y1 = self.arrow_box
            m = self.arrow.far + 2 if self.fx else 2
            boxes.append((x0 - m, y0 - m, x1 + m, y1 + m))
        if not boxes:
            return 0, 0, 0, 0
        x0, y0 = min(b[0] for b in boxes), min(b[1] for b in boxes)
        x1, y1 = max(b[2] for b in boxes), max(b[3] for b in boxes)
        u = self.u
        return (max(0, int(x0 / u)), max(0, int(y0 / u)), min(self.size, int(math.ceil(x1 / u)) + 1),
                min(self.size, int(math.ceil(y1 / u)) + 1))


PARTS = {"all": (True, True, True), "body": (True, True, False), "tile": (True, False, False),
         "water": (False, True, False), "arrow": (False, False, True)}


def rgba_rows(size: int, part: str = "all", samples: int = 1, alpha: float = 1.0, stops=None, pause=None,
              level: float = 1.0, wave: float = 0.0, swell: float = 1.0, stream: float = 0.0,
              fall: float = 1.0) -> list[bytearray]:
    """The logo as rows of RGBA bytes. part: see PARTS. samples: n x n points a pixel (1 is already smooth, as every
    edge is measured; more is for the icon files). alpha fades the whole of it. stops: its colours (see inks). level,
    wave and swell: the water's (how full, 0 to 1; where its wave is, in half waves; how high the wave); stream and
    fall: the water being poured in from the arrow's point (how wide either side, in units; how far down it has
    fallen, 0 to 1). pause is called after each row."""
    drawing = _Drawing(size, inks(stops), level, wave, swell, stream, fall)
    tile, water, arrow = PARTS[part]
    scale = size / GRID
    sharp = scale * samples
    offsets = [(i + 0.5) / samples for i in range(samples)]
    n = samples * samples
    x0, y0, x1, y1 = drawing.bounds(tile, water, arrow)
    rows = []
    for py in range(size):
        row = bytearray(4 * size)
        if y0 <= py < y1:
            ys = [(py + o) / scale for o in offsets]
            for px in range(x0, x1):
                r = g = b = total = 0.0
                for y in ys:
                    for o in offsets:
                        cr, cg, cb, ca = drawing.sample((px + o) / scale, y, sharp, tile, water, arrow)
                        r, g, b, total = r + cr, g + cg, b + cb, total + ca
                if total > 0.002:
                    i = 4 * px
                    row[i:i + 4] = bytes((min(255, int(r / total + 0.5)), min(255, int(g / total + 0.5)),
                                          min(255, int(b / total + 0.5)), min(255, int(255 * alpha * total / n + 0.5))))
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
