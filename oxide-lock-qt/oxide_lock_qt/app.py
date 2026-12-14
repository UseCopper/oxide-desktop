"""The lock screen.

A Qt window over the desktop, like the panel: the date and the time on the
left, the account and its password on the right, with a hairline between them.
It stays until the system says the password is right.

The black it arrives out of is the compositor's, not the window's: one solid
quad per output that fades to black over 500 ms and covers the panel strip too,
which no window can be relied on to do. The window draws the desktop's own
wallpaper (fitted per output exactly as the compositor fits it) and the plate,
both fading in as that black arrives.
"""

from __future__ import annotations

import os
import signal
import sys
import threading
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import (
    QEasingCurve,
    QEvent,
    QObject,
    QPointF,
    QRect,
    QRectF,
    QSize,
    Qt,
    QTimer,
    QVariantAnimation,
    Signal,
)
from PySide6.QtGui import (
    QColor,
    QFont,
    QImageReader,
    QPainter,
    QPalette,
    QPen,
    QPixmap,
)
from PySide6.QtWidgets import (
    QApplication,
    QBoxLayout,
    QFrame,
    QGraphicsOpacityEffect,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from .pam import Authenticator, user_name

# Fade to black over the desktop, then bring the plate out of the black. The
# black is the compositor's; these are the plate's own clocks, and the unlock
# uses the same times so leaving feels like arriving.
FADE_TO_BLACK_MS = 500
FADE_IN_MS = 500
FADE_OUT_MS = 500

AVATAR_SIZE = 84
FIELD_WIDTH = 300
FIELD_HEIGHT = 36
# How dark the wallpaper sits under the plate, so the text reads.
BACKDROP_DIM = 0.35
# Below this the two halves stack instead of sitting side by side.
SPLIT_MIN_WIDTH = 880

TEXT = "#e8e8e8"
MUTED = "rgba(232, 232, 232, 0.55)"
DANGER = "#ff8a80"

# The field's tokens, read off the panel's own theme (oxide-panel-qt/theme.py)
# so the lock's controls are the same material as the desktop's:
# CELL_FILL_ALPHA 0.05, CELL_EDGE_ALPHA 0.12, CELL_EDGE_HOVER_ALPHA 0.38,
# TASK_HOVER_ALPHA 0.10. Focus and error edges follow the style's input rule.
CELL_FILL = QColor(255, 255, 255, 13)
CELL_EDGE = QColor(255, 255, 255, 31)
CELL_EDGE_HOVER = QColor(255, 255, 255, 97)
HOVER_FILL = QColor(255, 255, 255, 26)
FOCUS_EDGE = QColor(232, 232, 232)
ERROR_EDGE = QColor(255, 138, 128)
MUTED_TEXT = QColor(232, 232, 232, 140)


def clock_text(now: datetime) -> str:
    """The time in the format the rest of the desktop uses."""
    use_24h, seconds = False, False
    try:
        from oxide_settings import oxide

        use_24h, seconds = oxide.clock_format()
    except Exception:  # noqa: BLE001 - the lock must work without the settings package
        pass
    if use_24h:
        return now.strftime("%H:%M:%S" if seconds else "%H:%M")
    value = now.strftime("%I:%M:%S" if seconds else "%I:%M")
    if value.startswith("0"):
        value = value[1:]
    return f"{value} {now.strftime('%p')}"


def date_text(now: datetime) -> str:
    """The date the way the lock shows it."""
    return f"{now.strftime('%A, %B')} {now.day}"


# --------------------------------------------------------------- wallpaper


def _env_dir(name: str, fallback: Path) -> Path:
    """An XDG directory: the variable when it names one, the fallback else."""
    value = os.environ.get(name, "")
    return Path(value) if value else fallback


def _config_dir() -> Path:
    return _env_dir("XDG_CONFIG_HOME", Path.home() / ".config") / "oxide-desktop"


def _settings_values() -> dict[str, str]:
    """`settings.conf`, read the way the compositor reads it."""
    try:
        text = (_config_dir() / "settings.conf").read_text(
            encoding="utf-8", errors="replace"
        )
    except OSError:
        return {}
    values: dict[str, str] = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key.strip()] = value.strip()
    return values


