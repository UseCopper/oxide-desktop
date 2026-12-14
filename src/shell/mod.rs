use std::cell::RefCell;
use std::time::{Duration, Instant};

#[cfg(feature = "xwayland")]
use smithay::xwayland::XWaylandClientData;

#[cfg(feature = "udev")]
use smithay::wayland::drm_syncobj::DrmSyncobjCachedState;

use smithay::{
    backend::renderer::utils::on_commit_buffer_handler,
    desktop::{
        LayerSurface, PopupKind, PopupManager, Space, WindowSurface, WindowSurfaceType,
        layer_map_for_output, space::SpaceElement,
    },
    input::pointer::{CursorImageStatus, CursorImageSurfaceData},
    output::Output,
    reexports::{
        calloop::Interest,
        wayland_protocols::xdg::shell::server::xdg_toplevel,
        wayland_server::{
            Client, Resource,
            protocol::{wl_buffer::WlBuffer, wl_output, wl_surface::WlSurface},
        },
    },
    utils::{IsAlive, Logical, Point, Rectangle, SERIAL_COUNTER, Serial, Size},
    wayland::{
        buffer::BufferHandler,
        compositor::{
            BufferAssignment, CompositorClientState, CompositorHandler, CompositorState, SurfaceAttributes,
            TraversalAction, add_blocker, add_pre_commit_hook, get_parent, is_sync_subsurface, with_states,
            with_surface_tree_upward,
        },
        dmabuf::get_dmabuf,
        shell::{
            wlr_layer::{
                Layer, LayerSurface as WlrLayerSurface, LayerSurfaceData, WlrLayerShellHandler,
                WlrLayerShellState,
            },
            xdg::{XdgToplevelSurfaceData},
        },
    },
};

use crate::{
    ClientState,
    focus::KeyboardFocusTarget,
    state::{AnvilState, Backend},
};

pub(crate) mod animation;
mod capture;
mod element;
mod geometry;
mod grabs;
mod snap;
pub(crate) mod ssd;
#[cfg(feature = "xwayland")]
mod x11;
mod xdg;

pub use self::animation::*;
pub use self::capture::*;
pub use self::element::*;
pub use self::geometry::*;
pub use self::grabs::*;
pub use self::snap::*;

use self::ssd::{
    BORDER_WIDTH, CLOSE_TIMEOUT, HEADER_BAR_HEIGHT, RelativeGeometry, Restore, Snap, VisibilityState,
};

use self::xdg::{decorated_content_size, handle_toplevel_commit, undecorated_content_size};

#[derive(Default)]
pub struct FullscreenSurface(RefCell<Option<WindowElement>>);

impl FullscreenSurface {
    pub fn set(&self, window: WindowElement) {
        *self.0.borrow_mut() = Some(window);
    }

    pub fn get(&self) -> Option<WindowElement> {
        let mut window = self.0.borrow_mut();
        if window.as_ref().map(|w| !w.alive()).unwrap_or(false) {
            *window = None;
        }
        window.clone()
    }

    pub fn clear(&self) -> Option<WindowElement> {
        self.0.borrow_mut().take()
    }
}

impl<BackendData: Backend> BufferHandler for AnvilState<BackendData> {
    fn buffer_destroyed(&mut self, _buffer: &WlBuffer) {}
}

impl<BackendData: Backend> CompositorHandler for AnvilState<BackendData> {
    fn compositor_state(&mut self) -> &mut CompositorState {
        &mut self.compositor_state
    }
    fn client_compositor_state<'a>(&self, client: &'a Client) -> &'a CompositorClientState {
        #[cfg(feature = "xwayland")]
        if let Some(state) = client.get_data::<XWaylandClientData>() {
            return &state.compositor_state;
        }
        if let Some(state) = client.get_data::<ClientState>() {
            return &state.compositor_state;
        }
        panic!("Unknown client data type")
    }

    fn new_surface(&mut self, surface: &WlSurface) {
        add_pre_commit_hook::<Self, _>(surface, move |state, _dh, surface| {
            #[cfg(feature = "udev")]
            let mut acquire_point = None;
            let maybe_dmabuf = with_states(surface, |surface_data| {
                #[cfg(feature = "udev")]
                acquire_point.clone_from(
                    &surface_data
                        .cached_state
                        .get::<DrmSyncobjCachedState>()
                        .pending()
                        .acquire_point,
                );
                surface_data
                    .cached_state
                    .get::<SurfaceAttributes>()
                    .pending()
                    .buffer
                    .as_ref()
                    .and_then(|assignment| match assignment {
                        BufferAssignment::NewBuffer(buffer) => get_dmabuf(buffer).cloned().ok(),
                        _ => None,
                    })
            });
            if let Some(dmabuf) = maybe_dmabuf {
                #[cfg(feature = "udev")]
                if let Some(acquire_point) = acquire_point {
                    if let Ok((blocker, source)) = acquire_point.generate_blocker() {
                        let Some(client) = surface.client() else {
                            return;
                        };
                        let res = state.handle.insert_source(source, move |_, _, data| {
                            let dh = data.display_handle.clone();
                            data.client_compositor_state(&client).blocker_cleared(data, &dh);
                            Ok(())
                        });
                        if res.is_ok() {
                            add_blocker(surface, blocker);
                            return;
                        }
                    }
                }
                if let Ok((blocker, source)) = dmabuf.generate_blocker(Interest::READ) {
                    if let Some(client) = surface.client() {
                        let res = state.handle.insert_source(source, move |_, _, data| {
                            let dh = data.display_handle.clone();
                            data.client_compositor_state(&client).blocker_cleared(data, &dh);
                            Ok(())
                        });
                        if res.is_ok() {
                            add_blocker(surface, blocker);
                        }
                    }
                }
            }
        });
    }

    fn commit(&mut self, surface: &WlSurface) {
        on_commit_buffer_handler::<Self>(surface);
        self.backend_data.early_import(surface);
        // A toplevel learns its app id from its first commit, not from the
        // xdg_toplevel object: this is the first moment the panel can be
        // recognised for what it is.
        self.note_panel_appearance(surface);
        self.note_lock_appearance(surface);

        // A layer surface that is hidden rather than destroyed — the panel's app
        // menu closing itself — commits with no buffer and lives on as a protocol
        // object. The keyboard must not stay on a surface nobody can see, or the
        // next keystroke is swallowed by an invisible window instead of going to
        // the one in front.
        let holds_keyboard = self
            .seat
            .get_keyboard()
            .and_then(|keyboard| keyboard.current_focus())
            .map(|focus| {
                matches!(
                    focus,
                    KeyboardFocusTarget::LayerSurface(layer) if layer.wl_surface() == surface
                )
            })
            .unwrap_or(false);
        if holds_keyboard
            && !with_states(surface, |states| {
                states
                    .cached_state
                    .get::<SurfaceAttributes>()
                    .current()
                    .buffer
                    .is_some()
            })
        {
            // The topmost ordinary window: the front of the stack is the
            // panel, and focusing that would hand the keyboard to the bar.
            let next = self
                .space
                .elements()
                .rev()
                .find(|element| !is_panel_window(element))
                .cloned();
            match next {
                Some(window) => self.focus_window(&window),
                None => {
                    if let Some(keyboard) = self.seat.get_keyboard() {
                        keyboard.set_focus(self, None, SERIAL_COUNTER.next_serial());
                    }
                }
            }
        }

        if !is_sync_subsurface(surface) {
            let mut root = surface.clone();
            while let Some(parent) = get_parent(&root) {
                root = parent;
            }
            if let Some(window) = self.window_for_surface(&root) {
                window.0.on_commit();
                // Mark the contents as changed, so the panel's preview of this
                // window is worth re-rendering.
                window.decoration_state().content_generation += 1;
                // Keep the buffers the client just committed alive, so an
                // app-triggered close can be drawn from them after the surface
                // is gone. This is a cheap `Arc` clone per surface, not a GPU
                // copy. Done for any surface in the window so subsurface content
                // (e.g. Firefox) is captured too.
                if let Some(frame) = capture_surface_tree(&root) {
                    window.set_last_frame(frame);
                }

                // X11 windows have no Wayland resize pipeline: only refresh
                // their frame cache (done above) and skip the toplevel path.
                if &root == surface && window.is_wayland() {
                    // Snapshot the resize state here, after
                    // `on_commit_buffer_handler`/`Window::on_commit` have refreshed
                    // the render surface size and bounding box. Post-commit hooks
                    // run *before* this handler in Smithay, so snapshotting there
                    // would read the previous commit's size and let the SSD frame
                    // lead the client buffer by one frame.
                    handle_toplevel_commit(&mut self.space, surface);

                    let buffer_offset = with_states(surface, |states| {
                        states
                            .cached_state
                            .get::<SurfaceAttributes>()
                            .current()
                            .buffer_delta
                            .take()
                    });

                    if let Some(buffer_offset) = buffer_offset
                        && let Some(current_loc) = self.space.element_location(&window)
                    {
                        // Relocated, not re-mapped: `map_element` re-appends
                        // the window to the front of the stack, so a window
                        // mid-resize would jump above the one the user just
                        // raised and every focused window would read as
                        // focused-but-covered. A commit only moves the
                        // window; it does not reorder the desktop.
                        self.space.relocate_element(&window, current_loc + buffer_offset);
                    }
                }
            }
        }
        self.popups.commit(surface);

        if matches!(&self.cursor_status, CursorImageStatus::Surface(cursor_surface) if cursor_surface == surface)
        {
            with_states(surface, |states| {
                let cursor_image_attributes = states.data_map.get::<CursorImageSurfaceData>();

                if let Some(Ok(mut cursor_image_attributes)) =
                    cursor_image_attributes.map(|attrs| attrs.lock())
                {
                    let buffer_delta = states
                        .cached_state
                        .get::<SurfaceAttributes>()
                        .current()
                        .buffer_delta
                        .take();
                    if let Some(buffer_delta) = buffer_delta {
                        tracing::trace!(hotspot = ?cursor_image_attributes.hotspot, ?buffer_delta, "decrementing cursor hotspot");
                        cursor_image_attributes.hotspot -= buffer_delta;
                    }
                }
            });
        }

        if matches!(&self.dnd_icon, Some(icon) if &icon.surface == surface)
            && let Some(dnd_icon) = self.dnd_icon.as_mut()
        {
            with_states(&dnd_icon.surface, |states| {
                let buffer_delta = states
                    .cached_state
                    .get::<SurfaceAttributes>()
                    .current()
                    .buffer_delta
                    .take()
                    .unwrap_or_default();
                tracing::trace!(offset = ?dnd_icon.offset, ?buffer_delta, "moving dnd offset");
                dnd_icon.offset += buffer_delta;
            });
        }

        ensure_initial_configure(surface, &self.space, &mut self.popups)
    }
}

