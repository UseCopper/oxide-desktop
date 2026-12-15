# Research: the display manager for copperOS

Verdict up front: **don't write a display manager — write a greeter, on
greetd.** greetd already owns everything hard (PAM session lifecycle, logind,
VT allocation, respawn); our greeter is a client. This is also the COSMIC and
Otto shape, and both are the closest precedents to Oxide's architecture.

## The options

| | SDDM + QML theme | greetd + gtkgreet (stopgap) | greetd + oxide-greeter (target) | own oxide-dm |
|---|---|---|---|---|
| Fedora packaging | `sddm` + wayland subpackages | `greetd`, `gtkgreet`, `cage` all packaged | greetd + our package | nothing off the shelf |
| Weight | heavy (Qt6 + KF6 + Weston/KWin for the Wayland greeter) | ~1.3 MB + a tiny kiosk compositor | + PySide6 we already ship | heavy to build |
| Oxide look | poor — a second QML styling stack | poor (CSS can approximate) | **perfect** (same QWidgets + `oxide-theme-qt`) | perfect but irrelevant |
| Wayland greeter | experimental; X11 is the default path | cage kiosk | our own compositor in greeter mode | our own |
| Multi-seat | mature (X11) | seat0 only | seat0 only | would need full logind work |
| Effort | medium | **config only** | medium (~100-line IPC client + UI reuse) | **large** (weeks–months) |

Also-rans: ReGreet and qtgreet are not in Fedora; cosmic-greeter is packaged
but drags libcosmic and its own daemon; KDE's Plasma Login Manager is the
cautionary tale — they forked SDDM and dropped arbitrary themes.

## greetd, the parts that matter

- greetd (root) knows nothing about graphics. It spawns a session worker that
  owns the PAM conversation (service `greetd`; the greeter's own session uses
  `greetd-greeter`, `pam_systemd` class=greeter). **Keep Fedora's shipped PAM
  files** — don't paste other distros' examples.
- The greeter gets `$GREETD_SOCK` and speaks length-prefixed JSON:
  `create_session{username}` → a loop of `auth_message` (`secret`/`visible`/
  `info`/`error`) ⇄ `post_auth_message_response` → `start_session{cmd, env}` →
  the greeter exits and greetd starts the session. `cancel_session` aborts.
  **The session env must go in `start_session`** — it is applied before
  `pam_open_session`, the only correct place for
  `XDG_SESSION_TYPE=wayland`; a wrapper script is too late.
- greetd relaunches the greeter whenever no session is running — a broken
  greeter is a VT flicker loop, so: test in a VM, keep tty2 getty as the
  escape hatch, develop against Fedora's `greetd-fakegreet`.
- `initial_session` = autologin, once per boot. After logout you get the
  greeter, not a re-login — exactly the XP behaviour. It skips the PAM auth
  stack (no keyring auto-unlock); the installer should turn it off for
  multi-user machines.

## The phased path

**Phase 0 — session plumbing (needed by every option).**
`/usr/share/wayland-sessions/oxide.desktop` with `Exec=/usr/bin/oxide-session`;
the wrapper exports `XDG_SESSION_TYPE=wayland`,
`XDG_CURRENT_DESKTOP=Oxide`, imports the env into the systemd user session,
then execs the compositor. This also makes Oxide appear in any DM.

**Phase 1 — stopgap (config only).** `dnf install greetd gtkgreet cage`;
`/etc/greetd/config.toml`:
```toml
[terminal]
vt = 7
[default_session]
command = "cage -s -- gtkgreet -c /usr/bin/oxide-session"
user = "greetd"
[initial_session]
command = "/usr/bin/oxide-session"
user = "<the user>"
```
Boot → desktop. Idle → the existing lock screen. Logout → gtkgreet. Accepted
cost: an ugly GTK greeter and a tty-ish session type recorded by the stopgap.

**Phase 2 — target: `oxide-greeter`, hosted by Oxide itself.**
```
greetd (root) ──PAM──► session worker ──► oxide session (real user)
     │ $GREETD_SOCK (JSON IPC)
     └► oxide --greeter-mode (as the greetd user, VT7, seat0)
            └► spawns + supervises oxide-greeter (PySide6)
                   ├ UI: the lock screen's widgets + oxide-theme-qt
                   ├ IPC: create_session → auth loop → start_session → exit
                   └ start_session env: XDG_SESSION_TYPE=wayland, …
        greeter exits ─► host compositor exits ─► greetd starts the session
```
- **Reuse the lock screen's UI, not its PAM.** In greeter mode greetd owns
  PAM; the greeter only forwards prompts over IPC (COSMIC splits
  greeter/locker exactly this way). Branch on `$GREETD_SOCK`.
- **Design the auth loop generically** — `secret`, `visible`, `info`,
  `error` — not "one password field". That generality is the point of the
  protocol (fingerprint etc. come free later).
- **Greeter-mode compositor config is system-only** (`/etc/oxide/greeter.conf`:
  outputs, scale, xkb, cursor, idle blanking) because the greeter user cannot
  read homes. Spawn exactly one client; exit when it exits. A plain
  fullscreen xdg-shell client — no layer-shell — keeps it working under cage
  during development too.
- Power buttons via logind D-Bus; username prefilled from `getent`
  (UID ≥ 1000); system wallpaper + theme; per-user avatar/wallpaper at the
  greeter needs a small privileged helper — defer.

**Phase 3 — own daemon:** only if true multi-seat ever matters. Study
`atrium` rather than starting from zero.

## Gotchas checklist

greeter + host run as the unprivileged `greetd` user → everything they touch
must be world-readable under `/etc` or `/usr/share` (also: SELinux
`restorecon` for hand-copied binaries); crash loops → VM-test first, keep
`cage -s` VT switching and tty2; keyboard layout at the greeter is the host
compositor's config, not the greeter's; HiDPI via the greeter-mode config;
`initial_session` skips PAM auth — document it; don't use `dbus-run-session`
in `Exec=` (systemd user-session socket activation instead); blank the
outputs at an idle greeter from the compositor side.
