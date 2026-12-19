"""The figure style of the slides (lib/slidestyle/slidefig.py). Needs matplotlib, which the hub's own
commands do not: skipped where it is not installed."""
from __future__ import annotations

import importlib.util
import struct
import sys
import tempfile
import unittest
from pathlib import Path

from helpers import REPO, load

HAVE = importlib.util.find_spec("matplotlib") is not None and importlib.util.find_spec("numpy") is not None


@unittest.skipUnless(HAVE, "matplotlib is not installed")
class SlidefigTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        sys.path.insert(0, str(REPO / "lib" / "slidestyle"))
        import slidefig
        cls.sf = slidefig

    def test_the_sizes_are_the_boxes_the_build_gives_a_figure(self) -> None:
        sf = self.sf
        with tempfile.TemporaryDirectory() as tmp:
            s = load("slides", Path(tmp))
        scale = sf.SCALE
        self.assertEqual(sf.SIZES["below"][0], (s.PAGE_W - 2 * s.MX) / scale)
        self.assertEqual(sf.SIZES["full"], ((s.PAGE_W - 2 * s.FULL_MX) / scale, (s.FULL_BOTTOM - s.FULL_TOP) / scale))
        self.assertEqual(sf.SIZES["bleed"], ((s.PAGE_W - 2 * s.FULL_MX) / scale, (s.FULL_BOTTOM - s.BLEED_TOP) / scale))
        self.assertEqual(sf.SIZES["inset"], (s.INSET_MAX_W / scale, s.INSET_H / scale))
        self.assertEqual(sf.SIZES["corner"][1], s.INSET_CORNER_H / scale)
        self.assertAlmostEqual(sf.pt(s.BODY_PT) * scale / 72, s.BODY_PT)       # 20 pt in the figure is 20 pt on the slide
        fig, ax = sf.figure("full", text=1)
        self.assertAlmostEqual(fig.get_size_inches()[1], sf.SIZES["full"][1] - sf.LINE_IN)
        with self.assertRaises(ValueError):
            sf.figure("wide")

    def test_colour_runs_light_to_dark_and_zero_is_neutral(self) -> None:
        sf = self.sf
        luma = lambda rgba: 0.2126 * rgba[0] + 0.7152 * rgba[1] + 0.0722 * rgba[2]
        for cmap in (sf.WARM, sf.COOL):
            values = [luma(cmap(k / 20)) for k in range(21)]
            self.assertEqual(values, sorted(values, reverse=True))
        arm = [luma(sf.DIVERGING(k / 20)) for k in range(21)]
        self.assertEqual(max(arm), arm[10])                                    # the neutral is the lightest, in the middle
        r, g, b, _ = sf.DIVERGING(0.5)
        self.assertLess(max(r, g, b) - min(r, g, b), 0.03)                     # and it has no hue
        self.assertGreater(sf.DIVERGING(1.0)[0], sf.DIVERGING(1.0)[2])         # positive is warm
        self.assertGreater(sf.DIVERGING(0.0)[2], sf.DIVERGING(0.0)[0])         # negative is blue
        norm = sf.signed(6, low=-30)["norm"]
        self.assertEqual((norm(0.0), norm(6.0), norm(-30.0)), (0.5, 1.0, 0.0))
        self.assertEqual(len(set(sf.SERIES)), 6)
        self.assertNotIn(sf.ACCENT, sf.SERIES)                                 # the emphasis is not a series
        self.assertEqual((sf.num(-1.25), sf.num(2, "+d")), ("−1.2", "+2"))

    def test_the_sample_sheet_is_drawn_at_the_size_of_a_full_figure(self) -> None:
        sf = self.sf
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "sample.png"
            sf._sample(out)
            width, height = struct.unpack(">II", out.read_bytes()[16:24])
        # matplotlib truncates inches x dpi to whole pixels: 9.2 x 220 is 2023.999... in floating point, so 2023
        self.assertAlmostEqual(width, sf.SIZES["full"][0] * sf.DPI, delta=1)
        self.assertAlmostEqual(height, sf.SIZES["full"][1] * sf.DPI, delta=1)


if __name__ == "__main__":
    unittest.main()
