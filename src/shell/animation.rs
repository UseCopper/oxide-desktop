use std::time::{Duration, Instant};

use smithay::{
    backend::renderer::element::memory::MemoryRenderBuffer,
    utils::{Logical, Point, Size},
};

use super::ssd::{BORDER_WIDTH, HEADER_BAR_HEIGHT};

/// How long the maximize/unmaximize transition takes.
pub const WINDOW_ANIMATION_DURATION: Duration = Duration::from_millis(270);

/// How long an unmaximize transition waits for a client-decorated window to
/// commit the size it chose before falling back to its last committed size.
pub const CONTENT_PENDING_TIMEOUT: Duration = Duration::from_millis(200);

/// How long a window takes to fade/scale in when it opens, or out when it
/// closes.
pub const WINDOW_VISIBILITY_DURATION: Duration = Duration::from_millis(150);

/// How long a window takes to shrink into the panel, or grow back out of it.
pub const MINIMIZE_ANIMATION_DURATION: Duration = Duration::from_millis(220);

/// How much of its size a window keeps at the end of the minimize transition.
///
/// It never reaches zero: the last frame is already transparent, and a scale of
/// zero makes every element's geometry empty, which renderers handle less well
/// than a tiny visible rectangle.
pub const MINIMIZE_SCALE: f64 = 0.18;

/// How much larger (as a fraction) than its final size a window is drawn at the
/// start of the open transition; the close transition grows out by the same
/// amount. `0.08` means 8% larger.
pub const VISIBILITY_SCALE_EXCESS: f64 = 0.08;

/// Which direction [`VisibilityAnimation`] plays in.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum VisibilityKind {
    /// Fade in with an ease-out curve, shrinking from a larger size.
    Open,
    /// Fade out with an ease-in curve, growing to a larger size.
    Close,
    /// Shrink and fade towards the panel, with an ease-in curve.
    Minimize,
    /// Grow and fade in from the panel, with an ease-out curve.
    Restore,
}

/// A window's open/close/minimize transition: a purely visual fade plus a scale
/// about a pivot. Unlike [`WindowAnimation`] it never changes the window's
/// layout, so the client is unaware of it.
#[derive(Debug, Clone)]
pub struct VisibilityAnimation {
    kind: VisibilityKind,
    start_time: Instant,
    duration: Duration,
    /// The point the scale is about, in compositor coordinates. Open and close
    /// scale about the window's center; minimize and restore scale about the
    /// panel, so the window travels towards it as it shrinks.
    target: Option<Point<f64, Logical>>,
    /// Where a minimize or restore starts, when it is reversing a transition
    /// already in flight. `None` uses the kind's natural starting point.
    from: Option<(f32, f64)>,
}

impl VisibilityAnimation {
    pub fn open() -> Self {
        Self::new(VisibilityKind::Open, WINDOW_VISIBILITY_DURATION)
    }

    pub fn close() -> Self {
        Self::new(VisibilityKind::Close, WINDOW_VISIBILITY_DURATION)
    }

    pub fn minimize(target: Point<f64, Logical>) -> Self {
        Self::minimize_from(target, 1.0, 1.0)
    }

    /// Start a minimize from wherever the window is drawn now, so reversing a
    /// restore (or minimizing during an open) does not jump back to full size.
    pub fn minimize_from(target: Point<f64, Logical>, alpha: f32, scale: f64) -> Self {
        Self::with_target(
            VisibilityKind::Minimize,
            MINIMIZE_ANIMATION_DURATION,
            target,
            Some((alpha, scale)),
        )
    }

    pub fn restore(target: Point<f64, Logical>) -> Self {
        Self::restore_from(target, 0.0, MINIMIZE_SCALE)
    }

    /// Start a restore from wherever the window is drawn now, so reversing a
    /// minimize carries on from its current size and opacity.
    pub fn restore_from(target: Point<f64, Logical>, alpha: f32, scale: f64) -> Self {
        Self::with_target(
            VisibilityKind::Restore,
            MINIMIZE_ANIMATION_DURATION,
            target,
            Some((alpha, scale)),
        )
    }

