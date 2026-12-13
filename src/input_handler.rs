use std::{
    cell::Cell,
    convert::TryInto,
    rc::Rc,
    sync::atomic::Ordering,
    time::Instant,
};

use crate::{AnvilState, focus::{KeyboardFocusTarget, PointerFocusTarget}, shell::{FullscreenSurface, WindowElement, output_for_window, ssd::{BTN_LEFT, resize_cursor}}, state::WindowSwitcher};

#[cfg(feature = "udev")]
use crate::udev::UdevData;
#[cfg(feature = "udev")]
use smithay::{backend::renderer::DebugFlags, input::tablet};

use smithay::{
    backend::input::{
        self, Axis, AxisSource, Device, DeviceCapability, Event, InputBackend, InputEvent, InputTime,
        KeyState, KeyboardKeyEvent, PointerAxisEvent, PointerButtonEvent, PointerMotionEvent,
        TouchEvent,
    },
    desktop::{WindowSurfaceType, layer_map_for_output, space::SpaceElement},
    input::{
        keyboard::{FilterResult, Keysym, ModifiersState, keysyms as xkb},
        pointer::{AxisFrame, ButtonEvent, CursorIcon, CursorImageStatus, MotionEvent},
        tablet::{TabletDescriptor, TabletSeatTrait},
        touch::{DownEvent, UpEvent},
    },
    output::Scale,
    reexports::{
        wayland_protocols::xdg::decoration::zv1::server::zxdg_toplevel_decoration_v1,
        wayland_server::protocol::wl_pointer,
    },
    utils::{Logical, Point, SERIAL_COUNTER as SCOUNTER, Serial, Transform},
    wayland::{
        input_method::InputMethodSeat,
        keyboard_shortcuts_inhibit::KeyboardShortcutsInhibitorSeat,
        shell::wlr_layer::{KeyboardInteractivity, Layer as WlrLayer},
    },
};

use smithay::backend::input::AbsolutePositionEvent;

#[cfg(any(feature = "winit", feature = "x11"))]
use smithay::output::Output;
use tracing::{debug, info};

/// The next stop in a window switcher.
///
/// Four windows and the first selected: forward takes 0 → 1 → 2 → 3 → 0, and
/// backwards 0 → 3 → 2 → 1 → 0. `count` is never zero here; the caller has
/// already refused a switcher with nothing to switch to.
fn step_index(index: usize, count: usize, backwards: bool) -> usize {
    if backwards {
        (index + count - 1) % count
    } else {
        (index + 1) % count
    }
}

/// Whether a named cursor is one of the resize arrows.
fn is_resize_icon(icon: CursorIcon) -> bool {
    matches!(
        icon,
        CursorIcon::WResize
            | CursorIcon::EResize
            | CursorIcon::NResize
            | CursorIcon::SResize
            | CursorIcon::NwResize
            | CursorIcon::NeResize
            | CursorIcon::SwResize
            | CursorIcon::SeResize
    )
}

use crate::state::Backend;
#[cfg(feature = "udev")]
use smithay::{
    backend::{
        input::{
            GestureBeginEvent, GestureEndEvent, GesturePinchUpdateEvent as _, GestureSwipeUpdateEvent as _,
            ProximityState, TabletToolButtonEvent, TabletToolEvent,
            TabletToolProximityEvent, TabletToolTipEvent, TabletToolTipState,
        },
        session::Session,
    },
    input::pointer::{
        GestureHoldBeginEvent, GestureHoldEndEvent, GesturePinchBeginEvent, GesturePinchEndEvent,
        GesturePinchUpdateEvent, GestureSwipeBeginEvent, GestureSwipeEndEvent, GestureSwipeUpdateEvent,
        RelativeMotionEvent,
    },
    reexports::wayland_server::DisplayHandle,
    wayland::{
        pointer_constraints::{PointerConstraint, with_pointer_constraint},
        seat::WaylandFocus,
    },
};

impl<BackendData: Backend> AnvilState<BackendData> {
    // Allow in this method because of existing usage
    #[allow(clippy::uninlined_format_args)]
    fn process_common_key_action(&mut self, action: KeyAction) {
        match action {
            KeyAction::None => (),

            KeyAction::Quit => {
                info!("Quitting.");
                self.running.store(false, Ordering::SeqCst);
            }

            KeyAction::OpenMenu => {
                // The panel owns the app menu, so this is a message rather than
                // something the compositor draws.
                if let Some(panel) = self.panel_ipc.as_mut() {
                    panel.open_menu();
                }
            }

            KeyAction::TogglePreview => {
                self.show_window_preview = !self.show_window_preview;
            }

            KeyAction::ToggleDecorations => {
                for element in self.space.elements() {
                    // A closing ghost has no live toplevel to reconfigure.
                    if element.is_ghosting() {
                        continue;
                    }
                    #[allow(irrefutable_let_patterns)]
                    if let Some(toplevel) = element.0.toplevel() {
                        let mode_changed = toplevel.with_pending_state(|state| {
                            if let Some(current_mode) = state.decoration_mode {
                                let new_mode =
                                    if current_mode == zxdg_toplevel_decoration_v1::Mode::ClientSide {
                                        zxdg_toplevel_decoration_v1::Mode::ServerSide
                                    } else {
                                        zxdg_toplevel_decoration_v1::Mode::ClientSide
                                    };
                                state.decoration_mode = Some(new_mode);
                                true
                            } else {
                                false
                            }
                        });

                        if mode_changed && toplevel.is_initial_configure_sent() {
                            toplevel.send_pending_configure();
                        }
                    }
                }
            }

            KeyAction::Minimize => {
                let focus = self
                    .seat
                    .get_keyboard()
                    .and_then(|keyboard| keyboard.current_focus());
                if let Some(KeyboardFocusTarget::Window(w)) = focus {
                    self.minimize_request(WindowElement(w));
                }
            }

            KeyAction::RestoreWindow => {
                self.restore_last_minimized();
            }

            KeyAction::CycleWindows { backwards } => {
                self.cycle_window(backwards);
            }

            KeyAction::FinishSwitcher => {
                self.finish_switcher();
            }

            KeyAction::CancelSwitcher => {
                self.cancel_switcher();
            }

            _ => unreachable!(
                "Common key action handler encountered backend specific action {:?}",
                action
            ),
        }
    }

    /// Step through the open windows, most recently focused first.
    ///
    /// The list is taken when the stepping starts and kept while Alt is held:
    /// built fresh on every Tab, the raise that follows each step would make the
    /// second one go straight back to the window it just left. Letting Alt go
    /// (`KeyAction::FinishSwitcher`) focuses the highlighted one and drops the
    /// list.
    fn cycle_window(&mut self, backwards: bool) {
        let mut switcher = match self.switcher.take() {
            Some(switcher) => switcher,
            None => {
                let mut windows: Vec<WindowElement> = self
                    .space
                    .elements()
                    .rev()
                    .filter(|window| !window.is_ghosting() && !crate::shell::is_panel_window(window))
                    .cloned()
                    .collect();
                // Minimized windows are open too; they are just not in the
                // z-order, so they go after it, most recently put away first.
                windows.extend(
                    self.minimized
                        .iter()
                        .rev()
                        .map(|(window, _)| window.clone())
                        .filter(|window| !window.is_ghosting()),
                );
                if windows.len() < 2 {
                    return;
                }
                // The first press is the question, not the answer: the window
                // that already has the focus is the one highlighted. Pressing
                // again is what steps to another one.
                let switcher = WindowSwitcher { windows, index: 0 };
                self.show_switcher(&switcher);
                self.switcher = Some(switcher);
                return;
            }
        };

        // A window can close while Alt is still down; one that has gone is not
        // somewhere the next Tab can land.
        let open: Vec<WindowElement> = self
            .space
            .elements()
            .cloned()
            .chain(self.minimized.iter().map(|(window, _)| window.clone()))
            .collect();
        switcher
            .windows
            .retain(|window| open.contains(window) && !window.is_ghosting());
        let count = switcher.windows.len();
        if count < 2 {
            self.hide_switcher();
            return;
        }

        switcher.index = step_index(switcher.index, count, backwards);
        self.show_switcher(&switcher);
        self.switcher = Some(switcher);
    }

    /// Focus the window the switcher is on, and take the cards down.
    fn finish_switcher(&mut self) {
        let Some(switcher) = self.switcher.take() else {
            return;
        };
        self.hide_switcher();
        let Some(target) = switcher.windows.get(switcher.index).cloned() else {
            return;
        };
        // It may have closed while Alt was down.
        let alive = !target.is_ghosting()
            && (self.space.elements().any(|window| window == &target)
                || self.minimized.iter().any(|(window, _)| window == &target));
        if !alive {
            return;
        }
        // A minimized window is still open; choosing it is asking for it back.
        if self.minimized.iter().any(|(window, _)| window == &target) {
            self.unminimize_request(target.clone());
        }
        self.focus_window(&target);
    }

    /// Put the switcher away without changing the focus. Escape means "the
    /// question was a mistake", so the window that had the focus keeps it.
    fn cancel_switcher(&mut self) {
        if self.switcher.take().is_some() {
            self.hide_switcher();
        }
    }

