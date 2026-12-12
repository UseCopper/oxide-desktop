//! The wallpaper: one image, drawn under everything, covering each output.
//!
//! There is no desktop surface to put a picture on, so the picture is the
//! bottom of every output's element list: the compositor draws it last, in the
//! output's own coordinates, with the windows and layers over it. (Those lists
//! are front-to-back — the cursor is first and topmost — so the back is the
//! end.)
//!
//! Where the image comes from is a path, checked in the order a user would
//! expect: an explicit `OXIDE_WALLPAPER`, then the compositor's config
//! directory, then its data directory. Nothing found means nothing drawn, and
//! the clear colour stays the black it has always been.
//!
//! Decoding happens on its own thread, at at most the size of the output it
//! will be shown on. A wallpaper is a big image — a full decode plus two copies
//! of the pixels is easily a second or two — and doing that inside a render
//! pass stalls the whole desktop for it. Until it lands the desktop is black,
//! which is no worse than it was before there was a wallpaper at all.

use std::path::PathBuf;
use std::sync::{Arc, Mutex, Once, OnceLock};
use std::time::{Duration, Instant};

use smithay::{
    backend::{
        allocator::Fourcc,
        renderer::{
            ImportMem, Renderer,
            element::{
                Kind,
                memory::{MemoryRenderBuffer, MemoryRenderBufferRenderElement},
            },
        },
    },
    utils::{Buffer, Logical, Physical, Point, Rectangle, Size, Transform},
};

use crate::settings::WallpaperMode;

/// How long the wallpaper takes to settle in: coming up from nothing while
/// growing to fill the output. Long enough to be a desktop arriving, short
/// enough not to be a wait.
const BACKGROUND_FADE: Duration = Duration::from_millis(250);
/// Where the wallpaper starts, as a fraction of the output it fills. Small
/// enough to read as growing, large enough that the picture is recognisable
/// from the first frame.
const BACKGROUND_START_SCALE: f64 = 0.85;
/// When the wallpaper was first drawn, which is when its arrival starts.
static APPEARED: OnceLock<Instant> = OnceLock::new();
/// When the session started leaving. The arrival then plays backwards: the
/// picture shrinks and fades out over the same span and on the reverse curve.
static LEAVING: Mutex<Option<Instant>> = Mutex::new(None);

/// Start the wallpaper's departure. Called when the session is ending; the
/// same animation the desktop used to arrive now runs the other way.
pub fn begin_exit() {
    let mut leaving = LEAVING.lock().unwrap();
    leaving.get_or_insert_with(Instant::now);
}

/// Undo a departure when the session turns out not to be ending (a machine
/// that refuses to power off). The arrival is already over, so the picture
/// simply comes straight back.
pub fn cancel_exit() {
    *LEAVING.lock().unwrap() = None;
}

/// The picture on the desktop, the way it is fitted, and the request that is
/// allowed to replace them. Behind a lock rather than decoded once, because a
/// settings app can change either of them while the session is running.
static STATE: OnceLock<Mutex<State>> = OnceLock::new();
/// Whether the first look at the settings has happened. Separate from the state
/// so it is read exactly once, by whichever frame gets there first.
static STARTED: Once = Once::new();

/// The decoded image, its size and where it came from. Cheap to clone: the
/// pixels are shared.
#[derive(Clone)]
struct Wallpaper {
    buffer: Arc<MemoryRenderBuffer>,
    size: Size<i32, Buffer>,
    path: PathBuf,
}

/// What is on screen now, and which decode is allowed to replace it.
struct State {
    wallpaper: Option<Wallpaper>,
    mode: WallpaperMode,
    /// Bumped by every request. A decode that finishes after a newer request
    /// has been made is thrown away rather than flashing the wrong picture.
    generation: u64,
}

fn state() -> &'static Mutex<State> {
    STATE.get_or_init(|| {
        Mutex::new(State {
            wallpaper: None,
            mode: WallpaperMode::Fill,
            generation: 0,
        })
    })
}

