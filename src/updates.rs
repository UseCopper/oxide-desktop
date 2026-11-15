//! Run one PackageKit update transaction beside the panel.
//!
//! The panel starts this through `sudo -S`, writes the password to stdin, and
//! reads the status lines below from stdout. Running as root is what lets
//! PackageKit start a privileged transaction without another prompt.
//!
//! This deliberately does not shell out to `pkcon`: on PackageKit 1.4.0 its
//! update path crashes in libpackagekit-glib2 just after resolving the package
//! list, which is an instant "update failed" for the settings window. The
//! transaction API is also the interface the settings model already uses.

use std::{collections::HashMap, io::Write, sync::{Arc, Mutex}};

use gtk4::{
    gio::{self, prelude::*},
    glib,
};

const PACKAGEKIT: &str = "org.freedesktop.PackageKit";
const PACKAGEKIT_PATH: &str = "/org/freedesktop/PackageKit";
const TRANSACTION: &str = "org.freedesktop.PackageKit.Transaction";

/// No transaction flags: install normally.
///
/// The bit positions of `PkTransactionFlagEnum` differ between PackageKit
/// releases (1.4.0 has `ONLY_TRUSTED` at 1 and `SIMULATE` at 2), so a fixed
/// `1 << n` cannot mean the same thing everywhere. Zero leaves the backend
/// with its normal install behaviour and no simulate or download-only bit.
const TRANSACTION_FLAGS: u64 = 0;

/// The first line the panel waits for: sudo let us through.
const AUTHENTICATED: &str = "Authenticated";

/// Install `package_ids`, printing the panel's status protocol on stdout.
///
/// Returns a process exit code: zero when the transaction succeeded (or there
/// was nothing left to do), one when it failed or could not start.
pub fn run(package_ids: &[String]) -> i32 {
    if package_ids.is_empty() {
        eprintln!("No updates were selected.");
        return 2;
    }

    // Sudo has already run us by the time this line is reached. The panel
    // fades the password popup out on this line, so it has to be the first
    // thing on a successful start.
    say(AUTHENTICATED);

    let connection = match gio::bus_get_sync(gio::BusType::System, gio::Cancellable::NONE) {
        Ok(connection) => connection,
        Err(err) => {
            eprintln!("Could not reach the system bus: {err}");
            say("Status: Could not reach the package service");
            return 1;
        }
    };
    let path = match create_transaction(&connection) {
        Ok(path) => path,
        Err(message) => {
            eprintln!("{message}");
            say("Status: Could not start the update");
            return 1;
        }
    };

    let main_loop = glib::MainLoop::new(None, false);
    let exit_code = Arc::new(Mutex::new(None::<u32>));
    let error_text = Arc::new(Mutex::new(String::new()));
    let call_error = Arc::new(Mutex::new(String::new()));

    let loop_for_signals = main_loop.clone();
    let exit_for_signals = exit_code.clone();
    let error_for_signals = error_text.clone();
    let signals = connection.subscribe_to_signal(
        Some(PACKAGEKIT),
        Some(TRANSACTION),
        None,
        Some(&path),
        None,
        gio::DBusSignalFlags::NONE,
        move |signal| match signal.signal_name {
            "Finished" => {
                if let Some((code,)) = signal.parameters.get::<(u32,)>() {
                    *exit_for_signals.lock().unwrap() = Some(code);
                }
                loop_for_signals.quit();
            }
            "ErrorDetails" => {
                if let Some((text,)) = signal.parameters.get::<(String,)>() {
                    let mut current = error_for_signals.lock().unwrap();
                    if !current.is_empty() {
                        current.push(' ');
                    }
                    current.push_str(&text);
                }
            }
            _ => {}
        },
    );

    let properties = connection.subscribe_to_signal(
        Some(PACKAGEKIT),
        Some("org.freedesktop.DBus.Properties"),
        Some("PropertiesChanged"),
        Some(&path),
        Some(TRANSACTION),
        gio::DBusSignalFlags::NONE,
        move |signal| {
            let Some((_interface, changed, _invalidated)) = signal.parameters.get::<(
                String,
                HashMap<String, glib::Variant>,
                Vec<String>,
            )>() else {
                return;
            };
            if let Some(status) = changed.get("Status").and_then(|value| value.get::<u32>()) {
                say(&format!("Status: {}", status_text(status)));
            }
            if let Some(percent) = changed
                .get("Percentage")
                .and_then(|value| value.get::<u32>())
            {
                say(&format!("Percentage: {percent}"));
            }
        },
    );

    let loop_for_call = main_loop.clone();
    let call_error_for_call = call_error.clone();
    connection.call(
        Some(PACKAGEKIT),
        &path,
        TRANSACTION,
        "InstallPackages",
        Some(&(TRANSACTION_FLAGS, package_ids.to_vec()).to_variant()),
        None,
        gio::DBusCallFlags::NONE,
        -1,
        gio::Cancellable::NONE,
        move |result| match result {
            Ok(_) => {}
            Err(err) => {
                *call_error_for_call.lock().unwrap() = err.message().to_string();
                loop_for_call.quit();
            }
        },
    );

    main_loop.run();
    drop(signals);
    drop(properties);

    let call_error = call_error.lock().map(|text| text.clone()).unwrap_or_default();
    if !call_error.is_empty() {
        eprintln!("{call_error}");
        return 1;
    }

    let code = exit_code
        .lock()
        .ok()
        .and_then(|guard| *guard)
        .unwrap_or(2);
    let details = error_text
        .lock()
        .map(|text| text.clone())
        .unwrap_or_default();
    if code == 1 || code == 10 {
        say("Status: Updates installed");
        return 0;
    }

    let message = if details.trim().is_empty() {
        exit_text(code)
    } else {
        details
    };
    eprintln!("{message}");
    say(&format!("Status: {}", exit_text(code)));
    1
}

