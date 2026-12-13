use std::{cell::RefCell, time::Instant};

use smithay::{
    desktop::{
        PopupKeyboardGrab, PopupKind, PopupPointerGrab, PopupUngrabStrategy, Space, Window,
        WindowSurface, WindowSurfaceType, find_popup_root_surface, get_popup_toplevel_coords,
        layer_map_for_output, space::SpaceElement,
    },
    input::{Seat, pointer::Focus},
    output::Output,
    reexports::{
        wayland_protocols::xdg::{decoration as xdg_decoration, shell::server::xdg_toplevel},
        wayland_server::{
            Resource,
            protocol::{wl_output, wl_seat, wl_surface::WlSurface},
        },
    },
    utils::{Logical, Point, Rectangle, SERIAL_COUNTER as SCOUNTER, Serial, Size},
    wayland::{
        compositor::with_states,
        seat::WaylandFocus,
        shell::xdg::{
            Configure, PopupSurface, PositionerState, ToplevelCachedState, ToplevelSurface, XdgShellHandler,
            XdgShellState,
        },
    },
};
use tracing::{trace, warn};

use crate::{
    focus::KeyboardFocusTarget,
    shell::{TouchMoveSurfaceGrab, TouchResizeSurfaceGrab},
    state::{AnvilState, Backend},
};

use super::{
    SnapZone,
    FullscreenSurface, PointerMoveSurfaceGrab, PointerResizeSurfaceGrab, ResizeData, ResizeEdge,
    ResizeGrabState, ResizeState, SurfaceData, WindowElement, advance_resize_configure,
    centered_in, place_new_window, place_new_window_over_parent, work_area_under,
};
use super::ssd::{Decoration, DragAnchor, Restore, RestoreTarget};

/// Size a toplevel should use while fullscreen.
///
/// Only server-decorated windows reserve room for the compositor's header bar.
/// Client-decorated windows have to fill the whole output, otherwise the
/// undecorated strip they leave behind is never painted (black).
pub(crate) fn fullscreen_content_size(output: Size<i32, Logical>, is_ssd: bool) -> Size<i32, Logical> {
    Decoration::of_is_ssd(is_ssd).fullscreen_content(output)
}

/// Size a toplevel should use while maximized, leaving room for the SSD frame
/// (borders + header bar) so the decorated window fits inside the output
/// instead of hanging off the right/bottom edge.
pub(crate) fn maximize_content_size(output: Size<i32, Logical>, is_ssd: bool) -> Size<i32, Logical> {
    Decoration::of_is_ssd(is_ssd).maximize_content(output)
}

/// Grow an undecorated content size into the full decorated size the SSD frame
/// occupies. Used when configuring X11 clients, whose `configure` takes the
/// frame rectangle rather than the content size.
pub(crate) fn decorated_content_size(
    content: Size<i32, Logical>,
    is_ssd: bool,
) -> Size<i32, Logical> {
    Decoration::of_is_ssd(is_ssd).decorate(content)
}

/// Shrink a decorated rectangle's size back to the client's undecorated content
/// size. Inverse of [`decorated_content_size`].
pub(crate) fn undecorated_content_size(
    decorated: Size<i32, Logical>,
    is_ssd: bool,
) -> Size<i32, Logical> {
    Decoration::of_is_ssd(is_ssd).undecorate(decorated)
}

/// How much of its work area a window takes when it is restored without a size
/// to restore to — it was maximized before it was ever floating, or it opened
/// that way. A windowed part of the screen, so unmaximizing gives a window
/// rather than another full-screen one.
const DEFAULT_FLOATING_FRACTION: f64 = 0.6;

/// The content size for a window that has no remembered floating geometry to
/// return to.
///
/// Without this there is no size at all, and the arithmetic that places a window
/// being dragged out of maximize falls back to the window's own origin — which
/// for a maximized window is the work area's top-left corner, wherever the
/// pointer is. A window dragged out lands under the pointer instead.
pub(crate) fn default_floating_content_size(
    area: Rectangle<i32, Logical>,
    is_ssd: bool,
) -> Size<i32, Logical> {
    let decorated = Size::from((
        (area.size.w as f64 * DEFAULT_FLOATING_FRACTION).round() as i32,
        (area.size.h as f64 * DEFAULT_FLOATING_FRACTION).round() as i32,
    ));
    undecorated_content_size(decorated, is_ssd)
}

/// Where to anchor a window being dragged out of the maximized state so the
/// pointer keeps grabbing the same spot on the titlebar: the same horizontal
/// fraction of the width, and the same vertical offset from the top.
pub(crate) fn restore_drag_location(
    window_loc: Point<i32, Logical>,
    decorated_size: Size<i32, Logical>,
    grab: Point<f64, Logical>,
    restore: Option<Size<i32, Logical>>,
    is_ssd: bool,
) -> Point<i32, Logical> {
    let rel_x = grab.x - window_loc.x as f64;
    let rel_y = grab.y - window_loc.y as f64;
    let border = Decoration::of_is_ssd(is_ssd).chrome().w;
    let old_w = decorated_size.w as f64;
    let new_w = restore
        .map(|size| (size.w + border) as f64)
        .unwrap_or(old_w);
    let fraction = if old_w > 0.0 { rel_x / old_w } else { 0.5 };
    Point::from((
        (grab.x - fraction * new_w).round() as i32,
        (grab.y - rel_y).round() as i32,
    ))
}

impl<BackendData: Backend> XdgShellHandler for AnvilState<BackendData> {
    fn xdg_shell_state(&mut self) -> &mut XdgShellState {
        &mut self.xdg_shell_state
    }

    fn new_toplevel(&mut self, surface: ToplevelSurface) {
        // Do not send a configure here, the initial configure
        // of a xdg_surface has to be sent during the commit if
        // the surface is not already configured
        let window = WindowElement(Window::new_wayland_window(surface.clone()));
        tracing::debug!(app_id = ?window.app_id(), "new toplevel");
        if super::is_lock_window(&window) {
            window.set_ssd(false);
        }
        if super::is_panel_window(&window) {
            // The panel is the desktop's furniture, not a window that was
            // opened: no open animation, no decoration, no keyboard, and its
            // place is the top-left of the output it covers. The client picks a
            // size (the output's) and the compositor pins it there.
            window.set_ssd(false);
            let location = self
                .space
                .outputs()
                .next()
                .and_then(|output| self.space.output_geometry(output))
                .map(|geometry| geometry.loc)
                .unwrap_or_default();
            self.space.map_element(window.clone(), location, false);
            self.keep_panel_on_top();
            return;
        }
        window.begin_open();
        if let Some(ssd) = self.kde_modes.remove(surface.wl_surface()) {
            window.set_ssd(ssd);
        }
        let parent = surface
            .parent()
            .and_then(|parent_surface| self.window_for_surface(&parent_surface));
        if let Some(parent) = parent {
            place_new_window_over_parent(&mut self.space, &parent, &window, true);
        } else {
            place_new_window(&mut self.space, self.pointer.current_location(), &window, true);
        }
        // A new window is the thing the person just asked for, so it takes the
        // keyboard as it arrives.
        self.focus_window(&window);
    }

    fn parent_changed(&mut self, surface: ToplevelSurface) {
        let Some(window) = self.window_for_surface(surface.wl_surface()) else {
            return;
        };
        let Some(parent_surface) = surface.parent() else {
            return;
        };
        let Some(parent) = self.window_for_surface(&parent_surface) else {
            return;
        };
        let Some(area) = self.space.element_geometry(&parent) else {
            return;
        };
        let size = window.geometry().size;
        let content = window.committed_content_size();
        if content.w > 0 && content.h > 0 {
            let effective = if size.w > 0 && size.h > 0 { size } else { content };
            let location = centered_in(area, effective);
            self.space.relocate_element(&window, location);
        } else {
            window.with_state(|state| {
                state.center_when_sized = true;
                state.center_area = Some(area);
            });
        }
    }

