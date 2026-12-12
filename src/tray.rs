//! System tray: a StatusNotifierWatcher for the compositor.
//!
//! Tray clients register with the standard D-Bus watcher on the session bus.
//! The panel receives the resulting list over its own socket as text frames;
//! it never has to speak D-Bus itself. Activation travels back the same way.

use std::collections::HashMap;
use std::path::Path;
use std::sync::{Mutex, OnceLock};

const WATCHER_NAME: &str = "org.freedesktop.StatusNotifierWatcher";
const WATCHER_PATH: &str = "/StatusNotifierWatcher";
const ITEM_INTERFACE: &str = "org.freedesktop.StatusNotifierItem";
const ITEM_PATH: &str = "/org/freedesktop/StatusNotifierItem";

const WATCHER_XML: &str = r#"
<node>
  <interface name='org.freedesktop.StatusNotifierWatcher'>
    <method name='RegisterStatusNotifierItem'>
      <arg type='s' name='serviceOrPath' direction='in'/>
    </method>
    <method name='RegisterStatusNotifierHost'>
      <arg type='s' name='service' direction='in'/>
    </method>
    <property name='RegisteredStatusNotifierItems' type='as' access='read'/>
    <property name='IsStatusNotifierHostRegistered' type='b' access='read'/>
    <property name='ProtocolVersion' type='i' access='read'/>
  </interface>
</node>
"#;

#[derive(Clone, Debug)]
pub struct TrayItem {
    /// Stable short id used on the panel socket and in panel.conf.
    pub id: String,
    /// Bus name to call for activation.
    pub service: String,
    /// Object path of the item on `service`.
    pub path: String,
    /// Icon theme name, or an absolute path to an icon file.
    pub icon: String,
    /// Tooltip text.
    pub title: String,
}

static ITEMS: OnceLock<Mutex<Vec<TrayItem>>> = OnceLock::new();
static CHANGED: Mutex<bool> = Mutex::new(false);
static STARTED: std::sync::atomic::AtomicBool = std::sync::atomic::AtomicBool::new(false);

fn items() -> &'static Mutex<Vec<TrayItem>> {
    ITEMS.get_or_init(|| Mutex::new(Vec::new()))
}

fn mark_changed() {
    if let Ok(mut changed) = CHANGED.lock() {
        *changed = true;
    }
}

/// Take the change flag so a frame is sent once per registration batch.
pub fn take_changed() -> bool {
    match CHANGED.lock() {
        Ok(mut changed) => std::mem::take(&mut *changed),
        Err(_) => false,
    }
}

pub fn snapshot() -> Vec<TrayItem> {
    match items().lock() {
        Ok(list) => list.clone(),
        Err(_) => Vec::new(),
    }
}

/// Ask an item to show itself. Called for a click in the panel's tray row.
pub fn activate(id: &str) {
    let target = match items().lock() {
        Ok(list) => list
            .iter()
            .find(|item| item.id == id)
            .map(|item| (item.service.clone(), item.path.clone())),
        Err(_) => None,
    };
    let Some((service, path)) = target else { return };
    let connection = match gio::bus_get_sync(gio::BusType::Session, gio::Cancellable::NONE) {
        Ok(connection) => connection,
        Err(_) => return,
    };
    let _ = connection.call_sync(
        Some(&service),
        &path,
        ITEM_INTERFACE,
        "Activate",
        None,
        None,
        gio::DBusCallFlags::NONE,
        3000,
        gio::Cancellable::NONE,
    );
}

fn item_id(service: &str) -> String {
    service
        .trim_start_matches(':')
        .chars()
        .filter(|c| c.is_ascii_alphanumeric() || *c == '.' || *c == '_')
        .take(64)
        .collect()
}

/// A short id that is stable for an item and unique among the current ones.
///
/// Sanitizing can fold two different bus names onto one id (`:1.5` and a
/// well-known `1.5`), so a collision gets a numeric suffix instead of the
/// second item silently replacing the first.
fn unique_id(list: &[TrayItem], base: &str) -> String {
    if !list.iter().any(|known| known.id == base) {
        return base.to_string();
    }
    for suffix in 2u32.. {
        let candidate = format!("{base}-{suffix}");
        if !list.iter().any(|known| known.id == candidate) {
            return candidate;
        }
    }
    unreachable!("an unused suffix always exists")
}

fn read_item(connection: &gio::DBusConnection, service: &str, path: &str) -> Option<TrayItem> {
    let reply = connection
        .call_sync(
            Some(service),
            path,
            "org.freedesktop.DBus.Properties",
            "GetAll",
            Some(&glib::Variant::from((ITEM_INTERFACE,))),
            None,
            gio::DBusCallFlags::NONE,
            2000,
            gio::Cancellable::NONE,
        )
        .ok()?;
    let (properties,): (HashMap<String, glib::Variant>,) =
        reply.get()?;
    let string = |key: &str| -> String {
        properties
            .get(key)
            .and_then(|value| value.get::<String>())
            .unwrap_or_default()
    };
    let name = string("IconName");
    let theme = string("IconThemePath");
    let icon = if name.starts_with('/') {
        name
    } else if name.is_empty() {
        String::new()
    } else if !theme.is_empty() {
        let base = Path::new(&theme);
        let svg = base.join(format!("{name}.svg"));
        let png = base.join(format!("{name}.png"));
        if svg.exists() {
            svg.to_string_lossy().into_owned()
        } else if png.exists() {
            png.to_string_lossy().into_owned()
        } else {
            name
        }
    } else {
        name
    };
    Some(TrayItem {
        id: item_id(service),
        service: service.to_string(),
        path: path.to_string(),
        icon,
        title: string("Title"),
    })
}

