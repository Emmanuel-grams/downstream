"""Nine icon concepts for Downstream, as SVG masters on Microsoft's 48-unit grid.

    python design/icons/make_samples.py

writes svg/<n>-<name>.svg (24 px and up) and svg/<n>-<name>-small.svg (16 to 20 px: fewer, thicker shapes,
no shadows), and samples.html, which shows them at real sizes on light and dark.

Rules they're drawn to (Microsoft's app icon design and construction pages, and Apple's app icon page):
one literal idea; flat and straight-on; a few filled, overlapping layers; corners of 2 units outside and 1
inside; gradients at 120 degrees with the light at the top left and no more than two steps; shadows only
where one layer falls on another, and clipped to that layer; no lettering.
"""

from __future__ import annotations

from pathlib import Path

HERE = Path(__file__).resolve().parent

# Downstream's own gradient (theme.py: grad_a, grad_b, grad_c) with a lighter and a darker step of each.
# The middle step of each holds 3:1 against both a light (#f3f3f3) and a dark (#202020) taskbar.
V1, V2, V3 = "#9b78ff", "#7c4dff", "#6539ea"  # violet
B1, B2, B3 = "#4d8aff", "#3b6ff5", "#3059de"  # blue
C1, C2, C3 = "#38d0f4", "#0a94da", "#0b7cc6"  # cyan
INK = "#0b1240"


class Icon:
    """Collects an icon's definitions (gradients, clips) and its layers, with ids of its own."""

    def __init__(self, key: str):
        self.key, self.defs, self.body, self.n = key, [], [], 0

    def _id(self, kind: str) -> str:
        self.n += 1
        return f"{self.key}-{kind}{self.n}"

    def grad(self, *stops, box=(2, 2, 46, 46), angle=120) -> str:
        """A linear gradient over box: 120 degrees (from the top left, mostly downwards), 90 or 0; or, with
        angle=None, along the line box gives."""
        x0, y0, x1, y1 = box
        if angle == 120:
            cx, h = (x1 - x0) / 2, (y1 - y0)
            x0, x1 = x0 + cx * 0.42, x1 - cx * 0.42
        elif angle == 90:
            x1 = x0
        elif angle == 0:
            y1 = y0
        i = self._id("g")
        last = len(stops) - 1
        marks = "".join(f'<stop offset="{n / last:.3g}" stop-color="{s}"/>' if isinstance(s, str) else
                        f'<stop offset="{s[1]:.3g}" stop-color="{s[0]}"' + (f' stop-opacity="{s[2]}"' if len(s) > 2
                                                                           else "") + "/>"
                        for n, s in enumerate(stops))
        self.defs.append(f'<linearGradient id="{i}" gradientUnits="userSpaceOnUse" x1="{x0:.2f}" y1="{y0:.2f}" '
                         f'x2="{x1:.2f}" y2="{y1:.2f}">{marks}</linearGradient>')
        return f"url(#{i})"

    def clip(self, shape: str) -> str:
        i = self._id("c")
        self.defs.append(f'<clipPath id="{i}">{shape}</clipPath>')
        return f"url(#{i})"

    def add(self, *shapes: str) -> None:
        self.body += shapes

    def on(self, below: str, shape: str, dy=0.9, blur=0.95, strength=0.34) -> None:
        """A layer with its shadow, which falls only on the layer below (below: that layer's outline)."""
        f = self._id("f")
        self.defs.append(
            f'<filter id="{f}" x="-30%" y="-30%" width="160%" height="170%" color-interpolation-filters="sRGB">'
            f'<feDropShadow dx="0" dy="{dy}" stdDeviation="{blur}" flood-color="{INK}" flood-opacity="{strength}"/>'
            f'<feDropShadow dx="0" dy=".15" stdDeviation=".3" flood-color="{INK}" flood-opacity=".22"/></filter>')
        self.add(f'<g clip-path="{self.clip(below)}"><g filter="url(#{f})">{shape}</g></g>', shape)

    def svg(self, size: int | None = None) -> str:
        dim = f' width="{size}" height="{size}"' if size else ""
        return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 48 48"{dim}>'
                f'<defs>{"".join(self.defs)}</defs>{"".join(self.body)}</svg>')