    pub fn new(kind: VisibilityKind, duration: Duration) -> Self {
        Self {
            kind,
            start_time: Instant::now(),
            duration,
            target: None,
            from: None,
        }
    }

    fn with_target(
        kind: VisibilityKind,
        duration: Duration,
        target: Point<f64, Logical>,
        from: Option<(f32, f64)>,
    ) -> Self {
        Self {
            kind,
            start_time: Instant::now(),
            duration,
            target: Some(target),
            from,
        }
    }

    pub fn kind(&self) -> VisibilityKind {
        self.kind
    }

    fn progress(&self, now: Instant) -> f64 {
        if self.duration.is_zero() {
            return 1.0;
        }
        let elapsed = now.saturating_duration_since(self.start_time).as_secs_f64();
        (elapsed / self.duration.as_secs_f64()).clamp(0.0, 1.0)
    }

    /// Whether the transition has fully played out at `now`.
    pub fn finished(&self, now: Instant) -> bool {
        self.progress(now) >= 1.0
    }

    /// The opacity (`0.0..=1.0`), scale, and the point to scale about (or the
    /// window's own center when `None`) at `now`.
    pub fn sample(&self, now: Instant) -> (f32, f64, Option<Point<f64, Logical>>) {
        let progress = self.progress(now);
        let (alpha, scale) = match (self.kind, self.from) {
            // A minimize or restore that is reversing one already in flight
            // starts from what is on screen, not from the kind's usual start.
            (VisibilityKind::Minimize, Some((alpha, scale))) => {
                let eased = ease_in_cubic(progress);
                (
                    lerp(f64::from(alpha), 0.0, eased) as f32,
                    lerp(scale, MINIMIZE_SCALE, eased),
                )
            }
            (VisibilityKind::Restore, Some((alpha, scale))) => {
                let eased = ease_out_cubic(progress);
                (
                    lerp(f64::from(alpha), 1.0, eased) as f32,
                    lerp(scale, 1.0, eased),
                )
            }
            _ => visibility_at(self.kind, progress),
        };
        (alpha, scale, self.target)
    }
}

/// The opacity and center scale for a visibility transition at raw `progress`
/// (`0.0..=1.0`).
///
/// Opening uses ease-out for both curves (the window snaps towards its final
/// look early), closing uses ease-in (it lingers, then leaves quickly).
fn visibility_at(kind: VisibilityKind, progress: f64) -> (f32, f64) {
    let progress = progress.clamp(0.0, 1.0);
    match kind {
        VisibilityKind::Open => {
            let eased = ease_out_cubic(progress);
            (eased as f32, lerp(1.0 + VISIBILITY_SCALE_EXCESS, 1.0, eased))
        }
        VisibilityKind::Close => {
            let eased = ease_in_cubic(progress);
            (
                (1.0 - eased) as f32,
                lerp(1.0, 1.0 + VISIBILITY_SCALE_EXCESS, eased),
            )
        }
        VisibilityKind::Minimize => {
            let eased = ease_in_cubic(progress);
            ((1.0 - eased) as f32, lerp(1.0, MINIMIZE_SCALE, eased))
        }
        VisibilityKind::Restore => {
            let eased = ease_out_cubic(progress);
            (eased as f32, lerp(MINIMIZE_SCALE, 1.0, eased))
        }
    }
}

/// A window's visual geometry: the decorated top-left corner plus the *content*
/// size (the area the client draws into). The SSD chrome is derived from the
/// content size, so animating the content is enough to animate the whole frame.
#[derive(Debug, Clone, Copy)]
pub struct WindowRect {
    pub loc: Point<f64, Logical>,
    pub content: Size<f64, Logical>,
}

