"""A preview of the Oxide Desktop theme: every component in the style.

Run it with `python -m oxide_theme_qt` (or `oxide-theme-qt`). It is also what
the tests render offscreen to check the theme applies.
"""

from __future__ import annotations

import sys
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QMainWindow,
    QPlainTextEdit,
    QProgressBar,
    QRadioButton,
    QScrollArea,
    QSlider,
    QTabWidget,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from .stylesheet import stylesheet
from .style import apply
from .system import write_theme
from .tokens import DEFAULT_ACCENT, Tokens
from .widgets import (
    Spinner,
    Toggle,
    avatar,
    badge,
    button,
    chip,
    empty_state,
    skeleton,
    style_tree,
)


def _section(title: str, body: QWidget | None = None) -> tuple[QFrame, QVBoxLayout]:
    card = QFrame()
    card.setObjectName("Card")
    layout = QVBoxLayout(card)
    layout.setContentsMargins(16, 14, 16, 16)
    layout.setSpacing(12)
    label = QLabel(title)
    label.setStyleSheet("font-weight: 600; font-size: 9pt; color: rgba(232, 232, 232, 0.6);")
    layout.addWidget(label)
    if body is not None:
        layout.addWidget(body)
    return card, layout


def _row(*widgets: QWidget, spacing: int = 10) -> QWidget:
    row = QWidget()
    layout = QHBoxLayout(row)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(spacing)
    for widget in widgets:
        layout.addWidget(widget)
    layout.addStretch(1)
    return row


def build_preview(accent: str = DEFAULT_ACCENT) -> QMainWindow:
    """The demo window. Caller applies the theme (or use `main`)."""
    tokens = Tokens.dark(accent)
    window = QMainWindow()
    window.setWindowTitle("Oxide Desktop Theme")
    window.resize(980, 860)

    header = QFrame()
    header.setObjectName("Header")
    header_layout = QHBoxLayout(header)
    header_layout.setContentsMargins(16, 0, 16, 0)
    header_layout.addWidget(QLabel("Theme preview"))
    header_layout.addStretch(1)
    header_layout.addWidget(badge("info", "info"))
    window.setMenuWidget(header)

    page = QWidget()
    page.setObjectName("Root")
    column = QVBoxLayout(page)
    column.setContentsMargins(20, 20, 20, 20)
    column.setSpacing(16)

    # ---------------------------------------------------------- buttons
    card, body = _section("Buttons")
    disabled = button("Disabled")
    disabled.setEnabled(False)
    body.addWidget(_row(
        button("Default"),
        button("Primary", kind="primary"),
        button("Ghost", kind="ghost"),
        button("Danger", kind="danger"),
        disabled,
    ))
    body.addWidget(_row(
        button("Small", size="sm"),
        button("Large", size="lg"),
        button("Icon", icon_only=True),
        button("Primary", kind="primary", size="sm"),
    ))
    column.addWidget(card)

    # ----------------------------------------------------------- inputs
    card, body = _section("Inputs")
    field = QLineEdit()
    field.setPlaceholderText("Search or type a value")
    error = QLineEdit("not-an-address")
    error.setProperty("error", True)
    combo = QComboBox()
    combo.addItems(["Fill", "Fit", "Stretch", "Center"])
    textarea = QPlainTextEdit()
    textarea.setPlaceholderText("A message")
    body.addWidget(field)
    body.addWidget(error)
    body.addWidget(combo)
    body.addWidget(textarea)
    column.addWidget(card)

    # --------------------------------------------------- controls
    card, body = _section("Controls")
    check = QCheckBox("Reduce motion")
    check.setChecked(True)
    radio = QRadioButton("Balanced")
    radio.setChecked(True)
    toggle = Toggle(tokens=tokens, checked=True)
    slider = QSlider(Qt.Orientation.Horizontal)
    slider.setRange(0, 100)
    slider.setValue(60)
    slider.setFixedWidth(260)
    progress = QProgressBar()
    progress.setRange(0, 100)
    progress.setValue(65)
    progress.setFixedWidth(260)
    spinner = Spinner(tokens=tokens)
    body.addWidget(_row(check, radio, toggle))
    body.addWidget(_row(slider, progress, spinner))
    column.addWidget(card)

    # ----------------------------------------------------- tabs & segmented
    card, body = _section("Tabs and segmented control")
    tabs = QTabWidget()
    for name in ("General", "Appearance", "Keyboard"):
        tabs.addTab(QLabel(f"  {name} page"), name)
    body.addWidget(tabs)
    segmented = QFrame()
    segmented.setObjectName("Segmented")
    seg_layout = QHBoxLayout(segmented)
    seg_layout.setContentsMargins(2, 2, 2, 2)
    seg_layout.setSpacing(0)
    for index, name in enumerate(("Day", "Week", "Month")):
        seg = button(name)
        seg.setProperty("segment", True)
        seg.setCheckable(True)
        seg.setChecked(index == 0)
        seg_layout.addWidget(seg)
    body.addWidget(_row(segmented))
    column.addWidget(card)

    # ------------------------------------------------ lists, trees, tables
    card, body = _section("Lists and trees")
    tree = QTreeWidget()
    tree.setHeaderHidden(True)
    for top in ("Home", "Documents"):
        item = QTreeWidgetItem([top])
        item.addChild(QTreeWidgetItem(["Nested item"]))
        tree.addTopLevelItem(item)
    tree.expandAll()
    tree.setSelectionMode(QTreeWidget.SelectionMode.SingleSelection)
    tree.topLevelItem(0).setSelected(True)
    tree.setFixedHeight(130)
    style_tree(tree, accent=accent)
    body.addWidget(tree)
    listing = QListWidget()
    listing.addItems(["First row", "Second row", "Third row"])
    listing.setFixedHeight(120)
    body.addWidget(listing)
    column.addWidget(card)

    # ---------------------------------------------- badges, chips, progress
    card, body = _section("Badges and chips")
    body.addWidget(_row(
        badge("Connected", "success"),
        badge("Warning", "warning"),
        badge("Error", "danger"),
        badge("Info", "info"),
        chip("Default"),
        chip("Filter"),
    ))
    column.addWidget(card)

    # ------------------------------------------------------- overlays
    card, body = _section("Overlays")
    alert = QFrame()
    alert.setObjectName("Alert")
    alert_layout = QHBoxLayout(alert)
    alert_layout.setContentsMargins(12, 10, 12, 10)
    alert_label = QLabel("Something needs attention")
    alert_label.setProperty("status", "danger")
    alert_layout.addWidget(alert_label)
    body.addWidget(alert)
    column.addWidget(card)

    # ------------------------------------------- loading and empty states
    card, body = _section("Loading and empty states")
    body.addWidget(_row(skeleton(120, 14), skeleton(80, 14), skeleton(180, 14)))
    body.addWidget(empty_state("Nothing here yet"))
    column.addWidget(card)

    # ----------------------------------------------------------- avatars
    card, body = _section("Avatars")
    body.addWidget(_row(avatar("M", "sm"), avatar("M", "md"), avatar("M", "lg")))
    column.addWidget(card)

    column.addStretch(1)

    scroll = QScrollArea()
    scroll.setWidgetResizable(True)
    scroll.setWidget(page)
    window.setCentralWidget(scroll)
    return window