def wallpaper_mode(values: dict[str, str] | None = None) -> str:
    """The configured fit, spelled the way the compositor spells it."""
    values = _settings_values() if values is None else values
    raw = values.get("wallpaper-mode", "").strip().lower()
    if raw in ("fit", "contain", "scaled"):
        return "fit"
    if raw in ("stretch", "stretched"):
        return "stretch"
    if raw in ("center", "centre", "centered", "centred"):
        return "center"
    return "fill"


def wallpaper_settings() -> tuple[str, str] | None:
    """The wallpaper and its mode, decided exactly as `src/settings.rs` does."""
    values = _settings_values()
    configured = values.get("wallpaper", "").strip()
    if configured and Path(configured).is_file():
        return configured, wallpaper_mode(values)
    # The legacy locations, then the environment override, in the compositor's
    # order: its `legacy_wallpaper` is what a machine with no configured path
    # falls back to.
    explicit = os.environ.get("OXIDE_WALLPAPER")
    if explicit and Path(explicit).is_file():
        return explicit, wallpaper_mode(values)
    home = Path.home()
    roots = [
        _env_dir("XDG_CONFIG_HOME", home / ".config"),
        _env_dir("XDG_DATA_HOME", home / ".local" / "share"),
    ]
    for root in roots:
        for name in ("wallpaper", "background"):
            for extension in ("png", "jpg", "jpeg", "webp"):
                candidate = root / "oxide" / f"{name}.{extension}"
                if candidate.is_file():
                    return str(candidate), wallpaper_mode(values)
    return None


def wallpaper_path() -> str | None:
    """The desktop's wallpaper, resolved the compositor's way."""
    settings = wallpaper_settings()
    return settings[0] if settings else None


def wallpaper_placement(
    image: tuple[int, int], output: tuple[int, int], mode: str
) -> tuple[QRectF, tuple[int, int]]:
    """The source rectangle and drawn size for a fit, exactly as background.rs.

    Fill crops, Fit letterboxes, Stretch distorts, and Center keeps the picture
    at its own size and crops what does not fit.
    """
    iw, ih = image
    ow, oh = output
    whole = QRectF(0.0, 0.0, float(iw), float(ih))
    if iw <= 0 or ih <= 0 or ow <= 0 or oh <= 0:
        return whole, (ow, oh)
    if mode == "fill":
        scale = max(ow / iw, oh / ih)
        crop_w = min(ow / scale, float(iw))
        crop_h = min(oh / scale, float(ih))
        source = QRectF(
            (iw - crop_w) / 2.0, (ih - crop_h) / 2.0, crop_w, crop_h
        )
        return source, (ow, oh)
    if mode == "stretch":
        return whole, (ow, oh)
    if mode == "fit":
        fit = min(ow / iw, oh / ih)
        return whole, (round(iw * fit), round(ih * fit))
    width = min(iw, ow)
    height = min(ih, oh)
    source = QRectF(
        (iw - width) / 2.0, (ih - height) / 2.0, float(width), float(height)
    )
    return source, (width, height)


def _soften(pixmap: QPixmap, radius: float) -> QPixmap:
    """A real blur, cheap because it only runs on the already-shrunk copy."""
    from PySide6.QtWidgets import (
        QGraphicsBlurEffect,
        QGraphicsPixmapItem,
        QGraphicsScene,
    )

    scene = QGraphicsScene()
    item = QGraphicsPixmapItem(pixmap)
    effect = QGraphicsBlurEffect()
    effect.setBlurRadius(radius)
    effect.setBlurHints(QGraphicsBlurEffect.BlurHint.QualityHint)
    item.setGraphicsEffect(effect)
    scene.addItem(item)
    result = QPixmap(pixmap.size())
    result.fill(Qt.GlobalColor.transparent)
    painter = QPainter(result)
    scene.render(painter)
    painter.end()
    return result


