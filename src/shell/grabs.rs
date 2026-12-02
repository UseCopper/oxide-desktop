use std::cell::RefCell;

use smithay::{
    backend::input::InputTime,
    desktop::{Space, WindowSurface},
    input::{
        pointer::{
            AxisFrame, ButtonEvent, GestureHoldBeginEvent, GestureHoldEndEvent, GesturePinchBeginEvent,
            GesturePinchEndEvent, GesturePinchUpdateEvent, GestureSwipeBeginEvent, GestureSwipeEndEvent,
            GestureSwipeUpdateEvent, GrabStartData as PointerGrabStartData, MotionEvent, PointerGrab,
            PointerInnerHandle, RelativeMotionEvent,
        },
        touch::{GrabStartData as TouchGrabStartData, TouchGrab},
    },
    reexports::wayland_protocols::xdg::shell::server::xdg_toplevel,
    utils::{IsAlive, Logical, Point, Serial, Size, SERIAL_COUNTER as SCOUNTER},
    wayland::{
        compositor::with_states,
        shell::xdg::{SurfaceCachedState, ToplevelCachedState},
    },
};
#[cfg(feature = "xwayland")]
use smithay::{utils::Rectangle, xwayland::xwm::ResizeEdge as X11ResizeEdge};

use super::{SnapTarget, SnapZone, SurfaceData, WindowElement, ssd::DragAnchor};
use crate::{
    focus::PointerFocusTarget,
    state::{AnvilState, Backend},
};

pub struct PointerMoveSurfaceGrab<BackendData: Backend + 'static> {
    pub start_data: PointerGrabStartData<AnvilState<BackendData>>,
    pub window: WindowElement,
    pub initial_window_location: Point<i32, Logical>,
    /// When the window is being dragged out of a maximized state and will pick
    /// its own restored size (client-decorated), the pointer anchor used to
    /// place it for whatever size the client commits. `None` for an ordinary
    /// move, which just follows the pointer delta.
    pub anchor: Option<DragAnchor>,
    /// Snap target under the pointer, resolved on each motion and applied when
    /// the grab is released.
    pub snap_target: Option<SnapTarget>,
    /// A drag that starts on a maximized or snapped window is already inside
    /// the zone it is leaving. Re-snapping it on the first small move is a
    /// trap: the window restores and then immediately fills the screen again.
    /// Ignore that one target until the hand has taken the window out of the
    /// zone once, then normal snapping resumes.
    pub suppress_snap: Option<SnapZone>,
}

impl<BackendData: Backend> PointerGrab<AnvilState<BackendData>> for PointerMoveSurfaceGrab<BackendData> {
    fn motion(
        &mut self,
        data: &mut AnvilState<BackendData>,
        handle: &mut PointerInnerHandle<'_, AnvilState<BackendData>>,
        _focus: Option<(PointerFocusTarget, Point<f64, Logical>)>,
        event: &MotionEvent,
    ) {
        // While the grab is active, no client has pointer focus
        handle.motion(data, None, event);

        let new_location = match self.anchor {
            // An unmaximize drag keeps the grabbed titlebar spot under the
            // pointer, adapting to the size the client actually committed.
            Some(anchor) => anchor.locate(event.location),
            None => {
                let delta = event.location - self.start_data.location;
                (self.initial_window_location.to_f64() + delta).to_i32_round()
            }
        };
        let new_location =
            super::clamp_window_position(&data.space, &self.window, event.location, new_location);
        // A transition in flight owns the window's position and is aimed at
        // where the drag wants it, so the window travels out of the corner it
        // was in rather than being teleported under the pointer.
        if !data.aim_restore_animation(&self.window, new_location.to_f64()) {
            data.space
                .map_element(self.window.clone(), new_location, true);
        }

        let target = data.snap_zone_at(event.location, Some(&self.window));
        let target = suppress_snap(target, &mut self.suppress_snap);
        data.note_snap_target(target.clone());
        self.snap_target = target;
    }

    fn relative_motion(
        &mut self,
        data: &mut AnvilState<BackendData>,
        handle: &mut PointerInnerHandle<'_, AnvilState<BackendData>>,
        focus: Option<(PointerFocusTarget, Point<f64, Logical>)>,
        event: &RelativeMotionEvent,
    ) {
        handle.relative_motion(data, focus, event);
    }

    fn button(
        &mut self,
        data: &mut AnvilState<BackendData>,
        handle: &mut PointerInnerHandle<'_, AnvilState<BackendData>>,
        event: &ButtonEvent,
    ) {
        handle.button(data, event);
        if handle.current_pressed().is_empty() {
            // No more buttons are pressed. Any restore transition still in
            // flight is already aimed at where the window was dropped, so it is
            // left to finish: it carries the window the last of the way to the
            // hand while it shrinks, rather than stopping short of the drop.
            data.dragging_window = None;
            // Releasing in a zone snaps: the dwell is what holds the preview
            // back, not what decides the drop. Requiring the preview to have
            // arrived first made a quick drag to an edge and release do
            // nothing.
            let snap = self.snap_target.take();
            data.clear_snap_preview();
            if let Some(target) = snap {
                data.apply_snap(&self.window, &target);
            }
            // The drop has had the place the drag picked the window up from;
            // nobody is carrying it any more.
            data.forget_pickup(&self.window);
            handle.unset_grab(self, data, event.serial, event.time, true);
        }
    }

    fn axis(
        &mut self,
        data: &mut AnvilState<BackendData>,
        handle: &mut PointerInnerHandle<'_, AnvilState<BackendData>>,
        details: AxisFrame,
    ) {
        handle.axis(data, details)
    }

