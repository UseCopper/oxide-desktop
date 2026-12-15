use smithay::{
    backend::{
        allocator::Fourcc,
        input::TouchSlot,
        renderer::{
            Renderer,
            element::{
                AsRenderElements, Kind,
                memory::MemoryRenderBuffer,
                solid::{SolidColorBuffer, SolidColorRenderElement},
            },
            utils::Buffer as RenderBuffer,
        },
    },
    desktop::{WindowSurface, space::SpaceElement},
    input::{
        Seat,
        pointer::{CursorIcon, CursorImageStatus, Focus, GrabStartData as PointerGrabStartData},
        touch::GrabStartData as TouchGrabStartData,
    },
    output::WeakOutput,
    reexports::wayland_protocols::xdg::shell::server::xdg_toplevel,
    utils::{IsAlive, Logical, Physical, Point, Rectangle, Scale, Serial, Size, Transform},
    wayland::compositor::with_states,
};

use std::{
    cell::{Cell, RefCell, RefMut},
    time::{Duration, Instant},
};

use crate::{AnvilState, state::Backend};

use super::{
    SnapGrid, SnapTarget, SnapZone, SurfaceData, VisibilityAnimation, VisibilityKind, WindowAnimation,
    MINIMIZE_SCALE, WindowElement,
    grabs::{
        PointerResizeSurfaceGrab, ResizeData, ResizeEdge, ResizeGrabState, ResizeState,
        TouchResizeSurfaceGrab,
    },
};

pub struct WindowState {
    pub is_ssd: bool,
    /// Where to return the window when it leaves fullscreen or the maximized
    /// state. Exactly one of these is active at a time, so the "which geometry
    /// wins" question is answered by the enum variant rather than by four
    /// fields that must be kept mutually exclusive by hand.
    pub restore: Option<Restore>,
    /// The snap group this window is currently tiled into, if any. Bundles the
    /// zone with the shared divider grid so a snapped window can never have one
    /// without the other.
    pub snap: Option<Snap>,
    /// Where the drag currently moving this window picked it up, if one is.
    ///
    /// A drag carries the window under the pointer, so where the window is
    /// dropped is where the hand is, not where the window belongs. Anything the
    /// drop records as a place to put the window back to — a tiling, a maximize
    /// — keeps this instead, and the drag clears it when it ends.
    pub pickup: Option<RelativeGeometry>,
    /// Position and size of the window as fractions of its output's work area
    /// (0.0..=1.0, with 0.5,0.5 being the middle). Captured before an output
    /// resize and reapplied against the new work area so floating windows keep
    /// their relative placement across resolution changes and monitor layouts.
    pub relative: Option<RelativeGeometry>,
    /// An in-flight maximize/unmaximize transition, if any. While set, the
    /// window is drawn at the sampled geometry instead of its committed size.
    pub animation: Option<WindowAnimation>,
    /// The window's open/close fade-and-scale transition.
    pub visibility: VisibilityState,
    /// The last buffer the client committed. Holding Smithay's `Buffer` (an
    /// `Arc`) keeps the pixels alive after the client destroys its surface, so an
    /// app-triggered close can be rendered from it. Cheap: no GPU work until the
    /// ghost actually renders.
    pub last_frame: Option<LastFrame>,
    /// Stable identifier used by the panel to refer to this window. Assigned
    /// lazily the first time the window list is published.
    pub panel_id: Option<u64>,
    /// Set once the panel's window has been recognised and placed.
    ///
    /// A toplevel's app id arrives with its first commit, so it maps as an
    /// ordinary window first: decorated, centered, and possibly animated. The
    /// first time the id is visible the window is taken out and put back at
    /// its output's origin, which damages both the place it was drawn and the
    /// place it goes, and its decoration and open animation are taken away.
    pub panel_pinned: bool,
    /// Set once the lock screen's window has been recognised and pinned.
    ///
    /// The same story as the panel's: the app id arrives with the first
    /// commit, so the lock maps as an ordinary window and is taken out and
    /// put back at the output origin the first time the id is visible.
    pub lock_pinned: bool,
    /// Bumped every time the client commits a new buffer.
    ///
    /// The panel asks for previews to show live window content, but rendering
    /// one means reading the whole window back off the GPU, so it is only worth
    /// doing for a window whose contents actually changed. This counter is what
    /// makes that check cheap.
    pub content_generation: u64,
    /// Whether this window still owes us its size, and is to be centred once it
    /// arrives.
    ///
    /// A Wayland client picks its own size and only says what it is when it
    /// first commits, so at map time there is nothing to centre by. The window
    /// goes up at the middle and is moved to the middle of its real size on the
    /// commit that finally has one. X11 clients have their geometry before they
    /// map and never see this.
    pub center_when_sized: bool,
    /// The rectangle to centre in once the size arrives. `None` means the work
    /// area under the window; a transient dialog carries its parent's geometry
    /// so it lands in the middle of the window that opened it.
    pub center_area: Option<Rectangle<i32, Logical>>,
    /// The [`content_generation`](Self::content_generation) the panel's current
    /// preview was rendered from, if any. A request matching it is answered with
    /// nothing, leaving the panel to keep showing the image it has.
    pub previewed_generation: Option<u64>,
    pub header_bar: HeaderBar,
}

/// Where a window returns to when it stops being fullscreen or maximized.
/// Stored as fractions of the relevant output's work area so it survives
/// resolution changes.
#[derive(Debug, Clone)]
pub enum Restore {
    /// The floating geometry to return to when unmaximizing.
    Maximize(RelativeGeometry),
    /// Fullscreen, remembering the output it covered (as a weak handle, so the
    /// window and the output can't keep each other alive) and the floating
    /// geometry it should return to.
    Fullscreen {
        output: WeakOutput,
        floating: RelativeGeometry,
    },
}

/// A window's membership in a snap group: the zone it occupies, the divider
/// grid shared by the group, and the floating geometry it returns to when it
/// leaves the group.
#[derive(Debug, Clone, Copy)]
pub struct Snap {
    pub zone: SnapZone,
    pub grid: SnapGrid,
    pub floating: RelativeGeometry,
}

impl WindowState {
    /// Whether the window is currently tiled into a snap zone.
    pub fn is_snapped(&self) -> bool {
        self.snap.is_some()
    }

    /// The zone the window is tiled into, if any.
    pub fn snap_zone(&self) -> Option<SnapZone> {
        self.snap.map(|snap| snap.zone)
    }

    /// Leave the snap group: forget both the zone and the shared grid.
    pub fn clear_snap(&mut self) {
        self.snap = None;
    }

    /// Take the floating geometry recorded for an unmaximize, if the window is
    /// currently in the maximized state.
    pub fn take_maximize_restore(&mut self) -> Option<RelativeGeometry> {
        match self.restore.take() {
            Some(Restore::Maximize(rel)) => Some(rel),
            other => {
                self.restore = other;
                None
            }
        }
    }

    /// Take the fullscreen restore (output and floating geometry), if any.
    pub fn take_fullscreen_restore(&mut self) -> Option<(WeakOutput, RelativeGeometry)> {
        match self.restore.take() {
            Some(Restore::Fullscreen { output, floating }) => Some((output, floating)),
            other => {
                self.restore = other;
                None
            }
        }
    }
}

/// How the pointer is anchored to a window during a client-initiated move, so
/// the window can be re-placed under the pointer for any committed size: the
/// horizontal fraction of the width and the vertical offset from the top stay
/// fixed, matching [`super::restore_drag_location`].
#[derive(Debug, Clone, Copy)]
pub struct DragAnchor {
    /// Horizontal fraction of the window width the pointer grabbed at.
    pub fraction: f64,
    /// Vertical offset (from the window top) the pointer grabbed at.
    pub rel_y: f64,
    /// The size the fraction is applied to: the size the window is going *back* to, not the
    /// size it is being dragged out of.
    ///
    /// This is the whole of it. While a client-decorated window is being dragged out of
    /// maximize, the size the window *is* is still the maximized one — the client has not
    /// answered yet — so anchoring against that put the window at the far-left position of a
    /// full-width window: the fraction of 1284 pixels from a grab at 1010 is the left edge.
    /// It then only found the right place after the client had shrunk and the pointer moved
    /// again, which is a window that jumps left and creeps back while the hand wiggles.
    pub size: Size<i32, Logical>,
}

impl DragAnchor {
    /// Capture the anchor from a grab on a window of `decorated_size` at `window_loc`, for a
    /// window that is going back to `size`.
    pub fn capture(
        window_loc: Point<i32, Logical>,
        decorated_size: Size<i32, Logical>,
        size: Size<i32, Logical>,
        grab: Point<f64, Logical>,
    ) -> Self {
        let rel_x = grab.x - window_loc.x as f64;
        let rel_y = grab.y - window_loc.y as f64;
        let width = decorated_size.w as f64;
        Self {
            fraction: if width > 0.0 { rel_x / width } else { 0.5 },
            rel_y,
            size,
        }
    }

    /// The window origin that keeps the anchored titlebar spot under the pointer.
    ///
    /// The size is fixed at capture — see [`DragAnchor::size`] — so this does not depend on
    /// what the window happens to be mid-transition, and the same pointer always gives the
    /// same place.
    pub fn locate(&self, pointer: Point<f64, Logical>) -> Point<i32, Logical> {
        Point::from((
            (pointer.x - self.fraction * self.size.w as f64).round() as i32,
            (pointer.y - self.rel_y).round() as i32,
        ))
    }
}

