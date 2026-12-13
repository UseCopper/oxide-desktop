#[cfg(feature = "xwayland")]
use std::os::unix::io::OwnedFd;
use std::{
    cell::Cell,
    collections::HashMap,
    rc::Rc,
    sync::{Arc, Mutex, atomic::AtomicBool},
    time::{Duration, Instant},
};

use tracing::{info, warn};

use smithay::{
    backend::{
        input::TabletToolDescriptor,
        renderer::element::{
            RenderElementStates, default_primary_scanout_output_compare, utils::select_dmabuf_feedback,
        },
    },
    delegate_dispatch2,
    desktop::{
        PopupKind, PopupManager, Space,
        space::SpaceElement,
        utils::{
            OutputPresentationFeedback, surface_presentation_feedback_flags_from_states,
            surface_primary_scanout_output, update_surface_primary_scanout_output,
            with_surfaces_surface_tree,
        },
    },
    input::{
        Seat, SeatHandler, SeatState,
        dnd::{DnDGrab, DndGrabHandler, DndTarget, GrabType, Source},
        keyboard::{Keysym, LedState, XkbConfig},
        pointer::{CursorIcon, CursorImageStatus, Focus, PointerHandle},
        tablet::TabletSeatHandler,
    },
    output::Output,
    reexports::{
        calloop::{Interest, LoopHandle, Mode, PostAction, generic::Generic},
        wayland_protocols::xdg::{
            decoration::{
                self as xdg_decoration, zv1::server::zxdg_toplevel_decoration_v1::Mode as DecorationMode,
            },
            shell::server::xdg_toplevel::XdgToplevel,
        },
        wayland_protocols_misc::server_decoration::server::{
            org_kde_kwin_server_decoration::{
                Mode as KdeDecorationMode, OrgKdeKwinServerDecoration,
            },
            org_kde_kwin_server_decoration_manager::Mode as KdeDefaultMode,
        },
        wayland_server::{
            Client, Display, DisplayHandle, Resource, WEnum,
            backend::{ClientData, ClientId, DisconnectReason},
            protocol::wl_surface::WlSurface,
        },
    },
    utils::{Clock, Logical, Monotonic, Point, Rectangle, Serial, Time},
    wayland::{
        commit_timing::{CommitTimerBarrierStateUserData, CommitTimingManagerState},
        compositor::{CompositorClientState, CompositorHandler, CompositorState, get_parent, with_states},
        cursor_shape::CursorShapeManagerState,
        dmabuf::DmabufFeedback,
        fifo::{FifoBarrierCachedState, FifoManagerState},
        fixes::FixesState,
        fractional_scale::{FractionalScaleHandler, FractionalScaleManagerState, with_fractional_scale},
        idle_inhibit::{IdleInhibitHandler, IdleInhibitManagerState},
        image_capture_source::{
            ImageCaptureSource, ImageCaptureSourceHandler, ImageCaptureSourceState,
            OutputCaptureSourceHandler, OutputCaptureSourceState,
        },
        image_copy_capture::{
            BufferConstraints, Frame, ImageCopyCaptureHandler, ImageCopyCaptureState, Session, SessionRef,
        },
        input_method::{InputMethodHandler, InputMethodManagerState, PopupSurface},
        keyboard_shortcuts_inhibit::{
            KeyboardShortcutsInhibitHandler, KeyboardShortcutsInhibitState, KeyboardShortcutsInhibitor,
        },
        output::{OutputHandler, OutputManagerState},
        pointer_constraints::{
            ConstraintRemove, PointerConstraint, PointerConstraintsHandler, PointerConstraintsState,
            with_pointer_constraint,
        },
        pointer_gestures::PointerGesturesState,
        presentation::PresentationState,
        relative_pointer::RelativePointerManagerState,
        seat::WaylandFocus,
        security_context::{
            SecurityContext, SecurityContextHandler, SecurityContextListenerSource, SecurityContextState,
        },
        selection::{
            SelectionHandler,
            data_device::{DataDeviceHandler, DataDeviceState, WaylandDndGrabHandler, set_data_device_focus},
            primary_selection::{PrimarySelectionHandler, PrimarySelectionState, set_primary_focus},
            wlr_data_control::{DataControlHandler, DataControlState},
        },
        shell::{
            kde::decoration::{KdeDecorationHandler, KdeDecorationState},
            wlr_layer::WlrLayerShellState,
            xdg::{
                ToplevelSurface, XdgShellState,
                decoration::{XdgDecorationHandler, XdgDecorationState},
            },
        },
        shm::{ShmHandler, ShmState},
        single_pixel_buffer::SinglePixelBufferState,
        socket::ListeningSocketSource,
        tablet_manager::TabletManagerState,
        text_input::TextInputManagerState,
        viewporter::ViewporterState,
        virtual_keyboard::VirtualKeyboardManagerState,
        xdg_activation::{
            XdgActivationHandler, XdgActivationState, XdgActivationToken, XdgActivationTokenData,
        },
        xdg_foreign::{XdgForeignHandler, XdgForeignState},
        xdg_toplevel_icon::{XdgToplevelIconHandler, XdgToplevelIconManager},
    },
};

#[cfg(feature = "xwayland")]
use crate::cursor::Cursor;
use crate::{
    focus::{KeyboardFocusTarget, PointerFocusTarget},
    shell::{SnapTarget, WindowElement, ssd::SSDDrag},
};
#[cfg(feature = "xwayland")]
use smithay::{
    utils::Size,
    wayland::selection::{SelectionSource, SelectionTarget},
    wayland::xwayland_keyboard_grab::{XWaylandKeyboardGrabHandler, XWaylandKeyboardGrabState},
    wayland::xwayland_shell,
    xwayland::{X11Wm, XWayland, XWaylandEvent},
};

#[derive(Debug, Default)]
pub struct ClientState {
    pub compositor_state: CompositorClientState,
    pub security_context: Option<SecurityContext>,
}
impl ClientData for ClientState {
    /// Notification that a client was initialized
    fn initialized(&self, _client_id: ClientId) {}
    /// Notification that a client is disconnected
    fn disconnected(&self, _client_id: ClientId, _reason: DisconnectReason) {}
}

/// What the panel asked the session to do.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum EndSession {
    /// End the session.
    Logout,
    /// Power the machine off.
    Shutdown,
}

/// A session the panel asked to end, and how it is going.
///
/// The apps are asked to close rather than told to, so an app with unsaved
/// work can say no; the ones that say no are named for the panel, and the
/// person at the keyboard decides what happens to them.
#[derive(Debug)]
pub struct PendingSessionEnd {
    /// What was asked for.
    pub what: EndSession,
    /// The windows that were asked to close.
    pub windows: Vec<u64>,
    /// When they were asked.
    pub asked_at: Instant,
    /// When every asked window was gone. The close-animation grace is measured
    /// from here, so a slow app cannot shorten it.
    pub all_closed_at: Option<Instant>,
    /// Whether the panel has been told which of them refused.
    pub reported: bool,
    /// The windows the panel was last told were still open.
    pub sent: Vec<u64>,
    /// The windows the panel was last told refused to close, so a refused
    /// window that closes afterwards can be taken off the list the panel
    /// shows instead of staying there for the rest of the session.
    pub refusing: Vec<u64>,
}

/// What the Super key is doing, while it is doing it.
///
/// The Super key on its own opens the app menu, and the Super key with
/// another key is that key's shortcut. Which of the two it is cannot be known
/// when the key goes down -- the other key may be a moment away -- so it is
/// known when the key comes up.
#[derive(Debug, Default, Clone, Copy)]
pub struct SuperKey {
    /// The Super key is down.
    pub down: bool,
    /// Another key was pressed while it was down.
    pub combined: bool,
}

/// An Alt+Tab in progress: the windows to step through, and where in them the
/// keyboard would land if Alt were let go now.
///
/// The list is taken when the first Tab is pressed and kept for as long as Alt
/// is held, so the next Tab goes to the next window rather than back to the one
/// just left. Nothing is focused until the list is done with: the cards show
/// what letting go would do, and letting go is what does it.
#[derive(Debug)]
pub struct WindowSwitcher {
    /// The windows open when the stepping started, most recently focused first.
    pub windows: Vec<WindowElement>,
    /// Which of them is selected now.
    pub index: usize,
}

