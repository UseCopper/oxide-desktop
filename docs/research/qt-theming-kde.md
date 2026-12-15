# Research: how KDE themes every Qt app (and what Oxide copies)

Source: `plasma-integration` (qt6) and `plasma-desktop` (sparse), read from
invent.kde.org. Study only — GPL code we read and never copy. Findings verified
against the trees; line references are to those checkouts.

## The mechanism, end to end

KDE's coverage of *non-KDE* Qt apps is a compiled **QPA platform theme
plugin**, not a stylesheet:

- `KdePlatformThemePlugin : QPlatformThemePlugin` registers the key `"kde"`
  (`src/platformtheme/main.cpp`), installed into Qt's
  `plugins/platformthemes/`. Session startup exports
  `QT_QPA_PLATFORMTHEME=kde`; every Qt app then loads it before any
  application code runs. **This is the one piece Python cannot do for other
  processes** — Qt loads the plugin before Python starts.
- `KdePlatformTheme : QGenericUnixTheme` provides:
  - **Palette** — built from `~/.config/kdeglobals` `[Colors:Window/View/
    Button/Selection/Tooltip]` groups via `KColorScheme`, with fallbacks
    through the look-and-feel package and a named color scheme. Dark/light is
    derived from the window colour.
  - **Style name** — the `StyleNames` hint: the configured `[KDE]
    widgetStyle` first, then `breeze, oxygen, fusion, windows`. Breeze itself
    is a separate compiled `QStyle` plugin; Qt loads it by name.
  - **Fonts** — `[General] font/fixed/...` in kdeglobals.
  - **Icons** — the `SystemIconThemeName` hint (`[Icons] Theme`); Qt's own
    themed icon engine does the rest.
  - Native dialogs, SNI tray, QtQuickControls style — extras we don't need.
- **Live changes** are a session-bus signal with an empty sender:
  `org.kde.KGlobalSettings /KGlobalSettings notifyChange(type, arg)` — the
  writer saves the config file **then emits**, and every running app's plugin
  slot reparses and calls `setPalette`/`setStyle`. (`PaletteChanged=0`,
  `StyleChanged=2`, `SettingsChanged=3`, `IconChanged=4`…) There is no
  file-watcher; the contract is manual: *write, then announce*.
- The look-and-feel KCM (now `kcms/landingpage/`) writes kdeglobals and shells
  out to `plasma-apply-lookandfeel`, which copies the package's colours/fonts
  into user config. `kcms/colors` and `kcms/lookandfeel` no longer exist
  upstream — the landing page is the appearance hub.

## SDDM (their greeter, for reference)

An SDDM theme is a pure-QML directory (`/usr/share/sddm/themes/breeze`):
`metadata.desktop` (`Theme-Id`, `MainScript=Main.qml`, `ConfigFile=theme.conf`,
`QtVersion=6`), `Main.qml` using injected context properties (`sddm` with
`login()/power`, `userModel`, `sessionModel`, `screenModel`, `keyboard`,
`config`), selected via `[Theme] Current=breeze`. Sessions come from
`/usr/share/wayland-sessions/*.desktop`. See display-manager.md for why we are
not taking this path.

## The Oxide translation

| KDE mechanism | Oxide equivalent | Status |
|---|---|---|
| QPA plugin, `QT_QPA_PLATFORMTHEME=kde` | `liboxideplatformtheme.so`, key `oxide`; session exports `QT_QPA_PLATFORMTHEME=oxide`; reads Oxide's own ini and builds QPalette + fonts + icon theme + style names | **Needs the C++ plugin** (`qt6-base-devel`) |
| Palette via KColorScheme | ~30 lines of palette derivation from our tokens, no KF needed | Part of the plugin |
| `StyleNames` → Breeze | v1: `fusion` + our palette (KDE's own fallback chain ends there too); v2: a compiled `oxide` QStyle port of `OxideStyle` | (a) free with the plugin; (b) later |
| `notifyChange` live updates | Shell/settings write config, then emit `org.oxide.Theme /OxideTheme ThemeChanged(int)`; plugin slot reparses + `setPalette` | Shell side pure Python; plugin side C++ |
| Look-and-feel package + apply tool | `oxide-apply-theme`: write palette/fonts/icons from a package dir, emit the signal, run the GTK writers | **Pure Python — pieces exist** |
| Own apps link KF | Our apps already use `OxideStyle`/`apply()` in-process | **Have** |
| breeze-gtk writes gtk.css + settings.ini | `oxide_theme_qt.system.write_theme()` writes `gtk-3/4.css`; **add** `gtk-3.0/settings.ini` + session `gsettings` writes | **Have css / small Python gap** |
| SDDM theme | greetd + our own greeter instead (see display-manager.md) | Not applicable |

## What ships in which order

1. **No compiled code (now):** session env (`QT_QPA_PLATFORMTHEME` is empty;
   apps get `~/.config/oxide-desktop/oxide.qss` via `-stylesheet`, GTK via the
   written css) + the Appearance section as the single writer + the
   write-then-announce signal for our own apps.
2. **One small C++ plugin (Phase 2 of the roadmap):** `palette()`, `font()`,
   `themeHint(StyleNames/SystemIconThemeName/colorScheme)`, the
   `ThemeChanged` slot. Everything else stays Python.
3. **Later, optional:** a compiled `oxide` QStyle for pixel fidelity in
   foreign apps; a portal `Settings` backend for sandboxed apps.