def path(d: str, fill: str, extra: str = "") -> str:
    return f'<path d="{d}" fill="{fill}"{" " + extra if extra else ""}/>'


def rounded(d: str, fill: str, r: float = 2) -> str:
    """A polygon with its corners rounded: d is drawn r inside the outline wanted, and stroked."""
    return f'<path d="{d}" fill="{fill}" stroke="{fill}" stroke-width="{2 * r:g}" stroke-linejoin="round"/>'


def line(d: str, paint: str, width: float, cap="round") -> str:
    return (f'<path d="{d}" fill="none" stroke="{paint}" stroke-width="{width:g}" stroke-linecap="{cap}" '
            f'stroke-linejoin="round"/>')


def ribbon(curves, w0: float, w1: float) -> str:
    """The outline of a stream along cubic curves ((p0, c0, c1, p1), ...), w0 wide at its start and w1 at its end."""
    pts = []
    for p0, c0, c1, p1 in curves:
        for n in range(25):
            t, u = n / 24, 1 - n / 24
            x, y = (u ** 3 * p0[i] + 3 * u * u * t * c0[i] + 3 * u * t * t * c1[i] + t ** 3 * p1[i] for i in (0, 1))
            dx, dy = (3 * (u * u * (c0[i] - p0[i]) + 2 * u * t * (c1[i] - c0[i]) + t * t * (p1[i] - c1[i]))
                      for i in (0, 1))
            pts.append((x, y, dx, dy))
    a, b = [], []
    for n, (x, y, dx, dy) in enumerate(pts):
        w = (w0 + (w1 - w0) * n / (len(pts) - 1)) / 2
        length = (dx * dx + dy * dy) ** 0.5 or 1
        a.append(f"{x + dy / length * w:.2f} {y - dx / length * w:.2f}")
        b.append(f"{x - dy / length * w:.2f} {y + dx / length * w:.2f}")
    return "M" + " L".join(a + b[::-1]) + " Z"


# =========================================================================== 1. Confluence

def confluence(small: bool) -> Icon:
    """Three streams run together into one arrow: several connections, one file."""
    k = Icon("i1s" if small else "i1")
    flow = k.grad((V2, 0), (V2, .16), (B2, .5), (C2, .84), (C2, 1), box=(6, 24, 42, 24), angle=0)
    if small:
        k.add(line("M9 6 V13 C9 21 18 20 18 29", k.grad(V1, V2, box=(4, 2, 22, 28), angle=90), 6),
              line("M39 6 V13 C39 21 30 20 30 29", k.grad(C1, C2, box=(26, 2, 44, 28), angle=90), 6),
              line("M24 6 V29", k.grad(B1, B2, box=(20, 2, 28, 28), angle=90), 6),
              rounded("M5.5 27.5 H42.5 L24 43.6 Z", flow, 2.5))
        return k
    left, right = "M10 6.4 V11 C10 20.5 17 19 17 31", "M38 6.4 V11 C38 20.5 31 19 31 31"
    k.add(line(left, k.grad(V1, V2, box=(5, 3, 22, 29), angle=90), 7.8),
          line(right, k.grad(C1, C2, box=(26, 3, 43, 29), angle=90), 7.8))
    sides = ('<path d="M6.1 6.4a3.9 3.9 0 0 1 7.8 0V11C13.9 17.4 20.9 16 20.9 31H13.1C13.1 21.6 6.1 22.4 6.1 11Z'
             'M41.9 6.4a3.9 3.9 0 0 0-7.8 0V11C34.1 17.4 27.1 16 27.1 31H34.9C34.9 21.6 41.9 22.4 41.9 11Z"/>')
    k.on(sides, line("M24 6.4 V31", k.grad(B1, B2, box=(20, 3, 28, 29), angle=90), 7.8), dy=0, blur=.8, strength=.3)
    k.add(rounded("M6.6 28.4 H41.4 L24 43.4 Z", flow, 2))
    return k


# =========================================================================== 2. Riverbend

