# Oxide Lock

The lock screen for Oxide Desktop: a full-output Qt (PySide6) window with the
time, a password field, and nothing else. It is a sibling of the panel, started
by the compositor, and it never closes on its own - only a successful PAM
authentication ends it.

The arrival is in two steps: the desktop fades to black over 500 ms, then the
lock plate fades out of the black over another 500 ms. Unlocking fades the
plate out and the desktop back in.

```sh
# from the repository root
./oxide-lock-qt/oxide-lock-qt
```

The password is checked against the system's PAM stack (`system-auth`), the
same one `login` uses, through `libpam.so.0` loaded at runtime with ctypes.
