"""Nine app icon concepts for Downstream, drawn as members of the EG family (Freepad's and EG Player's icons).

    python design/icons/make_eg_samples.py [--png]

writes, for each round, <n>-<name>.svg and <n>-<name>-light.svg (the full artwork, 256 units) and a page that shows
each concept large and at taskbar sizes, on a dark and a light taskbar: eg/ and eg-samples.html (round one, nine
ideas), eg/river/ and eg-river-samples.html (round two, the River with more download). With --png it also renders
the pages to .png with Microsoft Edge (or Chrome), headless.

The language is the family's (Freepad's tools/draw_icon.py): a dark tile with continuous-curvature corners and a
soft highlight, an orange glow, one orange part, one grey part and one white part, each bevelled, and a white rim;
on Windows' light taskbar the same drawing sits on an orange tile with white and dark parts. Most concepts are split
down the middle by the white part, as the family's page is split by a pen and its play button by a playhead.

These are concepts: small sizes here are the full artwork scaled, without bevels below 32 px. The concept that is
picked gets drawings on whole pixels for 16 to 48 px and an .ico, as Freepad's and EG Player's have.
"""
import math
import os
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
OUT = HERE / "eg"
CL, CR = 109, 147  # the cut either side of a split, around a white part from 116 to 140


def f(v):
    return f"{v:.2f}".rstrip("0").rstrip(".")


def tile_path(inset=12.0, r=56.0):
    """Rounded square with continuous-curvature corners (the family's tile)."""
    w = 256 - 2 * inset
    curve = [(1.52866483, 0), (1.08849323, 0), (.86840689, 0), (.66993427, .065496), (.63149399, .074911),
             (.37282392, .16905899), (.16905899, .37282392), (.074911, .63149399), (0, .86840689), (0, 1.08849323),
             (0, 1.52866483)]

    def corner(turns):
        out = []
        for dx, dy in curve:
            x, y = w / 2 - dx * r, dy * r - w / 2
            for _ in range(turns):
                x, y = -y, x
            out.append(f"{f(x + 128)} {f(y + 128)}")
        return "L{} C{} {} {} L{} C{} {} {} C{} {} {}".format(*out)
    return "M" + " ".join(corner(k) for k in range(4))[1:] + " Z"


def poly(pts):
    """Polygon with a radius per corner: (x, y, r)."""
    out = []
    for i, (x, y, r) in enumerate(pts):
        (x0, y0, _), (x1, y1, _) = pts[i - 1], pts[(i + 1) % len(pts)]
        ax, ay, bx, by = x0 - x, y0 - y, x1 - x, y1 - y
        la, lb = math.hypot(ax, ay), math.hypot(bx, by)
        ang = math.acos(max(-1, min(1, (ax * bx + ay * by) / la / lb)))
        d = min(r / math.tan(ang / 2), la * .49, lb * .49)
        r = d * math.tan(ang / 2)
        out.append(f"{'L' if out else 'M'}{f(x + ax / la * d)} {f(y + ay / la * d)} A{f(r)} {f(r)} 0 0 "
                   f"{1 if ax * by - ay * bx < 0 else 0} {f(x + bx / lb * d)} {f(y + by / lb * d)}")
    return " ".join(out) + " Z"


def arrow(cx, top, bottom, sw, hw, hh, r=6):
    """A down arrow: shaft sw wide, head hw wide and hh high."""
    a, b, t = cx - sw / 2, cx + sw / 2, bottom - hh
    return poly([(a, top, r), (b, top, r), (b, t, r * .5), (cx + hw / 2, t, r), (cx, bottom, r * .8),
                 (cx - hw / 2, t, r), (a, t, r * .5)])


def pen(left, right, top, tip_top, bottom, r):
    """A stem standing on a point (the family's pen)."""
    c = (left + right) / 2
    return poly([(left, top, r), (right, top, r), (right, tip_top, r * .25), (c, bottom, r * .3), (left, tip_top, r * .25)])


