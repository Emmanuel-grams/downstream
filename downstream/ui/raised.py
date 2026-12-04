"""Panels standing on the window's backdrop.

In the modern look a panel is raised: rounded, with a soft shadow under it and its edge lit from above (modern.Card is one).
Here one is drawn on any canvas, at any size, from a small picture of it cut in nine: the corners as they are, the top and
bottom edges stretched (copies Tk makes), the sides as runs of one colour and the middle a rectangle, all solid, so they cost
Tk next to nothing to draw. In Modernized a panel is rounded but flat, as the EG apps' cards: no shadow, no light, a
hairline round it. In the legacy look it is a rectangle with a border.

A picture can be shown inside a panel, moving or not (the downloads page's banner has light drifting in it): over_rows() gives
what's laid over it there, the panel's edge and its surface fading in over the picture, so the two make one solid picture.

Clear, a panel stands on something that isn't one colour (light drifting behind the downloads page): its shadow is see-through
there, darkening whatever is under it, and so is what's round its corners. (Its sides are then pictures too.)
"""

from __future__ import annotations

import collections
import tkinter as tk
from typing import Callable

from . import fx

RADIUS = 10  # px at 100 %, as the cards'
BLUR, DROP = 8, 2  # the shadow's softness, and how far it falls below


def _shared(master: tk.Misc) -> collections.OrderedDict:
    """The panels' pictures already cut, kept with the window they're in (pictures belong to its Tk)."""
    root = master._root()
    cache = root.__dict__.get("_ds_raised")
    if cache is None:
        cache = root._ds_raised = collections.OrderedDict()
    return cache