    /// Show the panel the cards, or update which one is highlighted.
    ///
    /// The compositor owns the order (it is the z-order, and the panel has no
    /// idea what that is), so the whole list goes with every step: each window's
    /// id and shape, which is all the panel needs to draw its card.
    fn show_switcher(&mut self, switcher: &WindowSwitcher) {
        let selected = switcher
            .windows
            .get(switcher.index)
            .map(|window| self.panel_id(window))
            .unwrap_or(0);
        // The screen the question is asked on is the one the window that had the
        // focus is on, not whichever one the cards would land on by default.
        let (x, y, width, height) = switcher
            .windows
            .first()
            .cloned()
            .and_then(|window| output_for_window(&self.space, &window))
            .or_else(|| self.space.outputs().next().cloned())
            .and_then(|output| self.space.output_geometry(&output))
            .map(|geometry| {
                (
                    geometry.loc.x,
                    geometry.loc.y,
                    geometry.size.w,
                    geometry.size.h,
                )
            })
            .unwrap_or((0, 0, 0, 0));
        let mut message = format!("switch\t{x}\t{y}\t{width}\t{height}\t{selected}");
        for window in &switcher.windows {
            let id = self.panel_id(window);
            // The decorated size is the shape of the picture the card will get;
            // without it the panel could only draw boxes of one size.
            let size = window.geometry().size;
            message.push_str(&format!("\t{id}\t{}\t{}", size.w, size.h));
        }
        if let Some(panel) = self.panel_ipc.as_mut() {
            panel.send_message(&message);
        }
    }

    pub(crate) fn hide_switcher(&mut self) {
        if let Some(panel) = self.panel_ipc.as_mut() {
            panel.send_message("switch_end");
        }
    }

    /// Take a window out of the switcher because it has been closed from the
    /// cards, without leaving the grid.
    ///
    /// Closing a window from the cards is closing one window, not choosing
    /// where to go: the grid stays, minus that card. Fewer than two windows is
    /// no longer a choice, and the cards go.
    fn drop_from_switcher(&mut self, gone: &[WindowElement]) {
        let Some(mut switcher) = self.switcher.take() else {
            return;
        };
        let selected = switcher
            .windows
            .get(switcher.index)
            .and_then(|window| window.with_state(|state| state.panel_id));
        switcher
            .windows
            .retain(|window| !gone.contains(window) && !window.is_ghosting());
        if switcher.windows.len() < 2 {
            self.hide_switcher();
            return;
        }
        // Keep the highlight on the window it was on, where that one is still
        // there; otherwise the same place in the shorter list.
        switcher.index = selected
            .and_then(|id| {
                switcher
                    .windows
                    .iter()
                    .position(|window| window.with_state(|state| state.panel_id) == Some(id))
            })
            .unwrap_or_else(|| switcher.index.min(switcher.windows.len() - 1));
        self.show_switcher(&switcher);
        self.switcher = Some(switcher);
    }

    /// Finish the switcher once Alt is no longer held.
    ///
    /// The key release is what normally does this, but it is the one event that
    /// can go somewhere else -- a layer surface that took the keyboard, a
    /// shortcut inhibitor, a client with a grab -- and a grid that stays on
    /// screen after the key that asked for it has gone is worse than one that
    /// closes a frame late. The keyboard's own modifier state is the truth, and
    /// it is cheaper to ask every frame than to trust one event.
    pub fn tick_switcher(&mut self) {
        let Some(switcher) = self.switcher.as_ref() else {
            return;
        };
        let alt = self
            .seat
            .get_keyboard()
            .map(|keyboard| keyboard.modifier_state().alt)
            .unwrap_or(false);
        if !alt {
            self.finish_switcher();
            return;
        }
        // A window closed while the cards were up -- from its own close
        // square, from its client, from anywhere -- is no longer a place to go.
        let alive: Vec<WindowElement> = self
            .space
            .elements()
            .cloned()
            .chain(self.minimized.iter().map(|(window, _)| window.clone()))
            .collect();
        let gone: Vec<WindowElement> = switcher
            .windows
            .iter()
            .filter(|window| !alive.contains(window) || window.is_ghosting())
            .cloned()
            .collect();
        if gone.is_empty() {
            return;
        }
        self.drop_from_switcher(&gone);
    }

    fn keyboard_key_to_action<B: InputBackend>(&mut self, evt: B::KeyboardKeyEvent) -> KeyAction {
        let keycode = evt.key_code();
        let state = evt.state();
        debug!(?keycode, ?state, "key");
        let serial = SCOUNTER.next_serial();
        let time = Event::time(&evt);
        let mut suppressed_keys = self.suppressed_keys.clone();
        let keyboard = self.seat.get_keyboard().unwrap();

        // The lock screen owns the keyboard while it is up: no compositor
        // shortcut (switcher, workspace change, close, terminal...) may take
        // the session out from under it. Keys go straight to it.
        if self.is_locked() {
            keyboard.input::<(), _>(self, keycode, state, serial, time, |_, _, _| {
                FilterResult::Forward
            });
            return KeyAction::None;
        }

        for layer in self.layer_shell_state.layer_surfaces().rev() {
            let exclusive = layer.with_cached_state(|data| {
                data.keyboard_interactivity == KeyboardInteractivity::Exclusive
                    && (data.layer == WlrLayer::Top || data.layer == WlrLayer::Overlay)
            });
            if exclusive {
                let surface = self.space.outputs().find_map(|o| {
                    let map = layer_map_for_output(o);
                    map.layers().find(|l| l.layer_surface() == &layer).cloned()
                });
                if let Some(surface) = surface {
                    keyboard.set_focus(self, Some(surface.into()), serial);
                    keyboard.input::<(), _>(self, keycode, state, serial, time, |_, _, _| {
                        FilterResult::Forward
                    });
                    return KeyAction::None;
                };
            }
        }

        let inhibited = self
            .space
            .element_under(self.pointer.current_location())
            .and_then(|(window, _)| {
                let surface = window.wl_surface()?;
                self.seat.keyboard_shortcuts_inhibitor_for_surface(&surface)
            })
            .map(|inhibitor| inhibitor.is_active())
            .unwrap_or(false);

        // The Super key's own state, shared with the closure below: the closure
        // cannot borrow the state it is delivering the key to.
        let super_key = self.super_key.clone();
        // Alt is not suppressed -- a client that uses it, and Alt+click or a
        // drag, must still see it -- so letting it go is only *observed* here.
        // The action still finishes the switcher.
        let alt_released = Rc::new(Cell::new(false));
        // Escape cancels the switcher rather than being delivered to the window
        // the switcher is over.
        let switching = self.switcher.is_some();
        let action = keyboard
            .input(self, keycode, state, serial, time, |_, modifiers, handle| {
                let keysym = handle.modified_sym();
                // The raw symbol is the one to ask about for a modifier key:
                // `modified_sym` is what the key means with the modifiers held
                // down, and a modifier key is its own symbol either way.
                let is_super = handle.raw_syms().iter().any(|sym| {
                    matches!(sym.raw(), xkb::KEY_Super_L | xkb::KEY_Super_R)
                });
                let is_alt = handle
                    .raw_syms()
                    .iter()
                    .any(|sym| matches!(sym.raw(), xkb::KEY_Alt_L | xkb::KEY_Alt_R));

                debug!(
                    ?state,
                    mods = ?modifiers,
                    keysym = ::xkbcommon::xkb::keysym_get_name(keysym),
                    "keysym"
                );

                // If the key is pressed and triggered a action
                // we will not forward the key to the client.
                // Additionally add the key to the suppressed keys
                // so that we can decide on a release if the key
                // should be forwarded to the client or not.
                if let KeyState::Pressed = state {
                    if !inhibited {
                        if is_super {
                            // The Super key on its own opens the app menu, and
                            // the Super key with another key is that key's
                            // shortcut. Which of the two this is cannot be known
                            // while the key is down -- the other key may be a
                            // moment away -- so nothing is opened here: the key
                            // is only held, and the release decides.
                            //
                            // Suppressed, so the release is not handed to the
                            // window underneath either.
                            suppressed_keys.push(keysym);
                            let mut held = super_key.get();
                            held.down = true;
                            held.combined = false;
                            super_key.set(held);
                            return FilterResult::Intercept(KeyAction::None);
                        }
                        // Another key while the Super key is down: a
                        // combination, and a combination is not a tap.
                        if super_key.get().down {
                            let mut held = super_key.get();
                            held.combined = true;
                            super_key.set(held);
                        }
                        if switching && keysym == Keysym::Escape {
                            // The switcher is a question; Escape is the answer
                            // that changes nothing.
                            suppressed_keys.push(keysym);
                            return FilterResult::Intercept(KeyAction::CancelSwitcher);
                        }
                        let action = process_keyboard_shortcut(*modifiers, keysym);

                        if action.is_some() {
                            suppressed_keys.push(keysym);
                        }

                        action
                            .map(FilterResult::Intercept)
                            .unwrap_or(FilterResult::Forward)
                    } else {
                        FilterResult::Forward
                    }
                } else {
                    if is_alt {
                        alt_released.set(true);
                    }
                    // Match the raw symbol too: releasing the modifier first
                    // changes what the key means (a Ctrl+C held key reads `C`
                    // on the way down and `c` on the way up), and matching
                    // only the modified form leaks the entry and forwards a
                    // release that was meant to be swallowed.
                    let raw_match = |k: &Keysym| {
                        handle.raw_syms().iter().any(|sym| k.raw() == sym.raw())
                    };
                    let suppressed =
                        suppressed_keys.contains(&keysym) || suppressed_keys.iter().any(raw_match);
                    if suppressed {
                        suppressed_keys.retain(|k| *k != keysym && !raw_match(k));
                        if is_super {
                            // The Super key, let go. If nothing else joined it
                            // while it was down, it was a tap, and a tap opens the
                            // app menu.
                            let mut held = super_key.get();
                            let tap = held.down && !held.combined;
                            held.down = false;
                            held.combined = false;
                            super_key.set(held);
                            if tap {
                                return FilterResult::Intercept(KeyAction::OpenMenu);
                            }
                        }
                        FilterResult::Intercept(KeyAction::None)
                    } else {
                        FilterResult::Forward
                    }
                }
            })
            .unwrap_or(KeyAction::None);

        self.suppressed_keys = suppressed_keys;
        if alt_released.get() {
            return KeyAction::FinishSwitcher;
        }
        action
    }