/// The last committed frame of a window: every mapped surface in its tree, so
/// both the client content and any subsurfaces (e.g. Firefox's content) are
/// kept. Holding Smithay's `Buffer` (an `Arc`) keeps the pixels alive after the
/// client destroys its surface, and costs no GPU work until the ghost renders.
#[derive(Debug, Clone)]
pub struct LastFrame {
    pub surfaces: Vec<SurfaceFrame>,
    /// The client-declared window geometry: its offset within the root buffer
    /// (the CSD shadow padding) and the content size. Lets the ghost line the
    /// content up exactly where the live window drew it.
    pub geometry: Rectangle<i32, Logical>,
}

/// One mapped surface of a window, at its position relative to the window's
/// top-left.
#[derive(Debug, Clone)]
pub struct SurfaceFrame {
    pub buffer: RenderBuffer,
    pub location: Point<i32, Logical>,
    /// Logical destination size.
    pub size: Size<i32, Logical>,
    pub scale: i32,
    pub transform: Transform,
    /// Viewport source crop, if the surface uses a viewport.
    pub src: Option<Rectangle<f64, Logical>>,
}

/// Per-window state for a window whose client is gone but whose close
/// transition is still playing from its cached frame.
///
/// Kept in its own `Cell`-based struct (not `WindowState`) so `IsAlive::alive`
/// and geometry hit tests can read it without borrowing the decoration state,
/// which would re-enter and panic.
#[derive(Debug, Default)]
pub struct GhostState {
    active: Cell<bool>,
    size: Cell<Size<i32, Logical>>,
}

impl GhostState {
    pub fn is_active(&self) -> bool {
        self.active.get()
    }

    pub fn size(&self) -> Option<Size<i32, Logical>> {
        self.active.get().then(|| self.size.get())
    }

    pub fn begin(&self, size: Size<i32, Logical>) {
        self.size.set(size);
        self.active.set(true);
    }

    pub fn end(&self) {
        self.active.set(false);
    }
}

/// State backing a window's open/close transition.
#[derive(Debug, Clone, Default)]
pub struct VisibilityState {
    /// The in-flight transition, if any. Kept set at the end of a close so the
    /// window stays hidden until the client actually destroys it.
    pub animation: Option<VisibilityAnimation>,
    /// A newly mapped window waits for its first buffer before the open
    /// transition starts, so a slow client doesn't waste the animation.
    pub open_pending: bool,
    /// Set as soon as a close is requested: the window stops taking input and
    /// the client is told to close once the transition finishes.
    pub closing: bool,
    /// The window is on its way to the panel. It is still mapped (that is what
    /// lets the shrink be drawn), but it is already a minimized window as far
    /// as the panel and input are concerned.
    pub minimizing: bool,
    /// When the close request was actually sent to the client, used to give up
    /// waiting and un-hide a client that ignores the request.
    pub close_sent_at: Option<Instant>,
}

/// How long to wait for a client to honour a close request before un-hiding it.
pub const CLOSE_TIMEOUT: Duration = Duration::from_secs(2);

/// A window's geometry expressed relative to its output's work area.
#[derive(Debug, Clone, Copy, Default, PartialEq)]
pub struct RelativeGeometry {
    pub x: f64,
    pub y: f64,
    pub w: f64,
    pub h: f64,
}

impl RelativeGeometry {
    /// Capture a window's current geometry as fractions of `area`.
    pub fn capture(loc: Point<i32, Logical>, size: Size<i32, Logical>, area: Rectangle<i32, Logical>) -> Self {
        Self {
            x: (loc.x - area.loc.x) as f64 / area.size.w as f64,
            y: (loc.y - area.loc.y) as f64 / area.size.h as f64,
            w: size.w as f64 / area.size.w as f64,
            h: size.h as f64 / area.size.h as f64,
        }
    }

    /// The absolute window origin within `area`.
    pub fn location(self, area: Rectangle<i32, Logical>) -> Point<i32, Logical> {
        Point::from((
            area.loc.x + (self.x * area.size.w as f64).round() as i32,
            area.loc.y + (self.y * area.size.h as f64).round() as i32,
        ))
    }

    /// The undecorated content size the client should be configured with to
    /// occupy this geometry, given whether the window is server-decorated.
    pub fn content_size(self, area: Rectangle<i32, Logical>, is_ssd: bool) -> Size<i32, Logical> {
        let deco = decoration_size(is_ssd);
        Size::from((
            ((self.w * area.size.w as f64).round() as i32 - deco.w).max(1),
            ((self.h * area.size.h as f64).round() as i32 - deco.h).max(1),
        ))
    }
}

/// Whether a window's decorations are drawn by the compositor (SSD) or by the
/// client (CSD). Holds the geometry conversions that depend on it, so the
/// answer to "how much chrome does this window have?" lives in one place.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Decoration {
    Server,
    Client,
}

impl Decoration {
    pub fn of(window: &WindowElement) -> Self {
        if window.is_ssd() { Self::Server } else { Self::Client }
    }

    pub fn of_is_ssd(is_ssd: bool) -> Self {
        if is_ssd { Self::Server } else { Self::Client }
    }

    pub fn is_server(self) -> bool {
        matches!(self, Self::Server)
    }

    /// The chrome (borders + header bar) around a window's content. Zero for
    /// client-decorated windows.
    pub fn chrome(self) -> Size<i32, Logical> {
        match self {
            Self::Server => Size::from((2 * BORDER_WIDTH, HEADER_BAR_HEIGHT + BORDER_WIDTH)),
            Self::Client => Size::from((0, 0)),
        }
    }

    /// Grow an undecorated content size into the full decorated size.
    pub fn decorate(self, content: Size<i32, Logical>) -> Size<i32, Logical> {
        let chrome = self.chrome();
        Size::from((content.w + chrome.w, content.h + chrome.h))
    }

    /// Shrink a decorated size back to the client's undecorated content size.
    pub fn undecorate(self, decorated: Size<i32, Logical>) -> Size<i32, Logical> {
        let chrome = self.chrome();
        Size::from(
            (
                (decorated.w - chrome.w).max(1),
                (decorated.h - chrome.h).max(1),
            ),
        )
    }

    /// Content size for a maximized window: the chrome is reserved so the
    /// decorated frame fits inside the work area.
    pub fn maximize_content(self, area: Size<i32, Logical>) -> Size<i32, Logical> {
        let chrome = self.chrome();
        Size::from(
            ((area.w - chrome.w).max(0), (area.h - chrome.h).max(0)),
        )
    }

    /// Content size for a fullscreen window. Client-decorated windows fill the
    /// whole output (an undecorated strip would otherwise be painted black);
    /// server-decorated ones reserve the header bar.
    pub fn fullscreen_content(self, area: Size<i32, Logical>) -> Size<i32, Logical> {
        match self {
            Self::Server => Size::from((area.w, (area.h - HEADER_BAR_HEIGHT).max(0))),
            Self::Client => area,
        }
    }
}

/// The SSD chrome (borders + header bar) around a window's content. Zero for
/// client-decorated windows.
pub fn decoration_size(is_ssd: bool) -> Size<i32, Logical> {
    Decoration::of_is_ssd(is_ssd).chrome()
}

/// Where a window should return to, and the content size it should be
/// configured with. `Some` is the remembered size for either decoration kind;
/// `None` means there is no size to restore and the client picks one.
#[derive(Debug, Clone, Copy)]
pub struct RestoreTarget {
    pub loc: Point<i32, Logical>,
    pub content: Option<Size<i32, Logical>>,
}

#[derive(Debug, Clone)]
pub struct SSDDrag {
    /// The window being dragged
    pub window: WindowElement,
    /// Pointer position in the global compositor space at the start of the drag
    pub start_global: Point<f64, Logical>,
    /// Window position in the global compositor space at the start of the drag
    pub start_origin: Point<i32, Logical>,
    /// The snap target the pointer is currently over, resolved on each motion
    /// and applied when the drag ends.
    pub snap_target: Option<SnapTarget>,
    /// The edge zone the drag started in, ignored until the pointer leaves it,
    /// so a titlebar already against the panel does not maximize on first move.
    pub suppress_snap: Option<SnapZone>,
    /// Whether where the hand picked the window up has been recorded yet. It is
    /// read from the window on the first motion, which is the first moment the
    /// window's own state may be touched and the last moment it has not moved.
    pub pickup_recorded: bool,
}

#[derive(Debug, Clone)]
pub struct HeaderBar {
    pub pointer_loc: Option<Point<f64, Logical>>,
    pub width: u32,
    pub fullscreen: bool,
    pub focused: bool,
    pub close_button_hover: bool,
    pub maximize_button_hover: bool,
    pub minimize_button_hover: bool,
    /// The button the current press began on, if it began on one. A button acts
    /// on the release — not on the press — and only if the release is on it too.
    pressed_button: Option<HeaderButton>,
    pub background: SolidColorBuffer,
    pub close_button: SolidColorBuffer,
    pub maximize_button: SolidColorBuffer,
    pub minimize_button: SolidColorBuffer,
    pub borders: Borders,
    pub close_icon: MemoryRenderBuffer,
    pub maximize_icon: MemoryRenderBuffer,
    pub minimize_icon: MemoryRenderBuffer,
    pub restore_icon: MemoryRenderBuffer,
    /// The window title, cached so it is only re-rasterized when it or the
    /// available width changes.
    pub title: String,
    pub title_buffer: MemoryRenderBuffer,
    /// Logical width of `title_buffer`; `0` means there is nothing to draw.
    pub title_width: i32,
    /// The width the title was last laid out for, to detect relayouts.
    pub title_max_width: i32,
}

