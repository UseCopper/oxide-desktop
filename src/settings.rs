//! The desktop's own settings: the accent, the wallpaper and how it is scaled.
//!
//! The compositor owns these. A settings app asks it to change one over D-Bus;
//! the compositor applies the change to the running session and writes the file
//! underneath, so the change survives a restart without the app ever having to
//! know where the file is.
//!
//! The file is `$XDG_CONFIG_HOME/oxide-desktop/settings.conf` — the same
//! directory as the panel's own `panel.conf`. It is line based, `key = value`,
//! and unknown keys are kept when one setting is written.

use std::{
    fs, io,
    path::{Path, PathBuf},
};

/// How the wallpaper is fitted to an output.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default)]
pub enum WallpaperMode {
    /// Cover: fill the output and crop the overflow. The default.
    #[default]
    Fill,
    /// Contain: the whole image, letterboxed on the colour behind it.
    Fit,
    /// The whole image, stretched to the output's shape. For a picture whose
    /// aspect is the screen's, or for someone who wants it that way.
    Stretch,
    /// No enlargement: the image at its own size, centred.
    Center,
}

/// Which edge the panel bar sits on.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default)]
pub enum PanelPosition {
    #[default]
    Top,
    Bottom,
}

impl PanelPosition {
    pub fn as_str(self) -> &'static str {
        match self {
            Self::Top => "top",
            Self::Bottom => "bottom",
        }
    }

    pub fn parse(text: &str) -> Option<Self> {
        match text.trim().to_ascii_lowercase().as_str() {
            "top" => Some(Self::Top),
            "bottom" => Some(Self::Bottom),
            _ => None,
        }
    }
}

impl WallpaperMode {
    pub fn as_str(self) -> &'static str {
        match self {
            Self::Fill => "fill",
            Self::Fit => "fit",
            Self::Stretch => "stretch",
            Self::Center => "center",
        }
    }

    /// Parse the names the app and the file use, plus the ones a person might
    /// reasonably type.
    pub fn parse(text: &str) -> Option<Self> {
        match text.trim().to_ascii_lowercase().as_str() {
            "fill" | "cover" | "zoom" => Some(Self::Fill),
            "fit" | "contain" | "scaled" => Some(Self::Fit),
            "stretch" | "stretched" => Some(Self::Stretch),
            "center" | "centre" | "centered" | "centred" => Some(Self::Center),
            _ => None,
        }
    }
}

/// The settings the desktop owns.
#[derive(Debug, Clone, PartialEq, Eq, Default)]
pub struct Appearance {
    /// `#rrggbb`, or nothing when the session's portal colour is the one in use.
    pub accent: Option<String>,
    /// A picture to draw under everything.
    pub wallpaper: Option<PathBuf>,
    pub mode: WallpaperMode,
}

/// The pointer and keyboard settings the desktop owns.
#[derive(Debug, Clone, PartialEq)]
pub struct Input {
    pub mouse_speed: f64,
    pub touchpad_speed: f64,
    pub mouse_natural_scroll: bool,
    pub touchpad_natural_scroll: bool,
    pub mouse_acceleration: bool,
    pub touchpad_tap_to_click: bool,
    pub touchpad_disable_while_typing: bool,
    pub keyboard_repeat: bool,
    pub keyboard_delay: u32,
    pub keyboard_rate: u32,
}

impl Default for Input {
    fn default() -> Self {
        Self {
            mouse_speed: 0.0,
            touchpad_speed: 0.0,
            mouse_natural_scroll: false,
            touchpad_natural_scroll: false,
            mouse_acceleration: true,
            touchpad_tap_to_click: true,
            touchpad_disable_while_typing: true,
            keyboard_repeat: true,
            keyboard_delay: 250,
            keyboard_rate: 25,
        }
    }
}

impl Input {
    /// The rate Smithay should use: zero disables repeat.
    pub fn effective_keyboard_rate(&self) -> i32 {
        if self.keyboard_repeat {
            self.keyboard_rate as i32
        } else {
            0
        }
    }
}

/// Where the file lives, if there is a home to have one in.
pub fn path() -> Option<PathBuf> {
    if let Some(dir) = std::env::var_os("XDG_CONFIG_HOME") {
        let dir = PathBuf::from(dir);
        if !dir.as_os_str().is_empty() {
            return Some(dir.join("oxide-desktop").join("settings.conf"));
        }
    }
    let home = std::env::var_os("HOME")?;
    Some(
        PathBuf::from(home)
            .join(".config")
            .join("oxide-desktop")
            .join("settings.conf"),
    )
}