    fn on_pointer_button<B: InputBackend>(&mut self, evt: B::PointerButtonEvent) {
        let serial = SCOUNTER.next_serial();
        let button = evt.button_code();

        let state = wl_pointer::ButtonState::from(evt.state());

        match state {
            wl_pointer::ButtonState::Pressed => {
                if !self.pointer_pressed.contains(&button) {
                    self.pointer_pressed.push(button);
                }
            }
            wl_pointer::ButtonState::Released => {
                self.pointer_pressed.retain(|pressed| *pressed != button);
                self.pointer_released_at = Some(self.pointer.current_location());
            }
            _ => {}
        }

        if wl_pointer::ButtonState::Pressed == state {
            let location = self.pointer.current_location();
            self.update_keyboard_focus(location, serial);


            // SSD resizing is compositor-owned, so resolve it straight from the
            // space hit test instead of relying on the client pointer focus.
            if button == BTN_LEFT {
                let resize = self.surface_under(location).and_then(|(target, focus_loc)| {
                    if let PointerFocusTarget::SSD(ssd) = target {
                        let relative = location - focus_loc;
                        let window = ssd.window();
                        window
                            .resize_edge_at(relative)
                            .map(|edges| (window, edges, relative))
                    } else {
                        None
                    }
                });
                if let Some((window, edges, relative)) = resize {
                    self.start_ssd_resize(window, edges, serial, button, relative);
                    return;
                }
            }

            // Focusing raises the clicked window, which can change what is under
            // the pointer while the pointer focus still points at whatever was
            // on top before. Re-evaluate it so the first click lands on the
            // window the user actually clicked.
            let under = self.surface_under(location);
            self.pointer.clone().motion(
                self,
                under,
                &MotionEvent {
                    location,
                    serial,
                    time: evt.time(),
                },
            );
        } else {
            // End any SSD drag regardless of which surface is under the pointer;
            // the release event may not hit the SSD decoration itself.
            self.end_ssd_drag();
        }
        let pointer = self.pointer.clone();
        pointer.button(
            self,
            &ButtonEvent {
                button,
                state: state.try_into().unwrap(),
                serial,
                time: evt.time(),
            },
        );
        pointer.frame(self);

        // An SSD resize pins the cursor to a resize arrow for the duration of
        // the drag. Recompute it on release so it updates immediately instead
        // of waiting for the next motion event.
        if wl_pointer::ButtonState::Released == state {
            self.refresh_cursor();
        }
    }

    /// Recompute the cursor shape from the current pointer position. Used after
    /// a compositor-owned drag ends.
    fn refresh_cursor(&mut self) {
        // Only the resize cursor pinned during an SSD drag needs clearing.
        // Leave client-provided cursors untouched when clicking on an app.
        if !matches!(
            &self.cursor_status,
            CursorImageStatus::Named(icon) if is_resize_icon(*icon)
        ) {
            return;
        }

        let location = self.pointer.current_location();
        let status = match self.surface_under(location) {
            Some((PointerFocusTarget::SSD(ssd), focus_loc)) => {
                let relative = location - focus_loc;
                CursorImageStatus::Named(
                    ssd.window()
                        .resize_edge_at(relative)
                        .map(resize_cursor)
                        .unwrap_or(CursorIcon::Default),
                )
            }
            _ => CursorImageStatus::default_named(),
        };
        if self.cursor_status != status {
            self.cursor_status = status;
        }
    }

    fn update_keyboard_focus(&mut self, location: Point<f64, Logical>, serial: Serial) {
        let keyboard = self.seat.get_keyboard().unwrap();
        let touch = self.seat.get_touch();
        let input_method = self.seat.input_method();
        // change the keyboard focus unless the pointer or keyboard is grabbed
        // We test for any matching surface type here but always use the root
        // (in case of a window the toplevel) surface for the focus.
        // So for example if a user clicks on a subsurface or popup the toplevel
        // will receive the keyboard focus. Directly assigning the focus to the
        // matching surface leads to issues with clients dismissing popups and
        // subsurface menus (for example firefox-wayland).
        // see here for a discussion about that issue:
        // https://gitlab.freedesktop.org/wayland/wayland/-/issues/294
        if !self.pointer.is_grabbed()
            && (!keyboard.is_grabbed() || input_method.keyboard_grabbed())
            && !touch.map(|touch| touch.is_grabbed()).unwrap_or(false)
        {
            let output = self.space.output_under(location).next().cloned();
            if let Some(output) = output.as_ref() {
                let Some(output_geo) = self.space.output_geometry(output) else {
                    return;
                };
                if let Some(window) = output
                    .user_data()
                    .get::<FullscreenSurface>()
                    .and_then(|f| f.get())
                {
                    if let Some((_, _)) =
                        window.surface_under(location - output_geo.loc.to_f64(), WindowSurfaceType::ALL)
                    {
                        // Focusing raises it like any other window: the
                        // fullscreen surface sits at the front already, so the
                        // raise costs nothing, and no site focuses without
                        // raising.
                        self.focus_window(&window);
                        return;
                    }
                }

                let layers = layer_map_for_output(output);
                // A press that lands on a top-layer strip that does not ask for
                // keyboard focus — the panel — leaves the keyboard focus exactly
                // where it is. Clearing it here (the empty-space path below) made
                // every press on the panel change a window's state, and every
                // state change a snapshot: the square under the press was being
                // re-listed mid-gesture, and the click needed a second press to
                // land. Desktops do not unfocus your terminal because you
                // clicked the taskbar.
                if let Some(layer) = layers
                    .layer_under(WlrLayer::Overlay, location - output_geo.loc.to_f64())
                    .or_else(|| {
                        layers.layer_under(WlrLayer::Top, location - output_geo.loc.to_f64())
                    })
                    .filter(|layer| !layer.can_receive_keyboard_focus())
                {
                    if layer
                        .surface_under(
                            location - output_geo.loc.to_f64()
                                - layers.layer_geometry(layer).unwrap().loc.to_f64(),
                            WindowSurfaceType::ALL,
                        )
                        .is_some()
                    {
                        return;
                    }
                }
                if let Some(layer) = layers
                    .layer_under(WlrLayer::Overlay, location - output_geo.loc.to_f64())
                    .or_else(|| layers.layer_under(WlrLayer::Top, location - output_geo.loc.to_f64()))
                {
                    if layer.can_receive_keyboard_focus() {
                        if let Some((_, _)) = layer.surface_under(
                            location
                                - output_geo.loc.to_f64()
                                - layers.layer_geometry(layer).unwrap().loc.to_f64(),
                            WindowSurfaceType::ALL,
                        ) {
                            keyboard.set_focus(self, Some(layer.clone().into()), serial);
                            return;
                        }
                    }
                }
            }

            if self.dim.active(Instant::now()) {
                // The question holds the keyboard as well as the screen. A
                // press on another output must not take it away, and there is
                // no window there to give it to; falling through to the empty
                // space path would clear it and leave the question unable to
                // answer Escape.
                return;
            }

            if self.is_locked() {
                // The keyboard belongs to the lock screen and nothing else may
                // take it; the press itself already went to the lock through
                // the pointer focus.
                let lock = self
                    .space
                    .elements()
                    .rev()
                    .find(|element| crate::shell::is_lock_window(element))
                    .cloned();
                if let Some(window) = lock {
                    keyboard.set_focus(self, Some(window.into()), serial);
                }
                return;
            }

            if let Some((window, _)) = self.space.element_under(location).map(|(w, p)| (w.clone(), p)) {
                // A press on the panel is a press on the taskbar: it does not
                // move the keyboard's attention off the window you were typing
                // in. (When the panel wants the keyboard it asks for it, and
                // keeps it until it lets go.)
                if crate::shell::is_panel_window(&window) {
                    return;
                }
                self.space.raise_element(&window, true);
                #[cfg(feature = "xwayland")]
                if let Some(surface) = window.0.x11_surface()
                    && let Some(xwm) = self.xwm.as_mut()
                {
                    let _ = xwm.raise_window(surface);
                }
                keyboard.set_focus(self, Some(window.into()), serial);
                // A click focuses and raises the window, but the panel is
                // furniture: it must not end up underneath what was clicked.
                self.keep_panel_on_top();
                return;
            }

            if let Some(output) = output.as_ref() {
                let Some(output_geo) = self.space.output_geometry(output) else {
                    keyboard.set_focus(self, None, serial);
                    return;
                };
                let layers = layer_map_for_output(output);
                if let Some(layer) = layers
                    .layer_under(WlrLayer::Bottom, location - output_geo.loc.to_f64())
                    .or_else(|| layers.layer_under(WlrLayer::Background, location - output_geo.loc.to_f64()))
                {
                    if layer.can_receive_keyboard_focus() {
                        if let Some((_, _)) = layer.surface_under(
                            location
                                - output_geo.loc.to_f64()
                                - layers.layer_geometry(layer).unwrap().loc.to_f64(),
                            WindowSurfaceType::ALL,
                        ) {
                            keyboard.set_focus(self, Some(layer.clone().into()), serial);
                            return;
                        }
                    }
                }
            };
            // Clicked on empty space: clear keyboard focus so the previously
            // focused client doesn't keep receiving keys.
            keyboard.set_focus(self, None, serial);
        }
    }