#[derive(Debug)]
pub struct AnvilState<BackendData: Backend + 'static> {
    pub backend_data: BackendData,
    pub socket_name: Option<String>,
    pub display_handle: DisplayHandle,
    pub running: Arc<AtomicBool>,
    pub handle: LoopHandle<'static, AnvilState<BackendData>>,

    // desktop
    pub space: Space<WindowElement>,
    pub popups: PopupManager,

    // smithay state
    pub compositor_state: CompositorState,
    pub data_device_state: DataDeviceState,
    pub layer_shell_state: WlrLayerShellState,
    pub output_manager_state: OutputManagerState,
    pub primary_selection_state: PrimarySelectionState,
    pub data_control_state: DataControlState,
    pub seat_state: SeatState<AnvilState<BackendData>>,
    pub keyboard_shortcuts_inhibit_state: KeyboardShortcutsInhibitState,
    pub shm_state: ShmState,
    pub viewporter_state: ViewporterState,
    pub xdg_activation_state: XdgActivationState,
    pub xdg_decoration_state: XdgDecorationState,
    pub kde_decoration_state: KdeDecorationState,
    /// KDE decoration requests that arrived before the toplevel was mapped.
    pub kde_modes: HashMap<WlSurface, bool>,
    pub xdg_shell_state: XdgShellState,
    pub presentation_state: PresentationState,
    pub fractional_scale_manager_state: FractionalScaleManagerState,
    pub xdg_foreign_state: XdgForeignState,
    #[cfg(feature = "xwayland")]
    pub xwayland_shell_state: xwayland_shell::XWaylandShellState,
    pub single_pixel_buffer_state: SinglePixelBufferState,
    pub fifo_manager_state: FifoManagerState,
    pub commit_timing_manager_state: CommitTimingManagerState,
    pub image_capture_source_state: ImageCaptureSourceState,
    pub output_capture_source_state: OutputCaptureSourceState,
    pub image_copy_capture_state: ImageCopyCaptureState,
    pub cursor_shape_state: CursorShapeManagerState,
    pub idle_inhibit_state: IdleInhibitManagerState,
    pub xdg_toplevel_icon_manager: XdgToplevelIconManager,

    pub dnd_icon: Option<DndIcon>,

    // input-related fields
    pub suppressed_keys: Vec<Keysym>,
    /// A session the panel asked to end, and the apps that would not close.
    pub pending_session_end: Option<PendingSessionEnd>,
    /// The screen going black as the session ends, once it has been told to.
    ///
    /// It stays: the session's last frame is the desktop going dark rather than
    /// whatever the scanout happened to hold when the loop stopped. Only a
    /// poweroff that is refused takes it down again, because then the session
    /// is not ending after all.
    pub blackout: Option<crate::dim::Blackout>,
    /// The screen blanking after a stretch of no input, when the idle timers
    /// ask for it. Any input wakes the screen over the same fade.
    pub screensaver: Option<crate::dim::Screensaver>,
    /// The black the compositor draws under the lock window. It is what fades
    /// from the desktop to the lock, and back, on every output.
    pub lock_curtain: Option<crate::dim::LockCurtain>,
    /// Whether the session is locked.
    ///
    /// Set when a lock window appears and cleared only by the panel's explicit
    /// unlock. A lock client that crashes must not hand the session back, so
    /// this is a latch, not "is a lock window on screen".
    pub lock_engaged: bool,
    /// When the lock window last went missing, so a crash can fall back to the
    /// compositor's own black screen after a grace instead of flashing it.
    pub lock_missing_since: Option<std::time::Instant>,
    /// Minutes of inactivity before the screensaver, `0` for never.
    pub screensaver_minutes: u32,
    /// Minutes of inactivity before suspending, `0` for never.
    pub suspend_minutes: u32,
    /// The last input of any kind: the clock the idle timers read.
    pub last_activity: Instant,
    /// Pointer movement since the last input that counted.
    ///
    /// A mouse bumped on the desk should not wake a blanked screen, so only
    /// movement further than [`WAKE_MOTION_PIXELS`] counts as using the
    /// machine; anything else is jitter and accumulates here until it is not.
    pub motion_since_activity: f64,
    /// Whether the idle suspend has been asked for since the last input, so a
    /// minute on the black screen does not ask again every frame.
    pub idle_suspended: bool,
    /// The `systemctl suspend` the idle timer asked for, until it answers.
    pub suspend_child: Option<std::process::Child>,
    /// Whether any media player says it is playing.
    ///
    /// Watched on the D-Bus thread; the idle timers read it so a video or a
    /// record keeps the screen on while hands are still.
    pub media_playing: Arc<std::sync::atomic::AtomicBool>,
    /// The `org.freedesktop.ScreenSaver` inhibitors players hold while playing.
    ///
    /// This is the primary signal: Firefox, Chromium and anything else that
    /// follows the freedesktop convention ask the screensaver not to blank.
    /// The MPRIS poll and the Wayland idle inhibitors cover players that use
    /// those instead.
    pub screensaver_inhibits: Arc<crate::desktop_dbus::Inhibits>,
    /// How many `zwp_idle_inhibitor_v1` objects a client has alive.
    ///
    /// Players that inhibit the idle timer through the compositor's protocol
    /// rather than through the screensaver interface are counted here. Either
    /// signal means the screen is being watched.
    pub idle_inhibitors: usize,
    /// The last media-playing answer, so a transition is logged once.
    pub media_seen: bool,
    /// What the displays look like, for the settings app's `GetDisplays`.
    ///
    /// Kept as a string rather than asked over the channel: the D-Bus thread
    /// cannot reach the compositor's space, and the summary only changes when
    /// a display arrives, leaves, or is reconfigured.
    pub displays_summary: Arc<Mutex<String>>,
    /// What the session was asked to do, once the screen has gone black.
    pub ending: Option<EndSession>,
    /// The `systemctl poweroff` the session asked for, until it answers.
    ///
    /// Kept so a refusal can be noticed: if the machine is not going anywhere,
    /// the screen must not stay black with nothing left to say so on.
    pub poweroff: Option<std::process::Child>,
    /// What the Super key is doing.
    ///
    /// The Super key on its own opens the app menu, and the Super key with
    /// another key is that key's shortcut. Which of the two it is cannot be
    /// known when the key goes down -- the other key may be a moment away -- so
    /// it is known when the key comes up, and only if nothing else joined it in
    /// between.
    pub super_key: Rc<Cell<SuperKey>>,
    /// The windows an Alt+Tab is stepping through, while Alt is held.
    pub switcher: Option<WindowSwitcher>,
    pub cursor_status: CursorImageStatus,
    pub seat_name: String,
    pub seat: Seat<AnvilState<BackendData>>,
    pub clock: Clock<Monotonic>,
    pub pointer: PointerHandle<AnvilState<BackendData>>,
    /// Buttons currently held on the pointer.
    ///
    /// Smithay's [`PointerHandle`] only exposes this from inside a grab, and
    /// the SSD resize grab is installed from an idle; this lets that idle tell
    /// whether the press it was created for is still down.
    pub pointer_pressed: Vec<u32>,
    /// Where the pointer was when the last button was released.
    ///
    /// The SSD resize grab is installed from an idle; if the release beats it,
    /// the idle uses this instead of the live pointer, which may already have
    /// moved on to wherever the hand went next.
    pub pointer_released_at: Option<Point<f64, Logical>>,
    pub cursor_position_hint: Option<(WlSurface, Point<f64, Logical>)>,

    #[cfg(feature = "xwayland")]
    pub xwm: Option<X11Wm>,
    #[cfg(feature = "xwayland")]
    pub xdisplay: Option<u32>,

    #[cfg(feature = "debug")]
    pub renderdoc: Option<renderdoc::RenderDoc<renderdoc::V141>>,

    pub show_window_preview: bool,

    pub minimized: Vec<(WindowElement, Point<i32, Logical>)>,
    /// Where each app's square sits on the panel, so minimize can aim at it.
    pub dock_targets: HashMap<String, Point<f64, Logical>>,
    pub ssd_drag: Option<SSDDrag>,
    /// The window being moved by a client-initiated move grab, if any.
    ///
    /// A drag does not move the window itself while a transition is in flight:
    /// it aims the transition (see `AnvilState::aim_restore_animation`), which
    /// then carries the window to where the hand is.
    pub dragging_window: Option<WindowElement>,
    /// The snap zone the pointer is currently over, and when it entered it.
    /// The preview is only shown once the pointer has dwelled here long enough.
    pub snap_candidate: Option<SnapTarget>,
    pub snap_candidate_since: Instant,
    /// The darkening behind the panel's question, over every output.
    ///
    /// Drawn by the compositor rather than by the panel: a fullscreen client
    /// surface has to re-upload the whole output for every step of a fade, and
    /// a layer-shell window is on one output. See [`crate::dim`].
    pub dim: crate::dim::Dim,
    /// The panel connection, when the panel feature is enabled and it bound
    /// successfully.
    pub panel_ipc: Option<crate::panel_ipc::PanelIpc>,
    /// Counter for assigning stable panel ids to windows.
    pub next_panel_id: u64,
    /// Windows the panel has asked a preview of that have not been rendered yet.
    ///
    /// Coalesced by window, oldest first, and served a couple per frame, so the
    /// whole set settles at frame_rate / n fps instead of one window getting all
    /// the budget.
    pub panel_preview_queue: std::collections::VecDeque<u64>,
    /// Which of those are already queued, so a window asked for again while it
    /// waits is not queued twice.
    pub panel_preview_queued: std::collections::HashSet<u64>,
    /// The last frame captured for each window, so a window that can no longer
    /// be rendered — a minimized one, which is unmapped and has nothing to
    /// capture — can still be answered. This is what keeps the panel showing
    /// the most recent frame it ever got for such a window.
    pub panel_cached_previews: std::collections::HashMap<u64, crate::panel_ipc::PanelImage>,
    /// The size each queued window was asked for, carried with it rather than
    /// remembered per tick: a window can be queued on one tick and come up for
    /// service several ticks later.
    pub panel_preview_sizes: std::collections::HashMap<u64, (i32, i32)>,
    /// The keyboard focus to hand back when the panel lets go of the keyboard.
    ///
    /// The panel takes the keys for the launcher's search field and for its
    /// questions; what was focused before is where they go when it is done.
    pub panel_focus_restore: Option<crate::focus::KeyboardFocusTarget>,
    /// Whether the panel has asked for the keyboard and has not given it back.
    pub panel_grab_active: bool,
}