    fn toplevel_destroyed(&mut self, surface: ToplevelSurface) {
        self.kde_modes.remove(surface.wl_surface());
        // The panel is not a window that closes: it unmaps, and the bar is gone
        // rather than fading out over whatever is behind it.
        let panel = self
            .space
            .elements()
            .find(|window| window.wl_surface().is_some_and(|wl| &*wl == surface.wl_surface()))
            .cloned();
        if let Some(window) = panel {
            if super::is_panel_window(&window) {
                // The bar is gone: the keyboard must not stay on its
                // surface, and a grab held for it must not outlive it.
                // focus_window is the one door: it also raises the window
                // and moves the panel back on top.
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
                    let next = self
                        .space
                        .elements()
                        .rev()
                        .find(|element| !super::is_panel_window(element))
                        .cloned();
                    match next {
                        Some(next) => self.focus_window(&next),
                        None => {
                            if let Some(keyboard) = self.seat.get_keyboard() {
                                keyboard.set_focus(self, None, SCOUNTER.next_serial());
                            }
                        }
                    }
                }
                self.panel_grab_active = false;
                self.panel_focus_restore = None;
                self.space.unmap_elem(&window);
                return;
            }
        }
        // The client is gone (or closing itself); play its close transition from
        // the cached frame.
        let window = self
            .space
            .elements()
            .find(|window| window.0.toplevel().is_some_and(|t| t == &surface))
            .cloned();
        if let Some(window) = window {
            self.begin_window_ghost(&window);
        }
    }

    fn new_popup(&mut self, surface: PopupSurface, _positioner: PositionerState) {
        // Do not send a configure here, the initial configure
        // of a xdg_surface has to be sent during the commit if
        // the surface is not already configured

        self.unconstrain_popup(&surface);

        if let Err(err) = self.popups.track_popup(PopupKind::from(surface)) {
            warn!("Failed to track popup: {}", err);
        }
    }

    fn reposition_request(&mut self, surface: PopupSurface, positioner: PositionerState, token: u32) {
        surface.with_pending_state(|state| {
            let geometry = positioner.get_geometry();
            state.geometry = geometry;
            state.positioner = positioner;
        });
        self.unconstrain_popup(&surface);
        surface.send_repositioned(token);
    }

    fn move_request(&mut self, surface: ToplevelSurface, seat: wl_seat::WlSeat, serial: Serial) {
        let seat: Seat<AnvilState<BackendData>> = Seat::from_resource(&seat).unwrap();
        self.move_request_xdg(&surface, &seat, serial)
    }

    fn resize_request(
        &mut self,
        surface: ToplevelSurface,
        seat: wl_seat::WlSeat,
        serial: Serial,
        edges: xdg_toplevel::ResizeEdge,
    ) {
        let seat: Seat<AnvilState<BackendData>> = Seat::from_resource(&seat).unwrap();

        if let Some(touch) = seat.get_touch() {
            if touch.has_grab(serial) {
                let start_data = touch.grab_start_data().unwrap();

                // If the client disconnects after requesting a resize
                // we can just ignore the request
                let Some(window) = self.window_for_surface(surface.wl_surface()) else {
                    tracing::debug!("resize request ignored: no window");
                    return;
                };

                // If the focus was for a different surface, ignore the request.
                if start_data.focus.is_none()
                    || !start_data
                        .focus
                        .as_ref()
                        .unwrap()
                        .0
                        .same_client_as(&surface.wl_surface().id())
                {
                    tracing::debug!("resize request ignored: different surface");
                    return;
                }
                let geometry = SpaceElement::geometry(&window.0);
                let Some(loc) = self.space.element_location(&window) else {
                    tracing::debug!("resize request ignored: window has no location");
                    return;
                };
                let (initial_window_location, initial_window_size) = (loc, geometry.size);
                let snap_area = self.snap_area_for(&window);

                with_states(surface.wl_surface(), move |states| {
                    states
                        .data_map
                        .get::<RefCell<SurfaceData>>()
                        .unwrap()
                        .borrow_mut()
                        .resize_state = ResizeState::Resizing(ResizeData::new(
                            edges.into(),
                            initial_window_location,
                            initial_window_size,
                        ));
                });

                let start_location = start_data.location;
                let mut resize = ResizeGrabState::new(
                    window,
                    edges.into(),
                    initial_window_location,
                    initial_window_size,
                    start_location,
                );
                resize.set_snap_area(snap_area);
                let grab = TouchResizeSurfaceGrab { start_data, resize };

                touch.set_grab(self, grab, serial);
                return;
            }
        }

        let Some(pointer) = seat.get_pointer() else {
            return;
        };

        // Check that this surface has a click grab.
        if !pointer.has_grab(serial) {
            return;
        }

        let Some(start_data) = pointer.grab_start_data() else {
            return;
        };

        let Some(window) = self.window_for_surface(surface.wl_surface()) else {
            return;
        };

        // If the focus was for a different surface, ignore the request.
        if start_data.focus.is_none()
            || !start_data
                .focus
                .as_ref()
                .unwrap()
                .0
                .same_client_as(&surface.wl_surface().id())
        {
            return;
        }

        let geometry = SpaceElement::geometry(&window.0);
        let Some(loc) = self.space.element_location(&window) else {
            return;
        };
        let (initial_window_location, initial_window_size) = (loc, geometry.size);
        let snap_area = self.snap_area_for(&window);

        with_states(surface.wl_surface(), |states| {
            if let Some(data) = states.data_map.get::<RefCell<SurfaceData>>() {
                data.borrow_mut().resize_state = ResizeState::Resizing(ResizeData::new(
                    edges.into(),
                    initial_window_location,
                    initial_window_size,
                ));
            }
        });

        let start_location = start_data.location;
        let mut resize = ResizeGrabState::new(
            window,
            edges.into(),
            initial_window_location,
            initial_window_size,
            start_location,
        );
        resize.set_snap_area(snap_area);
        let grab = PointerResizeSurfaceGrab { start_data, resize };

        pointer.set_grab(self, grab, serial, Focus::Clear);
    }

    fn ack_configure(&mut self, surface: WlSurface, configure: Configure) {
        if let Configure::Toplevel(configure) = configure {
            if let Some(serial) = with_states(&surface, |states| {
                if let Some(data) = states.data_map.get::<RefCell<SurfaceData>>() {
                    if let ResizeState::WaitingForFinalAck(_, serial) = data.borrow().resize_state {
                        return Some(serial);
                    }
                }

                None
            }) {
                // When the resize grab is released the surface
                // resize state will be set to WaitingForFinalAck
                // and the client will receive a configure request
                // without the resize state to inform the client
                // resizing has finished. Here we will wait for
                // the client to acknowledge the end of the
                // resizing. To check if the surface was resizing
                // before sending the configure we need to use
                // the current state as the received acknowledge
                // will no longer have the resize state set
                let is_resizing = with_states(&surface, |states| {
                    states
                        .cached_state
                        .get::<ToplevelCachedState>()
                        .current()
                        .last_acked
                        .as_ref()
                        .is_some_and(|c| c.state.states.contains(xdg_toplevel::State::Resizing))
                });

                if configure.serial >= serial && is_resizing {
                    with_states(&surface, |states| {
                        let mut data = states
                            .data_map
                            .get::<RefCell<SurfaceData>>()
                            .unwrap()
                            .borrow_mut();
                        if let ResizeState::WaitingForFinalAck(resize_data, _) = data.resize_state {
                            data.resize_state = ResizeState::WaitingForCommit(resize_data);
                        } else {
                            unreachable!()
                        }
                    });
                }
            }

            let window = self
                .space
                .elements()
                .find(|element| element.wl_surface().as_deref() == Some(&surface));
            if let Some(window) = window {
                use xdg_decoration::zv1::server::zxdg_toplevel_decoration_v1::Mode;
                let decoration_is_ssd = configure
                    .state
                    .decoration_mode
                    .map(|mode| mode == Mode::ServerSide);
                if let Some(is_ssd) = decoration_is_ssd {
                    // The panel negotiates a decoration like any Qt window,
                    // and never gets one. Neither does the lock screen: a
                    // header bar over a locked output is not a lock.
                    if !super::is_panel_window(window) && !super::is_lock_window(window) {
                        window.set_ssd(is_ssd);
                    }
                }

                // A fullscreen configure may have been sent before the client's
                // decoration preference was known (clients often request
                // fullscreen and server-side decorations in the same batch). Now
                // that the mode is acked, re-send the size so client-decorated
                // windows fill the whole output instead of reserving space for a
                // header bar that is never drawn.
                let is_fullscreen = window.decoration_state().header_bar.fullscreen;
                if is_fullscreen
                    && let Some(output) = self.space.outputs_for_element(window).first().cloned()
                    && let Some(geometry) = self.space.output_geometry(&output)
                    && let Some(toplevel) = window.0.toplevel()
                {
                    let area = super::output_work_area(&self.space, &output).unwrap_or(geometry);
                    let desired = fullscreen_content_size(area.size, window.is_ssd());
                    if toplevel.with_pending_state(|state| state.size != Some(desired)) {
                        toplevel.with_pending_state(|state| state.size = Some(desired));
                        toplevel.send_configure();
                    }
                }
            }
        }
    }

    fn fullscreen_request(&mut self, surface: ToplevelSurface, wl_output: Option<wl_output::WlOutput>) {
        self.fullscreen_request_xdg(&surface, wl_output);
    }

    fn unfullscreen_request(&mut self, surface: ToplevelSurface) {
        self.unfullscreen_request_xdg(&surface);
    }

    fn maximize_request(&mut self, surface: ToplevelSurface) {
        self.maximize_request_xdg(&surface);
    }

    fn unmaximize_request(&mut self, surface: ToplevelSurface) {
        self.unmaximize_request_xdg(&surface);
    }

    fn minimize_request(&mut self, surface: ToplevelSurface) {
        let Some(window) = self.window_for_surface(surface.wl_surface()) else {
            return;
        };
        self.minimize_request(window);
    }

    fn grab(&mut self, surface: PopupSurface, seat: wl_seat::WlSeat, serial: Serial) {
        let seat: Seat<AnvilState<BackendData>> = Seat::from_resource(&seat).unwrap();
        let kind = PopupKind::Xdg(surface);
        if let Some(root) = find_popup_root_surface(&kind).ok().and_then(|root| {
            self.space
                .elements()
                .find(|w| w.wl_surface().map(|s| *s == root).unwrap_or(false))
                .cloned()
                .map(KeyboardFocusTarget::from)
                .or_else(|| {
                    self.space
                        .outputs()
                        .find_map(|o| {
                            let map = layer_map_for_output(o);
                            map.layer_for_surface(&root, WindowSurfaceType::TOPLEVEL).cloned()
                        })
                        .map(KeyboardFocusTarget::LayerSurface)
                })
        }) {
            let ret = self.popups.grab_popup(root, kind, &seat, serial);

            if let Ok(mut grab) = ret {
                if let Some(keyboard) = seat.get_keyboard() {
                    if keyboard.is_grabbed()
                        && !(keyboard.has_grab(serial)
                            || keyboard.has_grab(grab.previous_serial().unwrap_or(serial)))
                    {
                        grab.ungrab(PopupUngrabStrategy::All);
                        return;
                    }
                    keyboard.set_focus(self, grab.current_grab(), serial);
                    keyboard.set_grab(self, PopupKeyboardGrab::new(&grab), serial);
                }
                if let Some(pointer) = seat.get_pointer() {
                    if pointer.is_grabbed()
                        && !(pointer.has_grab(serial)
                            || pointer.has_grab(grab.previous_serial().unwrap_or_else(|| grab.serial())))
                    {
                        grab.ungrab(PopupUngrabStrategy::All);
                        return;
                    }
                    pointer.set_grab(self, PopupPointerGrab::new(&grab), serial, Focus::Keep);
                }
            }
        }
    }
}