fn create_transaction(connection: &gio::DBusConnection) -> Result<String, String> {
    let reply = connection
        .call_sync(
            Some(PACKAGEKIT),
            PACKAGEKIT_PATH,
            PACKAGEKIT,
            "CreateTransaction",
            None,
            Some(glib::VariantTy::new("(o)").map_err(|err| err.to_string())?),
            gio::DBusCallFlags::NONE,
            5_000,
            gio::Cancellable::NONE,
        )
        .map_err(|err| format!("PackageKit did not answer: {err}"))?;
    let (path,): (String,) = reply
        .get()
        .ok_or_else(|| "PackageKit returned no transaction".to_string())?;
    Ok(path)
}

fn say(line: &str) {
    let mut out = std::io::stdout().lock();
    let _ = writeln!(out, "{line}");
    let _ = out.flush();
}

fn status_text(status: u32) -> &'static str {
    match status {
        1 => "Waiting in queue",
        2 => "Setting up",
        3 => "Running",
        4 => "Querying packages",
        5 => "Getting information",
        6 => "Removing packages",
        7 => "Refreshing the cache",
        8 => "Downloading",
        9 => "Installing",
        10 => "Updating",
        11 => "Cleaning up",
        12 => "Obsoleting packages",
        13 => "Resolving dependencies",
        14 => "Checking signatures",
        15 => "Testing changes",
        16 => "Committing",
        17 => "Requesting",
        18 => "Finished",
        19 => "Cancelling",
        20 => "Downloading repository information",
        21 => "Downloading package list",
        22 => "Downloading file list",
        23 => "Downloading changelogs",
        24 => "Downloading groups",
        25 => "Downloading update information",
        26 => "Repackaging",
        27 => "Loading cache",
        28 => "Scanning applications",
        29 => "Generating package list",
        30 => "Waiting for the package lock",
        31 => "Waiting for authentication",
        32 => "Scanning processes",
        33 => "Checking executables",
        34 => "Checking libraries",
        35 => "Copying files",
        36 => "Running package hooks",
        _ => "Working",
    }
}

fn exit_text(code: u32) -> String {
    match code {
        1 => "Updates installed".to_string(),
        2 => "The package manager reported a failure.".to_string(),
        3 => "The update was cancelled.".to_string(),
        4 => "A signing key is required.".to_string(),
        5 => "A license must be accepted.".to_string(),
        6 => "The update was stopped.".to_string(),
        7 => "A media change is required.".to_string(),
        8 => "The packages are not trusted.".to_string(),
        9 => "The update was cancelled for a more important task.".to_string(),
        10 => "There was nothing to do.".to_string(),
        11 => "The package database needs repair.".to_string(),
        other => format!("The update exited with code {other}."),
    }
}
