"""Small Qt widget kit for the settings window."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

from PySide6.QtCore import (
    QDir,
    QEasingCurve,
    QEvent,
    QModelIndex,
    QObject,
    QPoint,
    QParallelAnimationGroup,
    QPropertyAnimation,
    QRect,
    QSize,
    Qt,
    QTimer,
    QVariantAnimation,
    Signal,
)
from PySide6.QtGui import QColor, QIcon, QImageReader, QPainter, QPalette, QPen, QPixmap
from PySide6.QtWidgets import (
    QAbstractButton,
    QAbstractItemView,
    QApplication,
    QComboBox,
    QFileIconProvider,
    QFileSystemModel,
    QFrame,
    QGraphicsOpacityEffect,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QListView,
    QMenu,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSlider,
    QStyle,
    QStyledItemDelegate,
    QTreeView,
    QVBoxLayout,
    QWidget,
)

from . import icons


def fade_in(widget: QWidget, duration: int = 160) -> None:
    """Fade a widget in and drop the effect when the animation ends.

    Leaving a QGraphicsOpacityEffect in place would keep compositing the
    widget long after the animation is over.
    """
    previous = getattr(widget, "_fade_animation", None)
    if previous is not None:
        previous.stop()
    effect = QGraphicsOpacityEffect(widget)
    effect.setOpacity(0.0)
    widget.setGraphicsEffect(effect)
    animation = QPropertyAnimation(effect, b"opacity", widget)
    animation.setDuration(duration)
    animation.setStartValue(0.0)
    animation.setEndValue(1.0)
    animation.setEasingCurve(QEasingCurve.Type.OutCubic)
    animation.finished.connect(lambda: widget.setGraphicsEffect(None))
    widget._fade_animation = animation
    animation.start()


class Row(QFrame):
    """A settings row: title, optional subtitle, and a suffix control."""

    def __init__(
        self,
        title: str = "",
        subtitle: str = "",
        icon_name: str | None = None,
    ) -> None:
        super().__init__()
        self.setObjectName("Row")
        self.setProperty("actionable", False)
        self._action: Callable[[], None] | None = None
        self._hover = 0.0
        self._hover_animation = QVariantAnimation(self)
        self._hover_animation.setDuration(110)
        self._hover_animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._hover_animation.valueChanged.connect(self._set_hover)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(12)
        self._layout = layout

        if icon_name is not None:
            image = QLabel()
            image.setPixmap(icons.icon(icon_name, 20).pixmap(20, 20))
            image.setAttribute(Qt.WA_TransparentForMouseEvents, True)
            layout.addWidget(image)
            self._icon_label = image
        else:
            self._icon_label = None

        text = QVBoxLayout()
        text.setSpacing(3)
        text.setContentsMargins(0, 0, 0, 0)

        self.title_row = QHBoxLayout()
        self.title_row.setSpacing(8)
        self.title_row.setContentsMargins(0, 0, 0, 0)
        self.title_label = QLabel(title)
        self.title_label.setObjectName("RowTitle")
        self.title_label.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.title_suffix = QHBoxLayout()
        self.title_suffix.setSpacing(6)
        self.title_suffix.setContentsMargins(0, 0, 0, 0)
        self.title_row.addWidget(self.title_label)
        self.title_row.addLayout(self.title_suffix)
        self.title_row.addStretch(1)
        text.addLayout(self.title_row)

        self.subtitle_label = QLabel(subtitle)
        self.subtitle_label.setObjectName("RowSubtitle")
        self.subtitle_label.setWordWrap(True)
        self.subtitle_label.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.subtitle_label.setVisible(bool(subtitle))
        text.addWidget(self.subtitle_label)

        layout.addLayout(text, 1)

        self.suffix = QHBoxLayout()
        self.suffix.setSpacing(8)
        self.suffix.setContentsMargins(0, 0, 0, 0)
        layout.addLayout(self.suffix)

    def add_suffix(self, widget: QWidget) -> None:
        widget.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Fixed)
        self.suffix.addWidget(widget, 0, Qt.AlignVCenter)

    def add_prefix(self, widget: QWidget) -> None:
        widget.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Fixed)
        self._layout.insertWidget(0, widget, 0, Qt.AlignVCenter)

    def add_title_suffix(self, widget: QWidget) -> None:
        widget.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Fixed)
        self.title_suffix.addWidget(widget, 0, Qt.AlignVCenter)

    def set_action(self, action: Callable[[], None] | QAbstractButton) -> None:
        if isinstance(action, QAbstractButton):
            self._action = action.click
        else:
            self._action = action
        self.setProperty("actionable", True)
        self.setAttribute(Qt.WA_Hover, True)
        self._repolish()

    def set_title(self, title: str) -> None:
        self.title_label.setText(title)

    def set_icon(self, name: str) -> None:
        if self._icon_label is not None:
            self._icon_label.setPixmap(icons.icon(name, 20).pixmap(20, 20))

    def set_subtitle(self, subtitle: str) -> None:
        self.subtitle_label.setText(subtitle)
        self.subtitle_label.setVisible(bool(subtitle))

    def _repolish(self) -> None:
        self.style().unpolish(self)
        self.style().polish(self)
        self.update()

    def _set_hover(self, value: Any) -> None:
        self._hover = float(value)
        self.update()

    def _animate_hover(self, target: float) -> None:
        if self._action is None:
            return
        self._hover_animation.stop()
        self._hover_animation.setStartValue(self._hover)
        self._hover_animation.setEndValue(target)
        self._hover_animation.start()

    def enterEvent(self, event) -> None:  # noqa: N802 - Qt API
        self._animate_hover(1.0)
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802 - Qt API
        self._animate_hover(0.0)
        super().leaveEvent(event)

    def paintEvent(self, event) -> None:  # noqa: N802 - Qt API
        if self._action is not None and self._hover > 0.001:
            painter = QPainter(self)
            painter.setRenderHint(QPainter.Antialiasing)
            painter.setPen(Qt.NoPen)
            plate = QColor(255, 255, 255)
            plate.setAlphaF(0.05 * self._hover)
            painter.setBrush(plate)
            painter.drawRect(self.rect().adjusted(0, 1, 0, -1))
            painter.end()
        super().paintEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802 - Qt API
        if event.button() == Qt.LeftButton and self._action is not None:
            self._action()
            event.accept()
            return
        super().mouseReleaseEvent(event)


class Switch(QAbstractButton):
    """A small dark knob on an accent track."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setCheckable(True)
        self.setFixedSize(40, 22)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setMouseTracking(True)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self._hover = False
        self._offset = 0.0
        self._animation = QVariantAnimation(self)
        self._animation.setDuration(130)
        self._animation.valueChanged.connect(self._animate)
        self.toggled.connect(self._toggled)

    def sizeHint(self) -> QSize:
        return QSize(40, 22)

    def enterEvent(self, _event) -> None:  # noqa: N802 - Qt API
        self._hover = True
        self.update()

    def leaveEvent(self, _event) -> None:  # noqa: N802 - Qt API
        self._hover = False
        self.update()

    def _toggled(self, checked: bool) -> None:
        self._animation.stop()
        self._animation.setStartValue(self._offset)
        self._animation.setEndValue(1.0 if checked else 0.0)
        self._animation.start()

    def _animate(self, value: Any) -> None:
        self._offset = float(value)
        self.update()

    def paintEvent(self, _event) -> None:  # noqa: N802 - Qt API
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        accent = self.palette().highlight().color()
        if self.isChecked():
            track = QColor(accent)
            track.setAlphaF(0.65)
        else:
            track = QColor(255, 255, 255, 38)
        brighten = self._hover
        border = QColor(255, 255, 255)
        border.setAlphaF(0.38 if brighten else 0.12)
        painter.setPen(QPen(border, 1))
        painter.setBrush(track)
        painter.drawRect(self.rect().adjusted(0, 0, -1, -1))

        x = 3 + self._offset * 18
        role = (
            QPalette.ColorRole.HighlightedText
            if self.isChecked()
            else QPalette.ColorRole.Text
        )
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(self.palette().color(role))
        painter.drawRect(int(x), 3, 14, 14)
        painter.end()