/// Ask the file for the settings, falling back to the old wallpaper locations.
pub fn read() -> Appearance {
    let values = read_values();
    let accent = values
        .get("accent")
        .map(|value| value.trim().to_string())
        .filter(|value| parse_hex(value).is_some());
    let configured = values
        .get("wallpaper")
        .map(|value| PathBuf::from(value.trim()))
        .filter(|path| path.is_file());
    let mode = values
        .get("wallpaper-mode")
        .and_then(|value| WallpaperMode::parse(value))
        .unwrap_or_default();
    Appearance {
        accent,
        wallpaper: configured.or_else(legacy_wallpaper),
        mode,
    }
}

/// The keyboard layout the session should start with, if one was chosen.
pub fn keyboard_layout() -> Option<String> {
    read_values()
        .get("keyboard-layout")
        .map(|value| value.trim().to_string())
        .filter(|value| !value.is_empty())
}

/// Remember a keyboard layout for the next session.
pub fn save_keyboard_layout(layout: &str) -> bool {
    write(&[("keyboard-layout", Some(layout))])
}

/// Which edge the panel bar should sit on.
pub fn panel_position() -> PanelPosition {
    read_values()
        .get("panel-position")
        .and_then(|value| PanelPosition::parse(value))
        .unwrap_or_default()
}

/// The wallpaper locations that predate this file, kept so an existing
/// desktop does not lose its picture when it upgrades.
pub fn legacy_wallpaper() -> Option<PathBuf> {
    if let Some(explicit) = std::env::var_os("OXIDE_WALLPAPER") {
        let path = PathBuf::from(explicit);
        if path.is_file() {
            return Some(path);
        }
        tracing::warn!(?path, "OXIDE_WALLPAPER is not a file");
    }
    let config = std::env::var_os("XDG_CONFIG_HOME")
        .map(PathBuf::from)
        .filter(|dir| !dir.as_os_str().is_empty())
        .or_else(|| std::env::var_os("HOME").map(|home| PathBuf::from(home).join(".config")))?;
    let data = std::env::var_os("XDG_DATA_HOME")
        .map(PathBuf::from)
        .filter(|dir| !dir.as_os_str().is_empty())
        .or_else(|| std::env::var_os("HOME").map(|home| PathBuf::from(home).join(".local/share")));
    let mut candidates = Vec::new();
    for dir in [Some(config), data].into_iter().flatten() {
        for name in ["wallpaper", "background"] {
            for extension in ["png", "jpg", "jpeg", "webp"] {
                candidates.push(dir.join("oxide").join(format!("{name}.{extension}")));
            }
        }
    }
    candidates.into_iter().find(|path| path.is_file())
}

/// Remember a colour the app asked for. Returns whether it could be written;
/// the change still applies to the running session when it cannot.
pub fn save_accent(value: &str) -> bool {
    write(&[("accent", Some(value))])
}

/// Remember a wallpaper and its scaling.
pub fn save_wallpaper(path: &Path, mode: WallpaperMode) -> bool {
    let path = path.to_string_lossy();
    write(&[
        ("wallpaper", Some(path.as_ref())),
        ("wallpaper-mode", Some(mode.as_str())),
    ])
}

/// The pointer and keyboard settings, with defaults where a key is absent.
pub fn input() -> Input {
    let values = read_values();
    let default = Input::default();
    let speed = |key: &str, fallback: f64| {
        values
            .get(key)
            .and_then(|value| {
                value
                    .trim()
                    .parse::<f64>()
                    .ok()
                    .filter(|value| value.is_finite())
                    .map(|value| value.clamp(-1.0, 1.0))
            })
            .unwrap_or(fallback)
    };
    let flag = |key: &str, fallback: bool| {
        values
            .get(key)
            .and_then(|value| parse_bool(value))
            .unwrap_or(fallback)
    };
    let number = |key: &str, fallback: u32, low: u32, high: u32| {
        values
            .get(key)
            .and_then(|value| value.trim().parse::<u32>().ok())
            .map(|value| value.clamp(low, high))
            .unwrap_or(fallback)
    };
    Input {
        mouse_speed: speed("mouse-speed", default.mouse_speed),
        touchpad_speed: speed("touchpad-speed", default.touchpad_speed),
        mouse_natural_scroll: flag("mouse-natural-scroll", default.mouse_natural_scroll),
        touchpad_natural_scroll: flag(
            "touchpad-natural-scroll",
            default.touchpad_natural_scroll,
        ),
        mouse_acceleration: flag("mouse-acceleration", default.mouse_acceleration),
        touchpad_tap_to_click: flag("touchpad-tap-to-click", default.touchpad_tap_to_click),
        touchpad_disable_while_typing: flag(
            "touchpad-disable-while-typing",
            default.touchpad_disable_while_typing,
        ),
        keyboard_repeat: flag("keyboard-repeat", default.keyboard_repeat),
        keyboard_delay: number("keyboard-delay", default.keyboard_delay, 100, 1000),
        keyboard_rate: number("keyboard-rate", default.keyboard_rate, 1, 100),
    }
}