def bar(x0, y0, x1, y1, t, r):
    """A rounded bar t thick along a line."""
    n = math.hypot(x1 - x0, y1 - y0)
    nx, ny = -(y1 - y0) / n * t / 2, (x1 - x0) / n * t / 2
    return poly([(x0 + nx, y0 + ny, r), (x1 + nx, y1 + ny, r), (x1 - nx, y1 - ny, r), (x0 - nx, y0 - ny, r)])


def fill(d):
    return f'<path d="{d}" fill="{{p}}"/>'


def stroke(d, w):
    return f'<path d="{d}" fill="none" stroke="{{p}}" stroke-width="{w}" stroke-linecap="round"/>'


def rect(x1, y1, x2, y2):
    return f"M{f(x1)} {f(y1)} H{f(x2)} V{f(y2)} H{f(x1)} Z"


LEFT, RIGHT = [rect(-40, -40, CL, 300)], [rect(CR, -40, 300, 300)]


def wave(c, a=14, x0=36, x1=220, n=4):
    """A wave through y=c from x0 to x1: n half-waves, a high (the river's)."""
    step = (x1 - x0) / n
    out = f"M{f(x0)} {f(c)} Q{f(x0 + step / 2)} {f(c - 2 * a)} {f(x0 + step)} {f(c)}"
    return out + "".join(f" T{f(x0 + step * k)} {f(c)}" for k in range(2, n + 1))


def above(c, a=10, n=8):
    """Everything above a wave through y=c, n half-waves across (for clips)."""
    return wave(c, a, -48, 304, n) + " L304 -40 L-48 -40 Z"


def below(c, a=10, n=8):
    return wave(c, a, -48, 304, n) + " L304 300 L-48 300 Z"


# Each concept: parts in painting order as (material, svg with {p} for its paint, box for its gradient, clips:
# None or paths the part is cut to, each in turn), and the centre of the orange glow. Materials: o orange, g grey,
# w white.

def tray():
    left = poly([(44, 118, 10), (74, 118, 10), (74, 176, 8), (110, 176, 4), (110, 206, 4), (44, 206, 22)])
    right = poly([(212, 118, 10), (212, 206, 22), (146, 206, 4), (146, 176, 4), (182, 176, 8), (182, 118, 10)])
    return [("g", fill(right), (146, 118, 212, 206), None), ("o", fill(left), (44, 118, 110, 206), None),
            ("w", fill(arrow(128, 24, 166, 24, 92, 52)), (82, 24, 174, 166), None)], (96, 150)


def ring():
    def arc(a0, a1, r=80):
        p = [(128 + r * math.sin(math.radians(a)), 128 - r * math.cos(math.radians(a))) for a in (a0, a1)]
        return f"M{f(p[0][0])} {f(p[0][1])} A{r} {r} 0 {1 if a1 - a0 > 180 else 0} 1 {f(p[1][0])} {f(p[1][1])}"
    gap = math.degrees((28 + 10) / 80) / 2
    return [("g", stroke(arc(240 + gap, 360 - gap), 28), (34, 34, 222, 222), None),
            ("o", stroke(arc(gap, 240 - gap), 28), (34, 34, 222, 222), None),
            ("w", fill(arrow(128, 78, 180, 22, 70, 42)), (93, 78, 163, 180), None)], (150, 146)


def split_arrow():
    body = fill(arrow(128, 40, 214, 116, 180, 90, 16))
    return [("g", body, (38, 40, 218, 214), RIGHT), ("o", body, (38, 40, 218, 214), LEFT),
            ("w", fill(pen(116, 140, 22, 200, 232, 8)), (116, 22, 140, 232), None)], (96, 128)


def chevrons():
    def chev(y, h=56, t=36):
        return poly([(44, y, 10), (128, y + h, 8), (212, y, 10), (212, y + t, 10), (128, y + h + t, 8), (44, y + t, 10)])
    return [("g", fill(chev(30)), (44, 30, 212, 122), None), ("o", fill(chev(78)), (44, 78, 212, 170), None),
            ("w", fill(poly([(56, 190, 12), (200, 190, 12), (200, 214, 12), (56, 214, 12)])), (56, 190, 200, 214), None)
            ], (128, 132)


