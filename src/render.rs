use smithay::{
    backend::renderer::{
        Color32F, ImportAll, ImportMem, Renderer,
        damage::{Error as OutputDamageTrackerError, OutputDamageTracker, RenderOutputResult},
        element::{
            AsRenderElements, Kind, RenderElement, Wrap,
            memory::MemoryRenderBufferRenderElement,
            solid::{SolidColorBuffer, SolidColorRenderElement},
            surface::WaylandSurfaceRenderElement,
            utils::{
                ConstrainAlign, ConstrainScaleBehavior, CropRenderElement, RelocateRenderElement,
                RescaleRenderElement,
            },
        },
    },
    desktop::{
        LayerSurface,
        layer_map_for_output,
        space::{
            ConstrainBehavior, ConstrainReference, Space, SpaceElement, SpaceRenderElements,
            constrain_space_element,
        },
    },
    output::Output,
    utils::{Logical, Point, Rectangle, Scale, Size},
    wayland::shell::wlr_layer::Layer,
};

#[cfg(feature = "debug")]
use crate::drawing::FpsElement;
use crate::{
    dim,
    drawing::{CLEAR_COLOR, CLEAR_COLOR_FULLSCREEN, PointerRenderElement},
    shell::{
        FullscreenSurface, SNAP_PREVIEW_ALPHA, SnapPreviewState, WindowElement, WindowRenderElement,
        is_lock_window, is_panel_window, preview_color,
    },
};

smithay::backend::renderer::element::render_elements! {
    pub CustomRenderElements<R> where
        R: ImportAll + ImportMem;
    Pointer=PointerRenderElement<R>,
    Surface=WaylandSurfaceRenderElement<R>,
    #[cfg(feature = "debug")]
    // Note: We would like to borrow this element instead, but that would introduce
    // a feature-dependent lifetime, which introduces a lot more feature bounds
    // as the whole type changes and we can't have an unused lifetime (for when "debug" is disabled)
    // in the declaration.
    Fps=FpsElement<R::TextureId>,
}

impl<R: Renderer> std::fmt::Debug for CustomRenderElements<R> {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            Self::Pointer(arg0) => f.debug_tuple("Pointer").field(arg0).finish(),
            Self::Surface(arg0) => f.debug_tuple("Surface").field(arg0).finish(),
            #[cfg(feature = "debug")]
            Self::Fps(arg0) => f.debug_tuple("Fps").field(arg0).finish(),
            Self::_GenericCatcher(arg0) => f.debug_tuple("_GenericCatcher").field(arg0).finish(),
        }
    }
}

smithay::backend::renderer::element::render_elements! {
    pub OutputRenderElements<R, E> where R: ImportAll + ImportMem;
    Space=SpaceRenderElements<R, E>,
    Window=Wrap<E>,
    Custom=CustomRenderElements<R>,
    /// A flat colour: the snap preview, and the panel's dim.
    Solid=SolidColorRenderElement,
    Preview=CropRenderElement<RelocateRenderElement<RescaleRenderElement<WindowRenderElement<R>>>>,
    Background=MemoryRenderBufferRenderElement<R>,
}

impl<R: Renderer + ImportAll + ImportMem, E: RenderElement<R> + std::fmt::Debug> std::fmt::Debug
    for OutputRenderElements<R, E>
{
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            Self::Space(arg0) => f.debug_tuple("Space").field(arg0).finish(),
            Self::Window(arg0) => f.debug_tuple("Window").field(arg0).finish(),
            Self::Custom(arg0) => f.debug_tuple("Custom").field(arg0).finish(),
            Self::Solid(arg0) => f.debug_tuple("Solid").field(arg0).finish(),
            Self::Preview(arg0) => f.debug_tuple("Preview").field(arg0).finish(),
            Self::Background(arg0) => f.debug_tuple("Background").field(arg0).finish(),
            Self::_GenericCatcher(arg0) => f.debug_tuple("_GenericCatcher").field(arg0).finish(),
        }
    }
}

