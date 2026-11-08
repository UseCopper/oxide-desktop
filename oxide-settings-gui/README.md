# oxide-settings-gui

System settings for the Oxide / cuOS desktop.

A plain GTK4 application: a resizable, grouped sidebar, scrolling pages, and
server-side decorations from the compositor. No libadwaita. It is a front end
for [`../oxide-settings`](../oxide-settings), the model and CLI that do the real
D-Bus work.

## Requirements

- Python 3.10+
- PyGObject / GTK 4 (`python3-gi`, `gir1.2-gtk-4.0`)
- The `oxide-settings` model package installed, or available on `PYTHONPATH`

## Run

```sh
# with the model installed
python -m oxide_settings_gui

# or from a checkout next to oxide-settings
PYTHONPATH=../oxide-settings python -m oxide_settings_gui
```

## Window

- The app does not set a custom titlebar, so GTK asks the compositor for
  server-side decorations. On Oxide the compositor draws the “Oxide Settings”
  titlebar.
- The titlebar’s maximize button maximizes the settings window; **F11** toggles
  fullscreen.
- **Ctrl+F** focuses search; **Escape** clears it, then closes the window.
- The sidebar is a `Gtk.Paned`: drag its edge to resize it. Its default width
  is measured from the labels so none are cut off.

## Sidebar

**Desktop**
- Appearance

**Connectivity**
- Network
- Wi-Fi
- Bluetooth

**Peripherals**
- Display
- Sound
- Mouse/Trackpad
- Keyboard

**System**
- Users
- Power
- Updates & Drivers
- Date & Time

**Other**
- Printers
- About


## Pages

- **Appearance** — the session accent, panel position, and wallpaper. A colour
  picker, Top/Bottom panel position (the panel moves to that edge), Fill / Fit /
  Stretch / Center scaling list, Choose Image, and a live preview.
- **Network** — wired and other non-Wi-Fi network devices.
- **Wi-Fi** — the radio switch, airplane mode, networks in range, joining
  with a password, disconnecting and forgetting a saved network.
- **Bluetooth** — adapter power, discovery, and pair / connect / disconnect.
- **Users** — local accounts from AccountsService. Create accounts, change
  names, passwords and privileges, or delete an account and optionally its home
  directory. Changes are authenticated by the session's polkit agent.
- **Updates & Drivers** — graphics cards, the kernel module and version they
  are running, and PackageKit driver updates.
- **Display** — the monitors the session is drawing on, with resolution,
  refresh rate and scale.
- **Sound** — output and input devices, the default device, volume and mute,
  through PipeWire/PulseAudio.
- **Mouse/Trackpad** — pointer speed, natural scrolling, acceleration, tap to
  click and disable-while-typing.
- **Keyboard** — repeat keys, delay and speed, and a searchable layout picker.
  The layout is applied live through `org.oxide.Desktop` and remembered in the
  desktop's settings file.
- **Power** — the battery (hidden when there is none), the power mode from
  power-profiles-daemon, the power-button action, and the session's screen
  blank / suspend delays.
- **Date & Time** — a live clock, automatic network time, a manual date/time
  picker when automatic time is off, and the time zone.
- **Printers** — the printers CUPS knows about, adding one by name and address,
  setting the default, and removing one.
- **About** — the machine, hardware, network interfaces and session, with a
  copy-details button.

Most pages load off the GTK main loop and deliver their results back through
`GLib.idle_add`. The Appearance page reads `Gtk.Settings` on the main loop,
where GTK requires it. Errors appear in the page they belong to.

## Icons

Icons prefer Google Material Symbols. The app bundles the outlined set it uses
in `material-icons/`, adds that directory to the GTK icon-theme search path,
and falls back to the theme's Adwaita names when a Material name is missing.

## Layout

```
oxide_settings_gui/
  app.py          application, accent tracking, D-Bus subscriptions
  window.py       grouped sidebar, page stack, toasts, fullscreen
  theme.py        base stylesheet plus the session accent
  widgets.py      pages, groups, rows, sliders, notices, dialogs
  style.css       the panel's plate/radius/hover language
  tasks.py        worker-thread helper
  icons.py        Material-first icon lookup
  material-icons/ bundled Material Symbols
  pages/          one module per settings page
```

## Desktop entry

For a launcher entry:

```sh
install -Dm644 data/org.oxide.Settings.desktop \
  ~/.local/share/applications/org.oxide.Settings.desktop
```

It uses the theme's `preferences-system` icon, so it follows the icon theme
rather than shipping a bitmap of its own.
