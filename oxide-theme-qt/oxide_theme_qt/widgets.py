"""Controls and helpers for the parts QSS cannot draw.

Everything static lives in the stylesheet; this module has the two controls
that need motion or exact shapes (the toggle and the spinner), plus small
helpers for setting the style's properties on ordinary Qt widgets and for the
gaps QSS cannot express (tree indentation, repolishing after a property
change).
"""

from __future__ import annotations

from PySide6.QtCore import QEasingCurve, QRectF, QSize, Qt, QTimer, QVariantAnimation
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (
    QAbstractButton,
    QFrame,
    QLabel,
    QPushButton,
    QStyle,
    QStyledItemDelegate,
    QTreeView,
    QWidget,
)

from .tokens import DEFAULT_ACCENT, Tokens

# Toggle geometry: 40x22 track, 14px square knob inset 3px, 18px travel.
TRACK_WIDTH = 40.0
TRACK_HEIGHT = 22.0
TRACK_INSET = 2.0  # room around the track for the focus ring
KNOB_SIZE = 14.0
KNOB_INSET = 3.0
KNOB_TRAVEL = 18.0
KNOB_MS = 150  # the style's transform timing


def repolish(widget: QWidget) -> None:
    """Re-apply the stylesheet after a dynamic property (`kind`, `badge`, ...)
    changed; Qt only reads those properties on polish."""
    style = widget.style()
    style.unpolish(widget)
    style.polish(widget)
    widget.update()


def set_property(widget: QWidget, name: str, value) -> None:
    """Set a style property and repolish."""
    widget.setProperty(name, value)
    repolish(widget)


def button(
    text: str = "",
    *,
    kind: str = "default",
    size: str = "md",
    icon_only: bool = False,
    parent: QWidget | None = None,
) -> QPushButton:
    """A button carrying the style's `kind` (`default`, `primary`, `ghost`,
    `danger`), `size` (`sm`, `md`, `lg`) and `iconOnly` properties."""
    result = QPushButton(text, parent)
    if kind != "default":
        result.setProperty("kind", kind)
    if size != "md":
        # `scale`, not `size`: QWidget already owns the `size` property.
        result.setProperty("scale", size)
    if icon_only:
        result.setProperty("iconOnly", True)
    return result


def badge(text: str, status: str, parent: QWidget | None = None) -> QLabel:
    """A status badge: colored label on a 14% tint with a 1px line."""
    label = QLabel(text, parent)
    label.setProperty("badge", status)
    return label


def chip(text: str, parent: QWidget | None = None) -> QPushButton:
    """A 28px chip."""
    result = QPushButton(text, parent)
    result.setProperty("chip", True)
    return result


def avatar(text: str = "", size: str = "md", parent: QWidget | None = None) -> QLabel:
    """A square avatar (28, 36 or 48px). Not a circle."""
    label = QLabel(text, parent)
    label.setProperty("avatar", size)
    label.setAlignment(Qt.AlignmentFlag.AlignCenter)
    return label


def skeleton(width: int, height: int, parent: QWidget | None = None) -> QFrame:
    """A static placeholder block in `--surface-2`."""
    block = QFrame(parent)
    block.setProperty("skeleton", True)
    block.setFixedSize(width, height)
    return block


def empty_state(text: str, parent: QWidget | None = None) -> QFrame:
    """Centered muted text in a dashed 1px box."""
    frame = QFrame(parent)
    frame.setObjectName("Empty")
    from PySide6.QtWidgets import QVBoxLayout

    layout = QVBoxLayout(frame)
    layout.setContentsMargins(16, 16, 16, 16)
    label = QLabel(text, frame)
    label.setObjectName("EmptyText")
    label.setAlignment(Qt.AlignmentFlag.AlignCenter)
    layout.addWidget(label)
    return frame


class RowDelegate(QStyledItemDelegate):
    """Draws the style's 2px accent left edge on a selected row.

    QSS `border-left` on `::item` filled the whole branch indicator with the
    accent colour instead of drawing a hairline, so the edge is painted here,
    over the ordinary selected-row fill from the stylesheet.
    """

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        accent: str = DEFAULT_ACCENT,
        tokens: Tokens | None = None,
    ) -> None:
        super().__init__(parent)
        self._tokens = tokens or Tokens.dark(accent)

    def paint(self, painter, option, index) -> None:
        super().paint(painter, option, index)
        if option.state & QStyle.StateFlag.State_Selected:
            painter.save()
            # At the row's left edge, not the item's: in a tree the item
            # rect starts after the branch indentation.
            painter.fillRect(
                0,
                option.rect.top(),
                2,
                option.rect.height(),
                self._tokens.qcolor("accent"),
            )
            painter.restore()


def style_tree(
    view: QTreeView,
    indent: int = 16,
    *,
    accent: str = DEFAULT_ACCENT,
    tokens: Tokens | None = None,
) -> None:
    """Give a tree view the style's 16px indent, uniform 28px rows and the
    selected-row accent edge."""
    view.setIndentation(indent)
    view.setUniformRowHeights(True)
    view.setItemDelegate(RowDelegate(view, accent=accent, tokens=tokens))