#[derive(Debug)]
pub struct DndIcon {
    pub surface: WlSurface,
    pub offset: Point<i32, Logical>,
}

impl<BackendData: Backend> DataDeviceHandler for AnvilState<BackendData> {
    fn data_device_state(&mut self) -> &mut DataDeviceState {
        &mut self.data_device_state
    }
}

impl<BackendData: Backend> WaylandDndGrabHandler for AnvilState<BackendData> {
    fn dnd_requested<S: Source>(
        &mut self,
        source: S,
        icon: Option<WlSurface>,
        seat: Seat<Self>,
        serial: Serial,
        type_: GrabType,
    ) {
        self.dnd_icon = icon.map(|surface| DndIcon {
            surface,
            offset: (0, 0).into(),
        });

        match type_ {
            GrabType::Pointer => {
                let Some(pointer) = seat.get_pointer() else {
                    return;
                };
                let Some(start_data) = pointer.grab_start_data() else {
                    return;
                };
                pointer.set_grab(
                    self,
                    DnDGrab::new_pointer(&self.display_handle, start_data, source, seat),
                    serial,
                    Focus::Keep,
                );
            }
            GrabType::Touch => {
                let Some(touch) = seat.get_touch() else {
                    return;
                };
                let Some(start_data) = touch.grab_start_data() else {
                    return;
                };
                touch.set_grab(
                    self,
                    DnDGrab::new_touch(&self.display_handle, start_data, source, seat),
                    serial,
                );
            }
        }
    }
}

impl<BackendData: Backend> DndGrabHandler for AnvilState<BackendData> {
    fn dropped(
        &mut self,
        _target: Option<DndTarget<'_, Self>>,
        _validated: bool,
        _seat: Seat<Self>,
        _location: Point<f64, Logical>,
    ) {
        self.dnd_icon = None;
    }
}

impl<BackendData: Backend> OutputHandler for AnvilState<BackendData> {}

impl<BackendData: Backend> SelectionHandler for AnvilState<BackendData> {
    type SelectionUserData = ();

    #[cfg(feature = "xwayland")]
    fn new_selection(&mut self, ty: SelectionTarget, source: Option<SelectionSource>, _seat: Seat<Self>) {
        if let Some(xwm) = self.xwm.as_mut() {
            if let Err(err) = xwm.new_selection(ty, source.map(|source| source.mime_types())) {
                warn!(?err, ?ty, "Failed to set Xwayland selection");
            }
        }
    }

    #[cfg(feature = "xwayland")]
    fn send_selection(
        &mut self,
        ty: SelectionTarget,
        mime_type: String,
        fd: OwnedFd,
        _seat: Seat<Self>,
        _user_data: &(),
    ) {
        if let Some(xwm) = self.xwm.as_mut() {
            if let Err(err) = xwm.send_selection(ty, mime_type, fd) {
                warn!(?err, "Failed to send primary (X11 -> Wayland)");
            }
        }
    }
}

impl<BackendData: Backend> PrimarySelectionHandler for AnvilState<BackendData> {
    fn primary_selection_state(&mut self) -> &mut PrimarySelectionState {
        &mut self.primary_selection_state
    }
}

impl<BackendData: Backend> DataControlHandler for AnvilState<BackendData> {
    fn data_control_state(&mut self) -> &mut DataControlState {
        &mut self.data_control_state
    }
}

impl<BackendData: Backend> ShmHandler for AnvilState<BackendData> {
    fn shm_state(&self) -> &ShmState {
        &self.shm_state
    }
}

impl<BackendData: Backend> SeatHandler for AnvilState<BackendData> {
    type KeyboardFocus = KeyboardFocusTarget;
    type PointerFocus = PointerFocusTarget;
    type TouchFocus = PointerFocusTarget;

    fn seat_state(&mut self) -> &mut SeatState<AnvilState<BackendData>> {
        &mut self.seat_state
    }

    fn focus_changed(&mut self, seat: &Seat<Self>, target: Option<&KeyboardFocusTarget>) {
        let dh = &self.display_handle;

        let wl_surface = target.and_then(WaylandFocus::wl_surface);

        let focus = wl_surface.and_then(|s| dh.get_client(s.id()).ok());
        set_data_device_focus(dh, seat, focus.clone());
        set_primary_focus(dh, seat, focus);
    }
    fn cursor_image(&mut self, _seat: &Seat<Self>, image: CursorImageStatus) {
        self.cursor_status = image;
    }

    fn led_state_changed(&mut self, _seat: &Seat<Self>, led_state: LedState) {
        self.backend_data.update_led_state(led_state)
    }
}

impl<BackendData: Backend> TabletSeatHandler for AnvilState<BackendData> {
    type ToolFocus = PointerFocusTarget;

    fn tablet_tool_image(&mut self, _tool: &TabletToolDescriptor, image: CursorImageStatus) {
        // Tablet tools currently use the seat cursor, not a tool-specific cursor.
        self.cursor_status = image;
    }
}

impl<BackendData: Backend> InputMethodHandler for AnvilState<BackendData> {
    fn new_popup(&mut self, surface: PopupSurface) {
        if let Err(err) = self.popups.track_popup(PopupKind::from(surface)) {
            warn!("Failed to track popup: {}", err);
        }
    }

    fn popup_repositioned(&mut self, _: PopupSurface) {}

    fn dismiss_popup(&mut self, surface: PopupSurface) {
        if let Some(parent) = surface.get_parent().map(|parent| parent.surface.clone()) {
            let _ = PopupManager::dismiss_popup(&parent, &PopupKind::from(surface));
        }
    }

    fn parent_geometry(&self, parent: &WlSurface) -> Rectangle<i32, smithay::utils::Logical> {
        self.space
            .elements()
            .find_map(|window| (window.wl_surface().as_deref() == Some(parent)).then(|| window.geometry()))
            .unwrap_or_default()
    }
}

impl<BackendData: Backend> KeyboardShortcutsInhibitHandler for AnvilState<BackendData> {
    fn keyboard_shortcuts_inhibit_state(&mut self) -> &mut KeyboardShortcutsInhibitState {
        &mut self.keyboard_shortcuts_inhibit_state
    }

    fn new_inhibitor(&mut self, inhibitor: KeyboardShortcutsInhibitor) {
        // Just grant the wish for everyone
        inhibitor.activate();
    }
}

