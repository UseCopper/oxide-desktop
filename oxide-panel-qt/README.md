# Oxide panel (Qt)

The desktop's panel, in PySide6. It is one window, started by the compositor as
`oxide-panel-qt`, that draws everything the desktop puts on the screen around
its windows:

- the bar: the launcher square, the apps that are open, the live status glyphs
  (Wi-Fi, volume, battery) and the clock;
- the quick-settings tile grid, arranged in Settings → Quick Settings and
  rebuilt live from `~/.config/oxide-desktop/quick.conf`;
- the app launcher (the square, or Super), with search and the session's two
  exits;
- the preview cards for an app's windows, and the right-click menu;
- the Alt+Tab grid;
- the log-out / shut-down question;
- the session's notification cards (`org.freedesktop.Notifications`);
- the polkit password prompt.

## How one window is a panel

The old panel was a GTK layer-shell client with a surface per menu. This one is
an ordinary Wayland toplevel that the compositor treats as a panel:

- the compositor pins it at its output's top-left, keeps it above every window,
  never decorates it, never gives it focus on a click, and keeps it out of the
  task list, the switcher and the session's list of apps to close;
- the window's **input mask** (`QWidget.setMask`, which is `wl_surface.set_input_region`
  on Wayland) is what makes the rest of the screen belong to the windows
  underneath. The bar strip is always masked; a menu adds its own rectangle; a
  surface that dims the screen takes the whole output, because a click outside
  its plate is how it is dismissed;
- the panel asks the compositor for the keyboard (`grab`) exactly while a
  surface that types is open — the launcher's search field, the question, the
  password prompt — and gives it back afterwards;
- it tells the compositor how much of the edge is the bar (`reserve`), which is
  what keeps maximized windows from going under it.

The protocol is the same one the GTK panel spoke: length-prefixed frames over
the Unix socket the compositor passes in `OXIDE_PANEL_SOCKET`, defined in
`oxide_panel_qt/protocol.py` (the Rust half is `src/panel_proto.rs`).

## Running

The compositor starts it; there is nothing to do. For a panel from somewhere
else, point `OXIDE_PANEL_QT` at its launcher. To run it by hand against a
nested compositor:

```sh
# terminal 1
OXIDE_NO_PANEL=1 target/debug/oxide-desktop --winit

# terminal 2
export WAYLAND_DISPLAY=wayland-1 XDG_RUNTIME_DIR=/tmp/oxide-runtime
export OXIDE_PANEL_SOCKET=$XDG_RUNTIME_DIR/oxide-panel-wayland-1.sock
./oxide-panel-qt/oxide-panel-qt
```

`OXIDE_PANEL_DEBUG=1` prints the panel's events to stderr.

## Development setup

`oxide-panel-qt/oxide-panel-qt` resolves the repository's `.venv`, which needs
PySide6:

```sh
python3 -m venv --system-site-packages .venv   # `--system-site-packages` for PyGObject
.venv/bin/pip install 'PySide6==6.11.1'
```

PyGObject is used for the D-Bus parts (notifications, polkit, UPower). The
tests cover the wire format, the layout files and the drawing arithmetic:

```sh
cd oxide-panel-qt
PYTHONPATH=$PWD ../.venv/bin/python -m unittest discover -s tests
```