class Raised:
    def __init__(self, master: tk.Misc, theme, top: int | None = None, bottom: int | None = None, clear: bool = False):
        """top, bottom: less room for the shadow there. clear: see-through round it (see above)."""
        c, px = theme.c, theme.px
        flat = getattr(theme, "modernized", False)
        self.master, self.modern, self.clear = master, theme.modern or flat, clear
        self.radius = px(RADIUS)
        self.blur, self.drop = (1, 0) if flat else (px(BLUR), px(DROP))
        b, d = self.blur, self.drop
        if flat:  # (no shadow: a pixel round it, for the soft edge)
            top = bottom = None
        self.margins = (b, b - d if top is None else top, b, b + d if bottom is None else bottom)  # left, top, right, bottom
        self.surface, self.edge = c["surface"], c.get("line", c["border"]) if flat else c["border"]
        self.lit = self.edge if flat else fx.mix(self.edge, c["text"], 0.20) if theme.dark else fx.mix(self.edge, "#ffffff", 0.6)
        self.shade, self.strength = ((0, 0, 0), 0.55) if theme.dark else (fx.rgb("#1b2140"), 0.11)
        if flat:
            self.strength = 0.0
        self.back = fx.rgb(c["bg"])
        self.line = max(1.0, theme.scale)  # the edge line's width
        self._rings: dict[float, tuple] = {}
        self._tile: tk.PhotoImage | None = None
        self._edges: collections.OrderedDict[tuple, tk.PhotoImage] = collections.OrderedDict()
        self._side_pics: collections.OrderedDict[tuple, tk.PhotoImage] = collections.OrderedDict()

    # ---- its pixels

    def ring(self, down: float) -> tuple:
        """The edge line's colour, `down` pixels below the panel's top: lit along the top, its own by the corners' middle."""
        key = min(1.0, max(0.0, down / (self.radius + 1)))
        found = self._rings.get(key)
        if found is None:
            found = self._rings[key] = fx.rgb(fx.mix(self.lit, self.edge, key))
        return found

    def at(self, x: float, y: float, cx: float, cy: float, hw: float, hh: float) -> tuple[float, float, tuple, float]:
        """At (x, y), of a panel centred at (cx, cy) with half its size (hw, hh): how much of the pixel the panel covers, how
        much of that is its edge line, what's beneath it (the backdrop, in the shadow), and how dark the shadow is."""
        d = fx._rounded_sdf(x, y, cx, cy, hw, hh, self.radius)
        cover = min(1.0, max(0.0, 0.5 - d))
        line = min(1.0, max(0.0, d + self.line + 0.5)) if cover > 0 else 0.0
        ds = fx._rounded_sdf(x, y - self.drop, cx, cy, hw, hh, self.radius)
        k = min(1.0, max(0.0, ds / self.blur))
        sa = self.strength * (1 - k) ** 2 if ds > -self.blur else self.strength
        shade, back = self.shade, self.back
        return cover, line, (shade[0] * sa + back[0] * (1 - sa), shade[1] * sa + back[1] * (1 - sa),
                             shade[2] * sa + back[2] * (1 - sa)), sa

    def rows(self, w: int, h: int, box: tuple[float, float, float, float]) -> list[bytearray]:
        """A w×h picture of a panel whose edges are at box (x0, y0, x1, y1), on the backdrop: solid (or, clear, see-through
        round it)."""
        x0, y0, x1, y1 = box
        cx, cy, hw, hh = (x0 + x1) / 2, (y0 + y1) / 2, (x1 - x0) / 2, (y1 - y0) / 2
        s = fx.rgb(self.surface)
        shade, clear = self.shade, self.clear
        rows = []
        for y in range(h):
            py = y + 0.5
            ring = self.ring(py - y0)
            row = bytearray()
            for x in range(w):
                cover, m, under, sa = self.at(x + 0.5, py, cx, cy, hw, hh)
                col = [s[i] + (ring[i] - s[i]) * m for i in range(3)]
                if clear:  # (the panel over its shadow, over whatever is there)
                    out = (1 - cover) * sa
                    a = cover + out
                    if a <= 0.0:
                        row.extend(b"\0\0\0\0")
                        continue
                    row.extend((min(255, int((col[0] * cover + shade[0] * out) / a + 0.5)),
                                min(255, int((col[1] * cover + shade[1] * out) / a + 0.5)),
                                min(255, int((col[2] * cover + shade[2] * out) / a + 0.5)), min(255, int(round(255 * a)))))
                    continue
                row.extend((int(col[0] * cover + under[0] * (1 - cover)), int(col[1] * cover + under[1] * (1 - cover)),
                            int(col[2] * cover + under[2] * (1 - cover)), 255))
            rows.append(row)
        return rows

    def tile_rows(self) -> list[bytearray]:
        """The whole panel, as small as it can be: what it's cut from."""
        ml, mt, mr, mb = self.margins
        R = self.radius + 1
        w, h = ml + 2 * R + 1 + mr, mt + 2 * R + 1 + mb
        return self.rows(w, h, (ml, mt, w - mr, h - mb))

    def over_rows(self, w: int, h: int, fade: Callable[[float], float]) -> list[bytearray]:
        """What's laid over a picture w×h at the top left of a panel h high (and wider than w): the panel's corners and edge
        there, and its surface over the picture by fade(x) (0 at none of it, 1 at all). The picture shows through the rest.

        Worked out pixel by pixel only near the corners and the top and bottom edges: elsewhere rows are alike."""
        R = self.radius + 1
        far = w + 4 * R  # (the panel's right edge, out of the way)
        cx, cy, hw, hh = far / 2, h / 2, far / 2, h / 2
        s = fx.rgb(self.surface)
        fades = [min(1.0, max(0.0, fade(x + 0.5))) for x in range(w)]
        clear, shade = self.clear, self.shade

        def pixel(cover: float, m: float, ring: tuple, under: tuple, f: float, sa: float = 0.0) -> bytes:
            shows = cover * (1 - m) * (1 - f)  # how much of the picture
            if clear:  # (round the corners the picture shows too, in the shadow: it's what's behind the panel)
                shows += (1 - cover) * (1 - sa)
                under = shade
            a = 1.0 - shows
            if a <= 0.0:
                return b"\x00\x00\x00\x00"
            ws, wr, wu = cover * (1 - m) * f, cover * m, (1 - cover) * (sa if clear else 1.0)
            return bytes((min(255, int((ws * s[0] + wr * ring[0] + wu * under[0]) / a + 0.5)),
                          min(255, int((ws * s[1] + wr * ring[1] + wu * under[1]) / a + 0.5)),
                          min(255, int((ws * s[2] + wr * ring[2] + wu * under[2]) / a + 0.5)), min(255, int(round(255 * a)))))

        near = min(w, R + 2)
        inside = b"".join(bytes((*s, int(round(255 * f)))) for f in fades[near:])
        rows: list[bytearray] = []
        middle: bytearray | None = None
        for y in range(h):
            py = y + 0.5
            ring = self.ring(py)
            edge_row = y < R + 2 or y >= h - R - 2
            if not edge_row and middle is not None:
                rows.append(middle)
                continue
            row = bytearray()
            for x in range(near):
                cover, m, under, sa = self.at(x + 0.5, py, cx, cy, hw, hh)
                row.extend(pixel(cover, m, ring, under, fades[x], sa))
            if edge_row:  # (the straight top or bottom edge: the same all along but for the fade)
                cover, m, under, sa = self.at(near + 0.5, py, cx, cy, hw, hh)
                for x in range(near, w):
                    row.extend(pixel(cover, m, ring, under, fades[x], sa))
            else:
                row.extend(inside)
                middle = row
            rows.append(row)
        return rows

    # ---- drawing it

    def _key(self) -> tuple:
        """What its picture depends on: panels alike share one (a Settings page has a card for each group of settings)."""
        return (self.modern, self.clear, self.radius, self.blur, self.drop, self.margins, self.surface, self.edge, self.lit,
                self.shade, self.strength, self.back, self.line)

    def _cut(self) -> None:
        cache = _shared(self.master)
        key = self._key()
        kept = cache.get(key)
        if kept is not None:
            self._tile, self._corners, self.cuts, self._sides, self._side_cols = kept
            cache.move_to_end(key)
            return
        rows = self.tile_rows()
        tw, th = len(rows[0]) // 4, len(rows)
        self._tile = fx.photo(self.master, tw, th, rows)
        ml, mt, mr, mb = self.margins
        R = self.radius + 1
        cl, ct, cr, cb = self.cuts = (ml + R, mt + R, mr + R, mb + R)
        self._corners = []
        for x0, y0, x1, y1 in ((0, 0, cl, ct), (cl + 1, 0, tw, ct), (0, ct + 1, cl, th), (cl + 1, ct + 1, tw, th)):
            img = tk.PhotoImage(master=self.master, width=x1 - x0, height=y1 - y0)
            img.tk.call(img.name, "copy", self._tile.name, "-from", x0, y0, x1, y1, "-to", 0, 0, "-compositingrule", "set")
            self._corners.append(img)

        def runs(xs) -> list[tuple[int, int, str]]:
            """The middle row's colours across a side, as runs of one colour (from, to, colour), from the side's left."""
            out: list[list] = []
            first = xs[0]
            for x in xs:
                colour = "#%02x%02x%02x" % tuple(rows[ct][4 * x:4 * x + 3])
                if out and out[-1][2] == colour:
                    out[-1][1] = x - first + 1
                else:
                    out.append([x - first, x - first + 1, colour])
            return [tuple(r) for r in out]

        self._sides = (runs(range(cl)), runs(range(cl + 1, tw)))
        self._side_cols = ((0, cl), (cl + 1, tw))  # (clear: the sides are pictures, cut from the tile's middle row)
        cache[key] = (self._tile, self._corners, self.cuts, self._sides, self._side_cols)
        while len(cache) > 12:  # (a few kinds at once: the looks and themes switched to since)
            cache.popitem(last=False)

    def _edge(self, which: int, w: int) -> tk.PhotoImage:
        """The top (0) or bottom (1) edge, w wide."""
        key = (which, w)
        img = self._edges.get(key)
        if img is not None:
            self._edges.move_to_end(key)
            return img
        cl, ct, cr, cb = self.cuts
        th = self._tile.height()
        h, src = (ct, (cl, 0, cl + 1, ct)) if which == 0 else (cb, (cl, ct + 1, cl + 1, th))
        img = self._edges[key] = tk.PhotoImage(master=self.master, width=w, height=h)
        img.tk.call(img.name, "copy", self._tile.name, "-from", *src, "-to", 0, 0, w, h, "-compositingrule", "set")
        while len(self._edges) > 8:  # (a few widths: the ones drawn now are the newest)
            self._edges.popitem(last=False)
        return img

    def _side(self, which: int, h: int) -> tk.PhotoImage:
        """The left (0) or right (1) side, h high (clear: see-through outside the panel's edge)."""
        key = (which, h)
        img = self._side_pics.get(key)
        if img is not None:
            self._side_pics.move_to_end(key)
            return img
        x0, x1 = self._side_cols[which]
        ct = self.cuts[1]
        img = self._side_pics[key] = tk.PhotoImage(master=self.master, width=x1 - x0, height=h)
        img.tk.call(img.name, "copy", self._tile.name, "-from", x0, ct, x1, ct + 1, "-to", 0, 0, x1 - x0, h,
                    "-compositingrule", "set")
        while len(self._side_pics) > 16:  # (the panels of a page, each its own height)
            self._side_pics.popitem(last=False)
        return img

    def paint(self, img: tk.PhotoImage, x0: int, y0: int, x1: int, y1: int) -> None:
        """A panel with its edges at x0, y0, x1, y1, put into a picture (clear: laid over what's behind it later, in one
        go, rather than each of its pieces drawn see-through on a canvas). Copies Tk makes."""
        if self._tile is None:
            self._cut()
        ml, mt, mr, mb = self.margins
        cl, ct, cr, cb = self.cuts
        X0, Y0, X1, Y1 = x0 - ml, y0 - mt, x1 + mr, y1 + mb
        if X1 - X0 - cl - cr < 1 or Y1 - Y0 - ct - cb < 1:
            return
        tile, call, tw, th = self._tile.name, img.tk.call, self._tile.width(), self._tile.height()
        W, H = img.width(), img.height()

        def cut(s0: int, s1: int, d0: int, d1: int, size: int) -> tuple | None:
            """One way across a copy: the part of the source and of where it goes that are inside the picture (Tk copies
            only into it). A source one pixel across is stretched: the same pixel, wherever it's cut."""
            c0, c1 = max(d0, 0), min(d1, size)
            if c0 >= c1:
                return None
            return (s0, s1, c0, c1) if s1 - s0 == 1 else (s0 + c0 - d0, s1 - (d1 - c1), c0, c1)

        def copy(src, dst):
            sx0, sy0, sx1, sy1 = src
            dx0, dy0, dx1, dy1 = dst if len(dst) == 4 else (*dst, dst[0] + sx1 - sx0, dst[1] + sy1 - sy0)
            across, down = cut(sx0, sx1, dx0, dx1, W), cut(sy0, sy1, dy0, dy1, H)
            if across and down:
                call(img.name, "copy", tile, "-from", across[0], down[0], across[1], down[1],
                     "-to", across[2], down[2], across[3], down[3], "-compositingrule", "set")

        copy((0, 0, cl, ct), (X0, Y0))  # the corners
        copy((cl + 1, 0, tw, ct), (X1 - cr, Y0))
        copy((0, ct + 1, cl, th), (X0, Y1 - cb))
        copy((cl + 1, ct + 1, tw, th), (X1 - cr, Y1 - cb))
        copy((cl, 0, cl + 1, ct), (X0 + cl, Y0, X1 - cr, Y0 + ct))  # the top and bottom, stretched
        copy((cl, ct + 1, cl + 1, th), (X0 + cl, Y1 - cb, X1 - cr, Y1))
        copy((0, ct, cl, ct + 1), (X0, Y0 + ct, X0 + cl, Y1 - cb))  # the sides
        copy((cl + 1, ct, tw, ct + 1), (X1 - cr, Y0 + ct, X1, Y1 - cb))
        mx0, my0, mx1, my1 = max(X0 + cl, 0), max(Y0 + ct, 0), min(X1 - cr, W), min(Y1 - cb, H)
        if mx0 < mx1 and my0 < my1:
            call(img.name, "put", self.surface, "-to", mx0, my0, mx1, my1)

    def draw(self, canvas: tk.Canvas, x0: int, y0: int, x1: int, y1: int, tags: str | tuple = ()) -> None:
        """A panel with its edges at x0, y0, x1, y1 (the shadow, modern, falls outside them)."""
        if not self.modern:
            canvas.create_rectangle(x0, y0, x1 - 1, y1 - 1, fill=self.surface, outline=self.edge, tags=tags)
            return
        if self._tile is None:
            self._cut()
        ml, mt, mr, mb = self.margins
        cl, ct, cr, cb = self.cuts
        X0, Y0, X1, Y1 = x0 - ml, y0 - mt, x1 + mr, y1 + mb
        mw, mh = X1 - X0 - cl - cr, Y1 - Y0 - ct - cb
        if mw < 1 or mh < 1:
            canvas.create_rectangle(x0, y0, x1, y1, fill=self.surface, width=0, tags=tags)
            return
        for img, (x, y) in zip(self._corners, ((X0, Y0), (X1 - cr, Y0), (X0, Y1 - cb), (X1 - cr, Y1 - cb))):
            canvas.create_image(x, y, image=img, anchor="nw", tags=tags)
        canvas.create_image(X0 + cl, Y0, image=self._edge(0, mw), anchor="nw", tags=tags)
        canvas.create_image(X0 + cl, Y1 - cb, image=self._edge(1, mw), anchor="nw", tags=tags)
        if self.clear:
            canvas.create_image(X0, Y0 + ct, image=self._side(0, mh), anchor="nw", tags=tags)
            canvas.create_image(X1 - cr, Y0 + ct, image=self._side(1, mh), anchor="nw", tags=tags)
            canvas.create_rectangle(X0 + cl, Y0 + ct, X1 - cr, Y1 - cb, fill=self.surface, width=0, tags=tags)
            return
        for left, runs in ((X0, self._sides[0]), (X1 - cr, self._sides[1])):
            for a, b, colour in runs:
                canvas.create_rectangle(left + a, Y0 + ct, left + b, Y1 - cb, fill=colour, width=0, tags=tags)
        canvas.create_rectangle(X0 + cl, Y0 + ct, X1 - cr, Y1 - cb, fill=self.surface, width=0, tags=tags)