#[derive(Debug, Clone)]
pub struct Borders {
    /// Three strips, not four: the window's top edge is the titlebar itself,
    /// which is drawn at the chrome's own colour and transparency, so a strip
    /// along it would be the same surface seen twice.

    pub bottom: SolidColorBuffer,
    pub left: SolidColorBuffer,
    pub right: SolidColorBuffer,
    pub width: u32,
    pub height: u32,
}

/// How see-through a window's own chrome is — the titlebar and the frame alike.
///
/// A step up from the bar's own transparency, and named once because it is one surface:
/// the titlebar, the frame and a hovered button's patch all take this number, and the
/// title and the three glyphs are drawn on top of it rather than thinned with it.
///
/// The bar is a strip at the edge of the screen, over the desktop; a window's chrome is a
/// surface standing in the middle of the wallpaper, with the picture on all four sides of
/// it. At the bar's own number it read as part of the desktop rather than as a window, so
/// it carries a little more body than the bar it takes its colour from.
const CHROME_ALPHA: f32 = 0.92;
/// The chrome's own grey, taken from the panel's: a window's titlebar and frame
/// are the same surface as the bar they line up with, down to the colour — not a
/// second grey that happens to look close.
const CHROME_BASE: [f32; 3] = [
    crate::shell::BAR_PANEL.0 as f32 / 255.0,
    crate::shell::BAR_PANEL.1 as f32 / 255.0,
    crate::shell::BAR_PANEL.2 as f32 / 255.0,
];
/// The titlebar and the frame, at the bar's own colour. One colour whether or not the
/// window is focused: a focused window used to be a step lighter, which made it a
/// *different* surface from the bar it lines up with, and that is the one thing the chrome
/// is not allowed to be.
const CHROME_COLOR: [f32; 4] = [CHROME_BASE[0], CHROME_BASE[1], CHROME_BASE[2], CHROME_ALPHA];
/// The glyphs, and how they read when the window is not the one in use. What
/// says which window is focused is the writing on the titlebar now, since its
/// fill does not move for focus — the title and the three glyphs come up to full
/// strength for the window being used and sit back for the others, the way a
/// dimmed title has always said it.
const TEXT: f32 = 232.0 / 255.0;
const ICON_COLOR: [f32; 4] = [TEXT, TEXT, TEXT, 1.0];
const ICON_COLOR_UNFOCUSED: [f32; 4] = [TEXT, TEXT, TEXT, 0.55];
const TITLE_COLOR: [f32; 4] = [TEXT, TEXT, TEXT, 1.0];
const TITLE_COLOR_UNFOCUSED: [f32; 4] = [TEXT, TEXT, TEXT, 0.55];
/// A hovered button's patch, at the chrome's own transparency: an opaque patch
/// on a see-through bar reads as a hole in it.
const BUTTON_HOVER_COLOR: [f32; 4] = [0.3, 0.3, 0.3, CHROME_ALPHA];

pub const HEADER_BAR_HEIGHT: i32 = 30;
const BUTTON_HEIGHT: u32 = HEADER_BAR_HEIGHT as u32;
pub const BUTTON_WIDTH: u32 = 30;
/// Space between the title and the window edge / buttons.
pub const TITLE_PADDING: i32 = 8;
pub const ICON_SIZE: i32 = 10;
pub const BORDER_WIDTH: i32 = 2;
/// Width of the resize grab band just outside the decorated window.
pub const RESIZE_MARGIN: i32 = 4;
/// evdev code for the left mouse button, used to guard interactive resizes.
pub const BTN_LEFT: u32 = 0x110;

/// Map a resize edge to the cursor shape shown while hovering it.
pub fn resize_cursor(edges: ResizeEdge) -> CursorIcon {
    let horizontal = edges.intersects(ResizeEdge::LEFT | ResizeEdge::RIGHT);
    let vertical = edges.intersects(ResizeEdge::TOP | ResizeEdge::BOTTOM);
    match (horizontal, vertical) {
        (true, false) => {
            if edges.intersects(ResizeEdge::LEFT) {
                CursorIcon::WResize
            } else {
                CursorIcon::EResize
            }
        }
        (false, true) => {
            if edges.intersects(ResizeEdge::TOP) {
                CursorIcon::NResize
            } else {
                CursorIcon::SResize
            }
        }
        (true, true) => match (edges.intersects(ResizeEdge::LEFT), edges.intersects(ResizeEdge::TOP)) {
            (true, true) => CursorIcon::NwResize,
            (false, true) => CursorIcon::NeResize,
            (true, false) => CursorIcon::SwResize,
            (false, false) => CursorIcon::SeResize,
        },
        (false, false) => CursorIcon::Default,
    }
}

pub fn content_offset() -> Point<i32, Logical> {
    Point::from((BORDER_WIDTH, HEADER_BAR_HEIGHT))
}

pub fn fullscreen_content_offset() -> Point<i32, Logical> {
    Point::from((0, HEADER_BAR_HEIGHT))
}

const CLOSE_ICON: [u8; 20] = [
    0x03, 0xFF, 0x87, 0xFF, 0xCE, 0xFD, 0xFC, 0xFC, 0x78, 0xFC, 0x78, 0xFC, 0xFC, 0xFC, 0xCE, 0xFD,
    0x87, 0xFF, 0x03, 0xFF,
];

const MAXIMIZE_ICON: [u8; 20] = [
    0xFF, 0x03, 0xFF, 0x03, 0x03, 0x03, 0x03, 0x03, 0x03, 0x03, 0x03, 0x03, 0x03, 0x03, 0x03, 0x03,
    0xFF, 0x03, 0xFF, 0x03,
];

const MINIMIZE_ICON: [u8; 20] = [
    0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00,
    0xFF, 0x03, 0xFF, 0x03,
];

const RESTORE_ICON: [u8; 20] = [
    0xFC, 0xFF, 0xFC, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0xC3, 0xFF, 0xC3, 0xFF, 0xC3, 0xFF, 0xC3, 0xFF,
    0xFF, 0xFC, 0xFF, 0xFC,
];

fn xbm_icon(pattern: &[u8], width: u32, height: u32, color: [f32; 4]) -> MemoryRenderBuffer {
    let bytes_per_row = (width as usize + 7) / 8;
    let color = color.map(|c| (c * 255.0) as u8);
    let mut rgba = Vec::with_capacity((width * height * 4) as usize);
    for y in 0..height {
        for x in 0..width {
            let byte = pattern[y as usize * bytes_per_row + (x as usize) / 8];
            let bit = (byte >> (x % 8)) & 1;
            if bit == 1 {
                rgba.extend_from_slice(&[color[0], color[1], color[2], 255]);
            } else {
                rgba.extend_from_slice(&[0, 0, 0, 0]);
            }
        }
    }
    MemoryRenderBuffer::from_slice(
        &rgba,
        Fourcc::Abgr8888,
        Size::from((width as i32, height as i32)),
        1,
        Transform::Normal,
        None,
    )
}

pub fn icon_offset() -> Point<i32, Logical> {
    Point::from((
        (BUTTON_WIDTH as i32 - ICON_SIZE) / 2,
        (HEADER_BAR_HEIGHT - ICON_SIZE) / 2,
    ))
}

impl HeaderBar {
    fn pointer_is_in_header(&self) -> bool {
        self.pointer_loc
            .map(|loc| {
                loc.x >= 0.0
                    && loc.x <= self.width as f64
                    && loc.y >= 0.0
                    && loc.y < HEADER_BAR_HEIGHT as f64
            })
            .unwrap_or(false)
    }

    /// Determine which edges a window-relative point starts a resize on.
    ///
    /// `size` is the full decorated size of the window (content plus borders and
    /// header bar). The grab band is [`RESIZE_MARGIN`] pixels wide and includes
    /// the visible SSD border, so it runs from `BORDER_WIDTH - RESIZE_MARGIN` to
    /// `BORDER_WIDTH` inside each outer edge (and symmetrically on the far side).
    pub fn resize_edge(
        &self,
        pointer: Point<f64, Logical>,
        size: Size<i32, Logical>,
    ) -> Option<ResizeEdge> {
        if self.fullscreen || size.w <= 0 || size.h <= 0 {
            return None;
        }

        let margin = RESIZE_MARGIN as f64;
        let border = BORDER_WIDTH as f64;
        let (w, h) = (size.w as f64, size.h as f64);
        let mut edges = ResizeEdge::NONE;

        if pointer.x < border {
            if pointer.x < border - margin {
                return None;
            }
            edges |= ResizeEdge::LEFT;
        } else if pointer.x >= w - border {
            if pointer.x >= w - border + margin {
                return None;
            }
            edges |= ResizeEdge::RIGHT;
        }

        if pointer.y < border {
            if pointer.y < border - margin {
                return None;
            }
            edges |= ResizeEdge::TOP;
        } else if pointer.y >= h - border {
            if pointer.y >= h - border + margin {
                return None;
            }
            edges |= ResizeEdge::BOTTOM;
        }

        (!edges.is_empty()).then_some(edges)
    }
}

/// The resize edge for a point on a client-decorated window, using an invisible
/// band just inside its outer bounds. `size` is the window's content size.
fn resize_edge_band(point: Point<f64, Logical>, size: Size<i32, Logical>) -> Option<ResizeEdge> {
    if size.w <= 0 || size.h <= 0 {
        return None;
    }
    let band = RESIZE_MARGIN as f64;
    let (w, h) = (size.w as f64, size.h as f64);
    // Only accept points inside the window's bounds; the band is inside the
    // edge so dragging the very border is still the app's, not ours.
    if point.x < 0.0 || point.y < 0.0 || point.x > w || point.y > h {
        return None;
    }
    let mut edges = ResizeEdge::NONE;
    if point.x <= band {
        edges |= ResizeEdge::LEFT;
    } else if point.x >= w - band {
        edges |= ResizeEdge::RIGHT;
    }
    if point.y <= band {
        edges |= ResizeEdge::TOP;
    } else if point.y >= h - band {
        edges |= ResizeEdge::BOTTOM;
    }
    (!edges.is_empty()).then_some(edges)
}