pub fn space_preview_elements<'a, R, C>(
    renderer: &'a mut R,
    space: &'a Space<WindowElement>,
    output: &'a Output,
) -> impl Iterator<Item = C> + 'a
where
    R: Renderer + ImportAll + ImportMem,
    R::TextureId: Clone + Send + 'static,
    C: From<CropRenderElement<RelocateRenderElement<RescaleRenderElement<WindowRenderElement<R>>>>> + 'a,
{
    let constrain_behavior = ConstrainBehavior {
        reference: ConstrainReference::BoundingBox,
        behavior: ConstrainScaleBehavior::Fit,
        align: ConstrainAlign::CENTER,
    };

    let preview_padding = 10;

    let elements_on_space = space.elements_for_output(output).count();
    // Note: when `elements_on_space == 0` the flat_map below yields nothing,
    // so `elements_per_row` is never used as a divisor at runtime. Clamp to 1
    // anyway to avoid 0-division / NaN in size math.
    let output_scale = output.current_scale().fractional_scale();
    let output_transform = output.current_transform();
    let output_size = output
        .current_mode()
        .map(|mode| {
            output_transform
                .transform_size(mode.size)
                .to_f64()
                .to_logical(output_scale)
        })
        .unwrap_or_default();

    let max_elements_per_row = 4;
    let elements_per_row = usize::min(elements_on_space, max_elements_per_row).max(1);
    let rows = f64::ceil(elements_on_space as f64 / elements_per_row as f64).max(1.0);

    let preview_size = Size::from((
        (f64::round(output_size.w / elements_per_row as f64) as i32 - preview_padding * 2).max(1),
        (f64::round(output_size.h / rows) as i32 - preview_padding * 2).max(1),
    ));

    space
        .elements_for_output(output)
        .enumerate()
        .flat_map(move |(element_index, window)| {
            let column = element_index % elements_per_row;
            let row = element_index / elements_per_row;
            let preview_location = Point::from((
                preview_padding + (preview_padding + preview_size.w) * column as i32,
                preview_padding + (preview_padding + preview_size.h) * row as i32,
            ));
            let constrain = Rectangle::new(preview_location, preview_size);
            constrain_space_element(
                renderer,
                window,
                preview_location,
                1.0,
                output_scale,
                constrain,
                constrain_behavior,
            )
        })
}

/// The active snap preview for `output` (translated into output-local logical
/// coordinates) and its current fade alpha.
fn snap_preview(
    output: &Output,
    space: &Space<WindowElement>,
) -> Option<(Rectangle<i32, Logical>, f32)> {
    let preview = output.user_data().get::<SnapPreviewState>()?;
    let alpha = preview.alpha();
    if alpha <= 0.0 {
        return None;
    }
    let rect = preview.get()?;
    let geo = space.output_geometry(output)?;
    Some((Rectangle::new(rect.loc - geo.loc, rect.size), alpha))
}

/// Render the space in two batches around the dim.
///
/// The desktop's own panel is an ordinary toplevel, not a layer-shell Top
/// surface, so a single space list puts it behind the dim together with the
/// applications. Its launcher, context menu, notifications and the session
/// question are all drawn in that window, which made every one of them come up
/// underneath the darkening. Splitting the list lets the panel stay lit while
/// the applications behind it dim; the order within each batch is unchanged.
fn space_elements_around_dim<R>(
    renderer: &mut R,
    space: &Space<WindowElement>,
    output: &Output,
    geometry: &Rectangle<i32, Logical>,
    scale: Scale<f64>,
) -> (
    Vec<OutputRenderElements<R, WindowRenderElement<R>>>,
    Vec<OutputRenderElements<R, WindowRenderElement<R>>>,
)
where
    R: Renderer + ImportAll + ImportMem,
    R::TextureId: Clone + Send + 'static,
{
    let mut panels = Vec::new();
    let mut windows = Vec::new();
    for element in space.elements_for_output(output).rev() {
        let Some(location) = space.element_location(element) else {
            continue;
        };
        // The lock screen is drawn by `lock_elements`, in front of everything
        // including the panel. Drawing it here as an ordinary window would put
        // it *behind* the panel, which is exactly what a lock may not be.
        if is_lock_window(element) {
            continue;
        }
        let render_location = location - SpaceElement::geometry(element).loc - geometry.loc;
        let elements: Vec<WindowRenderElement<R>> = AsRenderElements::<R>::render_elements(
            element,
            renderer,
            render_location.to_physical_precise_round(scale),
            scale,
            1.0,
        );
        let target = if is_panel_window(element) {
            &mut panels
        } else {
            &mut windows
        };
        target.extend(elements.into_iter().map(|element| {
            OutputRenderElements::Space(SpaceRenderElements::Element(Wrap::from(element)))
        }));
    }
    (panels, windows)
}

