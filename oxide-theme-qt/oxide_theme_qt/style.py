"""The theme as a `QStyle` an application can install.

`app.setStyle(OxideStyle(accent))` is the whole installation: the style carries
the palette, applies the stylesheet, and answers the style hints and metrics
the stylesheet cannot express (scrollbar size, indicator sizes, no etched
disabled text, no selection fill behind tree decoration).

`oxide_theme_qt.apply(app, accent)` does the same and returns the tokens.
"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QProxyStyle, QStyle, QWidget

from .stylesheet import palette, stylesheet
from .tokens import DEFAULT_ACCENT, Tokens


class OxideStyle(QProxyStyle):
    """The Oxide Desktop theme as a Qt style (Fusion underneath).

    Apps can use it like any other Qt style:

        app.setStyle(OxideStyle("#e66100"))

    Changing the accent later re-applies the palette and stylesheet:
    `style.set_accent("#3f8cff")`.
    """

    def __init__(
        self,
        accent: str = DEFAULT_ACCENT,
        *,
        tokens: Tokens | None = None,
        base_style: str = "Fusion",
    ) -> None:
        super().__init__(base_style)
        self._tokens = tokens or Tokens.dark(accent)
        self._applying = False
        self._applied_stylesheet = ""

    # ------------------------------------------------------------- state

    @property
    def tokens(self) -> Tokens:
        return self._tokens

    @property
    def accent(self) -> str:
        return self._tokens.css("accent")

    def set_accent(self, accent: str) -> None:
        """Change the accent and re-style every application using this style."""
        self._tokens = Tokens.dark(accent)
        app = QApplication.instance()
        if isinstance(app, QApplication):
            self._apply_application(app)
            # Widgets that were polished under the old accent carry that
            # palette; move them to the new one too.
            for widget in QApplication.allWidgets():
                widget.setPalette(self.standardPalette())
                widget.update()

    # ------------------------------------------------------------- QStyle

    def standardPalette(self):  # noqa: N802 - Qt API
        return palette(tokens=self._tokens)

    def polish(self, target) -> None:  # noqa: N802 - Qt API
        super().polish(target)
        if isinstance(target, QApplication):
            self._apply_application(target)
        elif isinstance(target, QWidget) and not self._applying:
            # The application stylesheet does not cover every palette role a
            # widget reads (calendar headers, tooltips), so the theme palette
            # is installed on each new widget too.
            self._applying = True
            try:
                target.setPalette(self.standardPalette())
            finally:
                self._applying = False

    def _apply_application(self, app: QApplication) -> None:
        if self._applying:
            return
        self._applying = True
        try:
            app.setPalette(self.standardPalette())
            new_stylesheet = stylesheet(tokens=self._tokens)
            if app.styleSheet() != new_stylesheet:
                app.setStyleSheet(new_stylesheet)
            self._applied_stylesheet = new_stylesheet
        finally:
            self._applying = False

    def styleHint(self, hint, option=None, widget=None, returnData=None):  # noqa: N802 - Qt API
        hints = {
            QStyle.StyleHint.SH_EtchDisabledText: 0,
            QStyle.StyleHint.SH_UnderlineShortcut: 0,
            QStyle.StyleHint.SH_ItemView_ShowDecorationSelected: 0,
            QStyle.StyleHint.SH_DialogButtonBox_ButtonsHaveIcons: 0,
            QStyle.StyleHint.SH_DrawMenuBarSeparator: 0,
        }
        if hint in hints:
            return hints[hint]
        if returnData is not None and hint == QStyle.StyleHint.SH_ToolTip_WakeUpDelay:
            returnData[0] = 500
        return super().styleHint(hint, option, widget, returnData)

    def pixelMetric(self, metric, option=None, widget=None):  # noqa: N802 - Qt API
        metrics = {
            QStyle.PixelMetric.PM_ScrollBarExtent: 10,
            QStyle.PixelMetric.PM_ScrollBarSliderMin: 30,
            QStyle.PixelMetric.PM_IndicatorWidth: 16,
            QStyle.PixelMetric.PM_IndicatorHeight: 16,
            QStyle.PixelMetric.PM_ExclusiveIndicatorWidth: 16,
            QStyle.PixelMetric.PM_ExclusiveIndicatorHeight: 16,
            QStyle.PixelMetric.PM_ButtonDefaultIndicator: 0,
            QStyle.PixelMetric.PM_DefaultFrameWidth: 1,
        }
        if metric in metrics:
            return metrics[metric]
        return super().pixelMetric(metric, option, widget)

    def sizeFromContents(self, contents_type, option, size, widget=None):  # noqa: N802 - Qt API
        result = super().sizeFromContents(contents_type, option, size, widget)
        # The style's heights for the controls QSS sets a minimum on; the
        # content size keeps layouts from clipping the border.
        if contents_type in (
            QStyle.ContentsType.CT_PushButton,
            QStyle.ContentsType.CT_LineEdit,
            QStyle.ContentsType.CT_ComboBox,
        ):
            minimum = 36
            if widget is not None:
                scale = widget.property("scale")
                if scale == "sm":
                    minimum = 30
                elif scale == "lg":
                    minimum = 44
            if contents_type == QStyle.ContentsType.CT_LineEdit:
                minimum = 36
            result.setHeight(max(result.height(), minimum))
        return result


def apply(app: QApplication, accent: str = DEFAULT_ACCENT) -> Tokens:
    """Install the theme on `app` as its Qt style. Returns the resolved tokens."""
    resolved = Tokens.dark(accent)
    style = OxideStyle(accent, tokens=resolved)
    app.setStyle(style)
    # A style set on a running application is polished, but its palette and
    # stylesheet are applied explicitly too so the call works even when the
    # application already had widgets.
    app.setPalette(palette(tokens=resolved))
    app.setStyleSheet(stylesheet(tokens=resolved))
    return resolved
