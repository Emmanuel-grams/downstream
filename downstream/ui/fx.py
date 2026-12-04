"""Drawing and motion for the modern look.

Everything is drawn in code with the standard library: colours are mixed here, pictures with soft
(anti-aliased, partly see-through) edges are written as PNG data that Tk shows and blends, and one clock
per window runs every animation from a single timer.
"""

from __future__ import annotations

import logging
import functools
import math
import struct
import time
import tkinter as tk
import zlib
from typing import Callable, Iterable, Sequence

log = logging.getLogger(__name__)

RGB = tuple[float, float, float]

# --------------------------------------------------------------------------- colour


def rgb(color: str) -> tuple[int, int, int]:
    return int(color[1:3], 16), int(color[3:5], 16), int(color[5:7], 16)


def to_hex(c: Sequence[float]) -> str:
    return "#%02x%02x%02x" % tuple(max(0, min(255, int(round(v)))) for v in c[:3])


def mix(a: str, b: str, t: float) -> str:
    """The colour t of the way from a to b."""
    ra, rb = rgb(a), rgb(b)
    return to_hex([ra[i] + (rb[i] - ra[i]) * t for i in range(3)])


def lighten(color: str, t: float) -> str:
    return mix(color, "#ffffff", t)


class Gradient:
    """Colour stops spread evenly from 0 to 1. A cyclic gradient runs back into its first colour, so it
    repeats without a seam."""

    def __init__(self, stops: Sequence[str], cyclic: bool = False):
        self.stops = list(stops)
        cols = [rgb(s) for s in stops]
        if cyclic:
            cols.append(cols[0])
        self.cols = cols
        self.cyclic = cyclic

    def rgb_at(self, t: float) -> RGB:
        t = t % 1.0 if self.cyclic else min(1.0, max(0.0, t))
        n = len(self.cols) - 1
        if n <= 0:
            return self.cols[0]
        f = t * n
        i = min(int(f), n - 1)
        u = f - i
        u = u * u * (3 - 2 * u)  # eased between stops, so the joins don't show
        a, b = self.cols[i], self.cols[i + 1]
        return a[0] + (b[0] - a[0]) * u, a[1] + (b[1] - a[1]) * u, a[2] + (b[2] - a[2]) * u

    def at(self, t: float) -> str:
        return to_hex(self.rgb_at(t))


# --------------------------------------------------------------------------- easing


def ease_out(t: float) -> float:
    return 1 - (1 - t) ** 3


def ease_in_out(t: float) -> float:
    return t * t * (3 - 2 * t)


def glide(t: float) -> float:
    """Starts gently, travels, and settles gently (cubic in-out): for things moving from place to place."""
    return 4 * t * t * t if t < 0.5 else 1 - (-2 * t + 2) ** 3 / 2


def ease_out_back(t: float, overshoot: float = 1.6) -> float:
    t -= 1
    return t * t * ((overshoot + 1) * t + overshoot) + 1


def ease_out_bounce(t: float) -> float:
    if t < 1 / 2.75:
        return 7.5625 * t * t
    if t < 2 / 2.75:
        t -= 1.5 / 2.75
        return 7.5625 * t * t + 0.75
    if t < 2.5 / 2.75:
        t -= 2.25 / 2.75
        return 7.5625 * t * t + 0.9375
    t -= 2.625 / 2.75
    return 7.5625 * t * t + 0.984375


def linear(t: float) -> float:
    return t


def shake(t: float, turns: float = 3.0) -> float:
    """A head-shake: side to side `turns` times, dying away; -1 to 1, and 0 at both ends."""
    return math.sin(t * turns * 2 * math.pi) * (1 - t) ** 1.5


# --------------------------------------------------------------------------- motion
#
# One set of timings for everything that moves, so the whole app moves alike (ms).

FAST = 80  # answering at once: a highlight lighting under the pointer, a button going in
NORMAL = 150  # most changes: hover fading in, a menu opening, a new label fading in, a short slide
SLOW = 250  # going away, or moving farther: hover fading out, a tab's underline gliding to the next tab
SPRING = 240  # a button coming back up after a press, a touch past where it rests (ease_out_back)
SHAKE = 380  # a disabled button shaking its head
ACT_AFTER = 45  # how long an action waits after its press, so the press is on screen first
HOLD = 1600  # how long a passing confirmation stays before it fades ("Copied")