    fn frame(
        &mut self,
        data: &mut AnvilState<BackendData>,
        handle: &mut PointerInnerHandle<'_, AnvilState<BackendData>>,
    ) {
        handle.frame(data);
    }

    fn gesture_swipe_begin(
        &mut self,
        data: &mut AnvilState<BackendData>,
        handle: &mut PointerInnerHandle<'_, AnvilState<BackendData>>,
        event: &GestureSwipeBeginEvent,
    ) {
        handle.gesture_swipe_begin(data, event);
    }

    fn gesture_swipe_update(
        &mut self,
        data: &mut AnvilState<BackendData>,
        handle: &mut PointerInnerHandle<'_, AnvilState<BackendData>>,
        event: &GestureSwipeUpdateEvent,
    ) {
        handle.gesture_swipe_update(data, event);
    }

    fn gesture_swipe_end(
        &mut self,
        data: &mut AnvilState<BackendData>,
        handle: &mut PointerInnerHandle<'_, AnvilState<BackendData>>,
        event: &GestureSwipeEndEvent,
    ) {
        handle.gesture_swipe_end(data, event);
    }

    fn gesture_pinch_begin(
        &mut self,
        data: &mut AnvilState<BackendData>,
        handle: &mut PointerInnerHandle<'_, AnvilState<BackendData>>,
        event: &GesturePinchBeginEvent,
    ) {
        handle.gesture_pinch_begin(data, event);
    }

    fn gesture_pinch_update(
        &mut self,
        data: &mut AnvilState<BackendData>,
        handle: &mut PointerInnerHandle<'_, AnvilState<BackendData>>,
        event: &GesturePinchUpdateEvent,
    ) {
        handle.gesture_pinch_update(data, event);
    }

    fn gesture_pinch_end(
        &mut self,
        data: &mut AnvilState<BackendData>,
        handle: &mut PointerInnerHandle<'_, AnvilState<BackendData>>,
        event: &GesturePinchEndEvent,
    ) {
        handle.gesture_pinch_end(data, event);
    }

    fn gesture_hold_begin(
        &mut self,
        data: &mut AnvilState<BackendData>,
        handle: &mut PointerInnerHandle<'_, AnvilState<BackendData>>,
        event: &GestureHoldBeginEvent,
    ) {
        handle.gesture_hold_begin(data, event);
    }

    fn gesture_hold_end(
        &mut self,
        data: &mut AnvilState<BackendData>,
        handle: &mut PointerInnerHandle<'_, AnvilState<BackendData>>,
        event: &GestureHoldEndEvent,
    ) {
        handle.gesture_hold_end(data, event);
    }

    fn start_data(&self) -> &PointerGrabStartData<AnvilState<BackendData>> {
        &self.start_data
    }

    fn unset(&mut self, data: &mut AnvilState<BackendData>) {
        data.dragging_window = None;
        data.clear_snap_preview();
        data.forget_pickup(&self.window);
    }
}

/// The zone a drag starts in, reduced to the top band when it starts there.
///
/// Starting anywhere along the top edge means the pointer is already inside the
/// maximize target. That target is suppressed until the hand leaves the band;
/// the smaller quarters and halves inside it are still available if the hand
/// deliberately moves to them.
pub(crate) fn suppress_start_zone(zone: SnapZone) -> SnapZone {
    match zone {
        SnapZone::TopHalf
        | SnapZone::TopLeft
        | SnapZone::TopRight
        | SnapZone::Maximize => SnapZone::Maximize,
        other => other,
    }
}

/// Whether `zone` is the zone being left, or another target inside the top band
/// the drag started in. Leaving the maximize/top band means moving out of it,
/// not sliding sideways from one top corner to another.
fn target_is_old_zone(zone: SnapZone, old: SnapZone) -> bool {
    zone == old
        || (old == SnapZone::Maximize
            && matches!(
                zone,
                SnapZone::TopHalf | SnapZone::TopLeft | SnapZone::TopRight
            ))
}

/// Drop the zone a maximized or snapped window was just pulled out of.
///
/// A maximized window's titlebar is in the top edge band, so the first motion
/// resolves to maximize again; a window tiled to the left is likewise still in
/// the left band. Any other target, or no target, means the hand has left the
/// old zone and normal snapping is allowed from then on.
pub(crate) fn suppress_snap(
    target: Option<SnapTarget>,
    suppress: &mut Option<SnapZone>,
) -> Option<SnapTarget> {
    let Some(zone) = *suppress else {
        return target;
    };
    let Some(target) = target else {
        *suppress = None;
        return None;
    };
    if target_is_old_zone(target.zone, zone) {
        return None;
    }
    *suppress = None;
    Some(target)
}

pub struct TouchMoveSurfaceGrab<BackendData: Backend + 'static> {
    pub start_data: TouchGrabStartData<AnvilState<BackendData>>,
    pub window: WindowElement,
    pub initial_window_location: Point<i32, Logical>,
    /// See [`PointerMoveSurfaceGrab::anchor`].
    pub anchor: Option<DragAnchor>,
    /// Snap target under the finger, resolved on each motion and applied when
    /// the touch is released.
    pub snap_target: Option<SnapTarget>,
    /// See [`PointerMoveSurfaceGrab::suppress_snap`].
    pub suppress_snap: Option<SnapZone>,
}

impl<BackendData: Backend> TouchGrab<AnvilState<BackendData>> for TouchMoveSurfaceGrab<BackendData> {
    fn down(
        &mut self,
        _data: &mut AnvilState<BackendData>,
        _handle: &mut smithay::input::touch::TouchInnerHandle<'_, AnvilState<BackendData>>,
        _focus: Option<(
            <AnvilState<BackendData> as smithay::input::SeatHandler>::TouchFocus,
            Point<f64, Logical>,
        )>,
        _event: &smithay::input::touch::DownEvent,
    ) {
    }

