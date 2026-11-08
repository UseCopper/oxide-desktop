//! Desktop notifications: the `org.freedesktop.Notifications` service and the
//! cards it puts on screen.
//!
//! The panel is the desktop's UI process, so it is the one that owns the name
//! and draws the notifications. Every toolkit already speaks this interface, so
//! what is here is not a protocol of our own: it is the standard one, and the
//! part of it that can be shown is implemented — text with Pango markup, the
//! app's icon, actions, and timeouts.
//!
//! The cards are ordinary GTK widgets on a layer surface of their own, anchored
//! under the bar. That keeps them out of the panel's own surface, which is a
//! fixed-height strip, and means the stack can grow and shrink without moving
//! the bar.

use std::{
    cell::{Cell, RefCell},
    collections::HashMap,
    path::Path,
    rc::{Rc, Weak},
    time::{Duration, Instant},
};

use gtk4::{gdk, gio, glib, pango, prelude::*};
use gtk4_layer_shell::{Edge, Layer, LayerShell};

use crate::panel::PANEL_HEIGHT;

/// The name every application looks for.
const NAME: &str = "org.freedesktop.Notifications";
/// Where the interface lives on the bus.
const PATH: &str = "/org/freedesktop/Notifications";
/// The interface's own name.
const INTERFACE: &str = "org.freedesktop.Notifications";

/// How wide a notification card is.
const WIDTH: i32 = 360;
/// How far the stack sits from the top and right edges.
const MARGIN: i32 = 12;
/// The gap between cards.
const GAP: i32 = 8;
/// How long a card takes to fade in or out.
const FADE: Duration = Duration::from_millis(140);
/// What a notification's timeout means when the sender asks for the default.
const DEFAULT_TIMEOUT: Duration = Duration::from_millis(5000);
/// How many cards may be up at once. Beyond this the oldest goes, the way
/// every other notification daemon treats a pile.
const MAX_VISIBLE: usize = 4;
/// What an app with no icon at all gets.
const FALLBACK_ICON: &str = "dialog-information-symbolic";

/// The interface, as GDBus needs to see it.
const INTROSPECTION: &str = r#"
<node>
  <interface name="org.freedesktop.Notifications">
    <method name="Notify">
      <arg type="s" direction="in" name="app_name"/>
      <arg type="u" direction="in" name="replaces_id"/>
      <arg type="s" direction="in" name="app_icon"/>
      <arg type="s" direction="in" name="summary"/>
      <arg type="s" direction="in" name="body"/>
      <arg type="as" direction="in" name="actions"/>
      <arg type="a{sv}" direction="in" name="hints"/>
      <arg type="i" direction="in" name="expire_timeout"/>
      <arg type="u" direction="out" name="id"/>
    </method>
    <method name="CloseNotification">
      <arg type="u" direction="in" name="id"/>
    </method>
    <method name="GetCapabilities">
      <arg type="as" direction="out" name="capabilities"/>
    </method>
    <method name="GetServerInformation">
      <arg type="s" direction="out" name="name"/>
      <arg type="s" direction="out" name="vendor"/>
      <arg type="s" direction="out" name="version"/>
      <arg type="s" direction="out" name="spec_version"/>
    </method>
    <signal name="NotificationClosed">
      <arg type="u" name="id"/>
      <arg type="u" name="reason"/>
    </signal>
    <signal name="ActionInvoked">
      <arg type="u" name="id"/>
      <arg type="s" name="action_key"/>
    </signal>
  </interface>
</node>
"#;

/// One notification that is on screen.
struct Active {
    id: u32,
    card: gtk4::Box,
    /// The timeout still counting down, if any. Removed on pause, on close, and
    /// — carefully, because it has already removed itself — when it fires.
    timer: RefCell<Option<glib::SourceId>>,
    /// How long to wait again after the pointer leaves. `None` never expires.
    timeout: Option<Duration>,
}

/// The notification service and its stack of cards.
struct Notifier {
    /// The service must be able to hand its own weak reference to the widgets
    /// and timers; a cycle through a card would keep the whole tree alive for
    /// the process's life, which it does anyway, but the closures do not need
    /// to.
    me: Weak<Notifier>,
    window: gtk4::Window,
    stack: gtk4::Box,
    /// The bus connection, once the name has been acquired.
    connection: RefCell<Option<gio::DBusConnection>>,
    /// The registration's node, kept alive for as long as the registration is.
    node: RefCell<Option<gio::DBusNodeInfo>>,
    next_id: Cell<u32>,
    /// The cards, newest first.
    active: RefCell<Vec<Active>>,
}