# --------------------------------------------------------------------------- PNG pictures


def png(width: int, height: int, rows: Iterable[bytes | bytearray]) -> bytes:
    """An RGBA PNG from rows of width*4 bytes."""
    return png_raw(width, height, b"".join(b"\x00" + bytes(r) for r in rows))


def png_raw(width: int, height: int, raw: bytes | bytearray, level: int = 1) -> bytes:
    """An RGBA PNG from its raw rows, each a 0 byte (no filter) and then width*4 bytes. (`level` 0 stores the
    data as it is: quickest, for a big picture that goes straight to Tk.)"""

    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)

    header = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(raw, level))
            + chunk(b"IEND", b""))


def put_png(image: tk.PhotoImage, width: int, height: int, data: bytes) -> tk.PhotoImage:
    """Replace an image's picture with a PNG's (items showing the image update)."""
    image.blank()
    image.configure(width=width, height=height)
    image.tk.call(image.name, "put", data, "-format", "png")
    return image


def photo(master, width: int, height: int, rows: Iterable[bytes | bytearray],
          image: tk.PhotoImage | None = None) -> tk.PhotoImage:
    """A Tk image from RGBA rows; given `image`, its picture is replaced (items showing it update)."""
    width, height = max(1, width), max(1, height)
    data = png(width, height, rows)
    if image is None:
        return tk.PhotoImage(master=master, data=data, format="png")
    return put_png(image, width, height, data)


def solid_rows(width: int, height: int, color: Sequence[float], alpha: float = 1.0) -> list[bytes]:
    row = bytes((int(color[0]), int(color[1]), int(color[2]), int(round(255 * alpha)))) * width
    return [row] * height


def _rounded_sdf(px: float, py: float, cx: float, cy: float, hw: float, hh: float, r: float) -> float:
    """Signed distance from a point to a rounded rectangle's edge (negative inside)."""
    qx = abs(px - cx) - (hw - r)
    qy = abs(py - cy) - (hh - r)
    return math.hypot(max(qx, 0.0), max(qy, 0.0)) + min(max(qx, qy), 0.0) - r


def rounded_rows(width: int, height: int, radius: float, fill: str | Gradient | Sequence[float],
                 fill_alpha: float = 1.0, border: str | None = None, border_alpha: float = 1.0,
                 border_width: float = 1.0, inset: float = 0.0) -> list[bytearray]:
    """A rounded rectangle with soft edges: a flat colour or a left-to-right gradient, and an optional border.

    `inset` leaves a see-through margin on every side.
    """
    w, h = max(1, width), max(1, height)
    if not isinstance(fill, Gradient):
        rows = _flat_rows(w, h, radius, rgb(fill) if isinstance(fill, str) else tuple(fill), fill_alpha,
                          rgb(border) if border else None, border_alpha, border_width, inset)
        if rows is not None:
            return rows
    return _any_rows(w, h, radius, fill, fill_alpha, border, border_alpha, border_width, inset)


@functools.lru_cache(maxsize=256)
def _corner(r: float, bw: float, inset: float, edge: int) -> tuple[list, list]:
    """How much of each pixel a rounded rectangle and its inside cover, as (outer, inner): of the corner's `edge` rows
    of `edge` pixels, and, along a straight edge, of the pixels in from it. The same for every size."""
    ir = max(0.0, r - bw)

    def cover(x: float, y: float) -> tuple[float, float]:
        def part(gap: float, radius: float) -> float:
            qx, qy = gap + radius - x, gap + radius - y
            return min(1.0, max(0.0, 0.5 - (math.hypot(max(qx, 0.0), max(qy, 0.0)) + min(max(qx, qy), 0.0) - radius)))

        return part(inset, r), part(inset + bw, ir)

    far = 1e6  # (well inside, the other way)
    return ([[cover(x + 0.5, y + 0.5) for x in range(edge)] for y in range(edge)],
            [cover(far, y + 0.5) for y in range(edge)])