    fn up(
        &mut self,
        data: &mut AnvilState<BackendData>,
        handle: &mut smithay::input::touch::TouchInnerHandle<'_, AnvilState<BackendData>>,
        event: &smithay::input::touch::UpEvent,
    ) {
        if event.slot != self.start_data.slot {
            return;
        }

        // See `PointerMoveSurfaceGrab::button`: the restore transition in flight
        // is aimed at the drop and left to finish it.
        data.dragging_window = None;
        // See `PointerMoveSurfaceGrab::button`.
        let snap = self.snap_target.take();
        data.clear_snap_preview();
        if let Some(target) = snap {
            data.apply_snap(&self.window, &target);
        }
        // See `PointerMoveSurfaceGrab::button`.
        data.forget_pickup(&self.window);
        handle.up(data, event);
        handle.unset_grab(self, data);
    }

    fn motion(
        &mut self,
        data: &mut AnvilState<BackendData>,
        _handle: &mut smithay::input::touch::TouchInnerHandle<'_, AnvilState<BackendData>>,
        _focus: Option<(
            <AnvilState<BackendData> as smithay::input::SeatHandler>::TouchFocus,
            Point<f64, Logical>,
        )>,
        event: &smithay::input::touch::MotionEvent,
    ) {
        if event.slot != self.start_data.slot {
            return;
        }

        let new_location = match self.anchor {
            Some(anchor) => anchor.locate(event.location),
            None => {
                let delta = event.location - self.start_data.location;
                (self.initial_window_location.to_f64() + delta).to_i32_round()
            }
        };
        let new_location =
            super::clamp_window_position(&data.space, &self.window, event.location, new_location);
        // See `PointerMoveSurfaceGrab::motion`: the transition in flight owns
        // the position and is aimed at where the finger wants the window.
        if !data.aim_restore_animation(&self.window, new_location.to_f64()) {
            data.space
                .map_element(self.window.clone(), new_location, true);
        }

        let target = data.snap_zone_at(event.location, Some(&self.window));
        let target = suppress_snap(target, &mut self.suppress_snap);
        data.note_snap_target(target.clone());
        self.snap_target = target;
    }

    fn frame(
        &mut self,
        _data: &mut AnvilState<BackendData>,
        _handle: &mut smithay::input::touch::TouchInnerHandle<'_, AnvilState<BackendData>>,
    ) {
    }

    fn cancel(
        &mut self,
        data: &mut AnvilState<BackendData>,
        handle: &mut smithay::input::touch::TouchInnerHandle<'_, AnvilState<BackendData>>,
    ) {
        handle.cancel(data);
        handle.unset_grab(self, data);
    }

    fn shape(
        &mut self,
        data: &mut AnvilState<BackendData>,
        handle: &mut smithay::input::touch::TouchInnerHandle<'_, AnvilState<BackendData>>,
        event: &smithay::input::touch::ShapeEvent,
    ) {
        handle.shape(data, event);
    }

    fn orientation(
        &mut self,
        data: &mut AnvilState<BackendData>,
        handle: &mut smithay::input::touch::TouchInnerHandle<'_, AnvilState<BackendData>>,
        event: &smithay::input::touch::OrientationEvent,
    ) {
        handle.orientation(data, event);
    }

    fn start_data(&self) -> &smithay::input::touch::GrabStartData<AnvilState<BackendData>> {
        &self.start_data
    }

    fn unset(&mut self, data: &mut AnvilState<BackendData>) {
        data.dragging_window = None;
        data.clear_snap_preview();
        data.forget_pickup(&self.window);
    }
}

bitflags::bitflags! {
    #[derive(Clone, Copy, Debug, PartialEq, Eq, Hash)]
    pub struct ResizeEdge: u32 {
        const NONE = 0;
        const TOP = 1;
        const BOTTOM = 2;
        const LEFT = 4;
        const TOP_LEFT = 5;
        const BOTTOM_LEFT = 6;
        const RIGHT = 8;
        const TOP_RIGHT = 9;
        const BOTTOM_RIGHT = 10;
    }
}

impl From<xdg_toplevel::ResizeEdge> for ResizeEdge {
    #[inline]
    fn from(x: xdg_toplevel::ResizeEdge) -> Self {
        Self::from_bits(x as u32).unwrap()
    }
}

#[cfg(feature = "xwayland")]
impl From<X11ResizeEdge> for ResizeEdge {
    #[inline]
    fn from(edge: X11ResizeEdge) -> Self {
        match edge {
            X11ResizeEdge::Bottom => ResizeEdge::BOTTOM,
            X11ResizeEdge::BottomLeft => ResizeEdge::BOTTOM_LEFT,
            X11ResizeEdge::BottomRight => ResizeEdge::BOTTOM_RIGHT,
            X11ResizeEdge::Left => ResizeEdge::LEFT,
            X11ResizeEdge::Right => ResizeEdge::RIGHT,
            X11ResizeEdge::Top => ResizeEdge::TOP,
            X11ResizeEdge::TopLeft => ResizeEdge::TOP_LEFT,
            X11ResizeEdge::TopRight => ResizeEdge::TOP_RIGHT,
        }
    }
}

/// Information about the resize operation.
#[derive(Debug, Clone, Copy, Eq, PartialEq)]
pub struct ResizeData {
    /// The edges the surface is being resized with.
    pub edges: ResizeEdge,
    /// The initial window location.
    pub initial_window_location: Point<i32, Logical>,
    /// The initial window size (geometry width and height).
    pub initial_window_size: Size<i32, Logical>,
    /// Latest intended content size. Requested-only state: it drives configure
    /// requests and anchor math, never the rendered geometry.
    pub last_window_size: Size<i32, Logical>,
    /// Committed content size captured on the last client commit. This is the
    /// only size the display/decoration is allowed to use while resizing.
    pub committed_size: Size<i32, Logical>,
    /// Size carried by the most recently sent configure.
    pub last_sent_size: Size<i32, Logical>,
    /// Serial of the most recently sent configure that the client has not yet
    /// committed. While `Some`, no further size request may be sent.
    pub outstanding: Option<Serial>,
}