/// The lock screen's elements for `output`, to draw in front of everything.
///
/// The lock spans every output, so the part of it that falls on this output is
/// what is drawn; the framebuffer clips the rest. It goes above the panel
/// because a lock that leaves a bar clickable is not a lock.
fn lock_elements<R>(
    renderer: &mut R,
    space: &Space<WindowElement>,
    output: &Output,
    geometry: &Rectangle<i32, Logical>,
    scale: Scale<f64>,
) -> Vec<OutputRenderElements<R, WindowRenderElement<R>>>
where
    R: Renderer + ImportAll + ImportMem,
    R::TextureId: Clone + Send + 'static,
{
    let mut elements = Vec::new();
    for element in space.elements_for_output(output).rev() {
        if !is_lock_window(element) {
            continue;
        }
        let Some(location) = space.element_location(element) else {
            continue;
        };
        let render_location = location - SpaceElement::geometry(element).loc - geometry.loc;
        let rendered: Vec<WindowRenderElement<R>> = AsRenderElements::<R>::render_elements(
            element,
            renderer,
            render_location.to_physical_precise_round(scale),
            scale,
            1.0,
        );
        elements.extend(rendered.into_iter().map(|element| {
            OutputRenderElements::Space(SpaceRenderElements::Element(Wrap::from(element)))
        }));
    }
    elements
}