impl<BackendData: Backend> PointerConstraintsHandler for AnvilState<BackendData> {
    fn new_constraint(&mut self, surface: &WlSurface, pointer: &PointerHandle<Self>) {
        let location = pointer.current_location();
        let Some((under, surface_location)) = self.surface_under(location) else {
            return;
        };
        if under.wl_surface().as_deref() != Some(surface) {
            return;
        }
        with_pointer_constraint(surface, pointer, |constraint| {
            let Some(constraint) = constraint else {
                return;
            };
            let point = (location - surface_location).to_i32_round();
            if constraint.region().is_none_or(|region| region.contains(point)) {
                constraint.activate();
            }
        });
    }

    fn remove_constraint(
        &mut self,
        _surface: &WlSurface,
        pointer: &PointerHandle<Self>,
        constraint_remove: ConstraintRemove,
    ) {
        // Clear cursor_position_hint to prevent a oneshot PointerLocked constraint
        // from causing this function to be called again during PointerLeave and
        // unexpectedly changing the cursor position.
        let Some((hint_surface, hint_location)) = self.cursor_position_hint.take() else {
            return;
        };

        match constraint_remove {
            ConstraintRemove::Destroyed(pointer_constraint) => match pointer_constraint {
                PointerConstraint::Confined(_confined_pointer) => return,
                PointerConstraint::Locked(locked_pointer) => {
                    let origin = self
                        .space
                        .elements()
                        .find_map(|window| {
                            (window.wl_surface().as_deref() == Some(&hint_surface)).then(|| window.geometry())
                        })
                        .unwrap_or_default()
                        .loc
                        .to_f64();

                    let surface_location = origin + hint_location;
                    let inside = locked_pointer
                        .region()
                        .is_none_or(|region| region.contains(hint_location.to_i32_floor()));
                    if inside {
                        pointer.set_location(surface_location);
                    }
                    // If outside the locked region, keep the pointer where it is
                    // instead of warping it to an invalid hint.
                }
            },
            ConstraintRemove::PointerLeave(_region) => return,
        }
    }

    fn cursor_position_hint(
        &mut self,
        surface: &WlSurface,
        pointer: &PointerHandle<Self>,
        location: Point<f64, Logical>,
    ) {
        if with_pointer_constraint(surface, pointer, |constraint| {
            constraint.is_some_and(|c| c.is_active())
        }) {
            self.cursor_position_hint = Some((surface.clone(), location));
        }
    }
}

impl<BackendData: Backend> XdgActivationHandler for AnvilState<BackendData> {
    fn activation_state(&mut self) -> &mut XdgActivationState {
        &mut self.xdg_activation_state
    }

    fn token_created(&mut self, _token: XdgActivationToken, data: XdgActivationTokenData) -> bool {
        if let Some((serial, seat)) = data.serial {
            let keyboard = self.seat.get_keyboard().unwrap();
            Seat::from_resource(&seat) == Some(self.seat.clone())
                && keyboard
                    .last_enter()
                    .map(|last_enter| serial.is_no_older_than(&last_enter))
                    .unwrap_or(false)
        } else {
            false
        }
    }

    fn request_activation(
        &mut self,
        _token: XdgActivationToken,
        token_data: XdgActivationTokenData,
        surface: WlSurface,
    ) {
        if token_data.timestamp.elapsed().as_secs() < 10 {
            // Just grant the wish, focusing as well as raising: an app that
            // asks to be activated without a focus change is half of an
            // activation, and a fuller answer also means the windows that were
            // focused without rising have one fewer way to happen.
            let w = self
                .space
                .elements()
                .find(|window| window.wl_surface().map(|s| *s == surface).unwrap_or(false))
                .cloned();
            if let Some(window) = w {
                self.focus_window(&window);
            }
        }
    }
}

impl<BackendData: Backend> XdgDecorationHandler for AnvilState<BackendData> {
    fn new_decoration(&mut self, toplevel: ToplevelSurface) {
        use xdg_decoration::zv1::server::zxdg_toplevel_decoration_v1::Mode;
        // Oxide draws the frame. A client that explicitly asks for client-side
        // decorations in request_mode still gets them; this is only the default
        // for clients that leave the choice to the compositor.
        toplevel.with_pending_state(|state| {
            state.decoration_mode = Some(Mode::ServerSide);
        });
        if toplevel.is_initial_configure_sent() {
            toplevel.send_pending_configure();
        }
    }

    fn request_mode(&mut self, toplevel: ToplevelSurface, mode: DecorationMode) {
        use xdg_decoration::zv1::server::zxdg_toplevel_decoration_v1::Mode;

        toplevel.with_pending_state(|state| {
            state.decoration_mode = Some(match mode {
                DecorationMode::ServerSide => Mode::ServerSide,
                _ => Mode::ClientSide,
            });
        });

        if toplevel.is_initial_configure_sent() {
            toplevel.send_pending_configure();
        }
    }
    fn unset_mode(&mut self, toplevel: ToplevelSurface) {
        use xdg_decoration::zv1::server::zxdg_toplevel_decoration_v1::Mode;
        toplevel.with_pending_state(|state| {
            state.decoration_mode = Some(Mode::ClientSide);
        });

        if toplevel.is_initial_configure_sent() {
            toplevel.send_pending_configure();
        }
    }
}

impl<BackendData: Backend> KdeDecorationHandler for AnvilState<BackendData> {
    fn kde_decoration_state(&self) -> &KdeDecorationState {
        &self.kde_decoration_state
    }

    fn new_decoration(
        &mut self,
        surface: &WlSurface,
        decoration: &OrgKdeKwinServerDecoration,
    ) {
        // GTK 4 still speaks this legacy protocol rather than xdg-decoration.
        // Offer it the server-side frame by default; it may still request the
        // client-side mode, which request_mode honours.
        //
        // The panel is the exception: it is frameless by construction, and a
        // frame for it is a titlebar drawn over the bar and a content area
        // pushed down by the header's height.
        match self.window_for_surface(surface) {
            Some(window) if crate::shell::is_panel_window(&window) => {
                decoration.mode(KdeDecorationMode::Client);
                window.set_ssd(false);
            }
            Some(window) => {
                decoration.mode(KdeDecorationMode::Server);
                window.set_ssd(true);
            }
            None => {
                decoration.mode(KdeDecorationMode::Server);
                self.kde_modes.insert(surface.clone(), true);
            }
        }
    }

    fn request_mode(
        &mut self,
        surface: &WlSurface,
        decoration: &OrgKdeKwinServerDecoration,
        mode: WEnum<KdeDecorationMode>,
    ) {
        if let WEnum::Value(mode) = mode {
            let ssd = mode == KdeDecorationMode::Server;
            match self.window_for_surface(surface) {
                Some(window) if crate::shell::is_panel_window(&window) => {
                    decoration.mode(KdeDecorationMode::Client);
                    window.set_ssd(false);
                }
                Some(window) => {
                    decoration.mode(mode);
                    window.set_ssd(ssd);
                }
                None => {
                    decoration.mode(mode);
                    self.kde_modes.insert(surface.clone(), ssd);
                }
            }
        }
    }
}

impl<BackendData: Backend> FractionalScaleHandler for AnvilState<BackendData> {
    fn new_fractional_scale(
        &mut self,
        surface: smithay::reexports::wayland_server::protocol::wl_surface::WlSurface,
    ) {
        // Here we can set the initial fractional scale
        //
        // First we look if the surface already has a primary scan-out output, if not
        // we test if the surface is a subsurface and try to use the primary scan-out output
        // of the root surface. If the root also has no primary scan-out output we just try
        // to use the first output of the toplevel.
        // If the surface is the root we also try to use the first output of the toplevel.
        //
        // If all the above tests do not lead to a output we just use the first output
        // of the space (which in case of anvil will also be the output a toplevel will
        // initially be placed on)
        #[allow(clippy::redundant_clone)]
        let mut root = surface.clone();
        while let Some(parent) = get_parent(&root) {
            root = parent;
        }

        with_states(&surface, |states| {
            let primary_scanout_output = surface_primary_scanout_output(&surface, states)
                .or_else(|| {
                    if root != surface {
                        with_states(&root, |states| {
                            surface_primary_scanout_output(&root, states).or_else(|| {
                                self.window_for_surface(&root).and_then(|window| {
                                    self.space.outputs_for_element(&window).first().cloned()
                                })
                            })
                        })
                    } else {
                        self.window_for_surface(&root)
                            .and_then(|window| self.space.outputs_for_element(&window).first().cloned())
                    }
                })
                .or_else(|| self.space.outputs().next().cloned());
            if let Some(output) = primary_scanout_output {
                with_fractional_scale(states, |fractional_scale| {
                    fractional_scale.set_preferred_scale(output.current_scale().fractional_scale());
                });
            }
        });
    }
}