def riverbend(small: bool) -> Icon:
    """A stream winds down the tile and leaves as an arrow: the name, read literally."""
    k = Icon("i2s" if small else "i2")
    tile = '<rect x="2" y="2" width="44" height="44" rx="10"/>'
    k.add(tile.replace("/>", f' fill="{k.grad(C2, B2, V3)}"/>'))
    inside = k.clip(tile)
    if small:
        bend = (((14, 0), (14, 14), (34, 10), (34, 19.5)), ((34, 19.5), (34, 27), (24, 25), (24, 34)))
        k.add(f'<g clip-path="{inside}">{path(ribbon(bend, 6.5, 8), "#fff")}</g>',
              rounded("M14 32 H34 L24 41 Z", "#fff", 1.6))
        return k
    bend = (((13.5, 0), (13.5, 13.5), (35, 8.5), (35, 18.8)), ((35, 18.8), (35, 26.6), (24, 24.2), (24, 33)))
    bank = path(ribbon(bend, 9.5, 12), "#fff", 'fill-opacity=".13"')
    stream = path(ribbon(bend, 4.6, 8.2), "#fff")
    head = rounded("M13.6 31 H34.4 L24 40.8 Z", "#fff", 1.8)
    k.add(f'<g clip-path="{inside}">{bank}</g>')
    k.on(tile, f'<g clip-path="{inside}">{stream}</g>{head}', dy=.8, blur=1.1, strength=.26)
    return k


# =========================================================================== 3. Droplet

def droplet(small: bool) -> Icon:
    """A drop of the stream, with the download arrow inside it."""
    k = Icon("i3s" if small else "i3")
    drop = "M24 2.2 C24 2.2 8.2 18.4 8.2 30 A15.8 15.8 0 0 0 39.8 30 C39.8 18.4 24 2.2 24 2.2 Z"
    if small:
        k.add(path("M24 1 C24 1 5 15 5 28.5 A19 18.5 0 0 0 43 28.5 C43 15 24 1 24 1 Z",
                   k.grad(C2, B2, V2, box=(5, 2, 43, 47))),
              line("M24 16.5 V33", "#fff", 6, "butt"), line("M15.5 26 L24 34.5 L32.5 26", "#fff", 5.6, "butt"))
        return k
    k.add(path(drop, k.grad(C2, B2, V2, box=(8, 3, 40, 46))))
    facet = "M24 2.2 C24 2.2 39.8 18.4 39.8 30 A15.8 15.8 0 0 1 24 45.8 Z"
    k.add(path(facet, k.grad((V3, 0, 0.0), (V3, 1, 0.6), box=(24, 3, 40, 46), angle=90)),
          path("M24 2.2 C24 2.2 8.2 18.4 8.2 30 A15.8 15.8 0 0 0 11 39 C14 26 20 14 24 2.2 Z",
               k.grad((C1, 0, .85), (C1, 1, 0.0), box=(8, 3, 22, 40))))
    k.on(f'<path d="{drop}"/>', line("M24 19 V35", "#fff", 4.6) + line("M16.8 28.9 L24 36.1 L31.2 28.9", "#fff", 4.6))
    return k


# =========================================================================== 4. Fold

def fold(small: bool) -> Icon:
    """An arrow folded from one ribbon: flat planes, one over the other."""
    k = Icon("i4s" if small else "i4")
    if small:
        k.add('<rect x="18.5" y="2.5" width="11" height="30" rx="2" fill="%s"/>' % k.grad(B1, B2, angle=90),
              rounded("M4.8 23.5 L11.2 17.1 L30.4 36.3 L24 42.7 Z", k.grad(V2, V3), 2),
              rounded("M43.2 23.5 L36.8 17.1 L17.6 36.3 L24 42.7 Z",
                      k.grad((C1, 0), (C2, .5), (C3, 1), box=(42, 18, 20, 42), angle=None), 2))
        return k
    shaft = '<rect x="18.6" y="2.6" width="10.8" height="32" rx="2" %s/>'
    left = "M5.2 24.4 L11.4 18.2 L30.2 37 L24 43.2 Z"
    right = "M42.8 24.4 L36.6 18.2 L17.8 37 L24 43.2 Z"
    k.add(shaft % f'fill="{k.grad(B1, B2, (B3, 1), box=(18, 3, 30, 33), angle=90)}"')
    k.on(shaft % "", rounded(left, k.grad(V1, V2, V3, box=(4, 16, 32, 45), angle=120), 2), dy=-0.5, blur=1.2)
    # The right plane lies over both: its shadow falls on the left plane and the shaft.
    k.on('<path d="M3.2 24.4 11.4 16.2 32.2 37 24 45.2Z"/><rect x="18.6" y="2.6" width="10.8" height="32" rx="2"/>',
         rounded(right, k.grad((C1, 0), (C2, .55), (C3, 1), box=(41, 19, 20, 42), angle=None), 2), dy=0, blur=1.5, strength=0.45)
    return k


