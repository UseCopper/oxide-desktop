# Setting up the display manager (greetd)

The decision and the full comparison are in
[`docs/research/display-manager.md`](../research/display-manager.md). Short
version: **don't write a DM — use greetd**, boot straight into Oxide
(autologin), let the lock screen be the security boundary, and use
`oxide-greeter` for the login screen after logout.

## What ships in this repository

| File | Installs to |
|---|---|
| `session/oxide.desktop` | `/usr/share/wayland-sessions/oxide.desktop` |
| `session/oxide-session` | `/usr/bin/oxide-session` (executable) |
| `session/greetd-config.toml` | `/etc/greetd/config.toml` (gtkgreet stopgap; replace `<USER>`) |
| `session/greetd-config-oxide.toml` | `/etc/greetd/config.toml` (oxide-greeter under cage; replace `<PATH>` and `<USER>`) |
| `session/greeter.conf` | `/etc/oxide/greeter.conf` (system-only greeter wallpaper/accent) |

`oxide-session` is where the session environment is set (`XDG_SESSION_TYPE=wayland`,
`XDG_CURRENT_DESKTOP=Oxide`, …) before the compositor starts, and where the
compositor is looked up (`/usr/bin/oxide-desktop`, `$OXIDE_DESKTOP`, or `PATH`).

## Stopgap setup (Fedora)

```sh
sudo dnf install greetd gtkgreet cage
sudo install -Dm755 session/oxide-session /usr/bin/oxide-session
sudo install -Dm644 session/oxide.desktop /usr/share/wayland-sessions/oxide.desktop
sudo install -Dm644 session/greetd-config.toml /etc/greetd/config.toml
# edit /etc/greetd/config.toml: replace <USER> in [initial_session]
sudo systemctl disable --now gdm sddm plasmalogin 2>/dev/null || true
sudo systemctl enable --now greetd.service
```

Boot behaviour: autologin → Oxide desktop; idle → lock screen; logout →
gtkgreet offering "Oxide". The ugly GTK greeter is the accepted cost of the
stopgap.

## oxide-greeter under cage

`oxide-greeter/` is the same plate as the lock screen, speaking greetd's JSON
IPC (generic `secret`/`visible`/`info`/`error` auth loop, session handoff with
the Wayland environment, cancel-and-retry after a wrong password, and logind
power buttons). Until the compositor's greeter mode lands, cage hosts it as a
plain fullscreen Wayland client:

```sh
sudo dnf install greetd cage
sudo install -Dm755 session/oxide-session /usr/bin/oxide-session
sudo install -Dm644 session/oxide.desktop /usr/share/wayland-sessions/oxide.desktop
sudo install -Dm644 session/greetd-config-oxide.toml /etc/greetd/config.toml
# edit /etc/greetd/config.toml: replace <PATH> and <USER>
sudo install -Dm644 session/greeter.conf /etc/oxide/greeter.conf
```

The greeter runs as the unprivileged `greetd` account, which must be able to
read the checkout (or installed prefix), its Python/virtualenv, PySide6 and
`/etc/oxide/greeter.conf`. In development from a checkout, put it somewhere
world-readable (or run the stopgap until you have a packaged install).

What the greeter resolves by itself:

- `$GREETD_SOCK` — greetd's IPC socket, set by greetd for the greeter process.
- `/etc/oxide/greeter.conf` (or `$OXIDE_GREETER_CONFIG`) — optional
  `wallpaper`, `wallpaper-mode` and `accent` for the plate, since `greetd`
  cannot read a user's settings. Fallback is the greeter user's own config if
  one exists.
- The session command — `/usr/bin/oxide-session`, or
  `$OXIDE_GREETER_SESSION` for development. `start_session` passes the env
  `XDG_SESSION_TYPE=wayland`, `XDG_CURRENT_DESKTOP=Oxide`,
  `XDG_SESSION_DESKTOP=oxide` and the greeter's locale/PATH.

## VM checklist (do this in a VM, not on the dev machine)

- [ ] `getent passwd greetd` shows the greeter account (Fedora ships `greetd`).
- [ ] Keep a getty on tty2 enabled and `cage -s` VT switching working — the
      escape hatch from a broken greeter.
- [ ] `/usr/lib/pam.d/greetd` and `greetd-greeter` are Fedora's; do not
      overwrite them with examples from other distros.
- [ ] Session env: `systemctl show-environment | grep XDG_SESSION_TYPE` inside
      the desktop reads `wayland`.
- [ ] Log out lands on the greeter; logging back in returns to the desktop
      (the lock screen still guards idle).
- [ ] With oxide-greeter: a wrong password says so, keeps the username, and
      the next attempt still reaches the password prompt (the failed greetd
      session was cancelled).
- [ ] With oxide-greeter: information PAM notices advance on their own; a
      visible prompt shows what is typed and a secret prompt masks it.
- [ ] With oxide-greeter: Restart and Shut Down ask first and go through
      logind; a refused call leaves the greeter usable with a plain message.
- [ ] A broken greeter is a VT flicker loop: if the boot fails, switch to tty2
      (`Ctrl+Alt+F2`) and disable `greetd.service` to recover.

## Where the theme switch lives

Settings → **Appearance** has one switch for the rest of the OS:

- **Match Other Qt Apps** — writes `~/.config/oxide-desktop/oxide.qss` for Qt
  apps launched with `-stylesheet` (the compiled platform-theme plugin is
  Phase 2 of the roadmap).

It defaults on; changing the accent rewrites it immediately. GTK theming was
removed — GTK apps are not reliably themable through `gtk.css` — and any old
generated `~/.config/gtk-3.0/gtk.css` / `gtk-4.0/gtk.css` is deleted.