/// One of the three buttons on the right of the titlebar.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum HeaderButton {
    Close,
    Maximize,
    Minimize,
}

impl HeaderButton {
    /// Ask for what this button does.
    ///
    /// Deferred: the caller holds the decoration state borrowed, and each of
    /// these mutates it.
    fn activate<B: Backend>(self, state: &mut AnvilState<B>, window: &WindowElement) {
        let window = window.clone();
        match self {
            Self::Close => {
                state.handle.insert_idle(move |data| data.close_window(window));
            }
            Self::Maximize => {
                state.handle.insert_idle(move |data| data.toggle_maximize(window));
            }
            Self::Minimize => {
                state.handle.insert_idle(move |data| data.minimize_request(window));
            }
        }
    }
}

/// Which button a window-relative point is on, for a header `width` wide.
///
/// The three read right to left: close holds the window's top-right corner,
/// then maximize, then minimize. Free of the state so the arithmetic can be
/// asserted without a window.
fn header_button_at(loc: Point<f64, Logical>, width: u32) -> Option<HeaderButton> {
    let width = width as f64;
    let button = BUTTON_WIDTH as f64;
    if loc.y < 0.0 || loc.y >= HEADER_BAR_HEIGHT as f64 || loc.x < 0.0 || loc.x > width {
        return None;
    }
    // A header narrower than its own three buttons has no button to hit. The
    // minimum size makes that unreachable, but without this every point would
    // be the close button.
    if width < button * 3.0 {
        return None;
    }
    if loc.x >= width - button {
        Some(HeaderButton::Close)
    } else if loc.x >= width - button * 2.0 {
        Some(HeaderButton::Maximize)
    } else if loc.x >= width - button * 3.0 {
        Some(HeaderButton::Minimize)
    } else {
        None
    }
}

/// The button a release should act on.
///
/// A press arms a button; the release has to land on that same one. Neither a
/// release on a neighbour nor a release after the pointer left the decoration
/// is a click on anything.
fn confirmed_button(
    pressed: Option<HeaderButton>,
    loc: Option<Point<f64, Logical>>,
    width: u32,
) -> Option<HeaderButton> {
    let pressed = pressed?;
    (header_button_at(loc?, width) == Some(pressed)).then_some(pressed)
}

impl HeaderBar {
    pub fn pointer_enter(&mut self, loc: Point<f64, Logical>) {
        self.pointer_loc = Some(loc);
    }

    pub fn pointer_leave(&mut self) {
        self.pointer_loc = None;
        // A press that has left the decoration is no longer a click on
        // anything; letting go out here must not fire the button it began on.
        self.pressed_button = None;
    }

    /// Start dragging `window` from its title bar.
    ///
    /// Records the pointer's position in the global compositor space; each following
    /// motion moves the window by exactly the delta the pointer moved since here.
    ///
    /// The drag lives on [`AnvilState`] and is driven from the compositor's input
    /// path with the pointer's true global position, so it keeps tracking the
    /// pointer no matter which surface is under the cursor, and only ends when
    /// the pointer button is released.
    pub fn start_drag<B: Backend>(
        &mut self,
        state: &mut AnvilState<B>,
        window: &WindowElement,
        window_origin: Point<i32, Logical>,
    ) {
        let Some(start_pointer) = self.pointer_loc else {
            tracing::debug!(?window_origin, "SSD drag start skipped: no pointer location");
            return;
        };
        let start_global = window_origin.to_f64() + start_pointer;
        tracing::debug!(
            ?window_origin,
            ?start_pointer,
            ?start_global,
            "SSD drag started"
        );
        // A transition started on the first motion — a snapped window restoring
        // as it is dragged out — carries the window from there; the drag aims it
        // rather than moving the window itself. Reset any stale preview so the
        // dwell starts fresh from the first motion.
        state.dragging_window = Some(window.clone());
        state.clear_snap_preview();
        let suppress_snap = state
            .snap_zone_at(start_global, Some(window))
            .map(|target| super::grabs::suppress_start_zone(target.zone));
        state.ssd_drag = Some(SSDDrag {
            window: window.clone(),
            start_global,
            start_origin: window_origin,
            snap_target: None,
            suppress_snap,
            pickup_recorded: false,
        });
    }

    /// A press on the decoration.
    ///
    /// A press on one of the three buttons arms it. The action belongs to the
    /// release, and only if the pointer is still on that button then — see
    /// [`HeaderBar::released`]. A press anywhere else on the titlebar starts a
    /// drag there and then, or asks a maximized window to come out of maximize.
    pub fn clicked<BackendData: Backend>(
        &mut self,
        seat: &Seat<AnvilState<BackendData>>,
        state: &mut AnvilState<BackendData>,
        window: &WindowElement,
        serial: Serial,
        button: u32,
    ) {
        // The decoration is a left-button surface: a right click on a titlebar
        // is not a close, and never was the client's.
        if button != BTN_LEFT {
            return;
        }
        let Some(loc) = self.pointer_loc else {
            return;
        };
        if !self.pointer_is_in_header() {
            return;
        }
        if let Some(pressed) = self.button_at(loc) {
            self.pressed_button = Some(pressed);
            return;
        }
        self.pressed_button = None;
        match window.0.underlying_surface() {
            WindowSurface::Wayland(w) => {
                let maximized =
                    w.with_pending_state(|state| state.states.contains(xdg_toplevel::State::Maximized));
                if maximized {
                    let seat = seat.clone();
                    let toplevel = w.clone();
                    state
                        .handle
                        .insert_idle(move |data| data.move_request_xdg(&toplevel, &seat, serial));
                } else if let Some(origin) = state.space.element_location(window) {
                    self.start_drag(state, window, origin);
                }
            }
            #[cfg(feature = "xwayland")]
            WindowSurface::X11(w) => {
                if w.is_maximized() {
                    let window = w.clone();
                    state
                        .handle
                        .insert_idle(move |data| data.move_request_x11(&window));
                } else if let Some(origin) = state.space.element_location(window) {
                    self.start_drag(state, window, origin);
                }
            }
        };
    }

    /// The release of a press: run the armed button's action, but only if the
    /// pointer is still on that button.
    ///
    /// The press chose the button, and the release confirms it. Sliding onto a
    /// neighbour and letting go does nothing, and so does letting go outside
    /// the button. `take` comes first, so every release disarms: a press can
    /// never be left over to fire later.
    pub fn released<BackendData: Backend>(
        &mut self,
        state: &mut AnvilState<BackendData>,
        window: &WindowElement,
    ) {
        // Disarm first, whatever happens: a press can never be left over to
        // fire on a later release.
        let pressed = self.pressed_button.take();
        if let Some(pressed) = confirmed_button(pressed, self.pointer_loc, self.width) {
            pressed.activate(state, window);
        }
    }

    /// Which decoration button a window-relative point is on, if any.
    fn button_at(&self, loc: Point<f64, Logical>) -> Option<HeaderButton> {
        header_button_at(loc, self.width)
    }

    pub fn touch_down<BackendData: Backend>(
        &mut self,
        _seat: &Seat<AnvilState<BackendData>>,
        state: &mut AnvilState<BackendData>,
        window: &WindowElement,
        _serial: Serial,
    ) {
        let Some(loc) = self.pointer_loc else {
            return;
        };
        if !self.pointer_is_in_header() {
            return;
        }
        // A touch on a button is armed exactly like a press, and acts when it
        // lifts — still on that button, or not at all.
        if let Some(pressed) = self.button_at(loc) {
            self.pressed_button = Some(pressed);
            return;
        }
        self.pressed_button = None;
        if let Some(origin) = state.space.element_location(window) {
            self.start_drag(state, window, origin);
        }
    }

    pub fn touch_up<BackendData: Backend>(
        &mut self,
        _seat: &Seat<AnvilState<BackendData>>,
        state: &mut AnvilState<BackendData>,
        window: &WindowElement,
    ) {
        state.end_ssd_drag();
        self.released(state, window);
    }

