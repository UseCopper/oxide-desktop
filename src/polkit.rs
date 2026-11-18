//! The session's polkit authentication agent.
//!
//! Privileged work asks polkit for authorization, polkit asks the agent
//! registered for the session, and this is that agent: the panel process — the
//! desktop's own UI process — draws the password prompt as a layer-shell
//! surface over everything. A program that needs a privileged change therefore
//! never owns an authentication dialog of its own, and does not have to be
//! running for the session to be able to answer polkit.
//!
//! The prompt is the panel's, but the password never is: authentication runs in
//! libpolkit-agent's session helper, the same setuid helper every desktop polkit
//! agent uses. The library is loaded at runtime rather than linked, so building
//! the compositor does not require the polkit development headers.

use std::{
    cell::{Cell, RefCell},
    collections::{HashMap, VecDeque},
    ffi::{CString, c_char, c_int, c_void},
    rc::Rc,
    sync::OnceLock,
};

use gtk4::glib::translate::from_glib_full;
use gtk4::{gdk, gio, glib, prelude::*};
use gtk4_layer_shell::{Edge, KeyboardMode, Layer, LayerShell};

const AGENT_PATH: &str = "/org/oxide/Desktop/PolkitAgent";
const AGENT_INTERFACE: &str = "org.freedesktop.PolicyKit1.AuthenticationAgent";
const AUTHORITY: &str = "org.freedesktop.PolicyKit1";
const AUTHORITY_PATH: &str = "/org/freedesktop/PolicyKit1/Authority";
const AUTHORITY_INTERFACE: &str = "org.freedesktop.PolicyKit1.Authority";

/// The agent interface, as GDBus needs to see it.
const INTROSPECTION: &str = r#"
<node>
  <interface name="org.freedesktop.PolicyKit1.AuthenticationAgent">
    <method name="BeginAuthentication">
      <arg type="s" direction="in" name="action_id"/>
      <arg type="s" direction="in" name="message"/>
      <arg type="s" direction="in" name="icon_name"/>
      <arg type="a{ss}" direction="in" name="details"/>
      <arg type="s" direction="in" name="cookie"/>
      <arg type="a(sa{sv})" direction="in" name="identities"/>
    </method>
    <method name="CancelAuthentication">
      <arg type="s" direction="in" name="cookie"/>
    </method>
  </interface>
</node>
"#;

/// The four libpolkit-agent entry points and the identity constructor this
/// agent needs. They are resolved with `dlopen`; nothing links against the
/// polkit libraries.
struct SessionApi {
    new: unsafe extern "C" fn(*mut c_void, *const c_char) -> *mut c_void,
    initiate: unsafe extern "C" fn(*mut c_void),
    response: unsafe extern "C" fn(*mut c_void, *const c_char),
    cancel: unsafe extern "C" fn(*mut c_void),
    unix_user_new: unsafe extern "C" fn(u32) -> *mut c_void,
}

#[link(name = "dl")]
unsafe extern "C" {
    fn dlopen(filename: *const c_char, flags: c_int) -> *mut c_void;
    fn dlsym(handle: *mut c_void, symbol: *const c_char) -> *mut c_void;
}

const RTLD_NOW: c_int = 2;

fn session_api() -> Option<&'static SessionApi> {
    static API: OnceLock<Option<SessionApi>> = OnceLock::new();
    API.get_or_init(load_session_api).as_ref()
}

fn load_session_api() -> Option<SessionApi> {
    unsafe {
        let agent = dlopen(name("libpolkit-agent-1.so.0").as_ptr(), RTLD_NOW);
        let gobject = dlopen(name("libpolkit-gobject-1.so.0").as_ptr(), RTLD_NOW);
        if agent.is_null() || gobject.is_null() {
            tracing::warn!("polkit: the agent library is not installed");
            return None;
        }
        Some(SessionApi {
            new: symbol(agent, "polkit_agent_session_new")?,
            initiate: symbol(agent, "polkit_agent_session_initiate")?,
            response: symbol(agent, "polkit_agent_session_response")?,
            cancel: symbol(agent, "polkit_agent_session_cancel")?,
            unix_user_new: symbol(gobject, "polkit_unix_user_new")?,
        })
    }
}

/// A name as a C string. Every name here is a constant without a NUL, so the
/// failure `CString::new` can report never happens.
fn name(text: &str) -> CString {
    CString::new(text).unwrap_or_default()
}

