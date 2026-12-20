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
| `users` | `org.freedesktop.Accounts` | list, create, rename, delete accounts; passwords, account type, lock and automatic login |
| `drivers` | sysfs, `/proc/modules`, `lspci`, PackageKit | cards by their real name, kernel module, available driver versions |
| `storage` | `/proc/self/mounts`, `statvfs` | mounted filesystems, used and free space |
| `appearance` | `org.oxide.Desktop`, XDG portal | accent, wallpaper and scaling, theme for display |
| `oxide` | `~/.config/oxide-desktop/settings.conf` | reading the desktop's own settings |

The compositor owns its appearance. `appearance.set_accent` and
`set_wallpaper` do not write its file; they call `org.oxide.Desktop`, which
applies the change to the running session and writes the file itself. This is
what makes a change live instead of "next session".

`drivers` reads the card's market name from `lspci` and searches PackageKit for
the driver variants on offer. The versions menu has the installed version, the
newer and older ones, and the alternatives (the proprietary and open NVIDIA
stacks, Mesa for AMD and Intel). Installing goes through PackageKit and its
policy; nothing here calls a distribution's package manager.

`users` uses AccountsService's own methods for changes: `CreateUser`,
`DeleteUser`, `SetUserName`, `SetRealName`, `SetAccountType`, `SetLocked`,
`SetAutomaticLogin` and `SetPassword`. They are policy checked, so the first
sensitive call asks for authentication through the session's polkit agent.
`SetPassword` wants a crypt(3) hash rather than clear text; the module makes a
SHA-512 one with `openssl` and sends the clear password to it on standard
input, not in an argument list.

## Running it

The system packages are the dependency:

```sh
sudo apt install python3-gi gir1.2-gtk-4.0   # Debian/Ubuntu names
```

Then, from this directory:

```sh
python3 -m oxide_settings info
python3 -m oxide_settings gpus
python3 -m oxide_settings --json wifi list
python3 -m oxide_settings wifi connect "My Network" --password '…'
python3 -m oxide_settings users
python3 -m oxide_settings users create ada --full-name "Ada Lovelace" --admin
python3 -m oxide_settings users password ada
python3 -m oxide_settings users delete ada [--remove-files]
python3 -m oxide_settings appearance
python3 -m oxide_settings drivers
python3 -m oxide_settings storage
```

or install the console script:

```sh
pip install --user -e .
oxide-settings info
```

The GUI is a separate project in `../oxide-settings-qt`.

## The oxide-desktop contract

`oxide.settings_path()` is `$XDG_CONFIG_HOME/oxide-desktop/settings.conf`.
The file is line based, `key = value`, and writes preserve everything they do
not touch. The running compositor owns it: it serves `org.oxide.Desktop` on
the session bus (`ChangeAccent`, `ChangeWallpaper`, `GetAppearance`, and the
`AppearanceChanged` signal), applies a change to the live session and then
writes the file itself. `appearance` calls that interface rather than editing
the file behind the desktop's back, so the accent and wallpaper change
immediately instead of at the next start.

When no oxide session is running, the module still reads the file to show the
remembered values, and a change reports that it needs the desktop.

## Tests

```sh
python3 -m unittest discover -s tests
```

They cover the parts that can be dishonest if they are wrong: os-release
parsing that may or may not quote, sysfs GPU discovery, hardware presence,
interface state, `lspci` names, the settings-file round trip, SSID decoding,
and mount-table parsing with statvfs capacity maths.