    pub fn redraw(
        &mut self,
        width: u32,
        content_size: Size<i32, Logical>,
        focused: bool,
        title: Option<&str>,
    ) {
        if width == 0 {
            self.width = 0;
            return;
        }

        // The title sits on the left, in the space the three buttons leave.
        let max_title_width =
            (width as i32 - BUTTON_WIDTH as i32 * 3 - 2 * TITLE_PADDING).max(0);
        let title_color = if focused {
            TITLE_COLOR
        } else {
            TITLE_COLOR_UNFOCUSED
        };
        if let Some(title) = title
            && (title != self.title
                || max_title_width != self.title_max_width
                || focused != self.focused)
        {
            self.title.clear();
            self.title.push_str(title);
            self.title_max_width = max_title_width;
            match crate::text::rasterize(title, max_title_width, HEADER_BAR_HEIGHT, title_color) {
                Some((buffer, size)) => {
                    self.title_buffer = buffer;
                    self.title_width = size.w;
                }
                None => {
                    self.title_width = 0;
                }
            }
        }

        // One colour and one transparency for the whole chrome, focused or not: the
        // titlebar and the three strips are the same surface, and a step between them
        // would be a seam along the window's own edge.
        let bg = CHROME_COLOR;
        let frame = bg;

        self.background
            .update((width as i32, HEADER_BAR_HEIGHT), bg);

        let content_width = content_size.w.max(0) as u32;
        let content_height = content_size.h.max(0) as u32;
        self.borders.width = content_width;
        self.borders.height = content_height;
        let ring_w = (content_width + 2 * BORDER_WIDTH as u32) as i32;
        let ring_h = content_height as i32;
        self.borders.bottom.update((ring_w, BORDER_WIDTH), frame);
        self.borders.left.update((BORDER_WIDTH, ring_h), frame);
        self.borders.right.update((BORDER_WIDTH, ring_h), frame);

        let mut needs_redraw_buttons = false;
        if width != self.width {
            needs_redraw_buttons = true;
            self.width = width;
        }
        if focused != self.focused {
            needs_redraw_buttons = true;
            self.focused = focused;
            // The glyphs are what says which window is in use, so they are
            // written again at the new strength — the fill does not move.
            let icons = if focused {
                ICON_COLOR
            } else {
                ICON_COLOR_UNFOCUSED
            };
            let (w, h) = (ICON_SIZE as u32, ICON_SIZE as u32);
            self.close_icon = xbm_icon(&CLOSE_ICON, w, h, icons);
            self.maximize_icon = xbm_icon(&MAXIMIZE_ICON, w, h, icons);
            self.minimize_icon = xbm_icon(&MINIMIZE_ICON, w, h, icons);
            self.restore_icon = xbm_icon(&RESTORE_ICON, w, h, icons);
        }

        if self
            .pointer_loc
            .map(|l| {
                l.x < 0.0
                    || l.x > self.width as f64
                    || l.y < 0.0
                    || l.y >= HEADER_BAR_HEIGHT as f64
            })
            .unwrap_or(false)
        {
            self.pointer_loc = None;
        }

        if self
            .pointer_loc
            .as_ref()
            .map(|l| l.x >= (width.saturating_sub(BUTTON_WIDTH)) as f64)
            .unwrap_or(false)
            && (needs_redraw_buttons || !self.close_button_hover)
        {
            self.close_button
                .update((BUTTON_WIDTH as i32, BUTTON_HEIGHT as i32), BUTTON_HOVER_COLOR);
            self.close_button_hover = true;
        } else if !self
            .pointer_loc
            .as_ref()
            .map(|l| l.x >= (width.saturating_sub(BUTTON_WIDTH)) as f64)
            .unwrap_or(false)
            && (needs_redraw_buttons || self.close_button_hover)
        {
            self.close_button
                .update((BUTTON_WIDTH as i32, BUTTON_HEIGHT as i32), bg);
            self.close_button_hover = false;
        }

        if self
            .pointer_loc
            .as_ref()
            .map(|l| {
                l.x < (width.saturating_sub(BUTTON_WIDTH)) as f64 && l.x >= (width.saturating_sub(BUTTON_WIDTH * 2)) as f64
            })
            .unwrap_or(false)
            && (needs_redraw_buttons || !self.maximize_button_hover)
        {
            self.maximize_button
                .update((BUTTON_WIDTH as i32, BUTTON_HEIGHT as i32), BUTTON_HOVER_COLOR);
            self.maximize_button_hover = true;
        } else if !self
            .pointer_loc
            .as_ref()
            .map(|l| {
                l.x < (width.saturating_sub(BUTTON_WIDTH)) as f64 && l.x >= (width.saturating_sub(BUTTON_WIDTH * 2)) as f64
            })
            .unwrap_or(false)
            && (needs_redraw_buttons || self.maximize_button_hover)
        {
            self.maximize_button
                .update((BUTTON_WIDTH as i32, BUTTON_HEIGHT as i32), bg);
            self.maximize_button_hover = false;
        }

        if self
            .pointer_loc
            .as_ref()
            .map(|l| {
                l.x < (width.saturating_sub(BUTTON_WIDTH * 2)) as f64 && l.x >= (width.saturating_sub(BUTTON_WIDTH * 3)) as f64
            })
            .unwrap_or(false)
            && (needs_redraw_buttons || !self.minimize_button_hover)
        {
            self.minimize_button
                .update((BUTTON_WIDTH as i32, BUTTON_HEIGHT as i32), BUTTON_HOVER_COLOR);
            self.minimize_button_hover = true;
        } else if !self
            .pointer_loc
            .as_ref()
            .map(|l| {
                l.x < (width.saturating_sub(BUTTON_WIDTH * 2)) as f64 && l.x >= (width.saturating_sub(BUTTON_WIDTH * 3)) as f64
            })
            .unwrap_or(false)
            && (needs_redraw_buttons || self.minimize_button_hover)
        {
            self.minimize_button
                .update((BUTTON_WIDTH as i32, BUTTON_HEIGHT as i32), bg);
            self.minimize_button_hover = false;
        }
    }
}

impl<R: Renderer> AsRenderElements<R> for HeaderBar {
    type RenderElement = SolidColorRenderElement;

    fn render_elements<C: From<Self::RenderElement>>(
        &self,
        _renderer: &mut R,
        location: Point<i32, Physical>,
        scale: Scale<f64>,
        alpha: f32,
    ) -> Vec<C> {
        let button_offset: Point<i32, Logical> = Point::from((BUTTON_WIDTH as i32, 0));

        // Only draw a button's background while it is hovered: otherwise it is
        // the same color as the bar and drawing it as a separate opaque rect
        // makes it show through as a rectangle whenever the whole frame is faded
        // out (each element is alpha-composited independently).
        let mut vec: Vec<C> = Vec::new();
        if self.close_button_hover {
            vec.push(
                SolidColorRenderElement::from_buffer(
                    &self.close_button,
                    location + (Point::from((self.width as i32, 0)) - button_offset)
                        .to_physical_precise_round(scale),
                    scale,
                    alpha,
                    Kind::Unspecified,
                )
                .into(),
            );
        }
        if self.maximize_button_hover {
            vec.push(
                SolidColorRenderElement::from_buffer(
                    &self.maximize_button,
                    location + (Point::from((self.width as i32, 0)) - button_offset.upscale(2))
                        .to_physical_precise_round(scale),
                    scale,
                    alpha,
                    Kind::Unspecified,
                )
                .into(),
            );
        }
        if self.minimize_button_hover {
            vec.push(
                SolidColorRenderElement::from_buffer(
                    &self.minimize_button,
                    location + (Point::from((self.width as i32, 0)) - button_offset.upscale(3))
                        .to_physical_precise_round(scale),
                    scale,
                    alpha,
                    Kind::Unspecified,
                )
                .into(),
            );
        }
        vec.push(
            SolidColorRenderElement::from_buffer(&self.background, location, scale, alpha, Kind::Unspecified)
                .into(),
        );
        vec
    }
}

impl<R: Renderer> AsRenderElements<R> for Borders {
    type RenderElement = SolidColorRenderElement;

    fn render_elements<C: From<Self::RenderElement>>(
        &self,
        _renderer: &mut R,
        location: Point<i32, Physical>,
        scale: Scale<f64>,
        alpha: f32,
    ) -> Vec<C> {
        let cw = self.width as i32;
        let ch = self.height as i32;
        let h = HEADER_BAR_HEIGHT;

        vec![
            SolidColorRenderElement::from_buffer(
                &self.left,
                location + Point::from((0, h)).to_physical_precise_round(scale),
                scale,
                alpha,
                Kind::Unspecified,
            )
            .into(),
            SolidColorRenderElement::from_buffer(
                &self.right,
                location + Point::from((cw + BORDER_WIDTH, h)).to_physical_precise_round(scale),
                scale,
                alpha,
                Kind::Unspecified,
            )
            .into(),
            SolidColorRenderElement::from_buffer(
                &self.bottom,
                location + Point::from((0, h + ch)).to_physical_precise_round(scale),
                scale,
                alpha,
                Kind::Unspecified,
            )
            .into(),
        ]
    }
}

impl WindowElement {
    pub fn decoration_state(&self) -> RefMut<'_, WindowState> {
        self.user_data().insert_if_missing(|| {
            RefCell::new(WindowState {
                is_ssd: false,
                restore: None,
                snap: None,
                pickup: None,
                relative: None,
                animation: None,
                visibility: VisibilityState::default(),
                last_frame: None,
                panel_id: None,
                panel_pinned: false,
                lock_pinned: false,
                content_generation: 0,
                center_when_sized: false,
                center_area: None,
                previewed_generation: None,
                header_bar: HeaderBar {
                    pointer_loc: None,
                    width: 0,
                    fullscreen: false,
                    focused: false,
                    close_button_hover: false,
                    maximize_button_hover: false,
                    minimize_button_hover: false,
                    pressed_button: None,
                    background: SolidColorBuffer::default(),
                    close_button: SolidColorBuffer::default(),
                    maximize_button: SolidColorBuffer::default(),
                    minimize_button: SolidColorBuffer::default(),
                    borders: Borders {
                        bottom: SolidColorBuffer::default(),
                        left: SolidColorBuffer::default(),
                        right: SolidColorBuffer::default(),
                        width: 0,
                        height: 0,
                    },
                    // Born unfocused, like the rest of the state: the first
                    // redraw writes them at the strength for whatever the window
                    // turns out to be.
                    close_icon: xbm_icon(
                        &CLOSE_ICON,
                        ICON_SIZE as u32,
                        ICON_SIZE as u32,
                        ICON_COLOR_UNFOCUSED,
                    ),
                    maximize_icon: xbm_icon(
                        &MAXIMIZE_ICON,
                        ICON_SIZE as u32,
                        ICON_SIZE as u32,
                        ICON_COLOR_UNFOCUSED,
                    ),
                    minimize_icon: xbm_icon(
                        &MINIMIZE_ICON,
                        ICON_SIZE as u32,
                        ICON_SIZE as u32,
                        ICON_COLOR_UNFOCUSED,
                    ),
                    restore_icon: xbm_icon(
                        &RESTORE_ICON,
                        ICON_SIZE as u32,
                        ICON_SIZE as u32,
                        ICON_COLOR_UNFOCUSED,
                    ),
                    title: String::new(),
                    title_buffer: MemoryRenderBuffer::default(),
                    title_width: 0,
                    title_max_width: -1,
                },
            })
        });

