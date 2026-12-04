"""Tiny anti-aliased images drawn in code: app icon, row progress pies, checkboxes, radio buttons.

Each image is supersampled 4x4; pixels fully outside the shape are transparent and edge pixels
are blended into the background colour they will sit on.
"""

from __future__ import annotations

import math
import tkinter as tk
from typing import Callable

Shader = Callable[[float, float], "str | None"]  # (x, y) in pixels -> colour or None (outside)


def _rgb(color: str) -> tuple[int, int, int]:
    return int(color[1:3], 16), int(color[3:5], 16), int(color[5:7], 16)


def blend(fg: str, bg: str, a: float) -> str:
    f, b = _rgb(fg), _rgb(bg)
    return "#%02x%02x%02x" % tuple(int(round(f[i] * a + b[i] * (1 - a))) for i in range(3))


def render(img: tk.PhotoImage, width: int, height: int, bg: str, shader: Shader, n: int = 4) -> tk.PhotoImage:
    img.blank()
    if (img.width(), img.height()) not in ((width, height), (0, 0)):  # (redrawn at another size)
        img.configure(width=width, height=height)
    bg_rgb = _rgb(bg)
    rows: list[str] = []
    transparent: list[tuple[int, int]] = []
    samples = n * n
    for y in range(height):
        row = []
        for x in range(width):
            r = g = b = 0
            hits = 0
            for j in range(n):
                for i in range(n):
                    color = shader(x + (i + 0.5) / n, y + (j + 0.5) / n)
                    if color is None:
                        r += bg_rgb[0]
                        g += bg_rgb[1]
                        b += bg_rgb[2]
                    else:
                        c = _rgb(color)
                        r += c[0]
                        g += c[1]
                        b += c[2]
                        hits += 1
            if hits == 0:
                transparent.append((x, y))
            row.append("#%02x%02x%02x" % (r // samples, g // samples, b // samples))
        rows.append("{" + " ".join(row) + "}")
    img.put(" ".join(rows), to=(0, 0))
    for x, y in transparent:
        img.transparency_set(x, y, True)
    return img


def _rounded_rect(x: float, y: float, x0: float, y0: float, x1: float, y1: float, r: float) -> bool:
    dx = max(x0 + r - x, x - (x1 - r), 0)
    dy = max(y0 + r - y, y - (y1 - r), 0)
    return x0 <= x <= x1 and y0 <= y <= y1 and dx * dx + dy * dy <= r * r


def _segment_distance(px: float, py: float, ax: float, ay: float, bx: float, by: float) -> float:
    vx, vy = bx - ax, by - ay
    t = max(0.0, min(1.0, ((px - ax) * vx + (py - ay) * vy) / (vx * vx + vy * vy)))
    return math.hypot(px - (ax + t * vx), py - (ay + t * vy))


def app_icon(master, size: int, accent: str, bg: str = "#000000") -> tk.PhotoImage:
    """Rounded square with a down arrow above a tray line."""
    s = float(size)

    def shader(x, y):
        if not _rounded_rect(x, y, 0, 0, s, s, s * 0.22):
            return None
        u, v = x / s, y / s
        shaft = 0.44 <= u <= 0.56 and 0.18 <= v <= 0.55
        head = 0.40 <= v <= 0.68 and abs(u - 0.5) <= (0.68 - v) * 1.05
        tray = 0.74 <= v <= 0.84 and 0.24 <= u <= 0.76
        return "#ffffff" if (shaft or head or tray) else accent

    return render(tk.PhotoImage(master=master, width=size, height=size), size, size, bg, shader)


def pie_image(master, size: int, width: int, cx: float, color: str, track: str, bg: str,
              fraction: float, check: str | None = None) -> tk.PhotoImage:
    """A progress pie: `fraction` of the disc in color (clockwise from 12 o'clock), the rest in track.

    width/cx give the image transparent margins, the only way to pad a Treeview row image.
    """
    r = size * 0.44
    cy = size / 2
    limit = fraction * 2 * math.pi

    def shader(x, y):
        dx, dy = x - cx, y - cy
        if dx * dx + dy * dy > r * r:
            return None
        if check is not None:
            # completed: a solid disc with a small tick
            d = min(_segment_distance(x, y, cx - r * 0.45, cy + r * 0.02, cx - r * 0.1, cy + r * 0.35),
                    _segment_distance(x, y, cx - r * 0.1, cy + r * 0.35, cx + r * 0.5, cy - r * 0.32))
            return check if d <= r * 0.13 else color
        if dx * dx + dy * dy >= (r * 0.80) ** 2:
            return color  # outline ring: the state colour shows even at 0%
        angle = math.atan2(dx, -dy) % (2 * math.pi)
        return color if angle <= limit else track

    return render(tk.PhotoImage(master=master, width=width, height=size), width, size, bg, shader)


def checkbox_image(master, size: int, kind: str, checked: bool, colors: dict, bg: str,
                   disabled: bool = False, gap: int = 0, img: tk.PhotoImage | None = None,
                   tick: float = 1.0, fill: float = 1.0) -> tk.PhotoImage:
    """gap adds transparent space to the right, separating the box from its label.

    tick and fill draw a ticked box part of the way there (the modern look draws the tick in): how much of
    the tick is drawn, from its left end, and how far the box has turned from its field colour to its own."""
    s = float(size)
    pad = s * 0.06
    border = max(1.0, s * 0.075)
    accent = colors["faint"] if disabled else colors["accent"]
    ink = "#ffffff" if disabled else colors.get("accent_text", "#ffffff")  # the tick's (dark on Modernized's orange)
    edge = colors.get("outline", colors["border"]) if not disabled else colors["surface2"]
    field = colors["field"]
    if fill < 1.0:
        accent = blend(accent, field, fill)

    if kind == "check":
        # The tick: down to the corner, then up; `tick` of the way along it.
        a, b, e = (s * 0.27, s * 0.52), (s * 0.43, s * 0.68), (s * 0.74, s * 0.34)
        first, second = math.dist(a, b), math.dist(b, e)
        drawn = tick * (first + second)
        u = min(1.0, drawn / first)
        a_end = b if u >= 1 else (a[0] + (b[0] - a[0]) * u, a[1] + (b[1] - a[1]) * u)
        v = min(1.0, max(0.0, (drawn - first) / second))
        b_end = e if v >= 1 else (b[0] + (e[0] - b[0]) * v, b[1] + (e[1] - b[1]) * v)

        def part(x, y, p, q):
            if p == q:
                return math.hypot(x - p[0], y - p[1])
            return _segment_distance(x, y, p[0], p[1], q[0], q[1])

        def shader(x, y):
            if not _rounded_rect(x, y, pad, pad, s - pad, s - pad, s * 0.2):
                return None
            if checked:
                if drawn <= 0:
                    return accent
                d = part(x, y, a, a_end)
                if v > 0:
                    d = min(d, part(x, y, b, b_end))
                return ink if d <= s * 0.07 else accent
            inner = _rounded_rect(x, y, pad + border, pad + border, s - pad - border, s - pad - border, s * 0.14)
            return field if inner else edge
    else:
        c = s / 2
        R = s / 2 - pad

        def shader(x, y):
            d = math.hypot(x - c, y - c)
            if d > R:
                return None
            if checked:
                if d <= R * 0.38:
                    return ink
                return accent
            return field if d <= R - border else edge

    img = img or tk.PhotoImage(master=master, width=size + gap, height=size)
    return render(img, size + gap, size, bg, shader)
