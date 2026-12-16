# Oxide Greeter

The login screen for Oxide Desktop on [greetd](https://github.com/kennylevinsen/greetd).
It is the lock screen's plate — the clock on the left, the account on the right
over the blurred wallpaper — with greetd's JSON IPC underneath instead of PAM.

- **Account and prompt.** The first human account (uid ≥ 1000) is prefilled and
  editable. Username and password can be submitted together (Enter on the
  password, or the arrow), or a username alone asks for the password next.
- **Generic auth loop.** `secret` and `visible` prompts wait for input — the
  field masks secrets and shows visible answers. `info` and `error` notices are
  shown and acknowledged with a null response, so multi-factor, fingerprint and
  multi-prompt PAM stacks work without special cases.
- **Session handoff.** On success it calls `start_session` with
  `/usr/bin/oxide-session` (override with `OXIDE_GREETER_SESSION`) and an
  environment carrying `XDG_SESSION_TYPE=wayland`, `XDG_CURRENT_DESKTOP=Oxide`,
  `XDG_SESSION_DESKTOP=oxide` and the greeter's locale/PATH. greetd starts the
  session when the greeter exits.
- **Failure is recoverable.** A wrong password cancels the failed greetd session
  and returns to the form with the username kept, so the next attempt starts a
  fresh session instead of tripping over "already being configured".
- **Power.** Restart and Shut Down sit bottom-right, ask first, and go through
  logind's D-Bus.
- **System look.** The wallpaper, fit and accent come from
  `/etc/oxide/greeter.conf` (or `OXIDE_GREETER_CONFIG`) first, then the
  checkout's `oxide-theme-qt`; the greeter runs as the unprivileged `greetd`
  user, so both files must be world-readable.

Standalone, it runs inside a kiosk compositor (`cage -s`,
[`session/greetd-config-oxide.toml`](../session/greetd-config-oxide.toml)); the
compositor-hosted greeter mode is the next slice.

```sh
# from the repository root
./oxide-greeter/oxide-greeter
```

It needs `$GREETD_SOCK` pointing at greetd's socket; without it the greeter
starts, stays on the plate, and reports that the login service cannot be
reached. Tests run offscreen:

```sh
.venv/bin/python -m pytest oxide-greeter/tests -q
```