impl<BackendData: Backend + 'static> SecurityContextHandler for AnvilState<BackendData> {
    fn context_created(&mut self, source: SecurityContextListenerSource, security_context: SecurityContext) {
        self.handle
            .insert_source(source, move |client_stream, _, data| {
                let client_state = ClientState {
                    security_context: Some(security_context.clone()),
                    ..ClientState::default()
                };
                if let Err(err) = data
                    .display_handle
                    .insert_client(client_stream, Arc::new(client_state))
                {
                    warn!("Error adding wayland client: {}", err);
                };
            })
            .expect("Failed to init wayland socket source");
    }
}

#[cfg(feature = "xwayland")]
impl<BackendData: Backend + 'static> XWaylandKeyboardGrabHandler for AnvilState<BackendData> {
    fn keyboard_focus_for_xsurface(&self, surface: &WlSurface) -> Option<KeyboardFocusTarget> {
        let elem = self
            .space
            .elements()
            .find(|elem| elem.wl_surface().as_deref() == Some(surface))?;
        Some(KeyboardFocusTarget::Window(elem.0.clone()))
    }
}

impl<BackendData: Backend> XdgForeignHandler for AnvilState<BackendData> {
    fn xdg_foreign_state(&mut self) -> &mut XdgForeignState {
        &mut self.xdg_foreign_state
    }
}

impl<BackendData: Backend> XdgToplevelIconHandler for AnvilState<BackendData> {
    fn set_icon(&mut self, _toplevel: XdgToplevel, _wl_surface: WlSurface) {
        // The committed icon lives in the surface's `ToplevelIconCachedState`
        // (readable from a window's `wl_surface`), so a shell can pick it up
        // there; there is nothing to track on the compositor side yet.
    }
}

impl<BackendData: Backend> ImageCaptureSourceHandler for AnvilState<BackendData> {
    fn source_destroyed(&mut self, _source: ImageCaptureSource) {
        // Anvil doesn't track sources
    }
}

impl<BackendData: Backend> OutputCaptureSourceHandler for AnvilState<BackendData> {
    fn output_capture_source_state(&mut self) -> &mut OutputCaptureSourceState {
        &mut self.output_capture_source_state
    }

    fn output_source_created(&mut self, source: ImageCaptureSource, output: &Output) {
        source.user_data().insert_if_missing(|| output.downgrade());
    }
}

impl<BackendData: Backend> ImageCopyCaptureHandler for AnvilState<BackendData> {
    fn image_copy_capture_state(&mut self) -> &mut ImageCopyCaptureState {
        &mut self.image_copy_capture_state
    }

    fn capture_constraints(&mut self, source: &ImageCaptureSource) -> Option<BufferConstraints> {
        use smithay::output::WeakOutput;
        let weak_output = source.user_data().get::<WeakOutput>()?;
        let output = weak_output.upgrade()?;
        let mode = output.current_mode()?;

        Some(BufferConstraints {
            size: mode
                .size
                .to_logical(1)
                .to_buffer(1, smithay::utils::Transform::Normal),
            shm: vec![
                smithay::reexports::wayland_server::protocol::wl_shm::Format::Argb8888,
                smithay::reexports::wayland_server::protocol::wl_shm::Format::Xrgb8888,
            ],
            dma: None,
        })
    }

    fn new_session(&mut self, _session: Session) {
        // Anvil doesn't track sessions; they clean up on drop
    }

    fn frame(&mut self, _session: &SessionRef, frame: Frame) {
        // Anvil doesn't implement actual capture
        frame.fail(smithay::wayland::image_copy_capture::CaptureFailureReason::Unknown);
    }
}

impl<BackendData: Backend + 'static> IdleInhibitHandler for AnvilState<BackendData> {
    fn inhibit(&mut self, _surface: WlSurface) {
        self.idle_inhibitors = self.idle_inhibitors.saturating_add(1);
        tracing::debug!(inhibitors = self.idle_inhibitors, "idle inhibitor added");
    }

    fn uninhibit(&mut self, _surface: WlSurface) {
        self.idle_inhibitors = self.idle_inhibitors.saturating_sub(1);
        tracing::debug!(inhibitors = self.idle_inhibitors, "idle inhibitor removed");
    }
}