class Toggle(QAbstractButton):
    """The style's toggle.

    40x22 track, `--surface-2` fill and a 1px `--line` border; on, the track
    takes the primary treatment (accent tint, accent outline). The 14px square
    knob is inset 3px, never accented, and travels 18px over 150ms (the style's
    transform timing). Disabled is half opacity and answers nothing.
    """

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        accent: str = DEFAULT_ACCENT,
        tokens: Tokens | None = None,
        checked: bool = False,
    ) -> None:
        super().__init__(parent)
        self._tokens = tokens or Tokens.dark(accent)
        self.setCheckable(True)
        self.setChecked(checked)
        self.setFixedSize(
            int(TRACK_WIDTH + 2 * TRACK_INSET), int(TRACK_HEIGHT + 2 * TRACK_INSET)
        )
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._progress = 1.0 if checked else 0.0
        self._animation = QVariantAnimation(self)
        self._animation.setDuration(KNOB_MS)
        self._animation.setEasingCurve(QEasingCurve.Type.InOutQuad)
        self._animation.valueChanged.connect(self._set_progress)

    # ------------------------------------------------------------- state

    def setChecked(self, checked: bool) -> None:  # noqa: N802 - Qt API
        """Programmatic state: the knob goes there at once, no animation."""
        super().setChecked(checked)
        if hasattr(self, "_animation"):
            self._animation.stop()
            self._progress = 1.0 if checked else 0.0
            self.update()

    def nextCheckState(self) -> None:  # noqa: N802 - Qt API
        super().nextCheckState()
        self._animate_to(1.0 if self.isChecked() else 0.0)

    def _animate_to(self, target: float) -> None:
        self._animation.stop()
        self._animation.setStartValue(self._progress)
        self._animation.setEndValue(target)
        self._animation.start()

    def _set_progress(self, value) -> None:
        self._progress = float(value)
        self.update()

    def sizeHint(self) -> QSize:  # noqa: N802 - Qt API
        return self.size()

    # ------------------------------------------------------------ painting

    def paintEvent(self, _event) -> None:  # noqa: N802 - Qt API
        tokens = self._tokens
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        if not self.isEnabled():
            painter.setOpacity(0.5)
        progress = max(0.0, min(1.0, self._progress))
        track = QRectF(TRACK_INSET, TRACK_INSET, TRACK_WIDTH, TRACK_HEIGHT)
        inner = track.adjusted(0.5, 0.5, -0.5, -0.5)

        resting_fill = tokens.qcolor("surface_2")
        active_fill = tokens.qcolor("accent_tint")
        fill = _blend(resting_fill, active_fill, progress)
        painter.fillRect(inner, fill)

        resting_edge = tokens.qcolor("line_hover") if self.underMouse() else tokens.qcolor("line")
        active_edge = (
            tokens.qcolor("accent_hover") if self.underMouse() else tokens.qcolor("accent")
        )
        painter.setPen(_blend(resting_edge, active_edge, progress))
        painter.drawRect(inner)

        knob_x = track.x() + KNOB_INSET + KNOB_TRAVEL * progress
        knob_y = track.y() + (TRACK_HEIGHT - KNOB_SIZE) / 2.0
        painter.fillRect(
            QRectF(knob_x, knob_y, KNOB_SIZE, KNOB_SIZE), tokens.qcolor("text")
        )

        if self.hasFocus() and self.focusPolicy() != Qt.FocusPolicy.NoFocus:
            ring = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
            painter.setPen(QPen(tokens.qcolor("text"), 1.0))
            painter.drawRect(ring)
        painter.end()

    # -------------------------------------------------------------- input

    def enterEvent(self, event) -> None:  # noqa: N802 - Qt API
        super().enterEvent(event)
        self.update()

    def leaveEvent(self, event) -> None:  # noqa: N802 - Qt API
        super().leaveEvent(event)
        self.update()

    def keyPressEvent(self, event) -> None:  # noqa: N802 - Qt API
        if event.key() in (Qt.Key.Key_Space, Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.click()
            event.accept()
            return
        super().keyPressEvent(event)


class Spinner(QWidget):
    """The style's spinner: a 16px circle, 2px ring in `--line-hover`, turning."""

    def __init__(self, parent: QWidget | None = None, *, tokens: Tokens | None = None) -> None:
        super().__init__(parent)
        self._tokens = tokens or Tokens.dark()
        self._angle = 0
        self._timer = QTimer(self)
        self._timer.setInterval(16)
        self._timer.timeout.connect(self._tick)
        self.setFixedSize(16, 16)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

    def start(self) -> None:
        """Begin turning (calling it twice does nothing)."""
        if not self._timer.isActive():
            self._timer.start()

    def stop(self) -> None:
        if self._timer.isActive():
            self._timer.stop()

    def is_spinning(self) -> bool:
        return self._timer.isActive()

    def showEvent(self, event) -> None:  # noqa: N802 - Qt API
        super().showEvent(event)
        self.start()

    def hideEvent(self, event) -> None:  # noqa: N802 - Qt API
        super().hideEvent(event)
        self.stop()

    def _tick(self) -> None:
        self._angle = (self._angle + 6) % 360
        self.update()

    def paintEvent(self, _event) -> None:  # noqa: N802 - Qt API
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        if not self.isEnabled():
            painter.setOpacity(0.5)
        pen = QPen(self._tokens.qcolor("line_hover"), 2.0)
        pen.setCapStyle(Qt.PenCapStyle.FlatCap)
        painter.setPen(pen)
        rect = QRectF(self.rect()).adjusted(1.0, 1.0, -1.0, -1.0)
        # A 270-degree arc of the ring, turning.
        painter.drawArc(rect, -self._angle * 16, 270 * 16)
        painter.end()


def _blend(first: QColor, second: QColor, weight: float) -> QColor:
    weight = max(0.0, min(1.0, weight))
    return QColor(
        round(first.red() * (1.0 - weight) + second.red() * weight),
        round(first.green() * (1.0 - weight) + second.green() * weight),
        round(first.blue() * (1.0 - weight) + second.blue() * weight),
        round(first.alpha() * (1.0 - weight) + second.alpha() * weight),
    )