fn symbol<T>(handle: *mut c_void, name: &str) -> Option<T> {
    let name = CString::new(name).ok()?;
    unsafe {
        let pointer = dlsym(handle, name.as_ptr());
        if pointer.is_null() {
            tracing::warn!(
                symbol = %name.to_string_lossy(),
                "polkit: the agent library is missing a symbol"
            );
            return None;
        }
        Some(std::mem::transmute_copy(&pointer))
    }
}

/// One authorization a program in the session is waiting for.
struct Request {
    cookie: String,
    uid: u32,
    message: String,
    invocation: gio::DBusMethodInvocation,
}

/// The authorization currently on screen, and the polkit session behind it.
///
/// The session object is held because it owns the signal connections; when it
/// goes, the helper it spawned is done with. `ready` is whether the helper has
/// asked for a password yet, and `pending` is one typed before it did.
struct Current {
    token: u64,
    cookie: String,
    uid: u32,
    invocation: Option<gio::DBusMethodInvocation>,
    session: Option<glib::Object>,
    identity: Option<glib::Object>,
    ready: Cell<bool>,
    pending: RefCell<Option<String>>,
}

struct Agent {
    window: gtk4::Window,
    message: gtk4::Label,
    user: gtk4::Label,
    entry: gtk4::Entry,
    error: gtk4::Label,
    authenticate: gtk4::Button,
    api: &'static SessionApi,
    queue: RefCell<VecDeque<Request>>,
    current: RefCell<Option<Current>>,
    /// Bumped whenever a request is shown, so signals from a helper that has
    /// already been answered cannot touch the one after it.
    token: Cell<u64>,
    /// Both kept alive for as long as the registration is: the node owns the
    /// interface the registration points at, and the subjects are what this
    /// agent registered for.
    _connection: RefCell<Option<gio::DBusConnection>>,
    _node: RefCell<Option<gio::DBusNodeInfo>>,
    _subjects: RefCell<Vec<glib::Variant>>,
}