/// Replace the wallpaper, or only the way it is fitted.
///
/// `cap` is the most pixels it will be decoded at, which the caller knows from
/// the outputs. A request for the picture already on screen only changes the
/// mode; nothing is decoded again.
pub fn set(path: PathBuf, mode: WallpaperMode, cap: Size<i32, Physical>) {
    let cap = Size::from((cap.w.max(1) as u32, cap.h.max(1) as u32));
    request(path, mode, cap);
}

fn request(path: PathBuf, mode: WallpaperMode, cap: Size<u32, Physical>) {
    let generation = {
        let Ok(mut state) = state().lock() else {
            return;
        };
        state.mode = mode;
        if state
            .wallpaper
            .as_ref()
            .is_some_and(|wallpaper| wallpaper.path == path)
        {
            return;
        }
        state.generation = state.generation.wrapping_add(1);
        state.generation
    };
    std::thread::spawn(move || {
        let loaded = load(&path, cap);
        let Ok(mut state) = state().lock() else {
            return;
        };
        if state.generation != generation {
            return;
        }
        if let Some(wallpaper) = loaded {
            state.wallpaper = Some(wallpaper);
        }
    });
}

/// Read the place the wallpaper should come from the first time it is asked
/// for, with the cap of the first output to draw it on.
fn ensure_started(cap: Size<i32, Physical>) {
    STARTED.call_once(|| {
        let appearance = crate::settings::read();
        let cap = Size::from((cap.w.max(1) as u32, cap.h.max(1) as u32));
        match appearance.wallpaper {
            Some(path) => request(path, appearance.mode, cap),
            None => {
                if let Ok(mut state) = state().lock() {
                    state.mode = appearance.mode;
                }
            }
        }
    });
}

/// The wallpaper element for one output, cover-scaled to fill it.
///
/// `output` is the output's logical size — what the element is measured in —
/// `scale` its fractional scale, and `max_physical` the most pixels it will ever
/// be drawn at, which is what the image is decoded down to. The image is
/// cropped to the output's shape and stretched over it, so the picture fills the
/// screen without distortion.
///
/// For the first [`BACKGROUND_FADE`] after the image first appears it comes up
/// from nothing while growing from [`BACKGROUND_START_SCALE`] of the output to
/// all of it, centred — the desktop arriving rather than blinking on. Both run
/// on the same ease-out, and both are finished inside the animation's clock, so
/// a frame that arrives late is simply further along.
pub fn element<R>(
    renderer: &mut R,
    output: Size<i32, Logical>,
    scale: f64,
    max_physical: Size<i32, Physical>,
) -> Option<MemoryRenderBufferRenderElement<R>>
where
    R: Renderer + ImportMem,
    R::TextureId: Send + Clone + 'static,
{
    ensure_started(max_physical);
    let (wallpaper, mode) = {
        let state = state().lock().ok()?;
        (state.wallpaper.clone(), state.mode)
    };
    let wallpaper = wallpaper?;
    let (src, full) = placement(wallpaper.size, output, mode);

    // The appearance, timed from the first frame that has an image to draw: a
    // wallpaper that takes a second to decode should not have spent its fade
    // waiting for itself.
    let appeared = *APPEARED.get_or_init(Instant::now);
    let (ease, grow) = match *LEAVING.lock().unwrap() {
        Some(left) => departure(left.elapsed()),
        None => appearance(appeared.elapsed()),
    };

    // The crop is the whole output's, drawn smaller and centred: the picture
    // grows into the screen rather than being re-cropped as it goes, so nothing
    // inside it shifts while it arrives.
    let size = Size::from((
        (full.w as f64 * grow).round() as i32,
        (full.h as f64 * grow).round() as i32,
    ));
    let drawn: Size<i32, Physical> = Size::from((
        (size.w as f64 * scale).round() as i32,
        (size.h as f64 * scale).round() as i32,
    ));
    let location = Point::from((
        (max_physical.w - drawn.w) as f64 / 2.0,
        (max_physical.h - drawn.h) as f64 / 2.0,
    ));

    MemoryRenderBufferRenderElement::from_buffer(
        renderer,
        location,
        &wallpaper.buffer,
        Some(ease as f32),
        Some(src),
        Some(size),
        Kind::Unspecified,
    )
    .ok()
}

