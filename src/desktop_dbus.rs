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
    collections::HashMap,
    path::PathBuf,
    sync::{
        Arc, Mutex,
        atomic::{AtomicU32, AtomicUsize, Ordering},
    },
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

/// The name media players use to ask the desktop not to blank.
///
/// This is the interface a screensaver service provides on every freedesktop
/// desktop. Players that support idle-inhibit use the Wayland protocol, but the
/// ones that do not — Firefox among them — call this over D-Bus instead of
/// leaving the compositor to guess from their window contents.
pub const SCREENSAVER_NAME: &str = "org.freedesktop.ScreenSaver";

/// Both spellings are in the wild: the screensaver historically exported
/// `/ScreenSaver`, while Chromium and `xdg-desktop-portal-gtk` ask
/// `/org/freedesktop/ScreenSaver`. A service that exports only one of them
/// misses half the players.
const SCREENSAVER_PATHS: [&str; 2] = ["/ScreenSaver", "/org/freedesktop/ScreenSaver"];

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
    /// A client asked the screensaver to count it as user activity.
    Activity,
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

/// The screensaver interface players call to say "I am playing something".
///
/// `Inhibit` and `UnInhibit` are the pair Firefox, Chromium and the Inhibit
/// portal use. The rest is the rest of the historical interface: apps call
/// `SimulateUserActivity` to reset the idle timer, and a few read the state
/// back. Keeping the whole surface means a player cannot be told the
/// screensaver does not exist just because it asked a question first.
const SCREENSAVER_INTROSPECTION: &str = r#"
<node>
  <interface name="org.freedesktop.ScreenSaver">
    <method name="Inhibit">
      <arg type="s" direction="in" name="application_name"/>
      <arg type="s" direction="in" name="reason"/>
      <arg type="u" direction="out" name="cookie"/>
    </method>
    <method name="UnInhibit">
      <arg type="u" direction="in" name="cookie"/>
    </method>
    <method name="Throttle">
      <arg type="s" direction="in" name="application_name"/>
      <arg type="s" direction="in" name="reason"/>
      <arg type="u" direction="out" name="cookie"/>
    </method>
    <method name="UnThrottle">
      <arg type="u" direction="in" name="cookie"/>
    </method>
    <method name="SimulateUserActivity"/>
    <method name="GetActive">
      <arg type="b" direction="out" name="active"/>
    </method>
    <method name="SetActive">
      <arg type="b" direction="in" name="active"/>
      <arg type="b" direction="out" name="ok"/>
    </method>
    <method name="GetActiveTime">
      <arg type="u" direction="out" name="seconds"/>
    </method>
    <method name="GetSessionIdleTime">
      <arg type="u" direction="out" name="seconds"/>
    </method>
    <method name="Lock"/>
    <signal name="ActiveChanged">
      <arg type="b" name="active"/>
    </signal>
  </interface>
</node>
"#;

/// The idle inhibitors clients have asked the screensaver for.
///
/// A cookie belongs to the bus name that asked for it: an old inhibitor cannot
/// be cancelled by a different client, and a client that disconnects takes its
/// inhibitors with it instead of keeping the screen on forever.
#[derive(Debug)]
pub struct Inhibits {
    inner: Mutex<InhibitsInner>,
    active: AtomicUsize,
    next_cookie: AtomicU32,
}

#[derive(Debug, Default)]
struct InhibitsInner {
    /// Cookie → the unique bus name that asked for it.
    cookies: HashMap<u32, String>,
}

impl Inhibits {
    pub fn new() -> Self {
        Self {
            inner: Mutex::new(InhibitsInner::default()),
            active: AtomicUsize::new(0),
            next_cookie: AtomicU32::new(1),
        }
    }

    /// How many inhibitors are alive. The compositor reads this per frame, so
    /// it is a counter rather than a lock around the map.
    pub fn active(&self) -> usize {
        self.active.load(Ordering::SeqCst)
    }

    fn add(&self, owner: &str) -> u32 {
        let cookie = self.next_cookie.fetch_add(1, Ordering::Relaxed);
        let cookie = if cookie == 0 { 1 } else { cookie };
        let mut inner = self.lock();
        inner.cookies.insert(cookie, owner.to_string());
        self.active.store(inner.cookies.len(), Ordering::SeqCst);
        cookie
    }

    fn remove(&self, cookie: u32, owner: &str) {
        let mut inner = self.lock();
        if inner
            .cookies
            .get(&cookie)
            .is_some_and(|holder| holder == owner)
        {
            inner.cookies.remove(&cookie);
            self.active.store(inner.cookies.len(), Ordering::SeqCst);
        }
    }