delegate_dispatch2!(@<BackendData: Backend + 'static> AnvilState<BackendData>);

impl<BackendData: Backend + 'static> AnvilState<BackendData> {
    pub fn init(
        display: Display<AnvilState<BackendData>>,
        handle: LoopHandle<'static, AnvilState<BackendData>>,
        backend_data: BackendData,
        listen_on_socket: bool,
    ) -> AnvilState<BackendData> {
        let dh = display.handle();

        let clock = Clock::new();

        // init wayland clients
        let socket_name = if listen_on_socket {
            let source = ListeningSocketSource::new_auto().unwrap();
            let socket_name = source.socket_name().to_string_lossy().into_owned();
            handle
                .insert_source(source, |client_stream, _, data| {
                    if let Err(err) = data
                        .display_handle
                        .insert_client(client_stream, Arc::new(ClientState::default()))
                    {
                        warn!("Error adding wayland client: {}", err);
                    };
                })
                .expect("Failed to init wayland socket source");
            info!(name = socket_name, "Listening on wayland socket");
            Some(socket_name)
        } else {
            None
        };
        handle
            .insert_source(
                Generic::new(display, Interest::READ, Mode::Level),
                |_, display, data| {
                    profiling::scope!("dispatch_clients");
                    // Safety: we don't drop the display
                    unsafe {
                        display.get_mut().dispatch_clients(data).unwrap();
                    }
                    Ok(PostAction::Continue)
                },
            )
            .expect("Failed to init wayland server source");

        // init globals
        let compositor_state = CompositorState::new::<Self>(&dh);
        let data_device_state = DataDeviceState::new::<Self>(&dh);
        let layer_shell_state = WlrLayerShellState::new::<Self>(&dh);
        let output_manager_state = OutputManagerState::new_with_xdg_output::<Self>(&dh);
        let primary_selection_state = PrimarySelectionState::new::<Self>(&dh);
        let data_control_state =
            DataControlState::new::<Self, _>(&dh, Some(&primary_selection_state), |_| true);
        let mut seat_state = SeatState::new();
        let shm_state = ShmState::new::<Self>(&dh, vec![]);
        let viewporter_state = ViewporterState::new::<Self>(&dh);
        let xdg_activation_state = XdgActivationState::new::<Self>(&dh);
        let xdg_decoration_state = XdgDecorationState::new::<Self>(&dh);
        let kde_decoration_state = KdeDecorationState::new::<Self>(&dh, KdeDefaultMode::Server);
        let xdg_shell_state = XdgShellState::new::<Self>(&dh);
        let presentation_state = PresentationState::new::<Self>(&dh, clock.id() as u32);
        let fractional_scale_manager_state = FractionalScaleManagerState::new::<Self>(&dh);
        let xdg_foreign_state = XdgForeignState::new::<Self>(&dh);
        let single_pixel_buffer_state = SinglePixelBufferState::new::<Self>(&dh);
        let fifo_manager_state = FifoManagerState::new::<Self>(&dh);
        let commit_timing_manager_state = CommitTimingManagerState::new::<Self>(&dh);
        TextInputManagerState::new::<Self>(&dh);
        InputMethodManagerState::new::<Self, _>(&dh, |_client| true);
        VirtualKeyboardManagerState::new::<Self, _>(&dh, |_client| true);
        // Expose global only if backend supports relative motion events
        if BackendData::HAS_RELATIVE_MOTION {
            RelativePointerManagerState::new::<Self>(&dh);
        }
        PointerConstraintsState::new::<Self>(&dh);
        if BackendData::HAS_GESTURES {
            PointerGesturesState::new::<Self>(&dh);
        }
        TabletManagerState::new::<Self>(&dh);
        SecurityContextState::new::<Self, _>(&dh, |client| {
            client
                .get_data::<ClientState>()
                .is_none_or(|client_state| client_state.security_context.is_none())
        });
        FixesState::new::<Self>(&dh);

        // Image capture protocols (screencopy)
        let image_capture_source_state = ImageCaptureSourceState::new();
        let output_capture_source_state = OutputCaptureSourceState::new::<Self>(&dh);
        let image_copy_capture_state = ImageCopyCaptureState::new::<Self>(&dh);

        // Server-side cursor theming and toplevel icons.
        let cursor_shape_state = CursorShapeManagerState::new::<Self>(&dh);
        let idle_inhibit_state = IdleInhibitManagerState::new::<Self>(&dh);
        let mut xdg_toplevel_icon_manager = XdgToplevelIconManager::new::<Self>(&dh);
        for size in [16, 24, 32, 48, 64] {
            xdg_toplevel_icon_manager.add_icon_size(size);
        }

        // init input
        let seat_name = backend_data.seat_name();
        let mut seat = seat_state.new_wl_seat(&dh, seat_name.clone());

        let pointer = seat.add_pointer();
        let layout = crate::settings::keyboard_layout();
        let xkb = match layout.as_deref() {
            Some(layout) => XkbConfig {
                layout,
                ..Default::default()
            },
            None => XkbConfig::default(),
        };
        let input = crate::settings::input();
        seat.add_keyboard(
            xkb,
            input.keyboard_delay as i32,
            input.effective_keyboard_rate(),
        )
        .expect("Failed to initialize the keyboard");

        let keyboard_shortcuts_inhibit_state = KeyboardShortcutsInhibitState::new::<Self>(&dh);

        #[cfg(feature = "xwayland")]
        let xwayland_shell_state = xwayland_shell::XWaylandShellState::new::<Self>(&dh.clone());

        #[cfg(feature = "xwayland")]
        XWaylandKeyboardGrabState::new::<Self>(&dh.clone());

        // The settings app asks the session to change its own look. The ask
        // arrives on a D-Bus thread and is handed to this loop, so the frame
        // never waits for the bus.
        let appearance = crate::settings::read();
        let power = crate::settings::power();
        if let Some(rgb) = appearance
            .accent
            .as_deref()
            .and_then(crate::settings::parse_hex)
        {
            crate::shell::set_preview_color(rgb.into());
        }
        let (appearance_tx, appearance_rx) = smithay::reexports::calloop::channel::channel();
        handle
            .insert_source(appearance_rx, |event, _, data| {
                if let smithay::reexports::calloop::channel::Event::Msg(change) = event {
                    data.apply_change(change);
                }
            })
            .expect("Failed to create the appearance channel");
        let displays_summary = Arc::new(Mutex::new(String::new()));
        let media_playing = Arc::new(std::sync::atomic::AtomicBool::new(false));
        let screensaver_inhibits = Arc::new(crate::desktop_dbus::Inhibits::new());
        crate::desktop_dbus::start(
            appearance_tx,
            appearance,
            displays_summary.clone(),
            media_playing.clone(),
            screensaver_inhibits.clone(),
        );
        crate::tray::start();

        let mut state = AnvilState {
            backend_data,
            display_handle: dh,
            socket_name,
            running: Arc::new(AtomicBool::new(true)),
            handle,
            space: Space::default(),
            popups: PopupManager::default(),
            compositor_state,
            data_device_state,
            layer_shell_state,
            output_manager_state,
            primary_selection_state,
            data_control_state,
            seat_state,
            keyboard_shortcuts_inhibit_state,
            shm_state,
            viewporter_state,
            xdg_activation_state,
            xdg_decoration_state,
            kde_decoration_state,
            kde_modes: HashMap::new(),
            xdg_shell_state,
            presentation_state,
            fractional_scale_manager_state,
            xdg_foreign_state,
            single_pixel_buffer_state,
            fifo_manager_state,
            commit_timing_manager_state,
            image_capture_source_state,
            output_capture_source_state,
            image_copy_capture_state,
            cursor_shape_state,
            idle_inhibit_state,
            xdg_toplevel_icon_manager,
            dnd_icon: None,
            suppressed_keys: Vec::new(),
            super_key: Rc::new(Cell::new(SuperKey::default())),
            switcher: None,
            pending_session_end: None,
            blackout: None,
            ending: None,
            poweroff: None,
            cursor_status: CursorImageStatus::default_named(),
            dim: crate::dim::Dim::off(),
            seat_name,
            seat,
            pointer,
            pointer_pressed: Vec::new(),
            pointer_released_at: None,
            cursor_position_hint: None,
            clock,

            #[cfg(feature = "xwayland")]
            xwayland_shell_state,
            #[cfg(feature = "xwayland")]
            xwm: None,
            #[cfg(feature = "xwayland")]
            xdisplay: None,
            #[cfg(feature = "debug")]
            renderdoc: renderdoc::RenderDoc::new().ok(),
            show_window_preview: false,
            minimized: Vec::new(),
            dock_targets: HashMap::new(),
            ssd_drag: None,
            dragging_window: None,
            snap_candidate: None,
            snap_candidate_since: Instant::now(),
            panel_ipc: None,
            screensaver: None,
            lock_curtain: None,
            lock_engaged: false,
            lock_missing_since: None,
            screensaver_minutes: power.screensaver_minutes,
            suspend_minutes: power.suspend_minutes,
            last_activity: Instant::now(),
            motion_since_activity: 0.0,
            idle_suspended: false,
            suspend_child: None,
            displays_summary,
            media_playing,
            screensaver_inhibits,
            idle_inhibitors: 0,
            media_seen: false,
            next_panel_id: 1,
            panel_preview_queue: std::collections::VecDeque::new(),
            panel_preview_queued: std::collections::HashSet::new(),
            panel_cached_previews: std::collections::HashMap::new(),
            panel_preview_sizes: std::collections::HashMap::new(),
            panel_focus_restore: None,
            panel_grab_active: false,
        };

        crate::panel_ipc::spawn_panel(&mut state);

        state
    }

    #[cfg(feature = "xwayland")]
    pub fn start_xwayland(&mut self) {
        use std::process::Stdio;

        use smithay::wayland::compositor::CompositorHandler;

        let (xwayland, client) = match XWayland::spawn(
            &self.display_handle,
            None,
            std::iter::empty::<(String, String)>(),
            std::iter::empty::<String>(),
            true,
            Stdio::null(),
            Stdio::null(),
            |_| (),
        ) {
            Ok(ret) => ret,
            Err(err) => {
                warn!("Failed to start XWayland, continuing without it: {}", err);
                return;
            }
        };

        let display_handle = self.display_handle.clone();
        let ret = self
            .handle
            .insert_source(xwayland, move |event, _, data| match event {
                XWaylandEvent::Ready {
                    x11_socket,
                    display_number,
                } => {
                    let xwayland_scale = std::env::var("ANVIL_XWAYLAND_SCALE")
                        .ok()
                        .and_then(|s| s.parse::<f64>().ok())
                        .unwrap_or(1.);
                    data.client_compositor_state(&client)
                        .set_client_scale(xwayland_scale);
                    let mut wm =
                        X11Wm::start_wm(data.handle.clone(), &display_handle, x11_socket, client.clone())
                            .expect("Failed to attach X11 Window Manager");

                    let cursor = Cursor::load();
                    let image = cursor.get_image(CursorIcon::Default, 1, Duration::ZERO);
                    wm.set_cursor(
                        &image.pixels_rgba,
                        Size::from((image.width as u16, image.height as u16)),
                        Point::from((image.xhot as u16, image.yhot as u16)),
                    )
                    .expect("Failed to set xwayland default cursor");
                    data.xwm = Some(wm);
                    data.xdisplay = Some(display_number);
                }
                XWaylandEvent::Error => {
                    warn!("XWayland crashed on startup");
                }
            });
        if let Err(e) = ret {
            tracing::error!("Failed to insert the XWaylandSource into the event loop: {}", e);
        }
    }
}