#[profiling::function]
pub fn output_elements<R>(
    output: &Output,
    space: &Space<WindowElement>,
    custom_elements: impl IntoIterator<Item = CustomRenderElements<R>>,
    renderer: &mut R,
    show_window_preview: bool,
    dim_alpha: f32,
    blackout_alpha: f32,
    screensaver_alpha: f32,
    lock_curtain_alpha: f32,
) -> (Vec<OutputRenderElements<R, WindowRenderElement<R>>>, Color32F)
where
    R: Renderer + ImportAll + ImportMem,
    R::TextureId: Clone + Send + 'static,
{
    if let Some(window) = output
        .user_data()
        .get::<FullscreenSurface>()
        .and_then(|f| f.get())
    {
        let scale = Scale::from(output.current_scale().fractional_scale());
        // A Top layer (e.g. the panel) is hidden while a window is fullscreen,
        // like most compositors do. Overlay layers (notifications, OSDs) stay
        // above the fullscreen window; everything else is drawn behind it.
        let (overlay, below) = layers_around_windows(output, true);

        let mut elements = custom_elements
            .into_iter()
            .map(OutputRenderElements::from)
            .collect::<Vec<_>>();
        // The cursor is a custom element and stays in front of the lock: a
        // lock screen you cannot see the pointer on is a broken one.
        let custom_len = elements.len();

        elements.extend(layer_elements(renderer, output, &overlay));

        if dim_alpha > 0.0 {
            elements.push(OutputRenderElements::Solid(dim::element(output, dim_alpha)));
        }

        // Draw the fullscreen window at the output origin so it covers the
        // whole output; the client is configured to the full output size.
        let window_render_elements: Vec<WindowRenderElement<R>> = AsRenderElements::<R>::render_elements(
            &window,
            renderer,
            Point::from((0, 0)),
            scale,
            1.0,
        );
        elements.extend(
            window_render_elements
                .into_iter()
                .map(|e| OutputRenderElements::Window(Wrap::from(e))),
        );

        elements.extend(layer_elements(renderer, output, &below));

        // The lock screen, in front of everything it is allowed to cover — the
        // panel included. Below the session blackout, which must still win.
        if let Some(geometry) = space.output_geometry(output) {
            let scale = Scale::from(output.current_scale().fractional_scale());
            let mut stack = lock_elements(renderer, space, output, &geometry, scale);
            // Behind the lock window and in front of the panel: the client
            // draws the plate, the compositor draws the black it sits on.
            if lock_curtain_alpha > 0.0 {
                stack.push(OutputRenderElements::Solid(dim::lock_curtain_element(
                    output,
                    lock_curtain_alpha,
                )));
            }
            elements.splice(custom_len..custom_len, stack);
        }

        // Last of all, over the picture: the session going away is black over
        // everything, the panel and the cursor included. A blanked screen is
        // the same kind of black, and sits in front of it.
        if blackout_alpha > 0.0 {
            elements.insert(
                0,
                OutputRenderElements::Solid(dim::blackout_element(output, blackout_alpha)),
            );
        }
        if screensaver_alpha > 0.0 {
            elements.insert(
                0,
                OutputRenderElements::Solid(dim::screensaver_element(output, screensaver_alpha)),
            );
        }

        (elements, CLEAR_COLOR_FULLSCREEN)
    } else {
        let mut output_render_elements = custom_elements
            .into_iter()
            .map(OutputRenderElements::from)
            .collect::<Vec<_>>();
        // The cursor is a custom element and stays in front of the lock.
        let custom_len = output_render_elements.len();

        // The snap preview sits just behind the cursor and above the windows,
        // so it highlights the target area without being hidden by them.
        if let Some((rect, alpha)) = snap_preview(output, space) {
            let scale = Scale::from(output.current_scale().fractional_scale());
            let [red, green, blue] = preview_color();
            let buffer = SolidColorBuffer::new(rect.size, [red, green, blue, 1.0]);
            output_render_elements.push(OutputRenderElements::Solid(
                SolidColorRenderElement::from_buffer(
                    &buffer,
                    rect.loc.to_physical_precise_round(scale),
                    scale,
                    alpha * SNAP_PREVIEW_ALPHA,
                    Kind::Unspecified,
                ),
            ));
        }

        if show_window_preview && space.elements_for_output(output).count() > 0 {
            output_render_elements.extend(space_preview_elements(renderer, space, output));
        }

        // The layers in front of the windows, then the dim, then the windows,
        // then the layers behind them. The dim's place is the point of this:
        // it darkens the desktop and everything on it, and the panel — which
        // is a Top layer, and is where the question itself is drawn — stays
        // lit above it.
        let (above, below) = layers_around_windows(output, false);
        output_render_elements.extend(layer_elements(renderer, output, &above));

        // The dim darkens the applications, but not the panel: its menus and
        // notifications are drawn in the panel's window, and putting the whole
        // space behind the dim made them come up under it. The panel's own
        // elements go in front of the dim, everything else behind.
        if let Some(geometry) = space.output_geometry(output) {
            let scale = Scale::from(output.current_scale().fractional_scale());
            let (panels, windows) =
                space_elements_around_dim(renderer, space, output, &geometry, scale);
            output_render_elements.extend(panels);
            if dim_alpha > 0.0 {
                output_render_elements
                    .push(OutputRenderElements::Solid(dim::element(output, dim_alpha)));
            }
            output_render_elements.extend(windows);
        } else if dim_alpha > 0.0 {
            output_render_elements
                .push(OutputRenderElements::Solid(dim::element(output, dim_alpha)));
        }

        output_render_elements.extend(layer_elements(renderer, output, &below));

        // The lock screen, in front of everything, the panel included, and
        // below the session blackout that must still win.
        if let Some(geometry) = space.output_geometry(output) {
            let scale = Scale::from(output.current_scale().fractional_scale());
            let mut stack = lock_elements(renderer, space, output, &geometry, scale);
            if lock_curtain_alpha > 0.0 {
                stack.push(OutputRenderElements::Solid(dim::lock_curtain_element(
                    output,
                    lock_curtain_alpha,
                )));
            }
            output_render_elements.splice(custom_len..custom_len, stack);
        }

        // The wallpaper, last, which is the back: these lists run front to
        // back, so everything above is already in place. It is built after the
        // rest only because of that — the image itself is decoded once, on its
        // own thread, and only the element is per-frame.
        if let Some(element) = background_element(renderer, output) {
            output_render_elements.push(element);
        }

        if blackout_alpha > 0.0 {
            output_render_elements.insert(
                0,
                OutputRenderElements::Solid(dim::blackout_element(output, blackout_alpha)),
            );
        }
        if screensaver_alpha > 0.0 {
            output_render_elements.insert(
                0,
                OutputRenderElements::Solid(dim::screensaver_element(output, screensaver_alpha)),
            );
        }

        (output_render_elements, CLEAR_COLOR)
    }
}