impl ResizeData {
    /// State for a freshly started resize. The intended, sent and committed
    /// sizes all begin at the window's current size.
    pub fn new(
        edges: ResizeEdge,
        initial_window_location: Point<i32, Logical>,
        initial_window_size: Size<i32, Logical>,
    ) -> Self {
        Self {
            edges,
            initial_window_location,
            initial_window_size,
            last_window_size: initial_window_size,
            committed_size: initial_window_size,
            last_sent_size: initial_window_size,
            outstanding: None,
        }
    }
}

/// State of the resize operation.
#[derive(Debug, Clone, Copy, Eq, PartialEq, Default)]
pub enum ResizeState {
    /// The surface is not being resized.
    #[default]
    NotResizing,
    /// The surface is currently being resized.
    Resizing(ResizeData),
    /// The resize has finished, and the surface needs to ack the final configure.
    WaitingForFinalAck(ResizeData, Serial),
    /// The resize has finished, and the surface needs to commit its final state.
    WaitingForCommit(ResizeData),
}

/// Record the latest intended resize size in the surface state. This drives
/// configures and the anchor math; the committed geometry is what gets rendered.
fn publish_resize_size(window: &WindowElement, size: Size<i32, Logical>) {
    let Some(surface) = window.wl_surface() else {
        return;
    };
    with_states(&surface, |states| {
        if let Some(data) = states.data_map.get::<RefCell<SurfaceData>>() {
            if let ResizeState::Resizing(resize) = &mut data.borrow_mut().resize_state {
                resize.last_window_size = size;
            }
        }
    });
}

fn resize_intended_size(window: &WindowElement) -> Option<Size<i32, Logical>> {
    let surface = window.wl_surface()?;
    with_states(&surface, |states| {
        let data = states.data_map.get::<RefCell<SurfaceData>>()?;
        if let ResizeState::Resizing(resize) = &data.borrow().resize_state {
            Some(resize.last_window_size)
        } else {
            None
        }
    })
}

/// Intended element location for TOP/LEFT edges: the edge opposite the one
/// being dragged stays fixed relative to the original geometry.
fn resize_target_location(
    edges: ResizeEdge,
    initial_location: Point<i32, Logical>,
    initial_size: Size<i32, Logical>,
    size: Size<i32, Logical>,
    current: Point<i32, Logical>,
) -> Point<i32, Logical> {
    let mut location = current;
    if edges.intersects(ResizeEdge::LEFT) {
        location.x = initial_location.x + (initial_size.w - size.w);
    }
    if edges.intersects(ResizeEdge::TOP) {
        location.y = initial_location.y + (initial_size.h - size.h);
    }
    location
}

/// Advance the serialized resize pipeline.
///
/// If the outstanding configure has been committed and the latest intended size
/// differs from the last sent size, send the next configure immediately. At most
/// one resize request is in flight. Safe to call both from the grab's frame
/// callback and from the toplevel commit handler, which is what lets the resize
/// keep advancing after the pointer has stopped.
pub fn advance_resize_configure(window: &WindowElement, space: &mut Space<WindowElement>) {
    let Some(surface) = window.wl_surface() else {
        return;
    };

    // Decide under the surface-state borrow, then drop it before sending.
    let next = with_states(&surface, |states| {
        let data = states.data_map.get::<RefCell<SurfaceData>>()?;
        let mut data = data.borrow_mut();
        let ResizeState::Resizing(resize) = &mut data.resize_state else {
            return None;
        };

        if let Some(serial) = resize.outstanding {
            let committed = states
                .cached_state
                .get::<ToplevelCachedState>()
                .current()
                .last_acked
                .as_ref()
                .is_some_and(|configure| configure.serial.is_no_older_than(&serial));
            if !committed {
                return None;
            }
            resize.outstanding = None;
        }

        if resize.last_window_size == resize.last_sent_size {
            return None;
        }

        Some((
            resize.last_window_size,
            resize.edges,
            resize.initial_window_location,
            resize.initial_window_size,
        ))
    });

    let Some((size, edges, initial_location, initial_size)) = next else {
        return;
    };

    let sent = match window.0.underlying_surface() {
        WindowSurface::Wayland(toplevel) => {
            toplevel.with_pending_state(|state| {
                state.states.set(xdg_toplevel::State::Resizing);
                state.size = Some(size);
            });
            match toplevel.send_pending_configure() {
                Some(serial) => Some(serial),
                // No pending change was sent; retry on the next advance.
                None => return,
            }
        }
        #[cfg(feature = "xwayland")]
        WindowSurface::X11(x11) => {
            if x11.pending_configure().is_some() {
                return;
            }
            let Some(current) = space.element_location(window) else {
                return;
            };
            let location =
                resize_target_location(edges, initial_location, initial_size, size, current);
            if x11
                .configure_with_sync(Rectangle::new(location, size), None)
                .is_err()
            {
                return;
            }
            None
        }
    };

    // Record the newly outstanding configure so the next call waits for its
    // commit (Wayland) before sending anything else.
    with_states(&surface, |states| {
        if let Some(data) = states.data_map.get::<RefCell<SurfaceData>>() {
            if let ResizeState::Resizing(resize) = &mut data.borrow_mut().resize_state {
                resize.outstanding = sent;
                resize.last_sent_size = size;
            }
        }
    });
}

