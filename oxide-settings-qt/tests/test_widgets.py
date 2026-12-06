"""The settings dropdown drops down and up on the cubic ease-out."""

from __future__ import annotations

import os
import time
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEasingCurve  # noqa: E402
from PySide6.QtWidgets import QApplication, QLabel  # noqa: E402

from oxide_settings_qt.widgets import AnimatedComboBox, CollapsibleGroup, Row  # noqa: E402


def wait(app: QApplication, seconds: float) -> None:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        app.processEvents()
        time.sleep(0.01)


class DropdownAnimation(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def curves(self, group) -> list[QEasingCurve.Type]:
        return [
            group.animationAt(index).easingCurve().type()
            for index in range(group.animationCount())
        ]

    def test_open_and_close_both_ease_out(self) -> None:
        combo = AnimatedComboBox()
        combo.addItems(["Top", "Bottom"])
        combo.show()
        self.app.processEvents()

        combo.showPopup()
        self.app.processEvents()
        opening = combo._popup_group
        self.assertIsNotNone(opening)
        self.assertEqual(
            self.curves(opening), [QEasingCurve.Type.OutCubic] * 2
        )
        wait(self.app, 0.25)
        self.assertIsNone(combo._popup_group)

        combo.hidePopup()
        self.app.processEvents()
        closing = combo._popup_group
        self.assertIsNotNone(closing)
        self.assertEqual(
            self.curves(closing), [QEasingCurve.Type.OutCubic] * 2
        )
        wait(self.app, 0.2)
        self.assertIsNone(combo._popup_group)
        self.assertFalse(combo.view().window().isVisible())


class CollapsibleSection(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def test_expanding_and_collapsing_both_ease_out(self) -> None:
        group = CollapsibleGroup("GPU Drivers", 0, lambda: [QLabel("Nvidia")])
        group.show()
        self.app.processEvents()
        self.assertEqual(group.DURATION_MS, 250)
        self.assertEqual(
            group._height_animation.easingCurve().type(),
            QEasingCurve.Type.OutQuad,
        )

        group._toggle()  # open
        self.app.processEvents()
        self.assertEqual(group._height_animation.duration(), 250)
        self.assertEqual(
            group._height_animation.easingCurve().type(),
            QEasingCurve.Type.OutQuad,
        )
        self.assertEqual(group._arrow_animation.duration(), 250)
        self.assertEqual(
            group._arrow_animation.easingCurve().type(),
            QEasingCurve.Type.OutQuad,
        )
        self.assertEqual(group._fade_animation.duration(), 250)
        self.assertEqual(
            group._fade_animation.easingCurve().type(),
            QEasingCurve.Type.OutQuad,
        )

        group._toggle()  # close
        self.app.processEvents()
        self.assertEqual(group._height_animation.duration(), 250)
        self.assertEqual(
            group._height_animation.easingCurve().type(),
            QEasingCurve.Type.OutQuad,
        )
        self.assertEqual(group._arrow_animation.duration(), 250)
        self.assertEqual(
            group._arrow_animation.easingCurve().type(),
            QEasingCurve.Type.OutQuad,
        )
        self.assertEqual(group._fade_animation.duration(), 250)
        self.assertEqual(
            group._fade_animation.easingCurve().type(),
            QEasingCurve.Type.OutQuad,
        )

    def test_opening_animates_instead_of_jumping_open(self) -> None:
        group = CollapsibleGroup(
            "GPU Drivers", 0, lambda: [QLabel(f"Row {index}") for index in range(3)]
        )
        group.show()
        self.app.processEvents()

        group._toggle()  # open
        self.app.processEvents()
        self.assertTrue(group.card.isVisible())
        self.assertEqual(group.card.maximumHeight(), 0)
        self.assertEqual(group._height_animation.startValue(), 0)
        self.assertGreater(group._height_animation.endValue(), 0)
        self.assertEqual(group._card_effect.opacity(), 0.0)

        # Halfway through, the card is between closed and fully open.
        group._height_animation.setCurrentTime(group.DURATION_MS // 2)
        self.app.processEvents()
        height = group.card.maximumHeight()
        self.assertGreater(height, 0)
        self.assertLess(height, group._height_animation.endValue())
        # The rows are clipped by the card, not squeezed into it.
        for index in range(group.rows.count()):
            row = group.rows.itemAt(index).widget()
            if row is None or row.sizeHint().height() <= 0:
                continue
            self.assertEqual(row.height(), row.sizeHint().height())

        # The finished card is exactly as tall as the animation promised, so
        # the section below does not settle vertically when it ends.
        group._height_animation.setCurrentTime(group.DURATION_MS)
        self.app.processEvents()
        self.assertEqual(group.card.height(), group._height_animation.endValue())

    def test_wrapped_rows_keep_their_height_during_open(self) -> None:
        long_subtitle = (
            "A long update subtitle that wraps at narrow widths · 3:620.73.04-1.fc44"
        )
        group = CollapsibleGroup(
            "GPU Drivers",
            0,
            lambda: [Row(f"Package {index}", long_subtitle) for index in range(6)],
        )
        group.resize(1200, 500)
        group.show()
        self.app.processEvents()

        group._toggle()  # open
        group._height_animation.setCurrentTime(group.DURATION_MS // 2)
        self.app.processEvents()
        midway = [
            row.height()
            for index in range(group.rows.count())
            if (row := group.rows.itemAt(index).widget()) is not None
        ]

        group._height_animation.setCurrentTime(group.DURATION_MS)
        self.app.processEvents()
        settled = [
            row.height()
            for index in range(group.rows.count())
            if (row := group.rows.itemAt(index).widget()) is not None
        ]
        self.assertEqual(midway, settled)

    def test_arrow_turns_about_its_centre(self) -> None:
        group = CollapsibleGroup("GPU Drivers", 0, list)
        group.show()
        self.app.processEvents()

        for angle in (0.0, 45.0, 90.0):
            group._arrow_angle = angle
            image = group._rotated_arrow().toImage()
            xs: list[int] = []
            ys: list[int] = []
            for y in range(image.height()):
                for x in range(image.width()):
                    if image.pixelColor(x, y).alpha():
                        xs.append(x)
                        ys.append(y)
            self.assertTrue(xs)
            self.assertAlmostEqual(
                (min(xs) + max(xs)) / 2, (image.width() - 1) / 2, delta=1.0
            )
            self.assertAlmostEqual(
                (min(ys) + max(ys)) / 2, (image.height() - 1) / 2, delta=1.0
            )


class SliderRowLive(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def test_callback_fires_while_dragging_not_after_release(self) -> None:
        from oxide_settings_qt.widgets import SliderRow

        row = SliderRow("Volume", minimum=0, maximum=100, step=1)
        seen: list[float] = []
        row.connect_changed(seen.append)
        row.show()
        self.app.processEvents()
        # A user drag updates the label at once; the backend hears the
        # latest value on the next tick, all on the GUI thread.
        row.slider.setValue(70)
        self.app.processEvents()
        self.assertEqual(row.value_label.text(), "70")
        self.assertEqual(seen, [])
        wait(self.app, 0.08)
        self.assertEqual(seen, [70.0])
        # Programmatic syncs stay silent and cancel pending drags.
        row.slider.setValue(71)
        row.set_value(30)
        wait(self.app, 0.08)
        self.assertEqual(seen, [70.0])

    def test_release_does_not_call_back_twice(self) -> None:
        from oxide_settings_qt.widgets import SliderRow

        row = SliderRow("Volume", minimum=0, maximum=100, step=1)
        seen: list[float] = []
        row.connect_changed(seen.append)
        row.show()
        self.app.processEvents()
        for value in (20, 30, 40):
            row.slider.setValue(value)
            self.app.processEvents()
        wait(self.app, 0.08)
        # Rapid pixels coalesce to the latest value: one backend call.
        self.assertEqual(seen, [40.0])
        # Release fires sliderReleased, which must not deliver it again.
        row.slider.sliderReleased.emit()
        self.app.processEvents()
        wait(self.app, 0.25)
        self.assertEqual(seen, [40.0])


if __name__ == "__main__":
    unittest.main()