    pub fn surface_under(
        &self,
        pos: Point<f64, Logical>,
    ) -> Option<(PointerFocusTarget, Point<f64, Logical>)> {
        let output = self.space.outputs().find(|o| {
            let geometry = self.space.output_geometry(o).unwrap();
            geometry.contains(pos.to_i32_round())
        })?;
        let output_geo = self.space.output_geometry(output).unwrap();
        let layers = layer_map_for_output(output);

        // While the session is locked, the lock screen is the only thing the
        // pointer can reach. The lock is drawn in front of the panel, so this
        // is the same rule the picture follows: a click on the bar while
        // locked must not open a menu, and a click on a window behind the
        // plate must not reach it either.
        if self.is_locked() {
            let lock = self
                .space
                .elements()
                .rev()
                .find(|element| crate::shell::is_lock_window(element))
                .cloned();
            return lock.and_then(|window| {
                let location = self.space.element_location(&window)?;
                window
                    .surface_under(pos - location.to_f64(), WindowSurfaceType::ALL)
                    .map(|(surface, surface_loc)| {
                        (
                            PointerFocusTarget::from(surface),
                            (surface_loc + location).to_f64(),
                        )
                    })
            });
        }

        // While the question is up, the only thing the pointer can reach is the
        // panel: the question's own fullscreen shield on the output it was
        // asked on, and nothing at all on the others. The dim covers every
        // output but is not a surface; without this, a click on a monitor with
        // no panel on it went to the window the dim was hiding.
        if self.dim.active(Instant::now()) {
            let layer_hit = layers
                .layer_under(WlrLayer::Overlay, pos - output_geo.loc.to_f64())
                .or_else(|| layers.layer_under(WlrLayer::Top, pos - output_geo.loc.to_f64()))
                .and_then(|layer| {
                    let layer_loc = layers.layer_geometry(layer)?.loc;
                    layer
                        .surface_under(
                            pos - output_geo.loc.to_f64() - layer_loc.to_f64(),
                            WindowSurfaceType::ALL,
                        )
                        .map(|(surface, loc)| {
                            (
                                PointerFocusTarget::from(surface),
                                loc + layer_loc + output_geo.loc,
                            )
                        })
                });
            if let Some((surface, loc)) = layer_hit {
                return Some((surface, loc.to_f64()));
            }
            // The panel is no longer a layer-shell client: its question is
            // drawn in the panel's own window, which is an ordinary toplevel.
            // It is as reachable through the dim as the layer surface it
            // replaced; every other window stays untouchable.
            let panel_hit = self
                .space
                .element_under(pos)
                .filter(|(window, _)| crate::shell::is_panel_window(window))
                .and_then(|(window, location)| {
                    window
                        .surface_under(pos - location.to_f64(), WindowSurfaceType::ALL)
                        .map(|(surface, surface_loc)| (surface, surface_loc + location))
                });
            return panel_hit.map(|(surface, loc)| (surface, loc.to_f64()));
        }

        // The order here is the contract with the panel: a fullscreen window, then the
        // `Overlay` and `Top` layers, then the windows, then `Bottom` and `Background`.
        // The panel's menus are `Top` and the shield behind them is `Top` as well, so that
        // a click meant for neither lands on the shield rather than on the window under it;
        // moving the shield back to `Bottom` — where layer-shell's own documentation puts
        // "below the windows" — hands those clicks to the window again.
        let mut under = None;
        if let Some((surface, loc)) = output
            .user_data()
            .get::<FullscreenSurface>()
            .and_then(|f| f.get())
            .and_then(|w| w.surface_under(pos - output_geo.loc.to_f64(), WindowSurfaceType::ALL))
        {
            under = Some((surface, loc + output_geo.loc));
        } else if let Some(focus) = layers
            .layer_under(WlrLayer::Overlay, pos - output_geo.loc.to_f64())
            .or_else(|| layers.layer_under(WlrLayer::Top, pos - output_geo.loc.to_f64()))
            .and_then(|layer| {
                let layer_loc = layers.layer_geometry(layer).unwrap().loc;
                layer
                    .surface_under(
                        pos - output_geo.loc.to_f64() - layer_loc.to_f64(),
                        WindowSurfaceType::ALL,
                    )
                    .map(|(surface, loc)| {
                        (
                            PointerFocusTarget::from(surface),
                            loc + layer_loc + output_geo.loc,
                        )
                    })
            })
        {
            under = Some(focus)
        } else if let Some(focus) = self.space.element_under(pos).and_then(|(window, loc)| {
            window
                .surface_under(pos - loc.to_f64(), WindowSurfaceType::ALL)
                .map(|(surface, surf_loc)| (surface, surf_loc + loc))
        }) {
            under = Some(focus);
        } else if let Some(focus) = layers
            .layer_under(WlrLayer::Bottom, pos - output_geo.loc.to_f64())
            .or_else(|| layers.layer_under(WlrLayer::Background, pos - output_geo.loc.to_f64()))
            .and_then(|layer| {
                let layer_loc = layers.layer_geometry(layer).unwrap().loc;
                layer
                    .surface_under(
                        pos - output_geo.loc.to_f64() - layer_loc.to_f64(),
                        WindowSurfaceType::ALL,
                    )
                    .map(|(surface, loc)| {
                        (
                            PointerFocusTarget::from(surface),
                            loc + layer_loc + output_geo.loc,
                        )
                    })
            })
        {
            under = Some(focus)
        };
        under.map(|(s, l)| (s, l.to_f64()))
    }

    fn on_pointer_axis<B: InputBackend>(&mut self, evt: B::PointerAxisEvent) {
        let horizontal_amount = evt
            .amount(input::Axis::Horizontal)
            .unwrap_or_else(|| evt.amount_v120(input::Axis::Horizontal).unwrap_or(0.0) * 15.0 / 120.);
        let vertical_amount = evt
            .amount(input::Axis::Vertical)
            .unwrap_or_else(|| evt.amount_v120(input::Axis::Vertical).unwrap_or(0.0) * 15.0 / 120.);
        let horizontal_amount_discrete = evt.amount_v120(input::Axis::Horizontal);
        let vertical_amount_discrete = evt.amount_v120(input::Axis::Vertical);

        {
            let mut frame = AxisFrame::new(evt.time()).source(evt.source());
            if horizontal_amount != 0.0 {
                frame = frame.relative_direction(Axis::Horizontal, evt.relative_direction(Axis::Horizontal));
                frame = frame.value(Axis::Horizontal, horizontal_amount);
                if let Some(discrete) = horizontal_amount_discrete {
                    frame = frame.v120(Axis::Horizontal, discrete as i32);
                }
            }
            if vertical_amount != 0.0 {
                frame = frame.relative_direction(Axis::Vertical, evt.relative_direction(Axis::Vertical));
                frame = frame.value(Axis::Vertical, vertical_amount);
                if let Some(discrete) = vertical_amount_discrete {
                    frame = frame.v120(Axis::Vertical, discrete as i32);
                }
            }
            if evt.source() == AxisSource::Finger {
                if evt.amount(Axis::Horizontal) == Some(0.0) {
                    frame = frame.stop(Axis::Horizontal);
                }
                if evt.amount(Axis::Vertical) == Some(0.0) {
                    frame = frame.stop(Axis::Vertical);
                }
            }
            let pointer = self.pointer.clone();
            pointer.axis(self, frame);
            pointer.frame(self);
        }
    }