class Slider(QSlider):
    """A material-style horizontal slider that reports a settled value."""

    committed = Signal(int)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(Qt.Horizontal, parent)
        self.setRange(0, 100)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(160)
        self._timer.timeout.connect(self._commit)
        self.valueChanged.connect(lambda _value: self._timer.start())
        self.sliderReleased.connect(self._commit)

    def _commit(self) -> None:
        self._timer.stop()
        self.committed.emit(self.value())

    def _set_from_x(self, x: float) -> None:
        # The thumb is a 16px square, so the track between its centre positions
        # starts and ends 8px in from each edge.
        span = max(1, self.width() - 16)
        ratio = min(1.0, max(0.0, (x - 8) / span))
        self.setValue(
            round(self.minimum() + ratio * (self.maximum() - self.minimum()))
        )

    def mousePressEvent(self, event) -> None:  # noqa: N802 - Qt API
        if event.button() == Qt.LeftButton:
            self.setSliderDown(True)
            self._set_from_x(event.position().x())
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802 - Qt API
        if self.isSliderDown():
            self._set_from_x(event.position().x())
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802 - Qt API
        if event.button() == Qt.LeftButton and self.isSliderDown():
            self._set_from_x(event.position().x())
            self.setSliderDown(False)
            # No explicit _commit(): releasing the slider emits
            # sliderReleased, which is already connected to it. Calling it
            # here too would commit the release twice.
            event.accept()
            return
        super().mouseReleaseEvent(event)