def _decoded_wallpaper(path: str, cap_width: int, cap_height: int) -> QPixmap | None:
    """The picture brought down to the desktop's size, as the compositor does.

    A wallpaper is usually much larger than the screen, and decoding it whole
    only to crop most of it away costs time the lock does not have. The
    compositor caps the decode too, so this is also the same picture.
    """
    reader = QImageReader(path)
    reader.setAutoTransform(False)
    size = reader.size()
    if size.isValid() and size.width() > 0 and size.height() > 0:
        if size.width() > cap_width or size.height() > cap_height:
            factor = min(cap_width / size.width(), cap_height / size.height())
            scaled = QSize(
                max(1, round(size.width() * factor)),
                max(1, round(size.height() * factor)),
            )
            if scaled != size:
                reader.setScaledSize(scaled)
        image = reader.read()
        if not image.isNull():
            return QPixmap.fromImage(image)
    pixmap = QPixmap(path)
    return None if pixmap.isNull() else pixmap


def blurred_wallpaper(path: str, rects: list[QRect], mode: str) -> QPixmap | None:
    """Each output's fit of the wallpaper, blurred, on one canvas.

    The picture is placed per output exactly as the desktop places it — the
    same crop, the same letterbox, the same size — so the lock shows the
    wallpaper that is on the desktop, not a differently fitted copy of it.
    """
    if not rects:
        return None
    union = QRect(rects[0])
    for rect in rects[1:]:
        union = union.united(rect)
    if union.width() <= 0 or union.height() <= 0:
        return None
    source = _decoded_wallpaper(path, union.width(), union.height())
    if source is None:
        return None
    canvas = QPixmap(union.width(), union.height())
    # The desktop's clear colour, which is what a letterboxed fit shows.
    canvas.fill(Qt.GlobalColor.black)
    painter = QPainter(canvas)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
    for rect in rects:
        source_rect, drawn = wallpaper_placement(
            (source.width(), source.height()), (rect.width(), rect.height()), mode
        )
        dest = QRectF(
            rect.x() - union.x() + (rect.width() - drawn[0]) / 2.0,
            rect.y() - union.y() + (rect.height() - drawn[1]) / 2.0,
            float(drawn[0]),
            float(drawn[1]),
        )
        painter.drawPixmap(dest, source, source_rect)
    painter.end()

    # Shrink, blur there, grow back: the same softness at a fraction of the
    # cost of blurring the full canvas.
    small_w = max(1, canvas.width() // 16)
    small_h = max(1, canvas.height() // 16)
    small = canvas.scaled(
        small_w,
        small_h,
        Qt.AspectRatioMode.IgnoreAspectRatio,
        Qt.TransformationMode.SmoothTransformation,
    )
    small = _soften(small, 6.0)
    result = small.scaled(
        union.width(),
        union.height(),
        Qt.AspectRatioMode.IgnoreAspectRatio,
        Qt.TransformationMode.SmoothTransformation,
    )
    painter = QPainter(result)
    painter.fillRect(result.rect(), QColor(0, 0, 0, round(255 * BACKDROP_DIM)))
    painter.end()
    return result


# ------------------------------------------------------------------ account


def avatar_path(user: str) -> str | None:
    """Where the account's picture is, if it has one."""
    for candidate in (
        Path("/var/lib/AccountsService/icons") / user,
        Path.home() / ".face",
        Path.home() / ".face.icon",
    ):
        if candidate.is_file():
            return str(candidate)
    return None


def avatar_pixmap(user: str, size: int) -> QPixmap:
    """The account's picture, or its initial on the plate's own fill."""
    source_path = avatar_path(user)
    if source_path is not None:
        source = QPixmap(source_path)
        if not source.isNull():
            filled = source.scaled(
                size,
                size,
                Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                Qt.TransformationMode.SmoothTransformation,
            )
            return filled.copy(
                max(0, (filled.width() - size) // 2),
                max(0, (filled.height() - size) // 2),
                size,
                size,
            )
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    font = QFont()
    font.setPointSize(max(10, size // 3))
    font.setWeight(QFont.Weight.DemiBold)
    painter.setFont(font)
    painter.setPen(QColor(TEXT))
    painter.drawText(pixmap.rect(), Qt.AlignmentFlag.AlignCenter, user[:1].upper())
    painter.end()
    return pixmap


class _Plate(QFrame):
    """The password field's plate, painted by hand.

    A stylesheet background on a QFrame is not applied when Qt draws the
    window through its backing store (the white palette filled the field
    instead), so the plate paints its own fill and hairline and cannot fall
    back to anything. One border does all of it: resting hairline, brighter on
    hover, `--text` while focused, danger on a refused password, half-opacity
    while the answer is being checked.
    """

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.focused = False
        self.error = False
        self.disabled = False

    def set_focused(self, on: bool) -> None:
        if self.focused != on:
            self.focused = on
            self.update()

    def set_error(self, on: bool) -> None:
        if self.error != on:
            self.error = on
            self.update()

    def set_disabled(self, on: bool) -> None:
        if self.disabled != on:
            self.disabled = on
            self.update()

    def enterEvent(self, event) -> None:  # noqa: N802 - Qt API
        super().enterEvent(event)
        self.update()

    def leaveEvent(self, event) -> None:  # noqa: N802 - Qt API
        super().leaveEvent(event)
        self.update()

    def paintEvent(self, _event) -> None:  # noqa: N802 - Qt API
        painter = QPainter(self)
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        dim = 0.5 if self.disabled else 1.0
        fill = QColor(CELL_FILL)
        fill.setAlphaF(fill.alphaF() * dim)
        painter.fillRect(rect, fill)
        if self.disabled:
            edge = QColor(CELL_EDGE)
        elif self.error:
            edge = QColor(ERROR_EDGE)
        elif self.focused:
            edge = QColor(FOCUS_EDGE)
        elif self.underMouse():
            edge = QColor(CELL_EDGE_HOVER)
        else:
            edge = QColor(CELL_EDGE)
        edge.setAlphaF(edge.alphaF() * dim)
        painter.setPen(edge)
        painter.drawRect(rect)
        painter.end()


class _Arrow(QPushButton):
    """The unlock arrow: a square ghost button on the field's right edge.

    Borderless, so it fills with `--surface-2` on hover rather than gaining a
    border; it shifts down 2px while pressed; disabled it is half opacity and
    answers nothing.
    """

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setFixedSize(FIELD_HEIGHT - 2, FIELD_HEIGHT - 2)

    def enterEvent(self, event) -> None:  # noqa: N802 - Qt API
        super().enterEvent(event)
        self.update()

    def leaveEvent(self, event) -> None:  # noqa: N802 - Qt API
        super().leaveEvent(event)
        self.update()

    def paintEvent(self, _event) -> None:  # noqa: N802 - Qt API
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        enabled = self.isEnabled()
        if enabled and self.underMouse():
            painter.fillRect(self.rect(), HOVER_FILL)
        if not enabled:
            painter.setOpacity(0.5)
        dy = 2.0 if (enabled and self.isDown()) else 0.0
        cx = self.width() / 2.0
        cy = self.height() / 2.0 + dy
        pen = QPen(QColor(TEXT), 1.6)
        pen.setCapStyle(Qt.PenCapStyle.SquareCap)
        pen.setJoinStyle(Qt.PenJoinStyle.MiterJoin)
        painter.setPen(pen)
        painter.drawLine(QPointF(cx - 6.0, cy), QPointF(cx + 6.0, cy))
        painter.drawLine(QPointF(cx + 1.5, cy - 4.5), QPointF(cx + 6.0, cy))
        painter.drawLine(QPointF(cx + 1.5, cy + 4.5), QPointF(cx + 6.0, cy))
        painter.end()


class _Answer(QObject):
    """A background authentication's result, delivered on the GUI thread."""

    done = Signal(bool, str)


class LockWindow(QWidget):
    """The lock plate: the date and time on the left, the account on the right."""

    def __init__(self, authenticator: Authenticator | None = None, screens=None) -> None:
        super().__init__()
        self.authenticator = authenticator or Authenticator()
        self._screens = [
            screen
            for screen in (screens if screens is not None else QApplication.screens())
            if screen is not None
        ]
        if not self._screens:
            primary = QApplication.primaryScreen()
            self._screens = [primary] if primary is not None else []
        self._union = QRect()
        self._origin = self._union.topLeft()
        self._screen_rects: list[QRect] = []
        self._plate_rect = QRect()
        self._refresh_screens()

        self._unlocked = False
        self._busy = False
        self._answer = _Answer(self)
        self._answer.done.connect(self._answered)

        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.NoDropShadowWindowHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

        self.content = QWidget(self)
        self._effect = QGraphicsOpacityEffect(self.content)
        self._effect.setOpacity(0.0)
        self.content.setGraphicsEffect(self._effect)

        self.backdrop = QLabel(self.content)
        self.backdrop.setObjectName("LockBackdrop")
        self.backdrop.setScaledContents(False)
        self._backdrop_key: tuple[str, str, int, int] | None = None

        self.board = QWidget(self.content)
        # The plate's containers paint nothing of their own. A plain QWidget
        # under an application stylesheet otherwise fills with the palette's
        # window colour, which put a light rectangle under every control.
        self.board.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.board.setStyleSheet("background: transparent;")
        self.board_layout = QHBoxLayout(self.board)
        self.board_layout.setContentsMargins(40, 0, 40, 0)
        self.board_layout.setSpacing(40)
        self._build_board()
        self._apply_direction()

        self._clock_timer = QTimer(self)
        self._clock_timer.setInterval(1000)
        self._clock_timer.timeout.connect(self._tick)
        self._clock_timer.start()

        self._content_animation: QVariantAnimation | None = None

        # The lock follows the screens: a monitor added, removed or resized
        # while it is up must not leave the plate measuring against the old
        # layout.
        app = QApplication.instance()
        if app is not None:
            app.screenAdded.connect(lambda _screen: self._screens_changed())
            app.screenRemoved.connect(lambda _screen: self._screens_changed())
        for screen in self._screens:
            screen.geometryChanged.connect(self._screens_changed)

    # -------------------------------------------------------------- geometry

    def _user(self) -> str:
        """The account this lock is for, as PAM will be asked about it."""
        return getattr(self.authenticator, "user", None) or user_name()

    def _refresh_screens(self, screens=None) -> None:
        """Recompute the desktop's layout from the screens as they are now."""
        if screens is not None:
            self._screens = [screen for screen in screens if screen is not None]
        union = QRect()
        for screen in self._screens:
            union = union.united(screen.geometry())
        if union.isEmpty():
            union = QRect(0, 0, 1280, 720)
        self._union = union
        self._origin = union.topLeft()
        # Every output in window coordinates: the wallpaper is fitted per
        # output, exactly as the desktop fits it.
        self._screen_rects = [
            screen.geometry().translated(-self._origin) for screen in self._screens
        ]
        primary = QApplication.primaryScreen()
        self._plate_rect = (
            (primary.geometry() if primary is not None else union).translated(
                -self._origin
            )
        )

    def _screens_changed(self, *_args) -> None:
        """A display changed size or came or went."""
        self._refresh_screens()
        # The compositor sends the window the desktop's new size; until it
        # arrives, lay out against what is known.
        self._place_content()

    def _plate_geometry(self) -> QRect:
        """The plate: the primary output, in window coordinates."""
        rect = self._plate_rect.intersected(self.rect())
        return self.rect() if rect.isEmpty() else rect

    # --------------------------------------------------------------- lay-out

    def _build_board(self) -> None:
        self.left = QWidget(self.board)
        self.left.setStyleSheet("background: transparent;")
        left_column = QVBoxLayout(self.left)
        left_column.setContentsMargins(0, 0, 0, 0)
        left_column.setSpacing(0)
        left_column.addStretch(1)

        self.date_label = QLabel(date_text(datetime.now()), self.left)
        self.date_label.setObjectName("LockDate")
        self.date_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        date_font = QFont(self.font())
        date_font.setPointSize(15)
        self.date_label.setFont(date_font)
        self.date_label.setStyleSheet(f"color: {MUTED}; background: transparent;")
        left_column.addWidget(self.date_label)

        self.time_label = QLabel(clock_text(datetime.now()), self.left)
        self.time_label.setObjectName("LockTime")
        self.time_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        time_font = QFont(self.font())
        time_font.setPointSize(52)
        time_font.setWeight(QFont.Weight.Light)
        self.time_label.setFont(time_font)
        self.time_label.setStyleSheet(f"color: {TEXT}; background: transparent;")
        left_column.addSpacing(2)
        left_column.addWidget(self.time_label)
        left_column.addStretch(1)

        self.divider = QFrame(self.board)
        self.divider.setObjectName("LockDivider")
        self.divider.setStyleSheet(
            "QFrame#LockDivider {"
            "   background-color: rgba(255, 255, 255, 0.12);"
            "   border: none;"
            "}"
        )

        self.right = QWidget(self.board)
        self.right.setStyleSheet("background: transparent;")
        right_column = QVBoxLayout(self.right)
        right_column.setContentsMargins(0, 0, 0, 0)
        right_column.setSpacing(0)
        right_column.addStretch(1)

        self.avatar = QLabel(self.right)
        self.avatar.setObjectName("LockAvatar")
        self.avatar.setFixedSize(AVATAR_SIZE, AVATAR_SIZE)
        self.avatar.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.avatar.setPixmap(avatar_pixmap(self._user(), AVATAR_SIZE))
        if avatar_path(self._user()) is None:
            self.avatar.setStyleSheet(
                "QLabel#LockAvatar {"
                "   background-color: rgba(255, 255, 255, 0.06);"
                "   border: 1px solid rgba(255, 255, 255, 0.12);"
                "}"
            )
        right_column.addWidget(self.avatar, 0, Qt.AlignmentFlag.AlignHCenter)

        self.user_label = QLabel(self._user(), self.right)
        self.user_label.setObjectName("LockUser")
        self.user_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        user_font = QFont(self.font())
        user_font.setPointSize(14)
        user_font.setWeight(QFont.Weight.DemiBold)
        self.user_label.setFont(user_font)
        self.user_label.setStyleSheet(f"color: {TEXT}; background: transparent;")
        right_column.addSpacing(14)
        right_column.addWidget(self.user_label)

        # One outlined plate: the field and its arrow are one control, so the
        # border belongs to the frame and the arrow only fills on hover.
        self.field = _Plate(self.right)
        self.field.setObjectName("LockField")
        self.field.setFixedWidth(FIELD_WIDTH)
        self.field.setFixedHeight(FIELD_HEIGHT)
        row = QHBoxLayout(self.field)
        row.setContentsMargins(12, 1, 1, 1)
        row.setSpacing(0)

        self.entry = QLineEdit(self.field)
        self.entry.setObjectName("LockEntry")
        self.entry.setEchoMode(QLineEdit.EchoMode.Password)
        self.entry.setPlaceholderText("Password")
        self.entry.setFrame(False)
        entry_font = QFont(self.font())
        entry_font.setPointSize(11)
        self.entry.setFont(entry_font)
        # The entry paints on the plate's own fill, whichever path Qt takes to
        # draw it. No stylesheet: the palette is what a QLineEdit obeys.
        palette = self.entry.palette()
        palette.setColor(QPalette.ColorRole.Base, QColor(0, 0, 0, 0))
        palette.setColor(QPalette.ColorRole.Window, QColor(0, 0, 0, 0))
        palette.setColor(QPalette.ColorRole.Text, QColor(TEXT))
        palette.setColor(QPalette.ColorRole.PlaceholderText, MUTED_TEXT)
        palette.setColor(QPalette.ColorRole.Highlight, QColor(255, 255, 255, 56))
        palette.setColor(QPalette.ColorRole.HighlightedText, QColor(TEXT))
        self.entry.setPalette(palette)
        self.entry.returnPressed.connect(self.submit)
        self.entry.textEdited.connect(self._typed)
        self.entry.installEventFilter(self)
        row.addWidget(self.entry, 1)

        self.button = _Arrow(self.field)
        self.button.setObjectName("LockArrow")
        self.button.setToolTip("Unlock")
        self.button.clicked.connect(self.submit)
        row.addWidget(self.button, 0, Qt.AlignmentFlag.AlignVCenter)

        right_column.addSpacing(16)
        right_column.addWidget(self.field, 0, Qt.AlignmentFlag.AlignHCenter)

        self.message = QLabel("", self.right)
        self.message.setAlignment(Qt.AlignmentFlag.AlignCenter)
        message_font = QFont(self.font())
        message_font.setPointSize(9)
        self.message.setFont(message_font)
        self.message.setStyleSheet(
            "color: rgba(255, 138, 128, 0.9); background: transparent;"
        )
        self.message.setFixedHeight(20)
        right_column.addSpacing(6)
        right_column.addWidget(self.message)
        right_column.addStretch(1)

        self.board_layout.addWidget(self.left, 1)
        self.board_layout.addWidget(self.divider, 0)
        self.board_layout.addWidget(self.right, 1)

    def _apply_direction(self) -> None:
        """Side by side when there is room, stacked when there is not."""
        plate = self._plate_geometry()
        wide = plate.width() >= SPLIT_MIN_WIDTH
        self.board_layout.setDirection(
            QBoxLayout.Direction.LeftToRight
            if wide
            else QBoxLayout.Direction.TopToBottom
        )
        if wide:
            self.divider.setFixedSize(1, 240)
            self.board_layout.setSpacing(40)
        else:
            self.divider.setFixedSize(240, 1)
            self.board_layout.setSpacing(28)

    def _place_content(self) -> None:
        """The wallpaper covers the whole span; the plate holds the board."""
        self.content.setGeometry(self.rect())
        self._update_backdrop(self.rect())
        self.board.setGeometry(self._plate_geometry())
        self._apply_direction()

    def _update_backdrop(self, rect) -> None:
        """The desktop's own wallpaper, fitted per output and blurred."""
        if rect.isEmpty():
            return
        settings = wallpaper_settings()
        if settings is None:
            self.backdrop.clear()
            return
        path, mode = settings
        key = (path, mode, rect.width(), rect.height())
        if key == self._backdrop_key:
            return
        self._backdrop_key = key
        rects = [r.translated(-rect.x(), -rect.y()) for r in self._screen_rects]
        rects = [r.intersected(QRect(0, 0, rect.width(), rect.height())) for r in rects]
        rects = [r for r in rects if not r.isEmpty()] or [
            QRect(0, 0, rect.width(), rect.height())
        ]
        pixmap = blurred_wallpaper(path, rects, mode)
        if pixmap is None:
            self.backdrop.clear()
            return
        self.backdrop.setPixmap(pixmap)
        self.backdrop.setGeometry(0, 0, rect.width(), rect.height())
        self.backdrop.lower()

    # ------------------------------------------------------------- lifecycle

    def begin(self, from_black: bool = False) -> None:
        """Show the plate and let it out of the compositor's black.

        The fade to black is the compositor's (`LOCK_FADE` there): one quad per
        output, over the panel as well. This window only brings the plate in,
        once that black has arrived.
        """
        # A normal window, not fullscreen: the compositor draws the desktop
        # underneath, which is what the fade from (and back to) the desktop is.
        # It spans every output; the compositor pins it at the layout origin.
        self._refresh_screens(self._screens)
        self.setGeometry(self._union)
        self.show()
        self.raise_()
        self.activateWindow()
        self.setFocus(Qt.FocusReason.OtherFocusReason)
        self.entry.setFocus(Qt.FocusReason.OtherFocusReason)
        self._place_content()

        self._effect.setOpacity(0.0)
        if from_black:
            # A restart after a crash is already covered: no wait for a fade
            # that has long since happened.
            self._reveal()
            return
        # The plate arrives as the black finishes arriving.
        QTimer.singleShot(FADE_TO_BLACK_MS, self._reveal)

    def _reveal(self) -> None:
        if self._unlocked or self._content_animation is not None:
            return
        self._content_animation = self._animate(
            0.0, 1.0, FADE_IN_MS, self._effect.setOpacity
        )
        self._content_animation.start()

    def _finish(self) -> None:
        """The password was accepted: fade the plate out, then exit clean."""
        self.entry.setEnabled(False)
        self.button.setEnabled(False)
        self._content_animation = self._animate(
            1.0, 0.0, FADE_OUT_MS, self._effect.setOpacity
        )
        # exit(0) tells the panel this was an unlock, which is what makes the
        # compositor give the desktop back; quit() did not always end the loop
        # here while an animation was alive.
        self._content_animation.finished.connect(lambda: QApplication.exit(0))
        self._content_animation.start()

    def _animate(self, start: float, end: float, duration: int, apply) -> QVariantAnimation:
        animation = QVariantAnimation(self)
        animation.setStartValue(start)
        animation.setEndValue(end)
        animation.setDuration(duration)
        animation.setEasingCurve(QEasingCurve.Type.InOutQuad)
        animation.valueChanged.connect(apply)
        return animation

    def resizeEvent(self, event) -> None:  # noqa: N802 - Qt API
        super().resizeEvent(event)
        # The compositor sends the desktop's new size when an output changes;
        # the screens' own geometries are the same news, read directly.
        self._refresh_screens()
        self._place_content()

    def _tick(self) -> None:
        now = datetime.now()
        self.date_label.setText(date_text(now))
        self.time_label.setText(clock_text(now))

    # ------------------------------------------------------------------ input

    def submit(self) -> None:
        if self._busy or self._unlocked:
            return
        password = self.entry.text()
        if not password:
            return
        self.entry.clear()
        self._busy = True
        self.field.set_error(False)
        self.entry.setEnabled(False)
        self.button.setEnabled(False)
        self.field.set_disabled(True)
        self.message.setText("Checking...")
        self.message.setStyleSheet(f"color: {MUTED}; background: transparent;")

        def work() -> None:
            ok, detail = self.authenticator.authenticate(password)
            self._answer.done.emit(ok, detail)

        threading.Thread(target=work, name="oxide-lock-auth", daemon=True).start()

    def _answered(self, ok: bool, detail: str) -> None:
        self._busy = False
        self.field.set_disabled(False)
        if ok:
            self._unlocked = True
            self.message.setText("")
            self._finish()
            return
        self.entry.setEnabled(True)
        self.button.setEnabled(True)
        self.entry.setFocus(Qt.FocusReason.OtherFocusReason)
        self.field.set_error(True)
        self.message.setText(detail)
        self.message.setStyleSheet(f"color: {DANGER}; background: transparent;")

    def _typed(self, _text: str) -> None:
        """Typing again takes the refusal off the field and the message away."""
        if self.field.error:
            self.field.set_error(False)
        if self._busy:
            return
        if self.message.text():
            self.message.setText("")

    def eventFilter(self, watched, event) -> bool:  # noqa: N802 - Qt API
        if watched is self.entry and event.type() in (
            QEvent.Type.FocusIn,
            QEvent.Type.FocusOut,
        ):
            self.field.set_focused(event.type() == QEvent.Type.FocusIn)
        return super().eventFilter(watched, event)

    def mousePressEvent(self, event) -> None:  # noqa: N802 - Qt API
        # A click anywhere puts the hand in the password field, which is the
        # only thing to do on this screen.
        if self._can_type():
            self.entry.setFocus(Qt.FocusReason.MouseFocusReason)
        event.accept()

    def _can_type(self) -> bool:
        """Whether the password field may take the keyboard."""
        return not self._busy and not self._unlocked and self.entry.isEnabled()

    def keyPressEvent(self, event) -> None:  # noqa: N802 - Qt API
        # No shortcut may take the lock down. Anything typed goes to the
        # password field if it has somehow lost focus.
        if self._can_type() and not self.entry.hasFocus():
            text = event.text()
            if text and text.isprintable():
                self.entry.setFocus(Qt.FocusReason.OtherFocusReason)
        event.accept()

    def closeEvent(self, event) -> None:  # noqa: N802 - Qt API
        if self._unlocked:
            event.accept()
        else:
            event.ignore()

    def paintEvent(self, _event) -> None:  # noqa: N802 - Qt API
        painter = QPainter(self)
        # One step above nothing: the black is the compositor's, but a surface
        # with no paint at all can end up with no input region, and a lock you
        # can click through is not a lock.
        painter.fillRect(self.rect(), QColor(0, 0, 0, 1))
        painter.end()


class LockApplication(QApplication):
    def __init__(self, argv: list[str]) -> None:
        # --from-black is ours, not Qt's.
        self.from_black = "--from-black" in argv
        super().__init__([argument for argument in argv if argument != "--from-black"])
        self.setApplicationName("Oxide Lock")
        self.setOrganizationName("Oxide")
        # What the compositor sees as the window's app_id, and what makes it
        # a lock surface rather than another window.
        self.setDesktopFileName("org.oxide.Lock")
        # One window over every output: a lock that leaves a second monitor
        # showing the desktop is not a lock, and one surface is easier for the
        # compositor to hold above everything.
        self.windows = [LockWindow(screens=self.screens())]

    def begin(self) -> None:
        for window in self.windows:
            window.begin(self.from_black)


def main() -> int:
    signal.signal(signal.SIGINT, signal.SIG_DFL)
    app = LockApplication(sys.argv)
    app.begin()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