/// Take the session's polkit agent and start answering authorization requests.
///
/// A panel running inside another desktop asks polkit for the session too, and
/// the most recently registered agent is the one that is asked. That is
/// deliberate: the compositor's session is the one whose prompt should appear,
/// whichever session the process tree started from.
pub fn install(app: &gtk4::Application, monitor: &gdk::Monitor) {
    // The agent outlives this call: the method calls on the bus hold only a
    // weak handle, so the panel's thread keeps the one strong one.
    if AGENT.with(|slot| slot.borrow().is_some()) {
        tracing::debug!("polkit: the agent is already running");
        return;
    }
    let Some(api) = session_api() else {
        return;
    };
    let connection = match gio::bus_get_sync(gio::BusType::System, gio::Cancellable::NONE) {
        Ok(connection) => connection,
        Err(err) => {
            tracing::info!(%err, "polkit: no system bus; authorization prompts are off");
            return;
        }
    };

    let window = gtk4::Window::builder()
        .application(app)
        .decorated(false)
        .build();
    window.add_css_class("panel-window");
    window.init_layer_shell();
    window.set_namespace(Some("oxide-polkit"));
    // Overlay, not Top: the prompt is the last thing on screen, including over
    // the panel's own menus and notifications.
    window.set_layer(Layer::Overlay);
    window.set_monitor(Some(monitor));
    for edge in [Edge::Top, Edge::Bottom, Edge::Left, Edge::Right] {
        window.set_anchor(edge, true);
    }
    window.set_exclusive_zone(-1);
    // The typing goes here while the prompt is up, even though an application
    // in front of it asked for the change and still holds the rest of the
    // keyboard's attention.
    window.set_keyboard_mode(KeyboardMode::Exclusive);
    window.set_visible(false);

    // The shield: the whole output, so a click cannot reach the window behind
    // the question. The darkness is drawn here rather than animated; it is one
    // fill, not a fade of an output-sized surface.
    let shield = gtk4::DrawingArea::new();
    shield.set_hexpand(true);
    shield.set_vexpand(true);
    shield.set_draw_func(|_, context, width, height| {
        context.set_source_rgba(0.0, 0.0, 0.0, 0.45);
        context.rectangle(0.0, 0.0, f64::from(width), f64::from(height));
        let _ = context.fill();
    });

    let title = gtk4::Label::new(Some("Authentication Required"));
    title.add_css_class("auth-title");
    title.set_xalign(0.0);

    let message = gtk4::Label::new(None);
    message.add_css_class("auth-message");
    message.set_xalign(0.0);
    message.set_wrap(true);
    message.set_max_width_chars(48);

    let user = gtk4::Label::new(None);
    user.add_css_class("auth-user");
    user.set_xalign(0.0);

    let entry = gtk4::Entry::new();
    entry.add_css_class("auth-entry");
    entry.set_visibility(false);
    entry.set_input_purpose(gtk4::InputPurpose::Password);
    entry.set_placeholder_text(Some("Password"));
    entry.set_hexpand(true);

    let error = gtk4::Label::new(None);
    error.add_css_class("auth-error");
    error.set_xalign(0.0);
    error.set_wrap(true);

    let cancel = gtk4::Button::with_label("Cancel");
    cancel.add_css_class("dialog-button");
    let authenticate = gtk4::Button::with_label("Authenticate");
    authenticate.add_css_class("dialog-button");
    authenticate.add_css_class("dialog-confirm");

    let answers = gtk4::Box::new(gtk4::Orientation::Horizontal, 10);
    let gap = gtk4::Box::new(gtk4::Orientation::Horizontal, 0);
    gap.set_hexpand(true);
    answers.append(&cancel);
    answers.append(&gap);
    answers.append(&authenticate);

    let content = gtk4::Box::new(gtk4::Orientation::Vertical, 10);
    content.add_css_class("auth-content");
    content.append(&title);
    content.append(&message);
    content.append(&user);
    content.append(&entry);
    content.append(&error);
    content.append(&answers);

    let plate = gtk4::Box::new(gtk4::Orientation::Vertical, 0);
    plate.add_css_class("dialog-plate");
    plate.add_css_class("auth-plate");
    plate.append(&content);
    plate.set_halign(gtk4::Align::Center);
    plate.set_valign(gtk4::Align::Center);

    let root = gtk4::Overlay::new();
    root.set_child(Some(&shield));
    root.add_overlay(&plate);
    window.set_child(Some(&root));

    let agent = Rc::new(Agent {
        window,
        message,
        user,
        entry,
        error,
        authenticate,
        api,
        queue: RefCell::new(VecDeque::new()),
        current: RefCell::new(None),
        token: Cell::new(0),
        _connection: RefCell::new(None),
        _node: RefCell::new(None),
        _subjects: RefCell::new(Vec::new()),
    });

    let cancelled = Rc::downgrade(&agent);
    cancel.connect_clicked(move |_| {
        if let Some(agent) = cancelled.upgrade() {
            agent.cancel_current();
        }
    });

    let submitted = Rc::downgrade(&agent);
    agent.authenticate.connect_clicked(move |_| {
        if let Some(agent) = submitted.upgrade() {
            agent.submit();
        }
    });

    let entered = Rc::downgrade(&agent);
    agent.entry.connect_activate(move |_| {
        if let Some(agent) = entered.upgrade() {
            agent.submit();
        }
    });

    let escaped = Rc::downgrade(&agent);
    let keys = gtk4::EventControllerKey::new();
    keys.connect_key_pressed(move |_, key, _, _| {
        if key != gdk::Key::Escape {
            return glib::Propagation::Proceed;
        }
        if let Some(agent) = escaped.upgrade() {
            agent.cancel_current();
            glib::Propagation::Stop
        } else {
            glib::Propagation::Proceed
        }
    });
    agent.window.add_controller(keys);

    agent.register(&connection);
    AGENT.with(|slot| slot.replace(Some(agent)));
}

thread_local! {
    /// The one agent this process runs. It is the strong reference the D-Bus
    /// callbacks' weak handles upgrade to, and it lives as long as the panel.
    static AGENT: RefCell<Option<Rc<Agent>>> = const { RefCell::new(None) };
}

/// The subjects to register for: the session, and this process. The session is
/// the useful one — it is what an application in the same session is matched
/// against — and the process entry covers a session whose logind answer is not
/// available.
fn subjects() -> Vec<glib::Variant> {
    let pid = std::process::id();
    let mut subjects = Vec::new();
    if let Some(session) = session_for(pid) {
        let details = glib::VariantDict::new(None);
        details.insert_value("session-id", &session.to_variant());
        let kind = glib::Variant::from("unix-session");
        let details = details.end();
        subjects.push(glib::Variant::tuple_from_iter([&kind, &details]));
    }
    let details = glib::VariantDict::new(None);
    details.insert_value("pid", &pid.to_variant());
    details.insert_value("start-time", &start_time(pid).unwrap_or(0).to_variant());
    let kind = glib::Variant::from("unix-process");
    let details = details.end();
    subjects.push(glib::Variant::tuple_from_iter([&kind, &details]));
    subjects
}