def fold():
    return [("o", fill(bar(50, 110, 140, 200, 40, 12)), (36, 96, 154, 214), None),
            ("g", fill(bar(206, 110, 116, 200, 40, 12)), (102, 96, 220, 214), None),
            ("w", fill(bar(128, 30, 128, 150, 32, 14)), (112, 30, 144, 150), None)], (92, 158)


def folder():
    back = poly([(40, 62, 14), (96, 62, 10), (114, 82, 8), (216, 82, 14), (216, 206, 16), (40, 206, 16)])
    front = poly([(32, 128, 12), (224, 128, 12), (212, 206, 16), (44, 206, 16)])
    return [("g", fill(back), (40, 62, 216, 206), None), ("w", fill(arrow(128, 22, 140, 26, 88, 48)), (84, 22, 172, 140), None),
            ("o", fill(front), (32, 128, 224, 206), None)], (112, 170)


def drop():
    d = "M128 24 C146 54 186 98 186 140 A58 58 0 0 1 70 140 C70 98 110 54 128 24 Z"
    ripple = '<ellipse cx="128" cy="198" rx="92" ry="20" fill="none" stroke="{p}" stroke-width="12"/>'
    return [("g", ripple, (30, 172, 226, 224), None), ("o", fill(d), (70, 24, 186, 198), None),
            ("w", fill(arrow(128, 88, 176, 20, 60, 36)), (98, 88, 158, 176), None)], (128, 140)


def river():
    return [("g", stroke(wave(134), 26), (23, 107, 233, 161), LEFT), ("g", stroke(wave(134), 26), (23, 107, 233, 161), RIGHT),
            ("o", stroke(wave(86), 26), (23, 59, 233, 113), LEFT), ("o", stroke(wave(86), 26), (23, 59, 233, 113), RIGHT),
            ("w", fill(arrow(128, 24, 216, 24, 76, 48)), (90, 24, 166, 216), None)], (100, 106)


def cloud():
    c = ('<circle cx="146" cy="98" r="48" fill="{p}"/><circle cx="92" cy="116" r="32" fill="{p}"/>'
         '<rect x="44" y="112" width="168" height="60" rx="30" fill="{p}"/>')
    return [("g", c, (44, 50, 212, 172), RIGHT), ("o", c, (44, 50, 212, 172), LEFT),
            ("w", fill(arrow(128, 88, 218, 24, 76, 46)), (90, 88, 166, 218), None)], (96, 124)


def waves(mat, c, a=14, w=26, x0=36, x1=220, n=4, cut=(CL, CR)):
    """A river's wave as a part, split at the cut (or whole, with cut None)."""
    d, box = stroke(wave(c, a, x0, x1, n), w), (x0 - w / 2, c - a - w / 2, x1 + w / 2, c + a + w / 2)
    if not cut:
        return [(mat, d, box, None)]
    return [(mat, d, box, [rect(-40, -40, cut[0], 300)]), (mat, d, box, [rect(cut[1], -40, 300, 300)])]


# Round two: the River, with more of the download in it.

def r_tray():
    u = poly([(46, 140, 10), (70, 140, 10), (70, 190, 8), (186, 190, 8), (186, 140, 10), (210, 140, 10),
              (210, 214, 22), (46, 214, 22)])
    return [*waves("g", 100, 12, 22), *waves("o", 58, 12, 22), ("w", fill(u), (46, 140, 210, 214), None),
            ("w", fill(arrow(128, 20, 176, 24, 84, 48)), (86, 20, 170, 176), None)], (100, 80)


def r_head():
    return [*waves("g", 110, 14, 24), *waves("o", 64, 14, 24),
            ("w", fill(arrow(128, 22, 222, 26, 150, 80, 8)), (53, 22, 203, 222), None)], (100, 86)


def r_current():
    def pulled(c):
        return (f"M36 {c} Q56 {c - 24} 76 {c} C92 {c + 14} 112 {c + 30} 128 {c + 48} "
                f"M220 {c} Q200 {c - 24} 180 {c} C164 {c + 14} 144 {c + 30} 128 {c + 48}")
    parts = []
    for mat, c in (("g", 108), ("o", 60)):
        box = (24, c - 24, 232, c + 60)
        parts += [(mat, stroke(pulled(c), 24), box, LEFT), (mat, stroke(pulled(c), 24), box, RIGHT)]
    return parts + [("w", fill(arrow(128, 22, 214, 24, 84, 50)), (86, 22, 170, 214), None)], (96, 96)