    fn touch_location_transformed<B: InputBackend, E: AbsolutePositionEvent<B>>(
        &self,
        evt: &E,
    ) -> Option<Point<f64, Logical>> {
        let output = self
            .space
            .outputs()
            .find(|output| output.name().starts_with("eDP"))
            .or_else(|| self.space.outputs().next());

        let output = output?;
        let output_geometry = self.space.output_geometry(output)?;

        let transform = output.current_transform();
        let size = transform.invert().transform_size(output_geometry.size);
        Some(
            transform.transform_point_in(evt.position_transformed(size), &size.to_f64())
                + output_geometry.loc.to_f64(),
        )
    }

    fn on_touch_down<B: InputBackend>(&mut self, evt: B::TouchDownEvent) {
        let Some(handle) = self.seat.get_touch() else {
            return;
        };

        let Some(touch_location) = self.touch_location_transformed(&evt) else {
            return;
        };

        let serial = SCOUNTER.next_serial();
        self.update_keyboard_focus(touch_location, serial);

        let under = self.surface_under(touch_location);
        handle.down(
            self,
            under,
            &DownEvent {
                slot: evt.slot(),
                location: touch_location,
                serial,
                time: evt.time(),
            },
        );
    }

    fn on_touch_up<B: InputBackend>(&mut self, evt: B::TouchUpEvent) {
        let Some(handle) = self.seat.get_touch() else {
            return;
        };
        // Touch release may land off the decoration; always end SSD drag.
        self.end_ssd_drag();
        let serial = SCOUNTER.next_serial();
        handle.up(
            self,
            &UpEvent {
                slot: evt.slot(),
                serial,
                time: evt.time(),
            },
        )
    }

    fn on_touch_motion<B: InputBackend>(&mut self, evt: B::TouchMotionEvent) {
        let Some(handle) = self.seat.get_touch() else {
            return;
        };
        let Some(touch_location) = self.touch_location_transformed(&evt) else {
            return;
        };

        self.update_ssd_drag_position(touch_location);

        let under = self.surface_under(touch_location);
        handle.motion(
            self,
            under,
            &smithay::input::touch::MotionEvent {
                slot: evt.slot(),
                location: touch_location,
                time: evt.time(),
            },
        );
    }

    fn on_touch_frame<B: InputBackend>(&mut self, _evt: B::TouchFrameEvent) {
        let Some(handle) = self.seat.get_touch() else {
            return;
        };
        handle.frame(self);
    }

    fn on_touch_cancel<B: InputBackend>(&mut self, _evt: B::TouchCancelEvent) {
        let Some(handle) = self.seat.get_touch() else {
            return;
        };
        handle.cancel(self);
    }

    fn on_device_added<B: InputBackend>(&mut self, device: B::Device) {
        let dh = &self.display_handle;
        if device.has_capability(DeviceCapability::TabletTool) {
            self.seat
                .tablet_seat()
                .add_wp_tablet(dh, &TabletDescriptor::from(&device));
        }
        if device.has_capability(DeviceCapability::Touch) && self.seat.get_touch().is_none() {
            self.seat.add_touch();
        }
    }

    fn on_device_removed<B: InputBackend>(&mut self, device: B::Device) {
        if device.has_capability(DeviceCapability::TabletTool) {
            let tablet_seat = self.seat.tablet_seat();

            tablet_seat.remove_tablet(&TabletDescriptor::from(&device));

            // If there are no tablets in seat we can remove all tools
            if tablet_seat.count_tablets() == 0 {
                tablet_seat.clear_tools();
            }
        }
    }

    /// Clamp a pointer position so it stays inside the compositor's outputs.
    fn clamp_coords(&self, pos: Point<f64, Logical>) -> Point<f64, Logical> {
        if self.space.outputs().next().is_none() {
            return pos;
        }

        let (pos_x, pos_y) = pos.into();
        let max_x = self.space.outputs().fold(0, |acc, o| {
            acc + self.space.output_geometry(o).map(|g| g.size.w).unwrap_or(0)
        });
        let clamped_x = pos_x.clamp(0.0, (max_x - 1).max(0) as f64);
        let max_y = self
            .space
            .outputs()
            .find(|o| {
                self.space
                    .output_geometry(o)
                    .is_some_and(|geo| geo.contains((clamped_x as i32, 0)))
            })
            .and_then(|o| self.space.output_geometry(o))
            .map(|g| g.size.h);

        if let Some(max_y) = max_y {
            let clamped_y = pos_y.clamp(0.0, (max_y - 1).max(0) as f64);
            (clamped_x, clamped_y).into()
        } else {
            (clamped_x, pos_y).into()
        }
    }
}

#[cfg(any(feature = "winit", feature = "x11"))]
impl<BackendData: Backend> AnvilState<BackendData> {
    pub fn process_input_event_windowed<B: InputBackend>(&mut self, event: InputEvent<B>, output_name: &str) {
        // The windowed backends (winit, X11) feed their events here, so the
        // idle clock and the screensaver wake live in this pre-dispatch too:
        // everything but a pointer that only drifts counts, and the pointer
        // counts once it has gone further than the allowance.
        match &event {
            InputEvent::PointerMotion { event } => {
                let delta = event.delta();
                if self.count_motion(delta.x.abs() + delta.y.abs()) {
                    self.note_input(Instant::now());
                }
            }
            _ => self.note_input(Instant::now()),
        }
        match event {
            InputEvent::Keyboard { event } => match self.keyboard_key_to_action::<B>(event) {
                KeyAction::ScaleUp => {
                    let output = self
                        .space
                        .outputs()
                        .find(|o| o.name() == output_name)
                        .unwrap()
                        .clone();

                    let current_scale = output.current_scale().fractional_scale();
                    let new_scale = current_scale + 0.25;
                    output.change_current_state(None, None, Some(Scale::Fractional(new_scale)), None);

                    crate::shell::fixup_positions(&mut self.space, self.pointer.current_location());
                    self.backend_data.reset_buffers(&output);
                }

                KeyAction::ScaleDown => {
                    let output = self
                        .space
                        .outputs()
                        .find(|o| o.name() == output_name)
                        .unwrap()
                        .clone();

                    let current_scale = output.current_scale().fractional_scale();
                    let new_scale = f64::max(1.0, current_scale - 0.25);
                    output.change_current_state(None, None, Some(Scale::Fractional(new_scale)), None);

                    crate::shell::fixup_positions(&mut self.space, self.pointer.current_location());
                    self.backend_data.reset_buffers(&output);
                }

                KeyAction::RotateOutput => {
                    let output = self
                        .space
                        .outputs()
                        .find(|o| o.name() == output_name)
                        .unwrap()
                        .clone();

                    let current_transform = output.current_transform();
                    let new_transform = match current_transform {
                        Transform::Normal => Transform::_90,
                        Transform::_90 => Transform::_180,
                        Transform::_180 => Transform::_270,
                        Transform::_270 => Transform::Flipped,
                        Transform::Flipped => Transform::Flipped90,
                        Transform::Flipped90 => Transform::Flipped180,
                        Transform::Flipped180 => Transform::Flipped270,
                        Transform::Flipped270 => Transform::Normal,
                    };
                    tracing::info!(?current_transform, ?new_transform, output = ?output.name(), "changing output transform");
                    output.change_current_state(None, Some(new_transform), None, None);
                    crate::shell::fixup_positions(&mut self.space, self.pointer.current_location());
                    self.backend_data.reset_buffers(&output);
                }

                action => match action {
                    KeyAction::None
                    | KeyAction::Quit
                    | KeyAction::OpenMenu
                    | KeyAction::TogglePreview
                    | KeyAction::ToggleDecorations
                    | KeyAction::Minimize
                    | KeyAction::RestoreWindow
                    | KeyAction::CycleWindows { .. }
                    | KeyAction::FinishSwitcher
                    | KeyAction::CancelSwitcher => self.process_common_key_action(action),

                    _ => tracing::warn!(
                        ?action,
                        output_name,
                        "Key action unsupported on on output backend.",
                    ),
                },
            },

            InputEvent::PointerMotionAbsolute { event } => {
                let output = self
                    .space
                    .outputs()
                    .find(|o| o.name() == output_name)
                    .unwrap()
                    .clone();
                self.on_pointer_move_absolute_windowed::<B>(event, &output)
            }
            InputEvent::PointerButton { event } => self.on_pointer_button::<B>(event),
            InputEvent::PointerAxis { event } => self.on_pointer_axis::<B>(event),
            InputEvent::TouchDown { event } => self.on_touch_down::<B>(event),
            InputEvent::TouchUp { event } => self.on_touch_up::<B>(event),
            InputEvent::TouchMotion { event } => self.on_touch_motion::<B>(event),
            InputEvent::TouchFrame { event } => self.on_touch_frame::<B>(event),
            InputEvent::TouchCancel { event } => self.on_touch_cancel::<B>(event),
            InputEvent::DeviceAdded { device } => self.on_device_added::<B>(device),
            InputEvent::DeviceRemoved { device } => self.on_device_removed::<B>(device),
            _ => (), // other events are not handled in anvil (yet)
        }
    }