class AnimatedProgressBar(QProgressBar):
    """A progress bar whose value slides instead of jumping."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._animation = QVariantAnimation(self)
        self._animation.setDuration(280)
        self._animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._animation.valueChanged.connect(
            lambda value: super(AnimatedProgressBar, self).setValue(int(value))
        )

    def set_smooth_value(self, value: int) -> None:
        self._animation.stop()
        self._animation.setStartValue(self.value())
        self._animation.setEndValue(value)
        self._animation.start()


class Radio(QAbstractButton):
    """A Material-style radio indicator with no text.

    Qt stylesheet border-radius rounds the corners of the indicator's box;
    painting an ellipse is the only way to guarantee a circle at every size
    and scale.
    """

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setCheckable(True)
        self.setFixedSize(22, 22)
        self.setFocusPolicy(Qt.NoFocus)

    def paintEvent(self, _event) -> None:  # noqa: N802 - Qt API
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        accent = self.palette().highlight().color()
        if not self.isEnabled():
            accent.setAlphaF(0.45)
        rect = self.rect().adjusted(2, 2, -2, -2)
        if self.isChecked():
            painter.setPen(QPen(accent, 2))
            painter.setBrush(Qt.NoBrush)
            painter.drawEllipse(rect)
            painter.setPen(Qt.NoPen)
            painter.setBrush(accent)
            painter.drawEllipse(rect.adjusted(5, 5, -5, -5))
        else:
            color = QColor(255, 255, 255, 140 if self.underMouse() else 76)
            if not self.isEnabled():
                color.setAlpha(38)
            painter.setPen(QPen(color, 2))
            painter.setBrush(Qt.NoBrush)
            painter.drawEllipse(rect)
        painter.end()


class Badge(QLabel):
    def __init__(self, text: str = "", tone: str = "accent") -> None:
        super().__init__(text)
        self.setProperty("badge", tone)
        self.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Maximum)
        self.setAlignment(Qt.AlignCenter)


class SwitchRow(Row):
    def __init__(
        self,
        title: str,
        subtitle: str = "",
        icon_name: str | None = None,
    ) -> None:
        super().__init__(title, subtitle, icon_name)
        self.switch = Switch()
        self.add_suffix(self.switch)
        self._callback: Callable[[SwitchRow, bool], None] | None = None
        self._block = False
        self.switch.toggled.connect(self._changed)
        self.set_action(self.switch.toggle)

    def connect_toggled(self, callback: Callable[[SwitchRow, bool], None]) -> None:
        self._callback = callback

    def _changed(self, active: bool) -> None:
        if not self._block and self._callback is not None:
            self._callback(self, active)

    def set_active(self, active: bool) -> None:
        self._block = True
        try:
            self.switch.setChecked(active)
        finally:
            self._block = False

    def get_active(self) -> bool:
        return self.switch.isChecked()


class SliderRow(Row):
    def __init__(
        self,
        title: str,
        subtitle: str = "",
        icon_name: str | None = None,
        minimum: float = 0,
        maximum: float = 100,
        step: float = 1,
        fmt: Callable[[float], str] | None = None,
    ) -> None:
        super().__init__(title, subtitle, icon_name)
        self._minimum = minimum
        self._maximum = maximum
        self._step = step or 1
        self._steps = max(1, round((maximum - minimum) / self._step))
        self._fmt = fmt or (lambda value: str(round(value)))
        self._callback: Callable[[float], None] | None = None
        self._block = False
        # Coalesces drags: the label updates on every pixel, but the backend
        # only hears the latest value at most once per tick, on this thread.
        self._pending: float | None = None
        self._coalesce = QTimer(self)
        self._coalesce.setSingleShot(True)
        self._coalesce.setInterval(40)
        self._coalesce.timeout.connect(self._flush_pending)

        holder = QWidget()
        layout = QHBoxLayout(holder)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)
        self.value_label = QLabel()
        self.value_label.setMinimumWidth(56)
        self.value_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.value_label.setStyleSheet("color: rgba(232,232,232,0.65);")
        self.slider = Slider()
        self.slider.setRange(0, self._steps)
        self.slider.setFixedWidth(190)
        layout.addWidget(self.value_label)
        layout.addWidget(self.slider)
        self.add_suffix(holder)

        self.slider.valueChanged.connect(self._value_changed)
        self.slider.committed.connect(self._committed)

    def connect_changed(self, callback: Callable[[float], None]) -> None:
        self._callback = callback

    def set_value(self, value: float) -> None:
        index = round((value - self._minimum) / self._step)
        index = max(0, min(self._steps, index))
        self._block = True
        try:
            # A programmatic reset wins over a queued drag: the pending value
            # would move the thumb back right after this refresh.
            self._pending = None
            self._coalesce.stop()
            self.slider.setValue(index)
            self.value_label.setText(self._fmt(value))
        finally:
            self._block = False

    def _value(self, index: int) -> float:
        return self._minimum + index * self._step

    def _value_changed(self, index: int) -> None:
        self.value_label.setText(self._fmt(self._value(index)))
        # Live: the label follows every pixel, while the backend only hears
        # the latest value at most once per tick. Programmatic syncs stay
        # blocked, and everything runs on the GUI thread.
        if self._block or self._callback is None:
            return
        self._pending = self._value(index)
        self._coalesce.start()

    def _flush_pending(self) -> None:
        if self._block or self._callback is None or self._pending is None:
            self._pending = None
            return
        value, self._pending = self._pending, None
        self._callback(value)

    def _committed(self, _index: int) -> None:
        # Values already reached the callback live through _value_changed;
        # calling it again here would apply the release twice. The commit
        # path stays wired as the settled-value signal.
        return


class MenuDelegate(QStyledItemDelegate):
    """Paint combo popup rows, including their hover and selected plates.

    Qt's stylesheet item:hover selector does not reach the combo's private
    popup list, and forcing row sizes through the stylesheet made the list's
    hit areas overlap. The row height and the plates are therefore set here,
    where the view takes its layout from the delegate.
    """

    ROW_HEIGHT = 32

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.hovered = -1

    def set_hovered(self, row: int) -> None:
        if row == self.hovered:
            return
        self.hovered = row
        parent = self.parent()
        if isinstance(parent, QWidget):
            parent.viewport().update()

    def sizeHint(self, option, index) -> QSize:  # noqa: N802 - Qt API
        size = super().sizeHint(option, index)
        return QSize(max(size.width() + 20, 120), self.ROW_HEIGHT)

    def paint(self, painter, option, index) -> None:  # noqa: N802 - Qt API
        selected = bool(option.state & QStyle.State_Selected)
        hovered = index.row() == self.hovered or bool(
            option.state & QStyle.State_MouseOver
        )
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing, True)
        plate = option.rect.adjusted(2, 2, -2, -2)
        if selected:
            colour = option.palette.highlight().color()
            colour.setAlpha(48)
        elif hovered:
            colour = QColor(255, 255, 255, 16)
        else:
            colour = None
        if colour is not None:
            painter.setPen(Qt.NoPen)
            painter.setBrush(colour)
            painter.drawRect(plate)
        painter.setPen(QColor("#e8e8e8") if not selected else QColor("#ffffff"))
        text_rect = plate.adjusted(10, 0, -10, 0)
        text = str(index.data(Qt.DisplayRole) or "")
        painter.drawText(
            text_rect,
            Qt.AlignVCenter | Qt.AlignLeft,
            option.fontMetrics.elidedText(text, Qt.ElideRight, text_rect.width()),
        )
        painter.restore()


class MenuHoverFilter(QObject):
    """Track the row under the pointer for a combo popup."""

    def __init__(self, view: QWidget, delegate: MenuDelegate) -> None:
        super().__init__(view)
        self.view = view
        self.delegate = delegate

    def eventFilter(self, _obj: QObject, event: QEvent) -> bool:  # noqa: N802 - Qt API
        if event.type() == QEvent.Type.Leave:
            self.delegate.set_hovered(-1)
        return False


class AnimatedComboBox(QComboBox):
    """A dropdown whose list drops out of the button and back into it.

    Both directions use the cubic ease-out: the list arrives quickly and
    settles, and leaving it accelerates away the same way rather than the
    usual ease-in. The native popup has no animation of its own.
    """

    SLIDE = 8
    OPEN_MS = 150
    CLOSE_MS = 120

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._popup_group: QParallelAnimationGroup | None = None
        self._popup_effect: QGraphicsOpacityEffect | None = None
        self._popup_home: QPoint | None = None
        self._popup_delta = 0
        self._popup_serial = 0

    def _popup(self) -> QWidget | None:
        view = self.view()
        return view.window() if view is not None else None

    def showPopup(self) -> None:  # noqa: N802 - Qt API
        super().showPopup()
        popup = self._popup()
        if popup is None:
            return
        self._stop_popup()
        self._popup_serial += 1
        serial = self._popup_serial
        home = QPoint(popup.pos())
        below = (
            home.y() + popup.height() // 2
            >= self.mapToGlobal(QPoint(0, self.height() // 2)).y()
        )
        delta = self.SLIDE if below else -self.SLIDE
        self._popup_home = home
        self._popup_delta = delta
        effect = QGraphicsOpacityEffect(popup)
        effect.setOpacity(0.0)
        popup.setGraphicsEffect(effect)
        self._popup_effect = effect
        popup.move(home.x(), home.y() + delta)

        group = QParallelAnimationGroup(self)
        move = QPropertyAnimation(popup, b"pos", group)
        move.setStartValue(popup.pos())
        move.setEndValue(home)
        fade = QPropertyAnimation(effect, b"opacity", group)
        fade.setStartValue(0.0)
        fade.setEndValue(1.0)
        for animation in (move, fade):
            animation.setDuration(self.OPEN_MS)
            animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        group.finished.connect(lambda: self._opened(serial))
        group.start()
        self._popup_group = group

    def hidePopup(self) -> None:  # noqa: N802 - Qt API
        popup = self._popup()
        if popup is None or not popup.isVisible() or self._popup_group is not None:
            super().hidePopup()
            return
        self._stop_popup()
        self._popup_serial += 1
        serial = self._popup_serial
        effect = self._popup_effect
        if effect is None:
            effect = QGraphicsOpacityEffect(popup)
            effect.setOpacity(1.0)
            popup.setGraphicsEffect(effect)
            self._popup_effect = effect
        home = self._popup_home or QPoint(popup.pos())
        group = QParallelAnimationGroup(self)
        move = QPropertyAnimation(popup, b"pos", group)
        move.setStartValue(popup.pos())
        move.setEndValue(QPoint(home.x(), home.y() + self._popup_delta))
        fade = QPropertyAnimation(effect, b"opacity", group)
        fade.setStartValue(effect.opacity())
        fade.setEndValue(0.0)
        for animation in (move, fade):
            animation.setDuration(self.CLOSE_MS)
            animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        group.finished.connect(lambda: self._closed(serial))
        group.start()
        self._popup_group = group

    def _opened(self, serial: int) -> None:
        if serial != self._popup_serial:
            return
        self._popup_group = None
        popup = self._popup()
        if popup is not None:
            popup.setGraphicsEffect(None)
        self._popup_effect = None

    def _closed(self, serial: int) -> None:
        if serial != self._popup_serial:
            return
        self._popup_group = None
        popup = self._popup()
        if popup is not None:
            popup.setGraphicsEffect(None)
        self._popup_effect = None
        super().hidePopup()

    def _stop_popup(self) -> None:
        if self._popup_group is not None:
            self._popup_group.stop()
            self._popup_group = None


class DropdownRow(Row):
    def __init__(
        self,
        title: str,
        subtitle: str = "",
        icon_name: str | None = None,
    ) -> None:
        super().__init__(title, subtitle, icon_name)
        self.combo = AnimatedComboBox()
        self.combo.setMinimumWidth(150)
        view = QListView()
        view.setMouseTracking(True)
        view.setUniformItemSizes(False)
        view.setSelectionMode(QAbstractItemView.SingleSelection)
        view.setEditTriggers(QAbstractItemView.NoEditTriggers)
        view.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.combo.setView(view)
        view.viewport().setMouseTracking(True)
        delegate = MenuDelegate(view)
        view.setItemDelegate(delegate)
        view.entered.connect(lambda index: delegate.set_hovered(index.row()))
        view.viewport().installEventFilter(MenuHoverFilter(view, delegate))
        # The popup's container is a private QFrame whose default palette is
        # the light system palette. The item view does not cover the few
        # pixels the container reserves for its scroll arrows, which showed
        # up as white bands above and below the list.
        popup = self.combo.view().window()
        popup.setObjectName("ComboBoxPopup")
        popup.setAttribute(Qt.WA_StyledBackground, True)
        popup.setAttribute(Qt.WA_TranslucentBackground, True)
        popup.setAttribute(Qt.WA_NoSystemBackground, True)
        popup.setStyleSheet(
            "QFrame#ComboBoxPopup { background-color: #2b2b2b;"
            " border: 1px solid rgba(255, 255, 255, 0.12);"
            " border-radius: 0; }"
        )
        self.add_suffix(self.combo)
        self.set_action(lambda: self.combo.showPopup())
        self._callback: Callable[[object], None] | None = None
        self._block = False
        self.combo.currentIndexChanged.connect(self._changed)

    def connect_changed(self, callback: Callable[[object], None]) -> None:
        self._callback = callback

    def set_items(self, items: list[tuple[str, object]]) -> None:
        self._block = True
        try:
            self.combo.clear()
            for label, data in items:
                self.combo.addItem(label, data)
        finally:
            self._block = False

    def set_current_data(self, data: object) -> None:
        index = self.combo.findData(data)
        if index >= 0:
            self._block = True
            try:
                self.combo.setCurrentIndex(index)
            finally:
                self._block = False

    def current_data(self) -> object:
        return self.combo.currentData()

    def _changed(self, _index: int) -> None:
        if not self._block and self._callback is not None:
            self._callback(self.combo.currentData())


class Spinner(QWidget):
    """A small arc that turns while something is loading."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedSize(18, 18)
        self._angle = 0
        self._timer = QTimer(self)
        self._timer.setInterval(16)
        self._timer.timeout.connect(self._tick)

    def _tick(self) -> None:
        self._angle = (self._angle + 12) % 360
        self.update()

    def showEvent(self, event) -> None:  # noqa: N802 - Qt API
        super().showEvent(event)
        self._timer.start()

    def hideEvent(self, event) -> None:  # noqa: N802 - Qt API
        self._timer.stop()
        super().hideEvent(event)

    def paintEvent(self, event) -> None:  # noqa: N802 - Qt API
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        rect = self.rect().adjusted(3, 3, -3, -3)
        painter.setPen(QPen(QColor(255, 255, 255, 40), 2.4, Qt.SolidLine, Qt.RoundCap))
        painter.drawEllipse(rect)
        accent = self.palette().highlight().color()
        painter.setPen(QPen(accent, 2.4, Qt.SolidLine, Qt.RoundCap))
        painter.drawArc(rect, -self._angle * 16, 120 * 16)
        painter.end()


