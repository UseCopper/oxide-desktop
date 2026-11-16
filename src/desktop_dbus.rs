//! The compositor's end of the settings conversation.
//!
//! A settings app does not write the desktop's configuration behind its back.
//! It asks the session that is running to change something, over the session
//! bus, and the compositor applies it to the running outputs and writes its own
//! file. That is what makes a change live rather than "next session".
//!
//! The name is `org.oxide.Desktop`. The D-Bus method runs on a small GLib main
//! loop in its own thread; it only validates the request and hands it to the
//! compositor through a calloop channel, so a slow settings app cannot make a
//! frame wait for the bus and the compositor never touches a D-Bus socket in a
//! render pass.

use std::{
    path::PathBuf,
    sync::{Arc, Mutex},
};

use gtk4::{gio, glib, prelude::*};
use smithay::{
    desktop::Space,
    reexports::calloop::channel::Sender,
    utils::{Physical, Size},
};

use crate::{
    settings::{self, Appearance, WallpaperMode},
    shell::WindowElement,
    state::{AnvilState, Backend},
};

pub const NAME: &str = "org.oxide.Desktop";
const PATH: &str = "/org/oxide/Desktop";
const INTERFACE: &str = "org.oxide.Desktop";

/// A change the compositor has been asked to make to itself.
#[derive(Debug, Clone)]
pub enum Change {
    Accent(String),
    Wallpaper { path: PathBuf, mode: WallpaperMode },
    KeyboardLayout(String),
    Input { key: String, value: String },
    /// Idle timers: `screensaver-minutes` or `suspend-minutes`.
    Power { key: String, value: String },
    /// Put one display at `mode`, written `WxH@Hz` with `Hz` in millihertz.
    DisplayMode { output: String, mode: String },
    /// Make one display the first in the layout.
    DisplayPrimary { output: String },
}

const INTROSPECTION: &str = r#"
<node>
  <interface name="org.oxide.Desktop">
    <method name="ChangeAccent">
      <arg type="s" direction="in" name="accent"/>
      <arg type="b" direction="out" name="accepted"/>
    </method>
    <method name="ChangeWallpaper">
      <arg type="s" direction="in" name="path"/>
      <arg type="s" direction="in" name="mode"/>
      <arg type="b" direction="out" name="accepted"/>
    </method>
    <method name="ChangeKeyboardLayout">
      <arg type="s" direction="in" name="layout"/>
      <arg type="b" direction="out" name="accepted"/>
    </method>
    <method name="ChangeInputSetting">
      <arg type="s" direction="in" name="key"/>
      <arg type="s" direction="in" name="value"/>
      <arg type="b" direction="out" name="accepted"/>
    </method>
    <method name="ChangePowerSetting">
      <arg type="s" direction="in" name="key"/>
      <arg type="s" direction="in" name="value"/>
      <arg type="b" direction="out" name="accepted"/>
    </method>
    <method name="GetDisplays">
      <arg type="s" direction="out" name="displays"/>
    </method>
    <method name="ChangeDisplayMode">
      <arg type="s" direction="in" name="output"/>
      <arg type="s" direction="in" name="mode"/>
      <arg type="b" direction="out" name="accepted"/>
    </method>
    <method name="ChangePrimaryDisplay">
      <arg type="s" direction="in" name="output"/>
      <arg type="b" direction="out" name="accepted"/>
    </method>
    <method name="GetAppearance">
      <arg type="s" direction="out" name="accent"/>
      <arg type="s" direction="out" name="wallpaper"/>
      <arg type="s" direction="out" name="mode"/>
    </method>
    <signal name="AppearanceChanged">
      <arg type="s" name="accent"/>
      <arg type="s" name="wallpaper"/>
      <arg type="s" name="mode"/>
    </signal>
  </interface>
</node>
"#;

/// Offer the service on the session bus. The sender wakes the compositor.
pub fn start(
    sender: Sender<Change>,
    appearance: Appearance,
    displays: Arc<Mutex<String>>,
    media_playing: Arc<std::sync::atomic::AtomicBool>,
) {
    let state = Arc::new(Mutex::new(appearance));
    let spawned = std::thread::Builder::new()
        .name("oxide-desktop-dbus".to_string())
        .spawn(move || {
            let context = glib::MainContext::new();
            let _ = context
                .with_thread_default(|| serve(sender, state, displays, media_playing, &context));
        });
    if let Err(err) = spawned {
        tracing::warn!(%err, "desktop: could not start the settings service");
    }
}