    fn on_pointer_move_absolute_windowed<B: InputBackend>(
        &mut self,
        evt: B::PointerMotionAbsoluteEvent,
        output: &Output,
    ) {
        let output_geo = self.space.output_geometry(output).unwrap();

        // Keep the pointer inside the compositor's outputs.
        let pos = self.clamp_coords(evt.position_transformed(output_geo.size) + output_geo.loc.to_f64());
        let serial = SCOUNTER.next_serial();

        self.update_ssd_drag_position(pos);

        let pointer = self.pointer.clone();
        let under = self.surface_under(pos);
        pointer.motion(
            self,
            under,
            &MotionEvent {
                location: pos,
                serial,
                time: evt.time(),
            },
        );
        pointer.frame(self);
    }

    pub fn release_all_keys(&mut self) {
        let keyboard = self.seat.get_keyboard().unwrap();
        for keycode in keyboard.pressed_keys() {
            keyboard.input(
                self,
                keycode,
                KeyState::Released,
                SCOUNTER.next_serial(),
                InputTime::now(),
                |_, _, _| FilterResult::Forward::<bool>,
            );
        }
    }
}

#[cfg(feature = "udev")]
impl AnvilState<UdevData> {
    pub fn process_input_event<B: InputBackend>(&mut self, dh: &DisplayHandle, event: InputEvent<B>) {
        // Every input is activity, and activity is what brings a blanked
        // screen back. A pointer that only drifts is the exception: a mouse
        // bumped on the desk should not wake the screen, so its movement
        // counts once it has gone further than the allowance. A lid opening
        // or closing is someone using the machine either way.
        match &event {
            InputEvent::PointerMotion { event } => {
                let delta = event.delta();
                if self.count_motion(delta.x.abs() + delta.y.abs()) {
                    self.note_input(Instant::now());
                }
            }
            _ => self.note_input(Instant::now()),
        }
        match event {
            InputEvent::Keyboard { event, .. } => match self.keyboard_key_to_action::<B>(event) {
                #[cfg(feature = "udev")]
                KeyAction::VtSwitch(vt) => {
                    info!(to = vt, "Trying to switch vt");
                    if let Err(err) = self.backend_data.session.change_vt(vt) {
                        tracing::error!(vt, "Error switching vt: {}", err);
                    }
                }
                KeyAction::Screen(num) => {
                    let geometry = self
                        .space
                        .outputs()
                        .nth(num)
                        .map(|o| self.space.output_geometry(o).unwrap());

                    if let Some(geometry) = geometry {
                        let x = geometry.loc.x as f64 + geometry.size.w as f64 / 2.0;
                        let y = geometry.size.h as f64 / 2.0;
                        let location = (x, y).into();
                        let pointer = self.pointer.clone();
                        let under = self.surface_under(location);
                        pointer.motion(
                            self,
                            under,
                            &MotionEvent {
                                location,
                                serial: SCOUNTER.next_serial(),
                                time: InputTime::now(),
                            },
                        );
                        pointer.frame(self);
                    }
                }
                KeyAction::ScaleUp => {
                    let pos = self.pointer.current_location().to_i32_round();
                    let output = self
                        .space
                        .outputs()
                        .find(|o| self.space.output_geometry(o).unwrap().contains(pos))
                        .cloned();

                    if let Some(output) = output {
                        let (output_location, scale) = (
                            self.space.output_geometry(&output).unwrap().loc,
                            output.current_scale().fractional_scale(),
                        );
                        let new_scale = scale + 0.25;
                        output.change_current_state(None, None, Some(Scale::Fractional(new_scale)), None);

                        let rescale = scale / new_scale;
                        let output_location = output_location.to_f64();
                        let mut pointer_output_location = self.pointer.current_location() - output_location;
                        pointer_output_location.x *= rescale;
                        pointer_output_location.y *= rescale;
                        let pointer_location = output_location + pointer_output_location;

                        crate::shell::fixup_positions(&mut self.space, pointer_location);
                        let pointer = self.pointer.clone();
                        let under = self.surface_under(pointer_location);
                        pointer.motion(
                            self,
                            under,
                            &MotionEvent {
                                location: pointer_location,
                                serial: SCOUNTER.next_serial(),
                                time: InputTime::now(),
                            },
                        );
                        pointer.frame(self);
                        self.backend_data.reset_buffers(&output);
                    }
                }
                KeyAction::ScaleDown => {
                    let pos = self.pointer.current_location().to_i32_round();
                    let output = self
                        .space
                        .outputs()
                        .find(|o| self.space.output_geometry(o).unwrap().contains(pos))
                        .cloned();

                    if let Some(output) = output {
                        let (output_location, scale) = (
                            self.space.output_geometry(&output).unwrap().loc,
                            output.current_scale().fractional_scale(),
                        );
                        let new_scale = f64::max(1.0, scale - 0.25);
                        output.change_current_state(None, None, Some(Scale::Fractional(new_scale)), None);

                        let rescale = scale / new_scale;
                        let output_location = output_location.to_f64();
                        let mut pointer_output_location = self.pointer.current_location() - output_location;
                        pointer_output_location.x *= rescale;
                        pointer_output_location.y *= rescale;
                        let pointer_location = output_location + pointer_output_location;

                        crate::shell::fixup_positions(&mut self.space, pointer_location);
                        let pointer = self.pointer.clone();
                        let under = self.surface_under(pointer_location);
                        pointer.motion(
                            self,
                            under,
                            &MotionEvent {
                                location: pointer_location,
                                serial: SCOUNTER.next_serial(),
                                time: InputTime::now(),
                            },
                        );
                        pointer.frame(self);
                        self.backend_data.reset_buffers(&output);
                    }
                }
                KeyAction::RotateOutput => {
                    let pos = self.pointer.current_location().to_i32_round();
                    let output = self
                        .space
                        .outputs()
                        .find(|o| self.space.output_geometry(o).unwrap().contains(pos))
                        .cloned();

                    if let Some(output) = output {
                        let current_transform = output.current_transform();
                        let new_transform = match current_transform {
                            Transform::Normal => Transform::_90,
                            Transform::_90 => Transform::_180,
                            Transform::_180 => Transform::_270,
                            Transform::_270 => Transform::Flipped,
                            Transform::Flipped => Transform::Flipped90,
                            Transform::Flipped90 => Transform::Flipped180,
                            Transform::Flipped180 => Transform::Flipped270,
                            Transform::Flipped270 => Transform::Normal,
                        };
                        output.change_current_state(None, Some(new_transform), None, None);
                        crate::shell::fixup_positions(&mut self.space, self.pointer.current_location());
                        self.backend_data.reset_buffers(&output);
                    }
                }
                KeyAction::ToggleTint => {
                    let mut debug_flags = self.backend_data.debug_flags();
                    debug_flags.toggle(DebugFlags::TINT);
                    self.backend_data.set_debug_flags(debug_flags);
                }

                action => match action {
                    KeyAction::None
                    | KeyAction::Quit
                    | KeyAction::OpenMenu
                    | KeyAction::TogglePreview
                    | KeyAction::ToggleDecorations
                    | KeyAction::Minimize
                    | KeyAction::RestoreWindow
                    | KeyAction::CycleWindows { .. }
                    | KeyAction::FinishSwitcher
                    | KeyAction::CancelSwitcher => self.process_common_key_action(action),

                    _ => unreachable!(),
                },
            },
            InputEvent::PointerMotion { event, .. } => self.on_pointer_move::<B>(dh, event),
            InputEvent::PointerMotionAbsolute { event, .. } => self.on_pointer_move_absolute::<B>(dh, event),
            InputEvent::PointerButton { event, .. } => self.on_pointer_button::<B>(event),
            InputEvent::PointerAxis { event, .. } => self.on_pointer_axis::<B>(event),
            InputEvent::TabletToolAxis { event, .. } => self.on_tablet_tool_axis::<B>(event),
            InputEvent::TabletToolProximity { event, .. } => self.on_tablet_tool_proximity::<B>(dh, event),
            InputEvent::TabletToolTip { event, .. } => self.on_tablet_tool_tip::<B>(event),
            InputEvent::TabletToolButton { event, .. } => self.on_tablet_button::<B>(event),
            InputEvent::GestureSwipeBegin { event, .. } => self.on_gesture_swipe_begin::<B>(event),
            InputEvent::GestureSwipeUpdate { event, .. } => self.on_gesture_swipe_update::<B>(event),
            InputEvent::GestureSwipeEnd { event, .. } => self.on_gesture_swipe_end::<B>(event),
            InputEvent::GesturePinchBegin { event, .. } => self.on_gesture_pinch_begin::<B>(event),
            InputEvent::GesturePinchUpdate { event, .. } => self.on_gesture_pinch_update::<B>(event),
            InputEvent::GesturePinchEnd { event, .. } => self.on_gesture_pinch_end::<B>(event),
            InputEvent::GestureHoldBegin { event, .. } => self.on_gesture_hold_begin::<B>(event),
            InputEvent::GestureHoldEnd { event, .. } => self.on_gesture_hold_end::<B>(event),

            InputEvent::TouchDown { event } => self.on_touch_down::<B>(event),
            InputEvent::TouchUp { event } => self.on_touch_up::<B>(event),
            InputEvent::TouchMotion { event } => self.on_touch_motion::<B>(event),
            InputEvent::TouchFrame { event } => self.on_touch_frame::<B>(event),
            InputEvent::TouchCancel { event } => self.on_touch_cancel::<B>(event),

            InputEvent::DeviceAdded { device } => self.on_device_added::<B>(device),
            InputEvent::DeviceRemoved { device } => self.on_device_removed::<B>(device),
            _ => {
                // other events are not handled in anvil (yet)
            }
        }
    }