/// Take the notification name and start showing what arrives.
///
/// The name is only taken if the session has no notification daemon. A GNOME
/// or KDE session already has one, and a panel running inside it — as this one
/// does when the compositor is nested for testing — is a guest, not the shell:
/// taking notifications away from the session that owns the screen would be
/// the wrong answer even where the bus would allow it. If the name is free we
/// own it, allow ourselves to be replaced, and queue if someone arrives later.
pub fn install(app: &gtk4::Application, monitor: &gdk::Monitor) {
    let connection = match gio::bus_get_sync(gio::BusType::Session, gio::Cancellable::NONE) {
        Ok(connection) => connection,
        Err(err) => {
            tracing::info!(%err, "notifications: no session bus; notifications are off");
            return;
        }
    };

    let window = gtk4::Window::builder()
        .application(app)
        .decorated(false)
        .build();
    window.add_css_class("panel-window");
    window.add_css_class("notifications");
    window.init_layer_shell();
    window.set_namespace(Some("oxide-notifications"));
    window.set_layer(Layer::Top);
    window.set_monitor(Some(monitor));
    window.set_anchor(Edge::Right, true);
    match crate::settings::panel_position() {
        crate::settings::PanelPosition::Top => {
            window.set_anchor(Edge::Top, true);
            window.set_margin(Edge::Top, PANEL_HEIGHT + MARGIN);
        }
        crate::settings::PanelPosition::Bottom => {
            window.set_anchor(Edge::Bottom, true);
            window.set_margin(Edge::Bottom, PANEL_HEIGHT + MARGIN);
        }
    }
    window.set_margin(Edge::Right, MARGIN);
    window.set_exclusive_zone(-1);
    // Not a surface to type at: the cards are read, and clicked.
    window.set_keyboard_mode(gtk4_layer_shell::KeyboardMode::None);

    let stack = gtk4::Box::new(gtk4::Orientation::Vertical, GAP);
    stack.add_css_class("notification-stack");
    stack.set_size_request(WIDTH, -1);
    window.set_child(Some(&stack));
    window.set_visible(false);

    let notifier = Rc::new_cyclic(|me| Notifier {
        me: me.clone(),
        window,
        stack,
        connection: RefCell::new(None),
        node: RefCell::new(None),
        next_id: Cell::new(1),
        active: RefCell::new(Vec::new()),
    });

    if let Some(owner) = name_owner(&connection) {
        tracing::info!(
            %owner,
            "notifications: another daemon owns the name; leaving the session's notifications to it"
        );
        return;
    }
    notifier.register(&connection);

    let acquired = notifier.clone();
    let lost = notifier.clone();
    gio::bus_own_name_on_connection(
        &connection,
        NAME,
        gio::BusNameOwnerFlags::ALLOW_REPLACEMENT,
        move |connection, _| {
            acquired.connection.replace(Some(connection));
            tracing::info!("notifications: the name is ours");
        },
        move |_, _| {
            // Either a newer daemon replaced us (allowed above) or the bus went
            // away. Either way the cards are no longer the session's to show.
            lost.connection.replace(None);
            tracing::info!("notifications: the name is not ours any more");
        },
    );
}

/// Which connection currently owns the notification name, if any.
fn name_owner(connection: &gio::DBusConnection) -> Option<String> {
    let reply = connection
        .call_sync(
            Some("org.freedesktop.DBus"),
            "/org/freedesktop/DBus",
            "org.freedesktop.DBus",
            "GetNameOwner",
            Some(&(NAME,).to_variant()),
            Some(glib::VariantTy::new("(s)").ok()?),
            gio::DBusCallFlags::NONE,
            500,
            gio::Cancellable::NONE,
        )
        .ok()?;
    let (owner,): (String,) = reply.get()?;
    Some(owner)
}