def _flat_rows(w: int, h: int, radius: float, c: tuple, fill_alpha: float, bc: tuple | None, border_alpha: float,
               border_width: float, inset: float) -> list[bytearray] | None:
    """rounded_rows for one colour: only the corner is worked out, and only once for each kind of corner. None for
    one too small to have a straight edge."""
    hw, hh = w / 2 - inset, h / 2 - inset
    r = max(0.0, min(radius, hw, hh))
    bw = border_width if bc else 0.0
    edge = int(math.ceil(max(r, bw) + inset)) + 1
    if w < 2 * edge + 2 or h < 2 * edge + 2:
        return None
    fa = int(round(255 * fill_alpha))
    inside = bytes((int(c[0]), int(c[1]), int(c[2]), fa))
    made: dict[tuple[float, float], bytes] = {}

    def pixel(cover: tuple[float, float]) -> bytes:
        found = made.get(cover)
        if found is None:
            outer, inner = cover
            if outer <= 0.0:
                found = b"\x00\x00\x00\x00"
            elif bc is not None:
                wb, wf = (outer - inner) * border_alpha, inner * fill_alpha
                total = wb + wf
                if total <= 0:
                    found = b"\x00\x00\x00\x00"
                else:
                    found = bytes((int((bc[0] * wb + c[0] * wf) / total), int((bc[1] * wb + c[1] * wf) / total),
                                   int((bc[2] * wb + c[2] * wf) / total), min(255, int(round(255 * total)))))
            else:
                found = inside[:3] + bytes((int(round(fa * outer)),))
            made[cover] = found
        return found

    corner, straight = _corner(r, bw, inset, edge)
    middle = w - 2 * edge
    top = []
    for y in range(edge):
        left = [pixel(cover) for cover in corner[y]]
        top.append(bytearray(b"".join(left) + pixel(straight[y]) * middle + b"".join(reversed(left))))
    left = [pixel(cover) for cover in straight]
    row = b"".join(left) + inside * middle + b"".join(reversed(left))
    return top + [bytearray(row) for _ in range(h - 2 * edge)] + [bytearray(r_) for r_ in reversed(top)]


def _any_rows(w: int, h: int, radius: float, fill, fill_alpha: float, border: str | None, border_alpha: float,
              border_width: float, inset: float) -> list[bytearray]:
    if isinstance(fill, Gradient):
        span = max(1.0, w - 2 * inset)
        cols = [fill.rgb_at((x + 0.5 - inset) / span) for x in range(w)]
    else:
        c = rgb(fill) if isinstance(fill, str) else tuple(fill)
        cols = [c] * w
    fa = int(round(255 * fill_alpha))
    inner_row = bytearray()
    for c in cols:
        inner_row.extend((int(c[0]), int(c[1]), int(c[2]), fa))
    bc = rgb(border) if border else None
    cx, cy = w / 2, h / 2
    hw, hh = w / 2 - inset, h / 2 - inset
    r = max(0.0, min(radius, hw, hh))
    bw = border_width if bc else 0.0
    ir = max(0.0, r - bw)
    edge = int(math.ceil(max(r, bw) + inset)) + 1
    rows: list[bytearray] = []
    for y in range(h):
        py = y + 0.5
        dy = abs(py - cy)
        full = dy > hh - max(r, bw) - 1  # near the top or bottom: every pixel may be on an edge
        row = bytearray(inner_row)
        xs = range(w) if full else list(range(min(edge, w))) + list(range(max(edge, w - edge), w))
        for x in xs:
            px = x + 0.5
            outer = min(1.0, max(0.0, 0.5 - _rounded_sdf(px, py, cx, cy, hw, hh, r)))
            i = 4 * x
            if outer <= 0.0:
                row[i:i + 4] = b"\x00\x00\x00\x00"
                continue
            c = cols[x]
            if bc is not None:
                inner = min(1.0, max(0.0, 0.5 - _rounded_sdf(px, py, cx, cy, hw - bw, hh - bw, ir)))
                wb, wf = (outer - inner) * border_alpha, inner * fill_alpha
                total = wb + wf
                if total <= 0:
                    row[i:i + 4] = b"\x00\x00\x00\x00"
                    continue
                row[i] = int((bc[0] * wb + c[0] * wf) / total)
                row[i + 1] = int((bc[1] * wb + c[1] * wf) / total)
                row[i + 2] = int((bc[2] * wb + c[2] * wf) / total)
                row[i + 3] = min(255, int(round(255 * total)))
            else:
                row[i + 3] = int(round(fa * outer))
        rows.append(row)
    return rows