class LoadingRow(QWidget):
    """A basic centred spinner for the top of a page being loaded."""

    def __init__(self) -> None:
        super().__init__()
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 8, 0, 8)
        layout.setSpacing(0)
        layout.addStretch(1)
        layout.addWidget(Spinner(), 0, Qt.AlignVCenter)
        layout.addStretch(1)


class BusyButton(QPushButton):
    """A button that shows a small spinner at its right while it works.

    The spinner sits in the button's own right padding, so the label does not
    move and the progress appears where the click was made rather than
    somewhere else on the page.
    """

    def __init__(self, text: str = "", parent: QWidget | None = None) -> None:
        super().__init__(text, parent)
        self._busy = False
        self._spinner = Spinner(self)
        self._spinner.setFixedSize(14, 14)
        self._spinner.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self._spinner.hide()

    def set_busy(self, busy: bool) -> None:
        self._busy = busy
        self.setEnabled(not busy)
        # Room on the right for the spinner, so it never sits on the label.
        # The local rule only overrides the padding it names; the rest still
        # comes from the theme's QPushButton rules.
        self.setStyleSheet("padding-right: 26px;" if busy else "")
        self._spinner.setVisible(busy)
        self._place_spinner()

    def is_busy(self) -> bool:
        return self._busy

    def resizeEvent(self, event) -> None:  # noqa: N802 - Qt API
        super().resizeEvent(event)
        self._place_spinner()

    def _place_spinner(self) -> None:
        if not self._spinner.isVisible():
            return
        self._spinner.move(
            max(0, self.width() - 8 - self._spinner.width()),
            (self.height() - self._spinner.height()) // 2,
        )


class SignalMeter(QWidget):
    """Four bars that fill as a radio signal gets better."""

    def __init__(self, strength: int) -> None:
        super().__init__()
        self.setFixedSize(18, 14)
        self._strength = 0
        self.set_strength(strength)

    def set_strength(self, strength: int) -> None:
        self._strength = max(0, min(100, int(strength)))
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802 - Qt API
        painter = QPainter(self)
        painter.setPen(Qt.NoPen)
        filled = 0 if self._strength <= 0 else max(1, round(self._strength / 25))
        for index in range(4):
            height = 4 + index * 3
            painter.setBrush(
                QColor(255, 255, 255, 210) if index < filled else QColor(255, 255, 255, 46)
            )
            painter.drawRect(index * 5, 14 - height, 3, height)
        painter.end()


class SwitchOption(QWidget):
    def __init__(self, label: str) -> None:
        super().__init__()
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 4, 0, 4)
        layout.setSpacing(14)
        caption = QLabel(label)
        caption.setObjectName("OptionLabel")
        layout.addWidget(caption, 1)
        self.switch = Switch()
        layout.addWidget(self.switch, 0, Qt.AlignVCenter)

    def set_active(self, active: bool) -> None:
        self.switch.setChecked(active)

    def get_active(self) -> bool:
        return self.switch.isChecked()


class Notice(QFrame):
    def __init__(
        self,
        title: str,
        body: str,
        icon_name: str = "warning",
    ) -> None:
        super().__init__()
        self.setObjectName("Notice")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(12)
        image = QLabel()
        image.setPixmap(icons.icon(icon_name, 20).pixmap(20, 20))
        image.setAlignment(Qt.AlignTop)
        layout.addWidget(image, 0, Qt.AlignTop)
        text = QVBoxLayout()
        text.setSpacing(3)
        self.title_label = QLabel(title)
        self.title_label.setObjectName("NoticeTitle")
        self.body_label = QLabel(body)
        self.body_label.setObjectName("NoticeBody")
        self.body_label.setWordWrap(True)
        text.addWidget(self.title_label)
        text.addWidget(self.body_label)
        layout.addLayout(text, 1)

    def showEvent(self, event) -> None:  # noqa: N802 - Qt API
        super().showEvent(event)
        if not getattr(self, "_faded", False):
            self._faded = True
            fade_in(self, 190)


class EmptyState(QWidget):
    def __init__(self, title: str, icon_name: str = "info", body: str = "") -> None:
        super().__init__()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 34, 24, 34)
        layout.setSpacing(8)
        layout.setAlignment(Qt.AlignCenter)
        image = QLabel()
        image.setPixmap(icons.icon(icon_name, 42).pixmap(42, 42))
        image.setAlignment(Qt.AlignCenter)
        layout.addWidget(image)
        label = QLabel(title)
        label.setAlignment(Qt.AlignCenter)
        label.setStyleSheet("color: rgba(232,232,232,0.70); font-size: 11pt;")
        layout.addWidget(label)
        if body:
            hint = QLabel(body)
            hint.setAlignment(Qt.AlignCenter)
            hint.setWordWrap(True)
            hint.setStyleSheet("color: rgba(232,232,232,0.45); font-size: 9pt;")
            layout.addWidget(hint)


class Group(QWidget):
    """A titled card of rows with separators."""

    def __init__(self, title: str) -> None:
        super().__init__()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        self.title_label = QLabel(title)
        self.title_label.setObjectName("GroupTitle")
        # An empty heading is still a line of font height plus spacing, which
        # is what put a dead band between cards that have no group title.
        self.title_label.setVisible(bool(title))
        layout.addWidget(self.title_label)
        self.card = QFrame()
        self.card.setObjectName("GroupCard")
        self.rows = QVBoxLayout(self.card)
        self.rows.setContentsMargins(0, 0, 0, 0)
        self.rows.setSpacing(0)
        layout.addWidget(self.card)

    def add(self, row: QWidget) -> None:
        self.add_row(row)

    def add_row(self, row: QWidget) -> None:
        if self.rows.count() > 0:
            separator = QFrame()
            separator.setObjectName("Separator")
            self.rows.addWidget(separator)
        self.rows.addWidget(row)

    def clear(self) -> None:
        while self.rows.count():
            item = self.rows.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()

    def set_visible(self, visible: bool) -> None:
        self.setVisible(visible)


class ClickableLabel(QLabel):
    """A label that reports a left click, without looking like a button."""

    clicked = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802 - Qt API
        if event.button() == Qt.LeftButton:
            self.clicked.emit()
            event.accept()
            return
        super().mouseReleaseEvent(event)


class ClickableHeader(QWidget):
    """A quiet strip that toggles its section when it is clicked.

    The press, not the release, is what toggles: a double click is delivered
    as a second press event with a different type, so a quick double click
    opens and closes once instead of twice.
    """

    clicked = Signal()

    def mousePressEvent(self, event) -> None:  # noqa: N802 - Qt API
        if event.button() == Qt.LeftButton:
            self.clicked.emit()
            event.accept()
            return
        super().mousePressEvent(event)