impl<BackendData: Backend> WlrLayerShellHandler for AnvilState<BackendData> {
    fn shell_state(&mut self) -> &mut WlrLayerShellState {
        &mut self.layer_shell_state
    }

    fn new_layer_surface(
        &mut self,
        surface: WlrLayerSurface,
        wl_output: Option<wl_output::WlOutput>,
        _layer: Layer,
        namespace: String,
    ) {
        let Some(output) = wl_output
            .as_ref()
            .and_then(Output::from_resource)
            .or_else(|| self.space.outputs().next().cloned())
        else {
            tracing::warn!("Dropping layer surface with no output available");
            return;
        };
        let mut map = layer_map_for_output(&output);
        if let Err(err) = map.map_layer(&LayerSurface::new(surface, namespace)) {
            tracing::warn!(?err, "Failed to map layer surface");
        }
    }

    fn layer_destroyed(&mut self, surface: WlrLayerSurface) {
        // A layer that holds the keyboard — an exclusive one, like the panel's app
        // menu — must hand it back when it goes, or the keyboard is left pointing at
        // a surface that no longer exists and the next keystroke goes nowhere.
        let held_keyboard = self
            .seat
            .get_keyboard()
            .and_then(|keyboard| keyboard.current_focus())
            .map(|focus| {
                matches!(
                    focus,
                    KeyboardFocusTarget::LayerSurface(layer)
                        if layer.wl_surface() == surface.wl_surface()
                )
            })
            .unwrap_or(false);
        if let Some((mut map, layer)) = self.space.outputs().find_map(|o| {
            let map = layer_map_for_output(o);
            let layer = map
                .layers()
                .find(|&layer| layer.layer_surface() == &surface)
                .cloned();
            layer.map(|layer| (map, layer))
        }) {
            map.unmap_layer(&layer);
        }
        if held_keyboard {
            // The window at the front is the one the hand was last working in, and
            // focusing it also raises it, so this is the same door every other focus
            // takes. Skipping the panel: it sits at the front of the stack but the
            // keyboard belongs to an ordinary window.
            let next = self
                .space
                .elements()
                .rev()
                .find(|element| !is_panel_window(element))
                .cloned();
            match next {
                Some(window) => self.focus_window(&window),
                None => {
                    if let Some(keyboard) = self.seat.get_keyboard() {
                        keyboard.set_focus(self, None, SERIAL_COUNTER.next_serial());
                    }
                }
            }
        }
    }
}

/// The height of the desktop's bar, in logical pixels.
///
/// The Qt panel draws its own bar and the compositor reserves this strip for
/// it; the two numbers are the same contract, written here because the
/// compositor is what lays windows out around it.
pub const PANEL_HEIGHT: i32 = 40;

/// The bar's own fill: the same colour the Qt panel's stylesheet uses.
pub const BAR_PANEL: (u8, u8, u8) = (32, 32, 32);
pub const BAR_PANEL_ALPHA: f32 = 0.82;

/// Whether this is the desktop's own panel.
///
/// The panel is a Qt application like any other client — it draws the bar,
/// menus, dialogs and notification cards in one window — so the compositor is
/// what makes it furniture: undecorated, pinned over its output, kept at the
/// front, never focused by a click, and absent from the task list, the switcher
/// and the session's list of apps to close. Keyboard focus reaches it only when
/// the panel asks for it (`grab`), which is how the launcher's search field and
/// the password prompt get their keys.
pub(crate) fn is_panel_window(window: &WindowElement) -> bool {
    window
        .app_id()
        .is_some_and(|app_id| app_id.eq_ignore_ascii_case("org.oxide.Panel"))
}

/// The whole desktop: every output's geometry, unioned.
///
/// Not the work area, which excludes the panel's strip and any dock. A lock
/// screen has to cover the bar too, so this is the rectangle it is given.
pub(crate) fn desktop_bounds(space: &Space<WindowElement>) -> Option<Rectangle<i32, Logical>> {
    let mut bounds: Option<Rectangle<i32, Logical>> = None;
    for output in space.outputs() {
        let Some(geometry) = space.output_geometry(output) else {
            continue;
        };
        bounds = Some(match bounds {
            None => geometry,
            Some(current) => {
                let x = current.loc.x.min(geometry.loc.x);
                let y = current.loc.y.min(geometry.loc.y);
                let right =
                    (current.loc.x + current.size.w).max(geometry.loc.x + geometry.size.w);
                let bottom =
                    (current.loc.y + current.size.h).max(geometry.loc.y + geometry.size.h);
                Rectangle::new(Point::from((x, y)), Size::from((right - x, bottom - y)))
            }
        });
    }
    bounds
}

/// Whether this is the lock screen.
///
/// The lock is a Qt application like the panel, and this app id is what makes
/// its window the lock rather than another window: while it is up, nothing
/// else may take the keyboard.
pub(crate) fn is_lock_window(window: &WindowElement) -> bool {
    window
        .app_id()
        .is_some_and(|app_id| app_id.eq_ignore_ascii_case("org.oxide.Lock"))
}

/// Whether this is the settings utility, which stays a floating window.
pub(crate) fn is_settings_window(window: &WindowElement) -> bool {
    window.app_id().is_some_and(|app_id| {
        let app_id = app_id.to_ascii_lowercase();
        app_id == "org.oxide.settings" || app_id.contains("settings")
    })
}

impl<BackendData: Backend> AnvilState<BackendData> {
    /// Focus a window, and bring it to the front while at it.
    ///
    /// Focusing and raising were split apart across the call sites that grant
    /// focus — the click path raised and focused, a new window relied on its
    /// map having put it on top, and a self-activating app was raised without
    /// being focused — and a window could end up holding the keyboard while
    /// sitting underneath another one, on SSD and CSD alike. This is the one
    /// door: whoever focuses a window also raises it to the front, which also
    /// moves the activated state off every other window the way the window's
    /// own frame reads it (ssd or csd). No exceptions, no separate raise call,
    /// and no site that focuses without this.
    /// Whether the session is locked.
    ///
    /// A latch, not a window scan: once a lock window has been seen the
    /// session stays locked until the panel says it is unlocked. A lock
    /// client that crashes must not hand the session back.
    pub fn is_locked(&self) -> bool {
        self.lock_engaged
    }

    /// Notice the lock window coming and going.
    ///
    /// The first frame a lock window is on screen latches the lock. When it
    /// goes, the time is noted but the latch stays: the panel's unlock is the
    /// only way back, and until then the compositor covers the session.
    pub fn tick_lock(&mut self, now: Instant) {
        if self.space.elements().any(is_lock_window) {
            // The first frame the lock exists is where the cover starts: the
            // compositor fades to black under it over LOCK_FADE, and the
            // client only has to draw the plate.
            if self.lock_curtain.is_none() {
                self.lock_curtain = Some(crate::dim::LockCurtain::start(now));
            }
            self.lock_engaged = true;
            self.lock_missing_since = None;
        } else if self.lock_engaged && self.lock_missing_since.is_none() {
            self.lock_missing_since = Some(now);
        }
        self.tick_lock_curtain(now);
    }

    /// Whether the lock process is gone but the session is still locked.
    ///
    /// The grace keeps a normal unlock from flashing black: the lock window
    /// exits first, and the panel's unlock message follows within a poll.
    pub fn lock_fallback(&self, now: Instant) -> bool {
        self.lock_engaged
            && self.lock_missing_since.is_some_and(|since| {
                now.saturating_duration_since(since) >= Duration::from_secs(1)
            })
    }