# =========================================================================== 5. Rapids

def rapids(small: bool) -> Icon:
    """Three chevrons rush down, each over the next: speed, and the way down."""
    k = Icon("i5s" if small else "i5")

    def chevron(y: float, w: float, t: float, d: float) -> str:
        """Half-width w, t thick, the middle d lower than the ends; drawn for rounded(), so 1.9 inside."""
        return (f"M{24 - w:g} {y:g} L24 {y + d:g} L{24 + w:g} {y:g} V{y + t:g} L24 {y + d + t:g} L{24 - w:g} {y + t:g} Z")

    if small:  # two, thick
        k.add(rounded(chevron(23.5, 17.5, 6.5, 12), k.grad(B2, V2, V3, box=(4, 22, 44, 46)), 2.4),
              rounded(chevron(5.5, 17.5, 6.5, 12), k.grad(C2, B2, box=(4, 3, 44, 26)), 2.4))
        return k
    layers = [(chevron(24.4, 19, 6.2, 12.2), k.grad(V1, V2, V3, box=(3, 22, 45, 46))),
              (chevron(14.6, 19, 6.2, 12.2), k.grad(B1, B2, B3, box=(3, 12, 45, 36))),
              (chevron(4.8, 19, 6.2, 12.2), k.grad((C1, 0), (C2, .42), (C3, 1), box=(3, 3, 45, 26)))]
    k.add(rounded(*layers[0], 2))
    for (below, _), (shape, paint) in zip(layers, layers[1:]):
        outline = f'<path d="{below}"/>'
        k.on(outline, rounded(shape, paint, 2), dy=1.0, blur=1.1, strength=.42)
    return k


# =========================================================================== 6. Plunge

def plunge(small: bool) -> Icon:
    """An arrow dives into the water: what comes down lands here."""
    k = Icon("i6s" if small else "i6")
    disc = '<circle cx="24" cy="24" r="22"/>'
    k.add(disc.replace("/>", f' fill="{k.grad(C2, B2, box=(2, 2, 46, 40))}"/>'))
    inside = k.clip(disc)
    if small:
        k.add(line("M24 8 V28", "#fff", 6), line("M15 20.5 L24 29.5 L33 20.5", "#fff", 6),
              f'<g clip-path="{inside}">' + path("M0 33 C8 28.5 16 37 24 33 S40 28.5 48 33 V48 H0 Z", V3) + "</g>")
        return k
    k.add(f'<g clip-path="{inside}">' + path("M0 25 C8 20.5 14 20.5 22 25 S38 29.5 48 23 V48 H0 Z",
                                             k.grad(B2, V2, box=(2, 20, 46, 46))) + "</g>")
    arrow = line("M24 8.5 V33", "#fff", 5.4) + line("M15.2 25.2 L24 34 L32.8 25.2", "#fff", 5.4)
    k.on(disc, arrow, dy=0.8, blur=1.0, strength=0.3)
    front = "M0 33.5 C7 28.5 14 28.5 22 32.6 S38 37.4 48 30.5 V48 H0 Z"
    k.add(f'<g clip-path="{inside}">' + path(front, k.grad((V2, 0, .8), (V3, 1, .97), box=(2, 28, 46, 46))) + "</g>")
    return k


# =========================================================================== 7. Parallel