impl WindowRect {
    pub fn from_geometry(loc: Point<i32, Logical>, content: Size<i32, Logical>) -> Self {
        Self {
            loc: loc.to_f64(),
            content: content.to_f64(),
        }
    }

    /// The full decorated size (content plus SSD chrome) for a server-decorated
    /// window; equal to the content size for client-decorated windows.
    pub fn decorated(&self, is_ssd: bool) -> Size<f64, Logical> {
        if is_ssd {
            Size::from((
                self.content.w + 2.0 * BORDER_WIDTH as f64,
                self.content.h + HEADER_BAR_HEIGHT as f64 + BORDER_WIDTH as f64,
            ))
        } else {
            self.content
        }
    }
}

/// An in-flight window transition. Sampling interpolates the geometry with an
/// ease-out curve; the window is drawn at the sampled rect for the whole
/// duration so it does not have to wait for the client to commit a new size.
#[derive(Debug, Clone)]
pub struct WindowAnimation {
    start: WindowRect,
    end: WindowRect,
    start_time: Instant,
    duration: Duration,
    snapshot: SnapshotState,
    /// While set, the transition is frozen at its start geometry waiting for the
    /// final content size to be known. Used when a client-decorated window
    /// chooses its own size after unmaximizing; the commit handler fills it in
    /// with [`WindowAnimation::resolve_content`].
    content_pending: bool,
}

/// The pre-transition pixels of the window, captured once so the transition can
/// crossfade from them to the live frame.
#[derive(Debug, Clone)]
enum SnapshotState {
    /// Not captured yet; a renderer must do so before the next draw.
    Pending,
    /// The frozen pre-transition frame and its (logical) content size.
    Captured {
        buffer: MemoryRenderBuffer,
        size: Size<i32, Logical>,
    },
    /// Capture isn't possible (e.g. the window has no buffer yet).
    Unavailable,
}

impl WindowAnimation {
    pub fn new(start: WindowRect, end: WindowRect, duration: Duration) -> Self {
        Self {
            start,
            end,
            start_time: Instant::now(),
            duration,
            snapshot: SnapshotState::Pending,
            content_pending: false,
        }
    }

    /// Hold the transition until the window's final content size is known.
    ///
    /// What waits is the *crossfade* and, in the end, the size: the position travels from
    /// the first frame, and the size follows the `end` it was given — which for a
    /// client-decorated window is the compositor's guess at the size it will come back to,
    /// not the size it is. [`WindowAnimation::resolve_content`] hands over the real one.
    pub fn wait_for_content(&mut self) {
        self.content_pending = true;
    }

    /// Whether the transition is still waiting for its final content size.
    pub fn content_pending(&self) -> bool {
        self.content_pending
    }

    /// The content size the transition starts from, used to tell when a client
    /// has actually committed its restored size.
    pub fn start_content(&self) -> Size<i32, Logical> {
        self.start.content.to_i32_round()
    }

    /// When the transition started (or was last (re)started).
    pub fn started_at(&self) -> Instant {
        self.start_time
    }

    /// Supply the content size the window settled on and start the transition for real,
    /// carrying on from wherever it has already travelled to.
    ///
    /// The position comes from what the transition is drawing *now* rather than from where
    /// it began: a window that has been travelling out of the corner since the drag started
    /// would otherwise be put back in it and set off again. The size animates from the size
    /// it has been drawn at all along, which is the one the content is.
    pub fn resolve_content(&mut self, size: Size<i32, Logical>, now: Instant) {
        let drawn = self.sample(now).0;
        self.start.loc = drawn.loc;
        self.start.content = drawn.content;
        self.content_pending = false;
        self.end.content = size.to_f64();
        self.start_time = now;
    }

    /// Whether a renderer still needs to capture the pre-transition pixels.
    pub fn needs_snapshot(&self) -> bool {
        matches!(self.snapshot, SnapshotState::Pending)
    }