def ring_pixels(width: int, height: int, radius: float, line: float = 1.5) -> list[tuple[int, int, float]]:
    """The pixels along a rounded rectangle's edge, `line` pixels wide, with how much of each pixel the edge
    covers: [(x, y, 0..1)]."""
    w, h = max(1, width), max(1, height)
    cx, cy, hw, hh = w / 2, h / 2, w / 2, h / 2
    r = max(0.0, min(radius, hw, hh))
    ir = max(0.0, r - line)
    reach = int(math.ceil(max(r, line))) + 1
    out = []
    for y in range(h):
        py = y + 0.5
        full = py < reach or py > h - reach
        xs = range(w) if full else list(range(min(reach, w))) + list(range(max(reach, w - reach), w))
        for x in xs:
            px = x + 0.5
            outer = min(1.0, max(0.0, 0.5 - _rounded_sdf(px, py, cx, cy, hw, hh, r)))
            if outer <= 0.0:
                continue
            inner = min(1.0, max(0.0, 0.5 - _rounded_sdf(px, py, cx, cy, hw - line, hh - line, ir)))
            if outer - inner > 0.02:
                out.append((x, y, outer - inner))
    return out


def outside_pixels(width: int, height: int, radius: float) -> list[tuple[int, int]]:
    """The pixels of a rectangle that fall outside its rounded corners."""
    r = max(0.0, min(radius, width / 2, height / 2))
    reach = int(math.ceil(r))
    out = []
    for y in list(range(min(reach, height))) + list(range(max(reach, height - reach), height)):
        for x in list(range(min(reach, width))) + list(range(max(reach, width - reach), width)):
            if _rounded_sdf(x + 0.5, y + 0.5, width / 2, height / 2, width / 2, height / 2, r) > 0.0:
                out.append((x, y))
    return out


def rounded_image(master, width: int, height: int, radius: float, fill, image: tk.PhotoImage | None = None,
                  **options) -> tk.PhotoImage:
    return photo(master, width, height, rounded_rows(width, height, radius, fill, **options), image)


