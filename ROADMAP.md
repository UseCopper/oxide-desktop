# copperOS — the roadmap

copperOS is the operating system; **Oxide Desktop is its shell**. This file is
the plan for getting from what exists today (a working Wayland compositor with a
Qt shell) to a bootable, installable OS that behaves the way we want.

---

## The philosophy: the Windows XP rule

XP gets dunked on, but it had one thing most modern desktops lost: **technology
that was obvious.** You sat down, it looked like a computer, everything you
needed was one visible click away, and nothing required you to understand it to
use it. That is the design law for copperOS:

1. **Defaults that work.** The system is correct out of the box. Settings exist
   to *change* things, not to *repair* them.
2. **Everything is discoverable.** No feature hides behind a keyboard shortcut
   alone, a config file, or a third-party tweak tool. If it matters, it is on
   the panel or in Settings, named in plain words.
3. **Nothing scary.** No jargon in prompts, no irreversible-feeling dialogs, no
   log out to apply. Changes apply live, visibly, and reversibly.
4. **Fast is a feature.** Interactions under a frame; boot to a usable desktop
   in seconds. A menu that opens late reads as broken even when it isn't.
5. **Forgiving.** Crash a component and the session survives. The lock screen
   covers for a crashed locker; the compositor respawns the panel.

Every phase below is checked against this list. If a feature can't be made
obvious, it ships later — not half-hidden.

---

## Where we are (honest inventory)

| Piece | State |
|---|---|
| Compositor (`src/`) | Wayland via smithay; SSD chrome, wallpaper, dim/blackout/lock curtain, panel IPC, tray watcher, PAM-backed lock protocol |
| Shell (`oxide-panel-qt/`) | Bar, squares, quick settings, calendar, launcher, switcher, session dialog, tray — PySide6 |
| Lock (`oxide-lock-qt/`) | Full-desktop plate, PAM via ctypes, wallpaper-accurate blurred backdrop, compositor-owned black curtain |
| Greeter (`oxide-greeter/`) | Standalone greetd client: lock plate, generic auth loop, session env handoff, logind power confirmation, system look config |
| Settings (`oxide-settings-qt/`, `oxide-settings/`) | Page-per-topic Qt app + Python backends (DBus/sysfs/pactl/nm) + CLI |
| Theme (`oxide-theme-qt/`) | MeJ UI Style: tokens, QSS, palette, `OxideStyle` (QProxyStyle), Qt-only system writer (`oxide.qss`), preview, live accent |
| Core (`oxide-panel-core/`) | PyO3 framing seam (Rust-owned wire format) |
| Missing | Compositor greeter mode, session supervisor story, theming for *other* Qt apps without `-stylesheet`, OS assembly (image/installer/OOBE) |

Three deep-dive reports on the shell (first-open lag, live state, hardware
availability) and two on KDE's theming architecture and display managers are
folded into the phases below.

---

## Phase 0 — Shell quality (now)

The desktop equivalent of "the Start menu opens instantly."

**0.1 Instant first open.** The lag is not a timer; it is the first-ever
polish/layout/paint of hidden subtrees plus per-open effect re-capture. Fix in
the report's order:
- Idle prewarm pass after the intro: `ensurePolished` + `layout().activate()`
  + one offscreen render of every surface at its real size.
- Launcher: build rows at startup (scan in `tasks.run_async`, widgets on the GUI
  thread) instead of synchronously on first open; store labels on the buttons.
- `_refresh_effect()`: recreate the opacity effect only when the plate's size
  changed, not on every open.
- Icon warmth: cache `tray_pixmap` (currently uncached), decode `assets/*.svg`
  at their used sizes and app icons at 18 px in idle chunks.
- Preview menu: reveal on the *first* captured image instead of waiting for all
  or the 250 ms fallback.

Acceptance: first open of every menu costs the same as the second open.

**0.2 The menu knows the truth.** **Done.**
- The quick menu polls while it is open and paints the airplane tile from real
  rfkill state.
- The bar has its own always-on `StatusMonitor`: NetworkManager/UPower D-Bus
  signals and `pactl subscribe` wake a debounced refresh, with a 5 s heartbeat
  for everything without a signal. It reads only the lightweight status
  (`network.wifi_status`, `sound.output_status`, battery sysfs) off the GUI
  thread and applies Wi-Fi/volume/battery glyphs and presence flags whether or
  not the menu is open. Signal strength, mute/level and radio state follow
  media keys, NetworkManager roaming and sound-server changes live.

**0.3 No ghosts.** Hardware that isn't there doesn't get a tile: Wi-Fi
(`network.wifi_available`), Bluetooth (adapter list — already fetched, then
discarded), Power Mode (profile list, same), sound groups (snapshot), airplane
(rfkill exists). Brightness and battery already hide themselves — extend the
same pattern, plus the bar's per-glyph presence flags.

**0.4 Appearance is one place.** One Appearance section in Settings owning
everything visual: accent, wallpaper + mode (exist), panel position, and a live
toggle for *matching other Qt apps* (the `oxide-theme-qt` system writer, which
also removes our generated file when the toggle goes off). **Done** —
`theme-qt` in `oxide.py`, the system writer follows it, settings and panel
re-sync on every accent change. GTK theming was dropped: GTK apps are not
reliably themable through gtk.css, so Qt is the only themed toolkit and any
previously generated GTK CSS is cleaned up. New keys follow the validated-key
recipe: `settings.rs` reader/validator/saver → generic DBus change arm → live
`apply_change` → page rows. File-only keys (the `panel-position` anti-pattern)
are banned for anything that should apply live.