class CollapsibleGroup(QWidget):
    """A section whose card is built the first time it is opened."""

    # Both directions run on the same 250 ms ease-out.
    DURATION_MS = 250
    EASING = QEasingCurve.Type.OutQuad

    def __init__(
        self,
        title: str,
        count: int,
        populate: Callable[[], list[QWidget]],
        *,
        expanded: bool = False,
    ) -> None:
        super().__init__()
        self._populate = populate
        self._populated = False
        self._expanded = expanded
        self._arrow_base = icons.icon("chevron_right", 16).pixmap(16, 16)
        self._arrow_angle = 90.0 if expanded else 0.0

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)

        header_widget = ClickableHeader()
        header = QHBoxLayout(header_widget)
        header.setContentsMargins(0, 0, 0, 0)
        header.setSpacing(6)
        self.arrow = QLabel()
        self.arrow.setFixedSize(18, 18)
        self.arrow.setAlignment(Qt.AlignCenter)
        self.arrow.setPixmap(self._rotated_arrow())
        self.arrow.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        header.addWidget(self.arrow, 0, Qt.AlignVCenter)

        label = QLabel(title)
        label.setObjectName("GroupTitle")
        label.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        header.addWidget(label, 0, Qt.AlignVCenter)
        count_label = QLabel(str(count))
        count_label.setObjectName("SectionCount")
        count_label.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        header.addWidget(count_label, 0, Qt.AlignVCenter)
        line = QFrame()
        line.setObjectName("HeaderSeparator")
        header.addWidget(line, 1, Qt.AlignVCenter)
        header_widget.clicked.connect(self._toggle)
        layout.addWidget(header_widget)

        self.card = QFrame()
        self.card.setObjectName("GroupCard")
        card_layout = QVBoxLayout(self.card)
        card_layout.setContentsMargins(0, 0, 0, 0)
        card_layout.setSpacing(0)
        # The body keeps its natural height while the card is clipped open or
        # shut; otherwise the rows are squeezed into the shrinking card.
        self.body = QWidget(self.card)
        self.rows = QVBoxLayout(self.body)
        self.rows.setContentsMargins(0, 0, 0, 0)
        self.rows.setSpacing(0)
        card_layout.addWidget(self.body)
        layout.addWidget(self.card)
        self.card.setVisible(expanded)
        if expanded:
            self._fill()

        self._height_animation = QVariantAnimation(self)
        self._height_animation.setDuration(self.DURATION_MS)
        self._height_animation.setEasingCurve(self.EASING)
        self._height_animation.valueChanged.connect(self._set_card_height)
        self._height_animation.finished.connect(self._height_finished)
        self._fade_animation: QPropertyAnimation | None = None
        self._card_effect: QGraphicsOpacityEffect | None = None
        self._fade_serial = 0
        self._arrow_animation: QVariantAnimation | None = None
        self._full_height = 0

    def _rotated_arrow(self) -> QPixmap:
        # Rotating the pixmap in place keeps the turn inside the header's 18
        # px box; QTransform's origin would swing it off-centre mid-turn.
        size = self._arrow_base.size()
        canvas = QPixmap(size)
        canvas.fill(Qt.transparent)
        painter = QPainter(canvas)
        painter.setRenderHint(QPainter.SmoothPixmapTransform)
        painter.translate(size.width() / 2, size.height() / 2)
        painter.rotate(self._arrow_angle)
        painter.translate(-size.width() / 2, -size.height() / 2)
        painter.drawPixmap(0, 0, self._arrow_base)
        painter.end()
        return canvas

    def _set_arrow_angle(self, value: float) -> None:
        self._arrow_angle = value
        self.arrow.setPixmap(self._rotated_arrow())

    def _animate_arrow(self, target: float) -> None:
        if self._arrow_animation is not None:
            self._arrow_animation.stop()
        animation = QVariantAnimation(self)
        animation.setDuration(self.DURATION_MS)
        animation.setEasingCurve(self.EASING)
        animation.setStartValue(self._arrow_angle)
        animation.setEndValue(target)
        animation.valueChanged.connect(self._set_arrow_angle)
        animation.start()
        self._arrow_animation = animation

    def _fill(self) -> None:
        if self._populated:
            return
        self._populated = True
        for widget in self._populate():
            self.add(widget)

    def _hold_body_open(self, height: int) -> None:
        """Lay the rows out at their full height while the card is clipped."""
        self.body.setFixedHeight(height)

    def _release_body(self) -> None:
        self.body.setMinimumHeight(0)
        self.body.setMaximumHeight(16777215)

    def _content_height(self) -> int:
        # Rows with wrapping subtitles answer differently at different widths,
        # so ask for the height at the width the card will actually have. A
        # hidden card has not been laid out yet and reports its default width.
        width = self.width() - 2 * self.card.frameWidth()
        if width <= 0:
            width = self.card.width()
        height = 0
        for index in range(self.rows.count()):
            row = self.rows.itemAt(index).widget()
            if row is None:
                continue
            hinted = row.heightForWidth(width) if row.hasHeightForWidth() else -1
            if hinted <= 0:
                hinted = row.sizeHint().height()
            height += max(hinted, row.minimumHeight())
        return height

    def _toggle(self) -> None:
        self._expanded = not self._expanded
        if self._expanded:
            self._fill()
        self._animate_arrow(90.0 if self._expanded else 0.0)

        card = self.card
        self._height_animation.stop()
        if self._fade_animation is not None:
            self._fade_animation.stop()
            self._fade_animation = None
        # Both the height and the fade use the same 250 ms ease-out: the
        # section drops open and folds back up on the same curve.
        self._height_animation.setEasingCurve(self.EASING)
        effect = self._card_effect
        if effect is None:
            effect = QGraphicsOpacityEffect(card)
            self._card_effect = effect
            card.setGraphicsEffect(effect)

        if self._expanded:
            content_height = self._content_height()
            end = content_height + 2 * card.frameWidth()
            self._full_height = end
            self._hold_body_open(content_height)
            if card.isVisible():
                # Reversing a close: carry on from where the card is now.
                start = card.height()
                fade_from = effect.opacity()
            else:
                start = 0
                fade_from = 0.0
                card.setMaximumHeight(start)
                card.setVisible(True)
                self.layout().activate()
            fade_to = 1.0
        else:
            if self.body.minimumHeight() == 0:
                self._hold_body_open(self._content_height())
            start = card.height()
            end = 0
            card.setMaximumHeight(start)
            fade_from = effect.opacity()
            fade_to = 0.0

        effect.setOpacity(fade_from)
        self.layout().activate()
        self._height_animation.setStartValue(start)
        self._height_animation.setEndValue(end)
        self._height_animation.start()

        self._fade_serial += 1
        serial = self._fade_serial
        fade = QPropertyAnimation(effect, b"opacity", self)
        fade.setDuration(self.DURATION_MS)
        fade.setStartValue(fade_from)
        fade.setEndValue(fade_to)
        fade.setEasingCurve(self.EASING)
        fade.finished.connect(lambda: self._fade_finished(serial))
        self._fade_animation = fade
        fade.start()

    def _fade_finished(self, serial: int) -> None:
        if serial != self._fade_serial:
            return
        self.card.setGraphicsEffect(None)
        self._card_effect = None
        self._fade_animation = None

    def _set_card_height(self, value) -> None:
        self.card.setMaximumHeight(int(value))

    def _height_finished(self) -> None:
        if self._expanded:
            self.card.setMaximumHeight(16777215)
        else:
            self.card.setVisible(False)
            self.card.setMaximumHeight(16777215)
        self._release_body()

    def add(self, widget: QWidget) -> None:
        if self.rows.count() > 0:
            separator = QFrame()
            separator.setObjectName("Separator")
            separator.setFixedHeight(1)
            self.rows.addWidget(separator)
        self.rows.addWidget(widget)

    def is_expanded(self) -> bool:
        return self._expanded


