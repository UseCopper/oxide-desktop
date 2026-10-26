# oxide-settings

The system side of Oxide's settings: one Python module per thing a settings
app manages, and a command line over the same functions.

This is a prototype, but it is not a mock: every read here goes to the real
service (NetworkManager, BlueZ, AccountsService, sysfs) and every write goes
through the interface that service expects. When a service is not running the
call raises `ServiceUnavailable` rather than pretending, and both the CLI and
the GUI say so.

## What is here

| Module | Talks to | Does |
|---|---|---|
| `system` | sysfs, `/etc/os-release`, `/proc` | host, OS, CPU, memory, GPUs, interfaces |
| `network` | `org.freedesktop.NetworkManager` | Wi-Fi list and connect, wired list, radio toggle |
| `bluetooth` | `org.bluez` | adapters, devices, power, discovery, pair/connect |
| `users` | `org.freedesktop.Accounts` | local accounts, avatars, account type |
| `drivers` | sysfs, `/proc/modules` | GPU driver and kernel-module state |
| `appearance` | GTK settings, XDG portal, oxide config | theme, icons, accent, wallpaper |
| `oxide` | `~/.config/oxide-desktop/settings.conf` | the contract with oxide-desktop |

`drivers` is deliberately read-only. Installing a GPU driver means PackageKit
(`org.freedesktop.PackageKit`) and firmware means fwupd; neither is wired up
yet, and shelling out to a distribution's package manager would be the wrong
shape for this app. What it does now is show what is actually loaded, which is
the part a driver page has to get right before it can offer to change it.

## Running it

The system packages are the dependency:

```sh
sudo apt install python3-gi gir1.2-gtk-4.0 gir1.2-adw-1   # Debian/Ubuntu names
```

Then, from this directory:

```sh
python3 -m oxide_settings info
python3 -m oxide_settings gpus
python3 -m oxide_settings --json wifi list
python3 -m oxide_settings wifi connect "My Network" --password '…'
python3 -m oxide_settings users
python3 -m oxide_settings appearance
python3 -m oxide_settings drivers
```

or install the console script:

```sh
pip install --user -e .
oxide-settings info
```

The GUI is a separate project in `../oxide-settings-gui`.

## The oxide-desktop contract

`oxide.settings_path()` is `$XDG_CONFIG_HOME/oxide-desktop/settings.conf`.
The file is line based, `key = value`, and writes preserve everything they do
not touch. Today the desktop does not read it yet; the accent in the running
panel still comes from the XDG portal. That file and a small
`org.oxide.Desktop1` D-Bus interface are what the desktop has to grow for the
settings app to change the running session live rather than only at the next
start. The GUI says so where it matters instead of pretending the change
already took effect.

## Tests

```sh
python3 -m unittest discover -s tests
```

They cover the parts that can be dishonest if they are wrong: os-release
parsing that may or may not quote, sysfs GPU discovery, interface state, the
settings-file round trip, and SSID decoding.