/// The caller's session id, from logind, falling back to the environment when
/// logind cannot answer.
fn session_for(pid: u32) -> Option<String> {
    let connection = gio::bus_get_sync(gio::BusType::System, gio::Cancellable::NONE).ok();
    if let Some(connection) = connection {
        let reply = connection.call_sync(
            Some("org.freedesktop.login1"),
            "/org/freedesktop/login1",
            "org.freedesktop.login1.Manager",
            "GetSessionByPID",
            Some(&(pid,).to_variant()),
            None,
            gio::DBusCallFlags::NONE,
            2000,
            gio::Cancellable::NONE,
        );
        if let Ok(reply) = reply {
            if let Some((path,)) = reply.get::<(String,)>() {
                if let Some(id) = path.rsplit('/').next().filter(|id| !id.is_empty()) {
                    return Some(id.to_string());
                }
            }
        }
    }
    std::env::var("XDG_SESSION_ID")
        .ok()
        .filter(|id| !id.is_empty())
}

/// The process start time, in clock ticks since boot, as logind reports it.
fn start_time(pid: u32) -> Option<u64> {
    let stat = std::fs::read_to_string(format!("/proc/{pid}/stat")).ok()?;
    let fields: Vec<&str> = stat.get(stat.rfind(')')? + 1..)?.split_whitespace().collect();
    fields.get(19)?.parse().ok()
}

fn own_uid() -> u32 {
    unsafe { libc::getuid() }
}

/// The account's name, through the same NSS path the rest of the system uses;
/// a user from a directory service has no line in `/etc/passwd`.
fn username(uid: u32) -> String {
    let mut buffer = [0 as c_char; 1024];
    let mut passwd = std::mem::MaybeUninit::<libc::passwd>::uninit();
    let mut result: *mut libc::passwd = std::ptr::null_mut();
    let status = unsafe {
        libc::getpwuid_r(
            uid,
            passwd.as_mut_ptr(),
            buffer.as_mut_ptr(),
            buffer.len(),
            &mut result,
        )
    };
    if status != 0 || result.is_null() {
        return String::new();
    }
    let passwd = unsafe { passwd.assume_init() };
    if passwd.pw_name.is_null() {
        return String::new();
    }
    unsafe { std::ffi::CStr::from_ptr(passwd.pw_name) }
        .to_string_lossy()
        .into_owned()
}

/// The uid to authenticate: the caller's own when polkit offers it, otherwise
/// the person at the keyboard. An `auth_admin` action can offer only the
/// administrator group; refusing to prompt there would leave the person at the
/// screen unable to authorize their own machine.
fn first_user(identities: &glib::Variant) -> Option<u32> {
    let me = own_uid();
    let mut fallback = None;
    let mut group = false;
    for index in 0..identities.n_children() {
        let identity = identities.child_value(index);
        let type_value = identity.child_value(0);
        let kind = type_value.str().unwrap_or_default();
        if kind == "unix-user" {
            let details: HashMap<String, glib::Variant> =
                identity.child_value(1).get().unwrap_or_default();
            let Some(uid) = details
                .get("uid")
                .and_then(|value| value.get::<u32>())
            else {
                continue;
            };
            if uid == me {
                return Some(uid);
            }
            fallback.get_or_insert(uid);
        } else if kind == "unix-group" {
            group = true;
        }
    }
    fallback.or(if group { Some(me) } else { None })
}

