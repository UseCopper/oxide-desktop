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

- **Appearance** — the accent and the wallpaper. Both are changed in the
  running compositor over `org.oxide.Desktop`, which applies them to the
  session and writes its own configuration; the page no longer claims a change
  takes effect next session, because it does not. The wallpaper section is a
  preview with a top strip (the current picture and **Change**) and a bottom
  strip (scaling), leaving the image itself uninterrupted in the middle. The
  Change button opens a file chooser; Fill / Fit / Stretch / Center changes are
  applied live. Themes are not here: they are GTK's, and the desktop's own
  appearance is the accent and the picture.
- **Wi-Fi** — only present when the machine has a wireless interface. The radio
  switch and the networks in range, scanned continuously while the page is
  open; joining a secured network asks for its password.
- **Ethernet** — wired ports and the connection each one carries.
- **Bluetooth** — only present when the machine has an `hci` adapter. Power,
  discovery and pair/connect/disconnect. Discovery runs while the page is open
  and stops when the window closes; there is no scan button to press.
- **Users** — local accounts from AccountsService, with avatars, account type
  and which one is you. **Add** creates an account with a password and optional
  administrator rights; **Manage** changes the full name and username, resets
  the password, switches administrator, lock or automatic login; **Delete** can
  keep or remove the home directory. The account you are signed in to cannot be
  deleted or locked. Changes are authenticated by the session's polkit agent.
- **Drivers** — **Graphics Cards**, each named by `lspci`, with the kernel
  module and version it is running. A **Versions** menu on each card lists the
  driver variants and their installed, newer and older versions from
  PackageKit; choosing one asks before installing it. The old driver-packages
  section is gone.
- **About** — the machine, the session and the hardware.

Most pages load on a worker thread and update the window on the GTK main
loop, so a slow or missing service never freezes the window. The Appearance
page is the exception where it has to be: it reads `Gtk.Settings`, which is
main-loop-only, and the D-Bus reads beside it are local. Errors are shown in
the page they belong to, with the service's own message.

## Architecture

```
oxide_settings_gui/
  app.py          Adw.Application, application id org.oxide.Settings
  window.py       draggable titlebar, stack sidebar, toast overlay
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