/// Drive a snap-group sibling to a new decorated rectangle using the same
/// serialized resize pipeline as an interactive resize.
///
/// The sibling is not under a grab, so this seeds its `ResizeState::Resizing`
/// (anchored on its current geometry and the divider-facing `edges`), publishes
/// the intended size, and advances the configure pipeline. Its frame therefore
/// follows its committed geometry instead of stretching.
pub fn drive_sibling_resize(
    window: &WindowElement,
    space: &mut Space<WindowElement>,
    edges: ResizeEdge,
    target_rect: Rectangle<i32, Logical>,
) {
    if !window.alive() {
        return;
    }
    let Some(surface) = window.wl_surface() else {
        return;
    };

    let is_ssd = window.is_ssd();
    let content = if is_ssd {
        Size::from((
            (target_rect.size.w - 2 * super::ssd::BORDER_WIDTH).max(1),
            (target_rect.size.h - super::ssd::HEADER_BAR_HEIGHT - super::ssd::BORDER_WIDTH).max(1),
        ))
    } else {
        target_rect.size
    };

    let Some(initial_location) = space.element_location(window) else {
        return;
    };
    let initial_size = window.resize_content_size();

    with_states(&surface, |states| {
        if let Some(data) = states.data_map.get::<RefCell<SurfaceData>>() {
            let mut data = data.borrow_mut();
            match &mut data.resize_state {
                ResizeState::Resizing(resize) => {
                    resize.last_window_size = content;
                    resize.edges = edges;
                }
                _ => {
                    let mut resize = ResizeData::new(edges, initial_location, initial_size);
                    resize.last_window_size = content;
                    data.resize_state = ResizeState::Resizing(resize);
                }
            }
        }
    });

    advance_resize_configure(window, space);
}

/// Finish a driven sibling: leave `ResizeState::Resizing` and request the final
/// size so it settles through the normal ack/commit machine.
pub fn finish_sibling_resize(
    window: &WindowElement,
    space: &mut Space<WindowElement>,
    serial: Serial,
) {
    let Some(surface) = window.wl_surface() else {
        return;
    };
    let intended = with_states(&surface, |states| {
        let data = states.data_map.get::<RefCell<SurfaceData>>()?;
        let data = data.borrow();
        match data.resize_state {
            ResizeState::Resizing(resize) => Some(resize.last_window_size),
            _ => None,
        }
    });
    let Some(size) = intended else {
        return;
    };

    match window.0.underlying_surface() {
        WindowSurface::Wayland(toplevel) => {
            toplevel.with_pending_state(|state| {
                state.states.unset(xdg_toplevel::State::Resizing);
                state.size = Some(size);
            });
            let configure_serial = toplevel.send_pending_configure().unwrap_or(serial);
            with_states(&surface, |states| {
                if let Some(data) = states.data_map.get::<RefCell<SurfaceData>>() {
                    let mut data = data.borrow_mut();
                    if let ResizeState::Resizing(resize_data) = data.resize_state {
                        data.resize_state =
                            ResizeState::WaitingForFinalAck(resize_data, configure_serial);
                    }
                }
            });
        }
        #[cfg(feature = "xwayland")]
        WindowSurface::X11(x11) => {
            let Some(current) = space.element_location(window) else {
                return;
            };
            let (edges, initial_loc, initial_size) = with_states(&surface, |states| {
                let data = states.data_map.get::<RefCell<SurfaceData>>()?;
                match &data.borrow().resize_state {
                    ResizeState::Resizing(resize) => {
                        Some((resize.edges, resize.initial_window_location, resize.initial_window_size))
                    }
                    _ => None,
                }
            })
            .unwrap_or((ResizeEdge::NONE, current, size));
            let location = resize_target_location(edges, initial_loc, initial_size, size, current);
            if let Err(err) = x11.configure_with_sync(Rectangle::new(location, size), None) {
                tracing::warn!(?err, "Failed to configure X11 sibling window");
            }
            with_states(&surface, |states| {
                if let Some(data) = states.data_map.get::<RefCell<SurfaceData>>() {
                    let mut data = data.borrow_mut();
                    if let ResizeState::Resizing(resize_data) = data.resize_state {
                        data.resize_state = ResizeState::WaitingForCommit(resize_data);
                    }
                }
            });
        }
    }
}

pub fn toplevel_min_max_size(window: &WindowElement) -> (Size<i32, Logical>, Size<i32, Logical>) {
    if let Some(surface) = window.wl_surface() {
        with_states(&surface, |states| {
            let mut guard = states.cached_state.get::<SurfaceCachedState>();
            let data = guard.current();
            (data.min_size, data.max_size)
        })
    } else {
        ((0, 0).into(), (0, 0).into())
    }
}

/// The smallest content size a window may be configured to.
///
/// A client's own minimum is about its content — a terminal counts rows and columns — and
/// says nothing about the frame around it. An SSD window configured under the chrome's own
/// minimum loses the end of its titlebar: the buttons run off it, and the title has nothing
/// left to be cut down into. So the two minimums are taken together and whichever is larger
/// wins.
pub fn minimum_content_size(window: &WindowElement) -> Size<i32, Logical> {
    minimum_for(toplevel_min_max_size(window).0, window.is_ssd())
}

/// The same rule without a window to read it from: the client's own minimum, and the
/// chrome's if the window is server-decorated.
///
/// The chrome's is in content terms, because the borders and the titlebar are drawn outside
/// the content: three buttons across the titlebar, and the titlebar's own height down, is
/// what the content has to leave room for.
fn minimum_for(client: Size<i32, Logical>, is_ssd: bool) -> Size<i32, Logical> {
    if !is_ssd {
        return client;
    }
    let chrome: Size<i32, Logical> = Size::from((
        3 * crate::shell::ssd::BUTTON_WIDTH as i32,
        crate::shell::ssd::HEADER_BAR_HEIGHT,
    ));
    Size::from((client.w.max(chrome.w), client.h.max(chrome.h)))
}