impl Agent {
    /// Own the agent object on the system bus and register it for the session.
    fn register(self: &Rc<Self>, connection: &gio::DBusConnection) {
        let node = match gio::DBusNodeInfo::for_xml(INTROSPECTION) {
            Ok(node) => node,
            Err(err) => {
                tracing::warn!(%err, "polkit: the agent interface is malformed");
                return;
            }
        };
        let Some(interface) = node.lookup_interface(AGENT_INTERFACE) else {
            tracing::warn!("polkit: the introspection has no agent interface");
            return;
        };

        let handled = Rc::downgrade(self);
        let registration = connection
            .register_object(AGENT_PATH, &interface)
            .method_call(
                move |_connection,
                      _sender,
                      _path,
                      _interface,
                      method,
                      parameters,
                      invocation| {
                    if let Some(agent) = handled.upgrade() {
                        agent.dispatch(method, parameters, invocation);
                    } else {
                        invocation.return_value(None);
                    }
                },
            )
            .build();
        match registration {
            Ok(_) => {
                self._node.replace(Some(node));
                self._connection.replace(Some(connection.clone()));
            }
            Err(err) => {
                tracing::warn!(%err, "polkit: could not own the agent object");
                return;
            }
        }

        let mut session_registered = false;
        for subject in subjects() {
            let scope = subject
                .child_value(0)
                .str()
                .unwrap_or("unknown")
                .to_string();
            let locale = glib::Variant::from("C");
            let path = glib::Variant::from(AGENT_PATH);
            let body = glib::Variant::tuple_from_iter([&subject, &locale, &path]);
            match connection.call_sync(
                Some(AUTHORITY),
                AUTHORITY_PATH,
                AUTHORITY_INTERFACE,
                "RegisterAuthenticationAgent",
                Some(&body),
                None,
                gio::DBusCallFlags::NONE,
                -1,
                gio::Cancellable::NONE,
            ) {
                Ok(_) => {
                    if scope == "unix-session" {
                        session_registered = true;
                    }
                    tracing::info!(scope, "polkit: registered as an authentication agent");
                    self._subjects.borrow_mut().push(subject);
                }
                Err(err) => {
                    tracing::info!(
                        scope,
                        %err,
                        "polkit: the authority refused an agent registration"
                    )
                }
            }
        }
        if !session_registered {
            // Polkit keeps one agent per session. Another desktop's agent
            // being there first is not an error: prompts are simply its job,
            // and the compositor's prompt appears when it runs a session.
            tracing::info!(
                "polkit: no session agent registered; another agent owns the session"
            );
        }
    }

    fn dispatch(
        self: &Rc<Self>,
        method: &str,
        parameters: glib::Variant,
        invocation: gio::DBusMethodInvocation,
    ) {
        match method {
            "BeginAuthentication" => {
                let cookie = parameters
                    .child_value(4)
                    .str()
                    .unwrap_or_default()
                    .to_string();
                let message = parameters
                    .child_value(1)
                    .str()
                    .unwrap_or_default()
                    .to_string();
                let Some(uid) = first_user(&parameters.child_value(5)) else {
                    tracing::info!("polkit: an authorization offered no account to ask");
                    invocation.return_value(None);
                    return;
                };
                tracing::info!(uid, %cookie, "polkit: authorization requested");
                self.queue.borrow_mut().push_back(Request {
                    cookie,
                    uid,
                    message,
                    invocation,
                });
                self.show_next();
            }
            "CancelAuthentication" => {
                let cookie = parameters
                    .child_value(0)
                    .str()
                    .unwrap_or_default()
                    .to_string();
                tracing::info!(%cookie, "polkit: authorization cancelled");
                self.cancel(&cookie);
                invocation.return_value(None);
            }
            _ => invocation.return_value(None),
        }
    }

    /// Put the next request on screen, if nothing is on it already.
    fn show_next(self: &Rc<Self>) {
        if self.current.borrow().is_some() {
            return;
        }
        let Some(request) = self.queue.borrow_mut().pop_front() else {
            self.hide();
            return;
        };

        let token = self.token.get().wrapping_add(1);
        self.token.set(token);
        let name = username(request.uid);
        let label = if name.is_empty() {
            String::new()
        } else {
            format!("Password for {name}")
        };
        self.user.set_text(&label);
        self.message.set_text(if request.message.is_empty() {
            "Authentication is required to make this change."
        } else {
            &request.message
        });
        self.error.set_text("");
        self.entry.set_text("");
        self.entry.set_sensitive(true);
        // The helper has not asked for a password yet; the button waits for
        // the request so a password cannot be sent into the void.
        self.authenticate.set_sensitive(false);

        *self.current.borrow_mut() = Some(Current {
            token,
            cookie: request.cookie,
            uid: request.uid,
            invocation: Some(request.invocation),
            session: None,
            identity: None,
            ready: Cell::new(false),
            pending: RefCell::new(None),
        });

        self.window.set_visible(true);
        self.entry.grab_focus();
        self.begin_session();
    }

