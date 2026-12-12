"""The tray row remembers its order and its hidden icons."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QRect, QSize  # noqa: E402
from PySide6.QtWidgets import QApplication, QWidget  # noqa: E402

from oxide_panel_qt import config  # noqa: E402
from oxide_panel_qt.protocol import TrayItem  # noqa: E402
from oxide_panel_qt.tray import TrayRow  # noqa: E402


class Panel(QWidget):
    panel_position = "top"

    def __init__(self, layout_conf, sent):
        super().__init__()
        self.layout_conf = layout_conf
        self.sent = sent
        self.channel = type("Channel", (), {"send": sent})()
        self.driver = type("Driver", (), {"add": lambda _cb: None, "now": lambda: 0.0})()

    def window_size(self):
        return QSize(1280, 800)

    def bar_rect(self):
        return QRect(0, 0, 1280, 40)

    def update_mask(self):
        pass


class TrayOrder(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory(prefix="oxide-tray-")
        self.sent: list[str] = []
        self.panel = Panel(
            config.Layout.load(Path(self.directory.name) / "panel.conf"), self.sent.append
        )

    def tearDown(self) -> None:
        self.directory.cleanup()

    def test_hidden_icons_leave_the_row_and_can_come_back(self) -> None:
        row = TrayRow(self.panel, self.panel)
        trays = [
            TrayItem("one", "", "One"),
            TrayItem("two", "", "Two"),
            TrayItem("three", "", "Three"),
        ]
        row.set_items(trays)
        self.assertEqual([glyph.item.id for glyph in row.glyphs], ["one", "two", "three"])

        self.panel.layout_conf.set_tray_hidden({"two"})
        row.rebuild()
        self.assertEqual([glyph.item.id for glyph in row.glyphs], ["one", "three"])
        row.unhide("two")
        self.assertEqual([glyph.item.id for glyph in row.glyphs], ["one", "two", "three"])

    def test_a_click_activates_the_item(self) -> None:
        row = TrayRow(self.panel, self.panel)
        row.activate("one")
        self.assertEqual(self.sent, ["tray-activate\tone"])

    def test_dropping_on_the_arrow_hides_an_icon(self) -> None:
        row = TrayRow(self.panel, self.panel)
        row.set_items([TrayItem("one", "", "One"), TrayItem("two", "", "Two")])
        row.resize(200, 34)
        row.layout().activate()
        event = type(
            "Drop",
            (),
            {
                "mimeData": lambda self: type("Mime", (), {"text": lambda self: "one"})(),
                "position": lambda self: type("Pos", (), {"x": lambda self: row.arrow.geometry().center().x()})(),
                "acceptProposedAction": lambda self: None,
            },
        )()
        row.dropEvent(event)
        self.assertIn("one", self.panel.layout_conf.tray_hidden)
        self.assertEqual([glyph.item.id for glyph in row.glyphs], ["two"])


if __name__ == "__main__":
    unittest.main()