        self.user_data()
            .insert_if_missing(GhostState::default);

        self.user_data()
            .get::<RefCell<WindowState>>()
            .unwrap()
            .borrow_mut()
    }

    /// Run `f` with a short-lived borrow of the decoration state. Prefer this
    /// over holding a `decoration_state()` result across other calls: any
    /// callback that reads the state again (e.g. `is_ssd`, `geometry`) would
    /// otherwise re-enter the `RefCell` and panic.
    pub fn with_state<R>(&self, f: impl FnOnce(&mut WindowState) -> R) -> R {
        f(&mut self.decoration_state())
    }

    /// The ghost tracking for this window, if its decoration state was ever set
    /// up. Returns `None` before the first `decoration_state()` call.
    fn ghost_state(&self) -> Option<&GhostState> {
        self.user_data().get::<GhostState>()
    }

    /// Whether the client is gone and the window is being drawn from its cached
    /// frame for the remainder of its close transition.
    pub fn is_ghosting(&self) -> bool {
        self.ghost_state().is_some_and(GhostState::is_active)
    }

    /// The cached frame size, while ghosting.
    pub fn ghost_size(&self) -> Option<Size<i32, Logical>> {
        self.ghost_state().and_then(GhostState::size)
    }

    /// Turn a window whose client is gone into a self-contained closing ghost.
    /// The window stays in the space (via `IsAlive`) until the transition ends.
    pub fn begin_ghost(&self, size: Size<i32, Logical>) {
        self.user_data().insert_if_missing(GhostState::default);
        self.user_data().get::<GhostState>().unwrap().begin(size);
    }

    /// Stop ghosting; the window is no longer retained by `IsAlive`.
    pub fn end_ghost(&self) {
        if let Some(ghost) = self.ghost_state() {
            ghost.end();
        }
    }

    pub fn set_ssd(&self, ssd: bool) {
        self.decoration_state().is_ssd = ssd;
    }

    pub fn is_ssd(&self) -> bool {
        self.decoration_state().is_ssd
    }

    /// Whether the window is tiled into a snap zone.
    pub fn is_snapped(&self) -> bool {
        self.decoration_state().is_snapped()
    }

    /// Whether the window is fullscreen.
    pub fn is_fullscreen(&self) -> bool {
        self.decoration_state().header_bar.fullscreen
    }

    /// The floating geometry recorded for the window's snap group, if any.
    /// Reads the field and releases the state borrow before returning, so
    /// callers can safely follow up with other `decoration_state()` reads.
    pub fn snap_floating(&self) -> Option<RelativeGeometry> {
        self.decoration_state().snap.map(|snap| snap.floating)
    }

    /// Take the place a drag picked this window up from. A drag records one
    /// place, so this is what consumes it.
    pub fn take_pickup(&self) -> Option<RelativeGeometry> {
        self.decoration_state().pickup.take()
    }

    /// The divider grid shared by the window's snap group, if any.
    pub fn snap_grid(&self) -> Option<SnapGrid> {
        self.decoration_state().snap.map(|snap| snap.grid)
    }

    /// Mark a freshly mapped window so its open transition starts as soon as it
    /// has content to show.
    pub fn begin_open(&self) {
        let mut state = self.decoration_state();
        if state.visibility.animation.is_none() && !state.visibility.closing {
            state.visibility.open_pending = true;
        }
    }

    /// Request that the window close: it fades and grows out, and the client is
    /// told to close once the transition completes.
    pub fn begin_close(&self) {
        let mut state = self.decoration_state();
        if state.visibility.closing {
            return;
        }
        state.visibility.closing = true;
        state.visibility.open_pending = false;
        state.visibility.minimizing = false;
        state.visibility.animation = Some(VisibilityAnimation::close());
        // Drop the titlebar hover highlight so it doesn't linger (and fade as a
        // rectangle) while the window closes.
        state.header_bar.pointer_loc = None;
    }

    /// Start shrinking and fading the window towards `target` (the panel).
    ///
    /// The window stays mapped while this plays, so it can still be drawn. The
    /// minimize request unmaps it when the animation finishes.
    pub fn begin_minimize(&self, target: Point<f64, Logical>) {
        let mut state = self.decoration_state();
        if state.visibility.closing {
            return;
        }
        // If a transition is already on screen (a restore, or an opening
        // window), carry on from where it is rather than jumping to full size
        // and starting over.
        let from = state
            .visibility
            .animation
            .as_ref()
            .map(|animation| animation.sample(Instant::now()))
            .map(|(alpha, scale, _)| (alpha, scale));
        state.visibility.open_pending = false;
        state.visibility.minimizing = true;
        state.visibility.animation = Some(match from {
            Some((alpha, scale)) => VisibilityAnimation::minimize_from(target, alpha, scale),
            None => VisibilityAnimation::minimize(target),
        });
        // The titlebar is no longer being pointed at while the window leaves.
        state.header_bar.pointer_loc = None;
    }

    /// Grow and fade the window back in from `target` (the panel).
    pub fn begin_restore(&self, target: Point<f64, Logical>) {
        let mut state = self.decoration_state();
        if state.visibility.closing {
            return;
        }
        // Reversing a minimize starts from the size and opacity it has reached;
        // coming back from the minimized list starts fully shrunk and hidden.
        let reversing = state.visibility.minimizing;
        state.visibility.open_pending = false;
        state.visibility.minimizing = false;
        state.visibility.animation = Some(if reversing {
            let (alpha, scale) = state
                .visibility
                .animation
                .as_ref()
                .map(|animation| animation.sample(Instant::now()))
                .map(|(alpha, scale, _)| (alpha, scale))
                .unwrap_or((0.0, MINIMIZE_SCALE));
            VisibilityAnimation::restore_from(target, alpha, scale)
        } else {
            VisibilityAnimation::restore(target)
        });
    }

    /// Stop a minimize that has not finished yet, leaving the window mapped.
    pub fn cancel_minimize(&self) {
        let mut state = self.decoration_state();
        state.visibility.minimizing = false;
        if state
            .visibility
            .animation
            .as_ref()
            .is_some_and(|animation| animation.kind() == VisibilityKind::Minimize)
        {
            state.visibility.animation = None;
        }
    }

    /// Whether the window is currently playing its minimize transition.
    pub fn is_minimizing(&self) -> bool {
        self.decoration_state().visibility.minimizing
    }

    /// Whether the window is growing back in from the panel.
    pub fn is_restoring(&self) -> bool {
        self.decoration_state()
            .visibility
            .animation
            .as_ref()
            .is_some_and(|animation| animation.kind() == VisibilityKind::Restore)
    }

    /// Whether a close has been requested for this window.
    pub fn is_closing(&self) -> bool {
        self.decoration_state().visibility.closing
    }

    /// The opacity, scale, and pivot the window should be drawn with right now.
    /// The pivot is `None` for an open/close transition (scale about the window
    /// center) and `Some` for one heading to or from the panel.
    pub fn visibility(&self) -> Option<(f32, f64, Option<Point<f64, Logical>>)> {
        let state = self.decoration_state();
        state
            .visibility
            .animation
            .as_ref()
            .map(|animation| animation.sample(Instant::now()))
    }

    /// The last committed buffer of the whole window, if any.
    pub fn last_frame(&self) -> Option<LastFrame> {
        self.decoration_state().last_frame.clone()
    }

    /// Record the buffer the client just committed, keeping it alive so an
    /// app-triggered close can be rendered from it.
    pub fn set_last_frame(&self, frame: LastFrame) {
        self.decoration_state().last_frame = Some(frame);
    }

    pub fn is_maximized(&self) -> bool {
        if self.is_ghosting() {
            return false;
        }
        match self.0.underlying_surface() {
            WindowSurface::Wayland(w) => {
                w.with_pending_state(|state| state.states.contains(xdg_toplevel::State::Maximized))
            }
            #[cfg(feature = "xwayland")]
            WindowSurface::X11(w) => w.is_maximized(),
            #[cfg(not(feature = "xwayland"))]
            _ => false,
        }
    }

    /// Whether this window currently holds the seat's focus, used to tint the
    /// decorations. The active element is tracked by [`Space`] via
    /// `SpaceElement::set_activate`.
    pub fn is_activated(&self) -> bool {
        if self.is_ghosting() {
            return false;
        }
        match self.0.underlying_surface() {
            WindowSurface::Wayland(w) => {
                w.with_pending_state(|state| state.states.contains(xdg_toplevel::State::Activated))
            }
            #[cfg(feature = "xwayland")]
            WindowSurface::X11(w) => w.is_activated(),
            #[cfg(not(feature = "xwayland"))]
            _ => false,
        }
    }

    /// The committed content size from the surface state. For server-decorated
    /// windows the surface bbox is used (it tracks the committed buffer); for
    /// client-decorated windows the declared geometry is used.
    pub fn committed_content_size(&self) -> Size<i32, Logical> {
        if self.is_ssd() {
            self.0.bbox().size
        } else {
            SpaceElement::geometry(&self.0).size
        }
    }

    /// The content size that should be displayed.
    ///
    /// During an interactive resize this is the snapshot captured by the last
    /// commit that produced the displayed buffer, never the requested size. The
    /// pointer only drives configure requests; it can never advance what is
    /// drawn. This keeps the SSD frame and the client buffer as one visual
    /// state.
    pub fn resize_content_size(&self) -> Size<i32, Logical> {
        // A ghost has no live surface to query.
        if let Some(size) = self.ghost_size() {
            return size;
        }
        if let Some(size) = self.resize_committed_size() {
            return size;
        }
        self.committed_content_size()
    }

    fn resize_committed_size(&self) -> Option<Size<i32, Logical>> {
        // Only Wayland toplevels commit through `handle_toplevel_commit`, where
        // the snapshot is captured. X11 has no such hook, so keep using its live
        // surface extent.
        #[cfg(feature = "xwayland")]
        if matches!(self.0.underlying_surface(), WindowSurface::X11(_)) {
            return None;
        }
        let surface = self.wl_surface()?;
        with_states(&surface, |states| {
            let data = states.data_map.get::<RefCell<SurfaceData>>()?;
            let data = data.borrow();
            match &data.resize_state {
                ResizeState::Resizing(resize)
                | ResizeState::WaitingForFinalAck(resize, _)
                | ResizeState::WaitingForCommit(resize) => Some(resize.committed_size),
                ResizeState::NotResizing => None,
            }
        })
    }

    /// Returns the resize edge for a window-relative point, if the window can be
    /// interactively resized there.
    pub fn resize_edge_at(&self, point: Point<f64, Logical>) -> Option<ResizeEdge> {
        // Resolve everything that reads the decoration state before borrowing
        // it, so the two borrows can't overlap.
        let is_ssd = self.is_ssd();
        let size = self.geometry().size;
        let maximized = self.is_maximized();
        let state = self.decoration_state();
        if state.header_bar.fullscreen {
            return None;
        }
        // A plain maximized window (not part of a snap group) has no grip. A
        // snapped window keeps its grip, because dragging it is what drives the
        // compositor-owned group resize.
        if maximized && !state.is_snapped() {
            return None;
        }
        if is_ssd {
            state.header_bar.resize_edge(point, size)
        } else {
            // CSD windows in a snap group get an invisible compositor edge band
            // so a drag on their border starts the unified group resize (the
            // client, told it is maximized, won't resize itself).
            state.snap_zone()?;
            resize_edge_band(point, size)
        }
    }
}