    fn on_pointer_move<B: InputBackend>(&mut self, _dh: &DisplayHandle, evt: B::PointerMotionEvent) {
        let mut pointer_location = self.pointer.current_location();
        let serial = SCOUNTER.next_serial();

        let pointer = self.pointer.clone();
        let under = self.surface_under(pointer_location);

        let mut pointer_locked = false;
        let mut pointer_confined = false;
        let mut confine_region = None;
        if let Some((surface, surface_loc)) = under
            .as_ref()
            .and_then(|(target, l)| Some((target.wl_surface()?, l)))
        {
            with_pointer_constraint(&surface, &pointer, |constraint| match constraint {
                Some(constraint) if constraint.is_active() => {
                    // Constraint does not apply if not within region
                    if !constraint
                        .region()
                        .is_none_or(|x| x.contains((pointer_location - *surface_loc).to_i32_round()))
                    {
                        return;
                    }
                    match &*constraint {
                        PointerConstraint::Locked(_locked) => {
                            pointer_locked = true;
                        }
                        PointerConstraint::Confined(confine) => {
                            pointer_confined = true;
                            confine_region = confine.region().cloned();
                        }
                    }
                }
                _ => {}
            });
        }

        pointer.relative_motion(
            self,
            under.clone(),
            &RelativeMotionEvent {
                delta: evt.delta(),
                delta_unaccel: evt.delta_unaccel(),
                time: evt.time(),
            },
        );

        // If pointer is locked, only emit relative motion
        if pointer_locked {
            pointer.frame(self);
            return;
        }

        // Clamp delta, such that the pointer never moves out of bounds
        let mut delta = self.clamp_coords(pointer_location + evt.delta()) - pointer_location;

        // Clamp the individual x and y components of delta to respect confinement regions
        if pointer_confined {
            if let Some((_, surface_loc)) = &under {
                if let Some(region) = &confine_region {
                    // Clamp delta.x
                    if !region.contains(
                        (pointer_location + Point::new(delta.x, 0f64) - *surface_loc).to_i32_round(),
                    ) {
                        delta.x = 0f64;
                    }

                    // Clamp delta.y
                    if !region.contains(
                        (pointer_location + Point::new(0f64, delta.y) - *surface_loc).to_i32_round(),
                    ) {
                        delta.y = 0f64;
                    }
                }
            }
        }

        pointer_location += delta;

        self.update_ssd_drag_position(pointer_location);

        let new_under = self.surface_under(pointer_location);

        // If confined, don't move pointer if it would go outside surface
        if pointer_confined {
            if let Some((surface, _)) = &under {
                if new_under.as_ref().and_then(|(under, _)| under.wl_surface()) != surface.wl_surface() {
                    pointer.frame(self);
                    return;
                }
            }
        }

        pointer.motion(
            self,
            new_under.clone(),
            &MotionEvent {
                location: pointer_location,
                serial,
                time: evt.time(),
            },
        );
        pointer.frame(self);

        // If pointer is now in a constraint region, activate it
        // Activation also checks the constraint's region when the pointer moves.
        if let Some((under, surface_location)) =
            new_under.and_then(|(target, loc)| Some((target.wl_surface()?.into_owned(), loc)))
        {
            with_pointer_constraint(&under, &pointer, |constraint| match constraint {
                Some(constraint) if !constraint.is_active() => {
                    let point = (pointer_location - surface_location).to_i32_round();
                    if constraint.region().is_none_or(|region| region.contains(point)) {
                        constraint.activate();
                    }
                }
                _ => {}
            });
        }
    }

    fn on_pointer_move_absolute<B: InputBackend>(
        &mut self,
        _dh: &DisplayHandle,
        evt: B::PointerMotionAbsoluteEvent,
    ) {
        let serial = SCOUNTER.next_serial();

        let max_x = self
            .space
            .outputs()
            .fold(0, |acc, o| acc + self.space.output_geometry(o).unwrap().size.w);

        let max_h_output = self
            .space
            .outputs()
            .max_by_key(|o| self.space.output_geometry(o).unwrap().size.h)
            .unwrap();

        let max_y = self.space.output_geometry(max_h_output).unwrap().size.h;

        let mut pointer_location = (evt.x_transformed(max_x), evt.y_transformed(max_y)).into();

        // clamp to screen limits
        pointer_location = self.clamp_coords(pointer_location);

        self.update_ssd_drag_position(pointer_location);

        let pointer = self.pointer.clone();
        let under = self.surface_under(pointer_location);

        pointer.motion(
            self,
            under,
            &MotionEvent {
                location: pointer_location,
                serial,
                time: evt.time(),
            },
        );
        pointer.frame(self);
    }

    fn on_tablet_tool_axis<B: InputBackend>(&mut self, evt: B::TabletToolAxisEvent) {
        let tablet_seat = self.seat.tablet_seat();

        if let Some(pointer_location) = self.touch_location_transformed(&evt) {
            let pointer = self.pointer.clone();
            let under = self.surface_under(pointer_location);
            let tool = tablet_seat.get_tool(&evt.tool());
            let time = InputTime::now();

            pointer.motion(
                self,
                under.clone(),
                &MotionEvent {
                    location: pointer_location,
                    serial: SCOUNTER.next_serial(),
                    time,
                },
            );

            if let Some(tool) = tool {
                let frame = tablet::tool::AxisFrame {
                    pressure: evt.pressure_has_changed().then(|| evt.pressure()),
                    distance: evt.distance_has_changed().then(|| evt.distance()),
                    tilt: evt.tilt_has_changed().then(|| evt.tilt()),
                    rotation: evt.rotation_has_changed().then(|| evt.rotation()),
                    slider: evt.slider_has_changed().then(|| evt.slider_position()),
                    wheel: evt
                        .wheel_has_changed()
                        .then(|| (evt.wheel_delta(), evt.wheel_delta_discrete())),
                };

                tool.axis(self, frame);

                tool.motion(
                    self,
                    under,
                    &tablet::tool::MotionEvent {
                        location: pointer_location,
                        serial: SCOUNTER.next_serial(),
                        time,
                    },
                );

                tool.frame(self, time);
            }

            pointer.frame(self);
        }
    }

    fn on_tablet_tool_proximity<B: InputBackend>(
        &mut self,
        dh: &DisplayHandle,
        evt: B::TabletToolProximityEvent,
    ) {
        let tablet_seat = self.seat.tablet_seat();

        if let Some(pointer_location) = self.touch_location_transformed(&evt) {
            let tool = evt.tool();

            let pointer = self.pointer.clone();
            let under = self.surface_under(pointer_location);
            let tablet = tablet_seat.get_tablet(&TabletDescriptor::from(&evt.device()));
            let tool = tablet_seat
                .get_tool(&tool)
                .unwrap_or_else(|| tablet_seat.add_wp_tool(self, dh, &tool));

            pointer.motion(
                self,
                under.clone(),
                &MotionEvent {
                    location: pointer_location,
                    serial: SCOUNTER.next_serial(),
                    time: evt.time(),
                },
            );
            pointer.frame(self);

            if let Some(tablet) = tablet {
                let frame = tablet::tool::AxisFrame {
                    pressure: evt.pressure_has_changed().then(|| evt.pressure()),
                    distance: evt.distance_has_changed().then(|| evt.distance()),
                    tilt: evt.tilt_has_changed().then(|| evt.tilt()),
                    rotation: evt.rotation_has_changed().then(|| evt.rotation()),
                    slider: evt.slider_has_changed().then(|| evt.slider_position()),
                    wheel: evt
                        .wheel_has_changed()
                        .then(|| (evt.wheel_delta(), evt.wheel_delta_discrete())),
                };

                match evt.state() {
                    ProximityState::In => {
                        tool.proximity_in(
                            self,
                            under,
                            tablet,
                            &tablet::tool::ProximityInEvent {
                                location: pointer_location,
                                axis: Some(frame),
                                serial: SCOUNTER.next_serial(),
                                time: evt.time(),
                            },
                        );
                    }
                    ProximityState::Out => {
                        tool.proximity_out(
                            self,
                            &tablet::tool::ProximityOutEvent {
                                serial: SCOUNTER.next_serial(),
                                time: evt.time(),
                            },
                        );
                    }
                }

                // Doing this in an idle handler would allow other events (e.g. buttons) to be
                // sent as part of the same frame, which is closer to what the protocol
                // expect, and let well behaved clients accumulate events.
                tool.frame(self, evt.time());
            }
        }
    }