    pub fn focus_window(&mut self, window: &WindowElement) {
        // While the lock screen is up it is the only thing that may hold the
        // keyboard: a client asking for focus, a new window arriving, or the
        // switcher must not get past it.
        if self.is_locked() && !is_lock_window(window) {
            return;
        }
        self.space.raise_element(window, true);
        // Focusing a window raises it, and the panel goes above anything that
        // is focused: it is the desktop's own row at the edge of the screen,
        // not another window in the pile.
        self.keep_panel_on_top();
        #[cfg(feature = "xwayland")]
        if let Some(surface) = window.0.x11_surface()
            && let Some(xwm) = self.xwm.as_mut()
        {
            let _ = xwm.raise_window(surface);
        }
        if let Some(keyboard) = self.seat.get_keyboard() {
            keyboard.set_focus(
                self,
                Some(window.clone().into()),
                SERIAL_COUNTER.next_serial(),
            );
        }
    }

    /// Apply the lock screen's rules the first time its app id is visible.
    ///
    /// Like the panel it mapped as an ordinary window before it had an id:
    /// decorated, placed under the pointer, and animated in. A lock is none of
    /// those. It is pinned to the layout origin, spans the whole desktop,
    /// takes no decoration, does not arrive, and owns the keyboard. The
    /// desktop stays drawn underneath it, which is what its fade is from.
    fn note_lock_appearance(&mut self, surface: &WlSurface) {
        let Some(window) = self.window_for_surface(surface) else {
            return;
        };
        if !is_lock_window(&window) {
            return;
        }
        let first = window.with_state(|state| {
            if state.lock_pinned {
                false
            } else {
                state.lock_pinned = true;
                true
            }
        });
        if first {
            // The lock exists: latch it before anything can ask again. From
            // here only the panel's unlock clears it.
            self.lock_engaged = true;
            self.lock_missing_since = None;
            if self.lock_curtain.is_none() {
                self.lock_curtain = Some(crate::dim::LockCurtain::start(Instant::now()));
            }
            tracing::info!(size = ?window.geometry().size, "lock screen recognised");
            window.set_ssd(false);
            self.space.unmap_elem(&window);
            // The whole desktop, every output unioned, not the work area: the
            // panel's strip is part of what the lock covers.
            let bounds = desktop_bounds(&self.space)
                .unwrap_or_else(|| Rectangle::new(Point::from((0, 0)), Size::from((0, 0))));
            self.space.map_element(window.clone(), bounds.loc, false);
            if let Some(toplevel) = window.0.toplevel() {
                toplevel.with_pending_state(|state| {
                    state.bounds = None;
                    state.size = Some(bounds.size);
                });
                toplevel.send_configure();
            }
            window.with_state(|state| {
                // It is already covering everything; a half-played open
                // transition would draw it somewhere else.
                state.visibility.open_pending = false;
                state.visibility.animation = None;
                state.visibility.minimizing = false;
                state.visibility.closing = false;
            });
        }

        // Every commit, not just the first: the ordinary window rules run
        // after this handler in the same commit, and they are what put the
        // lock in the work area the first time — its size arrived, so it was
        // "centred", and centring a desktop-sized window in the work area
        // moves it down by the panel's height. The lock is at the layout
        // origin and is never centred.
        window.with_state(|state| {
            state.center_when_sized = false;
            state.center_area = None;
        });
        if let Some(bounds) = desktop_bounds(&self.space)
            && self.space.element_location(&window) != Some(bounds.loc)
        {
            self.space.relocate_element(&window, bounds.loc);
        }
        self.space.raise_element(&window, true);
        self.focus_window(&window);
    }

    /// Put the lock screen back above every other window.
    ///
    /// A new window maps and raises itself without asking, and while the
    /// session is locked it must not end up over the lock. Cheap and
    /// idempotent, like [`Self::keep_panel_on_top`], and called from the same
    /// per-frame backstop.
    pub fn keep_lock_on_top(&mut self) {
        if !self.lock_engaged {
            return;
        }
        let mut above_lock = false;
        for window in self.space.elements().rev() {
            if is_lock_window(window) {
                break;
            }
            above_lock = true;
        }
        if !above_lock {
            return;
        }
        let locks: Vec<WindowElement> = self
            .space
            .elements()
            .filter(|window| is_lock_window(window))
            .cloned()
            .collect();
        for lock in locks {
            self.space.raise_element(&lock, false);
        }
    }

    /// Put the keyboard back on the front window after the lock lets go.
    pub fn refocus_after_lock(&mut self) {
        let next = self
            .space
            .elements()
            .rev()
            .find(|element| !is_panel_window(element) && !is_lock_window(element))
            .cloned();
        match next {
            Some(window) => self.focus_window(&window),
            None => {
                if let Some(keyboard) = self.seat.get_keyboard() {
                    keyboard.set_focus(self, None, SERIAL_COUNTER.next_serial());
                }
            }
        }
    }

    /// Apply the panel's rules the first time its app id is visible.
    ///
    /// The window mapped as an ordinary one — it had no id yet — so it was
    /// placed by the ordinary rules, took the keyboard when it arrived, and
    /// started an open transition. None of that is right for the desktop's own
    /// bar: it belongs at the output's origin, no application should lose the
    /// keyboard to it, and it does not arrive, it is simply there.
    fn note_panel_appearance(&mut self, surface: &WlSurface) {
        let Some(window) = self.window_for_surface(surface) else {
            return;
        };
        if !is_panel_window(&window) {
            return;
        }
        let first = window.with_state(|state| {
            if state.panel_pinned {
                false
            } else {
                state.panel_pinned = true;
                true
            }
        });
        let panel_output = self.space.outputs().next().cloned();
        let output_geometry = panel_output
            .as_ref()
            .and_then(|output| self.space.output_geometry(output));
        if first {
            // The strip belongs to the monitor the bar is on, not to every
            // monitor the compositor drives.
            set_panel_output(panel_output.as_ref().map(|output| output.name()));
            // It mapped as an ordinary window, because it had no app id yet.
            // Unmapping and remapping it at its output's origin is what clears
            // the place it was drawn as a decorated window (and damages it).
            tracing::info!(
                size = ?window.geometry().size,
                "panel window recognised"
            );
            self.space.unmap_elem(&window);
            let origin = output_geometry
                .map(|geometry| geometry.loc)
                .unwrap_or_default();
            self.space.map_element(window.clone(), origin, false);
            // It mapped while the compositor still thought it was an ordinary
            // window, so its bounds were the work area — the output *minus the
            // strip the panel itself reserves*. A 40px shorter panel cannot
            // reach a bottom bar's edge, and every dialog drawn inside it is
            // centred 20px off. The panel is the output's furniture, so it is
            // configured to the whole output.
            if let Some(geometry) = output_geometry
                && let Some(toplevel) = window.0.toplevel()
            {
                toplevel.with_pending_state(|state| {
                    state.bounds = Some(geometry.size);
                    state.size = Some(geometry.size);
                });
                toplevel.send_configure();
            }
        }
        window.set_ssd(false);
        window.with_state(|state| {
            // The window mapped as an ordinary one, so it may have an open
            // transition in flight — and a transition moves the window while
            // it plays. The bar does not arrive; it is simply there, and a
            // half-played animation would leave it drawn somewhere other than
            // where it is (and where its input region is).
            state.visibility.open_pending = false;
            state.visibility.animation = None;
            state.visibility.minimizing = false;
            state.visibility.closing = false;
        });
        let origin = self
            .space
            .outputs()
            .next()
            .and_then(|output| self.space.output_geometry(output))
            .map(|geometry| geometry.loc);
        if let Some(origin) = origin {
            if self.space.element_location(&window) != Some(origin) {
                self.space.relocate_element(&window, origin);
            }
        }
        if !self.panel_grab_active {
            let focused_panel = self
                .seat
                .get_keyboard()
                .and_then(|keyboard| keyboard.current_focus())
                .is_some_and(|focus| {
                    matches!(
                        focus,
                        KeyboardFocusTarget::Window(ref focused) if WindowElement(focused.clone()) == window
                    )
                });
            if focused_panel {
                let target = self
                    .space
                    .elements()
                    .rev()
                    .find(|element| !is_panel_window(element))
                    .cloned();
                if let Some(keyboard) = self.seat.get_keyboard() {
                    keyboard.set_focus(
                        self,
                        target.map(Into::into),
                        SERIAL_COUNTER.next_serial(),
                    );
                }
            }
        }
        self.keep_panel_on_top();
    }

