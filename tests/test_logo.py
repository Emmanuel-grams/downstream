"""The logo: the same drawing in the window and in the icon files, at every size."""

import struct
import unittest
from pathlib import Path

from downstream.ui import logo
from tools import make_icons

ROOT = Path(__file__).resolve().parent.parent


def pixels(size, part="all", **options):
    return [tuple(row[i:i + 4]) for row in logo.rgba_rows(size, part, **options) for i in range(0, 4 * size, 4)]


def at(size, part="all", **options):
    rows = logo.rgba_rows(size, part, **options)
    return {(x, y): tuple(rows[y][4 * x:4 * x + 4]) for x in range(size) for y in range(size)}


def over(top, under):
    """One RGBA pixel over another."""
    k, u = top[3] / 255, under[3] / 255
    a = k + u * (1 - k)
    if a <= 0:
        return (0, 0, 0, 0)
    return tuple((top[i] * k + under[i] * u * (1 - k)) / a for i in range(3)) + (a * 255,)


class LogoTests(unittest.TestCase):
    def test_every_size(self):
        for size in (16, 20, 24, 31, 32, 48, 57, 84, 256):
            with self.subTest(size=size):
                rows = logo.rgba_rows(size)
                self.assertEqual((len(rows), {len(r) for r in rows}), (size, {4 * size}))
                p = {(x, y): tuple(rows[y][4 * x:4 * x + 4]) for x in range(size) for y in range(size)}
                for corner in ((0, 0), (size - 1, 0), (0, size - 1), (size - 1, size - 1)):
                    self.assertEqual(p[corner][3], 0, "nothing in the corners: a tile with round ones")
                cover = [[p[x, y][3] > 127 for x in range(size)] for y in range(size)]
                self.assertEqual(cover, [row[::-1] for row in cover], "the same outline left and right")
                self.assertEqual(p[size // 2, size // 2][3], 255, "a tile, not a shape on nothing")
                upper = [p[x, y] for x in range(size) for y in range(size // 5, size // 2)]
                lower = [p[x, y] for x in range(size) for y in range(size // 2, size)]
                self.assertTrue(any(min(c[:3]) > 200 for c in upper), "a white arrow")
                self.assertTrue(any(c[0] > 220 and c[0] - c[2] > 120 for c in lower), "orange water below")
                self.assertTrue(any(abs(c[0] - c[2]) < 20 and 100 < c[0] < 190 for c in upper), "a grey ring")
                self.assertLess(max(p[x, size - 2][0] for x in range(size)), 200, "on a dark tile")

    def test_small_sizes_are_on_whole_pixels(self):
        for size in (16, 20, 24, 30, 32, 40):
            with self.subTest(size=size):
                p = at(size)
                row = [p[x, round(size * .3)] for x in range(size)]
                white = [x for x, c in enumerate(row) if min(c[:3]) > 200]
                self.assertIn(len(white), (2, 3, 4), "the arrow's shaft, thick enough to see")
                self.assertEqual(white, list(range(white[0], white[-1] + 1)))
                self.assertTrue(max(row[white[0] - 1][:3]) < 90 and max(row[white[-1] + 1][:3]) < 90,
                                "with no blurred sides")
                arrow = at(size, "arrow")
                head = max(sum(1 for x in range(size) if arrow[x, y][3] > 127) for y in range(size))
                self.assertGreaterEqual(head, 6, "its head wide enough to read as one")
                # the ring, down the middle below the rim: a grey band whole pixels thick, its outer edge crisp
                column = [at(size, "tile")[size // 2, y] for y in range(size // 2)]
                grey = [y for y, c in enumerate(column) if y > 1 and abs(c[0] - c[2]) < 24 and c[0] > 140]
                self.assertTrue(grey, "a grey ring")
                self.assertEqual(grey, list(range(grey[0], grey[-1] + 1)), "in one band")
                self.assertIn(len(grey), (1, 2, 3))
                self.assertLess(column[grey[0] - 1][0], 90, "a crisp edge outside")
                self.assertLess(column[grey[-1] + 1][0], 130, "and inside")

    def test_the_layers_make_the_logo(self):
        whole, body, tile, water, arrow = (pixels(84, part) for part in ("all", "body", "tile", "water", "arrow"))
        for a, b, t, w, r in zip(whole, body, tile, water, arrow):
            for got, made in ((b, over(w, t)), (a, over(r, over(w, t)))):
                self.assertAlmostEqual(got[3], made[3], delta=3)
                if got[3] > 128:
                    for i in range(3):
                        self.assertAlmostEqual(got[i], made[i], delta=4)

    def test_fading(self):
        self.assertEqual(max(p[3] for p in pixels(32, alpha=0.5)), 128)

    def test_pouring(self):
        def wet(**options):
            return sum(1 for p in pixels(84, "water", **options) if p[3] > 127)

        self.assertEqual(wet(level=0), 0, "empty")
        self.assertLess(wet(level=0.3), wet(level=0.6))
        self.assertLess(wet(level=0.6), wet())
        self.assertEqual(pixels(84, "water", level=1, wave=0, swell=1, stream=0), pixels(84, "water"),
                         "full, it's the logo's own")
        self.assertNotEqual(pixels(84, "water", level=0.6, wave=0.5), pixels(84, "water", level=0.6), "the wave runs")
        falling = pixels(84, "water", level=0, stream=6, fall=0.5)
        self.assertGreater(sum(1 for p in falling if p[3] > 127), 0, "poured in from the arrow's point")
        self.assertLess(wet(level=0, stream=6, fall=0.3), wet(level=0, stream=6, fall=0.9), "falling")

    def test_the_icon_files_are_this_drawing(self):
        self.assertEqual((ROOT / "assets" / "downstream.ico").read_bytes(), make_icons.ico(make_icons.SIZES),
                         "run python tools/make_icons.py after changing the logo")
        for size in (16, 32, 48, 128):
            self.assertEqual((ROOT / "browser_extension" / "icons" / f"icon{size}.png").read_bytes(),
                             make_icons.png(size))

    def test_the_icon_has_the_sizes_windows_asks_for(self):
        data = (ROOT / "assets" / "downstream.ico").read_bytes()
        count = struct.unpack("<HHH", data[:6])[2]
        sizes = set()
        for i in range(count):
            w, h, _, _, _, bits, length, offset = struct.unpack("<BBBBHHII", data[6 + 16 * i:22 + 16 * i])
            image = data[offset:offset + length]
            self.assertTrue(image.startswith(b"\x89PNG"))
            self.assertEqual(struct.unpack(">II", image[16:24]), (w or 256, h or 256))
            sizes.add(w or 256)
        self.assertLessEqual({16, 20, 24, 32, 40, 48, 64, 256}, sizes)


if __name__ == "__main__":
    unittest.main()
