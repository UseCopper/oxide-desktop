# Qt / LayerShellQt panel spike

This is a small QML layer-shell panel used to check that Qt can own a panel
surface on Oxide before the real 12k-line GTK panel is rewritten.

It needs the system Qt 6 and the `layer-shell-qt` QML plugin:

```sh
# terminal 1
OXIDE_NO_PANEL=1 target/debug/oxide-desktop

# terminal 2
export WAYLAND_DISPLAY=wayland-1
export QT_QPA_PLATFORM=wayland
export QT_WAYLAND_SHELL_INTEGRATION=layer-shell
export QT_PLUGIN_PATH=/usr/lib64/qt6/plugins
qml-qt6 -I /usr/lib64/qt6/qml Main.qml
```

`OXIDE_NO_PANEL=1` stops the compositor from spawning its GTK panel, so the
Qt surface is the only panel on the top edge.

## Result

The full-width layer surface renders correctly on Oxide's top layer.

`LayerShell.Window.exclusiveZone` is deliberately not set here. With the
current compositor layer-shell handling, setting an exclusive zone makes the
QML window fail to create while another panel already owns that edge. The real
Qt panel replaces the GTK panel, so this should be retested with the GTK panel
gone; it is the one part of the panel spike that still needs work.