impl<BackendData: Backend + 'static> AnvilState<BackendData> {
    pub fn pre_repaint(&mut self, output: &Output, frame_target: impl Into<Time<Monotonic>>) {
        let frame_target = frame_target.into();

        #[allow(clippy::mutable_key_type)]
        let mut clients: HashMap<ClientId, Client> = HashMap::new();
        self.space.elements().for_each(|window| {
            window.with_surfaces(|surface, states| {
                if let Some(mut commit_timer_state) = states
                    .data_map
                    .get::<CommitTimerBarrierStateUserData>()
                    .map(|commit_timer| commit_timer.lock().unwrap())
                {
                    commit_timer_state.signal_until(frame_target);
                    if let Some(client) = surface.client() {
                        clients.insert(client.id(), client);
                    }
                }
            });
        });

        let map = smithay::desktop::layer_map_for_output(output);
        for layer_surface in map.layers() {
            layer_surface.with_surfaces(|surface, states| {
                if let Some(mut commit_timer_state) = states
                    .data_map
                    .get::<CommitTimerBarrierStateUserData>()
                    .map(|commit_timer| commit_timer.lock().unwrap())
                {
                    commit_timer_state.signal_until(frame_target);
                    if let Some(client) = surface.client() {
                        clients.insert(client.id(), client);
                    }
                }
            });
        }
        // Drop the lock to the layer map before calling blocker_cleared, which might end up
        // calling the commit handler which in turn again could access the layer map.
        std::mem::drop(map);

        if let CursorImageStatus::Surface(ref surface) = self.cursor_status {
            with_surfaces_surface_tree(surface, |surface, states| {
                if let Some(mut commit_timer_state) = states
                    .data_map
                    .get::<CommitTimerBarrierStateUserData>()
                    .map(|commit_timer| commit_timer.lock().unwrap())
                {
                    commit_timer_state.signal_until(frame_target);
                    if let Some(client) = surface.client() {
                        clients.insert(client.id(), client);
                    }
                }
            });
        }

        if let Some(surface) = self.dnd_icon.as_ref().map(|icon| &icon.surface) {
            with_surfaces_surface_tree(surface, |surface, states| {
                if let Some(mut commit_timer_state) = states
                    .data_map
                    .get::<CommitTimerBarrierStateUserData>()
                    .map(|commit_timer| commit_timer.lock().unwrap())
                {
                    commit_timer_state.signal_until(frame_target);
                    if let Some(client) = surface.client() {
                        clients.insert(client.id(), client);
                    }
                }
            });
        }

        let dh = self.display_handle.clone();
        for client in clients.into_values() {
            self.client_compositor_state(&client).blocker_cleared(self, &dh);
        }
    }

    pub fn post_repaint(
        &mut self,
        output: &Output,
        time: impl Into<Duration>,
        dmabuf_feedback: Option<SurfaceDmabufFeedback>,
        render_element_states: &RenderElementStates,
    ) {
        let time = time.into();
        let throttle = Some(Duration::from_secs(1));

        #[allow(clippy::mutable_key_type)]
        let mut clients: HashMap<ClientId, Client> = HashMap::new();

        self.space.elements().for_each(|window| {
            window.with_surfaces(|surface, states| {
                let primary_scanout_output = surface_primary_scanout_output(surface, states);

                if let Some(output) = primary_scanout_output.as_ref() {
                    with_fractional_scale(states, |fraction_scale| {
                        fraction_scale.set_preferred_scale(output.current_scale().fractional_scale());
                    });
                }

                if primary_scanout_output
                    .as_ref()
                    .map(|o| o == output)
                    .unwrap_or(true)
                {
                    let fifo_barrier = states
                        .cached_state
                        .get::<FifoBarrierCachedState>()
                        .current()
                        .barrier
                        .take();

                    if let Some(fifo_barrier) = fifo_barrier {
                        fifo_barrier.signal();
                        if let Some(client) = surface.client() {
                            clients.insert(client.id(), client);
                        }
                    }
                }
            });

            if self.space.outputs_for_element(window).contains(output) {
                window.send_frame(output, time, throttle, surface_primary_scanout_output);
                if let Some(dmabuf_feedback) = dmabuf_feedback.as_ref() {
                    window.send_dmabuf_feedback(output, surface_primary_scanout_output, |surface, _| {
                        select_dmabuf_feedback(
                            surface,
                            render_element_states,
                            &dmabuf_feedback.render_feedback,
                            &dmabuf_feedback.scanout_feedback,
                        )
                    });
                }
            }
        });
        let map = smithay::desktop::layer_map_for_output(output);
        for layer_surface in map.layers() {
            layer_surface.with_surfaces(|surface, states| {
                let primary_scanout_output = surface_primary_scanout_output(surface, states);

                if let Some(output) = primary_scanout_output.as_ref() {
                    with_fractional_scale(states, |fraction_scale| {
                        fraction_scale.set_preferred_scale(output.current_scale().fractional_scale());
                    });
                }

                if primary_scanout_output
                    .as_ref()
                    .map(|o| o == output)
                    .unwrap_or(true)
                {
                    let fifo_barrier = states
                        .cached_state
                        .get::<FifoBarrierCachedState>()
                        .current()
                        .barrier
                        .take();

                    if let Some(fifo_barrier) = fifo_barrier {
                        fifo_barrier.signal();
                        if let Some(client) = surface.client() {
                            clients.insert(client.id(), client);
                        }
                    }
                }
            });

            layer_surface.send_frame(output, time, throttle, surface_primary_scanout_output);
            if let Some(dmabuf_feedback) = dmabuf_feedback.as_ref() {
                layer_surface.send_dmabuf_feedback(output, surface_primary_scanout_output, |surface, _| {
                    select_dmabuf_feedback(
                        surface,
                        render_element_states,
                        &dmabuf_feedback.render_feedback,
                        &dmabuf_feedback.scanout_feedback,
                    )
                });
            }
        }
        // Drop the lock to the layer map before calling blocker_cleared, which might end up
        // calling the commit handler which in turn again could access the layer map.
        std::mem::drop(map);

        if let CursorImageStatus::Surface(ref surface) = self.cursor_status {
            with_surfaces_surface_tree(surface, |surface, states| {
                let primary_scanout_output = surface_primary_scanout_output(surface, states);

                if let Some(output) = primary_scanout_output.as_ref() {
                    with_fractional_scale(states, |fraction_scale| {
                        fraction_scale.set_preferred_scale(output.current_scale().fractional_scale());
                    });
                }

                if primary_scanout_output
                    .as_ref()
                    .map(|o| o == output)
                    .unwrap_or(true)
                {
                    let fifo_barrier = states
                        .cached_state
                        .get::<FifoBarrierCachedState>()
                        .current()
                        .barrier
                        .take();

                    if let Some(fifo_barrier) = fifo_barrier {
                        fifo_barrier.signal();
                        if let Some(client) = surface.client() {
                            clients.insert(client.id(), client);
                        }
                    }
                }
            });
        }

        if let Some(surface) = self.dnd_icon.as_ref().map(|icon| &icon.surface) {
            with_surfaces_surface_tree(surface, |surface, states| {
                let primary_scanout_output = surface_primary_scanout_output(surface, states);

                if let Some(output) = primary_scanout_output.as_ref() {
                    with_fractional_scale(states, |fraction_scale| {
                        fraction_scale.set_preferred_scale(output.current_scale().fractional_scale());
                    });
                }

                if primary_scanout_output
                    .as_ref()
                    .map(|o| o == output)
                    .unwrap_or(true)
                {
                    let fifo_barrier = states
                        .cached_state
                        .get::<FifoBarrierCachedState>()
                        .current()
                        .barrier
                        .take();

                    if let Some(fifo_barrier) = fifo_barrier {
                        fifo_barrier.signal();
                        if let Some(client) = surface.client() {
                            clients.insert(client.id(), client);
                        }
                    }
                }
            });
        }

        let dh = self.display_handle.clone();
        for client in clients.into_values() {
            self.client_compositor_state(&client).blocker_cleared(self, &dh);
        }
    }
}

pub fn update_primary_scanout_output(
    space: &Space<WindowElement>,
    output: &Output,
    dnd_icon: &Option<DndIcon>,
    cursor_status: &CursorImageStatus,
    render_element_states: &RenderElementStates,
) {
    space.elements().for_each(|window| {
        window.with_surfaces(|surface, states| {
            update_surface_primary_scanout_output(
                surface,
                output,
                states,
                None,
                render_element_states,
                default_primary_scanout_output_compare,
            );
        });
    });
    let map = smithay::desktop::layer_map_for_output(output);
    for layer_surface in map.layers() {
        layer_surface.with_surfaces(|surface, states| {
            update_surface_primary_scanout_output(
                surface,
                output,
                states,
                None,
                render_element_states,
                default_primary_scanout_output_compare,
            );
        });
    }

    if let CursorImageStatus::Surface(surface) = cursor_status {
        with_surfaces_surface_tree(surface, |surface, states| {
            update_surface_primary_scanout_output(
                surface,
                output,
                states,
                None,
                render_element_states,
                default_primary_scanout_output_compare,
            );
        });
    }

    if let Some(surface) = dnd_icon.as_ref().map(|icon| &icon.surface) {
        with_surfaces_surface_tree(surface, |surface, states| {
            update_surface_primary_scanout_output(
                surface,
                output,
                states,
                None,
                render_element_states,
                default_primary_scanout_output_compare,
            );
        });
    }
}