    /// Put the panel back above every ordinary window.
    ///
    /// The panel is a normal toplevel with a normal place in the z-order, so
    /// anything that raises a window (focus, a new window, a client asking for
    /// attention) would otherwise cover the bar. This is cheap and idempotent:
    /// it walks the stack from the top and only re-raises the panels when an
    /// ordinary window has got above one. Called from every raise path and,
    /// as the backstop, once per frame before rendering.
    pub fn keep_panel_on_top(&mut self) {
        // The lock screen owns the front while it is up (or while the session
        // is still locked after it crashed): never raise the bar over it.
        if self.lock_engaged || self.space.elements().any(is_lock_window) {
            return;
        }
        let mut ordinary_above = false;
        let mut saw_ordinary = false;
        for window in self.space.elements().rev() {
            if is_panel_window(window) {
                if saw_ordinary {
                    ordinary_above = true;
                    break;
                }
            } else {
                saw_ordinary = true;
            }
        }
        if !ordinary_above {
            return;
        }
        let panels: Vec<WindowElement> = self
            .space
            .elements()
            .filter(|window| is_panel_window(window))
            .cloned()
            .collect();
        for panel in panels {
            self.space.raise_element(&panel, false);
        }
    }

    pub fn window_for_surface(&self, surface: &WlSurface) -> Option<WindowElement> {
        self.space
            .elements()
            .find(|window| {
                window.wl_surface().map(|s| &*s == surface).unwrap_or(false)
                    || window_is_x11_surface(window, surface)
            })
            .cloned()
    }

    /// Start an ease-out transition of `window` from its current geometry to
    /// the given content size and location. The client keeps drawing at its own
    /// pace; the frame and content are stretched to the animated rect until it
    /// catches up.
    /// A transition created while the window is being dragged never crossfades: the hand is
    /// on the window and its content is live under it, so there is nothing to fade *from* —
    /// and the frame a crossfade would capture is the one being replaced. A client can
    /// answer the configure before the next draw, which leaves that "before" picture holding
    /// the *after* content, stretched to the old size: a magnified ghost of the window
    /// drawn beside the real one. That is what a dragged window used to show.
    pub fn animate_window(
        &mut self,
        window: &WindowElement,
        target_content: Size<i32, Logical>,
        target_loc: Point<i32, Logical>,
    ) {
        let Some(start_loc) = self.space.element_location(window) else {
            return;
        };
        let start = WindowRect::from_geometry(start_loc, window.resize_content_size());
        let end = WindowRect::from_geometry(target_loc, target_content);
        if start.loc == end.loc && start.content == end.content {
            return;
        }
        let mut animation = WindowAnimation::new(start, end, WINDOW_ANIMATION_DURATION);
        if self.dragging_window.as_ref() == Some(window) {
            animation.set_snapshot_unavailable();
        }
        window.decoration_state().animation = Some(animation);
    }

    /// Record where a window a drag is about to move belongs on the desktop.
    ///
    /// Called when a hand picks a window up, before anything moves it: a drag
    /// carries the window under the pointer, so the place it is dropped in is
    /// the hand's and not the window's. A tiling or a maximize that follows the
    /// drag has to remember *this* place instead, or the window is put back
    /// where it was dropped rather than where it came from.
    ///
    /// Recorded once, on the way in; the drag forgets it again when it ends.
    pub fn remember_pickup(&self, window: &WindowElement) {
        let state = window.decoration_state();
        let restore = state.restore.clone();
        let snap = state.snap.map(|snap| snap.floating);
        // Released before reading the window's own geometry, which borrows the
        // same state.
        drop(state);
        let picked = picked_up_geometry(restore.as_ref(), snap, relative_geometry_of(&self.space, window));
        if let Some(picked) = picked {
            window.decoration_state().pickup = Some(picked);
        }
    }

    /// Record the place a drag is picking a window up from, when the drag knows
    /// the place itself.
    ///
    /// For a window whose floating geometry the compositor records itself there
    /// is nothing to pass: [`remember_pickup`](Self::remember_pickup) reads it.
    /// An X11 window's is the window manager's, so the drag reads it out of the
    /// old geometry saved when the window was maximized, and hands it here.
    /// `size` is the window's decorated size, as recorded geometry is measured.
    pub fn remember_pickup_from(
        &self,
        window: &WindowElement,
        loc: Point<i32, Logical>,
        size: Size<i32, Logical>,
    ) {
        let Some(area) =
            output_for_window(&self.space, window).and_then(|output| output_work_area(&self.space, &output))
        else {
            return;
        };
        window.decoration_state().pickup = Some(RelativeGeometry::capture(loc, size, area));
    }

    /// Forget where a drag picked its window up. Called when the drag ends, so
    /// that a later tiling or maximize of an untouched window — one nobody is
    /// carrying — records where that window actually is.
    pub fn forget_pickup(&self, window: &WindowElement) {
        window.decoration_state().pickup = None;
    }

    /// Aim an in-flight transition at where a drag wants the window.
    ///
    /// Returns whether there was one to aim, which is also the answer to "does
    /// the transition own the position this frame". The drag hands the window to
    /// the transition rather than moving it: the transition travels from where
    /// the window was — the corner a maximized one sat in — to where the hand
    /// has taken it, so the window arrives smoothly instead of appearing under
    /// the pointer. Having the drag move the window instead leaves it wherever
    /// the transition had reached, offset from the pointer by the travel that
    /// was left, which is further out the earlier the hand moves.
    fn aim_restore_animation(&mut self, window: &WindowElement, want: Point<f64, Logical>) -> bool {
        let mut state = window.decoration_state();
        match state.animation.as_mut() {
            Some(animation) => {
                animation.retarget_location(want);
                true
            }
            None => false,
        }
    }

    /// Start an unmaximize transition for a client-decorated window, whose
    /// restored size is chosen by the client and so isn't known yet. The window
    /// is frozen at its current (maximized) geometry, keeping the pre-maximize
    /// frame for the crossfade, and the commit handler fills in the final size
    /// with [`WindowAnimation::resolve_content`] once the client commits it.
    pub fn animate_client_unmaximize(
        &mut self,
        window: &WindowElement,
        target_loc: Point<i32, Logical>,
    ) {
        let Some(start_loc) = self.space.element_location(window) else {
            return;
        };
        let content = window.resize_content_size();
        let start = WindowRect::from_geometry(start_loc, content);
        // The size is the window's own until the client picks another: it travels at the size
        // it is, and shrinks once, when the client says what it is going to be. Guessing the
        // size it is coming back to made it shrink twice — towards a size nobody had chosen
        // yet, and then to the real one.
        let end = WindowRect::from_geometry(target_loc, content);
        let mut animation = WindowAnimation::new(start, end, WINDOW_ANIMATION_DURATION);
        animation.wait_for_content();
        if self.dragging_window.as_ref() == Some(window) {
            animation.set_snapshot_unavailable();
        }
        // Raise/activate without moving: the animation drives the location once
        // the client has chosen its size.
        self.space.map_element(window.clone(), start_loc, true);
        window.decoration_state().animation = Some(animation);
    }

    /// Resolve the snap target under `global`. `exclude` is the window being
    /// dragged: it is ignored when deciding whether the bottom half is
    /// occupied, which is what turns a top-edge slam into a top-half snap
    /// instead of fullscreen.
    pub fn snap_zone_at(
        &self,
        global: Point<f64, Logical>,
        exclude: Option<&WindowElement>,
    ) -> Option<SnapTarget> {
        // Settings is a small floating utility window. It must never be
        // tiled by an edge gesture or a move: on this compositor that path
        // has been resizing and repositioning it while it is being dragged.
        // The panel is not a window at all for this purpose.
        if exclude.is_some_and(|window| is_settings_window(window) || is_panel_window(window)) {
            return None;
        }
        let output = self.space.output_under(global).next().cloned()?;
        let area = output_work_area(&self.space, &output)?;
        let mut zone = snap::zone_at(area, global)?;
        if zone == SnapZone::TopHalf && !self.bottom_half_occupied(&output, area, exclude) {
            zone = SnapZone::Maximize;
        }
        Some(SnapTarget {
            output,
            area,
            zone,
        })
    }

    /// Whether any window other than `exclude` currently fills the bottom half
    /// of `area` on `output`.
    fn bottom_half_occupied(
        &self,
        output: &Output,
        area: Rectangle<i32, Logical>,
        exclude: Option<&WindowElement>,
    ) -> bool {
        const TOLERANCE: i32 = 4;
        let target = SnapZone::BottomHalf.rect(area);
        self.space.elements_for_output(output).any(|window| {
            if window.is_ghosting() || exclude == Some(window) {
                return false;
            }
            let Some(loc) = self.space.element_location(window) else {
                return false;
            };
            let size = window.geometry().size;
            (loc.x - target.loc.x).abs() <= TOLERANCE
                && (loc.y - target.loc.y).abs() <= TOLERANCE
                && (size.w - target.size.w).abs() <= TOLERANCE
                && (size.h - target.size.h).abs() <= TOLERANCE
        })
    }

    /// Record the snap zone under the pointer. Whenever the zone changes the
    /// dwell timer restarts and any preview starts fading out; the preview for
    /// the new zone is shown by [`Self::tick_snap_preview`] once the pointer
    /// has stayed there long enough.
    pub fn note_snap_target(&mut self, target: Option<SnapTarget>) {
        if self.snap_candidate.as_ref() == target.as_ref() {
            return;
        }
        self.snap_candidate = target;
        self.snap_candidate_since = Instant::now();
        // Fade out whatever was showing; the new zone fades in after the dwell.
        self.hide_snap_preview();
    }