def r_layers():
    a, box = fill(arrow(128, 26, 226, 100, 196, 92, 16)), (30, 26, 226, 226)
    return [("g", a, box, [above(78, 7, 12)]), ("o", a, box, [below(90, 7, 12), above(134, 7, 12)]),
            ("w", a, box, [below(146, 7, 12)])], (100, 116)


def r_level():
    ring_ = '<circle cx="128" cy="128" r="84" fill="none" stroke="{p}" stroke-width="18"/>'
    water = '<circle cx="128" cy="128" r="66" fill="{p}"/>'
    return [("g", ring_, (35, 35, 221, 221), None), ("o", water, (62, 136, 194, 194), [below(142, 8, 10)]),
            ("w", fill(arrow(128, 64, 168, 22, 70, 42)), (93, 64, 163, 168), None)], (128, 168)


def r_landing():
    return [*waves("g", 196, 14, 24), *waves("o", 152, 14, 24),
            ("w", fill(arrow(128, 22, 122, 32, 108, 54, 8)), (74, 22, 182, 122), None)], (100, 158)


def r_cloud():
    c = ('<circle cx="146" cy="78" r="42" fill="{p}"/><circle cx="98" cy="94" r="28" fill="{p}"/>'
         '<rect x="54" y="90" width="148" height="50" rx="25" fill="{p}"/>')
    return [("g", c, (54, 36, 202, 140), None), *waves("o", 196, 12, 24),
            ("w", fill(arrow(128, 92, 178, 24, 70, 42)), (93, 92, 163, 178), None)], (128, 190)


def r_drop():
    d = "M128 22 C144 48 176 84 176 118 A48 48 0 0 1 80 118 C80 84 112 48 128 22 Z"
    return [*waves("g", 192, 12, 22, cut=(92, 164)), ("o", fill(d), (80, 22, 176, 166), None),
            ("w", fill(arrow(128, 70, 148, 18, 50, 30)), (103, 70, 153, 148), None)], (128, 120)


def r_wavy():
    shaft = "M128 20 Q148 36 128 52 T128 84 T128 116"
    return [*waves("g", 204, 10, 20), ("o", stroke(shaft, 26), (100, 20, 156, 116), None),
            ("w", fill(poly([(68, 112, 10), (188, 112, 10), (128, 180, 10)])), (68, 112, 188, 180), None)], (128, 80)


RIVERS = [
    ("tray", "Tray", "The river's arrow lands in a tray: the download glyph, in white, through the waves.", r_tray),
    ("broad-head", "Broad head", "The river's waves over a broad arrowhead, so the download reads first.", r_head),
    ("current", "Current", "The waves are pulled down round the arrow, into chevrons.", r_current),
    ("layers", "Layers", "A broad arrow, cut by two waves into grey, orange and white.", r_layers),
    ("level", "Level", "The arrow drops into rising water: progress as a water level.", r_level),
    ("landing", "Landing", "A big arrow comes down onto the split river.", r_landing),
    ("cloud", "Cloud", "From a cloud, down into the river.", r_cloud),
    ("drop", "Drop", "A drop with an arrow in it falls into the river.", r_drop),
    ("wavy-arrow", "Wavy arrow", "The stream is the arrow's shaft, and it lands in the river.", r_wavy),
]


CONCEPTS = [
    ("tray", "Tray", "An arrow lands in a tray split down the middle: the family's split, as a download.", tray),
    ("ring", "Ring", "A progress ring, done in orange and still to come in grey, round an arrow.", ring),
    ("split-arrow", "Split arrow", "A broad arrow split by a white stem, as Freepad's page is split by its pen.", split_arrow),
    ("chevrons", "Chevrons", "Two chevrons flow down onto a line: downstream.", chevrons),
    ("fold", "Fold", "Today's mark in the family's materials: two arms fold under a white bar.", fold),
    ("folder", "Folder", "An arrow drops behind the front of a folder: where downloads go.", folder),
    ("drop", "Drop", "A drop with an arrow lands in a ripple.", drop),
    ("river", "River", "An arrow falls through a river, splitting its waves.", river),
    ("cloud", "Cloud", "An arrow comes out of a split cloud.", cloud),
]