fn serve(
    sender: Sender<Change>,
    state: Arc<Mutex<Appearance>>,
    displays: Arc<Mutex<String>>,
    media_playing: Arc<std::sync::atomic::AtomicBool>,
    context: &glib::MainContext,
) {
    let connection = match gio::bus_get_sync(gio::BusType::Session, gio::Cancellable::NONE) {
        Ok(connection) => connection,
        Err(err) => {
            tracing::warn!(%err, "desktop: no session bus; settings changes are off");
            return;
        }
    };
    let node = match gio::DBusNodeInfo::for_xml(INTROSPECTION) {
        Ok(node) => node,
        Err(err) => {
            tracing::warn!(%err, "desktop: bad settings introspection");
            return;
        }
    };
    let Some(interface) = node.lookup_interface(INTERFACE) else {
        tracing::warn!("desktop: the settings interface is missing");
        return;
    };
    let handled = state.clone();
    let displays_handled = displays.clone();
    let registration = connection
        .register_object(PATH, &interface)
        .method_call(
            move |_connection, _sender, _path, _interface, method, parameters, invocation| {
                handle(
                    &handled,
                    &displays_handled,
                    &sender,
                    method,
                    parameters,
                    invocation,
                );
            },
        )
        .build();
    if let Err(err) = registration {
        tracing::warn!(%err, "desktop: could not register the settings object");
        return;
    }

    gio::bus_own_name_on_connection(
        &connection,
        NAME,
        gio::BusNameOwnerFlags::ALLOW_REPLACEMENT,
        |_, _| tracing::info!("desktop: the settings name is ours"),
        |_, _| tracing::warn!("desktop: the settings name was lost to another owner"),
    );

    // The node owns the interface info the registration borrows, so it lives as
    // long as the loop does.
    let _node = node;

    // What is playing, for the idle timers. A player that says "Playing" over
    // MPRIS is the one thing that should keep the screen on while hands are
    // still, so the answer is polled here, away from the compositor's frames.
    let watcher_connection = connection.clone();
    let watcher_media = media_playing.clone();
    glib::timeout_add_seconds_local(2, move || {
        let playing = mpris_playing(&watcher_connection);
        watcher_media.store(playing, std::sync::atomic::Ordering::SeqCst);
        glib::ControlFlow::Continue
    });

    glib::MainLoop::new(Some(context), false).run();
}

/// Whether any media player on the bus says it is playing right now.
fn mpris_playing(connection: &gio::DBusConnection) -> bool {
    let Ok(reply) = connection.call_sync(
        Some("org.freedesktop.DBus"),
        "/org/freedesktop/DBus",
        "org.freedesktop.DBus",
        "ListNames",
        None,
        Some(glib::VariantTy::new("(as)").expect("valid")),
        gio::DBusCallFlags::NONE,
        1_000,
        gio::Cancellable::NONE,
    ) else {
        return false;
    };
    let Some((names,)) = reply.get::<(Vec<String>,)>() else {
        return false;
    };
    for name in names {
        if !name.starts_with("org.mpris.MediaPlayer2.") {
            continue;
        }
        let Ok(status) = connection.call_sync(
            Some(name.as_str()),
            "/org/mpris/MediaPlayer2",
            "org.freedesktop.DBus.Properties",
            "Get",
            Some(&(
                "org.mpris.MediaPlayer2.Player",
                "PlaybackStatus",
            )
                .to_variant()),
            Some(glib::VariantTy::new("(v)").expect("valid")),
            gio::DBusCallFlags::NONE,
            500,
            gio::Cancellable::NONE,
        ) else {
            continue;
        };
        let Some((boxed,)) = status.get::<(glib::Variant,)>() else {
            continue;
        };
        let Some((playing,)) = boxed.get::<(String,)>() else {
            continue;
        };
        if playing == "Playing" {
            return true;
        }
    }
    false
}