/// The point a window shrinks to: the middle of the panel, in coordinates
/// relative to its output.
fn minimize_point(output_size: Size<i32, Logical>) -> Point<f64, Logical> {
    Point::from((
        output_size.w as f64 / 2.0,
        crate::shell::PANEL_HEIGHT as f64 / 2.0,
    ))
}

impl<BackendData: Backend> AnvilState<BackendData> {
    /// Where a window shrinks to when it is minimized: the middle of the
    /// panel above it. The coordinates are relative to the output, which is the
    /// space render elements are laid out in.
    fn minimize_target(&self, window: &WindowElement) -> Option<Point<f64, Logical>> {
        if let Some(app_id) = window.app_id() {
            if let Some(target) = self.dock_targets.get(&app_id) {
                return Some(*target);
            }
        }
        let output = super::output_for_window(&self.space, window)?;
        let geometry = self.space.output_geometry(&output)?;
        Some(minimize_point(geometry.size))
    }

    /// Start the grow-back animation for a window that has just been mapped.
    fn start_restore_animation(&self, window: &WindowElement) {
        match self.minimize_target(window) {
            Some(target) => window.begin_restore(target),
            // No output is a degenerate layout, not a reason to stay hidden.
            None => window.cancel_minimize(),
        }
    }

    pub fn minimize_request(&mut self, window: WindowElement) {
        if window.is_closing() || window.is_minimizing() {
            return;
        }
        if self.minimized.iter().any(|(w, _)| w == &window) {
            return;
        }
        let Some(location) = self.space.element_location(&window) else {
            return;
        };

        // The window stops taking input and gives up focus as it starts to
        // leave, even though it stays mapped for the animation.
        if let Some(keyboard) = self.seat.get_keyboard() {
            if matches!(
                keyboard.current_focus(),
                Some(KeyboardFocusTarget::Window(w)) if w == window.0
            ) {
                keyboard.set_focus(self, None, SCOUNTER.next_serial());
            }
        }

        if let Some(target) = self.minimize_target(&window) {
            window.begin_minimize(target);
            return;
        }

        // No output to aim at: fall back to disappearing at once.
        self.minimized.push((window.clone(), location));
        self.space.unmap_elem(&window);
        window.decoration_state().last_frame = None;
    }

    pub fn unminimize_request(&mut self, window: WindowElement) {
        // Still on its way to the panel: reverse it where it is, without
        // pretending it ever reached the minimized list.
        if window.is_minimizing() {
            self.start_restore_animation(&window);
            return;
        }
        let Some(index) = self.minimized.iter().position(|(w, _)| w == &window) else {
            return;
        };
        let (_, location) = self.minimized.remove(index);
        self.space.map_element(window.clone(), location, true);
        self.start_restore_animation(&window);
    }

    pub fn restore_last_minimized(&mut self) {
        let Some((window, location)) = self.minimized.pop() else {
            return;
        };
        self.space.map_element(window.clone(), location, true);
        self.start_restore_animation(&window);
    }

    // Shared window-management actions. Both the SSD title-bar buttons and the
    // XDG / X11 protocol request handlers go through these, so a request and a
    // button click always have the exact same effect.