def main(argv: list[str] | None = None) -> int:
    """Run the preview, or write the stylesheet with `--qss PATH` (`-` for
    stdout) so any Qt app can use it with `-stylesheet PATH`."""
    argv = list(sys.argv if argv is None else argv)
    accent = DEFAULT_ACCENT
    qss_out: str | None = None
    install = False
    rest: list[str] = []
    index = 0
    while index < len(argv):
        argument = argv[index]
        if argument == "--accent" and index + 1 < len(argv):
            accent = argv[index + 1]
            index += 2
            continue
        if argument == "--install":
            install = True
            index += 1
            continue
        if argument == "--qss":
            if index + 1 < len(argv):
                qss_out = argv[index + 1]
                index += 2
            else:
                qss_out = "-"
                index += 1
            continue
        rest.append(argument)
        index += 1

    if install:
        # Write the files other toolkits read: oxide.qss for Qt apps started
        # with -stylesheet, and gtk-3.0/gtk-4.0 gtk.css for GTK apps.
        for path in write_theme(accent):
            print(f"wrote {path}")
        if qss_out is None:
            return 0
    if qss_out is not None:
        text = stylesheet(accent)
        if qss_out == "-":
            sys.stdout.write(text)
        else:
            Path(qss_out).expanduser().write_text(text, encoding="utf-8")
            print(f"wrote {qss_out}")
        return 0

    app = QApplication(rest)
    app.setApplicationName("Oxide Theme Preview")
    apply(app, accent)
    window = build_preview(accent)
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
