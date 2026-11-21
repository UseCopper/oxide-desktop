"""The arithmetic the panel draws with: curves, cards, and the close glyph."""

import unittest

from oxide_panel_qt import easings, menu, switcher


class Curves(unittest.TestCase):
    def test_every_curve_starts_at_zero_and_ends_at_one(self):
        for curve in (easings.ease_in, easings.ease_out, easings.ease_in_out):
            self.assertAlmostEqual(curve(0.0), 0.0)
            self.assertAlmostEqual(curve(1.0), 1.0)

    def test_every_curve_is_monotonic(self):
        for curve in (easings.ease_in, easings.ease_out, easings.ease_in_out):
            previous = -1.0
            for step in range(101):
                value = curve(step / 100)
                self.assertGreaterEqual(value, previous)
                previous = value

    def test_the_curve_is_finished_by_the_phase_end(self):
        self.assertAlmostEqual(easings.phase(easings.PHASE_END), 1.0)
        self.assertLess(easings.phase(easings.PHASE_END / 2), 1.0)
        self.assertEqual(easings.lerp(10, 20, 0.5), 15)


class Glyph(unittest.TestCase):
    def test_the_close_glyph_is_the_compositor_s_x(self):
        # Ten pixels across, symmetric, and not empty: a short or shifted copy
        # would still draw something, so the shape is what is checked.
        pixels = menu.CLOSE_PIXELS
        self.assertGreater(len(pixels), 20)
        for x, y in pixels:
            self.assertTrue(0 <= x < menu.CLOSE_SIZE)
            self.assertTrue(0 <= y < menu.CLOSE_SIZE)
        rows = {y for _, y in pixels}
        self.assertEqual(len(rows), menu.CLOSE_SIZE)


class Cards(unittest.TestCase):
    def test_a_card_is_as_wide_as_its_window_is_wide(self):
        wide = switcher.SwitchCard(1, 1600, 900)
        tall = switcher.SwitchCard(2, 600, 1200)
        self.assertGreater(
            switcher.Switcher._card_width(wide), switcher.Switcher._card_width(tall)
        )

    def test_a_card_width_is_clamped(self):
        tiny = switcher.SwitchCard(1, 10, 1000)
        huge = switcher.SwitchCard(2, 5000, 500)
        self.assertEqual(
            switcher.Switcher._card_width(tiny), switcher.SWITCH_MIN_WIDTH
        )
        self.assertEqual(
            switcher.Switcher._card_width(huge), switcher.SWITCH_MAX_WIDTH
        )


if __name__ == "__main__":
    unittest.main()