fn handle(
    state: &Arc<Mutex<Appearance>>,
    displays: &Arc<Mutex<String>>,
    sender: &Sender<Change>,
    method: &str,
    parameters: glib::Variant,
    invocation: gio::DBusMethodInvocation,
) {
    match method {
        "ChangeAccent" => {
            let accepted = match parameters.get::<(String,)>() {
                Some((value,)) if settings::parse_hex(&value).is_some() => {
                    if let Ok(mut current) = state.lock() {
                        current.accent = Some(value.clone());
                    }
                    let _ = sender.send(Change::Accent(value));
                    true
                }
                _ => false,
            };
            let connection = invocation.connection();
            invocation.return_value(Some(&(accepted,).to_variant()));
            if accepted {
                announce(&connection, state);
            }
        }
        "ChangeKeyboardLayout" => {
            let accepted = match parameters.get::<(String,)>() {
                Some((layout,)) if !layout.trim().is_empty() => {
                    let _ = sender.send(Change::KeyboardLayout(layout.trim().to_string()));
                    true
                }
                _ => false,
            };
            invocation.return_value(Some(&(accepted,).to_variant()));
        }
        "ChangeInputSetting" => {
            let accepted = match parameters.get::<(String, String)>() {
                Some((key, value)) if settings::input_value_is_valid(&key, &value) => {
                    let _ = sender.send(Change::Input { key, value });
                    true
                }
                _ => false,
            };
            invocation.return_value(Some(&(accepted,).to_variant()));
        }
        "ChangePowerSetting" => {
            let accepted = match parameters.get::<(String, String)>() {
                Some((key, value)) if settings::power_value_is_valid(&key, &value) => {
                    let _ = sender.send(Change::Power { key, value });
                    true
                }
                _ => false,
            };
            invocation.return_value(Some(&(accepted,).to_variant()));
        }
        "GetDisplays" => {
            let text = displays.lock().map(|text| text.clone()).unwrap_or_default();
            invocation.return_value(Some(&(text,).to_variant()));
        }
        "ChangeDisplayMode" => {
            let accepted = match parameters.get::<(String, String)>() {
                Some((output, mode)) => {
                    let _ = sender.send(Change::DisplayMode { output, mode });
                    true
                }
                _ => false,
            };
            invocation.return_value(Some(&(accepted,).to_variant()));
        }
        "ChangePrimaryDisplay" => {
            let accepted = match parameters.get::<(String,)>() {
                Some((output,)) => {
                    let _ = sender.send(Change::DisplayPrimary { output });
                    true
                }
                _ => false,
            };
            invocation.return_value(Some(&(accepted,).to_variant()));
        }
        "ChangeWallpaper" => {
            let accepted = match parameters.get::<(String, String)>() {
                Some((path, mode)) => {
                    let path = PathBuf::from(path);
                    // The settings file is line based. A path with a newline in
                    // it cannot be written without inventing a second line, so
                    // it is refused rather than silently saved as something
                    // else (or applied and then lost on restart).
                    let writable = !path.as_os_str().to_string_lossy().contains(['\n', '\r']);
                    match WallpaperMode::parse(&mode) {
                        Some(mode) if path.is_file() && writable => {
                            if let Ok(mut current) = state.lock() {
                                current.wallpaper = Some(path.clone());
                                current.mode = mode;
                            }
                            let _ = sender.send(Change::Wallpaper { path, mode });
                            true
                        }
                        _ => false,
                    }
                }
                _ => false,
            };
            let connection = invocation.connection();
            invocation.return_value(Some(&(accepted,).to_variant()));
            if accepted {
                announce(&connection, state);
            }
        }
        "GetAppearance" => {
            let (accent, wallpaper, mode) = match state.lock() {
                Ok(current) => (
                    current.accent.clone().unwrap_or_default(),
                    current
                        .wallpaper
                        .as_ref()
                        .map(|path| path.to_string_lossy().into_owned())
                        .unwrap_or_default(),
                    current.mode.as_str().to_string(),
                ),
                Err(_) => (String::new(), String::new(), WallpaperMode::Fill.as_str().to_string()),
            };
            invocation.return_value(Some(&(accent, wallpaper, mode).to_variant()));
        }
        _ => invocation.return_value(None),
    }
}