---

## Phase 1 — Display manager and session

The XP answer to a greeter: **boot straight into the desktop.** Default is
autologin on single-user machines; the lock screen (already PAM-backed and
fail-closed) is the security boundary; a picker greeter appears only when there
are multiple users or it's explicitly wanted.

**Stopgap files shipped** (`session/oxide-session`, `session/oxide.desktop`,
`session/greetd-config.toml`; setup + VM checklist in
`docs/guides/display-manager-setup.md`).

Decided (see `docs/research/display-manager.md`): **don't write a display
manager — write a greeter, on greetd.** greetd owns PAM/logind/VT/respawn; our
greeter is a client. This is the COSMIC/Otto shape.
- **Phase 0:** `/usr/share/wayland-sessions/oxide.desktop` + an
  `oxide-session` wrapper (env, then exec the compositor).
- **Stopgap (config only):** greetd + cage + gtkgreet, `initial_session`
  autologin straight into Oxide. Boot → desktop; idle → the existing lock
  screen; the greeter only appears after logout.
- **Standalone greeter shipped:** `oxide-greeter/` — the lock plate +
  `oxide-theme-qt`, speaking greetd's JSON IPC (`create_session` → generic
  `secret`/`visible`/`info`/`error` loop → `start_session` with the Wayland
  env → exit), with cancel-and-retry after failure, logind Restart/Shut Down
  confirmation, and `/etc/oxide/greeter.conf` for the system look. Runs under
  `cage -s` (`session/greetd-config-oxide.toml`).
- **Target:** host `oxide-greeter` in the compositor's greeter mode (own VT,
  system-only `/etc/oxide/greeter.conf`, spawn exactly one client, exit when it
  exits, idle blanking). Reuse the lock's *UI*, not its PAM: greetd owns
  authentication.
- **Deferred:** a full `oxide-dm` — only if true multi-seat ever matters.

Requirements checklist for whichever lands: runs before any session (own
user/seat), PAM greeter stack, autologin config, respawn on crash with a
loop guard, HiDPI, keyboard layout at the greeter, and session launch with the
right Wayland/DBus env for Oxide.

---

## Phase 2 — Theming across the OS, the way KDE actually does it

KDE's coverage of non-KDE Qt apps is **not** a stylesheet trick: it is a
compiled **QPA platform theme plugin** (`plasma-integration` — applies style,
palette, fonts, icons to every Qt app via `QT_QPA_PLATFORMTHEME`), a compiled
**QStyle** (Breeze), `kdeglobals` as the on-disk truth, and live-change DBus
signals fanned out to running apps. The look-and-feel KCM just writes config
and pokes those signals. Verified against the trees — the full mechanism and
the translation table are in `docs/research/qt-theming-kde.md`.

Oxide's equivalents (Qt only — GTK theming was dropped as unreliable across
GTK apps):
- **Have:** `OxideStyle` for our apps, the `oxide.qss` writer for other Qt
  apps, accent propagation through the compositor DBus + panel IPC.
- **Need:** a compiled `oxide-platformtheme` plugin (needs `qt6-base-devel`;
  apply palette/style/fonts/icon-theme from `settings.conf`, emit/receive the
  live-change signal), and a decision on whether `OxideStyle` becomes a
  compiled `QStyle` too. Until then, `-stylesheet oxide.qss` is the honest
  fallback.
- **Keep:** the Appearance section (0.4) is the single writer, so config never
  forks between KCM-equivalents.

---

## Phase 3 — Settings completeness

Audit `oxide-settings-qt` pages against the OS-needs list (users, network,
sound, date/time, display, power, storage, printers, drivers exist today).
Fill the gaps that an OS buyer would notice first: boot/updates, storage,
about-this-machine, first-run flow. The XP rule applies: plain names, live
apply, nothing nested three dialogs deep.

Done: Updates & Drivers and About (system details); Storage reads mounted
filesystems from `/proc/self/mounts` + `statvfs` in the background and shows
usage per mount.

---

## Phase 4 — Assembly

- Image build (Fedora-based to match the dev machine; decide classic vs
  ostree-style immutability here).
- Installer with the XP-shaped first-run: pick language, pick user, done —
  the "Welcome to copperOS" tour instead of a wall of toggles.
- Default app set, pinned sensibly, nothing auto-starting that isn't needed.
- Package everything in this repo (`oxide-desktop`, panel, lock, settings,
  theme) so the image is reproducible.

---

## Phase 5 — Polish and budgets

- Startup budget: firmware→desktop in seconds; every component on a respawn.
- Interaction budget: menus instant (Phase 0), settings live (0.4), theme
  switch without logout (Phase 2).
- The XP checklist run over every feature before it ships.
- Keep the test suites green (Rust + panel + lock + settings + theme) and
  commit+push every working slice.

---

## Non-goals (for now)

- Light mode — the style is dark-first; a light theme is new design work, not a
  checkbox.
- X11 — Wayland only.
- Embedding Qt inside the compositor process (KDE-style monolithic shell) —
  the current split (compositor + supervised Qt shell) is lighter and crash-
  isolated; revisit only with evidence it costs us.

## Cadence

Small slices, tested, committed and pushed. Investigation subagents run on the
free models (`opencode-go/muse-ember-1.1-free`); the expensive model stays on
integration and decisions.