    pub fn close_window(&mut self, window: WindowElement) {
        if window.is_closing() {
            return;
        }
        // Play the close transition first; the client is told to close once it
        // has finished (see `tick_animations`).
        window.begin_close();
        // The window is no longer interactive, so move focus off it.
        self.clear_window_focus(&window);
    }

    /// Deliver a close request to the client without any transition.
    pub fn send_close(&mut self, window: &WindowElement) {
        match window.0.underlying_surface() {
            WindowSurface::Wayland(w) => w.send_close(),
            #[cfg(feature = "xwayland")]
            WindowSurface::X11(w) => {
                let _ = w.close();
            }
        }
    }

    pub fn maximize_window(&mut self, window: WindowElement) {
        match window.0.underlying_surface() {
            WindowSurface::Wayland(w) => self.maximize_request_xdg(w),
            #[cfg(feature = "xwayland")]
            WindowSurface::X11(w) => self.maximize_request_x11(w),
        }
    }

    pub fn unmaximize_window(&mut self, window: WindowElement) {
        match window.0.underlying_surface() {
            WindowSurface::Wayland(w) => self.unmaximize_request_xdg(w),
            #[cfg(feature = "xwayland")]
            WindowSurface::X11(w) => self.unmaximize_request_x11(w),
        }
    }

    /// Move `window` back to `target`, configuring the client and animating the
    /// transition. When the target carries a compositor-owned content size
    /// (server-decorated windows) the frame animates straight to it; when it
    /// doesn't (client-decorated) the client chooses its own size and the
    /// transition waits for the commit.
    fn restore_window(&mut self, window: &WindowElement, target: RestoreTarget) {
        let is_ssd = window.is_ssd();
        match (window.0.underlying_surface(), target.content) {
            (WindowSurface::Wayland(toplevel), content) => {
                toplevel.with_pending_state(|state| {
                    state.states.unset(xdg_toplevel::State::Maximized);
                    // Client-decorated windows need the size as much as
                    // server-decorated ones: clearing the state alone would
                    // leave a full-screen-sized window with no maximized state.
                    state.size = content;
                });
                if toplevel.is_initial_configure_sent() {
                    toplevel.send_configure();
                }
            }
            #[cfg(feature = "xwayland")]
            (WindowSurface::X11(surface), Some(content)) => {
                let rect = Rectangle::new(target.loc, decorated_content_size(content, is_ssd));
                if let Err(err) = surface.configure(rect) {
                    tracing::warn!(?err, "Failed to configure restored X11 window");
                }
            }
            #[cfg(feature = "xwayland")]
            (WindowSurface::X11(_), None) => {}
        }

        self.animate_restore(window, target.loc, target.content.filter(|_| is_ssd));
    }

    /// Play the restore transition for `window` at `loc`. With a
    /// compositor-owned `content` size (server-decorated) the frame animates
    /// straight to it; without one (client-decorated) the client picks its own
    /// size and the transition waits for the commit.
    fn animate_restore(
        &mut self,
        window: &WindowElement,
        loc: Point<i32, Logical>,
        content: Option<Size<i32, Logical>>,
    ) {
        match content {
            Some(size) => self.animate_window(window, size, loc),
            None => self.animate_client_unmaximize(window, loc),
        }
    }

    /// The titlebar maximize button's behaviour: toggle the window between
    /// maximized and floating. A snapped (tiled) window un-snaps, and a client
    /// that put itself fullscreen exits that instead, so the user is never
    /// stuck. Shared by the button and the top-edge snap zone.
    pub fn toggle_maximize(&mut self, window: WindowElement) {
        let fullscreen = window.decoration_state().header_bar.fullscreen;
        // A snapped window is told it is maximized, so the snap must be
        // checked first: otherwise the button would take the unmaximize path,
        // which has no floating geometry to restore and would do nothing.
        let tiled = window.decoration_state().is_snapped();
        if fullscreen {
            self.unfullscreen_window(window);
        } else if tiled {
            self.unsnap_window(window);
        } else if window.is_maximized() {
            self.unmaximize_window(window);
        } else {
            self.maximize_window(window);
        }
    }

    /// Restore a snapped window to its floating geometry with the same
    /// transition as an unmaximize, then re-tile whatever is left of its group.
    pub fn unsnap_window(&mut self, window: WindowElement) {
        // Leaving the group: stop treating this window as tiled so its grip and
        // the shared grid no longer apply to it.
        let Some(snap) = window.decoration_state().snap.take() else {
            return;
        };
        // Raise the window above the rest of the snap group without moving it,
        // so the transition is visible and its position can animate to the
        // target rather than jumping there.
        if let Some(current) = self.space.element_location(&window) {
            self.space.map_element(window.clone(), current, true);
        }

        let Some(target) = super::restore_target(&self.space, &window, snap.floating) else {
            self.recenter_snap_group(&window);
            return;
        };
        self.restore_window(&window, target);

        // The members left behind re-tile onto a fresh centered grid.
        self.recenter_snap_group(&window);
    }

    pub fn fullscreen_window(&mut self, window: WindowElement) {
        match window.0.underlying_surface() {
            WindowSurface::Wayland(w) => self.fullscreen_request_xdg(w, None),
            #[cfg(feature = "xwayland")]
            WindowSurface::X11(w) => self.fullscreen_request_x11(w),
        }
    }

    pub fn unfullscreen_window(&mut self, window: WindowElement) {
        match window.0.underlying_surface() {
            WindowSurface::Wayland(w) => self.unfullscreen_request_xdg(w),
            #[cfg(feature = "xwayland")]
            WindowSurface::X11(w) => self.unfullscreen_request_x11(w),
        }
    }

    fn maximize_request_xdg(&mut self, surface: &ToplevelSurface) {
        // NOTE: This should use layer-shell when it is implemented to
        // get the correct maximum size
        let Some(window) = self.window_for_surface(surface.wl_surface()) else {
            return;
        };
        // A titlebar gesture can ask to maximize in the same click sequence
        // that started a move. Applying it would grow the window under the
        // hand (a full-work-area window being dragged), so the move owns the
        // window until the drag ends. Answer the request by staying floating.
        if self.dragging_window.as_ref() == Some(&window) {
            surface.with_pending_state(|state| {
                state.states.unset(xdg_toplevel::State::Maximized);
            });
            if surface.is_initial_configure_sent() {
                surface.send_configure();
            }
            return;
        }
        // Maximizing supersedes any snap; the floating geometry would be stale.
        window.decoration_state().clear_snap();
        let outputs_for_window = self.space.outputs_for_element(&window);
        let output = outputs_for_window
            .first()
            // The window hasn't been mapped yet, use the primary output instead
            .or_else(|| self.space.outputs().next());

        // Remember where the window was so unmaximizing can put it back, stored
        // as a fraction of the work area so it survives resolution changes.
        // Server-decorated windows also restore the compositor-owned size;
        // client-decorated windows restore their own size, but the remembered
        // size is still used to anchor the pointer while dragging out of
        // maximize (it is never forced on the client).
        let already_maximized =
            surface.with_pending_state(|state| state.states.contains(xdg_toplevel::State::Maximized));
        if !already_maximized {
            // Where to come back to: the place the hand picked the window up,
            // if a drag carried it here. A window dragged onto the top edge is
            // under the pointer, and the pointer is not where the window
            // belongs. Falls back to where the window stands now for a maximize
            // nobody dragged it into (the titlebar button, the client itself).
            let restore = window
                .take_pickup()
                .or_else(|| super::relative_geometry_of(&self.space, &window))
                .map(Restore::Maximize);
            window.decoration_state().restore = restore;
        }

        let target = output.and_then(|output| super::output_work_area(&self.space, output));
        surface.with_pending_state(|state| {
            state.states.set(xdg_toplevel::State::Maximized);
            state.size = target.map(|geo| maximize_content_size(geo.size, window.is_ssd()));
        });
        if let Some(geometry) = target {
            // Animate from the floating geometry to the maximized one instead of
            // snapping, even though the client is configured immediately.
            let start_loc = self.space.element_location(&window).unwrap_or(geometry.loc);
            self.animate_window(
                &window,
                maximize_content_size(geometry.size, window.is_ssd()),
                geometry.loc,
            );
            // Raise/focus the window without moving it off its start position.
            self.space.map_element(window, start_loc, true);
        }

        // The protocol demands us to always reply with a configure,
        // regardless of we fulfilled the request or not
        if surface.is_initial_configure_sent() {
            surface.send_configure();
        } else {
            // Will be sent during initial configure
        }
    }