impl Notifier {
    /// Register the object on `connection` and remember the connection.
    fn register(self: &Rc<Self>, connection: &gio::DBusConnection) {
        let node = match gio::DBusNodeInfo::for_xml(INTROSPECTION) {
            Ok(node) => node,
            Err(err) => {
                tracing::warn!(%err, "notifications: bad introspection");
                return;
            }
        };
        let Some(interface) = node.lookup_interface(INTERFACE) else {
            tracing::warn!("notifications: the introspection has no interface");
            return;
        };
        let handled = self.clone();
        let registration = connection
            .register_object(PATH, &interface)
            .method_call(
                move |_connection,
                      _sender,
                      _path,
                      _interface,
                      method,
                      parameters,
                      invocation| {
                    handled.dispatch(method, parameters, invocation);
                },
            )
            .build();
        match registration {
            Ok(_) => {
                self.node.replace(Some(node));
                self.connection.replace(Some(connection.clone()));
            }
            Err(err) => tracing::warn!(%err, "notifications: could not register the object"),
        }
    }

    /// Answer one D-Bus method call.
    fn dispatch(
        &self,
        method: &str,
        parameters: glib::Variant,
        invocation: gio::DBusMethodInvocation,
    ) {
        match method {
            "Notify" => self.handle_notify(parameters, invocation),
            "CloseNotification" => {
                if let Some(id) = parameters.get::<u32>() {
                    self.close(id, 3);
                }
                invocation.return_value(None);
            }
            "GetCapabilities" => {
                let capabilities = vec![
                    "body".to_string(),
                    "body-markup".to_string(),
                    "actions".to_string(),
                    "icon-static".to_string(),
                    "persistence".to_string(),
                ];
                invocation.return_value(Some(&(capabilities,).to_variant()));
            }
            "GetServerInformation" => {
                invocation.return_value(Some(
                    &("oxide-desktop", "Oxide", "0.1", "1.2").to_variant(),
                ));
            }
            _ => invocation.return_value(None),
        }
    }

    /// `Notify`: build a card, put it up, and answer with its id.
    fn handle_notify(&self, parameters: glib::Variant, invocation: gio::DBusMethodInvocation) {
        type Args = (
            String,
            u32,
            String,
            String,
            String,
            Vec<String>,
            HashMap<String, glib::Variant>,
            i32,
        );
        let Some((app_name, replaces, app_icon, summary, body, actions, hints, expire)) =
            parameters.get::<Args>()
        else {
            // A call that does not answer its own signature still gets an id:
            // the alternative is a toolkit waiting forever for an answer.
            invocation.return_value(Some(&(0u32,).to_variant()));
            return;
        };
        let id = self.notify(
            &app_name, replaces, &app_icon, &summary, &body, &actions, &hints, expire,
        );
        invocation.return_value(Some(&(id,).to_variant()));
    }

    #[allow(clippy::too_many_arguments)]
    fn notify(
        &self,
        app_name: &str,
        replaces: u32,
        app_icon: &str,
        summary: &str,
        body: &str,
        actions: &[String],
        hints: &HashMap<String, glib::Variant>,
        expire: i32,
    ) -> u32 {
        let id = if replaces != 0 && self.active.borrow().iter().any(|entry| entry.id == replaces) {
            replaces
        } else {
            let id = self.next_id.get();
            self.next_id.set(id.wrapping_add(1).max(1));
            id
        };

        // A replacement is a new card in the same place: the old one goes
        // without a fade, because its successor is already there.
        self.forget(id);

        let urgency = hints
            .get("urgency")
            .and_then(|value| value.get::<u8>())
            .unwrap_or(1);
        let desktop_entry = hints
            .get("desktop-entry")
            .and_then(|value| value.get::<String>());
        let image_path = hints
            .get("image-path")
            .or_else(|| hints.get("image_path"))
            .and_then(|value| value.get::<String>());
        let card = self.build_card(
            id,
            app_name,
            app_icon,
            desktop_entry.as_deref(),
            image_path.as_deref(),
            summary,
            body,
            actions,
            urgency,
        );
        card.set_opacity(0.0);
        self.stack.prepend(&card);

        let timeout = match expire {
            0 => None,
            -1 => Some(DEFAULT_TIMEOUT),
            millis if millis > 0 => Some(Duration::from_millis(millis as u64)),
            _ => Some(DEFAULT_TIMEOUT),
        };
        self.active.borrow_mut().insert(
            0,
            Active {
                id,
                card: card.clone(),
                timer: RefCell::new(None),
                timeout,
            },
        );
        self.start_timer(id);

        if !self.window.is_visible() {
            self.window.present();
        }
        fade(&card, 0.0, 1.0);
        // `sound-name` is an XDG sound-naming-spec event. A client that asks
        // for the desktop bell gets it; every other notification gets the
        // ordinary message sound (rate-limited inside the sound module).
        let suppressed = hints
            .get("suppress-sound")
            .and_then(|value| value.get::<bool>())
            .unwrap_or(false);
        let requested = hints
            .get("sound-name")
            .and_then(|value| value.get::<String>());
        if !suppressed {
            crate::sound::play(if requested.as_deref() == Some("bell") {
                crate::sound::Sound::Bell
            } else {
                crate::sound::Sound::Notify
            });
        }

        // A stack is a glance, not a history. The oldest goes when another
        // would make it taller than anyone is going to read.
        while self.active.borrow().len() > MAX_VISIBLE {
            let Some(oldest) = self.active.borrow().last().map(|entry| entry.id) else {
                break;
            };
            self.close(oldest, 4);
        }

        id
    }

