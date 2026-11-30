"""The logo: the same drawing in the window and in the icon files, at every size."""

import struct
import unittest
import zlib
from pathlib import Path

from downstream.ui import logo
from tools import make_icons

ROOT = Path(__file__).resolve().parent.parent


def pixels(size, part="all", **options):
    return [tuple(row[i:i + 4]) for row in logo.rgba_rows(size, part, **options) for i in range(0, 4 * size, 4)]


class LogoTests(unittest.TestCase):
    def test_every_size(self):
        for size in (16, 20, 24, 31, 32, 48, 57, 84, 256):
            with self.subTest(size=size):
                rows = logo.rgba_rows(size)
                self.assertEqual((len(rows), {len(r) for r in rows}), (size, {4 * size}))
                at = {(x, y): tuple(rows[y][4 * x:4 * x + 4]) for x in range(size) for y in range(size)}
                for corner in ((0, 0), (size - 1, 0), (0, size - 1), (size - 1, size - 1)):
                    self.assertEqual(at[corner][3], 0, "nothing in the corners: an arrow, not a tile")
                cover = [[at[x, y][3] > 127 for x in range(size)] for y in range(size)]
                self.assertEqual(cover, [row[::-1] for row in cover], "the same outline left and right")
                left, right = at[round(size * .22), round(size * .55)], at[round(size * .78) - 1, round(size * .55)]
                self.assertGreater(left[0], right[0], "violet on the left")
                self.assertGreater(right[1], left[1], "cyan on the right")

    def test_the_shaft_is_on_whole_pixels(self):
        for size in (16, 20, 24, 32, 40, 48):
            with self.subTest(size=size):
                row = logo.rgba_rows(size)[round(size * .25)]
                self.assertEqual({row[i] for i in range(3, 4 * size, 4)}, {0, 255}, "no blurred sides")

    def test_the_layers_make_the_logo(self):
        whole, shaft, planes = pixels(84), pixels(84, "shaft"), pixels(84, "planes")
        self.assertNotEqual(whole, planes)
        for a, s, p in zip(whole, shaft, planes):
            k = p[3] / 255
            alpha = k + s[3] / 255 * (1 - k)
            self.assertAlmostEqual(a[3] / 255, alpha, delta=0.01)
            if alpha > 0.5:
                for i in range(3):
                    over = (p[i] * k + s[i] * s[3] / 255 * (1 - k)) / alpha
                    self.assertAlmostEqual(a[i], over, delta=4)

    def test_fading(self):
        self.assertEqual(max(p[3] for p in pixels(32, alpha=0.5)), 128)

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