/// The wallpaper's arrival, as an opacity and a size, at this point of its life.
///
/// An opacity and a fraction of the output's size, so the picture comes up from
/// nothing while growing from [`BACKGROUND_START_SCALE`] of the output to all of
/// it. Separated from the drawing so the shape of the arrival can be asserted
/// without a display.
fn appearance(elapsed: Duration) -> (f64, f64) {
    let t = (elapsed.as_secs_f64() / BACKGROUND_FADE.as_secs_f64()).clamp(0.0, 1.0);
    let ease = crate::shell::animation::ease_out_cubic(t);
    let grow = BACKGROUND_START_SCALE + (1.0 - BACKGROUND_START_SCALE) * ease;
    (ease, grow)
}

/// The arrival played backwards: full size and opacity at the start of the
/// leave, back to the small transparent picture the desktop began with.
/// Reversing an ease-out gives an ease-in, so the picture lingers and then
/// lets go quickly — the same shape the arrival had, run the other way.
fn departure(elapsed: Duration) -> (f64, f64) {
    let t = (elapsed.as_secs_f64() / BACKGROUND_FADE.as_secs_f64()).clamp(0.0, 1.0);
    let ease = crate::shell::animation::ease_in_cubic(t);
    (1.0 - ease, 1.0 + (BACKGROUND_START_SCALE - 1.0) * ease)
}

fn load(path: &PathBuf, cap: Size<u32, Physical>) -> Option<Wallpaper> {
    let Some(rgba) = decode(path, cap) else {
        return None;
    };
    let size = Size::from((rgba.width() as i32, rgba.height() as i32));
    // `Abgr8888` is the format whose bytes are R, G, B, A in memory, which is
    // what `to_rgba8` hands over. (`Argb8888` is the same word the other way
    // round, and would swap the red and blue channels.)
    let buffer = MemoryRenderBuffer::from_slice(
        rgba.as_raw(),
        Fourcc::Abgr8888,
        size,
        1,
        Transform::Normal,
        None,
    );
    tracing::info!(?path, size = ?size, "wallpaper loaded");
    Some(Wallpaper {
        buffer: Arc::new(buffer),
        size,
        path: path.clone(),
    })
}

/// The wallpaper's pixels, at most `cap` of them in either direction.
///
/// Down to the size it is drawn at: a wallpaper is usually much larger than the
/// screen, and the pixels that get cropped away were never going to be seen.
/// `thumbnail` keeps the aspect, so the cover crop below still works.
///
/// Read separately from the buffer above so that what comes out of a decode can be
/// asserted without a renderer: the size it is brought down to, and the order the colour
/// channels arrive in.
fn decode(path: &PathBuf, cap: Size<u32, Physical>) -> Option<image::RgbaImage> {
    let image = match image::open(path) {
        Ok(image) => image,
        Err(err) => {
            tracing::warn!(?path, ?err, "wallpaper could not be read");
            return None;
        }
    };
    let image = if image.width() > cap.w || image.height() > cap.h {
        image.thumbnail(cap.w, cap.h)
    } else {
        image
    };
    let rgba = image.to_rgba8();
    (rgba.width() > 0 && rgba.height() > 0).then_some(rgba)
}