def parallel(small: bool) -> Icon:
    """An arrow in five parallel strips: the file, fetched in parts at once."""
    k = Icon("i7s" if small else "i7")

    def strip(x0: float, x1: float, top: float, r: float) -> str:
        """A strip of the arrow between x0 and x1; its end follows the arrow's edges to the tip at (24, 46)."""
        a, b = x0 + r, x1 - r

        def end(x):
            return 46.6 - r * 1.35 - abs(x - 24) * .8

        mid = " L24 %.2f" % end(24) if a < 24 < b else ""
        return f"M{a:g} {top + r:g} H{b:g} V{end(b):.2f}{mid} L{a:g} {end(a):.2f} Z"

    if small:  # three strips, on whole pixels at 16 px (3 units to a pixel)
        for x0, x1, top, a, b in ((3, 15, 18, V1, V2), (18, 30, 3, B1, B2), (33, 45, 18, C2, C3)):
            k.add(rounded(strip(x0, x1, top, 1.2), k.grad(a, b, box=(x0, top, x1, 46), angle=90), 1.2))
        return k
    for x0, top, a, b in ((2.6, 20.6, V1, V2), (11.4, 2.6, "#8b7cff", "#5f4cf0"), (20.2, 2.6, B1, B2),
                          (29, 2.6, "#2fa4f2", "#1f7ae6"), (37.8, 20.6, C1, C2)):
        k.add(rounded(strip(x0, x0 + 7.6, top, 1.5), k.grad(a, b, box=(x0, top, x0 + 7.6, 44), angle=90), 1.5))
    return k


# =========================================================================== 8. Basin

def basin(small: bool) -> Icon:
    """Today's icon grown up: the arrow drops into a tray, behind its front edge."""
    k = Icon("i8s" if small else "i8")
    if small:
        k.add(line("M24 6 V24", k.grad(C2, B2, box=(12, 3, 36, 32)), 8, "round"),
              rounded("M13 19.5 H35 L24 30 Z", k.grad(C2, B2, box=(12, 3, 36, 32)), 2),
              line("M6.5 27 V36 Q6.5 41.5 12 41.5 H36 Q41.5 41.5 41.5 36 V27", k.grad(V2, V3), 7))
        return k
    back = '<path d="M3 25 a5 5 0 0 1 5-5 H40 a5 5 0 0 1 5 5 V38 a7 7 0 0 1-7 7 H10 a7 7 0 0 1-7-7 Z" %s/>'
    k.add(back % f'fill="{k.grad("#5a35d4", "#4522ad", box=(3, 19, 45, 45))}"')
    sky = k.grad(C1, C2, B2, box=(12, 3, 36, 36))
    arrow = line("M24 6 V24", sky, 8) + rounded("M13.4 21.4 H34.6 L24 32.4 Z", sky, 2.2)
    k.on(back % "", arrow, dy=1, blur=1.2, strength=.5)
    front = ("M3 33 a2 2 0 0 1 2-2 H15 c1.7 0 2.5 .8 3.2 2.1 1 1.9 2.9 2.9 5.8 2.9 s4.8-1 5.8-2.9 "
             "c.7-1.3 1.5-2.1 3.2-2.1 H43 a2 2 0 0 1 2 2 V38 a7 7 0 0 1-7 7 H10 a7 7 0 0 1-7-7 Z")
    shade = (back % "") + ('<path d="M20 6a4 4 0 0 1 8 0v13.2h6.6a2.2 2.2 0 0 1 1.5 3.8L25.5 34a2.2 2.2 0 0 1-3 0L11.9 23'
                           'a2.2 2.2 0 0 1 1.5-3.8H20z"/>')
    k.on(shade, path(front, k.grad(V1, V2, V2, box=(3, 30, 45, 46))), dy=-.7, blur=1.1, strength=.42)
    return k


# =========================================================================== 9. Arrival

def arrival(small: bool) -> Icon:
    """A document whose lower edge is the arrow: the file itself, on its way down."""
    k = Icon("i9s" if small else "i9")
    if small:
        k.add(rounded("M15 4.5 H27 L33 10.5 V26 H15 Z", k.grad(C1, C2, box=(13, 3, 35, 28)), 2),
              rounded("M6 25.5 H42 L24 43 Z", k.grad(B2, V3, box=(4, 23, 44, 46)), 2.2))
        return k
    page = "M13 7 a4 4 0 0 1 4-4 H27 L35 11 V33 H13 Z"
    k.add(path(page, k.grad((C1, 0), (C2, .6), (C3, 1), box=(13, 3, 35, 32))))
    k.on(f'<path d="{page}"/>', path("M27 3 L35 11 H29 a2 2 0 0 1-2-2 Z", k.grad("#e3fbff", C1, box=(27, 3, 35, 11))),
         dy=.7, blur=.7, strength=.35)
    k.on(f'<path d="{page}"/>', rounded("M6 25.4 H42 L24 43.2 Z", k.grad(B1, B2, V3, box=(4, 23, 44, 46)), 2.2),
         dy=-0.8, blur=1.2, strength=0.42)
    return k