/// Shared interactive-resize state, driven from the pointer/touch/tablet grabs.
///
/// The requested size (`last_window_size`) is computed from the pointer and is
/// used only to configure the client and to anchor the opposite edge. What is
/// rendered is always the client's committed geometry, so the window never
/// stretches, never shows a gap, and never desyncs from its frame.
///
/// Configure requests are serialized: a new size is only sent once the client
/// has acked/committed the previous one, so fast input can't flood the client.
pub struct ResizeGrabState {
    window: WindowElement,
    edges: ResizeEdge,
    initial_window_location: Point<i32, Logical>,
    initial_window_size: Size<i32, Logical>,
    start_location: Point<f64, Logical>,
    pointer: Point<f64, Logical>,
    snap_area: Option<Rectangle<i32, Logical>>,
}

impl ResizeGrabState {
    pub fn new(
        window: WindowElement,
        edges: ResizeEdge,
        initial_window_location: Point<i32, Logical>,
        initial_window_size: Size<i32, Logical>,
        start_location: Point<f64, Logical>,
    ) -> Self {
        Self {
            snap_area: None,
            window,
            edges,
            initial_window_location,
            initial_window_size,
            start_location,
            pointer: start_location,
        }
    }

    pub fn set_snap_area(&mut self, area: Option<Rectangle<i32, Logical>>) {
        self.snap_area = area;
    }

    /// Remember the latest pointer position. The heavy work happens once per
    /// input frame in [`Self::on_frame`].
    pub fn update_pointer(&mut self, location: Point<f64, Logical>) {
        self.pointer = location;
    }

    /// Recompute the intended size and advance the configure pipeline. Returns
    /// `false` if the window died.
    pub fn on_frame<BackendData: Backend>(&mut self, data: &mut AnvilState<BackendData>) -> bool {
        if !self.window.alive() {
            return false;
        }

        let (mut dx, mut dy) = (self.pointer - self.start_location).into();
        let mut width = self.initial_window_size.w;
        let mut height = self.initial_window_size.h;

        if self.edges.intersects(ResizeEdge::LEFT | ResizeEdge::RIGHT) {
            if self.edges.intersects(ResizeEdge::LEFT) {
                dx = -dx;
            }
            width = (self.initial_window_size.w as f64 + dx) as i32;
        }

        if self.edges.intersects(ResizeEdge::TOP | ResizeEdge::BOTTOM) {
            if self.edges.intersects(ResizeEdge::TOP) {
                dy = -dy;
            }
            height = (self.initial_window_size.h as f64 + dy) as i32;
        }

        // The client's minimum and, for an SSD window, the chrome's, which is what stops a
        // resize dragging the titlebar's buttons off the end of it.
        let (_, max_size) = toplevel_min_max_size(&self.window);
        let min_size = minimum_content_size(&self.window);
        let min_width = min_size.w.max(1);
        let min_height = min_size.h.max(1);
        let max_width = if max_size.w == 0 { i32::MAX } else { max_size.w };
        let max_height = if max_size.h == 0 { i32::MAX } else { max_size.h };
        width = width.max(min_width).min(max_width);
        height = height.max(min_height).min(max_height);

        // If this window is snapped, move the group dividers to match the
        // intended size so siblings re-flow with it.
        if let Some(area) = self.snap_area {
            data.split_resize_neighbours_from_intent(
                &self.window,
                area,
                self.edges,
                (width, height).into(),
            );
        }

        publish_resize_size(&self.window, (width, height).into());
        advance_resize_configure(&self.window, &mut data.space);

        true
    }

    /// Finish the drag: request the final size without the `Resizing` state and
    /// hand control to the existing `WaitingForFinalAck`/`WaitingForCommit` ack
    /// machine. The final size supersedes any still-outstanding configure, so it
    /// is never lost.
    pub fn finish<BackendData: Backend>(&mut self, data: &mut AnvilState<BackendData>, serial: Serial) {
        if !self.window.alive() {
            return;
        }
        let Some(surface) = self.window.wl_surface() else {
            return;
        };
        let Some(size) = resize_intended_size(&self.window) else {
            return;
        };

        match self.window.0.underlying_surface() {
            WindowSurface::Wayland(toplevel) => {
                toplevel.with_pending_state(|state| {
                    state.states.unset(xdg_toplevel::State::Resizing);
                    state.size = Some(size);
                });
                let configure_serial = toplevel.send_pending_configure().unwrap_or(serial);

                // Do not move the window here. The anchor location is applied by
                // `handle_toplevel_commit` when the client commits the final
                // size, so the displayed frame never leads the client buffer.

                with_states(&surface, |states| {
                    if let Some(data) = states.data_map.get::<RefCell<SurfaceData>>() {
                        let mut data = data.borrow_mut();
                        if let ResizeState::Resizing(resize_data) = data.resize_state {
                            data.resize_state =
                                ResizeState::WaitingForFinalAck(resize_data, configure_serial);
                        }
                    }
                });
            }
            #[cfg(feature = "xwayland")]
            WindowSurface::X11(x11) => {
                let Some(current) = data.space.element_location(&self.window) else {
                    return;
                };
                let location = resize_target_location(
                    self.edges,
                    self.initial_window_location,
                    self.initial_window_size,
                    size,
                    current,
                );
                data.space.map_element(self.window.clone(), location, true);
                if let Err(err) = x11.configure_with_sync(Rectangle::new(location, size), None) {
                    tracing::warn!(?err, "Failed to configure X11 window at end of resize");
                }

                with_states(&surface, |states| {
                    if let Some(data) = states.data_map.get::<RefCell<SurfaceData>>() {
                        let mut data = data.borrow_mut();
                        if let ResizeState::Resizing(resize_data) = data.resize_state {
                            data.resize_state = ResizeState::WaitingForCommit(resize_data);
                        }
                    }
                });
            }
        }

        // Finalize the siblings that were driven along with this resize.
        data.finish_group_resizes(&self.window, serial);
    }
}