    /// The frozen pre-transition frame and the content size it was captured at.
    pub fn snapshot(&self) -> Option<(&MemoryRenderBuffer, Size<i32, Logical>)> {
        match &self.snapshot {
            SnapshotState::Captured { buffer, size } => Some((buffer, *size)),
            _ => None,
        }
    }

    pub fn set_snapshot(&mut self, buffer: MemoryRenderBuffer, size: Size<i32, Logical>) {
        self.snapshot = SnapshotState::Captured { buffer, size };
    }

    pub fn set_snapshot_unavailable(&mut self) {
        self.snapshot = SnapshotState::Unavailable;
    }

    fn progress(&self, now: Instant) -> f64 {
        if self.duration.is_zero() {
            return 1.0;
        }
        let elapsed = now.saturating_duration_since(self.start_time).as_secs_f64();
        (elapsed / self.duration.as_secs_f64()).clamp(0.0, 1.0)
    }

    /// Aim the animation's end at `loc`, leaving where it started and its clock
    /// alone. Used while a drag is carrying a window out of the maximized state:
    /// the transition still travels from the corner it started in, but it now
    /// settles where the hand has taken the window rather than at the place the
    /// hand was when the drag began.
    pub fn retarget_location(&mut self, loc: Point<f64, Logical>) {
        self.end.loc = loc;
    }

    /// The interpolated geometry at `now`, along with the eased progress in
    /// `0.0..=1.0`. The same eased value drives the crossfade so the fade and
    /// the geometry move at the same rate.
    pub fn sample(&self, now: Instant) -> (WindowRect, f64) {
        // Waiting for the client to pick its size. The crossfade waits with it — it crosses
        // to content nobody has chosen yet — but the geometry does not: a window dragged out
        // of maximize is on its way out of the corner it was in from the first frame, and
        // towards the size the compositor remembers for it. Sitting in that corner until the
        // client answers is what a client-decorated window used to do, and it is the one
        // thing the transition is here to avoid.
        if self.content_pending {
            let eased = ease_out_cubic(self.progress(now));
            let (from, to) = (self.start, self.end);
            let at = |a: f64, b: f64| lerp(a, b, eased);
            return (
                WindowRect {
                    loc: Point::from((at(from.loc.x, to.loc.x), at(from.loc.y, to.loc.y))),
                    content: Size::from((
                        at(from.content.w, to.content.w),
                        at(from.content.h, to.content.h),
                    )),
                },
                0.0,
            );
        }
        let progress = self.progress(now);
        let eased = ease_out_cubic(progress);
        let rect = WindowRect {
            loc: Point::from((
                lerp(self.start.loc.x, self.end.loc.x, eased),
                lerp(self.start.loc.y, self.end.loc.y, eased),
            )),
            content: Size::from((
                lerp(self.start.content.w, self.end.content.w, eased),
                lerp(self.start.content.h, self.end.content.h, eased),
            )),
        };
        (rect, eased)
    }
}

pub(crate) fn ease_out_cubic(t: f64) -> f64 {
    1.0 - (1.0 - t).powi(3)
}

pub(crate) fn ease_in_cubic(t: f64) -> f64 {
    t.powi(3)
}