    fn unmaximize_request_xdg(&mut self, surface: &ToplevelSurface) {
        let Some(window) = self.window_for_surface(surface.wl_surface()) else {
            return;
        };
        // A snapped (tiled) window is told it is maximized, so a client-side
        // unmaximize (its own titlebar button) must leave the snap group rather
        // than the maximized state, which has no floating geometry stored.
        // `unsnap_window` sends the configure that answers this request.
        if window.decoration_state().is_snapped() {
            self.unsnap_window(window);
            return;
        }
        // Take the restore first: the `decoration_state()` borrow must end
        // before `restore_target` reads the decoration kind again.
        let restore = window.decoration_state().take_maximize_restore();
        let target = restore
            .and_then(|restore| super::restore_target(&self.space, &window, restore))
            .or_else(|| {
                // Nothing was recorded to restore to — the window was maximized
                // before it was ever floating. Clearing the state alone would
                // leave a full-screen window under a window's titlebar, so it
                // gets a windowed size in the middle of its work area instead.
                let area = super::output_for_window(&self.space, &window)
                    .and_then(|output| super::output_work_area(&self.space, &output))?;
                let content = default_floating_content_size(area, window.is_ssd());
                let size = decorated_content_size(content, window.is_ssd());
                Some(RestoreTarget {
                    loc: (area.loc
                        + Point::from((
                            (area.size.w - size.w) / 2,
                            (area.size.h - size.h) / 2,
                        ))),
                    content: Some(content),
                })
            });

        match target {
            // `restore_window` sends the configure that answers the request.
            Some(target) => self.restore_window(&window, target),
            None => {
                // No output to restore onto, either. Answer the request by
                // clearing the maximized state.
                surface.with_pending_state(|state| {
                    state.states.unset(xdg_toplevel::State::Maximized);
                });
                if surface.is_initial_configure_sent() {
                    surface.send_configure();
                }
            }
        }
    }

    fn fullscreen_request_xdg(&mut self, surface: &ToplevelSurface, mut wl_output: Option<wl_output::WlOutput>) {
        // NOTE: This is only one part of the solution. We can set the
        // location and configure size here, but the surface should be rendered fullscreen
        // independently from its buffer size
        let wl_surface = surface.wl_surface();

        let Some(window) = self.window_for_surface(wl_surface) else {
            return;
        };
        // Fullscreen supersedes any snap; dragging a fullscreen window must not
        // restore a stale floating geometry.
        window.decoration_state().clear_snap();
        // A specific output may be requested; otherwise use the output the window
        // is actually on, not `Space`'s arbitrary first output.
        let output = wl_output
            .as_ref()
            .and_then(Output::from_resource)
            .or_else(|| super::output_for_window(&self.space, &window))
            .or_else(|| self.space.outputs().next().cloned());
        let Some(output) = output else {
            return;
        };
        let Some(output_geo) = self.space.output_geometry(&output) else {
            return;
        };

        let Ok(client) = self.display_handle.get_client(wl_surface.id()) else {
            return;
        };
        for client_output in output.client_outputs(&client) {
            wl_output = Some(client_output);
        }

        // Remember where the window was, relative to the output it is being
        // fullscreened on, so unfullscreening can put it back on the same
        // monitor. Skip storing a zero-sized restore (the window may not have
        // committed a buffer yet — Firefox, for instance, starts fullscreen).
        let restore = super::relative_geometry_of_output(&self.space, &output, &window)
            .filter(|rel| rel.w > 0.0 && rel.h > 0.0);
        let mut state = window.decoration_state();
        state.header_bar.fullscreen = true;
        state.header_bar.pointer_loc = None;
        if matches!(state.restore, Some(Restore::Fullscreen { .. }) | None) {
            state.restore = restore.map(|rel| Restore::Fullscreen {
                output: output.downgrade(),
                floating: rel,
            });
        }
        drop(state);

        // A fullscreen window covers the whole output, including any
        // layer-shell exclusive zone: the panel is hidden while fullscreen.
        let is_ssd = window.is_ssd();
        surface.with_pending_state(|state| {
            state.states.set(xdg_toplevel::State::Fullscreen);
            state.size = Some(fullscreen_content_size(output_geo.size, is_ssd));
            state.fullscreen_output = wl_output;
        });
        output.user_data().insert_if_missing(FullscreenSurface::default);
        if let Some(fs) = output.user_data().get::<FullscreenSurface>() {
            // Don't leak a previous fullscreen window if a second one takes over.
            if let Some(prev) = fs.get()
                && prev.wl_surface().as_deref() != Some(wl_surface)
            {
                tracing::debug!("Replacing previous fullscreen window");
            }
            fs.set(window.clone());
        }
        trace!("Fullscreening: {:?}", window);

        // The protocol demands us to always reply with a configure,
        // regardless of we fulfilled the request or not
        if surface.is_initial_configure_sent() {
            surface.send_configure();
        } else {
            // Will be sent during initial configure
        }
    }

    fn unfullscreen_request_xdg(&mut self, surface: &ToplevelSurface) {
        let wl_surface = surface.wl_surface();
        let restore = self
            .space
            .elements()
            .find(|window| window.wl_surface().map(|s| &*s == wl_surface).unwrap_or(false))
            .and_then(|window| {
                let mut state = window.decoration_state();
                state.header_bar.fullscreen = false;
                state.header_bar.pointer_loc = None;
                state
                    .take_fullscreen_restore()
                    .map(|(output, rel)| (window.clone(), output, rel))
            });

        let geometry = restore.as_ref().and_then(|(window, output, rel)| {
            // The output the window was fullscreened on may have been removed.
            let output = output
                .upgrade()
                .filter(|output| self.space.outputs().any(|o| o == output))
                .or_else(|| super::output_for_window(&self.space, window))?;
            super::absolute_geometry_for_output(&self.space, &output, *rel, window.is_ssd())
        });
        // If there's no stored restore (window spawned fullscreen), fall back
        // to the current output's work area so the client gets a real size
        // instead of 0×0.
        let geometry = geometry.or_else(|| {
            let window = self
                .space
                .elements()
                .find(|w| w.wl_surface().map(|s| &*s == wl_surface).unwrap_or(false))
                .cloned()?;
            let output = super::output_for_window(&self.space, &window)?;
            let area = super::output_work_area(&self.space, &output)?;
            let is_ssd = window.is_ssd();
            let size = fullscreen_content_size(area.size, is_ssd);
            Some((area.loc, size))
        });
        let ret = surface.with_pending_state(|state| {
            state.states.unset(xdg_toplevel::State::Fullscreen);
            state.size = geometry.map(|(_, size)| size);
            state.fullscreen_output.take()
        });
        if let Some((location, _)) = geometry
            && let Some((window, _, _)) = restore
        {
            // Back where it was, in its own slot: no re-map, which would
            // otherwise put the unfullscreened window over whatever the user
            // had focused since.
            self.space.relocate_element(&window, location);
        }

        // Clear the output's fullscreen surface so rendering falls back to the
        // normal space layout. This must happen even when the client did not
        // name an output, otherwise the fullscreen render path keeps drawing
        // the window (and hides the panel) with a stale size.
        let client_output = ret.and_then(|output| Output::from_resource(&output));
        let target = client_output
            .clone()
            .or_else(|| {
                self.space.elements()
                    .find(|w| w.wl_surface().map(|s| &*s == wl_surface).unwrap_or(false))
                    .and_then(|window| super::output_for_window(&self.space, window))
            });
        if let Some(output) = target {
            if let Some(fullscreen) = output.user_data().get::<FullscreenSurface>() {
                trace!("Unfullscreening: {:?}", fullscreen.get());
                fullscreen.clear();
                self.backend_data.reset_buffers(&output);
            }
        }

        // The protocol demands us to always reply with a configure,
        // regardless of we fulfilled the request or not
        if surface.is_initial_configure_sent() {
            surface.send_configure();
        } else {
            // Will be sent during initial configure
        }
    }

