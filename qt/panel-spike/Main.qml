import org.kde.layershell 1.0 as LayerShell
import QtQuick

// LayerShellQt spike for Oxide's panel.
//
// Run against a nested compositor:
//   OXIDE_NO_PANEL=1 target/debug/oxide-desktop &
//   WAYLAND_DISPLAY=wayland-1 QT_QPA_PLATFORM=wayland \
//   QT_WAYLAND_SHELL_INTEGRATION=layer-shell \
//   QT_PLUGIN_PATH=/usr/lib64/qt6/plugins \
//   qml-qt6 -I /usr/lib64/qt6/qml Main.qml
//
// The full-width layer surface renders correctly. `exclusiveZone` is left out
// for now: LayerShellQt's exclusive-zone request currently makes the QML
// window fail to create when the compositor already has a panel on that edge.
// The real Qt panel replaces the GTK panel, so that needs to be tested with
// Oxide's layer-shell handling once the panel is actually swapped out.
Item {
    Window {
        id: panel
        visible: true
        width: 1280
        height: 36
        color: "#1c1c1c"

        LayerShell.Window.anchors: LayerShell.Window.AnchorTop
            | LayerShell.Window.AnchorLeft
            | LayerShell.Window.AnchorRight
        LayerShell.Window.scope: "oxide-panel-spike"
        LayerShell.Window.layer: LayerShell.Window.LayerTop

        Row {
            anchors.left: parent.left
            anchors.leftMargin: 12
            anchors.verticalCenter: parent.verticalCenter
            spacing: 12

            Text {
                text: "Oxide"
                color: "#f0f0f0"
                font.pixelSize: 14
                font.bold: true
            }
            Text {
                text: "Qt panel spike"
                color: "#a0a0a0"
                font.pixelSize: 12
            }
        }

        Text {
            anchors.right: parent.right
            anchors.rightMargin: 12
            anchors.verticalCenter: parent.verticalCenter
            text: Qt.formatDateTime(new Date(), "ddd HH:mm")
            color: "#f0f0f0"
            font.pixelSize: 12
        }
    }
}