/// Whether a key/value pair is one the desktop's input settings understand.
pub fn input_value_is_valid(key: &str, value: &str) -> bool {
    match key {
        "mouse-speed" | "touchpad-speed" => parse_speed(value).is_some(),
        "mouse-natural-scroll"
        | "touchpad-natural-scroll"
        | "mouse-acceleration"
        | "touchpad-tap-to-click"
        | "touchpad-disable-while-typing"
        | "keyboard-repeat" => parse_bool(value).is_some(),
        "keyboard-delay" => value
            .trim()
            .parse::<u32>()
            .map(|value| (100..=1000).contains(&value))
            .unwrap_or(false),
        "keyboard-rate" => value
            .trim()
            .parse::<u32>()
            .map(|value| (1..=100).contains(&value))
            .unwrap_or(false),
        _ => false,
    }
}

/// Remember one input setting. The value has already been validated.
pub fn save_input_value(key: &str, value: &str) -> bool {
    if !input_value_is_valid(key, value) {
        return false;
    }
    write(&[(key, Some(value))])
}

fn parse_speed(value: &str) -> Option<f64> {
    let value = value
        .trim()
        .parse::<f64>()
        .ok()
        .filter(|value| value.is_finite())?;
    (-1.0..=1.0).contains(&value).then_some(value)
}

fn parse_bool(value: &str) -> Option<bool> {
    match value.trim().to_ascii_lowercase().as_str() {
        "1" | "true" | "yes" | "on" => Some(true),
        "0" | "false" | "no" | "off" => Some(false),
        _ => None,
    }
}

/// `#rrggbb` to linear-ish RGB components, which is what the renderer wants.
pub fn parse_hex(value: &str) -> Option<(f32, f32, f32)> {
    let hex = value.trim().strip_prefix('#').unwrap_or(value.trim());
    if hex.len() != 6 || !hex.bytes().all(|byte| byte.is_ascii_hexdigit()) {
        return None;
    }
    let channel = |index: usize| {
        u8::from_str_radix(&hex[index..index + 2], 16).ok().map(|byte| byte as f32 / 255.0)
    };
    Some((channel(0)?, channel(2)?, channel(4)?))
}

fn read_values() -> std::collections::HashMap<String, String> {
    let mut values = std::collections::HashMap::new();
    let Some(path) = path() else {
        return values;
    };
    let Ok(text) = fs::read_to_string(path) else {
        return values;
    };
    for line in text.lines() {
        let line = line.trim();
        if line.is_empty() || line.starts_with('#') {
            continue;
        }
        if let Some((key, value)) = line.split_once('=') {
            values.insert(key.trim().to_string(), value.trim().to_string());
        }
    }
    values
}

/// Write settings, keeping every line that is not one of the keys being set.
fn write(updates: &[(&str, Option<&str>)]) -> bool {
    let Some(path) = path() else {
        return false;
    };
    let existing = fs::read_to_string(&path).unwrap_or_default();
    let keys: Vec<&str> = updates.iter().map(|(key, _)| *key).collect();
    let mut lines: Vec<String> = existing
        .lines()
        .filter(|line| {
            let key = line.split_once('=').map(|(key, _)| key.trim());
            key.is_none_or(|key| !keys.contains(&key))
        })
        .map(str::to_string)
        .collect();
    for (key, value) in updates {
        if let Some(value) = value {
            lines.push(format!("{key} = {value}"));
        }
    }
    let body = if lines.is_empty() {
        String::new()
    } else {
        format!("{}\n", lines.join("\n"))
    };
    if let Some(parent) = path.parent()
        && let Err(err) = fs::create_dir_all(parent)
    {
        tracing::warn!(%err, "could not create the settings directory");
        return false;
    }
    match write_atomic(&path, body.as_bytes()) {
        Ok(()) => true,
        Err(err) => {
            tracing::warn!(%err, "could not write the settings file");
            false
        }
    }
}