    pub fn move_request_xdg(&mut self, surface: &ToplevelSurface, seat: &Seat<Self>, serial: Serial) {
        if let Some(touch) = seat.get_touch() {
            if touch.has_grab(serial) {
                let start_data = touch.grab_start_data().unwrap();

                // If the client disconnects after requesting a move
                // we can just ignore the request
                let Some(window) = self.window_for_surface(surface.wl_surface()) else {
                    return;
                };

                // If the focus was for a different surface, ignore the request.
                if start_data.focus.is_none()
                    || !start_data
                        .focus
                        .as_ref()
                        .unwrap()
                        .0
                        .same_client_as(&surface.wl_surface().id())
                {
                    return;
                }

        let Some(mut initial_window_location) = self.space.element_location(&window) else {
            return;
        };
        let was_snapped = window.decoration_state().is_snapped();
        let was_maximized = surface.with_pending_state(|state| {
            state.states.contains(xdg_toplevel::State::Maximized)
        });
        let suppress_snap = window
            .decoration_state()
            .snap
            .map(|snap| snap.zone)
            .or(was_maximized.then_some(SnapZone::Maximize))
            // A window whose titlebar starts inside an edge band — because it
            // is already at the top of the work area, or is larger than the
            // work area — would otherwise maximize on the first motion before
            // the hand has moved anywhere. The zone the drag starts in is the
            // one being left, not one being chosen.
            .or_else(|| {
                self.snap_zone_at(start_data.location, Some(&window))
                    .map(|target| super::grabs::suppress_start_zone(target.zone))
            });

        // Where the hand is picking the window up from, before anything moves
        // it: what a drop that tiles or maximizes the window must remember is
        // this place, not wherever the drag carries it.
        self.remember_pickup(&window);

        // If the surface is maximized, unmaximize it and keep the touch over
        // the same spot on the titlebar while the window restores.
        let mut restore_size = None;
        let mut anchor = None;
        let mut client_unmaximize = false;
        if !was_snapped
            && surface.with_pending_state(|state| {
                state.states.contains(xdg_toplevel::State::Maximized)
            })
        {
            let decorated_size = self
                .space
                .element_geometry(&window)
                .map(|geo| geo.size)
                .unwrap_or_default();
            let restore = window.decoration_state().take_maximize_restore();
            // The size the window is going back to. A window that was maximized
            // before it was ever floating — it opened that way, or it is a
            // session restore — has nothing recorded, and with no size the
            // arithmetic below keeps the window at its own origin: the work
            // area's top-left corner, wherever the pointer happens to be. A
            // windowed part of the work area is the answer when there is nothing
            // better.
            let area = super::output_for_window(&self.space, &window)
                .and_then(|output| super::output_work_area(&self.space, &output));
            let intended = restore
                .and_then(|rel| super::absolute_geometry(&self.space, &window, rel))
                .map(|(_, content)| content)
                .or_else(|| area.map(|area| default_floating_content_size(area, window.is_ssd())));
            // A server-decorated window has a compositor-owned size to restore,
            // so the pointer can be anchored against it directly. A
            // client-decorated window picks its own size, so the anchor is
            // captured against the current (maximized) frame and reapplied to
            // whatever size the client commits — but the *first* frame is placed
            // as though the client had already picked, or the window sits in the
            // corner it was maximized into until a commit and a motion have gone
            // by.
            if window.is_ssd() {
                restore_size = intended;
                initial_window_location = restore_drag_location(
                    initial_window_location,
                    decorated_size,
                    start_data.location,
                    restore_size,
                    true,
                );
            } else {
                let expected = intended
                    .map(|content| decorated_content_size(content, false))
                    .unwrap_or(decorated_size);
                // The size the window is going *back* to, not the one it is being dragged
                // out of: the client has not chosen yet, so the window is still maximized,
                // and anchoring against that aims at the far-left edge of a full-width
                // window.
                let captured = DragAnchor::capture(
                    initial_window_location,
                    decorated_size,
                    expected,
                    start_data.location,
                );
                initial_window_location = captured.locate(start_data.location);
                anchor = Some(captured);
                client_unmaximize = true;
            }
            surface.with_pending_state(|state| {
                state.states.unset(xdg_toplevel::State::Maximized);
                // The client is told the remembered floating size, not just
                // that it is no longer maximized. Without it a client may keep
                // its full-screen size while reporting that it floats.
                state.size = restore_size.or(intended);
            });
            surface.send_configure();
        }

        // From here the drag owns the window: it aims the restore transition
        // above rather than moving the window underneath it, so the window
        // travels out of the corner it was maximized into and the hand takes it
        // from there.
        self.dragging_window = Some(window.clone());

        // A snapped window restores to its floating size as the drag starts,
        // which supersedes the unmaximize above: that one configured the client
        // and started a transition of its own, and it is the size this window
        // was recorded at that it restores to.
        if let Some(restored) = self.take_snap_restore_for_drag(&window, start_data.location) {
            initial_window_location = restored;
            anchor = None;
            client_unmaximize = false;
            restore_size = None;
        }

        if client_unmaximize || restore_size.is_some() {
            // Server-decorated: animate to the known size. Client-decorated:
            // wait for the client to commit its own size first.
            self.animate_restore(&window, initial_window_location, restore_size);
        }

        let grab = TouchMoveSurfaceGrab {
            start_data,
            window,
            initial_window_location,
            anchor,
            snap_target: None,
            suppress_snap,
        };

        touch.set_grab(self, grab, serial);
        return;
            }
        }

        let Some(pointer) = seat.get_pointer() else {
            return;
        };

        // Check that this surface has a click grab.
        if !pointer.has_grab(serial) {
            return;
        }

        let Some(start_data) = pointer.grab_start_data() else {
            return;
        };

        // If the client disconnects after requesting a move
        // we can just ignore the request
        let Some(window) = self.window_for_surface(surface.wl_surface()) else {
            return;
        };

        // If the focus was for a different surface, ignore the request.
        if start_data.focus.is_none()
            || !start_data
                .focus
                .as_ref()
                .unwrap()
                .0
                .same_client_as(&surface.wl_surface().id())
        {
            return;
        }

        let Some(mut initial_window_location) = self.space.element_location(&window) else {
            tracing::debug!("move request ignored: window has no location");
            return;
        };
        let was_snapped = window.decoration_state().is_snapped();
        let was_maximized = surface.with_pending_state(|state| {
            state.states.contains(xdg_toplevel::State::Maximized)
        });
        let suppress_snap = window
            .decoration_state()
            .snap
            .map(|snap| snap.zone)
            .or(was_maximized.then_some(SnapZone::Maximize))
            // A window whose titlebar starts inside an edge band — because it
            // is already at the top of the work area, or is larger than the
            // work area — would otherwise maximize on the first motion before
            // the hand has moved anywhere. The zone the drag starts in is the
            // one being left, not one being chosen.
            .or_else(|| {
                self.snap_zone_at(start_data.location, Some(&window))
                    .map(|target| super::grabs::suppress_start_zone(target.zone))
            });

        // Where the hand is picking the window up from, before anything moves
        // it: what a drop that tiles or maximizes the window must remember is
        // this place, not wherever the drag carries it.
        self.remember_pickup(&window);

        // If the surface is maximized, unmaximize it and keep the pointer over
        // the same spot on the titlebar while the window restores.
        let mut restore_size = None;
        let mut anchor = None;
        let mut client_unmaximize = false;
        if !was_snapped
            && surface.with_pending_state(|state| {
                state.states.contains(xdg_toplevel::State::Maximized)
            })
        {
            let decorated_size = self
                .space
                .element_geometry(&window)
                .map(|geo| geo.size)
                .unwrap_or_default();
            let restore = window.decoration_state().take_maximize_restore();
            // The size the window is going back to. A window that was maximized
            // before it was ever floating — it opened that way, or it is a
            // session restore — has nothing recorded, and with no size the
            // arithmetic below keeps the window at its own origin: the work
            // area's top-left corner, wherever the pointer happens to be. A
            // windowed part of the work area is the answer when there is nothing
            // better.
            let area = super::output_for_window(&self.space, &window)
                .and_then(|output| super::output_work_area(&self.space, &output));
            let intended = restore
                .and_then(|rel| super::absolute_geometry(&self.space, &window, rel))
                .map(|(_, content)| content)
                .or_else(|| area.map(|area| default_floating_content_size(area, window.is_ssd())));
            // A server-decorated window has a compositor-owned size to restore,
            // so the pointer can be anchored against it directly. A
            // client-decorated window picks its own size, so the anchor is
            // captured against the current (maximized) frame and reapplied to
            // whatever size the client commits — but the *first* frame is placed
            // as though the client had already picked, or the window sits in the
            // corner it was maximized into until a commit and a motion have gone
            // by.
            if window.is_ssd() {
                restore_size = intended;
                initial_window_location = restore_drag_location(
                    initial_window_location,
                    decorated_size,
                    start_data.location,
                    restore_size,
                    true,
                );
            } else {
                let expected = intended
                    .map(|content| decorated_content_size(content, false))
                    .unwrap_or(decorated_size);
                // The size the window is going *back* to, not the one it is being dragged
                // out of: the client has not chosen yet, so the window is still maximized,
                // and anchoring against that aims at the far-left edge of a full-width
                // window.
                let captured = DragAnchor::capture(
                    initial_window_location,
                    decorated_size,
                    expected,
                    start_data.location,
                );
                initial_window_location = captured.locate(start_data.location);
                anchor = Some(captured);
                client_unmaximize = true;
            }
            surface.with_pending_state(|state| {
                state.states.unset(xdg_toplevel::State::Maximized);
                // The client is told the remembered floating size, not just
                // that it is no longer maximized. Without it a client may keep
                // its full-screen size while reporting that it floats.
                state.size = restore_size.or(intended);
            });
            surface.send_configure();
        }

        // From here the drag owns the window: it aims the restore transition
        // above rather than moving the window underneath it, so the window
        // travels out of the corner it was maximized into and the hand takes it
        // from there.
        self.dragging_window = Some(window.clone());

        // A snapped window restores to its floating size as the drag starts,
        // which supersedes the unmaximize above: that one configured the client
        // and started a transition of its own, and it is the size this window
        // was recorded at that it restores to.
        if let Some(restored) = self.take_snap_restore_for_drag(&window, start_data.location) {
            initial_window_location = restored;
            anchor = None;
            client_unmaximize = false;
            restore_size = None;
        }

        if client_unmaximize || restore_size.is_some() {
            // Server-decorated: animate to the known size. Client-decorated:
            // wait for the client to commit its own size first.
            self.animate_restore(&window, initial_window_location, restore_size);
        }

        let grab = PointerMoveSurfaceGrab {
            start_data,
            window,
            initial_window_location,
            anchor,
            snap_target: None,
            suppress_snap,
        };

        pointer.set_grab(self, grab, serial, Focus::Clear);
    }