/// Tell anyone listening what the session's look is now.
fn announce(connection: &gio::DBusConnection, state: &Arc<Mutex<Appearance>>) {
    let Ok(current) = state.lock() else {
        return;
    };
    let parameters = (
        current.accent.clone().unwrap_or_default(),
        current
            .wallpaper
            .as_ref()
            .map(|path| path.to_string_lossy().into_owned())
            .unwrap_or_default(),
        current.mode.as_str().to_string(),
    )
        .to_variant();
    if let Err(err) = connection.emit_signal(None, PATH, INTERFACE, "AppearanceChanged", Some(&parameters)) {
        tracing::warn!(%err, "desktop: could not announce the appearance");
    }
}

impl<BackendData: Backend> AnvilState<BackendData> {
    /// Apply a change the settings app asked for, to the running session and
    /// then to the file.
    pub fn apply_change(&mut self, change: Change) {
        match change {
            Change::Accent(value) => {
                let Some(rgb) = settings::parse_hex(&value) else {
                    return;
                };
                settings::save_accent(&value);
                crate::shell::set_preview_color(rgb.into());
                // The panel draws its own chrome; it is the other process that
                // has to be told, and it applies the same colour to its sheet.
                if let Some(panel) = self.panel_ipc.as_mut() {
                    panel.send_message(&format!(
                        "accent\t{:.6}\t{:.6}\t{:.6}",
                        rgb.0, rgb.1, rgb.2
                    ));
                }
            }
            Change::Wallpaper { path, mode } => {
                settings::save_wallpaper(&path, mode);
                let cap = largest_output(&self.space);
                crate::background::set(path, mode, cap);
            }
            Change::KeyboardLayout(layout) => {
                settings::save_keyboard_layout(&layout);
                if let Some(keyboard) = self.seat.get_keyboard() {
                    let config = smithay::input::keyboard::XkbConfig {
                        layout: &layout,
                        ..Default::default()
                    };
                    if let Err(err) = keyboard.set_xkb_config(self, config) {
                        tracing::warn!(%err, "desktop: could not apply the keyboard layout");
                    }
                }
            }
            Change::Input { key, value } => {
                if !settings::save_input_value(&key, &value) {
                    return;
                }
                let input = settings::input();
                self.backend_data.apply_input_settings(&input);
                if let Some(keyboard) = self.seat.get_keyboard() {
                    keyboard.change_repeat_info(
                        input.effective_keyboard_rate(),
                        input.keyboard_delay as i32,
                    );
                }
            }
            Change::Power { key, value } => {
                if !settings::save_power_value(&key, &value) {
                    return;
                }
                let power = settings::power();
                self.screensaver_minutes = power.screensaver_minutes;
                self.suspend_minutes = power.suspend_minutes;
            }
            Change::DisplayMode { output, mode } => {
                if let Err(err) = self.backend_data.set_display_mode(&output, &mode) {
                    tracing::warn!(%output, %mode, %err, "could not change the display mode");
                }
                self.refresh_display_summary();
            }
            Change::DisplayPrimary { output } => {
                self.backend_data.set_primary_display(&output);
                self.refresh_display_summary();
            }
        }
    }
}

/// The biggest output, in physical pixels, which is the most any wallpaper
/// needs to be decoded to.
fn largest_output(space: &Space<WindowElement>) -> Size<i32, Physical> {
    let mut best = Size::from((0, 0));
    for output in space.outputs() {
        let Some(mode) = output.current_mode() else {
            continue;
        };
        let size = output.current_transform().transform_size(mode.size);
        if size.w as i64 * size.h as i64 > best.w as i64 * best.h as i64 {
            best = size;
        }
    }
    Size::from((best.w.max(1), best.h.max(1)))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_interface_declares_what_the_settings_app_calls() {
        let node = gio::DBusNodeInfo::for_xml(INTROSPECTION).expect("valid introspection");
        let interface = node.lookup_interface(INTERFACE).expect("the interface");
        for method in [
            "ChangeAccent",
            "ChangeWallpaper",
            "ChangeKeyboardLayout",
            "ChangeInputSetting",
            "ChangePowerSetting",
            "GetDisplays",
            "ChangeDisplayMode",
            "ChangePrimaryDisplay",
            "GetAppearance",
        ] {
            assert!(
                interface.lookup_method(method).is_some(),
                "the interface does not declare {method}"
            );
        }
        assert!(interface.lookup_signal("AppearanceChanged").is_some());
    }
}