class ModalHost(QWidget):
    """A scrim over the settings window that centers one dialog.

    Dialogs are cards inside the settings window instead of separate
    top-level windows, so they cannot leave the window or show up as
    another window in the shell. The card and scrim fade in and out at a
    fixed size.
    """

    MARGIN = 28
    OPEN_DURATION = 150
    CLOSE_DURATION = 110

    def __init__(self, window: QWidget, dialog: Dialog) -> None:
        super().__init__(window)
        self.setObjectName("ModalScrim")
        self.setFocusPolicy(Qt.StrongFocus)
        self._dialog = dialog
        self._previous_focus = QApplication.focusWidget()
        self._central = getattr(window, "centralWidget", lambda: None)()
        self._central_enabled = (
            self._central.isEnabled() if self._central is not None else False
        )
        self._closing = False
        self._animation: QPropertyAnimation | None = None
        self._effect: QGraphicsOpacityEffect | None = None
        window.installEventFilter(self)

        dialog.setParent(self)
        self.setGeometry(window.rect())

    def eventFilter(self, obj: QObject, event: QEvent) -> bool:  # noqa: N802 - Qt API
        window = self.parentWidget()
        if obj is window and event.type() == QEvent.Type.Resize:
            self.setGeometry(window.rect())
            if not self._closing:
                self._stop_animation()
                self._detach_effect()
                self._dialog.setGeometry(self._target_rect())
        return False

    def paintEvent(self, event) -> None:  # noqa: N802 - Qt API
        # A stylesheet background is not included in the graphics effect's
        # source, so the scrim is painted by hand and fades with the card.
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(0, 0, 0, 140))
        painter.end()
        super().paintEvent(event)

    # ----------------------------------------------------------- placement

    def _fit(self) -> QSize:
        """Keep the card inside the window, scrolling its body if needed."""
        available = self.rect().adjusted(
            self.MARGIN, self.MARGIN, -self.MARGIN, -self.MARGIN
        )
        dialog = self._dialog
        dialog.setMaximumSize(available.size())
        if dialog.minimumWidth() > available.width():
            dialog.setMinimumWidth(available.width())
        if dialog.minimumHeight() > available.height():
            dialog.setMinimumHeight(available.height())
        return available.size()

    def _target_rect(self) -> QRect:
        available_size = self._fit()
        dialog = self._dialog
        size = dialog.sizeHint().expandedTo(dialog.minimumSize())
        size = size.boundedTo(available_size)
        area = self.rect().adjusted(
            self.MARGIN, self.MARGIN, -self.MARGIN, -self.MARGIN
        )
        x = area.x() + (area.width() - size.width()) // 2
        y = area.y() + (area.height() - size.height()) // 2
        return QRect(QPoint(x, y), size)

    # ----------------------------------------------------------- animation

    def _stop_animation(self) -> None:
        if self._animation is not None:
            self._animation.stop()
            self._animation.deleteLater()
            self._animation = None

    def _attach_effect(self, opacity: float) -> QGraphicsOpacityEffect:
        self._detach_effect()
        effect = QGraphicsOpacityEffect(self)
        effect.setOpacity(opacity)
        self.setGraphicsEffect(effect)
        self._effect = effect
        return effect

    def _detach_effect(self) -> None:
        if self._effect is not None:
            self.setGraphicsEffect(None)
            self._effect = None

    def open(self) -> None:
        # Disabling the window contents keeps focus, Tab, and stray keys
        # away from the page while the card is up. The scrim already covers
        # the mouse; this covers the keyboard too, even when the card
        # disables itself during a long operation.
        if self._central is not None and self._central_enabled:
            self._central.setEnabled(False)
        self.setGeometry(self.parentWidget().rect())
        self._dialog.setGeometry(self._target_rect())
        self.show()
        self.raise_()
        self._dialog.show()
        self._dialog.focus_first()

        effect = self._attach_effect(0.0)
        fade = QPropertyAnimation(effect, b"opacity", self)
        fade.setDuration(self.OPEN_DURATION)
        fade.setStartValue(0.0)
        fade.setEndValue(1.0)
        fade.setEasingCurve(QEasingCurve.Type.OutCubic)
        fade.finished.connect(self._settle)
        self._animation = fade
        fade.start()

    def dismiss(self) -> None:
        if self._closing:
            return
        self._closing = True
        self._stop_animation()
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        effect = self._attach_effect(1.0)
        fade = QPropertyAnimation(effect, b"opacity", self)
        fade.setDuration(self.CLOSE_DURATION)
        fade.setStartValue(1.0)
        fade.setEndValue(0.0)
        fade.setEasingCurve(QEasingCurve.Type.InCubic)
        fade.finished.connect(self._finish_dismiss)
        self._animation = fade
        fade.start()

    def _settle(self) -> None:
        self._stop_animation()
        self._detach_effect()

    def _finish_dismiss(self) -> None:
        self._stop_animation()
        self._detach_effect()
        self._dialog.hide()
        self.hide()
        self.setAttribute(Qt.WA_TransparentForMouseEvents, False)
        if self._central is not None and self._central_enabled:
            self._central.setEnabled(True)
        previous = self._previous_focus
        if previous is not None and previous.isVisible():
            previous.setFocus()