    /// Drop every inhibitor a bus name holds, which is what a disconnect means.
    fn release(&self, owner: &str) {
        let mut inner = self.lock();
        inner.cookies.retain(|_, holder| holder != owner);
        self.active.store(inner.cookies.len(), Ordering::SeqCst);
    }

    fn lock(&self) -> std::sync::MutexGuard<'_, InhibitsInner> {
        self.inner.lock().unwrap_or_else(|poisoned| poisoned.into_inner())
    }
}

/// Offer the service on the session bus. The sender wakes the compositor.
pub fn start(
    sender: Sender<Change>,
    appearance: Appearance,
    displays: Arc<Mutex<String>>,
    media_playing: Arc<std::sync::atomic::AtomicBool>,
    inhibits: Arc<Inhibits>,
) {
    let state = Arc::new(Mutex::new(appearance));
    let spawned = std::thread::Builder::new()
        .name("oxide-desktop-dbus".to_string())
        .spawn(move || {
            let context = glib::MainContext::new();
            let _ = context.with_thread_default(|| {
                serve(sender, state, displays, media_playing, inhibits, &context)
            });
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
    inhibits: Arc<Inhibits>,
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
    let settings_sender = sender.clone();
    let registration = connection
        .register_object(PATH, &interface)
        .method_call(
            move |_connection, _sender, _path, _interface, method, parameters, invocation| {
                handle(
                    &handled,
                    &displays_handled,
                    &settings_sender,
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

    // The screensaver interface. Players that do not use idle-inhibit say "I am
    // playing a video" here, and say it again when they stop; the compositor
    // treats their inhibitor as activity rather than guessing from how busy a
    // window looks. Firefox calls this directly.
    let screen_saver_node = match gio::DBusNodeInfo::for_xml(SCREENSAVER_INTROSPECTION) {
        Ok(node) => node,
        Err(err) => {
            tracing::warn!(%err, "desktop: bad screensaver introspection");
            return;
        }
    };
    let Some(screen_saver_interface) = screen_saver_node.lookup_interface(SCREENSAVER_NAME)
    else {
        tracing::warn!("desktop: the screensaver interface is missing");
        return;
    };
    for path in SCREENSAVER_PATHS {
        let inhibited = inhibits.clone();
        let activity = sender.clone();
        if let Err(err) = connection
            .register_object(path, &screen_saver_interface)
            .method_call(
                move |_connection, owner, _path, _interface, method, parameters, invocation| {
                    screen_saver_call(&inhibited, &activity, owner, method, parameters, invocation);
                },
            )
            .build()
        {
            tracing::warn!(%err, %path, "desktop: could not register the screensaver object");
        }
    }

    // Whether the name is ours decides nothing in this process, but it is worth
    // saying in the log: when another desktop's screensaver owns it, players'
    // inhibitors are delivered there instead, which is what happens when Oxide
    // runs nested inside a full session.
    gio::bus_own_name_on_connection(
        &connection,
        SCREENSAVER_NAME,
        gio::BusNameOwnerFlags::NONE,
        |_, _| tracing::info!("desktop: the screensaver name is ours"),
        |_, _| tracing::debug!("desktop: the screensaver name belongs to another service"),
    );

    // A client that disconnects without UnInhibit must not keep the screen on
    // forever: its cookies belong to its unique bus name, which is what
    // disappears from `NameOwnerChanged`.
    let released = inhibits.clone();
    let _name_owner_subscription = connection.subscribe_to_signal(
        Some("org.freedesktop.DBus"),
        Some("org.freedesktop.DBus"),
        Some("NameOwnerChanged"),
        Some("/org/freedesktop/DBus"),
        None,
        gio::DBusSignalFlags::NONE,
        move |signal| {
            if let Some((_, old_owner, _)) = signal.parameters.get::<(String, String, String)>()
                && !old_owner.is_empty()
            {
                released.release(&old_owner);
            }
        },
    );

    // The nodes own the interface info the registrations borrow, so they live
    // as long as the loop does.
    let _node = node;
    let _screen_saver_node = screen_saver_node;

    // What is playing, for the idle timers. A player that says "Playing" over
    // MPRIS is one thing that should keep the screen on while hands are still,
    // so the answer is polled here, away from the compositor's frames.
    let watcher_connection = connection.clone();
    let watcher_media = media_playing.clone();
    // Attach to the context this thread actually runs, not the process-wide
    // default one: `timeout_add_seconds_local` uses the global default context,
    // which nobody iterates here, so the poll would never fire.
    let poll = glib::source::timeout_source_new_seconds(
        2,
        Some("oxide-desktop-media-poll"),
        glib::Priority::DEFAULT,
        move || {
            watcher_media.store(mpris_playing(&watcher_connection), Ordering::SeqCst);
            glib::ControlFlow::Continue
        },
    );
    poll.attach(Some(context));

    glib::MainLoop::new(Some(context), false).run();
}

/// Answer a call on the screensaver interface.
///
/// `Inhibit` is the one that matters: while at least one is alive the screen is
/// being watched, and the idle clock is refreshed. The remaining calls are the
/// rest of the convention, answered so a player does not decide the service is
/// broken halfway through.
fn screen_saver_call(
    inhibits: &Inhibits,
    activity: &Sender<Change>,
    owner: Option<&str>,
    method: &str,
    parameters: glib::Variant,
    invocation: gio::DBusMethodInvocation,
) {
    let owner = owner.unwrap_or_default();
    match method {
        "Inhibit" | "Throttle" => {
            let cookie = inhibits.add(owner);
            if let Some((app, reason)) = parameters.get::<(String, String)>() {
                tracing::info!(app, reason, cookie, "desktop: screen blanking inhibited");
            }
            invocation.return_value(Some(&(cookie,).to_variant()));
        }
        "UnInhibit" | "UnThrottle" => {
            if let Some((cookie,)) = parameters.get::<(u32,)>() {
                inhibits.remove(cookie, owner);
                tracing::info!(cookie, "desktop: screen blanking inhibitor released");
            }
            invocation.return_value(None);
        }
        "SimulateUserActivity" => {
            let _ = activity.send(Change::Activity);
            invocation.return_value(None);
        }
        "SetActive" => invocation.return_value(Some(&false.to_variant())),
        "GetActive" => invocation.return_value(Some(&false.to_variant())),
        "GetActiveTime" | "GetSessionIdleTime" => {
            invocation.return_value(Some(&0u32.to_variant()));
        }
        "Lock" => invocation.return_value(None),
        _ => invocation.return_value(None),
    }
}

/// Whether a player's `org.mpris.MediaPlayer2.Player` properties say playing.
fn playing(properties: &std::collections::HashMap<String, glib::Variant>) -> bool {
    properties
        .get("PlaybackStatus")
        .and_then(|value| value.get::<String>())
        .is_some_and(|status| status == "Playing")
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
        // `GetAll` hands back `a{sv}` directly, so the strings inside are
        // plain variants instead of a variant wrapped in a tuple. Asking for
        // `PlaybackStatus` with `Properties.Get` and then reading the reply as
        // `(String,)` never matched the string inside, so every player looked
        // stopped and the screen blanked during playback.
        let Ok(status) = connection.call_sync(
            Some(name.as_str()),
            "/org/mpris/MediaPlayer2",
            "org.freedesktop.DBus.Properties",
            "GetAll",
            Some(&("org.mpris.MediaPlayer2.Player",).to_variant()),
            Some(glib::VariantTy::new("(a{sv})").expect("valid")),
            gio::DBusCallFlags::NONE,
            500,
            gio::Cancellable::NONE,
        ) else {
            continue;
        };
        let Some((properties,)) = status
            .get::<(std::collections::HashMap<String, glib::Variant>,)>()
        else {
            continue;
        };
        if playing(&properties) {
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
            Change::Activity => {
                let now = std::time::Instant::now();
                self.last_activity = now;
                self.idle_suspended = false;
                if let Some(screensaver) = self.screensaver.as_mut() {
                    screensaver.wake(now);
                }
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

    #[test]
    fn an_mpris_property_sheet_says_when_it_is_playing() {
        let mut properties = std::collections::HashMap::new();
        properties.insert("PlaybackStatus".to_string(), "Playing".to_variant());
        assert!(playing(&properties));

        properties.insert("PlaybackStatus".to_string(), "Paused".to_variant());
        assert!(!playing(&properties));

        properties.clear();
        assert!(!playing(&properties));
    }

    #[test]
    fn a_screensaver_inhibitor_belongs_to_the_client_that_asked() {
        let inhibits = Inhibits::new();
        let first = inhibits.add(":1.10");
        let second = inhibits.add(":1.20");
        assert_eq!(inhibits.active(), 2);
        assert_ne!(first, second);

        // Another client cannot release a cookie it does not own.
        inhibits.remove(first, ":1.20");
        assert_eq!(inhibits.active(), 2);

        inhibits.remove(first, ":1.10");
        assert_eq!(inhibits.active(), 1);

        // A disconnect releases every inhibitor that client held, and nothing
        // belonging to anyone else.
        let third = inhibits.add(":1.30");
        inhibits.release(":1.20");
        assert_eq!(inhibits.active(), 1);
        inhibits.remove(third, ":1.30");
        assert_eq!(inhibits.active(), 0);
    }
}