    /// Build one card.
    #[allow(clippy::too_many_arguments)]
    fn build_card(
        &self,
        id: u32,
        app_name: &str,
        app_icon: &str,
        desktop_entry: Option<&str>,
        image_path: Option<&str>,
        summary: &str,
        body: &str,
        actions: &[String],
        urgency: u8,
    ) -> gtk4::Box {
        let card = gtk4::Box::new(gtk4::Orientation::Vertical, 6);
        card.add_css_class("notification");
        match urgency {
            0 => card.add_css_class("low"),
            2 => card.add_css_class("critical"),
            _ => {}
        }

        let header = gtk4::Box::new(gtk4::Orientation::Horizontal, 8);
        header.add_css_class("notification-header");
        header.append(&icon(app_icon, desktop_entry, image_path));

        let name = gtk4::Label::new(Some(app_name));
        name.add_css_class("notification-app");
        name.set_xalign(0.0);
        name.set_hexpand(true);
        name.set_ellipsize(pango::EllipsizeMode::End);
        header.append(&name);

        let close = gtk4::Button::new();
        close.add_css_class("notification-close");
        close.set_child(Some(&gtk4::Image::from_icon_name("window-close-symbolic")));
        close.set_focus_on_click(false);
        close.set_tooltip_text(Some("Dismiss"));
        header.append(&close);
        card.append(&header);

        if !summary.is_empty() {
            let label = rich(summary, 2);
            label.add_css_class("notification-summary");
            card.append(&label);
        }
        if !body.is_empty() {
            let label = rich(body, 5);
            label.add_css_class("notification-body");
            card.append(&label);
        }

        // Actions arrive as alternating key and label. The "default" action is
        // not a button: the card itself is that button.
        let pairs: Vec<(String, String)> = actions
            .chunks_exact(2)
            .map(|pair| (pair[0].clone(), pair[1].clone()))
            .collect();
        let default = pairs
            .iter()
            .find(|(key, _)| key == "default")
            .map(|(_, label)| (String::from("default"), label.clone()));
        let buttons: Vec<(String, String)> = pairs
            .into_iter()
            .filter(|(key, _)| key != "default")
            .collect();
        if !buttons.is_empty() {
            let row = gtk4::Box::new(gtk4::Orientation::Horizontal, 6);
            row.add_css_class("notification-actions");
            for (key, label) in buttons {
                let button = gtk4::Button::with_label(&label);
                button.add_css_class("notification-action");
                button.set_focus_on_click(false);
                let weak = self.me.clone();
                button.connect_clicked(move |_| {
                    if let Some(notifier) = weak.upgrade() {
                        notifier.invoke(id, &key);
                        notifier.close(id, 2);
                    }
                });
                row.append(&button);
            }
            card.append(&row);
        }

        let weak = self.me.clone();
        close.connect_clicked(move |_| {
            if let Some(notifier) = weak.upgrade() {
                notifier.close(id, 2);
            }
        });

        // Clicking the text is the default action, where the sender gave one.
        if let Some((key, _)) = default {
            let click = gtk4::GestureClick::new();
            click.set_button(gtk4::gdk::BUTTON_PRIMARY);
            let weak = self.me.clone();
            click.connect_released(move |_, _, _, _| {
                if let Some(notifier) = weak.upgrade() {
                    notifier.invoke(id, &key);
                    notifier.close(id, 2);
                }
            });
            card.add_controller(click);
            card.set_cursor_from_name(Some("pointer"));
        }

        // The pointer holds a notification open: it is the one thing that
        // makes a disappearing card more annoying than useful.
        let motion = gtk4::EventControllerMotion::new();
        motion.connect_enter({
            let weak = self.me.clone();
            move |_, _, _| {
                if let Some(notifier) = weak.upgrade() {
                    notifier.pause(id);
                }
            }
        });
        motion.connect_leave({
            let weak = self.me.clone();
            move |_| {
                if let Some(notifier) = weak.upgrade() {
                    notifier.resume(id);
                }
            }
        });
        card.add_controller(motion);

        card
    }