pub struct PointerResizeSurfaceGrab<BackendData: Backend + 'static> {
    pub start_data: PointerGrabStartData<AnvilState<BackendData>>,
    pub resize: ResizeGrabState,
}

impl<BackendData: Backend> PointerGrab<AnvilState<BackendData>> for PointerResizeSurfaceGrab<BackendData> {
    fn motion(
        &mut self,
        data: &mut AnvilState<BackendData>,
        handle: &mut PointerInnerHandle<'_, AnvilState<BackendData>>,
        _focus: Option<(PointerFocusTarget, Point<f64, Logical>)>,
        event: &MotionEvent,
    ) {
        // While the grab is active, no client has pointer focus.
        handle.motion(data, None, event);
        // Only remember the pointer; the resize is processed once per frame.
        self.resize.update_pointer(event.location);
    }

    fn relative_motion(
        &mut self,
        data: &mut AnvilState<BackendData>,
        handle: &mut PointerInnerHandle<'_, AnvilState<BackendData>>,
        focus: Option<(PointerFocusTarget, Point<f64, Logical>)>,
        event: &RelativeMotionEvent,
    ) {
        handle.relative_motion(data, focus, event);
    }

    fn button(
        &mut self,
        data: &mut AnvilState<BackendData>,
        handle: &mut PointerInnerHandle<'_, AnvilState<BackendData>>,
        event: &ButtonEvent,
    ) {
        handle.button(data, event);
        if handle.current_pressed().is_empty() {
            // No more buttons are pressed. Release the grab and hand over to the
            // final ack/commit state machine.
            handle.unset_grab(self, data, event.serial, event.time, true);
            self.resize.finish(data, event.serial);
        }
    }

    fn axis(
        &mut self,
        data: &mut AnvilState<BackendData>,
        handle: &mut PointerInnerHandle<'_, AnvilState<BackendData>>,
        details: AxisFrame,
    ) {
        handle.axis(data, details)
    }

    fn frame(
        &mut self,
        data: &mut AnvilState<BackendData>,
        handle: &mut PointerInnerHandle<'_, AnvilState<BackendData>>,
    ) {
        handle.frame(data);
        if !self.resize.on_frame(data) {
            // The gesture is no longer ongoing.
            handle.unset_grab(self, data, SCOUNTER.next_serial(), InputTime::now(), true);
        }
    }

    fn gesture_swipe_begin(
        &mut self,
        data: &mut AnvilState<BackendData>,
        handle: &mut PointerInnerHandle<'_, AnvilState<BackendData>>,
        event: &GestureSwipeBeginEvent,
    ) {
        handle.gesture_swipe_begin(data, event);
    }

    fn gesture_swipe_update(
        &mut self,
        data: &mut AnvilState<BackendData>,
        handle: &mut PointerInnerHandle<'_, AnvilState<BackendData>>,
        event: &GestureSwipeUpdateEvent,
    ) {
        handle.gesture_swipe_update(data, event);
    }

    fn gesture_swipe_end(
        &mut self,
        data: &mut AnvilState<BackendData>,
        handle: &mut PointerInnerHandle<'_, AnvilState<BackendData>>,
        event: &GestureSwipeEndEvent,
    ) {
        handle.gesture_swipe_end(data, event);
    }

    fn gesture_pinch_begin(
        &mut self,
        data: &mut AnvilState<BackendData>,
        handle: &mut PointerInnerHandle<'_, AnvilState<BackendData>>,
        event: &GesturePinchBeginEvent,
    ) {
        handle.gesture_pinch_begin(data, event);
    }

    fn gesture_pinch_update(
        &mut self,
        data: &mut AnvilState<BackendData>,
        handle: &mut PointerInnerHandle<'_, AnvilState<BackendData>>,
        event: &GesturePinchUpdateEvent,
    ) {
        handle.gesture_pinch_update(data, event);
    }

    fn gesture_pinch_end(
        &mut self,
        data: &mut AnvilState<BackendData>,
        handle: &mut PointerInnerHandle<'_, AnvilState<BackendData>>,
        event: &GesturePinchEndEvent,
    ) {
        handle.gesture_pinch_end(data, event);
    }

    fn gesture_hold_begin(
        &mut self,
        data: &mut AnvilState<BackendData>,
        handle: &mut PointerInnerHandle<'_, AnvilState<BackendData>>,
        event: &GestureHoldBeginEvent,
    ) {
        handle.gesture_hold_begin(data, event);
    }

    fn gesture_hold_end(
        &mut self,
        data: &mut AnvilState<BackendData>,
        handle: &mut PointerInnerHandle<'_, AnvilState<BackendData>>,
        event: &GestureHoldEndEvent,
    ) {
        handle.gesture_hold_end(data, event);
    }

    fn start_data(&self) -> &PointerGrabStartData<AnvilState<BackendData>> {
        &self.start_data
    }

    fn unset(&mut self, _data: &mut AnvilState<BackendData>) {}
}

pub struct TouchResizeSurfaceGrab<BackendData: Backend + 'static> {
    pub start_data: TouchGrabStartData<AnvilState<BackendData>>,
    pub resize: ResizeGrabState,
}

