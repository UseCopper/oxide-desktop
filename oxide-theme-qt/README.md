# Oxide Theme (Qt)

The MeJ UI Style as a Qt theme for Oxide Desktop: dark by default, sharp
corners, neutral 1px lines, accent as the primary treatment, and the shared
hover, press, focus and disabled rules — with the project's own colours and
system font stack (the accent comes from the session, default `#d8d8d8`).

## Use

The theme is a Qt style (`OxideStyle`, a `QProxyStyle` over Fusion) carrying the
palette, the stylesheet, the style hints and metrics. Any Qt application installs
it like any other style:

```python
from PySide6.QtWidgets import QApplication
from oxide_theme_qt import OxideStyle

app = QApplication([])
app.setStyle(OxideStyle("#e66100"))   # palette + stylesheet apply themselves
```

`oxide_theme_qt.apply(app, accent)` is the same one-liner and returns the
resolved `Tokens`. `style.set_accent("#3f8cff")` changes the accent live.
`stylesheet(accent)` and `palette(accent)` give the two halves on their own for
apps that install them by hand, and `Tokens.dark(accent)` gives the tokens for
custom-painted widgets.

For the rest of the desktop, `--install` writes the theme file other Qt apps
read, from the same tokens: `~/.config/oxide-desktop/oxide.qss` (for Qt apps
via `-stylesheet`). Oxide Settings and the panel call the same writer whenever
the accent changes, so it follows the session's accent. GTK theming was
removed intentionally — GTK apps are not reliably stylable through gtk.css —
so any old generated GTK CSS is removed rather than written.

```sh
oxide-theme-qt --install --accent "#e66100"
my-qt-app -stylesheet ~/.config/oxide-desktop/oxide.qss
```

```sh
# preview every component (offline-friendly with QT_QPA_PLATFORM=offscreen)
python -m oxide_theme_qt --accent "#e66100"
```

## Tokens

Reference dark values, computed in `oxide_theme_qt/tokens.py`:

| Token | Value |
|---|---|
| `--accent` | the session's accent (`#d8d8d8` default) |
| `--on-accent` | `#000000` or `#ffffff`, whichever reads on the accent |
| `--accent-tint` | `color-mix(in srgb, accent 38%, --surface-2)` |
| `--accent-hover` | `color-mix(in srgb, accent 65%, #fff)` |
| `--bg` | `#1c1c1c` |
| `--surface` | `rgba(6, 7, 10, 0.35)` |
| `--surface-2` | `rgba(255, 255, 255, 0.06)` |
| `--glass` / `--glass-strong` | `rgba(6, 7, 10, 0.5)` / `0.68` |
| glass opaque equivalents | composited over `--bg` for Qt (no backdrop blur) |
| `--line` / `--line-hover` | `rgba(255, 255, 255, 0.14)` / `0.45` |
| `--overlay` | `rgba(0, 0, 0, 0.4)` |
| `--text` / `--text-muted` | `#e8e8e8` / `rgba(232, 232, 232, 0.6)` |
| `--danger` / `--success` / `--warning` / `--info` | `#ff8a80` / `#8fd694` / `#ffd166` / `#8ab4f8` |

Disabled is every control at half opacity (derived tokens `*_disabled`).
Badge fills are the status colour at 14% (`*_tint`).

## Components

Put the style property on the widget; helpers set them for you.