    /// Start (or restart) a notification's timeout.
    fn start_timer(&self, id: u32) {
        let Some(timeout) = self
            .active
            .borrow()
            .iter()
            .find(|entry| entry.id == id)
            .and_then(|entry| entry.timeout)
        else {
            return;
        };
        let weak = self.me.clone();
        let source = glib::timeout_add_local_once(timeout, move || {
            if let Some(notifier) = weak.upgrade() {
                notifier.expire(id);
            }
        });
        if let Some(entry) = self.active.borrow().iter().find(|entry| entry.id == id) {
            *entry.timer.borrow_mut() = Some(source);
        }
    }

    /// The timeout fired. The source has already removed itself, so the stored
    /// id must be dropped without being removed again.
    fn expire(&self, id: u32) {
        if let Some(entry) = self.active.borrow().iter().find(|entry| entry.id == id) {
            entry.timer.borrow_mut().take();
        }
        self.close(id, 1);
    }

    fn pause(&self, id: u32) {
        if let Some(entry) = self.active.borrow().iter().find(|entry| entry.id == id)
            && let Some(timer) = entry.timer.borrow_mut().take()
        {
            timer.remove();
        }
    }

    fn resume(&self, id: u32) {
        let resume = self.active.borrow().iter().any(|entry| {
            entry.id == id && entry.timeout.is_some() && entry.timer.borrow().is_none()
        });
        if resume {
            self.start_timer(id);
        }
    }

    /// Tell the application its notification was acted on.
    fn invoke(&self, id: u32, key: &str) {
        self.emit("ActionInvoked", &(id, key).to_variant());
    }

    /// Take a notification down, say why, and let its card fade out.
    fn close(&self, id: u32, reason: u32) {
        let Some(position) = self
            .active
            .borrow()
            .iter()
            .position(|entry| entry.id == id)
        else {
            return;
        };
        let entry = self.active.borrow_mut().remove(position);
        if let Some(timer) = entry.timer.borrow_mut().take() {
            timer.remove();
        }
        self.emit("NotificationClosed", &(id, reason).to_variant());
        fade_out(&self.window, &self.stack, &entry.card);
    }

    /// Drop a notification's card and timeout without telling anyone. For a
    /// replacement, whose successor is about to take its place.
    fn forget(&self, id: u32) {
        let Some(position) = self
            .active
            .borrow()
            .iter()
            .position(|entry| entry.id == id)
        else {
            return;
        };
        let entry = self.active.borrow_mut().remove(position);
        if let Some(timer) = entry.timer.borrow_mut().take() {
            timer.remove();
        }
        self.stack.remove(&entry.card);
    }

    fn emit(&self, signal: &str, parameters: &glib::Variant) {
        let connection = self.connection.borrow().clone();
        let Some(connection) = connection else {
            return;
        };
        if let Err(err) = connection.emit_signal(None, PATH, INTERFACE, signal, Some(parameters)) {
            tracing::warn!(%err, signal, "notifications: could not emit a signal");
        }
    }
}

/// A label that honours Pango markup when the sender's markup is well formed,
/// and shows the text as it is when it is not.
fn rich(text: &str, lines: i32) -> gtk4::Label {
    let label = gtk4::Label::new(None);
    label.set_xalign(0.0);
    label.set_wrap(true);
    label.set_wrap_mode(pango::WrapMode::WordChar);
    label.set_lines(lines);
    label.set_ellipsize(pango::EllipsizeMode::End);
    if pango::parse_markup(text, '\0').is_ok() {
        label.set_markup(text);
    } else {
        label.set_text(text);
    }
    label
}

