# Oxide Lock

The lock screen for Oxide Desktop: a full-desktop Qt (PySide6) window over the
blurred wallpaper, with two screens.

1. **The date and time.** Click anywhere or press Space to continue.
2. **The account.** The profile picture, the user name, and a password field
   with an arrow on its right. Enter or the arrow checks the password.

The two screens slide past each other on the panel's own curve (220 ms,
InOutQuad). Unlocking fades the plate out and hands the desktop back.

The black the lock arrives out of is the **compositor's**: one solid quad per
output that fades to black over 500 ms and covers the panel strip too. The
window only draws the plate and the blurred wallpaper, which fade in as that
black arrives. The compositor also covers the session if the lock process
dies, so a crash never exposes the desktop.

The password is checked against the system's PAM stack (`system-auth`), the
same one `login` uses, through `libpam.so.0` loaded at runtime with ctypes.

```sh
# from the repository root
./oxide-lock-qt/oxide-lock-qt
```