    /// Fade every snap preview out.
    fn hide_snap_preview(&self) {
        for output in self.space.outputs() {
            if let Some(preview) = output.user_data().get::<SnapPreviewState>() {
                preview.hide();
            }
        }
    }

    /// Drop the snap candidate and fade the preview out.
    pub fn clear_snap_preview(&mut self) {
        self.snap_candidate = None;
        self.hide_snap_preview();
    }

    /// Advance the snap preview: show it once the pointer has dwelled in the
    /// current zone for long enough, and fade all previews toward their target.
    pub fn tick_snap_preview(&mut self, now: Instant) {
        let dwelled = self.snap_candidate.is_some()
            && now.saturating_duration_since(self.snap_candidate_since) >= SNAP_PREVIEW_DWELL;
        let show = if dwelled {
            self.snap_candidate.clone()
        } else {
            None
        };

        for output in self.space.outputs() {
            if let Some(target) = show.as_ref().filter(|target| target.output == *output) {
                output
                    .user_data()
                    .insert_if_missing(SnapPreviewState::default);
                // Preview the cell the window will actually occupy: reuse the
                // group's current divider grid so the box matches the result,
                // not a freshly centered zone.
                let grid = self
                    .group_grid(output)
                    .unwrap_or_else(|| SnapGrid::centered(target.area));
                if let Some(preview) = output.user_data().get::<SnapPreviewState>() {
                    preview.show(grid.rect(target.zone, target.area));
                }
            }
            if let Some(preview) = output.user_data().get::<SnapPreviewState>() {
                preview.tick(now);
            }
        }
    }

    /// Tile `window` into `target`'s zone. The top zone hands off to the
    /// titlebar maximize button's behaviour; every other zone configures the
    /// client to the zone and animates the frame into place, remembering the
    /// floating geometry so a later drag can restore it.
    pub fn apply_snap(&mut self, window: &WindowElement, target: &SnapTarget) {
        if window.is_ghosting() || self.space.element_location(window).is_none() {
            return;
        }
        if target.zone == SnapZone::Maximize {
            self.toggle_maximize(window.clone());
            return;
        }
        // A fullscreen window covers the output; there is nothing to tile.
        if window.decoration_state().header_bar.fullscreen {
            return;
        }

        // Join the group already on this output: reuse its divider grid (which a
        // resize may have moved) so the new window lands in the existing layout
        // rather than a freshly centered one.
        let grid = self.group_grid(&target.output).unwrap_or_else(|| SnapGrid::centered(target.area));
        // Tile to exactly the rectangle the preview showed, so the two never
        // disagree on odd work-area sizes.
        let rect = grid.rect(target.zone, target.area);
        // Where the window came from: the place the hand picked it up, if a drag
        // carried it here. A drag leaves the window under the pointer, so the
        // geometry it is dropped in is the hand's, not the window's, and the
        // place to put it back to is the one it was picked up from. An
        // untouched window is tiled where it stands.
        //
        // `snap_floating` releases the state borrow before returning, so the
        // fallback (which reads the window size and borrows the state again) is
        // safe.
        let floating = window
            .take_pickup()
            .or_else(|| window.snap_floating())
            .or_else(|| relative_geometry_of_output(&self.space, &target.output, window));
        if let Some(floating) = floating {
            window.decoration_state().snap = Some(Snap {
                zone: target.zone,
                grid,
                floating,
            });
        }
        let animated = self.configure_snapped(window, rect, true);
        self.animate_window(window, animated, rect.loc);
    }

    /// The divider grid shared by the snapped windows on `output`, if any.
    fn group_grid(&self, output: &Output) -> Option<SnapGrid> {
        self.space
            .elements_for_output(output)
            .find_map(|window| window.decoration_state().snap.map(|snap| snap.grid))
    }

    /// Restore a snapped window to its floating geometry at `loc`, animating
    /// the transition like an unmaximize. `content` is the undecorated client
    /// size.
    pub fn restore_snapped(
        &mut self,
        window: &WindowElement,
        loc: Point<i32, Logical>,
        content: Size<i32, Logical>,
    ) {
        // Restoring supersedes the snap, so stop treating it as tiled.
        window.decoration_state().clear_snap();
        let is_ssd = window.is_ssd();
        let rect = Rectangle::new(loc, decorated_content_size(content, is_ssd));
        self.configure_snapped(window, rect, false);
        // Raised where it stands, not moved: the transition below carries the
        // window out of the cell and a drag aims it from there. Moving it to
        // `loc` first would leave the transition nothing to travel, and the
        // window would jump out of the group with only its size following.
        if let Some(current) = self.space.element_location(window) {
            self.space.map_element(window.clone(), current, true);
        }
        self.animate_window(window, content, loc);
    }

    /// The work area `window` is snapped into, or `None` when it floats.
    pub fn snap_area_for(&self, window: &WindowElement) -> Option<Rectangle<i32, Logical>> {
        if !window.decoration_state().is_snapped() {
            return None;
        }
        let output = output_for_window(&self.space, window)?;
        output_work_area(&self.space, &output)
    }

    /// The edges a sibling in `zone` moves when the group divider changes: the
    /// divider-facing edge(s) of its cell.
    /// Push a moved division edge to the zones across it, reconfiguring
    /// neighbours from the updated grid. Called from the resize grab each frame.
    pub fn split_resize_neighbours_from_intent(
        &mut self,
        window: &WindowElement,
        area: Rectangle<i32, Logical>,
        edges: ResizeEdge,
        intended_size: Size<i32, Logical>,
    ) {
        let Some(snap) = window.decoration_state().snap else {
            return;
        };
        let zone = snap.zone;
        let grid = snap.grid;
        if zone == SnapZone::Maximize {
            return;
        }

        let dragged = Edges {
            left: edges.intersects(ResizeEdge::LEFT),
            right: edges.intersects(ResizeEdge::RIGHT),
            top: edges.intersects(ResizeEdge::TOP),
            bottom: edges.intersects(ResizeEdge::BOTTOM),
        };
        // The grid dividers live in work-area (decorated) coordinates, but the
        // resize intent is a *content* size. Grow it by the SSD chrome so the
        // divider lands where the decorated frame will be.
        let decorated = self::xdg::decorated_content_size(intended_size, window.is_ssd());
        let grid = grid.with_dragged_edges(zone, area, dragged, decorated);
        // Stop the whole group if any member can't shrink enough to fit its new
        // cell: clamp the divider so every present member stays at or above its
        // minimum size.
        let grid = self.clamp_grid_to_minimums(grid, area, window);
        window.with_state(|state| {
            if let Some(snap) = state.snap.as_mut() {
                snap.grid = grid;
            }
        });
        self.reflow_group(window, grid, area);
    }

    /// Clamp the moved dividers so no present member's cell is smaller than that
    /// member's minimum decorated size. Returns the adjusted grid.
    fn clamp_grid_to_minimums(
        &self,
        grid: SnapGrid,
        area: Rectangle<i32, Logical>,
        resizing: &WindowElement,
    ) -> SnapGrid {
        let mut grid = grid;
        let members: Vec<(WindowElement, SnapZone)> = self
            .space
            .elements()
            .filter(|other| !other.is_ghosting())
            .filter_map(|other| {
                let zone = other.decoration_state().snap_zone()?;
                Some((other.clone(), zone))
            })
            .collect();

        let left = area.loc.x;
        let top = area.loc.y;
        let right = area.loc.x + area.size.w;
        let bottom = area.loc.y + area.size.h;

        for (member, zone) in &members {
            if member == resizing {
                // The dragged window's own min is already applied to its size.
                continue;
            }
            // The client's minimum and, for an SSD window, the chrome's: a cell has to fit
            // a window, and a window is never smaller than its own titlebar.
            let min_size = self::grabs::minimum_content_size(member);
            let deco = if member.is_ssd() {
                self::xdg::decorated_content_size(Size::from((0, 0)), true)
            } else {
                Size::from((0, 0))
            };
            let min_w = min_size.w + deco.w;
            let min_h = min_size.h + deco.h;

            // A left cell's width is (grid.x - left); a right cell's is
            // (right - grid.x). Same on the other axis.
            if !zone.spans_width() && min_w > 0 {
                if zone.left_of_center() {
                    // grid.x must be at least left + min_w.
                    grid.x = grid.x.max(left + min_w);
                } else {
                    grid.x = grid.x.min(right - min_w);
                }
            }
            if !zone.spans_height() && min_h > 0 {
                if zone.above_center() {
                    grid.y = grid.y.max(top + min_h);
                } else {
                    grid.y = grid.y.min(bottom - min_h);
                }
            }
        }

        // Keep the dividers inside the area after clamping.
        grid.x = grid.x.clamp(left + 1, right - 1);
        grid.y = grid.y.clamp(top + 1, bottom - 1);
        grid
    }