class Svg:
    def __init__(self, uid):
        self.uid, self.defs, self.n = uid, "", 0

    def _add(self, tag, attrs, inner):
        self.n += 1
        self.defs += f'<{tag} id="{self.uid}{self.n}" {attrs}>{inner}</{tag}>'
        return f"url(#{self.uid}{self.n})"

    @staticmethod
    def _stops(stops):
        return "".join(f'<stop offset="{o}" stop-color="{c}" stop-opacity="{(a or [1])[0]}"/>' for o, c, *a in stops)

    def linear(self, stops, x1, y1, x2, y2):
        return self._add("linearGradient",
                         f'gradientUnits="userSpaceOnUse" x1="{f(x1)}" y1="{f(y1)}" x2="{f(x2)}" y2="{f(y2)}"',
                         self._stops(stops))

    def radial(self, stops, cx, cy, r):
        return self._add("radialGradient", f'gradientUnits="userSpaceOnUse" cx="{cx}" cy="{cy}" r="{r}"',
                         self._stops(stops))

    def clip(self, inner):
        return self._add("clipPath", "", inner)

    def blur(self, sd):
        return self._add("filter", 'filterUnits="userSpaceOnUse" x="-60" y="-60" width="376" height="376" '
                         'color-interpolation-filters="sRGB"', f'<feGaussianBlur stdDeviation="{sd}"/>')

    def bevel(self, lo, hi_op, lo_op, sh, shc="#000", d=1.0, sdy=6, sblur=7):
        """Lit top edge, shaded bottom edge and two drop shadows (contact + ambient)."""
        def edge(dx, dy, color, op, name):
            return (f'<feOffset in="b" dx="{f(dx)}" dy="{f(dy)}" result="o"/><feComposite in="SourceAlpha" in2="o" '
                    f'operator="out" result="m"/><feFlood flood-color="{color}" flood-opacity="{op}"/>'
                    f'<feComposite in2="m" operator="in" result="{name}"/>')

        def shadow(blur, dy, op, name):
            return (f'<feGaussianBlur in="SourceAlpha" stdDeviation="{blur}"/><feOffset dy="{dy}" result="s"/>'
                    f'<feFlood flood-color="{shc}" flood-opacity="{op:.2f}"/><feComposite in2="s" operator="in" '
                    f'result="{name}"/>')
        return self._add(
            "filter", 'filterUnits="userSpaceOnUse" x="-40" y="-40" width="336" height="336" '
                      'color-interpolation-filters="sRGB"',
            f'<feGaussianBlur in="SourceAlpha" stdDeviation="{f(1.3 * d)}" result="b"/>'
            + edge(.6 * d, 2.4 * d, "#fff", hi_op, "hi") + edge(-.6 * d, -3.12 * d, lo, lo_op, "lo")
            + shadow(sblur, sdy, sh, "sa") + shadow(1.6, 1.6, sh * .7, "sb")
            + '<feMerge>' + "".join(f'<feMergeNode in="{n}"/>' for n in ("sa", "sb", "SourceGraphic", "lo", "hi"))
            + '</feMerge>')