fn lerp(a: f64, b: f64, t: f64) -> f64 {
    a + (b - a) * t
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn open_fades_in_and_shrinks_into_place() {
        let (alpha, scale) = visibility_at(VisibilityKind::Open, 0.0);
        assert!(alpha.abs() < 1e-6, "starts transparent");
        assert!((scale - (1.0 + VISIBILITY_SCALE_EXCESS)).abs() < 1e-6);

        let (alpha, scale) = visibility_at(VisibilityKind::Open, 1.0);
        assert!((alpha - 1.0).abs() < 1e-6, "ends opaque");
        assert!((scale - 1.0).abs() < 1e-6, "ends at natural size");
    }

    #[test]
    fn close_fades_out_and_grows_away() {
        let (alpha, scale) = visibility_at(VisibilityKind::Close, 0.0);
        assert!((alpha - 1.0).abs() < 1e-6);
        assert!((scale - 1.0).abs() < 1e-6);

        let (alpha, scale) = visibility_at(VisibilityKind::Close, 1.0);
        assert!(alpha.abs() < 1e-6, "ends transparent");
        assert!((scale - (1.0 + VISIBILITY_SCALE_EXCESS)).abs() < 1e-6);
    }

    #[test]
    fn close_mirrors_open() {
        // Closing is the open transition played backwards: the eased progress
        // and scale are symmetric around the half-way point.
        for progress in [0.0, 0.2, 0.5, 0.8, 1.0] {
            let open = visibility_at(VisibilityKind::Open, progress);
            let close = visibility_at(VisibilityKind::Close, 1.0 - progress);
            assert!((open.0 - close.0).abs() < 1e-6);
            assert!((open.1 - close.1).abs() < 1e-6);
        }
    }

    #[test]
    fn minimize_shrinks_and_fades_towards_the_panel_and_restore_reverses_it() {
        let target: Point<f64, Logical> = (320.0, 20.0).into();
        let minimize = VisibilityAnimation::minimize(target);
        let began = Instant::now();

        let (alpha, scale, origin) = minimize.sample(began);
        assert!((alpha - 1.0).abs() < 1e-6, "it must start at full opacity");
        assert!((scale - 1.0).abs() < 1e-6, "and its natural size");
        assert_eq!(origin, Some(target), "the panel is the pivot");

        let (alpha, scale, _) = minimize.sample(began + MINIMIZE_ANIMATION_DURATION);
        assert!(alpha.abs() < 1e-6, "it ends transparent");
        assert!((scale - MINIMIZE_SCALE).abs() < 1e-6, "and tiny");

        // `began` is captured before the animation exists, so the first sample
        // is exactly at its own start time: two real-clock calls a few
        // microseconds apart would otherwise drift the first frame by more
        // than the assert's tolerance.
        let began = Instant::now();
        let restore = VisibilityAnimation::restore(target);
        let (alpha, scale, origin) = restore.sample(began);
        assert!(alpha.abs() < 1e-6, "it starts invisible");
        assert!((scale - MINIMIZE_SCALE).abs() < 1e-6);
        assert_eq!(origin, Some(target));

        let (alpha, scale, _) = restore.sample(began + MINIMIZE_ANIMATION_DURATION);
        assert!((alpha - 1.0).abs() < 1e-6, "it ends opaque");
        assert!((scale - 1.0).abs() < 1e-6, "at its natural size");
    }

    #[test]
    fn open_and_close_scale_about_the_window_itself() {
        // Only minimize and restore have a panel pivot; the others must keep
        // scaling about the window center.
        let now = Instant::now();
        assert_eq!(VisibilityAnimation::open().sample(now).2, None);
        assert_eq!(VisibilityAnimation::close().sample(now).2, None);
    }

    #[test]
    fn a_reversed_transition_carries_on_from_where_it_was() {
        // Reversing a minimize mid-flight must not snap the window back to its
        // natural size or its hidden end first.
        let target = Point::from((0.0, 0.0));
        let began = Instant::now();
        let reverse = VisibilityAnimation::restore_from(target, 0.4, 0.6);
        let (alpha, scale, _) = reverse.sample(began);
        assert!((alpha - 0.4).abs() < 1e-6);
        assert!((scale - 0.6).abs() < 1e-6);

        let (alpha, scale, _) = reverse.sample(began + MINIMIZE_ANIMATION_DURATION);
        assert!((alpha - 1.0).abs() < 1e-6);
        assert!((scale - 1.0).abs() < 1e-6);

        // And minimizing a restoring window starts at its current look.
        let began = Instant::now();
        let reverse = VisibilityAnimation::minimize_from(target, 0.7, 0.8);
        let (alpha, scale, _) = reverse.sample(began);
        assert!((alpha - 0.7).abs() < 1e-6);
        assert!((scale - 0.8).abs() < 1e-6);
    }

    #[test]
    fn aiming_the_location_moves_where_it_ends_not_where_it_started() {
        // The corner a maximized window sat in, and where the restore would have
        // left it.
        let start = WindowRect::from_geometry((0, 0).into(), (400, 300).into());
        let end = WindowRect::from_geometry((200, 200).into(), (100, 100).into());
        let mut animation = WindowAnimation::new(start, end, Duration::from_millis(100));

        // A drag moves the hand while the transition is in flight, so the
        // transition is aimed where the hand is now. What the old code did
        // instead — handing the position to the drag — left the window behind by
        // however much of the travel was left, which is the drift the aim is for.
        animation.retarget_location((50.0, 60.0).into());

        let now = Instant::now();
        let (early, _) = animation.sample(now);
        // Still on its way out of the corner it started in...
        assert!(early.loc.x < 50.0, "left the corner at once: {:?}", early.loc);
        assert!(early.content.w > 100.0, "jumped to the restored size");

        // ...and it settles exactly where it was aimed, not at the original end.
        let (settled, progress) = animation.sample(now + Duration::from_millis(100));
        assert_eq!(progress, 1.0);
        assert_eq!(settled.loc, Point::from((50.0, 60.0)));
        assert_eq!(settled.content, Size::from((100, 100)).to_f64());
    }

    #[test]
    fn waiting_for_content_holds_the_crossfade_but_not_the_geometry() {
        let start = WindowRect::from_geometry((100, 100).into(), (400, 300).into());
        // Where the compositor expects it to come back to, which is not where it is.
        let end = WindowRect::from_geometry((300, 200).into(), (200, 150).into());
        let mut animation = WindowAnimation::new(start, end, Duration::from_millis(100));
        animation.wait_for_content();
        let began = Instant::now();

        // Part way through the wait the window has travelled — it is on its way out of the
        // corner it was maximized into — but it is still drawn at the size it started at,
        // which is the only size its content is a size for.
        let (rect, progress) = animation.sample(began + Duration::from_millis(50));
        assert!(
            rect.loc.x > start.loc.x && rect.loc.x < end.loc.x,
            "it did not travel: {:?}",
            rect.loc
        );
        assert!(
            rect.content.w < start.content.w && rect.content.w > end.content.w,
            "the size did not travel towards the size it is expected to come back to: {:?}",
            rect.content
        );
        assert_eq!(progress, 0.0, "and the crossfade waits for the content it crosses to");

        // However long the client takes, the travel does not overshoot.
        let (rect, _) = animation.sample(began + Duration::from_secs(1));
        assert_eq!(rect.loc, end.loc);
        assert_eq!(rect.content, end.content);

        // The client's size arrives. The size animates from where it was drawn all along,
        // and the position carries on from where it had got to rather than starting again
        // from the corner.
        let travelled = animation.sample(began + Duration::from_millis(60)).0;
        animation.resolve_content((250, 200).into(), began + Duration::from_millis(60));
        let (rect, _) = animation.sample(began + Duration::from_millis(60));
        assert_eq!(rect.loc, travelled.loc, "it was put back in the corner");
        assert_eq!(
            rect.content, travelled.content,
            "the size jumped instead of carrying on from where it was drawn"
        );
        let (rect, progress) = animation.sample(began + Duration::from_secs(1));
        assert_eq!(rect.loc, end.loc);
        assert_eq!(rect.content, Size::from((250.0, 200.0)));
        assert_eq!(progress, 1.0);
    }

    #[test]
    fn finished_only_after_the_duration() {
        let duration = Duration::from_millis(100);
        let before = Instant::now();
        let animation = VisibilityAnimation::new(VisibilityKind::Open, duration);
        let after = Instant::now() + duration;
        assert!(!animation.finished(before));
        assert!(animation.finished(after));
        assert!(animation.finished(after + duration));
    }
}