impl<B: Backend> AnvilState<B> {
    pub fn end_ssd_drag(&mut self) {
        if let Some(drag) = self.ssd_drag.take() {
            // Any restore transition in flight is aimed at the drop and left to
            // finish it, the same as for the client-initiated move grabs.
            self.dragging_window = None;
            // Releasing in a zone snaps, whether or not the preview had time
            // to appear: the dwell only delays the preview.
            self.clear_snap_preview();
            match drag.snap_target {
                Some(target) => {
                    // Deferred: this may run while the window's decoration state
                    // is borrowed (e.g. from the touch/tablet target handlers),
                    // and `apply_snap` needs to borrow it.
                    let window = drag.window;
                    self.handle.insert_idle(move |data| {
                        data.apply_snap(&window, &target);
                        data.forget_pickup(&window);
                    });
                }
                _ => {
                    // Dropped where it stood, so the place it came from is no
                    // longer a place to put it back to.
                    self.forget_pickup(&drag.window);
                }
            }
            tracing::debug!("SSD drag ended");
        }
    }

    /// Move the window being dragged so it tracks the pointer's current global
    /// position. `global` is the authoritative pointer position in compositor
    /// space, so this keeps working no matter which surface the cursor is over.
    pub fn update_ssd_drag_position(&mut self, global: Point<f64, Logical>) {
        let Some(mut drag) = self.ssd_drag.clone() else {
            return;
        };

        // Where the hand picked the window up, recorded before the snap it may
        // be leaving is taken below and before the window is moved. Read here
        // rather than at drag start, which runs with the window's decoration
        // state already borrowed: only this first motion has a window that has
        // not moved yet.
        if !drag.pickup_recorded {
            self.remember_pickup(&drag.window);
            if let Some(active) = self.ssd_drag.as_mut() {
                active.pickup_recorded = true;
            }
        }

        if self.space.element_location(&drag.window).is_none() {
            self.ssd_drag = None;
            self.clear_snap_preview();
            return;
        }

        // A tiled window pops back to its floating size as soon as the drag
        // actually moves. Done here (not at drag start) because `start_drag`
        // runs while the window's decoration state is already borrowed.
        let snap_restore = drag.window.decoration_state().snap.take();
        if let Some(snap) = snap_restore
            && let Some((_, content)) = super::absolute_geometry(&self.space, &drag.window, snap.floating)
        {
            let decorated_size = self
                .space
                .element_geometry(&drag.window)
                .map(|geo| geo.size)
                .unwrap_or_default();
            let restored = super::xdg::restore_drag_location(
                drag.start_origin,
                decorated_size,
                drag.start_global,
                Some(content),
                drag.window.is_ssd(),
            );
            self.restore_snapped(&drag.window, restored, content);
            drag.start_origin = restored;
            if let Some(active) = self.ssd_drag.as_mut() {
                active.start_origin = restored;
            }
        }

        let delta = global - drag.start_global;
        let new_origin = drag.start_origin + delta.to_i32_round();
        let new_origin =
            super::clamp_window_position(&self.space, &drag.window, global, new_origin);
        // As for the client-initiated grabs: a transition in flight owns the
        // position and is aimed at where the drag wants the window.
        if !self.aim_restore_animation(&drag.window, new_origin.to_f64()) {
            self.space.map_element(drag.window.clone(), new_origin, true);
        }

        // Track the snap target under the pointer and show its preview. The
        // zone the drag began in is ignored until the hand has left it, so a
        // window whose titlebar starts against the panel does not maximize on
        // the first pixel of movement.
        let target = self.snap_zone_at(global, Some(&drag.window));
        let target = super::grabs::suppress_snap(target, &mut drag.suppress_snap);
        self.note_snap_target(target.clone());
        if let Some(active) = self.ssd_drag.as_mut() {
            active.snap_target = target;
            active.suppress_snap = drag.suppress_snap;
        }

        tracing::trace!(?global, ?new_origin, "SSD drag moved window");
    }

    /// Record the start of an SSD resize and return the initial window location,
    /// content size, and global pointer location used to drive the grab.
    fn prepare_ssd_resize(
        &mut self,
        window: &WindowElement,
        edges: ResizeEdge,
        window_relative_location: Point<f64, Logical>,
    ) -> Option<(
        Point<i32, Logical>,
        Size<i32, Logical>,
        Point<f64, Logical>,
        Option<Rectangle<i32, Logical>>,
    )> {
        if !window.alive() || edges.is_empty() {
            return None;
        }
        // An interactive resize takes over from any in-flight transition. A
        // snapped window stays in its group while resized, so `snap_restore`
        // (and the restore icon) is kept; only moving breaks the snap.
        window.decoration_state().animation = None;
        let snap_area = self.snap_area_for(window);
        let initial_window_location = self.space.element_location(window)?;
        // Resizing works in surface (content) coordinates, so ignore the
        // decoration bounds that `SpaceElement::geometry` adds.
        let initial_window_size = window.resize_content_size();
        let pointer_location = initial_window_location.to_f64() + window_relative_location;

        if let Some(surface) = window.wl_surface() {
            with_states(&surface, |states| {
                if let Some(data) = states.data_map.get::<RefCell<SurfaceData>>() {
                    data.borrow_mut().resize_state = ResizeState::Resizing(ResizeData::new(
                        edges,
                        initial_window_location,
                        initial_window_size,
                    ));
                }
            });
        }

        Some((
            initial_window_location,
            initial_window_size,
            pointer_location,
            snap_area,
        ))
    }

    /// Begin an interactive pointer resize of an SSD window from one of its edges.
    ///
    /// The grab is installed from an idle callback because button handling runs
    /// while the pointer's internal lock is held; calling `set_grab` directly
    /// from the button callback would deadlock.
    pub fn start_ssd_resize(
        &mut self,
        window: WindowElement,
        edges: ResizeEdge,
        serial: Serial,
        button: u32,
        window_relative_location: Point<f64, Logical>,
    ) {
        let Some((initial_window_location, initial_window_size, pointer_location, snap_area)) =
            self.prepare_ssd_resize(&window, edges, window_relative_location)
        else {
            return;
        };

        let mut resize = ResizeGrabState::new(
            window,
            edges,
            initial_window_location,
            initial_window_size,
            pointer_location,
        );
        resize.set_snap_area(snap_area);
        let mut grab = PointerResizeSurfaceGrab {
            start_data: PointerGrabStartData {
                focus: None,
                button,
                location: pointer_location,
            },
            resize,
        };

        // `Focus::Clear` resets the cursor to the default arrow, so restore the
        // resize cursor afterwards and hold it until the button is released.
        let cursor = CursorImageStatus::Named(resize_cursor(edges));
        let seat = self.seat.clone();
        self.handle.insert_idle(move |data| {
            let Some(pointer) = seat.get_pointer() else {
                return;
            };
            // The idle is a frame away, and a quick flick can press and release
            // before it runs. Installing the grab with the button already up
            // would leave it live: the next pointer motion — even hovering back
            // onto the window — would drive a resize the hand never asked for.
            // Settle the resize at the place the release happened instead.
            if !data.pointer_pressed.contains(&button) {
                if let Some(location) = data.pointer_released_at {
                    grab.resize.update_pointer(location);
                }
                if grab.resize.on_frame(data) {
                    grab.resize.finish(data, serial);
                }
                return;
            }
            pointer.set_grab(data, grab, serial, Focus::Clear);
            data.cursor_status = cursor;
        });
    }