def draw(concept, size, light=False, uid="a"):
    """SVG source of a concept at this size."""
    s = Svg(uid)
    parts, (gx, gy) = concept()
    u = 256 / size
    small = size < 48
    fx = size >= 32  # bevels, shadows and the glow need room
    tile = tile_path(12 if size >= 48 else 6 if size >= 32 else 0, 56 if size > 24 else 52)

    def paint(mat, box):
        x1, y1, x2, y2 = box
        cx = (x1 + x2) / 2
        if light:
            if mat == "o":
                return s.linear([(0, "#fff"), (1, "#ffeadf")], cx, y1, cx, y2), s.bevel("#e9b79f", 1, .6, .42, "#8a1e00"), 1
            if mat == "g":
                return "#fff", None, .5 if small else .42
            return (s.linear([(0, "#3a3a41"), (1, "#17171a")], cx, y1, cx, y2),
                    s.bevel("#000", .35, .4, .4, "#7a1a00", d=.7, sdy=3, sblur=4), 1)
        if mat == "o":
            return (s.linear([(0, "#ffb070"), (.45, "#ff7a3d"), (1, "#ee4a1c")], cx - 30, y1, cx + 30, y2),
                    s.bevel("#8a1e00", .75, .55, .5), 1)
        if mat == "g":
            grey = [(0, "#8d8d98"), (1, "#5a5a64")] if not small else [(0, "#a0a0ab"), (1, "#74747f")]
            return s.linear(grey, cx, y1, cx, y2), s.bevel("#000", .35, .45, .45), 1
        return (s.linear([(0, "#fff"), (1, "#c4c4cd" if not small else "#dcdce2")], cx, y1, cx, y2),
                s.bevel("#5c5c68", .9, .5, .55, d=.7, sdy=3, sblur=4), 1)

    b = ""
    if light:
        b += f'<path d="{tile}" fill="{s.linear([(0, "#ffb066"), (.45, "#ff7a3d"), (1, "#e23a1c")], 60, 6, 196, 250)}"/>'
        b += f'<path d="{tile}" fill="{s.radial([(0, "#fff", .22), (1, "#fff", 0)], 84, 0, 180)}"/>'
        rim = s.linear([(0, "#fff", .75), (.4, "#fff", .16), (.7, "#fff", .06), (1, "#fff", .34)], 40, 10, 216, 246)
    else:
        b += f'<path d="{tile}" fill="{s.linear([(0, "#3a3a41"), (.45, "#222226"), (1, "#131315")], 128, 10, 128, 246)}"/>'
        b += f'<path d="{tile}" fill="{s.radial([(0, "#fff", .10), (1, "#fff", 0)], 96, 0, 190)}"/>'
        rim = s.linear([(0, "#fff", .62), (.35, "#fff", .16), (.65, "#fff", .10), (1, "#fff", .34)] if not small else
                       [(0, "#fff", .5), (.4, "#fff", .22), (.7, "#fff", .18), (1, "#fff", .34)], 40, 10, 216, 246)
        if fx:
            b += f'<ellipse cx="{gx}" cy="{gy}" rx="62" ry="66" fill="#ff6a2b" opacity=".30" filter="{s.blur(26)}"/>'
    for mat, inner, box, clip in parts:
        p, filt, op = paint(mat, box)
        body = inner.replace("{p}", p)
        for d in clip or ():
            body = f'<g clip-path="{s.clip(f"<path d=\"{d}\"/>")}">{body}</g>'
        attrs = (f' filter="{filt}"' if filt and fx else "") + (f' opacity="{op}"' if op != 1 else "")
        b += f"<g{attrs}>{body}</g>"
    b += f'<path d="{tile}" fill="none" stroke="{rim}" stroke-width="{f(max(6, 2 * u * (.75 if size > 24 else .9)))}"/>'
    clip = s.clip(f'<path d="{tile}"/>')
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{size}" height="{size}" viewBox="0 0 256 256">'
            f'<defs>{s.defs}</defs><g clip-path="{clip}">{b}</g></svg>')


LADDER = (64, 48, 32, 24, 16)