    fn unconstrain_popup(&self, popup: &PopupSurface) {
        let Ok(root) = find_popup_root_surface(&PopupKind::Xdg(popup.clone())) else {
            return;
        };
        let Some(window) = self.window_for_surface(&root) else {
            return;
        };

        let mut outputs_for_window = self.space.outputs_for_element(&window);
        if outputs_for_window.is_empty() {
            return;
        }

        // Get a union of all outputs' geometries. `outputs_for_element` can
        // name an output that has been unmapped in the meantime, so a missing
        // geometry is skipped rather than unwrapped.
        let Some(first) = outputs_for_window.pop() else {
            return;
        };
        let Some(mut outputs_geo) = self.space.output_geometry(&first) else {
            return;
        };
        for output in outputs_for_window {
            if let Some(geometry) = self.space.output_geometry(&output) {
                outputs_geo = outputs_geo.merge(geometry);
            }
        }

        let Some(window_geo) = self.space.element_geometry(&window) else {
            return;
        };

        // The target geometry for the positioner should be relative to its parent's geometry, so
        // we will compute that here.
        let mut target = outputs_geo;
        target.loc -= get_popup_toplevel_coords(&PopupKind::Xdg(popup.clone()));
        target.loc -= window_geo.loc;

        popup.with_pending_state(|state| {
            state.geometry = state.positioner.get_unconstrained_geometry(target);
        });
    }
}