    /// Start a PAM session for the request on screen and ask the helper to
    /// prompt.
    fn begin_session(self: &Rc<Self>) {
        let (token, uid, cookie) = {
            let current = self.current.borrow();
            let Some(current) = current.as_ref() else {
                return;
            };
            (current.token, current.uid, current.cookie.clone())
        };

        let Some(cookie_c) = CString::new(cookie).ok() else {
            return;
        };
        unsafe {
            let identity_ptr = (self.api.unix_user_new)(uid);
            if identity_ptr.is_null() {
                return;
            }
            let identity: glib::Object =
                from_glib_full(identity_ptr as *mut glib::gobject_ffi::GObject);
            let session_ptr = (self.api.new)(identity_ptr, cookie_c.as_ptr());
            if session_ptr.is_null() {
                return;
            }
            let session: glib::Object =
                from_glib_full(session_ptr as *mut glib::gobject_ffi::GObject);

            let weak = Rc::downgrade(self);
            session.connect_local("request", false, move |values| {
                let request = values.get(1).and_then(|value| value.get::<String>().ok());
                if let Some(agent) = weak.upgrade() {
                    agent.requested(token, request.as_deref().unwrap_or_default());
                }
                None
            });
            let weak = Rc::downgrade(self);
            session.connect_local("show-error", false, move |values| {
                let text = values.get(1).and_then(|value| value.get::<String>().ok());
                if let Some(agent) = weak.upgrade() {
                    agent.show_message(token, text.as_deref().unwrap_or_default());
                }
                None
            });
            let weak = Rc::downgrade(self);
            session.connect_local("show-info", false, move |values| {
                let text = values.get(1).and_then(|value| value.get::<String>().ok());
                if let Some(agent) = weak.upgrade() {
                    agent.show_message(token, text.as_deref().unwrap_or_default());
                }
                None
            });
            let weak = Rc::downgrade(self);
            session.connect_local("completed", false, move |values| {
                let gained = values
                    .get(1)
                    .and_then(|value| value.get::<bool>().ok())
                    .unwrap_or(false);
                if let Some(agent) = weak.upgrade() {
                    agent.completed(token, gained);
                }
                None
            });

            if let Some(current) = self.current.borrow_mut().as_mut() {
                if current.token == token {
                    current.session = Some(session.clone());
                    current.identity = Some(identity);
                    current.ready.set(false);
                }
            }
            (self.api.initiate)(session.as_ptr() as *mut c_void);
        }
    }

    /// The helper is ready for a password.
    fn requested(self: &Rc<Self>, token: u64, request: &str) {
        let pending = {
            let mut current = self.current.borrow_mut();
            let Some(current) = current.as_mut() else {
                return;
            };
            if current.token != token {
                return;
            }
            current.ready.set(true);
            current.pending.borrow_mut().take()
        };

        let label = request.trim().trim_end_matches(':');
        if !label.is_empty() && !label.eq_ignore_ascii_case("password") {
            self.entry.set_placeholder_text(Some(label));
        }
        self.entry.set_sensitive(true);
        self.authenticate.set_sensitive(true);
        self.entry.grab_focus();

        if let Some(password) = pending {
            self.send(token, password);
        }
    }

    fn show_message(&self, token: u64, text: &str) {
        let current = self.current.borrow();
        if current.as_ref().map(|current| current.token) != Some(token) {
            return;
        }
        self.error.set_text(text.trim());
    }

    /// Take the password in the field and give it to the helper.
    fn submit(self: &Rc<Self>) {
        let password = self.entry.text().to_string();
        if password.is_empty() {
            return;
        }

        let mut restart = false;
        let token;
        let mut ready = false;
        {
            let mut current = self.current.borrow_mut();
            let Some(current) = current.as_mut() else {
                return;
            };
            token = current.token;
            if current.session.is_none() {
                // The previous helper gave up. The next attempt is a new PAM
                // session, so the password waits for its request.
                *current.pending.borrow_mut() = Some(password.clone());
                restart = true;
            } else if current.ready.get() {
                ready = true;
            } else {
                *current.pending.borrow_mut() = Some(password.clone());
            }
        }

        if restart {
            self.begin_session();
        } else if ready {
            self.send(token, password);
        }
    }