#[derive(Debug, Clone)]
pub struct SurfaceDmabufFeedback {
    pub render_feedback: DmabufFeedback,
    pub scanout_feedback: DmabufFeedback,
}

#[profiling::function]
pub fn take_presentation_feedback(
    output: &Output,
    space: &Space<WindowElement>,
    render_element_states: &RenderElementStates,
) -> OutputPresentationFeedback {
    let mut output_presentation_feedback = OutputPresentationFeedback::new(output);

    space.elements().for_each(|window| {
        if space.outputs_for_element(window).contains(output) {
            window.take_presentation_feedback(
                &mut output_presentation_feedback,
                surface_primary_scanout_output,
                |surface, _| {
                    surface_presentation_feedback_flags_from_states(surface, None, render_element_states)
                },
            );
        }
    });
    let map = smithay::desktop::layer_map_for_output(output);
    for layer_surface in map.layers() {
        layer_surface.take_presentation_feedback(
            &mut output_presentation_feedback,
            surface_primary_scanout_output,
            |surface, _| {
                surface_presentation_feedback_flags_from_states(surface, None, render_element_states)
            },
        );
    }

    output_presentation_feedback
}

pub trait Backend {
    const HAS_RELATIVE_MOTION: bool = false;
    const HAS_GESTURES: bool = false;
    fn seat_name(&self) -> String;
    fn reset_buffers(&mut self, output: &Output);
    fn early_import(&mut self, surface: &WlSurface);
    fn update_led_state(&mut self, led_state: LedState);

    /// Apply the desktop's pointer settings to every device this backend owns.
    ///
    /// The windowed backends borrow the host's pointer and have nothing to
    /// configure, so the default is deliberately empty.
    fn apply_input_settings(&mut self, _input: &crate::settings::Input) {}

    /// Put one display at the mode the settings app asked for, written
    /// `WxH@Hz`.
    ///
    /// Only a DRM backend can change a real display's mode; the windowed
    /// backends borrow the host's screens and answer that they cannot.
    fn set_display_mode(&mut self, _output: &str, _mode: &str) -> Result<(), String> {
        Err("Display modes can only be changed on a DRM session.".to_string())
    }

    /// Make one display the first in the layout.
    fn set_primary_display(&mut self, _output: &str) {}

    /// Render a scaled-down preview of `window` for the panel, fitted inside
    /// `max`. Returns the size it was rendered at — the fit rather than `max`,
    /// which depends on the window's aspect ratio — along with tightly packed
    /// R, G, B, A rows.
    ///
    /// Defaults to "no preview": a backend that cannot spare a renderer just
    /// leaves the panel showing whatever it last had.
    fn panel_thumbnail(
        &mut self,
        _window: &WindowElement,
        _max: smithay::utils::Size<i32, smithay::utils::Buffer>,
    ) -> Option<(smithay::utils::Size<i32, smithay::utils::Buffer>, Vec<u8>)> {
        None
    }
}

/// How far a pointer must travel before its movement counts as using the
/// machine, in logical pixels. A key press, a click, a touch: any of those
/// counts straight away; only a mouse that has not actually moved is skipped.
pub const WAKE_MOTION_PIXELS: f64 = 10.0;

impl<BackendData: Backend> AnvilState<BackendData> {
    /// Remember an input, and bring a blanked screen back.
    ///
    /// Called for every input event: this is the only clock the idle timers
    /// read, and waking is the other half of the screensaver's bargain.
    pub fn note_input(&mut self, now: Instant) {
        self.last_activity = now;
        self.motion_since_activity = 0.0;
        if let Some(screensaver) = self.screensaver.as_mut() {
            if screensaver.is_on() {
                info!("input woke the blanked screen");
            }
            screensaver.wake(now);
        }
        self.idle_suspended = false;
    }

    /// Record pointer movement, and whether it has become using the machine.
    ///
    /// The movement accumulates rather than measuring one event: a hand that
    /// drifts a pixel at a time is still a hand on the mouse once it has
    /// wandered far enough.
    pub fn count_motion(&mut self, moved: f64) -> bool {
        self.motion_since_activity += moved.abs();
        if self.motion_since_activity < WAKE_MOTION_PIXELS {
            return false;
        }
        self.motion_since_activity = 0.0;
        true
    }

    /// The screensaver and the idle suspend, once per frame.
    ///
    /// The compositor renders on every vblank, so this clock runs whether or
    /// not anything on screen is moving.
    pub fn tick_idle(&mut self, now: Instant) {
        if self
            .screensaver
            .as_ref()
            .is_some_and(|screensaver| screensaver.gone(now))
        {
            self.screensaver = None;
        }

        if self.blackout.is_some() {
            // The session is ending; the idle timers have nothing to say to a
            // screen that is already going away for good.
            return;
        }
        // Reap a finished suspend whether or not anything else is happening.
        if let Some(child) = self.suspend_child.as_mut() {
            match child.try_wait() {
                Ok(Some(_)) | Err(_) => self.suspend_child = None,
                Ok(None) => {}
            }
        }
        // Three ways a player can say it is playing, all of them real signals
        // rather than an inference from a busy window: the freedesktop
        // screensaver interface (Firefox, Chromium), a Wayland idle inhibitor
        // (mpv, most native players), or MPRIS. While one is active the screen
        // is being watched, so this counts as activity rather than merely
        // suppressing the blank: the idle clock has to start again when the
        // video ends, not run from the last key or click.
        let inhibited = self.screensaver_inhibits.active();
        let media = self.idle_inhibitors > 0
            || inhibited > 0
            || self.media_playing.load(std::sync::atomic::Ordering::SeqCst);
        if media != self.media_seen {
            self.media_seen = media;
            info!(
                playing = media,
                inhibitors = self.idle_inhibitors,
                screensaver_inhibitors = inhibited,
                "media activity changed"
            );
        }
        if media {
            self.last_activity = now;
            self.idle_suspended = false;
            if let Some(screensaver) = self.screensaver.as_mut() {
                if screensaver.is_on() {
                    info!("media is playing; the screen stays on");
                }
                screensaver.wake(now);
            }
            return;
        }
        let idle = now.duration_since(self.last_activity);
        if self.screensaver_minutes > 0
            && self.screensaver.is_none()
            && idle >= Duration::from_secs(u64::from(self.screensaver_minutes) * 60)
        {
            info!(
                minutes = self.screensaver_minutes,
                "the screen is blanking after the idle stretch"
            );
            self.screensaver = Some(crate::dim::Screensaver::start(now));
        }
        if self.suspend_minutes > 0
            && !self.idle_suspended
            && idle >= Duration::from_secs(u64::from(self.suspend_minutes) * 60)
        {
            self.idle_suspended = true;
            info!(
                minutes = self.suspend_minutes,
                "suspending after the idle stretch"
            );
            // logind lets an active local session suspend itself; the answer
            // is not waited on, because the machine going to sleep is not
            // something this loop has to hold up.
            match std::process::Command::new("systemctl").arg("suspend").spawn() {
                Ok(child) => self.suspend_child = Some(child),
                Err(err) => {
                    warn!(%err, "could not ask for the machine to suspend");
                }
            }
        }
    }

    /// What the displays look like, for the settings app.
    pub fn refresh_display_summary(&mut self) {
        let summary = crate::output::display_summary(&self.space);
        if let Ok(mut current) = self.displays_summary.lock() {
            *current = summary;
        }
    }

    /// Put one display at the mode the settings app asked for.
    #[cfg(not(feature = "udev"))]
    pub fn set_display_mode(&mut self, _output: &str, _mode: &str) -> Result<(), String> {
        Err("Display modes are only available on a DRM session.".to_string())
    }

    /// Make one display the first in the layout.
    #[cfg(not(feature = "udev"))]
    pub fn set_primary_display(&mut self, _output: &str) {}
}
