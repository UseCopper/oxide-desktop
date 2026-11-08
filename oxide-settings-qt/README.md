# Oxide settings (Qt)

The PySide6 port of the settings application. It reuses the toolkit-independent
`oxide-settings` model in `../oxide-settings`.

## Development setup

```sh
python3 -m venv --system-site-packages .venv
.venv/bin/pip install 'PySide6==6.11.1'
cd oxide-settings-qt
../.venv/bin/python -m oxide_settings_qt
```

`--system-site-packages` is needed so the app can use the system PyGObject for
Gio/GioSettings and the polkit session helper. The `__main__` module adds
`../oxide-settings` to `sys.path`.

## What is ported

- Sidebar groups, search, stacked pages, error toasts and the dark accent theme.
- Appearance, Network, Wi-Fi, Bluetooth, Display, Sound, Mouse/Trackpad,
  Keyboard, Users, Power, Updates & Drivers, Date & Time, Printers, About.
- The polkit authentication agent, using a Qt dialog around the same polkit
  helper that the GTK app used.

The panel and notification daemon are still GTK; `qt/panel-spike` is the
layer-shell feasibility test for moving the panel next.
