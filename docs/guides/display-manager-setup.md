# Setting up the display manager (greetd stopgap)

The decision and the full comparison are in
[`docs/research/display-manager.md`](../research/display-manager.md). Short
version: **don't write a DM — use greetd**, boot straight into Oxide
(autologin), let the lock screen be the security boundary, and replace the
greeter with `oxide-greeter` later (Phase 2).

## What ships in this repository

| File | Installs to |
|---|---|
| `session/oxide.desktop` | `/usr/share/wayland-sessions/oxide.desktop` |
| `session/oxide-session` | `/usr/bin/oxide-session` (executable) |
| `session/greetd-config.toml` | `/etc/greetd/config.toml` (replace `<USER>`) |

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
stopgap; `oxide-greeter` replaces it in Phase 2.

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
- [ ] A broken greeter is a VT flicker loop: if the boot fails, switch to tty2
      (`Ctrl+Alt+F2`) and disable `greetd.service` to recover.

## Where the theme switches live

Settings → **Appearance** has two switches for the rest of the OS:

- **Match GTK Apps** — writes `~/.config/gtk-3.0/gtk.css` and `gtk-4.0/gtk.css`
  so GTK apps follow the accent and dark style.
- **Match Other Qt Apps** — writes `~/.config/oxide-desktop/oxide.qss` for Qt
  apps launched with `-stylesheet` (the compiled platform-theme plugin is
  Phase 2 of the roadmap).

Both default on; changing the accent rewrites them immediately.