/// Update a toplevel's committed geometry and drive the resize pipeline after a
/// buffer commit. Must run after `on_commit_buffer_handler`/`Window::on_commit`
/// so the resize snapshot matches the buffer that will be rendered.
pub(crate) fn handle_toplevel_commit(space: &mut Space<WindowElement>, surface: &WlSurface) -> Option<()> {
    let window = space
        .elements()
        .find(|w| w.wl_surface().as_deref() == Some(surface))
        .cloned()?;

    let window_loc = space.element_location(&window)?;
    // `resize_content_size` uses the surface bbox for SSD windows so the move
    // and resize land on the same commit; client-decorated windows keep using
    // their declared geometry.
    let geometry = window.committed_content_size();

    // A window that went up before the client had said how big it is gets
    // moved into the middle now that it has. This is the only moment the
    // information exists: a Wayland client picks its own size, and the first
    // commit carrying one is what tells us. The window is centered by the same
    // measure it was mapped with — the decorated geometry — so the frame's
    // middle is the area's middle.
    // `with_state` rather than a held `decoration_state()` borrow: the flag is
    // read and cleared on its own, and `geometry` below is called with no
    // borrow alive. Reading it inside a held borrow re-enters the same
    // `RefCell` — the panic `with_state`'s own comment warns about.
    let (wants_center, center_area) = window.with_state(|state| {
        let wanted = state.center_when_sized;
        let area = state.center_area.take();
        if wanted {
            state.center_when_sized = false;
        }
        (wanted, area)
    });
    if wants_center {
        let size = window.geometry().size;
        let content = window.committed_content_size();
        if content.w > 0 && content.h > 0 {
            let effective = if size.w > 0 && size.h > 0 { size } else { content };
            let area = center_area.unwrap_or_else(|| {
                let at = (window_loc + window.bbox().loc).to_f64()
                    + Point::from((effective.w as f64 / 2.0, effective.h as f64 / 2.0));
                work_area_under(space, at)
            });
            let location = centered_in(area, effective);
            space.relocate_element(&window, location);
        } else {
            // Still no size to center by: the next commit carrying one tries
            // again.
            window.with_state(|state| {
                state.center_when_sized = true;
                state.center_area = center_area;
            });
        }
    }

    // A client-decorated unmaximize is waiting for the size the client chose;
    // start the transition for real as soon as it commits a different size.
    if let Some(animation) = window.decoration_state().animation.as_mut()
        && animation.content_pending()
        && geometry != animation.start_content()
    {
        animation.resolve_content(geometry, Instant::now());
    }

    // Read the *committed* resize state (if any) and snapshot the committed
    // geometry atomically with the buffer. The displayed frame is always taken
    // from this snapshot, so a request can never advance what is drawn. This
    // covers the in-progress state and the final ack/commit states.
    let resize = with_states(window.wl_surface().as_deref()?, |states| {
        let data = states.data_map.get::<RefCell<SurfaceData>>()?;
        let mut data = data.borrow_mut();
        match &mut data.resize_state {
            ResizeState::Resizing(resize)
            | ResizeState::WaitingForFinalAck(resize, _)
            | ResizeState::WaitingForCommit(resize) => {
                resize.committed_size = geometry;
                Some(*resize)
            }
            ResizeState::NotResizing => None,
        }
    });

    let new_loc: Option<Point<Option<i32>, Logical>> = resize
        .filter(|resize| resize.edges.intersects(ResizeEdge::TOP_LEFT))
        .map(|resize| {
            let loc = resize.initial_window_location;
            let size = resize.initial_window_size;

            // The edge opposite the one being dragged stays fixed.
            let new_x = resize
                .edges
                .intersects(ResizeEdge::LEFT)
                .then_some(loc.x + (size.w - geometry.w));

            let new_y = resize
                .edges
                .intersects(ResizeEdge::TOP)
                .then_some(loc.y + (size.h - geometry.h));

            (new_x, new_y).into()
        });

    if let Some(new_loc) = new_loc {
        let mut window_loc = space.element_location(&window)?;
        if let Some(new_x) = new_loc.x {
            window_loc.x = new_x;
        }
        if let Some(new_y) = new_loc.y {
            window_loc.y = new_y;
        }

        if new_loc.x.is_some() || new_loc.y.is_some() {
            // If TOP or LEFT side of the window got resized, we have to move it
            space.relocate_element(&window, window_loc);
        }
    }

    // Advance the serialized resize pipeline immediately: if the latest intended
    // size differs from the size that was just committed, request it now instead
    // of waiting for another pointer frame. This runs for every resize edge.
    advance_resize_configure(&window, space);

    // The final commit has landed; leave the resize state so the displayed
    // geometry becomes the plain committed geometry.
    if let Some(surface) = window.wl_surface() {
        with_states(&surface, |states| {
            if let Some(data) = states.data_map.get::<RefCell<SurfaceData>>() {
                let mut data = data.borrow_mut();
                if matches!(data.resize_state, ResizeState::WaitingForCommit(_)) {
                    data.resize_state = ResizeState::NotResizing;
                }
            }
        });
    }

    Some(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_window_minimizes_towards_the_middle_of_the_panel() {
        // The target is the middle of the panel, in the output-relative
        // coordinates the renderer uses, not the window's own center.
        let target = minimize_point(Size::from((1920, 1080)));
        assert_eq!(target.x, 960.0);
        assert_eq!(target.y, crate::shell::PANEL_HEIGHT as f64 / 2.0);

        // A taller output keeps the target on the panel, not halfway down.
        let target = minimize_point(Size::from((1280, 800)));
        assert_eq!(target.x, 640.0);
        assert_eq!(target.y, crate::shell::PANEL_HEIGHT as f64 / 2.0);
    }

    #[test]
    fn a_new_window_lands_in_the_middle_of_its_area() {
        // An even split, both axes.
        let area = Rectangle::new(Point::from((0, 0)), Size::from((1280, 720)));
        assert_eq!(
            centered_in(area, Size::from((800, 600))),
            Point::from((240, 60))
        );
        // Odd leftover pixels go to the right and bottom, not the left and top:
        // the window stays wholly inside, one pixel off-centre at worst.
        assert_eq!(
            centered_in(area, Size::from((801, 601))),
            Point::from((239, 59))
        );
        // A work area offset by the panel and any dock still centers into its
        // own middle, not the output's.
        let offset = Rectangle::new(Point::from((100, 50)), Size::from((1000, 800)));
        assert_eq!(
            centered_in(offset, Size::from((400, 300))),
            Point::from((400, 300))
        );
        // Larger than its area: the top-left is the area's corner rather than a
        // negative offset, so the titlebar cannot be centred off the top edge
        // where it can be neither read nor grabbed.
        assert_eq!(
            centered_in(area, Size::from((1400, 900))),
            Point::from((0, 0))
        );
        let offset = Rectangle::new(Point::from((100, 50)), Size::from((1000, 800)));
        assert_eq!(
            centered_in(offset, Size::from((1400, 900))),
            Point::from((100, 50))
        );
    }

    #[test]
    fn dragging_out_of_maximize_lands_under_the_pointer() {
        // The work-area corner the maximized window sits at, a pointer that
        // grabbed the titlebar a third of the way along, and the floating size
        // the window is going back to.
        let at_corner = Point::from((0, 0));
        let maximized = Size::from((1920, 1100));
        let grab = Point::from((600.0, 15.0));
        let floating = Some(Size::from((1150, 640)));

        let restored = restore_drag_location(at_corner, maximized, grab, floating, true);
        assert_ne!(
            restored,
            at_corner,
            "the window was dragged out and stayed in the corner"
        );
        // The pointer keeps its place on the titlebar: the same fraction along
        // (600/1920), and the same distance down.
        let decorated_w = f64::from(1150 + 2 * 2);
        assert!((grab.x - (restored.x as f64 + (600.0 / 1920.0) * decorated_w)).abs() < 1.0);
        assert!((grab.y - restored.y as f64).abs() < 16.0, "the titlebar left the pointer");

        // Which is exactly what does not happen when there is no size to restore
        // to: the fraction cancels the window's own width and the answer is the
        // window's own origin — the corner — however far along the pointer was.
        assert_eq!(
            restore_drag_location(at_corner, maximized, grab, None, true),
            at_corner,
            "the degenerate case this default exists to avoid"
        );

        // So a window with nothing recorded is given one, and that places it.
        let area = Rectangle::new(at_corner, Size::from((1920, 1080)));
        let default = default_floating_content_size(area, true);
        assert!(default.w < 1920 && default.h < 1080, "the default is not windowed");
        let placed = restore_drag_location(at_corner, maximized, grab, Some(default), true);
        assert_ne!(placed, at_corner, "the default did not place the window");
        assert!(placed.x > 0 && placed.x < 1920 - default.w, "it landed off the screen");
    }

    #[test]
    fn restore_drag_keeps_relative_grab() {
        let loc = Point::from((0, 0));
        let decorated = Size::from((1280, 800));
        let grab = Point::from((640.0, 15.0));
        let restore = Some(Size::from((640, 480)));
        // new decorated width = 640 + 4 = 644; middle -> 322
        // origin = (640 - 322, 15 - 15) = (318, 0)
        assert_eq!(
            restore_drag_location(loc, decorated, grab, restore, true),
            Point::from((318, 0))
        );

        // no restore size -> fraction of the current width is unchanged
        let out = restore_drag_location(loc, decorated, grab, None, true);
        assert_eq!(out, Point::from((0, 0)));
    }
}
