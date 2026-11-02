//! The session's sound effects.
//!
//! Sounds are small and the events are rare, so the panel plays them through
//! the system's existing audio tool (`pw-play`, `paplay` or `aplay`) rather
//! than growing a second audio stack in the compositor. The WAV files are
//! embedded, written once to the runtime directory and then played by a child
//! process, so a logout or a slow sound never blocks the GTK loop.
//!
//! The session-start, login, logout and shutdown cues are deliberately not
//! part of this module.

use std::{
    collections::HashMap,
    ffi::OsStr,
    path::{Path, PathBuf},
    process::{Command, Stdio},
    sync::{Mutex, Once, OnceLock},
    time::{Duration, Instant},
};

use gtk4::{gio, glib};
use gtk4::glib::prelude::ToVariant;

#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
pub enum Sound {
    Bell,
    Notify,
    BatteryLow,
    BatteryCritical,
    HardwareInsert,
    HardwareRemove,
}

impl Sound {
    fn asset(self) -> (&'static str, &'static [u8]) {
        match self {
            Self::Bell => ("bell.wav", include_bytes!("../assets/sounds/Bell.wav")),
            Self::Notify => ("notify.wav", include_bytes!("../assets/sounds/Notify.wav")),
            Self::BatteryLow => (
                "battery-low.wav",
                include_bytes!("../assets/sounds/BatteryLow.wav"),
            ),
            Self::BatteryCritical => (
                "battery-critical.wav",
                include_bytes!("../assets/sounds/BatteryCritical.wav"),
            ),
            Self::HardwareInsert => (
                "hardware-insert.wav",
                include_bytes!("../assets/sounds/HardwareInsert.wav"),
            ),
            Self::HardwareRemove => (
                "hardware-remove.wav",
                include_bytes!("../assets/sounds/HardwareRemove.wav"),
            ),
        }
    }

    fn index(self) -> usize {
        self as usize
    }

    fn minimum_gap(self) -> Duration {
        match self {
            Self::Bell => Duration::from_millis(250),
            // The notification sound is over two seconds long. A burst of
            // notifications should not turn into a burst of sound.
            Self::Notify => Duration::from_millis(2200),
            Self::HardwareInsert | Self::HardwareRemove => Duration::from_millis(600),
            _ => Duration::ZERO,
        }
    }
}

/// Play a sound, unless the same one was just played or no player is installed.
///
/// Returns whether a player was started.
pub fn play(sound: Sound) -> bool {
    let Some(player) = player() else {
        warn_once_no_player();
        return false;
    };
    let now = Instant::now();
    {
        let Ok(mut last) = LAST.lock() else {
            return false;
        };
        let index = sound.index();
        if last
            .get(index)
            .and_then(|time| *time)
            .is_some_and(|time| now.duration_since(time) < sound.minimum_gap())
        {
            return false;
        }
        if let Some(slot) = last.get_mut(index) {
            *slot = Some(now);
        }
    }

    let Some(path) = ensure_asset(sound) else {
        return false;
    };
    let mut command = Command::new(player);
    match player {
        "aplay" => {
            command.arg("-q");
        }
        _ => {}
    }
    command
        .arg(path)
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::null());
    match command.spawn() {
        Ok(mut child) => {
            // The player is its own process. Waiting for it on a thread keeps
            // it from becoming a zombie without holding the panel's loop.
            std::thread::spawn(move || {
                let _ = child.wait();
            });
            true
        }
        Err(err) => {
            tracing::warn!(%err, player, "could not start the sound player");
            false
        }
    }
}

/// Start the background sources that are not tied to a window: the battery
/// and removable hardware. Safe to call more than once.
pub fn start() {
    static STARTED: Once = Once::new();
    STARTED.call_once(|| {
        watch_power();
        watch_hardware();
    });
}

fn cache_dir() -> Option<&'static Path> {
    static CACHE: OnceLock<Option<PathBuf>> = OnceLock::new();
    CACHE
        .get_or_init(|| {
            let dir = if let Some(runtime) = std::env::var_os("XDG_RUNTIME_DIR") {
                PathBuf::from(runtime).join("oxide-sounds")
            } else {
                std::env::temp_dir().join(format!("oxide-sounds-{}", std::process::id()))
            };
            if let Err(err) = std::fs::create_dir_all(&dir) {
                tracing::warn!(%err, path = %dir.display(), "could not create the sound cache");
                return None;
            }
            #[cfg(unix)]
            {
                use std::os::unix::fs::PermissionsExt;
                let _ = std::fs::set_permissions(&dir, std::fs::Permissions::from_mode(0o700));
            }
            Some(dir)
        })
        .as_deref()
}

fn ensure_asset(sound: Sound) -> Option<PathBuf> {
    let (name, bytes) = sound.asset();
    let path = cache_dir()?.join(name);
    if path.is_file() {
        return Some(path);
    }
    let temporary = path.with_extension("wav.tmp");
    std::fs::write(&temporary, bytes).ok()?;
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        let _ = std::fs::set_permissions(&temporary, std::fs::Permissions::from_mode(0o600));
    }
    match std::fs::rename(&temporary, &path) {
        Ok(()) => Some(path),
        Err(err) => {
            let _ = std::fs::remove_file(&temporary);
            tracing::warn!(%err, path = %path.display(), "could not stage the sound file");
            None
        }
    }
}

fn player() -> Option<&'static str> {
    static PLAYER: OnceLock<Option<&'static str>> = OnceLock::new();
    *PLAYER.get_or_init(|| {
        for candidate in ["pw-play", "paplay", "aplay"] {
            if executable_in_path(candidate) {
                return Some(candidate);
            }
        }
        None
    })
}