/// Write beside the file and rename, so a crash cannot leave half a setting.
fn write_atomic(path: &Path, bytes: &[u8]) -> io::Result<()> {
    let parent = path.parent().unwrap_or_else(|| Path::new("."));
    let temporary = parent.join(format!(
        ".settings-{}-{}",
        std::process::id(),
        std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .map(|duration| duration.as_nanos())
            .unwrap_or_default()
    ));
    fs::write(&temporary, bytes)?;
    fs::rename(&temporary, path).inspect_err(|_| {
        let _ = fs::remove_file(&temporary);
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_mode_names_are_read_the_way_people_write_them() {
        assert_eq!(WallpaperMode::parse("fill"), Some(WallpaperMode::Fill));
        assert_eq!(WallpaperMode::parse("cover"), Some(WallpaperMode::Fill));
        assert_eq!(WallpaperMode::parse("FIT"), Some(WallpaperMode::Fit));
        assert_eq!(WallpaperMode::parse("centred"), Some(WallpaperMode::Center));
        assert_eq!(WallpaperMode::parse("stretch"), Some(WallpaperMode::Stretch));
        assert_eq!(WallpaperMode::parse("tile"), None);
    }

    #[test]
    fn a_colour_is_six_hex_digits_and_nothing_else() {
        assert_eq!(parse_hex("#ff8000"), Some((1.0, 128.0 / 255.0, 0.0)));
        assert_eq!(parse_hex("ff8000"), Some((1.0, 128.0 / 255.0, 0.0)));
        assert_eq!(parse_hex("#fff"), None);
        assert_eq!(parse_hex("#gggggg"), None);
        assert_eq!(parse_hex("red"), None);
    }

    #[test]
    fn every_mode_has_a_name_that_parses_back() {
        for mode in [
            WallpaperMode::Fill,
            WallpaperMode::Fit,
            WallpaperMode::Stretch,
            WallpaperMode::Center,
        ] {
            assert_eq!(WallpaperMode::parse(mode.as_str()), Some(mode));
        }
    }

    #[test]
    fn input_defaults_are_usable() {
        let input = Input::default();
        assert_eq!(input.mouse_speed, 0.0);
        assert!(input.mouse_acceleration);
        assert!(input.keyboard_repeat);
        assert_eq!(input.effective_keyboard_rate(), 25);
    }

    #[test]
    fn input_values_are_checked_before_they_are_written() {
        assert!(input_value_is_valid("mouse-speed", "0.5"));
        assert!(input_value_is_valid("mouse-speed", "-1"));
        assert!(!input_value_is_valid("mouse-speed", "2"));
        assert!(!input_value_is_valid("mouse-speed", "fast"));
        assert!(input_value_is_valid("touchpad-tap-to-click", "true"));
        assert!(!input_value_is_valid("touchpad-tap-to-click", "maybe"));
        assert!(input_value_is_valid("keyboard-delay", "250"));
        assert!(!input_value_is_valid("keyboard-delay", "10"));
        assert!(!input_value_is_valid("keyboard-rate", "0"));
        assert!(!input_value_is_valid("not-a-setting", "1"));
    }
}

/// The idle settings: when the screen blanks and when the machine suspends.
///
/// Zero means never. The screen blanking is this desktop's screensaver: the
/// outputs go black over their own fade, and any input brings them back.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Power {
    /// Minutes of inactivity before the screensaver, `0` for never.
    pub screensaver_minutes: u32,
    /// Minutes of inactivity before suspending, `0` for never.
    pub suspend_minutes: u32,
}

impl Default for Power {
    fn default() -> Self {
        Power {
            screensaver_minutes: 5,
            suspend_minutes: 0,
        }
    }
}

/// The idle settings, with defaults where a key is absent.
pub fn power() -> Power {
    let values = read_values();
    let minutes = |key: &str, fallback: u32| {
        values
            .get(key)
            .and_then(|value| value.trim().parse::<u32>().ok())
            .map(|value| value.min(24 * 60))
            .unwrap_or(fallback)
    };
    Power {
        screensaver_minutes: minutes("screensaver-minutes", Power::default().screensaver_minutes),
        suspend_minutes: minutes("suspend-minutes", Power::default().suspend_minutes),
    }
}

/// Whether a key/value pair is one the desktop's idle settings understand.
pub fn power_value_is_valid(key: &str, value: &str) -> bool {
    match key {
        "screensaver-minutes" | "suspend-minutes" => value
            .trim()
            .parse::<u32>()
            .map(|minutes| minutes <= 24 * 60)
            .unwrap_or(false),
        _ => false,
    }
}

/// Remember one idle setting. The value has already been validated.
pub fn save_power_value(key: &str, value: &str) -> bool {
    if !power_value_is_valid(key, value) {
        return false;
    }
    write(&[(key, Some(value))])
}