impl<BackendData: Backend> TouchGrab<AnvilState<BackendData>> for TouchResizeSurfaceGrab<BackendData> {
    fn down(
        &mut self,
        _data: &mut AnvilState<BackendData>,
        _handle: &mut smithay::input::touch::TouchInnerHandle<'_, AnvilState<BackendData>>,
        _focus: Option<(
            <AnvilState<BackendData> as smithay::input::SeatHandler>::TouchFocus,
            Point<f64, Logical>,
        )>,
        _event: &smithay::input::touch::DownEvent,
    ) {
    }

    fn up(
        &mut self,
        data: &mut AnvilState<BackendData>,
        handle: &mut smithay::input::touch::TouchInnerHandle<'_, AnvilState<BackendData>>,
        event: &smithay::input::touch::UpEvent,
    ) {
        if event.slot != self.start_data.slot {
            return;
        }
        handle.unset_grab(self, data);
        self.resize.finish(data, event.serial);
    }

    fn motion(
        &mut self,
        data: &mut AnvilState<BackendData>,
        handle: &mut smithay::input::touch::TouchInnerHandle<'_, AnvilState<BackendData>>,
        _focus: Option<(
            <AnvilState<BackendData> as smithay::input::SeatHandler>::TouchFocus,
            Point<f64, Logical>,
        )>,
        event: &smithay::input::touch::MotionEvent,
    ) {
        if event.slot != self.start_data.slot {
            return;
        }
        handle.motion(data, None, event);
        self.resize.update_pointer(event.location);
    }

    fn frame(
        &mut self,
        data: &mut AnvilState<BackendData>,
        handle: &mut smithay::input::touch::TouchInnerHandle<'_, AnvilState<BackendData>>,
    ) {
        handle.frame(data);
        if !self.resize.on_frame(data) {
            handle.unset_grab(self, data);
        }
    }

    fn cancel(
        &mut self,
        data: &mut AnvilState<BackendData>,
        handle: &mut smithay::input::touch::TouchInnerHandle<'_, AnvilState<BackendData>>,
    ) {
        handle.cancel(data);
        handle.unset_grab(self, data);
    }

    fn shape(
        &mut self,
        data: &mut AnvilState<BackendData>,
        handle: &mut smithay::input::touch::TouchInnerHandle<'_, AnvilState<BackendData>>,
        event: &smithay::input::touch::ShapeEvent,
    ) {
        handle.shape(data, event);
    }

    fn orientation(
        &mut self,
        data: &mut AnvilState<BackendData>,
        handle: &mut smithay::input::touch::TouchInnerHandle<'_, AnvilState<BackendData>>,
        event: &smithay::input::touch::OrientationEvent,
    ) {
        handle.orientation(data, event);
    }

    fn start_data(&self) -> &smithay::input::touch::GrabStartData<AnvilState<BackendData>> {
        &self.start_data
    }

    fn unset(&mut self, _data: &mut AnvilState<BackendData>) {}
}

#[cfg(test)]
mod tests {
    use super::*;

    fn chrome() -> Size<i32, Logical> {
        Size::from((
            3 * crate::shell::ssd::BUTTON_WIDTH as i32,
            crate::shell::ssd::HEADER_BAR_HEIGHT,
        ))
    }

    #[test]
    fn moving_out_of_maximize_does_not_aim_straight_back_into_it() {
        assert!(target_is_old_zone(SnapZone::Maximize, SnapZone::Maximize));
        assert!(target_is_old_zone(SnapZone::TopHalf, SnapZone::Maximize));
        assert!(target_is_old_zone(SnapZone::TopLeft, SnapZone::Maximize));
        assert!(target_is_old_zone(SnapZone::TopRight, SnapZone::Maximize));
        assert!(!target_is_old_zone(SnapZone::LeftHalf, SnapZone::Maximize));
        assert!(target_is_old_zone(SnapZone::LeftHalf, SnapZone::LeftHalf));
        assert!(!target_is_old_zone(SnapZone::RightHalf, SnapZone::LeftHalf));
    }

    #[test]
    fn a_drag_starting_in_the_top_band_suppresses_maximize_not_the_quarters() {
        // The settings window can sit with its titlebar inside the top band
        // without being maximized. Every top-band start suppresses the full
        // target, so the first pixel of motion does not grow the window.
        for zone in [
            SnapZone::TopHalf,
            SnapZone::TopLeft,
            SnapZone::TopRight,
            SnapZone::Maximize,
        ] {
            assert_eq!(suppress_start_zone(zone), SnapZone::Maximize);
        }
        // A side or bottom start keeps its own zone.
        for zone in [
            SnapZone::LeftHalf,
            SnapZone::RightHalf,
            SnapZone::BottomHalf,
            SnapZone::BottomLeft,
            SnapZone::BottomRight,
        ] {
            assert_eq!(suppress_start_zone(zone), zone);
        }
    }

    #[test]
    fn an_ssd_window_is_never_smaller_than_its_own_titlebar() {
        // A client that asks for nothing still gets a titlebar its buttons fit in.
        let nothing = Size::from((0, 0));
        assert_eq!(minimum_for(nothing, true), chrome());
        // A client-decorated window is its own business: there is no chrome to fit around.
        assert_eq!(minimum_for(nothing, false), nothing);
        // A client that wants more than the chrome needs keeps what it asked for.
        let roomy = Size::from((500, 400));
        assert_eq!(minimum_for(roomy, true), roomy);
        assert_eq!(minimum_for(roomy, false), roomy);
        // Per axis: a narrow window with room to spare vertically keeps its height, and
        // gains only the width the buttons need.
        let narrow = Size::from((10, 400));
        assert_eq!(minimum_for(narrow, true), Size::from((chrome().w, 400)));
    }
}