class Dialog(QFrame):
    """A modal card with named responses and an optional body."""

    response = Signal(str)

    def __init__(
        self,
        title: str,
        description: str = "",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__()
        self.setObjectName("DialogPlate")
        self.setFocusPolicy(Qt.StrongFocus)
        self.setMinimumWidth(460)
        self.close_on_response = True
        self._responses: dict[str, QPushButton] = {}
        self._default_response = ""
        self._window = parent.window() if parent is not None else None
        self._host: ModalHost | None = None

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        # As in the GTK app, the body scrolls when a dialog (the account
        # editor, most of all) is taller than the window. Without this the
        # layout squeezed entries down to a few pixels.
        self.scroll = QScrollArea()
        self.scroll.setObjectName("DialogScroll")
        self.scroll.setWidgetResizable(True)
        self.scroll.setFocusPolicy(Qt.NoFocus)
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        outer.addWidget(self.scroll, 1)

        body = QWidget()
        body.setObjectName("DialogContent")
        content = QVBoxLayout(body)
        content.setContentsMargins(24, 20, 24, 18)
        content.setSpacing(10)

        # A top-level dialog carried its title in the window decoration.
        # The card has to show it itself now.
        heading = QLabel(title)
        heading.setObjectName("DialogTitle")
        heading.setWordWrap(True)
        content.addWidget(heading)

        if description:
            label = QLabel(description)
            label.setObjectName("DialogBody")
            label.setWordWrap(True)
            content.addWidget(label)

        self.content = QVBoxLayout()
        self.content.setSpacing(18)
        content.addSpacing(4)
        content.addLayout(self.content)
        self._content_index = content.count() - 1
        content.addStretch(1)
        self._tail_index = content.count() - 1
        self._body_layout = content
        self.scroll.setWidget(body)

        self.footer = QHBoxLayout()
        self.footer.setContentsMargins(24, 10, 24, 18)
        self.footer.setSpacing(8)
        self.footer.addStretch(1)
        outer.addLayout(self.footer)

    def add(self, widget: QWidget) -> None:
        self.content.addWidget(widget)

    def add_expanding(self, widget: QWidget) -> None:
        """Add content that should fill the card instead of the empty tail."""
        self.content.addWidget(widget, 1)
        self._body_layout.setStretch(self._content_index, 1)
        self._body_layout.setStretch(self._tail_index, 0)

    def add_response(
        self,
        response_id: str,
        label: str,
        appearance: str | None = None,
    ) -> QPushButton:
        button = QPushButton(label)
        if appearance == "suggested":
            button.setProperty("kind", "suggested")
        elif appearance == "destructive":
            button.setProperty("kind", "destructive")
        button.clicked.connect(lambda: self._respond(response_id))
        self.footer.addWidget(button)
        self._responses[response_id] = button
        return button

    def set_default_response(self, response_id: str) -> None:
        self._default_response = response_id
        button = self._responses.get(response_id)
        if button is not None:
            button.setDefault(True)

    def _respond(self, response_id: str) -> None:
        self.response.emit(response_id)
        if self.close_on_response:
            self.accept()

    def accept(self) -> None:
        self._dismiss()

    def reject(self) -> None:
        self._dismiss()

    def _dismiss(self) -> None:
        if self._host is not None and self._host.isVisible():
            self._host.dismiss()

    def present(self) -> None:
        window = self._window
        if window is None:
            window = QApplication.activeWindow()
        if window is None:
            window = self
        self._window = window
        if self._host is not None and self._host.isVisible():
            return
        self.adjustSize()
        self._host = ModalHost(window, self)
        self._host.open()

    def focus_first(self) -> None:
        widget = self.nextInFocusChain()
        for _ in range(256):
            if widget is self:
                break
            if (
                self.isAncestorOf(widget)
                and widget.isVisibleTo(self)
                and widget.isEnabled()
                and widget.focusPolicy() != Qt.NoFocus
            ):
                widget.setFocus(Qt.OtherFocusReason)
                return
            widget = widget.nextInFocusChain()
        self.setFocus(Qt.OtherFocusReason)

    def focusNextPrevChild(self, next: bool) -> bool:  # noqa: N802 - Qt API
        """Keep Tab and Backtab inside the card.

        The focus chain still contains the window underneath; walking it
        and skipping everything outside the dialog keeps focus here.
        """
        start = QApplication.focusWidget()
        if start is None or not self.isAncestorOf(start):
            start = self
        widget = start
        for _ in range(256):
            widget = (
                widget.nextInFocusChain()
                if next
                else widget.previousInFocusChain()
            )
            if widget is self or not self.isAncestorOf(widget):
                continue
            if (
                widget.isVisibleTo(self)
                and widget.isEnabled()
                and widget.focusPolicy() != Qt.NoFocus
            ):
                widget.setFocus(
                    Qt.TabFocusReason if next else Qt.BacktabFocusReason
                )
                return True
        return False

    def keyPressEvent(self, event) -> None:  # noqa: N802 - Qt API
        if event.key() == Qt.Key_Escape:
            self.reject()
            event.accept()
            return
        if event.key() in (Qt.Key_Return, Qt.Key_Enter):
            button = self._responses.get(self._default_response)
            if button is not None and button.isVisible() and button.isEnabled():
                button.click()
                event.accept()
                return
        super().keyPressEvent(event)


class FileDialog(Dialog):
    """Choose an existing file inside the settings window."""

    PLACES = (
        ("Home", "user-home", lambda: Path.home()),
        ("Pictures", "folder-pictures", lambda: Path.home() / "Pictures"),
        ("Documents", "folder-documents", lambda: Path.home() / "Documents"),
        ("Downloads", "folder-download", lambda: Path.home() / "Downloads"),
        ("Desktop", "user-desktop", lambda: Path.home() / "Desktop"),
    )

    def __init__(
        self,
        title: str,
        directory: str,
        patterns: list[str],
        parent: QWidget | None = None,
        *,
        preview: bool = False,
    ) -> None:
        super().__init__(title, "", parent)
        self.close_on_response = False
        self._preview_enabled = preview
        self._preview_path: Path | None = None
        self._selected = ""
        start = Path(directory).expanduser()
        self._directory = start if start.is_dir() else Path.home()
        self.setMinimumSize(820 if preview else 720, 520)

        body = QWidget()
        layout = QHBoxLayout(body)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(14)

        self.places = QListWidget()
        self.places.setObjectName("FilePlaces")
        self.places.setFixedWidth(154)
        self.places.setFocusPolicy(Qt.NoFocus)
        self.places.itemClicked.connect(self._place_clicked)
        layout.addWidget(self.places)

        center = QVBoxLayout()
        center.setSpacing(10)
        layout.addLayout(center, 1)

        navigation = QHBoxLayout()
        navigation.setSpacing(6)
        back = QPushButton()
        back.setIcon(icons.icon("chevron_left", 16))
        back.setProperty("flat", True)
        back.setFixedSize(28, 28)
        back.setToolTip("Back to the parent folder")
        back.clicked.connect(self._go_back)
        navigation.addWidget(back)

        crumbs = QScrollArea()
        crumbs.setObjectName("CrumbScroll")
        crumbs.setWidgetResizable(True)
        crumbs.setFixedHeight(30)
        crumbs.setFocusPolicy(Qt.NoFocus)
        crumbs.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        crumbs.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        holder = QWidget()
        holder.setObjectName("CrumbBar")
        self._crumbs = QHBoxLayout(holder)
        self._crumbs.setContentsMargins(0, 0, 0, 0)
        self._crumbs.setSpacing(1)
        crumbs.setWidget(holder)
        navigation.addWidget(crumbs, 1)
        center.addLayout(navigation)

        self.model = QFileSystemModel(self)
        self.model.setFilter(
            QDir.Filter.AllDirs | QDir.Filter.Files | QDir.Filter.NoDotAndDotDot
        )
        self.model.setNameFilters(patterns)
        self.model.setNameFilterDisables(False)

        self.view = QTreeView()
        self.view.setObjectName("FileView")
        self.view.setModel(self.model)
        self.view.setRootIsDecorated(False)
        self.view.setItemsExpandable(False)
        self.view.setUniformRowHeights(True)
        self.view.setAlternatingRowColors(True)
        self.view.setIconSize(QSize(18, 18))
        self.view.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.view.setSelectionMode(QAbstractItemView.SingleSelection)
        self.view.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.view.setSortingEnabled(True)
        self.view.sortByColumn(0, Qt.AscendingOrder)
        header = self.view.header()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(0, QHeaderView.Stretch)
        for column in (1, 2, 3):
            header.setSectionResizeMode(column, QHeaderView.Fixed)
        self.view.setColumnWidth(1, 84)
        self.view.setColumnWidth(3, 128)
        # The type only ever repeats the extension the picker already filters.
        self.view.setColumnHidden(2, True)
        center.addWidget(self.view, 1)

        name_box = QVBoxLayout()
        name_box.setSpacing(6)
        row = QHBoxLayout()
        row.setSpacing(8)
        row.addWidget(QLabel("File name:"))
        self.name = QLineEdit()
        self.name.setPlaceholderText("Choose a file")
        self.name.setClearButtonEnabled(True)
        row.addWidget(self.name, 1)
        name_box.addLayout(row)
        self.hint = QLabel("")
        self.hint.setObjectName("FieldHint")
        self.hint.setWordWrap(True)
        self.hint.setVisible(False)
        name_box.addWidget(self.hint)
        center.addLayout(name_box)

        self.preview: QLabel | None = None
        self.preview_info: QLabel | None = None
        if preview:
            panel = QVBoxLayout()
            panel.setSpacing(8)
            # Line the preview up with the file list, below the breadcrumbs.
            panel.addSpacing(40)
            self.preview = QLabel("No image selected")
            self.preview.setObjectName("FilePreview")
            self.preview.setFixedWidth(180)
            self.preview.setMinimumHeight(150)
            self.preview.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Expanding)
            self.preview.setAlignment(Qt.AlignCenter)
            panel.addWidget(self.preview, 1)
            self.preview_info = QLabel("")
            self.preview_info.setObjectName("FieldHint")
            self.preview_info.setWordWrap(True)
            self.preview_info.setFixedWidth(180)
            panel.addWidget(self.preview_info)
            layout.addLayout(panel)

        self.add_expanding(body)

        self.add_response("cancel", "Cancel")
        self.open_button = self.add_response("open", "Open", "suggested")
        self.set_default_response("open")

        self.view.activated.connect(self._activate)
        self.view.selectionModel().currentChanged.connect(self._current_changed)
        self.name.returnPressed.connect(self._open_selected)
        self.name.textChanged.connect(self._name_changed)
        self.response.connect(self._answered)
        self._fill_places()
        self._set_root(self._directory)

    # --------------------------------------------------------------- places

    def _fill_places(self) -> None:
        folder = QFileIconProvider().icon(QFileIconProvider.IconType.Folder)
        for label, theme_name, resolve in self.PLACES:
            path = resolve()
            if not path.is_dir():
                continue
            icon = QIcon.fromTheme(theme_name)
            if icon.isNull():
                icon = folder
            item = QListWidgetItem(icon, label)
            item.setData(Qt.UserRole, str(path))
            self.places.addItem(item)

    def _place_clicked(self, item: QListWidgetItem) -> None:
        self._set_root(Path(item.data(Qt.UserRole)))

    # ----------------------------------------------------------- breadcrumbs

    def _rebuild_crumbs(self) -> None:
        while self._crumbs.count():
            item = self._crumbs.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()

        current = Path(self._directory.anchor or "/")
        segments = [(current, "/" if str(current) == "/" else current.name)]
        for part in self._directory.parts[1:]:
            current = current / part
            segments.append((current, part))

        if len(segments) > 5:
            hidden = segments[:-4]
            overflow = QPushButton("…")
            overflow.setObjectName("Crumb")
            overflow.setProperty("flat", True)
            overflow.setToolTip("Show parent folders")
            overflow.setMenu(self._crumb_menu(hidden, overflow))
            self._crumbs.addWidget(overflow)
            segments = segments[-4:]

        for path, name in segments:
            if self._crumbs.count() > 0:
                separator = QLabel("›")
                separator.setObjectName("CrumbSeparator")
                self._crumbs.addWidget(separator)
            if path == self._directory:
                crumb = QLabel(name)
                crumb.setObjectName("CrumbCurrent")
            else:
                crumb = QPushButton(name)
                crumb.setObjectName("Crumb")
                crumb.setProperty("flat", True)
                crumb.clicked.connect(
                    lambda _checked=False, target=path: self._set_root(target)
                )
            self._crumbs.addWidget(crumb)
        self._crumbs.addStretch(1)

    def _crumb_menu(
        self, segments: list[tuple[Path, str]], parent: QWidget
    ) -> QMenu:
        menu = QMenu(parent)
        for path, name in segments:
            action = menu.addAction(name if name != "/" else "/")
            action.triggered.connect(
                lambda _checked=False, target=path: self._set_root(target)
            )
        return menu

    # ---------------------------------------------------------------- files

    def _set_root(self, path: Path) -> None:
        self._directory = Path(path)
        self.model.setRootPath(str(self._directory))
        self.view.setRootIndex(self.model.index(str(self._directory)))
        self.view.clearSelection()
        self.view.setCurrentIndex(QModelIndex())
        self.name.clear()
        self._hide_hint()
        self._rebuild_crumbs()
        self._sync_places()
        self._clear_preview()
        self._update_open_state()

    def _sync_places(self) -> None:
        self.places.clearSelection()
        for row in range(self.places.count()):
            item = self.places.item(row)
            if Path(item.data(Qt.UserRole)) == self._directory:
                self.places.setCurrentItem(item)
                return

    def _go_back(self) -> None:
        parent = self._directory.parent
        if parent != self._directory:
            self._set_root(parent)

    def _activate(self, index) -> None:  # noqa: N802 - Qt API
        if not index.isValid():
            return
        path = Path(self.model.filePath(index))
        if self.model.isDir(index):
            self._set_root(path)
            return
        self._selected = str(path)
        self.accept()

    def _current_changed(self, current, _previous) -> None:
        if not current.isValid():
            self._clear_preview()
            return
        if self.model.isDir(current):
            self._clear_preview()
            self._hide_hint()
            self._update_open_state()
            return
        self.name.setText(self.model.fileName(current))
        self._show_preview(Path(self.model.filePath(current)))
        self._hide_hint()
        self._update_open_state()

    def _name_changed(self, _text: str) -> None:
        self._hide_hint()
        self._update_open_state()

    def _update_open_state(self) -> None:
        selected = self.view.selectionModel().selectedRows()
        has_file = any(not self.model.isDir(index) for index in selected)
        self.open_button.setEnabled(bool(has_file or self.name.text().strip()))

    def _open_selected(self) -> None:
        text = self.name.text().strip()
        if not text:
            return
        candidate = Path(text).expanduser()
        if not candidate.is_absolute():
            candidate = self._directory / candidate
        if candidate.is_dir():
            self._set_root(candidate)
            return
        if candidate.is_file():
            self._selected = str(candidate)
            self.accept()
            return
        self._show_hint("There is no file with that name in this folder.", True)

    # -------------------------------------------------------------- preview

    def _show_preview(self, path: Path) -> None:
        if not self._preview_enabled or self.preview is None:
            return
        self._preview_path = Path(path)
        self._render_preview(fade=True)

    def _render_preview(self, fade: bool = False) -> None:
        if self.preview is None or self._preview_path is None:
            return
        path = self._preview_path
        reader = QImageReader(str(path))
        reader.setAutoTransform(True)
        size = reader.size()
        if not size.isValid():
            self._clear_preview()
            return
        available = self.preview.size() - QSize(12, 12)
        reader.setScaledSize(size.scaled(available, Qt.KeepAspectRatio))
        image = reader.read()
        if image.isNull():
            self._clear_preview()
            return
        self.preview.setText("")
        self.preview.setPixmap(QPixmap.fromImage(image))
        if fade:
            fade_in(self.preview, 150)
        if self.preview_info is not None:
            try:
                size_text = _file_size(path.stat().st_size)
            except OSError:
                size_text = ""
            dimensions = f"{size.width()} × {size.height()}"
            details = " · ".join(part for part in (dimensions, size_text) if part)
            name = self.preview_info.fontMetrics().elidedText(
                path.name, Qt.ElideMiddle, self.preview.width() - 4
            )
            self.preview_info.setToolTip(path.name)
            self.preview_info.setText(f"{name}\n{details}")

    def _clear_preview(self) -> None:
        self._preview_path = None
        if self.preview is not None:
            self.preview.setPixmap(QPixmap())
            self.preview.setText("No image selected")
        if self.preview_info is not None:
            self.preview_info.setText("")

    # --------------------------------------------------------------- hints

    def _show_hint(self, text: str, error: bool = False) -> None:
        self.hint.setText(text)
        self.hint.setProperty("error", error)
        self.hint.style().unpolish(self.hint)
        self.hint.style().polish(self.hint)
        self.hint.setVisible(True)

    def _hide_hint(self) -> None:
        self.hint.setVisible(False)

    def _answered(self, response: str) -> None:
        if response == "cancel":
            self.reject()
        else:
            self._open_selected()

    def focus_first(self) -> None:
        self.view.setFocus(Qt.OtherFocusReason)

    def resizeEvent(self, event) -> None:  # noqa: N802 - Qt API
        super().resizeEvent(event)
        if self.preview is None:
            return
        roomy = self.width() >= 760
        self.preview.setVisible(roomy)
        if self.preview_info is not None:
            self.preview_info.setVisible(roomy)
        if roomy and self._preview_path is not None:
            self._render_preview()

    def selected_file(self) -> str:
        return self._selected