    fn send(&self, token: u64, password: String) {
        self.error.set_text("");
        self.entry.set_sensitive(false);
        self.authenticate.set_sensitive(false);

        let current = self.current.borrow();
        let Some(current) = current.as_ref() else {
            return;
        };
        if current.token != token {
            return;
        }
        let Some(session) = current.session.as_ref() else {
            return;
        };
        let Ok(password) = CString::new(password) else {
            self.error.set_text("The password cannot contain a null character.");
            return;
        };
        unsafe {
            (self.api.response)(session.as_ptr() as *mut c_void, password.as_ptr());
        }
    }

    fn completed(self: &Rc<Self>, token: u64, gained: bool) {
        if self.current.borrow().as_ref().map(|current| current.token) != Some(token) {
            return;
        }
        if gained {
            self.finish();
            return;
        }
        // Keep the prompt up: a rejected password is worth another try. The
        // helper ended with the old session, so the next attempt starts a new
        // one.
        if let Some(current) = self.current.borrow_mut().as_mut() {
            current.session = None;
            current.identity = None;
            current.ready.set(false);
        }
        self.error
            .set_text("Authentication failed. Try again.");
        self.entry.set_text("");
        self.entry.set_sensitive(true);
        self.authenticate.set_sensitive(true);
        self.entry.grab_focus();
    }

    /// Answer a request that succeeded.
    fn finish(self: &Rc<Self>) {
        let current = self.current.borrow_mut().take();
        if let Some(current) = current {
            if let Some(invocation) = current.invocation {
                invocation.return_value(None);
            }
        }
        self.hide();
        self.show_next();
    }

    /// Answer a request that was taken back, by the person or by polkit.
    fn cancel_current(self: &Rc<Self>) {
        let current = self.current.borrow_mut().take();
        if let Some(current) = current {
            if let Some(session) = current.session.as_ref() {
                unsafe {
                    (self.api.cancel)(session.as_ptr() as *mut c_void);
                }
            }
            if let Some(invocation) = current.invocation {
                invocation.return_value(None);
            }
        }
        self.hide();
        self.show_next();
    }

    fn cancel(self: &Rc<Self>, cookie: &str) {
        let showing = self
            .current
            .borrow()
            .as_ref()
            .map(|current| current.cookie.clone());
        if showing.as_deref() == Some(cookie) {
            self.cancel_current();
        }
        let mut queue = self.queue.borrow_mut();
        let mut kept = VecDeque::with_capacity(queue.len());
        while let Some(request) = queue.pop_front() {
            if request.cookie == cookie {
                request.invocation.return_value(None);
            } else {
                kept.push_back(request);
            }
        }
        *queue = kept;
    }

    fn hide(&self) {
        self.window.set_visible(false);
        self.entry.set_text("");
        self.error.set_text("");
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    /// `RegisterAuthenticationAgent` takes `((sa{sv})ss)`; a subject built with
    /// the wrong shape is refused by the bus before polkit ever sees it.
    #[test]
    fn a_subject_is_a_type_and_a_details_dictionary() {
        let subjects = subjects();
        assert!(!subjects.is_empty(), "the agent must register something");
        for subject in &subjects {
            assert_eq!(subject.type_().as_str(), "(sa{sv})");
            assert!(subject.child_value(1).type_().as_str() == "a{sv}");
        }
    }

    /// The person at the keyboard is the one to ask, even when polkit lists
    /// other accounts first.
    #[test]
    fn the_callers_own_account_is_preferred() {
        let me = own_uid();
        let identities = glib::Variant::parse(
            Some(glib::VariantTy::new("a(sa{sv})").unwrap()),
            &format!(
                "[('unix-user', {{'uid': <uint32 {me}>}}), \
                  ('unix-user', {{'uid': <uint32 0>}})]"
            ),
        )
        .expect("a well-formed identity list");
        assert_eq!(first_user(&identities), Some(me));
    }

    /// An `auth_admin` action may offer only the administrator group. The
    /// prompt should still be for the local account, not be refused.
    #[test]
    fn a_group_only_identity_prompts_the_local_account() {
        let identities = glib::Variant::parse(
            Some(glib::VariantTy::new("a(sa{sv})").unwrap()),
            "[('unix-group', {'group': <uint32 10>})]",
        )
        .expect("a well-formed identity list");
        assert_eq!(first_user(&identities), Some(own_uid()));
    }
}