def page(concepts, title, lede, tag):
    cards = ""
    for n, (key, name, idea, concept) in enumerate(concepts, 1):
        uid = f"{tag}{n}"
        strip = lambda light: "".join(f'<span class="i">{draw(concept, z, light, f"{uid}{"l" if light else "d"}{z}_")}</span>'
                                      for z in LADDER)
        cards += f"""
<section class="card">
  <header><span class="n">{n}</span><h2>{name}</h2></header>
  <p>{idea}</p>
  <div class="heroes"><span class="i">{draw(concept, 160, False, f"{uid}h_")}</span>
    <span class="i">{draw(concept, 160, True, f"{uid}hl_")}</span></div>
  <div class="strip dark">{strip(False)}</div>
  <div class="strip light">{strip(True)}</div>
</section>"""
    return f"""<!doctype html>
<html lang="en"><meta charset="utf-8"><title>{title}</title>
<style>
  body {{ margin: 0; padding: 32px 32px 40px; background: #151517; color: #e6e6ea; font: 13px/1.45 "Segoe UI", sans-serif; }}
  h1 {{ font-size: 20px; font-weight: 600; margin: 0 0 4px; }}
  .lede {{ color: #a0a0aa; margin: 0 0 24px; max-width: 900px; }}
  .grid {{ display: grid; grid-template-columns: repeat(3, 420px); gap: 16px; }}
  .card {{ background: #1a1a1d; border: 1px solid #26262a; border-radius: 10px; padding: 16px; }}
  header {{ display: flex; align-items: center; gap: 10px; }}
  .n {{ width: 24px; height: 24px; border-radius: 12px; background: #ff7a3d; color: #17120f; font-weight: 600;
        display: grid; place-items: center; font-size: 13px; }}
  h2 {{ font-size: 15px; font-weight: 600; margin: 0; }}
  p {{ color: #a0a0aa; margin: 6px 0 12px; min-height: 38px; }}
  .heroes {{ display: flex; gap: 16px; justify-content: center; padding: 8px 0 14px; }}
  .i {{ line-height: 0; display: inline-block; }}
  .strip {{ display: flex; align-items: center; justify-content: space-around; height: 80px; border-radius: 6px; }}
  .strip + .strip {{ margin-top: 8px; }}
  .dark {{ background: #202020; }}
  .light {{ background: #f3f3f3; }}
</style>
<h1>{title}</h1>
<p class="lede">{lede} Each shows large on its dark and light tiles, then at 64, 48, 32, 24 and 16 px on a dark and a
light taskbar. Small sizes are the large drawing scaled; the one picked gets its own pixel-fitted drawings for 16 to
48 px.</p>
<div class="grid">{cards}
</div>
</html>
"""


def browser():
    for base in (os.environ.get("ProgramFiles(x86)", ""), os.environ.get("ProgramFiles", ""),
                 os.environ.get("LOCALAPPDATA", "")):
        for exe in (r"Microsoft\Edge\Application\msedge.exe", r"Google\Chrome\Application\chrome.exe"):
            if base and os.path.exists(os.path.join(base, exe)):
                return os.path.join(base, exe)
    sys.exit("Microsoft Edge or Chrome is needed to render the page")


ROUNDS = (
    ("eg-samples", "eg", CONCEPTS, "Downstream: nine icons in the EG style",
     "The family's tile, orange glow and orange, grey and white parts, as in Freepad and EG Player."),
    ("eg-river-samples", "eg/river", RIVERS, "Downstream: the River, with more download",
     "Round two, from the River (an arrow falling through a split river): each brings the download forward."),
)


def main():
    for name, folder, concepts, title, lede in ROUNDS:
        out = HERE / folder
        out.mkdir(parents=True, exist_ok=True)
        for n, (key, _name, _idea, concept) in enumerate(concepts, 1):
            (out / f"{n}-{key}.svg").write_text(draw(concept, 256, False, "d"), encoding="utf-8", newline="\n")
            (out / f"{n}-{key}-light.svg").write_text(draw(concept, 256, True, "l"), encoding="utf-8", newline="\n")
        html = HERE / f"{name}.html"
        html.write_text(page(concepts, title, lede, name[3]), encoding="utf-8", newline="\n")
        print("wrote", html)
        if "--png" in sys.argv:
            shot = HERE / f"{name}.png"
            with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
                subprocess.run([browser(), "--headless=new", "--disable-gpu", "--no-first-run", "--hide-scrollbars",
                                f"--user-data-dir={Path(tmp, 'profile')}", "--force-device-scale-factor=1",
                                "--window-size=1388,1660", f"--screenshot={shot}", html.as_uri()], check=True,
                               timeout=120, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            print("wrote", shot)


if __name__ == "__main__":
    main()
