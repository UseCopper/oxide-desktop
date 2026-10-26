# oxide-settings-gui

The settings app: GTK4 and libadwaita, a page per thing, and no pretending.

It is a GUI over [`../oxide-settings`](../oxide-settings), the model and CLI
that do the real D-Bus work. The split matters: the GUI owns widgets and
threads; the model owns the services, the parsers and the files, and can be
tested without a display.

## Run it

```sh
sudo apt install python3-gi gir1.2-gtk-4.0 gir1.2-adw-1   # Debian/Ubuntu names

# Either install both:
pip install --user -e ../oxide-settings -e .
oxide-settings-gui

# Or run from the checkout, with the model on the path:
PYTHONPATH=../oxide-settings python3 -m oxide_settings_gui
```

The entry point also adds `../oxide-settings` to `sys.path` when the package
is not installed, so the second form works without ceremony.

## Pages

- **Appearance** — theme, icons, accent and wallpaper. The accent is remembered
  in `~/.config/oxide-desktop/settings.conf`; the running panel still reads
  the XDG portal, and the page says so rather than pretending the change is
  live.
- **Network** — Wi-Fi radio, access points with signal and security, connect
  (with a password dialog), disconnect, wired devices. NetworkManager does the
  work; this is the ordinary `AddAndActivateConnection` flow, not `nmcli`
  output.
- **Bluetooth** — adapter power, a timed discovery scan, pair/connect/
  disconnect. BlueZ is started on demand; if it cannot be, the page says which
  service refused instead of showing an empty list.
- **Users** — local accounts from AccountsService, with avatars, account type
  and which one is you. Read-only: creating accounts and changing passwords
  need policy authorisation and are not a prototype's job.
- **Drivers** — every DRM card, the kernel module bound to it, whether it is
  loaded and its version, with a plain-language note about what that driver is.
  Read-only on purpose; installing a driver belongs in PackageKit and is the
  next piece.
- **About** — the machine, the session and the hardware.

Every page loads on a worker thread and updates the window on the GTK main
loop, so a slow or missing service never freezes the window. Errors are shown
in the page they belong to, with the service's own message.

## Architecture

```
oxide_settings_gui/
  app.py          Adw.Application, application id org.oxide.Settings
  window.py       header bar, stack sidebar, toast overlay
  pages/base.py   a PreferencesPage with an async loader and error row
  pages/*.py      one page each
  style.css       the little that is not libadwaita
```

The model is intentionally not imported at module load in its pure parts, so
the CLI works on a machine without PyGObject, and the GUI can fail gracefully
if GTK is absent.

## Desktop entry

For a launcher entry, install the one in `data/`:

```sh
install -Dm644 data/org.oxide.Settings.desktop ~/.local/share/applications/org.oxide.Settings.desktop
```

It uses the theme's `preferences-system` icon, so it follows the icon theme
rather than shipping a bitmap of its own.