    /// The edges a sibling in `zone` moves when the group divider changes: the
    /// divider-facing edge(s) of its cell.
    fn sibling_edges(zone: SnapZone) -> ResizeEdge {
        let mut edges = ResizeEdge::NONE;
        if zone.left_of_center() && !zone.right_of_center() {
            edges |= ResizeEdge::RIGHT;
        } else if zone.right_of_center() && !zone.left_of_center() {
            edges |= ResizeEdge::LEFT;
        }
        if zone.above_center() && !zone.below_center() {
            edges |= ResizeEdge::BOTTOM;
        } else if zone.below_center() && !zone.above_center() {
            edges |= ResizeEdge::TOP;
        }
        edges
    }

    /// Push a moved division edge to the zones across it, reconfiguring
    /// neighbours from the updated grid.
    fn reflow_group(
        &mut self,
        window: &WindowElement,
        grid: SnapGrid,
        area: Rectangle<i32, Logical>,
    ) {
        let members: Vec<WindowElement> = self
            .space
            .elements()
            .filter(|other| !other.is_ghosting() && other.decoration_state().is_snapped())
            .cloned()
            .collect();

        for other in members {
            if &other == window {
                continue;
            }
            if other.decoration_state().header_bar.fullscreen {
                continue;
            }
            let Some(zone) = other.decoration_state().snap_zone() else {
                continue;
            };
            let rect = grid.rect(zone, area);
            other.with_state(|state| {
                if let Some(snap) = state.snap.as_mut() {
                    snap.grid = grid;
                }
            });
            let edges = Self::sibling_edges(zone);
            self::grabs::drive_sibling_resize(&other, &mut self.space, edges, rect);
        }
    }

    /// Re-tile the members left in `window`'s snap group after it leaves it, on
    /// a fresh centered grid over the output's work area. Their old grid may
    /// have had driven dividers, so resetting keeps the remaining group aligned
    /// now that one member is gone. Each member is reconfigured and animated
    /// into its new cell.
    pub fn recenter_snap_group(&mut self, window: &WindowElement) {
        let Some(area) = self.snap_area_for(window).or_else(|| {
            let output = output_for_window(&self.space, window)?;
            output_work_area(&self.space, &output)
        }) else {
            return;
        };
        let grid = SnapGrid::centered(area);
        let members: Vec<WindowElement> = self
            .space
            .elements()
            .filter(|other| {
                *other != window && !other.is_ghosting() && other.decoration_state().is_snapped()
            })
            .cloned()
            .collect();

        for other in members {
            if other.decoration_state().header_bar.fullscreen {
                continue;
            }
            let Some(zone) = other.decoration_state().snap_zone() else {
                continue;
            };
            other.with_state(|state| {
                if let Some(snap) = state.snap.as_mut() {
                    snap.grid = grid;
                }
            });
            let rect = grid.rect(zone, area);
            let content = self.configure_snapped(&other, rect, true);
            self.animate_window(&other, content, rect.loc);
        }
    }

    /// Finalize every sibling that was driven along with `window`'s resize, so
    /// they leave the special `Resizing` state and settle on their final size.
    pub fn finish_group_resizes(&mut self, window: &WindowElement, serial: Serial) {
        let members: Vec<WindowElement> = self
            .space
            .elements()
            .filter(|other| !other.is_ghosting() && other.decoration_state().is_snapped())
            .cloned()
            .collect();
        for other in members {
            if &other == window || other.decoration_state().header_bar.fullscreen {
                continue;
            }
            self::grabs::finish_sibling_resize(&other, &mut self.space, serial);
        }
    }
    /// return the window origin the drag should start from, keeping the pointer
    /// over the same spot on the titlebar. Returns `None` for a floating
    /// window. Used by the client-initiated move grabs.
    pub fn take_snap_restore_for_drag(
        &mut self,
        window: &WindowElement,
        pointer_global: Point<f64, Logical>,
    ) -> Option<Point<i32, Logical>> {
        let snap = window.decoration_state().snap.take()?;
        let rel = snap.floating;
        let current_loc = self.space.element_location(window)?;
        let decorated_size = self
            .space
            .element_geometry(window)
            .map(|geo| geo.size)
            .unwrap_or_default();
        let (_, content) = absolute_geometry(&self.space, window, rel)?;
        let restored = self::xdg::restore_drag_location(
            current_loc,
            decorated_size,
            pointer_global,
            Some(content),
            window.is_ssd(),
        );
        self.restore_snapped(window, restored, content);
        Some(restored)
    }

    /// Configure `window`'s client to occupy the decorated rectangle `rect`.
    /// Wayland clients are given the undecorated content size; X11's
    /// `configure` takes the frame rectangle directly. Returns the size to
    /// animate the frame to. When `maximized` is true the Wayland client is
    /// also told it is in maximized state (so CSD apps tile correctly).
    fn configure_snapped(
        &mut self,
        window: &WindowElement,
        rect: Rectangle<i32, Logical>,
        maximized: bool,
    ) -> Size<i32, Logical> {
        let is_ssd = window.is_ssd();
        let content = undecorated_content_size(rect.size, is_ssd);
        match window.0.underlying_surface() {
            WindowSurface::Wayland(toplevel) => {
                toplevel.with_pending_state(|state| {
                    if maximized {
                        state.states.set(xdg_toplevel::State::Maximized);
                    } else {
                        state.states.unset(xdg_toplevel::State::Maximized);
                    }
                    state.size = Some(content);
                });
                if toplevel.is_initial_configure_sent() {
                    toplevel.send_configure();
                }
                content
            }
            #[cfg(feature = "xwayland")]
            WindowSurface::X11(surface) => {
                if let Err(err) = surface.configure(rect) {
                    tracing::warn!(?err, "Failed to configure snapped X11 window");
                }
                rect.size
            }
        }
    }

    /// Advance every in-flight window animation. Called once per frame before
    /// rendering: updates where the window is mapped and retires animations
    /// whose client has caught up with the configured size.
    pub fn tick_animations(&mut self) {
        let now = Instant::now();
        let windows: Vec<WindowElement> = self.space.elements().cloned().collect();
        let mut retire_ghosts = Vec::new();
        for window in &windows {
            // Ghosts have no live surface: just retire them when their close
            // transition has finished.
            if window.is_ghosting() {
                let finished = window
                    .decoration_state()
                    .visibility
                    .animation
                    .as_ref()
                    .map(|animation| animation.finished(now))
                    .unwrap_or(true);
                if finished {
                    retire_ghosts.push(window.clone());
                }
                continue;
            }

            // A client-decorated unmaximize waits for the client to commit the
            // size it chose. If that never arrives, settle on the last committed
            // size so the transition can finish instead of hanging.
            let pending_timed_out = window
                .decoration_state()
                .animation
                .as_ref()
                .map(|animation| {
                    animation.content_pending()
                        && now.saturating_duration_since(animation.started_at())
                            >= CONTENT_PENDING_TIMEOUT
                })
                .unwrap_or(false);
            if pending_timed_out {
                let committed = window.resize_content_size();
                if let Some(animation) = window.decoration_state().animation.as_mut() {
                    animation.resolve_content(committed, now);
                }
            }

            // Clone the animation out before touching the window again: sampling
            // it and asking for the committed size both borrow the window state.
            let Some(animation) = window.decoration_state().animation.clone() else {
                continue;
            };
            let (rect, progress) = animation.sample(now);
            let loc = Point::<i32, Logical>::from((
                rect.loc.x.round() as i32,
                rect.loc.y.round() as i32,
            ));
            // Applied even while a drag is in progress: the transition owns the
            // window's position for as long as it exists, and a drag *aims* it
            // (see `aim_restore_animation`) rather than moving the window
            // underneath it. That is what makes a window dragged out of maximize
            // travel from the corner it was in to the hand, and what stops a
            // drag from leaving it stranded in that corner with no motion to
            // place it.
            if self.space.element_location(window) != Some(loc) {
                self.space.relocate_element(window, loc);
            }
            // Once the curve is done, keep the animation (which holds the window
            // at its target geometry) until the client has adopted the new size,
            // so a slow client doesn't snap back to its old geometry.
            if progress >= 1.0 && !animation.content_pending() {
                let target: Size<i32, Logical> = rect.content.to_i32_round();
                let committed = window.resize_content_size();
                if (committed.w - target.w).abs() <= 1 && (committed.h - target.h).abs() <= 1 {
                    window.decoration_state().animation = None;
                }
            }
        }

        for window in retire_ghosts {
            // Unmap while still marked as a ghost so the guarded surface paths
            // are skipped, then release the ghost flag.
            self.space.unmap_elem(&window);
            window.end_ghost();
        }

        self.tick_visibility_animations(&windows, now);
        self.tick_snap_preview(now);
        self.tick_lock(now);
        self.tick_panel();
        self.tick_ending(now);
        self.tick_switcher();
        self.tick_idle(now);
        // Any path that raises a window — a click, a drag, a restore, an X11
        // configure — has run by now. Re-assert the invariant before the frame
        // is drawn, so the bar can never be under a window even for one frame.
        self.keep_panel_on_top();
        self.keep_lock_on_top();
        self.tick_pinned_geometry();
    }