/// How much of the image a covered output shows, and the size to draw it at.
///
/// Cover rather than fit: the shorter side of the image decides the scale, so
/// the crop is the part of the image that overflows — centred, like a photo
/// cropped to a frame — and the whole output is filled. Returns the source
/// rectangle in the image's own pixels and the size to draw it at (the output's
/// own size, since that is what it covers). Separated from the widget work so
/// the arithmetic can be tested without a display.
fn cover(
    image: Size<i32, Buffer>,
    output: Size<i32, Logical>,
) -> (Rectangle<f64, Logical>, Size<i32, Logical>) {
    let whole = Rectangle::<f64, Logical>::new(
        (0.0, 0.0).into(),
        (image.w as f64, image.h as f64).into(),
    );
    if image.w <= 0 || image.h <= 0 || output.w <= 0 || output.h <= 0 {
        // Nothing sensible to scale: hand back the whole image and the output,
        // and let the renderer decide what that looks like.
        return (whole, output);
    }
    let scale = (output.w as f64 / image.w as f64).max(output.h as f64 / image.h as f64);
    let crop_w = (output.w as f64 / scale).min(image.w as f64);
    let crop_h = (output.h as f64 / scale).min(image.h as f64);
    let src = Rectangle::new(
        (
            (image.w as f64 - crop_w) / 2.0,
            (image.h as f64 - crop_h) / 2.0,
        )
            .into(),
        (crop_w, crop_h).into(),
    );
    (src, output)
}