/// The layer surfaces of `output`, split the way they sit around the windows.
///
/// Each list is in the order the compositor draws it, front to back: the layer
/// map keeps surfaces in mapping order, and walking it in reverse puts the most
/// recently mapped surface first. While a window is fullscreen the panel's own
/// layer is hidden, as it is everywhere else in this compositor, so only the
/// Overlay layers stay in front of the window.
fn layers_around_windows(
    output: &Output,
    fullscreen: bool,
) -> (Vec<LayerSurface>, Vec<LayerSurface>) {
    let map = layer_map_for_output(output);
    let (above, below): (Vec<_>, Vec<_>) = map
        .layers()
        .rev()
        .filter(|surface| !fullscreen || surface.layer() != Layer::Top)
        .partition(|surface| matches!(surface.layer(), Layer::Overlay | Layer::Top));
    (
        above.into_iter().cloned().collect(),
        below.into_iter().cloned().collect(),
    )
}

/// Draw a set of layer surfaces, in order.
fn layer_elements<R>(
    renderer: &mut R,
    output: &Output,
    surfaces: &[LayerSurface],
) -> Vec<OutputRenderElements<R, WindowRenderElement<R>>>
where
    R: Renderer + ImportAll + ImportMem,
    R::TextureId: Clone + Send + 'static,
{
    let map = layer_map_for_output(output);
    let scale = Scale::from(output.current_scale().fractional_scale());
    surfaces
        .iter()
        .filter_map(|surface| {
            let geometry = map.layer_geometry(surface)?;
            Some(
                AsRenderElements::<R>::render_elements::<WaylandSurfaceRenderElement<R>>(
                    surface,
                    renderer,
                    geometry.loc.to_physical_precise_round(scale),
                    scale,
                    1.0,
                )
                .into_iter()
                .map(|element| {
                    OutputRenderElements::Space(SpaceRenderElements::Surface(element))
                }),
            )
        })
        .flatten()
        .collect()
}

/// The wallpaper, under everything.
fn background_element<R>(
    renderer: &mut R,
    output: &Output,
) -> Option<OutputRenderElements<R, WindowRenderElement<R>>>
where
    R: Renderer + ImportAll + ImportMem,
    R::TextureId: Clone + Send + 'static,
{
    let mode = output.current_mode()?;
    let scale = output.current_scale().fractional_scale();
    let physical = output.current_transform().transform_size(mode.size);
    // Sized in logical units, so it is stretched to the output's own logical
    // size and the renderer multiplies it back up by the scale.
    let logical = physical.to_f64().to_logical(scale);
    let output_size = Size::from((logical.w.round() as i32, logical.h.round() as i32));
    crate::background::element(renderer, output_size, scale, physical)
        .map(OutputRenderElements::Background)
}

#[allow(clippy::too_many_arguments)]
pub fn render_output<'a, 'd, R>(
    output: &'a Output,
    space: &'a Space<WindowElement>,
    custom_elements: impl IntoIterator<Item = CustomRenderElements<R>>,
    renderer: &'a mut R,
    framebuffer: &'a mut R::Framebuffer<'_>,
    damage_tracker: &'d mut OutputDamageTracker,
    age: usize,
    show_window_preview: bool,
    dim_alpha: f32,
    blackout_alpha: f32,
    screensaver_alpha: f32,
    lock_curtain_alpha: f32,
) -> Result<RenderOutputResult<'d>, OutputDamageTrackerError<R::Error>>
where
    R: Renderer + ImportAll + ImportMem,
    R::TextureId: Clone + Send + 'static,
{
    let (elements, clear_color) = output_elements(
        output,
        space,
        custom_elements,
        renderer,
        show_window_preview,
        dim_alpha,
        blackout_alpha,
        screensaver_alpha,
        lock_curtain_alpha,
    );
    damage_tracker.render_output(renderer, framebuffer, age, &elements, clear_color)
}