    /// Keep the panel and the lock the size of what they cover.
    ///
    /// Both are configured once, when they are first recognised. An output
    /// that changes size afterwards — a monitor mode change, a laptop panel
    /// closed, one more display — would otherwise leave them at the old size,
    /// with the bar short of the edge and the lock short of the screen. Cheap
    /// to check every frame: two integer comparisons per pinned window, and a
    /// configure only when the client is actually the wrong size.
    fn tick_pinned_geometry(&mut self) {
        let panel = self
            .space
            .outputs()
            .next()
            .and_then(|output| self.space.output_geometry(output));
        let desktop = desktop_bounds(&self.space);
        let windows: Vec<WindowElement> = self.space.elements().cloned().collect();
        for window in windows {
            if is_panel_window(&window) {
                if let Some(geometry) = panel {
                    self.pin_to(&window, geometry.loc, geometry.size);
                }
            } else if is_lock_window(&window)
                && let Some(bounds) = desktop
            {
                self.pin_to(&window, bounds.loc, bounds.size);
            }
        }
    }

    /// Put `window` at `loc`, the size of `size`, unless it already is.
    fn pin_to(
        &mut self,
        window: &WindowElement,
        loc: Point<i32, Logical>,
        size: Size<i32, Logical>,
    ) {
        if self.space.element_location(window) != Some(loc) {
            self.space.relocate_element(window, loc);
        }
        // A lock spans the desktop, so it has no work-area bound; the panel is
        // the work area's own strip, and its bound is the output it covers.
        let wants_bounds = !is_lock_window(window);
        let toplevel = window.0.toplevel();
        let needs = window.geometry().size != size;
        if !needs {
            return;
        }
        if let Some(toplevel) = toplevel {
            toplevel.with_pending_state(|state| {
                state.size = Some(size);
                state.bounds = if wants_bounds { Some(size) } else { None };
            });
            toplevel.send_configure();
        }
    }

    /// Advance every window's open/close transition: start opens that were
    /// waiting for their first buffer, retire finished opens, and deliver the
    /// close request once a close transition has played out.
    fn tick_visibility_animations(&mut self, windows: &[WindowElement], now: Instant) {
        let mut to_close = Vec::new();
        let mut to_minimize = Vec::new();
        for window in windows {
            if window.is_ghosting() {
                continue;
            }
            // Resolve the committed size before borrowing the decoration state:
            // it reads that same state on the SSD path.
            let content = window.resize_content_size();
            let mut send_close = false;
            {
                let mut state = window.decoration_state();

                if state.visibility.open_pending
                    && state.visibility.animation.is_none()
                    && !state.visibility.closing
                    && content.w > 0
                    && content.h > 0
                {
                    state.visibility.open_pending = false;
                    state.visibility.animation = Some(VisibilityAnimation::open());
                }

                let finished = state
                    .visibility
                    .animation
                    .as_ref()
                    .map(|animation| (animation.kind(), animation.finished(now)));
                match finished {
                    Some((VisibilityKind::Open | VisibilityKind::Restore, true)) => {
                        state.visibility.animation = None;
                    }
                    Some((VisibilityKind::Minimize, true)) => {
                        // The shrink has arrived at the panel. Unmapping is
                        // deferred until after this loop, when the state borrow
                        // is gone.
                        state.visibility.animation = None;
                        to_minimize.push(window.clone());
                    }
                    Some((VisibilityKind::Close, true)) => {
                        if state.visibility.close_sent_at.is_none() {
                            state.visibility.close_sent_at = Some(now);
                            send_close = true;
                        }
                    }
                    _ => {}
                }

                // A client that ignores the close request should not stay hidden
                // forever: after a grace period, un-hide it.
                if let Some(sent_at) = state.visibility.close_sent_at
                    && now.saturating_duration_since(sent_at) > CLOSE_TIMEOUT
                {
                    state.visibility = VisibilityState::default();
                }
            }
            if send_close {
                to_close.push(window.clone());
            }
        }
        for window in to_close {
            self.send_close(&window);
        }
        for window in to_minimize {
            // Record where it left from, so restoring puts it back exactly
            // there. If the client closed in the meantime there is nowhere to
            // restore to, but the window still has to stop being drawn.
            let location = self.space.element_location(&window);
            if let Some(location) = location
                && !self.minimized.iter().any(|(w, _)| w == &window)
            {
                self.minimized.push((window.clone(), location));
            }
            // Even if something focused it during the shrink, it is gone from
            // the screen now and must not keep the keyboard.
            self.clear_window_focus(&window);
            self.space.unmap_elem(&window);
            // While minimized the window isn't rendered, so don't keep holding
            // the client's buffers (and let it recycle them).
            let mut state = window.decoration_state();
            state.visibility.minimizing = false;
            state.visibility.animation = None;
            state.last_frame = None;
        }
    }

    /// Move the keyboard focus off `window` if it currently holds it. Used when
    /// a window stops being interactive.
    pub fn clear_window_focus(&mut self, window: &WindowElement) {
        if let Some(keyboard) = self.seat.get_keyboard()
            && matches!(
                keyboard.current_focus(),
                Some(KeyboardFocusTarget::Window(w)) if w == window.0
            )
        {
            keyboard.set_focus(self, None, SERIAL_COUNTER.next_serial());
        }
    }

    /// Turn any window whose client is already gone into a closing ghost. Run
    /// this *before* `Space::refresh` removes dead elements, so an abrupt client
    /// exit (crash, SIGINT/disconnect) still animates from the kept buffers.
    pub fn reap_closing_windows(&mut self) {
        let dead: Vec<WindowElement> = self
            .space
            .elements()
            .filter(|window| !window.0.alive() && !window.is_ghosting())
            .cloned()
            .collect();
        for window in dead {
            self.begin_window_ghost(&window);
        }

        // Minimized windows are out of the space and never animate, so a
        // minimized window whose client exited would otherwise be kept (with
        // its buffers) forever.
        self.minimized.retain(|(window, _)| window.0.alive());
    }

    /// Start the close transition for a window whose client is already gone,
    /// drawing it from its cached frame. Returns without effect when there is no
    /// cached frame or the close already played out.
    pub fn begin_window_ghost(&mut self, window: &WindowElement) {
        // The window is gone or going; make sure the keyboard isn't left
        // pointing at its dead surface.
        self.clear_window_focus(window);

        let now = Instant::now();
        let mut state = window.decoration_state();
        let Some(content) = state
            .last_frame
            .as_ref()
            .map(|frame| frame.geometry.size)
        else {
            return;
        };
        // A ghost reserves room for the SSD chrome it will redraw, so its
        // geometry matches the decorated window.
        let is_ssd = state.is_ssd;
        let fullscreen = state.header_bar.fullscreen;
        let ghost_size: Size<i32, Logical> = if is_ssd {
            if fullscreen {
                Size::from((content.w, (HEADER_BAR_HEIGHT + content.h).max(0)))
            } else {
                Size::from((
                    content.w + 2 * BORDER_WIDTH,
                    content.h + HEADER_BAR_HEIGHT + BORDER_WIDTH,
                ))
            }
        } else {
            content
        };
        let animation = match state.visibility.animation.as_ref() {
            Some(animation) if animation.kind() == VisibilityKind::Close => {
                if animation.finished(now) {
                    return;
                }
                animation.clone()
            }
            _ => VisibilityAnimation::close(),
        };
        state.visibility.closing = true;
        state.visibility.open_pending = false;
        state.visibility.animation = Some(animation);
        drop(state);
        window.begin_ghost(ghost_size);
    }
}


#[derive(Default)]
pub struct SurfaceData {
    pub geometry: Option<Rectangle<i32, Logical>>,
    pub resize_state: ResizeState,
}

