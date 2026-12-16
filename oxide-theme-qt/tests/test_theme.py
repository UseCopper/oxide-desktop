"""The theme: tokens, stylesheet coverage, and the custom controls."""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

_ENV_KEYS = (
    "HOME",
    "XDG_CONFIG_HOME",
    "XDG_CACHE_HOME",
    "XDG_DATA_HOME",
    "XDG_STATE_HOME",
)
_ENV_DIR: tempfile.TemporaryDirectory | None = None
_ENV_SAVED: dict[str, str | None] = {}


def setUpModule() -> None:
    global _ENV_DIR, _ENV_SAVED
    _ENV_DIR = tempfile.TemporaryDirectory(prefix="oxide-theme-tests-")
    root = Path(_ENV_DIR.name)
    _ENV_SAVED = {key: os.environ.get(key) for key in _ENV_KEYS}
    os.environ["HOME"] = str(root)
    for key, sub in (
        ("XDG_CONFIG_HOME", "config"),
        ("XDG_CACHE_HOME", "cache"),
        ("XDG_DATA_HOME", "data"),
        ("XDG_STATE_HOME", "state"),
    ):
        path = root / sub
        path.mkdir(parents=True, exist_ok=True)
        os.environ[key] = str(path)


def tearDownModule() -> None:
    global _ENV_DIR
    for key, value in _ENV_SAVED.items():
        if value is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = value
    _ENV_SAVED.clear()
    if _ENV_DIR is not None:
        _ENV_DIR.cleanup()
        _ENV_DIR = None


setup_module = setUpModule
teardown_module = tearDownModule

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtGui import QColor  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from oxide_theme_qt import (  # noqa: E402
    DEFAULT_ACCENT,
    Spinner,
    Tokens,
    Toggle,
    apply,
    avatar,
    badge,
    button,
    palette,
    stylesheet,
)
from oxide_theme_qt.preview import build_preview  # noqa: E402
from oxide_theme_qt.stylesheet import assets  # noqa: E402


class TokensTest(unittest.TestCase):
    def test_dark_reference_values(self) -> None:
        tokens = Tokens.dark("#e66100")
        self.assertEqual(tokens.css("surface_2"), "rgba(255, 255, 255, 15)")
        self.assertEqual(tokens.css("line"), "rgba(255, 255, 255, 36)")
        self.assertEqual(tokens.css("line_hover"), "rgba(255, 255, 255, 115)")
        self.assertEqual(tokens.css("overlay"), "rgba(0, 0, 0, 102)")
        self.assertEqual(tokens.css("bg"), "#1c1c1c")
        self.assertEqual(tokens.css("accent"), "#e66100")
        self.assertEqual(tokens.css("on_accent"), "#ffffff")

    def test_accent_tint_is_accent_mixed_into_surface_two(self) -> None:
        tokens = Tokens.dark("#e66100")
        r, g, b, a = tokens.colors["accent_tint"]
        # color-mix(accent 38%, rgba(255,255,255,0.06)):
        # alpha = .38 + .62 * .06 = .4172 -> 106
        self.assertAlmostEqual(a, round(0.4172 * 255), delta=1)
        # Pre-multiplied mixed red stays close to the accent's red.
        self.assertAlmostEqual(r, 232, delta=2)
        self.assertLess(b, 40)

    def test_accent_hover_brightens_toward_white(self) -> None:
        tokens = Tokens.dark("#e66100")
        hover = tokens.colors["accent_hover"]
        self.assertGreater(hover[1], 97)
        self.assertGreater(hover[2], 0)

    def test_a_light_accent_gets_dark_text(self) -> None:
        self.assertEqual(Tokens.dark("#ffffff").css("on_accent"), "#000000")
        self.assertEqual(Tokens.dark("#101010").css("on_accent"), "#ffffff")

    def test_an_invalid_accent_falls_back(self) -> None:
        self.assertEqual(Tokens.dark("nope").css("accent"), DEFAULT_ACCENT)

    def test_opaque_glass_is_glass_over_bg(self) -> None:
        tokens = Tokens.dark()
        # rgba(6,7,10,.68) over #1c1c1c (28,28,28) -> about (13,14,16).
        r, g, b, a = tokens.colors["glass_strong_opaque"]
        self.assertEqual(a, 255)
        self.assertAlmostEqual(r, 13, delta=1)
        self.assertAlmostEqual(g, 14, delta=1)
        self.assertAlmostEqual(b, 16, delta=1)

    def test_disabled_and_badge_tints_are_derived(self) -> None:
        tokens = Tokens.dark()
        self.assertEqual(tokens.colors["text_disabled"][3], 128)
        self.assertEqual(tokens.colors["danger_tint"][3], round(0.14 * 255))
        self.assertEqual(tokens.css("danger"), "#ff8a80")


class StylesheetTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.qapp = QApplication.instance() or QApplication([])

    def test_no_placeholders_survive(self) -> None:
        qss = stylesheet("#e66100")
        self.assertNotIn("$", qss)
        self.assertIn("#e66100", qss)
        self.assertIn("border-radius: 0;", qss)

    def test_hover_press_and_disabled_rules_exist(self) -> None:
        qss = stylesheet()
        self.assertIn("QPushButton[kind=\"ghost\"]:hover", qss)
        self.assertIn("QPushButton[kind=\"danger\"]", qss)
        self.assertIn("QPushButton[iconOnly=\"true\"]", qss)
        self.assertIn("QPushButton:pressed", qss)
        self.assertIn("margin-top: 2px", qss)
        self.assertIn("QPushButton:disabled", qss)
        self.assertIn("QLineEdit:focus", qss)
        self.assertIn("QLineEdit[error=\"true\"]", qss)

    def test_the_components_are_all_in_the_stylesheet(self) -> None:
        qss = stylesheet()
        for selector in (
            "QTabBar::tab:selected",
            "QMenu::item",
            "QMenu::separator",
            "QTreeView::item:selected",
            "QListWidget::item",
            "QTableView::item",
            "QHeaderView::section",
            "QProgressBar::chunk",
            "QSlider::handle:horizontal",
            "QCheckBox::indicator:checked",
            "QRadioButton::indicator:checked",
            "QToolButton#AccordionHeader",
            "QLabel[badge=\"danger\"]",
            "QFrame#Dialog",
            "QFrame#Toast",
            "QFrame#Empty",
            "QFrame#Skeleton",
            "QToolTip",
            "QLabel[avatar=\"lg\"]",
            "QFrame#Sidebar",
            "QFrame#Header",
        ):
            self.assertIn(selector, qss, selector)

    def test_assets_are_written_and_pointed_at(self) -> None:
        tokens = Tokens.dark("#e66100")
        written = assets(tokens)
        for name in ("chevron-down.svg", "chevron-up.svg", "check.svg", "radio-dot.svg"):
            self.assertIn(name, written)
            self.assertTrue(Path(written[name]).is_file(), name)
        qss = stylesheet(tokens=tokens)
        self.assertIn(written["chevron-down.svg"], qss)

    def test_palette_matches_tokens(self) -> None:
        result = palette("#e66100")
        from PySide6.QtGui import QPalette

        self.assertEqual(
            result.color(QPalette.ColorRole.Highlight), QColor("#e66100")
        )
        self.assertEqual(result.color(QPalette.ColorRole.Window), QColor("#1c1c1c"))
        self.assertEqual(
            result.color(QPalette.ColorRole.WindowText), QColor("#e8e8e8")
        )

    def test_apply_styles_an_application(self) -> None:
        app = QApplication.instance() or QApplication([])
        previous = app.styleSheet()
        try:
            apply(app, "#e66100")
            self.assertIn("#e66100", app.styleSheet())
        finally:
            app.setStyleSheet(previous)

    def test_the_theme_is_a_qt_style_an_app_can_install(self) -> None:
        from PySide6.QtGui import QPalette
        from PySide6.QtWidgets import QStyle

        from oxide_theme_qt import OxideStyle

        app = QApplication.instance() or QApplication([])
        previous_stylesheet = app.styleSheet()
        previous_palette = app.palette()
        style = OxideStyle()
        try:
            app.setStyle(style)
            # Setting the style alone applies palette and stylesheet.
            self.assertIn(DEFAULT_ACCENT, app.styleSheet())
            self.assertEqual(
                app.palette().color(QPalette.ColorRole.Highlight),
                QColor(DEFAULT_ACCENT),
            )
            self.assertEqual(
                style.styleHint(QStyle.StyleHint.SH_ItemView_ShowDecorationSelected), 0
            )
            self.assertEqual(
                style.styleHint(QStyle.StyleHint.SH_EtchDisabledText), 0
            )
            self.assertEqual(
                style.pixelMetric(QStyle.PixelMetric.PM_ScrollBarExtent), 10
            )
            self.assertEqual(
                style.pixelMetric(QStyle.PixelMetric.PM_IndicatorWidth), 16
            )
            self.assertEqual(
                style.standardPalette().color(QPalette.ColorRole.Window),
                QColor("#1c1c1c"),
            )
            style.set_accent("#3f8cff")
            self.assertIn("#3f8cff", app.styleSheet())
            self.assertEqual(
                app.palette().color(QPalette.ColorRole.Highlight).name(), "#3f8cff"
            )
        finally:
            app.setStyle("Fusion")
            app.setPalette(previous_palette)
            app.setStyleSheet(previous_stylesheet)

    def test_the_system_theme_file_follows_the_accent(self) -> None:
        import tempfile

        from oxide_theme_qt import write_theme

        with tempfile.TemporaryDirectory() as directory:
            written = write_theme("#e66100", config_home=directory)
            self.assertEqual(len(written), 1)
            qss = (Path(directory) / "oxide-desktop" / "oxide.qss").read_text()
            self.assertIn("#e66100", qss)
            self.assertFalse((Path(directory) / "gtk-3.0" / "gtk.css").exists())
            self.assertFalse((Path(directory) / "gtk-4.0" / "gtk.css").exists())

    def test_legacy_gtk_files_are_removed_only_when_ours(self) -> None:
        import tempfile

        from oxide_theme_qt.system import GENERATED_MARKER, write_theme

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            ours3 = root / "gtk-3.0" / "gtk.css"
            ours4 = root / "gtk-4.0" / "gtk.css"
            theirs = root / "gtk-3.0" / "custom.css"
            for path in (ours3, ours4):
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(f"/* {GENERATED_MARKER} */\nbody {{}}", encoding="utf-8")
            # A hand-edited gtk.css without the marker is left alone.
            write_theme("#e66100", config_home=root)
            self.assertFalse(ours3.exists())
            self.assertFalse(ours4.exists())
            ours4.parent.mkdir(parents=True, exist_ok=True)
            ours4.write_text("/* my own gtk theme */", encoding="utf-8")
            write_theme("#e66100", config_home=root)
            self.assertTrue(ours4.exists())
            self.assertFalse(theirs.exists())

    def test_the_qt_switch_skips_and_removes_our_file_only(self) -> None:
        import tempfile

        from oxide_theme_qt.system import GENERATED_MARKER, write_theme

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            write_theme("#e66100", config_home=root)
            qss = root / "oxide-desktop" / "oxide.qss"
            self.assertTrue(qss.is_file())

            # Qt off: our file goes, a hand-edited one is spared.
            qss.write_text("/* my own */", encoding="utf-8")
            write_theme("#e66100", qt=False, config_home=root)
            self.assertTrue(qss.exists(), "not ours, not removed")
            qss.write_text(f"/* {GENERATED_MARKER} */", encoding="utf-8")
            write_theme("#e66100", qt=False, config_home=root)
            self.assertFalse(qss.exists())

    def test_install_from_the_command_line_writes_only_the_qt_file(self) -> None:
        import tempfile
        from unittest import mock

        from oxide_theme_qt.preview import main

        with tempfile.TemporaryDirectory() as directory:
            with mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": directory}):
                code = main(["oxide-theme-qt", "--install", "--accent", "#3f8cff"])
            self.assertEqual(code, 0)
            self.assertTrue(
                (Path(directory) / "oxide-desktop" / "oxide.qss").is_file()
            )
            self.assertFalse((Path(directory) / "gtk-4.0" / "gtk.css").exists())

    def test_the_stylesheet_can_be_exported_for_any_qt_app(self) -> None:
        import tempfile

        from oxide_theme_qt.preview import main

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "oxide.qss"
            code = main(["oxide-theme-qt", "--accent", "#e66100", "--qss", str(path)])
            self.assertEqual(code, 0)
            text = path.read_text(encoding="utf-8")
            self.assertIn("#e66100", text)
            self.assertIn("QPushButton[kind=\"primary\"]", text)
            self.assertNotIn("$", text)


class WidgetsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.qapp = QApplication.instance() or QApplication([])

    def test_toggle_geometry_and_timing(self) -> None:
        toggle = Toggle()
        # 40x22 track plus 2px focus room on each side.
        self.assertEqual(toggle.size().width(), 44)
        self.assertEqual(toggle.size().height(), 26)
        self.assertTrue(toggle.isCheckable())
        self.assertFalse(toggle.isChecked())
        self.assertEqual(toggle._animation.duration(), 150)
        self.assertEqual(
            toggle._animation.easingCurve().type(),
            __import__("PySide6.QtCore", fromlist=["QEasingCurve"]).QEasingCurve.Type.InOutQuad,
        )

    def test_toggle_click_animates_the_knob(self) -> None:
        toggle = Toggle()
        toggle.show()
        toggle.click()
        self.assertTrue(toggle.isChecked())
        from PySide6.QtCore import QAbstractAnimation

        self.assertEqual(
            toggle._animation.state(), QAbstractAnimation.State.Running
        )
        toggle._animation.stop()
        # Programmatic state jumps rather than animating.
        toggle.setChecked(False)
        self.assertEqual(toggle._progress, 0.0)
        toggle.setChecked(True)
        self.assertEqual(toggle._progress, 1.0)
        toggle.hide()

    def test_spinner_is_sixteen_pixels_and_turns(self) -> None:
        spinner = Spinner()
        self.assertEqual(spinner.size().width(), 16)
        self.assertEqual(spinner.size().height(), 16)
        spinner.show()
        self.assertTrue(spinner.is_spinning())
        spinner.hide()
        self.assertFalse(spinner.is_spinning())

    def test_widget_helpers_carry_the_style_properties(self) -> None:
        self.assertTrue(button("Primary", kind="primary").property("kind") == "primary")
        self.assertEqual(button("Go", size="lg").property("scale"), "lg")
        self.assertTrue(button("+", icon_only=True).property("iconOnly"))
        self.assertEqual(badge("Connected", "success").property("badge"), "success")
        self.assertEqual(avatar("M", "lg").property("avatar"), "lg")

    def test_style_tree_sets_indent_rows_and_the_accent_edge_delegate(self) -> None:
        from PySide6.QtWidgets import QTreeWidget

        from oxide_theme_qt import RowDelegate, style_tree

        tree = QTreeWidget()
        style_tree(tree, accent="#e66100")
        self.assertEqual(tree.indentation(), 16)
        self.assertTrue(tree.uniformRowHeights())
        self.assertIsInstance(tree.itemDelegate(), RowDelegate)
        self.assertEqual(tree.itemDelegate()._tokens.css("accent"), "#e66100")

    def test_the_preview_builds_and_renders(self) -> None:
        app = QApplication.instance() or QApplication([])
        apply(app, "#e66100")
        window = build_preview("#e66100")
        window.show()
        app.processEvents()
        image = window.grab()
        self.assertFalse(image.isNull())
        window.close()


if __name__ == "__main__":
    unittest.main()