    fn on_tablet_tool_tip<B: InputBackend>(&mut self, evt: B::TabletToolTipEvent) {
        let tool = self.seat.tablet_seat().get_tool(&evt.tool());

        if let Some(tool) = tool {
            let serial = SCOUNTER.next_serial();

            match evt.tip_state() {
                TabletToolTipState::Down => {
                    tool.down(
                        self,
                        &tablet::tool::DownEvent {
                            serial,
                            time: evt.time(),
                        },
                    );

                    // change the keyboard focus
                    self.update_keyboard_focus(self.pointer.current_location(), serial);
                }
                TabletToolTipState::Up => {
                    tool.up(
                        self,
                        &tablet::tool::UpEvent {
                            serial,
                            time: evt.time(),
                        },
                    );
                }
            }

            tool.frame(self, evt.time());
        }
    }

    fn on_tablet_button<B: InputBackend>(&mut self, evt: B::TabletToolButtonEvent) {
        let tool = self.seat.tablet_seat().get_tool(&evt.tool());

        if let Some(tool) = tool {
            tool.button(
                self,
                &tablet::tool::ButtonEvent {
                    serial: SCOUNTER.next_serial(),
                    button: evt.button(),
                    state: evt.button_state(),
                    time: evt.time(),
                },
            );

            tool.frame(self, evt.time());
        }
    }

    fn on_gesture_swipe_begin<B: InputBackend>(&mut self, evt: B::GestureSwipeBeginEvent) {
        let serial = SCOUNTER.next_serial();
        let pointer = self.pointer.clone();
        pointer.gesture_swipe_begin(
            self,
            &GestureSwipeBeginEvent {
                serial,
                time: evt.time(),
                fingers: evt.fingers(),
            },
        );
    }

    fn on_gesture_swipe_update<B: InputBackend>(&mut self, evt: B::GestureSwipeUpdateEvent) {
        let pointer = self.pointer.clone();
        pointer.gesture_swipe_update(
            self,
            &GestureSwipeUpdateEvent {
                time: evt.time(),
                delta: evt.delta(),
            },
        );
    }

    fn on_gesture_swipe_end<B: InputBackend>(&mut self, evt: B::GestureSwipeEndEvent) {
        let serial = SCOUNTER.next_serial();
        let pointer = self.pointer.clone();
        pointer.gesture_swipe_end(
            self,
            &GestureSwipeEndEvent {
                serial,
                time: evt.time(),
                cancelled: evt.cancelled(),
            },
        );
    }

    fn on_gesture_pinch_begin<B: InputBackend>(&mut self, evt: B::GesturePinchBeginEvent) {
        let serial = SCOUNTER.next_serial();
        let pointer = self.pointer.clone();
        pointer.gesture_pinch_begin(
            self,
            &GesturePinchBeginEvent {
                serial,
                time: evt.time(),
                fingers: evt.fingers(),
            },
        );
    }

    fn on_gesture_pinch_update<B: InputBackend>(&mut self, evt: B::GesturePinchUpdateEvent) {
        let pointer = self.pointer.clone();
        pointer.gesture_pinch_update(
            self,
            &GesturePinchUpdateEvent {
                time: evt.time(),
                delta: evt.delta(),
                scale: evt.scale(),
                rotation: evt.rotation(),
            },
        );
    }

    fn on_gesture_pinch_end<B: InputBackend>(&mut self, evt: B::GesturePinchEndEvent) {
        let serial = SCOUNTER.next_serial();
        let pointer = self.pointer.clone();
        pointer.gesture_pinch_end(
            self,
            &GesturePinchEndEvent {
                serial,
                time: evt.time(),
                cancelled: evt.cancelled(),
            },
        );
    }

    fn on_gesture_hold_begin<B: InputBackend>(&mut self, evt: B::GestureHoldBeginEvent) {
        let serial = SCOUNTER.next_serial();
        let pointer = self.pointer.clone();
        pointer.gesture_hold_begin(
            self,
            &GestureHoldBeginEvent {
                serial,
                time: evt.time(),
                fingers: evt.fingers(),
            },
        );
    }

    fn on_gesture_hold_end<B: InputBackend>(&mut self, evt: B::GestureHoldEndEvent) {
        let serial = SCOUNTER.next_serial();
        let pointer = self.pointer.clone();
        pointer.gesture_hold_end(
            self,
            &GestureHoldEndEvent {
                serial,
                time: evt.time(),
                cancelled: evt.cancelled(),
            },
        );
    }

}

/// Possible results of a keyboard action
#[allow(dead_code)] // some of these are only read if udev is enabled
#[derive(Debug)]
enum KeyAction {
    /// Quit the compositor
    Quit,
    /// Trigger a vt-switch
    VtSwitch(i32),
    /// Open the panel's app menu.
    ///
    /// The Super key on its own. It is a request to the panel rather than
    /// something the compositor draws, because the panel is a separate process
    /// and the menu is the panel's.
    OpenMenu,
    /// Switch the current screen
    Screen(usize),
    ScaleUp,
    ScaleDown,
    TogglePreview,
    RotateOutput,
    ToggleTint,
    ToggleDecorations,
    /// Minimize the focused window
    Minimize,
    /// Restore the most recently minimized window
    RestoreWindow,
    /// Step to the next window, or the previous one.
    CycleWindows {
        backwards: bool,
    },
    /// Alt was let go: focus the highlighted window and put the cards away.
    FinishSwitcher,
    /// Escape: put the cards away and leave the focus where it was.
    CancelSwitcher,
    /// Do nothing more
    None,
}

fn process_keyboard_shortcut(modifiers: ModifiersState, keysym: Keysym) -> Option<KeyAction> {
    if (modifiers.ctrl && modifiers.alt && keysym == Keysym::BackSpace)
        || (modifiers.logo && keysym == Keysym::q)
    {
        // ctrl+alt+backspace = quit
        // logo + q = quit
        Some(KeyAction::Quit)
    } else if modifiers.alt && (keysym == Keysym::Tab || keysym == Keysym::ISO_Left_Tab) {
        // Alt+Tab steps forward, Alt+Shift+Tab back. Shift turns Tab into
        // `ISO_Left_Tab`, so both symbols are accepted; the direction is still
        // read from the modifier, not from which symbol arrived.
        Some(KeyAction::CycleWindows {
            backwards: modifiers.shift,
        })
    } else if (xkb::KEY_XF86Switch_VT_1..=xkb::KEY_XF86Switch_VT_12).contains(&keysym.raw()) {
        // VTSwitch
        Some(KeyAction::VtSwitch(
            (keysym.raw() - xkb::KEY_XF86Switch_VT_1 + 1) as i32,
        ))
    } else if modifiers.logo && (xkb::KEY_1..=xkb::KEY_9).contains(&keysym.raw()) {
        Some(KeyAction::Screen((keysym.raw() - xkb::KEY_1) as usize))
    // Shifted actions must be checked before unshifted ones sharing the same key,
    // because `modified_sym` folds Shift into the keysym (`m` vs `M`).
    } else if modifiers.logo && modifiers.shift && keysym == Keysym::M {
        Some(KeyAction::ScaleDown)
    } else if modifiers.logo && modifiers.shift && keysym == Keysym::Z {
        Some(KeyAction::RestoreWindow)
    } else if modifiers.logo && modifiers.shift && keysym == Keysym::P {
        Some(KeyAction::ScaleUp)
    } else if modifiers.logo && modifiers.shift && keysym == Keysym::W {
        Some(KeyAction::TogglePreview)
    } else if modifiers.logo && modifiers.shift && keysym == Keysym::R {
        Some(KeyAction::RotateOutput)
    } else if modifiers.logo && modifiers.shift && keysym == Keysym::T {
        Some(KeyAction::ToggleTint)
    } else if modifiers.logo && modifiers.shift && keysym == Keysym::D {
        Some(KeyAction::ToggleDecorations)
    } else if modifiers.logo && !modifiers.shift && (keysym == Keysym::m || keysym == Keysym::M) {
        Some(KeyAction::Minimize)
    } else {
        None
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn alt(shift: bool) -> ModifiersState {
        ModifiersState {
            alt: true,
            shift,
            ..Default::default()
        }
    }

    #[test]
    fn the_window_switcher_wraps_both_ways() {
        let mut forward = Vec::new();
        let mut index = 0;
        for _ in 0..4 {
            index = step_index(index, 4, false);
            forward.push(index);
        }
        assert_eq!(forward, vec![1, 2, 3, 0]);

        let mut backwards = Vec::new();
        let mut index = 0;
        for _ in 0..4 {
            index = step_index(index, 4, true);
            backwards.push(index);
        }
        assert_eq!(backwards, vec![3, 2, 1, 0]);
    }

    #[test]
    fn alt_tab_is_a_shortcut_and_shift_turns_it_around() {
        assert!(matches!(
            process_keyboard_shortcut(alt(false), Keysym::Tab),
            Some(KeyAction::CycleWindows { backwards: false })
        ));
        // Shift turns Tab into ISO_Left_Tab; both symbols are the same key.
        assert!(matches!(
            process_keyboard_shortcut(alt(true), Keysym::ISO_Left_Tab),
            Some(KeyAction::CycleWindows { backwards: true })
        ));
        assert!(matches!(
            process_keyboard_shortcut(alt(true), Keysym::Tab),
            Some(KeyAction::CycleWindows { backwards: true })
        ));
        // Tab on its own belongs to the client.
        assert!(process_keyboard_shortcut(ModifiersState::default(), Keysym::Tab).is_none());
    }
}