fn ensure_initial_configure(surface: &WlSurface, space: &Space<WindowElement>, popups: &mut PopupManager) {
    with_surface_tree_upward(
        surface,
        (),
        |_, _, _| TraversalAction::DoChildren(()),
        |_, states, _| {
            states
                .data_map
                .insert_if_missing(|| RefCell::new(SurfaceData::default()));
        },
        |_, _, _| true,
    );

    if let Some(window) = space
        .elements()
        .find(|window| window.wl_surface().map(|s| &*s == surface).unwrap_or(false))
        .cloned()
    {
        // send the initial configure if relevant
        #[cfg_attr(not(feature = "xwayland"), allow(irrefutable_let_patterns))]
        if let Some(toplevel) = window.0.toplevel() {
            let initial_configure_sent = with_states(surface, |states| {
                states
                    .data_map
                    .get::<XdgToplevelSurfaceData>()
                    .unwrap()
                    .lock()
                    .unwrap()
                    .initial_configure_sent
            });
            if !initial_configure_sent {
                toplevel.send_configure();
            }
        }

        // For xdg toplevels `handle_toplevel_commit` clears this *after* it has
        // anchored the final location, so the move stays atomic with the commit.
        // Windows without a toplevel (e.g. X11) have no such hook and finish here.
        #[cfg_attr(not(feature = "xwayland"), allow(irrefutable_let_patterns))]
        if window.0.toplevel().is_none() {
            with_states(surface, |states| {
                let mut data = states
                    .data_map
                    .get::<RefCell<SurfaceData>>()
                    .unwrap()
                    .borrow_mut();

                if let ResizeState::WaitingForCommit(_) = data.resize_state {
                    data.resize_state = ResizeState::NotResizing;
                }
            });
        }

        return;
    }

    if let Some(popup) = popups.find_popup(surface) {
        let popup = match popup {
            PopupKind::Xdg(ref popup) => popup,
            // Doesn't require configure
            PopupKind::InputMethod(ref _input_popup) => {
                return;
            }
        };

        if !popup.is_initial_configure_sent() {
            // NOTE: This should never fail as the initial configure is always
            // allowed.
            popup.send_configure().expect("initial configure failed");
        }

        return;
    };

    if let Some(output) = space.outputs().find(|o| {
        let map = layer_map_for_output(o);
        map.layer_for_surface(surface, WindowSurfaceType::TOPLEVEL)
            .is_some()
    }) {
        let initial_configure_sent = with_states(surface, |states| {
            states
                .data_map
                .get::<LayerSurfaceData>()
                .unwrap()
                .lock()
                .unwrap()
                .initial_configure_sent
        });

        let mut map = layer_map_for_output(output);

        // arrange the layers before sending the initial configure
        // to respect any size the client may have sent
        map.arrange();
        // send the initial configure if relevant
        if !initial_configure_sent {
            let layer = map
                .layer_for_surface(surface, WindowSurfaceType::TOPLEVEL)
                .unwrap();

            layer.layer_surface().send_configure();
        }
    };
}

/// The work area the output a pointer is on offers, falling back to the first
/// output and then a fixed area.
fn work_area_under(space: &Space<WindowElement>, at: Point<f64, Logical>) -> Rectangle<i32, Logical> {
    let output = space
        .output_under(at)
        .next()
        .or_else(|| space.outputs().next())
        .cloned();
    output
        .as_ref()
        .and_then(|output| output_work_area(space, output))
        .unwrap_or_else(|| Rectangle::from_size((800, 800).into()))
}

/// Where a window of this size goes so that it sits in the middle of the area.
///
/// A window larger than its area keeps its top-left on the area's corner
/// instead of being centred: centring something taller than the screen would
/// put its titlebar above the top edge, where it can be neither read nor
/// grabbed.
fn centered_in(area: Rectangle<i32, Logical>, size: Size<i32, Logical>) -> Point<i32, Logical> {
    Point::from((
        area.loc.x + (area.size.w - size.w).max(0) / 2,
        area.loc.y + (area.size.h - size.h).max(0) / 2,
    ))
}

/// The place to remember for a window a hand has just picked up.
///
/// Its own geometry while it floats. While it is tiled or maximized, the
/// geometry it is about to be restored to: that is where picking it up actually
/// takes it, so that is where the window belongs — and it is the size the window
/// had before it got big, which the live geometry no longer knows.
///
/// Separated from the state it is read from so the choice can be asserted
/// without a compositor.
fn picked_up_geometry(
    restore: Option<&Restore>,
    snap: Option<RelativeGeometry>,
    live: Option<RelativeGeometry>,
) -> Option<RelativeGeometry> {
    match restore {
        Some(Restore::Maximize(rel)) => Some(*rel),
        Some(Restore::Fullscreen { floating, .. }) => Some(*floating),
        None => snap.or(live),
    }
}

fn place_new_window(
    space: &mut Space<WindowElement>,
    pointer_location: Point<f64, Logical>,
    window: &WindowElement,
    activate: bool,
) {
    // Center the window on the output under the pointer (the monitor the mouse
    // is on), falling back to the first output, then a fixed area.
    let area = work_area_under(space, pointer_location);

    // Set the initial toplevel bounds.
    #[allow(irrefutable_let_patterns)]
    if let Some(toplevel) = window.0.toplevel() {
        toplevel.with_pending_state(|state| {
            state.bounds = Some(area.size);
        });
    }

    // `geometry()` is the decorated size, so the whole frame ends up centered —
    // but a Wayland client only tells us that size in its first commit. Until
    // then there is nothing to center *by*: the window goes up at the middle of
    // the area and is moved to the middle of its real size on that commit.
    let size = window.geometry().size;
    let content = window.committed_content_size();
    let sized = content.w > 0 && content.h > 0;
    let effective = if size.w > 0 && size.h > 0 { size } else { content };
    window.with_state(|state| {
        state.center_when_sized = !sized;
        state.center_area = None;
    });
    let location = centered_in(area, effective);
    space.map_element(window.clone(), location, activate);

    // `map_element(.., true)` gives the window the xdg activated state, which
    // is all that top level needs to render its frame as the active one.
    //
    // Mapping alone does not move the keyboard: a caller that is opening a new
    // window does that itself (see the xdg and X11 map paths). A window that is
    // re-mapped because an output changed, or because it is being restored, is
    // not a new one and must not take the keyboard away from the hand.
}

/// Place a transient dialog in the middle of the window that opened it.
pub(crate) fn place_new_window_over_parent(
    space: &mut Space<WindowElement>,
    parent: &WindowElement,
    window: &WindowElement,
    activate: bool,
) {
    let area = space
        .element_geometry(parent)
        .unwrap_or_else(|| {
            let at = space
                .element_location(parent)
                .map(|loc| loc.to_f64())
                .unwrap_or_else(|| Point::from((0.0, 0.0)));
            work_area_under(space, at)
        });

    #[allow(irrefutable_let_patterns)]
    if let Some(toplevel) = window.0.toplevel() {
        toplevel.with_pending_state(|state| {
            state.bounds = Some(area.size);
        });
    }

    let size = window.geometry().size;
    let content = window.committed_content_size();
    let sized = content.w > 0 && content.h > 0;
    let effective = if size.w > 0 && size.h > 0 { size } else { content };
    window.with_state(|state| {
        state.center_when_sized = !sized;
        state.center_area = Some(area);
    });
    let location = centered_in(area, effective);
    space.map_element(window.clone(), location, activate);
}

pub fn fixup_positions(space: &mut Space<WindowElement>, pointer_location: Point<f64, Logical>) {
    // fixup outputs
    let mut offset = Point::<i32, Logical>::from((0, 0));
    for output in space.outputs().cloned().collect::<Vec<_>>().into_iter() {
        let size = space
            .output_geometry(&output)
            .map(|geo| geo.size)
            .unwrap_or_else(|| Size::from((0, 0)));
        space.map_output(&output, offset);
        layer_map_for_output(&output).arrange();
        offset.x += size.w;
    }

    // fixup windows
    let mut orphaned_windows = Vec::new();
    let outputs = space
        .outputs()
        .flat_map(|o| {
            let geo = space.output_geometry(o)?;
            let map = layer_map_for_output(o);
            let zone = map.non_exclusive_zone();
            Some(Rectangle::new(geo.loc + zone.loc, zone.size))
        })
        .collect::<Vec<_>>();
    for window in space.elements() {
        if window.is_ghosting() {
            continue;
        }
        let window_location = match space.element_location(window) {
            Some(loc) => loc,
            None => continue,
        };
        let geo_loc = window.bbox().loc + window_location;

        if !outputs.iter().any(|o_geo| o_geo.contains(geo_loc)) {
            orphaned_windows.push(window.clone());
        }
    }
    for window in orphaned_windows.into_iter() {
        place_new_window(space, pointer_location, &window, false);
    }
}

/// Whether `window` is an X11 window whose Wayland surface is `surface`.
#[cfg(feature = "xwayland")]
fn window_is_x11_surface(window: &WindowElement, surface: &WlSurface) -> bool {
    window
        .0
        .x11_surface()
        .and_then(|x11| x11.wl_surface())
        .as_ref()
        == Some(surface)
}

#[cfg(not(feature = "xwayland"))]
fn window_is_x11_surface(_window: &WindowElement, _surface: &WlSurface) -> bool {
    false
}

#[cfg(test)]
mod tests {
    use super::*;

    fn geometry(x: f64, y: f64) -> RelativeGeometry {
        RelativeGeometry {
            x,
            y,
            w: 0.5,
            h: 0.5,
        }
    }

    #[test]
    fn a_window_that_floats_is_remembered_where_it_stands() {
        let live = geometry(0.1, 0.1);
        assert_eq!(picked_up_geometry(None, None, Some(live)), Some(live));
    }

    #[test]
    fn a_tiled_window_is_remembered_where_it_will_restore_to() {
        // The cell it is sitting in is not where picking it up puts it: the
        // restore does, and that is the place a later tiling has to remember.
        let floating = geometry(0.25, 0.25);
        let live = geometry(0.0, 0.0);
        assert_eq!(
            picked_up_geometry(None, Some(floating), Some(live)),
            Some(floating)
        );
    }

    #[test]
    fn a_maximized_window_is_remembered_where_it_will_unmaximize_to() {
        let restored = geometry(0.3, 0.2);
        let live = geometry(0.0, 0.0);
        assert_eq!(
            picked_up_geometry(Some(&Restore::Maximize(restored)), None, Some(live)),
            Some(restored)
        );
    }
}