/// The sender's icon, else the app's, else something that says "a message".
fn icon(app_icon: &str, desktop_entry: Option<&str>, image_path: Option<&str>) -> gtk4::Image {
    if let Some(value) = image_path {
        return match file_path(value) {
            Some(path) => gtk4::Image::from_file(path),
            None => gtk4::Image::from_icon_name(value),
        };
    }
    if !app_icon.is_empty() {
        return match file_path(app_icon) {
            Some(path) => gtk4::Image::from_file(path),
            None => gtk4::Image::from_icon_name(app_icon),
        };
    }
    if let Some(id) = desktop_entry
        && let Some(app) = crate::desktop::lookup(id)
    {
        let (name, path) = crate::desktop::icon_name(&app.icon);
        if let Some(path) = path {
            return gtk4::Image::from_file(path);
        }
        if !name.is_empty() {
            return gtk4::Image::from_icon_name(&name);
        }
    }
    gtk4::Image::from_icon_name(FALLBACK_ICON)
}

/// A file path from an icon path, which may also arrive as a `file://` URI.
fn file_path(value: &str) -> Option<&Path> {
    let path = value.strip_prefix("file://").unwrap_or(value);
    let path = Path::new(path);
    path.is_file().then_some(path)
}

/// Fade a card in.
fn fade(card: &gtk4::Box, from: f64, to: f64) {
    let card = card.clone();
    let start = Instant::now();
    glib::timeout_add_local(Duration::from_millis(16), move || {
        if card.parent().is_none() {
            return glib::ControlFlow::Break;
        }
        let t = (start.elapsed().as_secs_f64() / FADE.as_secs_f64()).clamp(0.0, 1.0);
        card.set_opacity(from + (to - from) * t);
        if t >= 1.0 {
            card.set_opacity(to);
            return glib::ControlFlow::Break;
        }
        glib::ControlFlow::Continue
    });
}

/// Fade a card out, remove it, and hide the stack's window once it is empty.
fn fade_out(window: &gtk4::Window, stack: &gtk4::Box, card: &gtk4::Box) {
    let window = window.clone();
    let stack = stack.clone();
    let card = card.clone();
    let start = Instant::now();
    glib::timeout_add_local(Duration::from_millis(16), move || {
        if card.parent().is_none() {
            return glib::ControlFlow::Break;
        }
        let t = (start.elapsed().as_secs_f64() / FADE.as_secs_f64()).clamp(0.0, 1.0);
        card.set_opacity(1.0 - t);
        if t >= 1.0 {
            stack.remove(&card);
            if stack.first_child().is_none() {
                window.set_visible(false);
            }
            return glib::ControlFlow::Break;
        }
        glib::ControlFlow::Continue
    });
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_service_declares_the_methods_and_signals_it_answers() {
        let node = gio::DBusNodeInfo::for_xml(INTROSPECTION).expect("valid introspection");
        let interface = node.lookup_interface(INTERFACE).expect("the interface");
        for method in [
            "Notify",
            "CloseNotification",
            "GetCapabilities",
            "GetServerInformation",
        ] {
            assert!(
                interface.lookup_method(method).is_some(),
                "the service does not declare {method}"
            );
        }
        for signal in ["NotificationClosed", "ActionInvoked"] {
            assert!(
                interface.lookup_signal(signal).is_some(),
                "the service does not declare {signal}"
            );
        }
    }

    #[test]
    fn an_icon_path_is_a_file_path_even_when_it_arrives_as_a_uri() {
        let path = std::env::temp_dir().join(format!("oxide-icon-{}", std::process::id()));
        std::fs::write(&path, b"not really a png").unwrap();
        let plain = path.to_string_lossy().to_string();
        assert_eq!(file_path(&plain), Some(path.as_path()));
        let uri = format!("file://{plain}");
        assert_eq!(file_path(&uri), Some(path.as_path()));
        // A missing file is not a path; the caller falls back to an icon name.
        assert_eq!(file_path("/definitely/not/here.png"), None);
        let _ = std::fs::remove_file(&path);
    }
}