def stretch(src: tk.PhotoImage, width: int, cap: int, image: tk.PhotoImage) -> tk.PhotoImage:
    """`src` made `width` wide by keeping `cap` columns at each end (the rounded corners) and repeating a
    column from its middle in between: a button's picture at an in-between width, without drawing it."""
    sw, h = src.width(), src.height()
    cap = max(1, min(cap, sw // 2, width // 2))
    image.blank()
    image.configure(width=width, height=h)
    copy = image.tk.call
    copy(image.name, "copy", src.name, "-from", 0, 0, cap, h, "-to", 0, 0, "-compositingrule", "set")
    mid = sw // 2
    if width - 2 * cap > 0:
        copy(image.name, "copy", src.name, "-from", mid, 0, mid + 1, h, "-to", cap, 0, width - cap, h,
             "-compositingrule", "set")
    copy(image.name, "copy", src.name, "-from", sw - cap, 0, sw, h, "-to", width - cap, 0, "-compositingrule", "set")
    return image


def glow_rows(width: int, height: int, color: str, alpha: float, power: float = 2.2) -> list[bytearray]:
    """A soft elliptical glow, strongest in the middle and fading to nothing at the edges."""
    c = rgb(color)
    rows = []
    cx, cy = width / 2, height / 2
    for y in range(height):
        dy = (y + 0.5 - cy) / cy
        row = bytearray()
        for x in range(width):
            dx = (x + 0.5 - cx) / cx
            d = math.sqrt(dx * dx + dy * dy)
            a = alpha * max(0.0, 1.0 - d) ** power
            row.extend((c[0], c[1], c[2], int(255 * a)))
        rows.append(row)
    return rows


def gradient_strip(master, width: int, height: int, gradient: Gradient, period: float | None = None,
                   alphas: Sequence[float] | None = None) -> tk.PhotoImage:
    """A left-to-right gradient (repeating every `period` pixels if given); `alphas` fades it row by row."""
    period = period or width
    cols = [gradient.rgb_at((x + 0.5) / period) for x in range(width)]
    rows = []
    for y in range(height):
        a = int(round(255 * (alphas[y] if alphas else 1.0)))
        row = bytearray()
        for c in cols:
            row.extend((int(c[0]), int(c[1]), int(c[2]), a))
        rows.append(row)
    return photo(master, width, height, rows)


def aurora(master, width: int, height: int, period: int, base: str, gradient: Gradient, strength: float,
           step: tuple[int, int] = (4, 2)) -> tk.PhotoImage:
    """The header's backdrop: coloured light rising from the bottom edge, in drifting patches.

    The picture repeats every `period` pixels across, so it can slide sideways without a seam. It is worked
    out at a quarter of the width and half the height and then enlarged: the light is far too soft for
    that to show.
    """
    sx, sy = step
    lw, lh = max(1, width // sx), max(1, height // sy)
    lp = max(1, period // sx)
    b = rgb(base)
    columns = []
    for x in range(lw):
        u = x / lp
        g = gradient.rgb_at(u)
        patch = 0.5 + 0.5 * math.sin(2 * math.pi * u * 2 + 0.6)
        patch = 0.25 + 0.75 * patch ** 1.4
        ripple = 0.22 * math.sin(2 * math.pi * u * 3 + 1.9)
        columns.append(((g[0] - b[0]) * patch, (g[1] - b[1]) * patch, (g[2] - b[2]) * patch, ripple))
    rows = []
    for y in range(lh):
        v = (y + 0.5) / lh
        row = bytearray()
        for dr, dg, db, ripple in columns:
            a = strength * min(1.0, max(0.0, v + ripple * v)) ** 1.7
            row.extend((int(b[0] + dr * a), int(b[1] + dg * a), int(b[2] + db * a), 255))
        rows.append(row)
    small = photo(master, lw, lh, rows)
    return small.zoom(sx, sy)


def soft_light(master, width: int, height: int, period: int, base: str, gradient: Gradient, strength: float,
               step: tuple[int, int] = (4, 2), keep: Callable[[str], bool] | None = None) -> tk.PhotoImage:
    """Light in the gradient's colours as if out of focus behind what's in front: broad soft patches at different heights,
    laid on `base`. Like aurora(), it repeats every `period` pixels across (a multiple of step[0]) so it can slide without
    a seam, and is worked out small and enlarged. keep(colour): whether words can still be read on it; where the light
    would be too strong for that, it's held back (the bright colours more than the deep ones)."""
    sx, sy = step
    lw, lh, lp = -(-width // sx), -(-height // sy), max(1, period // sx)
    b = rgb(base)
    columns = []
    for x in range(lw):
        u = x / lp
        g = gradient.rgb_at(u)
        patch = 0.55 + 0.45 * math.sin(2 * math.pi * 2 * u + 0.8)  # two patches a period...
        middle = 0.4 + 0.24 * math.sin(2 * math.pi * u + 1.3)  # ...whose height drifts
        d = (g[0] - b[0], g[1] - b[1], g[2] - b[2])
        most = strength * patch
        if keep is not None and not keep(to_hex([int(b[i] + d[i] * most) for i in range(3)])):
            lo, hi = 0.0, most  # (the most it can be: found by halving)
            for _ in range(12):
                mid = (lo + hi) / 2
                lo, hi = (mid, hi) if keep(to_hex([int(b[i] + d[i] * mid) for i in range(3)])) else (lo, mid)
            most = lo
        columns.append((*d, most, middle))
    rows = []
    for y in range(lh):
        v = (y + 0.5) / lh
        row = bytearray()
        for dr, dg, db, a, middle in columns:
            a *= 0.45 + 0.55 * math.exp(-((v - middle) / 0.38) ** 2)
            row.extend((int(b[0] + dr * a), int(b[1] + dg * a), int(b[2] + db * a), 255))
        rows.append(row)
    return photo(master, lw, lh, rows).zoom(sx, sy)


# --------------------------------------------------------------------------- the clock


class Clock:
    """Runs a window's animations from one timer: tweens (a value from 0 to 1 over a set time) and loops
    (called every frame until stopped). With animations turned off, tweens jump straight to their end and
    loops never start.

    Frames come at even times: each is due a set time after the last was due, however long that one took. Windows'
    own timer ticks every 16 ms, which would make them uneven (and loops run at 21 a second instead of 30), so while
    anything moves it's asked for fine ticks (winapi.fine_timer), and given them back when it's done. Movements go
    at the screen's own pace, up to FASTEST; loops, which go on and on, at LOOPING. Where frames take long to draw, or
    the window isn't the one in use, loops go slower; where it can't be seen, they stop.

    What was just done comes first: while a movement runs (a press's ripple, a menu opening, a highlight fading), the loops
    (the light going round the panels, say) give way, going at BUSY at most and taking turns, a few to a frame, so every
    frame of the movement is quick to draw. And when the app has been busy (a window being built, a list filled), a movement
    carries on from where it was, rather than jumping ahead to where it would have been, or to its end.
    """

    FASTEST = 120  # frames a second, at most
    LOOPING = 60
    CALM = 30  # ...when nothing else has moved for CALM_AFTER seconds
    CALM_AFTER = 1.5
    AWAY = 20  # ...while another program's window is in use
    SHARE = 0.22  # of the time, at most, that loops may take up (if they needn't go slower than SLOWEST for it)
    SLOWEST = 15
    HIDDEN = 250  # ms between looks at whether the window can be seen again
    BUSY = 24  # frames a second, at most, for loops while a movement runs
    BUDGET = (0.006, 0.002)  # seconds a frame may give loops (the most overdue first; the rest go in the next): calm, busy
    STALL = 0.05  # a frame this much later than the last means the app was busy: movements don't jump

    def __init__(self, widget: tk.Misc, enabled: bool = True):
        self.widget = widget
        self.enabled = enabled
        self._tweens: dict[object, list] = {}
        self._loops: dict[object, list] = {}
        self._after: str | None = None
        self._due = 0.0  # when the next frame is due
        self._fine = False
        self._cost = 0.0  # seconds a frame takes, drawing included (smoothed)
        self._began = 0.0
        self._looped = 0.0  # when loops last ran
        self._moved = 0.0  # when something else last moved
        self._ticking = False  # a frame is being drawn, and will see to the next one itself
        self._rate = 0  # the screen's (0: not looked up yet)
        self._last_frame = 0.0  # when the last frame was drawn
        self._once: dict[object, Callable[[], None]] = {}  # things to draw in the next frame, once
        self._behind = False  # loops that were due had to wait for the next frame
        try:
            widget.bind("<Destroy>", self._gone, add="+")
        except tk.TclError:
            pass

    def _gone(self, event) -> None:
        """Its window is going: no frame is to come (one that was due would run on nothing)."""
        if event.widget is not self.widget:
            return
        if self._after is not None:
            try:
                self.widget.after_cancel(self._after)
            except tk.TclError:
                pass
            self._after = None
        self._tweens.clear()
        self._loops.clear()
        self._once.clear()
        self._set_fine(False)

    def tween(self, key: object, duration_ms: float, step: Callable[[float], None],
              done: Callable[[], None] | None = None, ease: Callable[[float], float] = ease_out) -> None:
        moving = bool(self._tweens)
        self._tweens.pop(key, None)
        if not self.enabled or duration_ms <= 0:
            step(1.0)
            if done is not None:
                done()
            return
        # The time starts at the first frame, not now: whatever the caller does next (filling a list, say)
        # mustn't eat the start of the movement and make it jump.
        self._tweens[key] = [None, duration_ms / 1000.0, step, done, ease]
        self._kick(soon=not moving)

    def loop(self, key: object, fn: Callable[[float], None], fps: int = 30, show: bool = False,
             widget: tk.Misc | None = None) -> bool:
        """fn(now) every frame. Returns False (and does nothing) when animations are off. `show`: it's the thing to
        look at (the startup animation), so it keeps its pace whatever else is going on. `widget`: what it draws on; while
        another of the app's windows is the one in use (a dialog, a menu), it goes at AWAY."""
        if not self.enabled:
            return False
        if key not in self._loops:
            top = None
            if widget is not None:
                try:
                    top = str(widget.winfo_toplevel())
                except tk.TclError:
                    return False
            self._loops[key] = [fn, 1.0 / fps, 0.0, show, top]
        self._kick()
        return True

    def soon(self, key: object, fn: Callable[[], None]) -> None:
        """fn() once, in the next frame: for drawing what follows the pointer, which moves far more often than a screen
        shows, in step with whatever else moves. (At once, with animations off.)"""
        if not self.enabled:
            self._call(fn)
            return
        self._once[key] = fn
        if self._ticking:
            return  # (the frame being drawn sees to the next)
        now = time.perf_counter()
        when = max(now + 0.001, self._last_frame + self.frame)
        if self._after is not None:
            if self._due <= when + 0.002:
                return
            try:
                self.widget.after_cancel(self._after)
            except tk.TclError:
                pass
            self._after = None
        try:
            self._after = self.widget.after(max(1, int((when - now) * 1000 + 0.3)), self._tick)
            self._due = when
        except tk.TclError:
            pass

    def stop(self, key: object) -> None:
        self._tweens.pop(key, None)
        self._loops.pop(key, None)
        self._once.pop(key, None)

    def running(self, key: object) -> bool:
        return key in self._tweens or key in self._loops

    def finish_all(self) -> None:
        """Jump every tween to its end (used when animations are turned off)."""
        for key in list(self._tweens):
            job = self._tweens.pop(key, None)
            if job:
                self._call(job[2], 1.0)
                if job[3] is not None:
                    self._call(job[3])
        self._loops.clear()
        for fn in list(self._once.values()):
            self._call(fn)
        self._once.clear()

    def _kick(self, soon: bool = False) -> None:
        """Make sure a frame is coming; `soon`, in the next few ms (a new movement starts at once, rather than
        waiting for the next of the slower frames that only loops need)."""
        if self._ticking:
            return  # (a second timer, started here, would never end: one movement often starts as another ends)
        if self._after is not None and soon and self._due - time.perf_counter() > 0.004:
            try:
                self.widget.after_cancel(self._after)
            except tk.TclError:
                pass
            self._after = None
        if self._after is None:
            try:
                self._after = self.widget.after(1, self._tick)
                self._due = time.perf_counter() + 0.001
            except tk.TclError:
                pass

    @staticmethod
    def _call(fn, *args) -> bool:
        try:
            fn(*args)
            return True
        except tk.TclError:
            return False  # its widget is gone
        except Exception:
            log.exception("Animation step failed")
            return False

    def _set_fine(self, fine: bool) -> None:
        if fine != self._fine:
            self._fine = fine
            from .. import winapi

            winapi.fine_timer(fine)

    @property
    def frame(self) -> float:
        """Seconds between frames while something moves: as the screen shows them."""
        if not self._rate:
            from .. import winapi

            self._rate = min(self.FASTEST, max(60, winapi.refresh_rate()))
        return 1.0 / self._rate

    def _loop_frame(self) -> float | None:
        """Seconds between frames while only loops run, or None where nobody can see them."""
        if any(job[3] for job in self._loops.values()):
            return self.frame
        try:
            top = self.widget.winfo_toplevel()
            if not top.winfo_viewable():
                return None
            away = self.widget.tk.call("focus") == ""
        except tk.TclError:
            return None
        calm = time.perf_counter() - self._moved > self.CALM_AFTER
        rate = self.AWAY if away else self.CALM if calm else self.LOOPING
        return max(1.0 / rate, min(1.0 / self.SLOWEST, self._cost / self.SHARE))

    def _drawn(self) -> None:
        """Everything the last frame changed is on the screen now."""
        took = min(0.25, time.perf_counter() - self._began)
        self._cost += (took - self._cost) * 0.1

    def _tick(self) -> None:
        self._after = None
        self._ticking = True
        try:
            step = self._frame_step()
        finally:
            self._ticking = False
        if step is None:
            self._set_fine(False)
            return
        self._set_fine(step < 0.1)
        self._due += step
        after = time.perf_counter()
        if self._due < after + 0.001:  # late: it goes on from now (but the events waiting get their turn)
            self._due = after + 0.001
        elif self._due > after + step:
            self._due = after + step
        try:
            self.widget.after_idle(self._drawn)
            self._after = self.widget.after(max(1, int((self._due - after) * 1000 + 0.3)), self._tick)
        except tk.TclError:
            self._after = None
            self._set_fine(False)

    def _focused(self) -> str | None:
        """The window in use, if it's one of the app's (its path), or None."""
        try:
            focus = self.widget.tk.call("focus")
            return str(self.widget.tk.call("winfo", "toplevel", focus)) if focus else None
        except tk.TclError:
            return None

    def _run_loops(self, now: float, pace: float, busy: bool) -> None:
        """The loops that are due, the most overdue first, as many as the frame has time for."""
        focused = self._focused() if any(job[4:5] and job[4] for job in self._loops.values()) else None
        due = []
        for key, job in self._loops.items():
            interval = job[1]
            if len(job) > 4 and job[4] is not None and job[4] != focused and not job[3]:
                interval = max(interval, 1.0 / self.AWAY)  # (in a window that isn't the one in use)
            if now - job[2] >= interval * 0.8:
                due.append(((now - job[2]) / interval if not job[3] else 1e9, key, job))
        due.sort(key=lambda d: -d[0])
        budget = self.BUDGET[1 if busy else 0]
        start = time.perf_counter()
        ran = False
        self._behind = False
        for _, key, job in due:
            if ran and not job[3] and time.perf_counter() - start > budget:
                self._behind = True  # (the rest in the next frame)
                break
            ran = True
            job[2] = now
            if not self._call(job[0], now) and self._loops.get(key) is job:
                del self._loops[key]
        if not self._behind:
            self._looped = now

    def _frame_step(self) -> float | None:
        """Draw a frame. Seconds until the next is due, or None when nothing moves any more."""
        now = self._began = time.perf_counter()
        gap, self._last_frame = now - self._last_frame, now
        if self._tweens:
            self._moved = now
            if self.STALL < gap < 30:  # busy meanwhile: what moves carries on from where it was
                for job in self._tweens.values():
                    if job[0] is not None:
                        job[0] += gap - self.frame
        if self._once:
            once, self._once = self._once, {}
            for fn in once.values():
                self._call(fn)
        for key, job in list(self._tweens.items()):
            if self._tweens.get(key) is not job:
                continue
            if job[0] is None:
                job[0] = now
            start, duration, step, done, ease = job
            t = min(1.0, (now - start) / duration)
            ok = self._call(step, ease(t))
            if not ok or t >= 1.0:
                if self._tweens.get(key) is job:
                    del self._tweens[key]
                if ok and done is not None:
                    self._call(done)
        pace = self._loop_frame() if self._loops else None
        if pace is not None:
            busy = bool(self._tweens)
            if busy and not any(job[3] for job in self._loops.values()):
                pace = max(pace, 1.0 / self.BUSY)  # (what moves now comes first)
            if self._behind or now - self._looped >= pace * 0.8:
                self._run_loops(now, pace, busy)
        if self._tweens or self._once:
            return self.frame
        if not self._loops:
            return None
        if pace is None:
            return self.HIDDEN / 1000
        if self._behind:
            return self.frame
        return max(pace, min(j[1] for j in self._loops.values()))


def clock_for(widget: tk.Misc) -> Clock:
    """The clock shared by every widget of a Tk application."""
    root = widget._root()
    clock = getattr(root, "_ds_clock", None)
    if clock is None:
        clock = Clock(root)
        root._ds_clock = clock
    return clock


def fade_window(clock: Clock, win: tk.Misc, start: float, end: float, ms: float,
                done: Callable[[], None] | None = None, key: object = None) -> None:
    """Fade a whole window's opacity (Windows supports it for any top-level window)."""

    def step(t: float) -> None:
        win.attributes("-alpha", start + (end - start) * t)

    clock.tween(key if key is not None else ("fade", str(win)), ms, step, done, ease=ease_out)