def _file_size(size: int) -> str:
    units = ("B", "KB", "MB", "GB", "TB")
    value = float(size)
    for unit in units:
        if value < 1024 or unit == units[-1]:
            if unit == "B":
                return f"{int(value)} B"
            return f"{value:.1f} {unit}"
        value /= 1024
    return f"{size} B"


class FormSection(QWidget):
    """A card of fields inside a dialog.

    The optional title sits above the card, matching the page group cards,
    rather than inside it. Callers that already label every field pass no
    title so the card is not introduced by a redundant heading.
    """

    def __init__(self, title: str = "") -> None:
        super().__init__()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        if title:
            label = QLabel(title)
            label.setObjectName("GroupTitle")
            layout.addWidget(label)
        card = QFrame()
        card.setObjectName("FormCard")
        layout.addWidget(card)
        self.body = QVBoxLayout(card)
        self.body.setContentsMargins(14, 14, 14, 14)
        self.body.setSpacing(14)

    def add(self, widget: QWidget) -> None:
        self.body.addWidget(widget)


class Field(QWidget):
    def __init__(
        self,
        label: str,
        widget: QWidget,
        hint: str = "",
    ) -> None:
        super().__init__()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        caption = QLabel(label)
        caption.setObjectName("FieldLabel")
        layout.addWidget(caption)
        self.entry = widget
        layout.addWidget(widget)
        if hint:
            hint_label = QLabel(hint)
            hint_label.setObjectName("FieldHint")
            hint_label.setWordWrap(True)
            layout.addWidget(hint_label)
