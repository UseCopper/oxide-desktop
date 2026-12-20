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
Gio. The `__main__` module adds `../oxide-settings` to `sys.path`.

## What is ported

- Sidebar groups, search, stacked pages, error toasts and the dark accent theme.
- Appearance, Quick Settings (add, remove and arrange panel tiles), Network,
  Wi-Fi, Bluetooth, Display, Sound, Mouse/Trackpad, Keyboard, Users, Power,
  Storage, Updates & Drivers, Date & Time, Printers, About.
- Privileged changes go through polkit. The authentication prompt is the
  compositor's (the panel process is the session's polkit agent), not a dialog
  of this app's.
- Pointer and keyboard settings are owned by the compositor: they are stored in
  `oxide-desktop/settings.conf` and applied live over `org.oxide.Desktop`.

The panel, its notification daemon and the polkit prompt are Qt too, in
`../oxide-panel-qt`.


## Making it the launcher target

The panel launches `org.oxide.Settings`. To point that entry at the Qt app:

```sh
ln -sf "$PWD/oxide-settings-qt/oxide-settings-qt" ~/.local/bin/oxide-settings-qt
install -Dm644 oxide-settings-qt/data/org.oxide.Settings.desktop \
  ~/.local/share/applications/org.oxide.Settings.desktop
```

The launcher script resolves through the symlink, so it still finds the
repository venv.