CONCEPTS = [
    ("confluence", "Confluence", confluence, "Three streams join into one arrow: many connections, one file."),
    ("riverbend", "Riverbend", riverbend, "A stream winds down the tile and leaves as an arrow."),
    ("droplet", "Droplet", droplet, "A drop of the stream with the arrow inside."),
    ("fold", "Fold", fold, "An arrow folded from one ribbon."),
    ("rapids", "Rapids", rapids, "Three chevrons rush down, each over the next."),
    ("plunge", "Plunge", plunge, "An arrow dives into the water."),
    ("parallel", "Parallel", parallel, "An arrow in five strips: a file fetched in parts at once."),
    ("basin", "Basin", basin, "Today's arrow and tray, redrawn in layers."),
    ("arrival", "Arrival", arrival, "A document that turns into the arrow."),
]


def main() -> None:
    out = HERE / "svg"
    out.mkdir(exist_ok=True)
    for old in out.glob("*.svg"):
        old.unlink()
    for n, (name, _, draw, _) in enumerate(CONCEPTS, 1):
        (out / f"{n}-{name}.svg").write_text(draw(False).svg(), encoding="utf-8", newline="\n")
        (out / f"{n}-{name}-small.svg").write_text(draw(True).svg(), encoding="utf-8", newline="\n")
    (HERE / "samples.html").write_text(page(), encoding="utf-8", newline="\n")
    print(f"wrote {len(CONCEPTS) * 2} SVGs and samples.html")


def page() -> str:
    cards = []
    for n, (_, title, draw, why) in enumerate(CONCEPTS, 1):
        big = draw(False).svg(150)

        def sizes(bg: str) -> str:
            row = []
            for px in (48, 32, 24, 20, 16):
                row.append(draw(px < 24).svg(px))
            return f'<div class="bar {bg}">{"".join(row)}</div>'

        cards.append(f'<figure><div class="hero">{big}</div><figcaption><b>{n}</b><span><strong>{title}</strong>{why}'
                     f'</span></figcaption>{sizes("dark")}{sizes("light")}</figure>')
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>Downstream icon: nine samples</title>
<style>
:root {{ --bg:#f5f6fa; --card:#fff; --line:#e3e6ef; --text:#171a2b; --muted:#5d6379; }}
@media (prefers-color-scheme: dark) {{ :root {{ --bg:#12141d; --card:#1b1e2b; --line:#2b3042; --text:#eef0fa;
  --muted:#a1a8bf; }} }}
* {{ box-sizing:border-box }}
body {{ margin:0; padding:28px 16px; background:var(--bg); color:var(--text);
  font:14px/1.45 "Segoe UI Variable Text","Segoe UI",system-ui,sans-serif }}
main {{ max-width:1020px; margin:auto }}
h1 {{ font-size:22px; margin:0 0 4px; font-weight:600 }}
p {{ margin:0 0 20px; color:var(--muted) }}
.grid {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(270px,1fr)); gap:16px }}
figure {{ margin:0; background:var(--card); border:1px solid var(--line); border-radius:14px; overflow:hidden }}
.hero {{ display:grid; place-items:center; padding:26px 0 20px }}
figcaption {{ display:flex; gap:12px; padding:0 18px 16px; min-height:78px; color:var(--muted); font-size:13px }}
figcaption b {{ flex:none; width:26px; height:26px; border-radius:50%; background:var(--text); color:var(--card);
  display:grid; place-items:center; font-size:13px }}
figcaption strong {{ display:block; color:var(--text); font-size:15px; font-weight:600 }}
.bar {{ display:flex; align-items:center; justify-content:space-evenly; height:66px }}
.dark {{ background:#202020 }} .light {{ background:#f3f3f3 }}
</style></head><body><main>
<h1>Downstream icon: nine samples</h1>
<p>Each is shown large, then at 48, 32, 24, 20 and 16 pixels on a dark and a light taskbar.</p>
<div class="grid">{"".join(cards)}</div>
</main></body></html>
"""


if __name__ == "__main__":
    main()