| Component | Selector / property | Notes |
|---|---|---|
| Buttons | `QPushButton`, `kind="primary" \| "ghost" \| "danger"`, `scale="sm" \| "lg"`, `iconOnly="true"` | 36px high (30/44); default has 1px line border; primary = accent tint + accent outline; ghost = borderless, fills `--surface-2` on hover; danger = solid `--danger` + white text; pressed shifts 2px; disabled half opacity |
| Inputs | `QLineEdit`, `QComboBox`, `QAbstractSpinBox`, `QTextEdit`, `QPlainTextEdit`, `error="true"` | 36px high, `--surface` fill, 1px line, hover brightens border, focus `--text` border, error `--danger`; textarea min-height 88px |
| Checkbox / Radio | `QCheckBox`, `QRadioButton` | 16px square / circle, `--surface` fill + line; checked = accent tint + accent outline; white tick / accent dot, never native white |
| Slider | `QSlider` | 16px hit area, 4px track in `--line` with `--accent` fill, 16px square accent thumb |
| Toggle | `Toggle` (`widgets.py`) | 40×22 track, 14px square knob, 18px travel, 150ms InOutQuad; knob never accent-coloured |
| Progress | `QProgressBar` | 8px track `--surface-2` + 1px line, accent chunk |
| Spinner | `Spinner` (`widgets.py`) | 16px circle, 2px ring in `--line-hover`, turning |
| Tabs | `QTabBar::tab` | selected 2px accent bottom line, unselected muted, hover `--surface-2` |
| Segmented | `QFrame#Segmented` + `QPushButton[segment="true"]` (checkable) | bordered container, hover fill, checked = primary treatment |
| Menus | `QMenu` | one plate `--glass-strong`, 0 padding, 34px rows, 1px separators, hover `--surface-2` edge to edge |
| Tree | `QTreeView` + `style_tree(view)` | 28px rows, 16px indent, hover `--surface-2`, selected = `--surface-2` + 2px accent left edge (`RowDelegate`) |
| Lists | `QListWidget`, `QListView` | 1px line between rows, hover `--surface-2` |
| Tables | `QTableWidget`, `QTableView` | 36px header (muted), 40px rows, 1px rules, hover `--surface-2`, no zebra |
| Cards | `QFrame#Card`, `QFrame#CardFooter` | 1px line, transparent (flat in glass), footer `--surface` + top line |
| Accordion | `QToolButton#AccordionHeader`, `QFrame#AccordionPanel[last="true"]` | 40px headers, one 1px line between items, hover `--surface-2` |
| Chips | `chip="true"` / `chip()` | 28px high, 1px line, `--surface` fill; close button `#ChipClose` fills `--surface-2` |
| Badges | `badge="danger" \| "success" \| "warning" \| "info"` / `badge()` | 9pt (12px) semibold status text on 14% tint with 1px line |
| Avatars | `avatar="sm" \| "md" \| "lg"` / `avatar()` | 28/36/48px squares, `--surface-2` fill + line |
| Overlays | `QFrame#Dialog`, `#Toast`, `#Alert`, `#Overlay`, `QToolTip` | glass-strong plates, 20px dialog padding, 320px toast, tooltip inverted (`--text` bg, `--bg` text) |
| Chrome | `QFrame#Header`, `QFrame#Sidebar` | 48px header, 200px sidebar, 1px line rules |
| Loading / empty | `QFrame#Skeleton`, `skeleton()`, `empty_state()` | static `--surface-2` blocks; empty = muted text in dashed 1px box |
| Scrollbars | `QScrollBar` | 10px, `--line` handle, square |

Helpers in `widgets.py`: `button`, `badge`, `chip`, `avatar`, `skeleton`,
`empty_state`, `style_tree`, `set_property` (sets a style property and
repolishes), `repolish`.

## Motion and Qt limits

Qt has no `backdrop-filter`, `box-shadow`, `color-mix`, CSS transitions or
`outline`; the theme follows the style's Qt rule: frosted surfaces use the
opaque glass-strong equivalent rather than faking blur, colours are mixed in
Python, and only the style's listed motions exist:

- **Toggle knob:** 150ms, `InOutQuad` (`Toggle`).
- **Spinner:** rotation (`Spinner`).
- **Tabs:** the selected indicator is static in QSS; sliding the indicator and
  pages (200ms InOutQuad) is not attempted with a fake workaround.

Hover and fill changes are instant. Focus: inputs take the `--text` border;
custom-painted controls (`Toggle`) draw a 1px `--text` ring. Standard QSS buttons
have no separate `outline-offset` support.