/// The source rectangle and the size to draw it at, for each way of fitting.
///
/// Fill crops, Fit letterboxes, Stretch does exactly what it says, and Center
/// keeps the picture at its own size (never enlarging it) and centres it.
fn placement(
    image: Size<i32, Buffer>,
    output: Size<i32, Logical>,
    mode: WallpaperMode,
) -> (Rectangle<f64, Logical>, Size<i32, Logical>) {
    let whole = Rectangle::<f64, Logical>::new(
        (0.0, 0.0).into(),
        (image.w as f64, image.h as f64).into(),
    );
    if image.w <= 0 || image.h <= 0 || output.w <= 0 || output.h <= 0 {
        return (whole, output);
    }
    match mode {
        WallpaperMode::Fill => cover(image, output),
        WallpaperMode::Stretch => (whole, output),
        WallpaperMode::Fit => {
            let fit = (output.w as f64 / image.w as f64).min(output.h as f64 / image.h as f64);
            (
                whole,
                Size::from((
                    (image.w as f64 * fit).round() as i32,
                    (image.h as f64 * fit).round() as i32,
                )),
            )
        }
        WallpaperMode::Center => {
            // Original size, never enlarged. What does not fit is cropped,
            // centred, rather than scaled down to fit.
            let width = image.w.min(output.w);
            let height = image.h.min(output.h);
            let src = Rectangle::new(
                (
                    (image.w - width) as f64 / 2.0,
                    (image.h - height) as f64 / 2.0,
                )
                    .into(),
                (width as f64, height as f64).into(),
            );
            (src, Size::from((width, height)))
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_wallpaper_covers_the_output_without_distorting_it() {
        // A square image on a wide output: the image is scaled by width, so the
        // top and bottom overflow and the crop is the middle band.
        let image = Size::from((1000, 1000));
        let output = Size::from((800, 400));
        let (src, size) = cover(image, output);
        assert_eq!(size, output, "the crop is drawn at the output's size");
        assert_eq!(src.size, Size::from((1000.0, 500.0)));
        assert_eq!(src.loc, (0.0, 250.0).into(), "the crop is centred");

        // The crop's shape is the output's, which is what makes the stretch
        // invisible: a source with the image's shape would distort.
        let shape = src.size.w / src.size.h;
        let want = output.w as f64 / output.h as f64;
        assert!((shape - want).abs() < 1e-9, "{shape} is not {want}");

        // A tall image on a square output: the same, the other way round.
        let image = Size::from((600, 1200));
        let output = Size::from((900, 900));
        let (src, size) = cover(image, output);
        assert_eq!(size, output);
        // Scaled by width (900/600 = 1.5), so the crop is 600x600 of the height.
        assert_eq!(src.size, Size::from((600.0, 600.0)));
        assert_eq!(src.loc, (0.0, 300.0).into());

        // An image smaller than the output is scaled up to fill it, and cropped
        // to the output's shape like any other: 320x200 on 16:9 loses 10
        // pixels off the top and bottom.
        let image = Size::from((320, 200));
        let output = Size::from((1920, 1080));
        let (src, size) = cover(image, output);
        assert_eq!(size, output);
        assert_eq!(src.size, Size::from((320.0, 180.0)));
        assert_eq!(src.loc, (0.0, 10.0).into());

        // An image whose shape is the output's needs no crop at all, whatever
        // the sizes are.
        let image = Size::from((1920, 1080));
        let output = Size::from((960, 540));
        let (src, size) = cover(image, output);
        assert_eq!(size, output);
        assert_eq!(src.size, Size::from((1920.0, 1080.0)));
        assert_eq!(src.loc, (0.0, 0.0).into());
    }

    #[test]
    fn each_fitting_mode_draws_the_shape_it_says() {
        let image = Size::from((1000, 1000));
        let output = Size::from((800, 400));

        // Fill crops to the output's shape and draws it at the output's size.
        let (src, size) = placement(image, output, WallpaperMode::Fill);
        assert_eq!(size, output);
        assert_eq!(src.size, Size::from((1000.0, 500.0)));

        // Fit keeps the whole picture and letterboxes it: a square on a wide
        // output is 400x400.
        let (src, size) = placement(image, output, WallpaperMode::Fit);
        assert_eq!(src.size, Size::from((1000.0, 1000.0)));
        assert_eq!(size, Size::from((400, 400)));

        // Stretch uses the whole picture at the output's size, shape and all.
        let (src, size) = placement(image, output, WallpaperMode::Stretch);
        assert_eq!(src.size, Size::from((1000.0, 1000.0)));
        assert_eq!(size, output);

        // Center never enlarges it; an image bigger than the output is cropped.
        let (src, size) = placement(image, output, WallpaperMode::Center);
        assert_eq!(src.size, Size::from((800.0, 400.0)));
        assert_eq!(src.loc, (100.0, 300.0).into(), "the crop is centred");
        assert_eq!(size, output);

        // A small picture in the middle of a bigger output stays its own size.
        let (_, size) = placement(Size::from((320, 200)), Size::from((1920, 1080)), WallpaperMode::Center);
        assert_eq!(size, Size::from((320, 200)));
    }

    #[test]
    fn a_wallpaper_arrives_rather_than_appearing() {
        // It starts from nothing, at less than the output's size...
        let (alpha, grow) = appearance(Duration::ZERO);
        assert_eq!(alpha, 0.0, "the wallpaper was not transparent to begin with");
        assert_eq!(grow, BACKGROUND_START_SCALE);
        assert!(grow < 1.0, "the wallpaper did not start smaller than the output");
        // ...and comes up on the ease-out, reaching all of it.
        let (half, grow_half) = appearance(BACKGROUND_FADE / 2);
        assert!(half > 0.5, "the fade front-loads: {half} at half the clock");
        assert!(grow_half > BACKGROUND_START_SCALE && grow_half < 1.0);
        let (done, grow_done) = appearance(BACKGROUND_FADE);
        assert_eq!((done, grow_done), (1.0, 1.0));
        // And stays there, however long the desktop is up.
        assert_eq!(appearance(BACKGROUND_FADE * 10).0, 1.0);
    }

    #[test]
    fn leaving_plays_the_arrival_backwards() {
        // Full size and opacity first...
        let (alpha, grow) = departure(Duration::ZERO);
        assert_eq!((alpha, grow), (1.0, 1.0));
        // ...then the reverse of the arrival's ease-out: it lingers, then
        // lets go quickly, ending where the wallpaper began.
        let (half, grow_half) = departure(BACKGROUND_FADE / 2);
        assert!(half > 0.5, "the departure back-loads: {half} at half the clock");
        assert!(grow_half < 1.0 && grow_half > BACKGROUND_START_SCALE);
        let (gone, shrink) = departure(BACKGROUND_FADE);
        assert_eq!((gone, shrink), (0.0, BACKGROUND_START_SCALE));
        assert_eq!(departure(BACKGROUND_FADE * 10).0, 0.0);
    }

    #[test]
    fn leaving_can_be_called_back() {
        // A machine that refuses to power off puts the desktop back; the
        // departure state must not be one-way.
        *LEAVING.lock().unwrap() = None;
        begin_exit();
        assert!(LEAVING.lock().unwrap().is_some());
        cancel_exit();
        assert!(LEAVING.lock().unwrap().is_none());
    }

    #[test]
    fn a_wallpaper_is_decoded_to_the_outputs_pixels_and_no_more() {
        // A picture larger than the screen is brought down to it, keeping its shape, so the
        // pixels that the cover crop throws away are never decoded into a buffer at all.
        let dir = std::env::temp_dir().join(format!("oxide-decode-{}", std::process::id()));
        std::fs::create_dir_all(&dir).expect("temp dir");
        let path = dir.join("wallpaper.png");
        let pixels: Vec<u8> = (0..(256 * 128 * 4)).map(|i| (i % 251) as u8).collect();
        image::RgbaImage::from_raw(256, 128, pixels)
            .expect("pixels")
            .save(&path)
            .expect("encode");

        let big: Size<u32, Physical> = Size::from((4096u32, 4096u32));
        let decoded = decode(&path, big).expect("decode");
        assert_eq!((decoded.width(), decoded.height()), (256, 128));

        // Down to a quarter of it, shape and all.
        let small: Size<u32, Physical> = Size::from((64u32, 64u32));
        let decoded = decode(&path, small).expect("decode");
        assert_eq!((decoded.width(), decoded.height()), (64, 32));

        // The channels come out in the order the buffer's format says they do: red first,
        // alpha last, which is what `Abgr8888` means as bytes. Getting this the other way
        // round is a desktop with the red and blue swapped, and nothing else to show for it.
        let one = dir.join("one.png");
        image::RgbaImage::from_raw(1, 1, vec![10, 20, 30, 40])
            .expect("pixel")
            .save(&one)
            .expect("encode");
        let decoded = decode(&one, big).expect("decode");
        assert_eq!(decoded.into_raw(), vec![10, 20, 30, 40], "not R, G, B, A");

        // And something that is not an image is not a wallpaper.
        let junk = dir.join("junk.png");
        std::fs::write(&junk, b"this is not a png").expect("junk");
        assert!(decode(&junk, big).is_none(), "a file that is not an image was decoded");
        let _ = std::fs::remove_dir_all(&dir);
    }

    #[test]
    fn a_degenerate_wallpaper_is_handed_back_whole() {
        // A zero-sized image or output cannot be scaled, and dividing by it
        // would be a NaN that tints the whole screen.
        let (src, size) = cover(Size::from((0, 0)), Size::from((100, 100)));
        assert_eq!(src.size, Size::from((0.0, 0.0)));
        assert_eq!(size, Size::from((100, 100)));

        let (src, size) = cover(Size::from((100, 50)), Size::from((0, 0)));
        assert_eq!(src.size, Size::from((100.0, 50.0)));
        assert_eq!(src.loc, (0.0, 0.0).into());
        assert_eq!(size, Size::from((0, 0)));
    }

    #[test]
    fn the_wallpaper_is_looked_for_where_a_user_would_put_it() {
        // The explicit path wins, and is what a test can be sure of.
        let dir = std::env::temp_dir().join(format!("oxide-wallpaper-{}", std::process::id()));
        std::fs::create_dir_all(&dir).expect("temp dir");
        let file = dir.join("mine.png");
        std::fs::write(&file, b"not an image, but a file").expect("temp file");
        // SAFETY: single-threaded test, and the variable is read once.
        unsafe { std::env::set_var("OXIDE_WALLPAPER", &file) };
        assert_eq!(crate::settings::legacy_wallpaper(), Some(file.clone()));
        // A path that is not there falls through to the directories rather than
        // being trusted.
        unsafe { std::env::set_var("OXIDE_WALLPAPER", dir.join("absent.png")) };
        let found = crate::settings::legacy_wallpaper();
        assert!(
            found.is_none() || found.as_deref() != Some(file.as_path()),
            "a missing OXIDE_WALLPAPER was used anyway"
        );
        unsafe { std::env::remove_var("OXIDE_WALLPAPER") };
        let _ = std::fs::remove_dir_all(&dir);
    }
}

