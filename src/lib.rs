#![warn(rust_2018_idioms)]
#![allow(clippy::collapsible_match)]
// If no backend is enabled, a large portion of the codebase is unused.
// So silence this useless warning for the CI.
#![cfg_attr(
    not(any(feature = "winit", feature = "x11", feature = "udev")),
    allow(dead_code, unused_imports)
)]

pub mod background;
pub mod cursor;
pub mod desktop;
pub mod desktop_dbus;
pub mod dim;
pub mod drawing;
pub mod focus;
pub mod input_handler;
#[cfg(all(feature = "libei", feature = "udev"))]
pub mod libei;
pub mod output;
pub mod panel;
pub mod notifications;
pub mod panel_conf;
pub mod panel_ipc;
pub mod panel_proto;
pub mod render;
pub mod settings;
pub mod shell;
pub mod sound;
pub mod state;
pub mod text;
pub mod updates;
#[cfg(feature = "udev")]
pub mod udev;
#[cfg(feature = "winit")]
pub mod winit;
#[cfg(feature = "x11")]
pub mod x11;

pub use state::{AnvilState, ClientState};