fn register(connection: gio::DBusConnection) -> Option<gio::SignalSubscription> {
    let node = match gio::DBusNodeInfo::for_xml(WATCHER_XML) {
        Ok(node) => node,
        Err(err) => {
            tracing::warn!(%err, "could not describe the tray watcher");
            return None;
        }
    };
    let Some(interface) = node.lookup_interface(WATCHER_NAME) else {
        return None;
    };
    let registration = connection
        .register_object(WATCHER_PATH, &interface)
        .method_call(
            |connection, sender, _path, _interface, method, parameters, invocation| {
                if method == "RegisterStatusNotifierItem" {
                    // The argument is either a bus name or an object path. A
                    // path belongs to the sender's own connection, so the
                    // service is the sender and the item lives at that path.
                    let argument = parameters.child_get::<String>(0);
                    let (service, path) = if argument.starts_with('/') {
                        (sender.unwrap_or("").to_string(), argument)
                    } else {
                        (argument, ITEM_PATH.to_string())
                    };
                    if !service.is_empty() {
                        if let Some(mut item) = read_item(&connection, &service, &path) {
                            if let Ok(mut list) = items().lock() {
                                if !list
                                    .iter()
                                    .any(|known| known.service == service && known.path == path)
                                {
                                    item.id = unique_id(&list, &item.id);
                                    list.push(item);
                                }
                            }
                            mark_changed();
                        } else {
                            tracing::warn!(%service, %path, "tray: could not read the item");
                        }
                    }
                    invocation.return_value(None);
                } else {
                    // RegisterStatusNotifierHost, and anything the interface
                    // does not define: there is nothing to do but answer.
                    invocation.return_value(None);
                }
            },
        )
        .property(|_connection, _sender, _path, _interface, property| match property {
            "RegisteredStatusNotifierItems" => {
                let ids = items()
                    .lock()
                    .map(|list| list.iter().map(|item| item.id.clone()).collect::<Vec<_>>())
                    .unwrap_or_default();
                glib::Variant::from(ids)
            }
            "IsStatusNotifierHostRegistered" => glib::Variant::from(true),
            "ProtocolVersion" => glib::Variant::from(0i32),
            _ => glib::Variant::from(false),
        })
        .build();
    if let Err(err) = registration {
        tracing::warn!(%err, "could not register the tray watcher");
        return None;
    }

    // Items come and go with their client's bus name; without this, an app
    // that exits leaves its icon behind until the watcher restarts.
    let subscription = connection.subscribe_to_signal(
        Some("org.freedesktop.DBus"),
        Some("org.freedesktop.DBus"),
        Some("NameOwnerChanged"),
        Some("/org/freedesktop/DBus"),
        None,
        gio::DBusSignalFlags::NONE,
        |signal| {
            let Some((name, _old, new)) = signal.parameters.get::<(String, String, String)>()
            else {
                return;
            };
            if !new.is_empty() {
                return;
            }
            let removed = match items().lock() {
                Ok(mut list) => {
                    let before = list.len();
                    list.retain(|item| item.service != name);
                    before != list.len()
                }
                Err(_) => false,
            };
            if removed {
                mark_changed();
            }
        },
    );
    Some(subscription)
}

/// Own the watcher name on a thread with a live GLib main context. Without an
/// iterated context Gio never actually claims the bus name. Safe to call twice.
pub fn start() {
    if STARTED.swap(true, std::sync::atomic::Ordering::SeqCst) {
        return;
    }
    let spawned = std::thread::Builder::new()
        .name("oxide-tray".to_string())
        .spawn(|| {
            let context = glib::MainContext::new();
            let _ = context.with_thread_default(|| {
                let connection = match gio::bus_get_sync(
                    gio::BusType::Session,
                    gio::Cancellable::NONE,
                ) {
                    Ok(connection) => connection,
                    Err(err) => {
                        tracing::warn!(%err, "tray: no session bus");
                        return;
                    }
                };
                // Held for the life of the loop: dropping it unsubscribes.
                let _subscription = register(connection.clone());
                let _owner = gio::bus_own_name_on_connection(
                    &connection,
                    WATCHER_NAME,
                    gio::BusNameOwnerFlags::NONE,
                    |_connection, _name| mark_changed(),
                    |_connection, _name| {
                        if let Ok(mut list) = items().lock() {
                            list.clear();
                        }
                        mark_changed();
                    },
                );
                glib::MainLoop::new(Some(&context), false).run();
            });
        });
    if let Err(err) = spawned {
        STARTED.store(false, std::sync::atomic::Ordering::SeqCst);
        tracing::warn!(%err, "tray: could not start the watcher");
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn item(id: &str) -> TrayItem {
        TrayItem {
            id: id.to_string(),
            service: String::new(),
            path: String::new(),
            icon: String::new(),
            title: String::new(),
        }
    }

    #[test]
    fn a_colliding_id_gets_a_suffix_instead_of_replacing_the_first() {
        assert_eq!(unique_id(&[], "1.5"), "1.5");
        let list = vec![item("1.5")];
        assert_eq!(unique_id(&list, "1.5"), "1.5-2");
        let list = vec![item("1.5"), item("1.5-2")];
        assert_eq!(unique_id(&list, "1.5"), "1.5-3");
        assert_eq!(unique_id(&list, "other"), "other");
    }
}