fn executable_in_path(name: &str) -> bool {
    let Some(path) = std::env::var_os("PATH") else {
        return false;
    };
    std::env::split_paths(&path).any(|dir| {
        let candidate = dir.join(name);
        candidate.is_file()
            && candidate
                .metadata()
                .map(|meta| {
                    #[cfg(unix)]
                    {
                        use std::os::unix::fs::PermissionsExt;
                        meta.permissions().mode() & 0o111 != 0
                    }
                    #[cfg(not(unix))]
                    {
                        true
                    }
                })
                .unwrap_or(false)
    })
}

fn warn_once_no_player() {
    static WARNED: Once = Once::new();
    WARNED.call_once(|| {
        tracing::warn!("no sound player found (tried pw-play, paplay and aplay)");
    });
}

/// Watch the aggregate UPower device and warn at 20% and 5% on battery.
fn watch_power() {
    let spawned = std::thread::Builder::new()
        .name("oxide-sound-power".to_string())
        .spawn(|| {
            let Ok(connection) = gio::bus_get_sync(gio::BusType::System, gio::Cancellable::NONE)
            else {
                tracing::debug!("upower: no system bus; battery sounds are off");
                return;
            };
            let mut level = 0u8;
            let mut logged = false;
            loop {
                match battery_status(&connection) {
                    Some((present, state, percentage, warning)) => {
                        let discharging = present && (state == 2 || state == 3 || state == 6);
                        // UPower's own warning thresholds are respected when it
                        // supplies them; the percentages are a fallback for
                        // services that leave WarningLevel unset.
                        let level_now = if !discharging {
                            0
                        } else if warning >= 4 || percentage <= 5.0 {
                            2
                        } else if warning >= 3 || percentage <= 20.0 {
                            1
                        } else {
                            0
                        };
                        if level_now > level {
                            let sound = if level_now >= 2 {
                                Sound::BatteryCritical
                            } else {
                                Sound::BatteryLow
                            };
                            play(sound);
                        }
                        level = level_now;
                    }
                    None => {
                        if !logged {
                            tracing::debug!("upower: no display battery; battery sounds are off");
                            logged = true;
                        }
                    }
                }
                std::thread::sleep(Duration::from_secs(30));
            }
        });
    if let Err(err) = spawned {
        tracing::warn!(%err, "could not start the battery monitor");
    }
}

fn battery_status(connection: &gio::DBusConnection) -> Option<(bool, u32, f64, u32)> {
    let reply = connection
        .call_sync(
            Some("org.freedesktop.UPower"),
            "/org/freedesktop/UPower/devices/DisplayDevice",
            "org.freedesktop.DBus.Properties",
            "GetAll",
            Some(&("org.freedesktop.UPower.Device",).to_variant()),
            Some(glib::VariantTy::new("(a{sv})").ok()?),
            gio::DBusCallFlags::NONE,
            2000,
            gio::Cancellable::NONE,
        )
        .ok()?;
    let (properties,): (HashMap<String, glib::Variant>,) = reply.get()?;
    let present = properties
        .get("IsPresent")
        .and_then(|value| value.get::<bool>())
        .unwrap_or(false);
    let state = properties
        .get("State")
        .and_then(|value| value.get::<u32>())
        .unwrap_or(0);
    let percentage = properties
        .get("Percentage")
        .and_then(|value| value.get::<f64>())
        .unwrap_or(100.0);
    let warning = properties
        .get("WarningLevel")
        .and_then(|value| value.get::<u32>())
        .unwrap_or(0);
    Some((present, state, percentage, warning))
}

/// Watch udev for USB devices being plugged in and taken out.
fn watch_hardware() {
    let spawned = std::thread::Builder::new()
        .name("oxide-sound-hardware".to_string())
        .spawn(|| {
            let monitor = udev::MonitorBuilder::new()
                .and_then(|builder| builder.match_subsystem_devtype("usb", "usb_device"))
                .and_then(|builder| builder.listen());
            let monitor = match monitor {
                Ok(monitor) => monitor,
                Err(err) => {
                    tracing::warn!(%err, "could not monitor hardware for sounds");
                    return;
                }
            };
            for event in monitor.iter() {
                let sound = match event.event_type() {
                    udev::EventType::Add => Sound::HardwareInsert,
                    udev::EventType::Remove => Sound::HardwareRemove,
                    _ => continue,
                };
                let device = event.device();
                // A USB device produces several events (interfaces, endpoints);
                // the one the person plugged in is the `usb_device`.
                if device.devtype() != Some(OsStr::new("usb_device")) {
                    continue;
                }
                play(sound);
            }
        });
    if let Err(err) = spawned {
        tracing::warn!(%err, "could not start the hardware monitor");
    }
}

static LAST: Mutex<[Option<Instant>; 6]> = Mutex::new([None; 6]);

#[cfg(test)]
mod tests {
    use super::*;

    const PLAYED: [Sound; 6] = [
        Sound::Bell,
        Sound::Notify,
        Sound::BatteryLow,
        Sound::BatteryCritical,
        Sound::HardwareInsert,
        Sound::HardwareRemove,
    ];

    #[test]
    fn every_played_sound_is_a_wav() {
        let mut names = std::collections::HashSet::new();
        for sound in PLAYED {
            let (name, bytes) = sound.asset();
            assert!(names.insert(name), "two sounds share the name {name}");
            assert!(bytes.starts_with(b"RIFF"), "{name} is not RIFF");
            assert!(
                bytes.get(8..12) == Some(b"WAVE".as_slice()),
                "{name} is not WAVE"
            );
        }
    }

}