class Card(tk.Canvas):
    """A card, as Modernized has them (and the EG apps): a rounded panel with a hairline round it, flat on the window's
    backdrop, with room round it. What goes on the card goes in .inner, a frame in the surface colour laid inside its edge.
    (The modern look's raised cards, with their shadow and light, are modern.Card.)"""

    def __init__(self, master, theme, inner_height: int | None = None, top: int | None = None,
                 bottom: int | None = None):
        """top, bottom: other room there (two cards, one above the other, share theirs)."""
        c, px = theme.c, theme.px
        super().__init__(master, highlightthickness=0, bd=0, bg=c["bg"])
        self.theme = theme
        self.panel = Raised(self, theme)
        room = px(BLUR)
        self.margins = (room, room if top is None else top, room, room if bottom is None else bottom)
        self.inset = px(4)  # the contents stay this far inside the edge, clear of the rounded corners
        self.inner = tk.Frame(self, bg=c["surface"], highlightthickness=0, bd=0)
        ml, mt, mr, mb = self.margins
        if inner_height is not None:
            self.inner.configure(height=inner_height)
            self.configure(height=inner_height + mt + mb + 2 * self.inset)
        self._window = self.create_window(0, 0, window=self.inner, anchor="nw")
        self._size = (0, 0)
        self.bind("<Configure>", self._resized)

    def _resized(self, event) -> None:
        w, h = event.width, event.height
        if (w, h) == self._size:
            return
        self._size = (w, h)
        ml, mt, mr, mb = self.margins
        self.delete("panel")
        if w - ml - mr > 2 and h - mt - mb > 2:
            self.panel.draw(self, ml, mt, w - mr, h - mb, tags="panel")
            self.tag_lower("panel")
        i = self.inset
        self.coords(self._window, ml + i, mt + i)
        self.itemconfigure(self._window, width=max(1, w - ml - mr - 2 * i), height=max(1, h - mt - mb - 2 * i))