    /// Begin an interactive touch resize of an SSD window from one of its edges.
    ///
    /// Like the pointer variant, the grab is installed from an idle callback to
    /// avoid deadlocking on the touch handle's internal lock.
    pub fn start_ssd_touch_resize(
        &mut self,
        window: WindowElement,
        edges: ResizeEdge,
        serial: Serial,
        slot: TouchSlot,
        window_relative_location: Point<f64, Logical>,
    ) {
        let Some((initial_window_location, initial_window_size, pointer_location, snap_area)) =
            self.prepare_ssd_resize(&window, edges, window_relative_location)
        else {
            return;
        };

        let mut resize = ResizeGrabState::new(
            window,
            edges,
            initial_window_location,
            initial_window_size,
            pointer_location,
        );
        resize.set_snap_area(snap_area);
        let grab = TouchResizeSurfaceGrab {
            start_data: TouchGrabStartData {
                focus: None,
                slot,
                location: pointer_location,
            },
            resize,
        };

        let seat = self.seat.clone();
        self.handle.insert_idle(move |data| {
            if let Some(touch) = seat.get_touch() {
                touch.set_grab(data, grab, serial);
            }
        });
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_chrome_is_the_bars_grey_a_step_more_solid_than_its_fill() {
        // The colour is the bar's, exactly: a window's chrome and the bar are one surface
        // in two places, and this is the one place that could drift from it without
        // anything noticing.
        //
        // The transparency is not. The bar is a strip at the edge of the screen; the chrome
        // is a surface in the middle of the wallpaper, and at the bar's own number it read
        // as part of the desktop rather than as a window.
        let bar_alpha = crate::shell::BAR_PANEL_ALPHA;
        assert!(
            CHROME_ALPHA > bar_alpha,
            "{CHROME_ALPHA} is no more solid than the bar's {bar_alpha}"
        );
        assert!(
            (0.5..=1.0).contains(&CHROME_ALPHA),
            "{CHROME_ALPHA} is not a transparency, it is a fog"
        );
        // The grey is the panel's too, not merely a transparency that matches:
        // a window's chrome and the bar are one surface.
        let (r, g, b) = crate::shell::BAR_PANEL;
        assert_eq!(
            [CHROME_COLOR[0], CHROME_COLOR[1], CHROME_COLOR[2]],
            [r as f32 / 255.0, g as f32 / 255.0, b as f32 / 255.0],
            "the chrome's own colour drifted from the panel's"
        );
        assert_eq!(CHROME_COLOR[3], CHROME_ALPHA);
        // A hovered button's patch is thinned with the bar it sits on: an opaque
        // patch on a see-through bar reads as a hole in it.
        assert_eq!(BUTTON_HOVER_COLOR[3], CHROME_ALPHA);
        // The chrome does not change with focus — there is no second colour for
        // it to be — so what says which window is in use is the writing on it.
        assert_eq!(TITLE_COLOR[3], 1.0);
        assert_eq!(ICON_COLOR[3], 1.0);
        assert!(
            TITLE_COLOR_UNFOCUSED[3] < 1.0 && ICON_COLOR_UNFOCUSED[3] < 1.0,
            "an unfocused window's writing is not sitting back"
        );
        assert_eq!(
            &TITLE_COLOR_UNFOCUSED[..3],
            &TITLE_COLOR[..3],
            "the title changed colour as well as strength"
        );
        assert_eq!(&ICON_COLOR_UNFOCUSED[..3], &ICON_COLOR[..3]);
    }

    #[test]
    fn the_corners_a_button_sits_in_are_the_corners_you_resize_from() {
        // The close button occupies the window's top-right corner, and so does
        // the corner you resize the window from: that overlap is why a pointer
        // on the frame must not be handed to the header bar as a hover.
        let size = Size::from((800, 600));
        let corner = Point::from((799.0, 1.0));
        let edge = resize_edge_band(corner, size).expect("the top-right corner is a resize");
        assert!(edge.intersects(ResizeEdge::TOP) && edge.intersects(ResizeEdge::RIGHT));

        // And the button's own middle is not, so hovering a button still works
        // everywhere the frame is not.
        let button_middle = Point::from((785.0, HEADER_BAR_HEIGHT as f64 / 2.0));
        assert!(resize_edge_band(button_middle, size).is_none());
    }

    #[test]
    fn the_three_buttons_are_the_three_squares_on_the_right() {
        // A 300px header, right to left: close, maximize, minimize, then title.
        let width = 300;
        let mid = |x: f64| Point::from((x, HEADER_BAR_HEIGHT as f64 / 2.0));
        assert_eq!(header_button_at(mid(285.0), width), Some(HeaderButton::Close));
        assert_eq!(header_button_at(mid(255.0), width), Some(HeaderButton::Maximize));
        assert_eq!(header_button_at(mid(225.0), width), Some(HeaderButton::Minimize));
        assert_eq!(header_button_at(mid(100.0), width), None);

        // A boundary belongs to the button on its right.
        assert_eq!(header_button_at(mid(270.0), width), Some(HeaderButton::Close));
        assert_eq!(header_button_at(mid(240.0), width), Some(HeaderButton::Maximize));
        assert_eq!(header_button_at(mid(210.0), width), Some(HeaderButton::Minimize));

        // Below the header, and past the window, there is no button.
        let below = Point::from((285.0, HEADER_BAR_HEIGHT as f64));
        assert_eq!(header_button_at(below, width), None);
        assert_eq!(header_button_at(Point::from((300.5, 15.0)), width), None);

        // A header too narrow for three squares has no buttons to press. The
        // minimum size makes that unreachable; without the guard every point in
        // it would be a close button.
        assert_eq!(header_button_at(mid(45.0), 80), None);
    }

    #[test]
    fn a_button_acts_only_if_it_was_pressed_and_is_still_under_the_pointer() {
        let width = 300;
        let close = Some(Point::from((285.0, 15.0)));
        let maximize = Some(Point::from((255.0, 15.0)));
        let title = Some(Point::from((100.0, 15.0)));

        // The press chose it, and the release is on it: that is a click.
        assert_eq!(
            confirmed_button(Some(HeaderButton::Close), close, width),
            Some(HeaderButton::Close)
        );

        // Letting go on a neighbour is not a click on either button.
        assert_eq!(
            confirmed_button(Some(HeaderButton::Close), maximize, width),
            None
        );
        assert_eq!(
            confirmed_button(Some(HeaderButton::Close), title, width),
            None
        );

        // Nor is letting go after the pointer left the decoration...
        assert_eq!(confirmed_button(Some(HeaderButton::Close), None, width), None);
        // ...nor a release with no press on a button behind it.
        assert_eq!(confirmed_button(None, close, width), None);
    }

    #[test]
    fn drag_anchor_aims_at_the_size_the_window_is_going_back_to() {
        // Grabbing the titlebar at 1/4 of a 1000px-wide maximized window, 15px
        // down from the top, for a window that is going back to 500px.
        let loc = Point::from((100, 50));
        let grab = Point::from((350.0, 65.0));
        let anchor = DragAnchor::capture(loc, Size::from((1000, 600)), Size::from((500, 400)), grab);
        assert!((anchor.fraction - 0.25).abs() < 1e-9);
        assert!((anchor.rel_y - 15.0).abs() < 1e-9);

        // The pointer must stay at 25% of the width it is going to, not of the
        // width the window still is — which is what put it at the left edge of a
        // full-width window.
        let located = anchor.locate(grab);
        assert_eq!(located, Point::from((225, 50)));
        assert!((grab.x - (located.x as f64 + 0.25 * 500.0)).abs() < 1.0);
        assert!((grab.y - (located.y as f64 + 15.0)).abs() < 1.0);

        // And it follows the pointer, from one place, whatever the window is
        // doing mid-transition.
        let moved = Point::from((450.0, 165.0));
        assert_eq!(anchor.locate(moved), Point::from((325, 150)));
    }

    #[test]
    fn a_maximized_window_is_dragged_towards_the_size_it_returns_to() {
        // The screencast's numbers: a 1284-wide maximized window, grabbed 1010px along its
        // titlebar, coming back to a 550-wide one, its hand then moved down to 160.
        //
        // Anchoring at the maximized width put this at x=0 — an animated jump to the far
        // left of the screen — and the right place only came back once the client had shrunk
        // *and* the hand moved again, which is the creeping the recording shows.
        let anchor = DragAnchor::capture(
            Point::from((0, 40)),
            Size::from((1284, 786)),
            Size::from((550, 325)),
            Point::from((1010.0, 70.0)),
        );
        let at_rest = anchor.locate(Point::from((1010.0, 70.0)));
        assert_eq!(at_rest, Point::from((577, 40)));
        // And with the hand moved down, the window is under it — not left behind at 0.
        assert_eq!(anchor.locate(Point::from((1010.0, 160.0))), Point::from((577, 130)));
    }

    #[test]
    fn drag_anchor_zero_width_falls_back_to_center() {
        let anchor = DragAnchor::capture(
            Point::from((0, 0)),
            Size::from((0, 0)),
            Size::from((500, 400)),
            Point::from((10.0, 10.0)),
        );
        assert!((anchor.fraction - 0.5).abs() < 1e-9);
    }
}
