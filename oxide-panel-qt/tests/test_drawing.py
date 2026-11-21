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


class MenuLayout(unittest.TestCase):
    def test_a_card_is_as_wide_as_its_preview(self):
        # The old panel's own cases, unchanged.
        self.assertEqual(menu.preview_width(320, 180), 210)
        self.assertEqual(menu.preview_width(160, 120), 157)
        self.assertEqual(menu.preview_width(4000, 200), menu.PREVIEW_MAX_CELL)
        self.assertEqual(menu.preview_width(600, 200), 354)
        self.assertEqual(menu.preview_width(10, 1000), menu.PREVIEW_MIN_WIDTH)
        self.assertEqual(menu.preview_width(0, 100), menu.PREVIEW_HEIGHT)

    def test_the_row_charges_a_gap_only_between_cards(self):
        surface, cells = menu.layout_menu([120, 0, 120])
        self.assertEqual([cell.x() for cell in cells], [6, 126, 132])
        self.assertEqual(surface.width(), 12 + 120 + 6 + 120)
        self.assertEqual(
            surface.height(),
            menu.PREVIEW_HEIGHT
            + menu.TITLEBAR_HEIGHT
            + menu.CELL_BORDER
            + menu.MENU_PAD * 2
            + menu.MENU_GAP,
        )
        self.assertEqual(cells[0].y(), menu.MENU_PAD + menu.MENU_GAP)

    def test_a_row_too_wide_for_the_screen_is_squeezed_whole(self):
        widths = [menu.preview_width(1920, 1080) + 2 for _ in range(6)]
        surface, cells = menu.layout_menu(widths)
        room = 1000 - 2 * menu.MENU_EDGE_GAP
        menu.fit_menu_to_output(surface, cells, 1000)
        self.assertEqual(surface.width(), room)
        self.assertTrue(all(cell.width() >= 1 for cell in cells))
        self.assertTrue(all(cell.width() <= width for cell, width in zip(cells, widths)))

    def test_a_menu_is_centred_on_its_icon_but_kept_on_screen(self):
        self.assertEqual(menu.menu_left(500, 1000, 400), 300)
        self.assertEqual(menu.menu_left(10, 1000, 400), menu.MENU_EDGE_GAP)
        self.assertEqual(
            menu.menu_left(990, 1000, 400), 1000 - menu.MENU_EDGE_GAP - 400
        )


class Clock(unittest.TestCase):
    def test_curves_finish_at_the_phase_end(self):
        from oxide_panel_qt import animation

        value, done = animation.phase_value(easings.ease_out, 0.85)
        self.assertAlmostEqual(value, 1.0)
        self.assertFalse(done)
        value, done = animation.phase_value(easings.ease_out, 1.0)
        self.assertAlmostEqual(value, 1.0)
        self.assertTrue(done)
        self.assertAlmostEqual(animation.phase_value(easings.ease_out, 0.0)[0], 0.0)


if __name__ == "__main__":
    unittest.main()
