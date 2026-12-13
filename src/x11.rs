use std::{
    sync::{Mutex, atomic::Ordering},
    time::{Duration, Instant},
};

use crate::{
    drawing::*,
    render::*,
    state::{AnvilState, Backend, take_presentation_feedback, update_primary_scanout_output},
};
#[cfg(feature = "egl")]
use smithay::backend::renderer::ImportEgl;
#[cfg(feature = "debug")]
use smithay::backend::{allocator::Fourcc, renderer::ImportMem};

use smithay::{
    backend::{
        allocator::{
            dmabuf::{Dmabuf, DmabufAllocator},
            gbm::{GbmAllocator, GbmBufferFlags},
            vulkan::{ImageUsageFlags, VulkanAllocator},
        },
        egl::{EGLContext, EGLDisplay},
        renderer::{
            Bind, ImportDma, ImportMemWl, Renderer, damage::OutputDamageTracker,
            element::AsRenderElements, gles::GlesRenderer,
        },
        vulkan::{Instance, PhysicalDevice, version::Version},
        x11::{WindowBuilder, X11Backend, X11Event, X11Surface},
    },
    input::{
        keyboard::LedState,
        pointer::{CursorImageAttributes, CursorImageStatus},
    },
    output::{Mode, Output, PhysicalProperties, Subpixel},
    reexports::{
        ash::ext,
        calloop::EventLoop,
        gbm,
        wayland_protocols::wp::presentation_time::server::wp_presentation_feedback,
        wayland_server::{Display, protocol::wl_surface},
    },
    utils::{DeviceFd, IsAlive, Scale},
    wayland::{
        compositor,
        dmabuf::{
            DmabufFeedback, DmabufFeedbackBuilder, DmabufGlobal, DmabufHandler, DmabufState, ImportNotifier,
        },
        presentation::Refresh,
    },
};
use tracing::{error, info, trace, warn};

pub const OUTPUT_NAME: &str = "x11";

#[derive(Debug)]
pub struct X11Data {
    render: bool,
    mode: Mode,
    // The surface is declared first so it is dropped before the renderer; the
    // renderer's final MakeCurrent then sees the gbm device as it expects.
    surface: X11Surface,
    renderer: GlesRenderer,
    damage_tracker: OutputDamageTracker,
    dmabuf_state: DmabufState,
    _dmabuf_global: DmabufGlobal,
    _dmabuf_default_feedback: Option<DmabufFeedback>,
    #[cfg(feature = "debug")]
    fps: fps_ticker::Fps,
}

impl DmabufHandler for AnvilState<X11Data> {
    fn dmabuf_state(&mut self) -> &mut DmabufState {
        &mut self.backend_data.dmabuf_state
    }

    fn dmabuf_imported(&mut self, _global: &DmabufGlobal, dmabuf: Dmabuf, notifier: ImportNotifier) {
        if self.backend_data.renderer.import_dmabuf(&dmabuf, None).is_ok() {
            let _ = notifier.successful::<AnvilState<X11Data>>();
        } else {
            notifier.failed();
        }
    }
}

impl Backend for X11Data {
    fn seat_name(&self) -> String {
        "x11".to_owned()
    }
    fn reset_buffers(&mut self, _output: &Output) {
        self.surface.reset_buffers();
    }
    fn early_import(&mut self, _surface: &wl_surface::WlSurface) {}
    fn update_led_state(&mut self, _led_state: LedState) {}

    fn panel_thumbnail(
        &mut self,
        window: &crate::shell::WindowElement,
        max: smithay::utils::Size<i32, smithay::utils::Buffer>,
    ) -> Option<(smithay::utils::Size<i32, smithay::utils::Buffer>, Vec<u8>)> {
        crate::shell::capture_thumbnail(&mut self.renderer, window, max)
    }
}

pub fn run_x11() {
    let mut event_loop = match EventLoop::try_new() {
        Ok(event_loop) => event_loop,
        Err(err) => {
            error!(?err, "Failed to create the event loop");
            return;
        }
    };
    let display = match Display::new() {
        Ok(display) => display,
        Err(err) => {
            error!(?err, "Failed to create the Wayland display");
            return;
        }
    };
    let mut display_handle = display.handle();

    let backend = match X11Backend::new() {
        Ok(backend) => backend,
        Err(err) => {
            error!(?err, "Failed to initialize the X11 backend");
            return;
        }
    };
    let handle = backend.handle();

    // Obtain the DRM node the X server uses for direct rendering.
    let (node, fd) = match handle.drm_node() {
        Ok(ret) => ret,
        Err(err) => {
            error!(?err, "Could not get DRM node used by X server");
            return;
        }
    };

    // Create the gbm device for buffer allocation.
    let device = match gbm::Device::new(DeviceFd::from(fd)) {
        Ok(device) => device,
        Err(err) => {
            error!(?err, "Failed to create the GBM device");
            return;
        }
    };
    // Initialize EGL using the GBM device.
    let egl = match unsafe { EGLDisplay::new(device.clone()) } {
        Ok(egl) => egl,
        Err(err) => {
            error!(?err, "Failed to create an EGL display");
            return;
        }
    };
    // Create the OpenGL context
    let context = match EGLContext::new(&egl) {
        Ok(context) => context,
        Err(err) => {
            error!(?err, "Failed to create an EGL context");
            return;
        }
    };

    let window = match WindowBuilder::new().title("Oxide Desktop").build(&handle) {
        Ok(window) => window,
        Err(err) => {
            error!(?err, "Failed to create the first X11 window");
            return;
        }
    };

    let skip_vulkan = std::env::var("ANVIL_NO_VULKAN")
        .map(|x| {
            x == "1" || x.to_lowercase() == "true" || x.to_lowercase() == "yes" || x.to_lowercase() == "y"
        })
        .unwrap_or(false);

    let vulkan_allocator = if !skip_vulkan {
        Instance::new(Version::VERSION_1_2, None)
            .ok()
            .and_then(|instance| {
                PhysicalDevice::enumerate(&instance).ok().and_then(|devices| {
                    devices
                        .filter(|phd| phd.has_device_extension(ext::physical_device_drm::NAME))
                        .find(|phd| {
                            phd.primary_node().ok().flatten() == Some(node)
                                || phd.render_node().ok().flatten() == Some(node)
                        })
                })
            })
            .and_then(|physical_device| {
                VulkanAllocator::new(
                    &physical_device,
                    ImageUsageFlags::COLOR_ATTACHMENT | ImageUsageFlags::SAMPLED,
                )
                .ok()
            })
    } else {
        None
    };

    let surface = match vulkan_allocator {
        // Create the surface for the window.
        Some(vulkan_allocator) => handle.create_surface(
            &window,
            DmabufAllocator(vulkan_allocator),
            context
                .dmabuf_render_formats()
                .iter()
                .map(|format| format.modifier),
        ),
        None => handle.create_surface(
            &window,
            DmabufAllocator(GbmAllocator::new(device, GbmBufferFlags::RENDERING)),
            context
                .dmabuf_render_formats()
                .iter()
                .map(|format| format.modifier),
        ),
    };
    let surface = match surface {
        Ok(surface) => surface,
        Err(err) => {
            error!(?err, "Failed to create the X11 surface");
            return;
        }
    };

    #[cfg_attr(not(feature = "egl"), allow(unused_mut))]
    let mut renderer = match unsafe { GlesRenderer::new(context) } {
        Ok(renderer) => renderer,
        Err(err) => {
            error!(?err, "Failed to initialize the renderer");
            return;
        }
    };

    #[cfg(feature = "egl")]
    if renderer.bind_wl_display(&display.handle()).is_ok() {
        info!("EGL hardware-acceleration enabled");
    }

    let dmabuf_formats = renderer.dmabuf_formats();
    let mut dmabuf_state = DmabufState::new();
    let (dmabuf_global, dmabuf_default_feedback) =
        match DmabufFeedbackBuilder::new(node.dev_id(), dmabuf_formats.clone()).build() {
            Ok(feedback) => {
                let global = dmabuf_state.create_global_with_default_feedback::<AnvilState<X11Data>>(
                    &display.handle(),
                    &feedback,
                );
                (global, Some(feedback))
            }
            Err(err) => {
                // No usable dmabuf feedback: fall back to the v3 protocol
                // rather than refusing to start the X11 backend.
                warn!(?err, "failed to build dmabuf feedback, dmabuf will use v3");
                let global = dmabuf_state
                    .create_global::<AnvilState<X11Data>>(&display.handle(), dmabuf_formats);
                (global, None)
            }
        };

    let size = {
        let s = window.size();

        (s.w as i32, s.h as i32).into()
    };

    // An X11 window is a window like any other, and its refresh is the X screen's, which
    // this does not ask for: the app's `x11rb` is not the version smithay's X11 backend
    // exposes its connection with, so RandR is not reachable from here. 60Hz, as before.
    let mode = Mode {
        size,
        refresh: 60_000,
    };
    info!(
        width = mode.size.w,
        height = mode.size.h,
        refresh = mode.refresh,
        "output mode"
    );

    #[cfg(feature = "debug")]
    #[allow(deprecated)]
    let fps_image = match image::io::Reader::with_format(
        std::io::Cursor::new(FPS_NUMBERS_PNG),
        image::ImageFormat::Png,
    )
    .decode()
    {
        Ok(image) => image,
        Err(err) => {
            error!(?err, "Failed to decode the FPS texture");
            return;
        }
    };
    #[cfg(feature = "debug")]
    let fps_texture = match renderer.import_memory(
        &fps_image.to_rgba8(),
        Fourcc::Abgr8888,
        (fps_image.width() as i32, fps_image.height() as i32).into(),
        false,
    ) {
        Ok(texture) => texture,
        Err(err) => {
            error!(?err, "Unable to upload the FPS texture");
            return;
        }
    };
    #[cfg(feature = "debug")]
    let mut fps_element = FpsElement::new(fps_texture);
    let output = Output::new(
        OUTPUT_NAME.to_string(),
        PhysicalProperties {
            size: (0, 0).into(),
            subpixel: Subpixel::Unknown,
            make: "Smithay".into(),
            model: "X11".into(),
            serial_number: "Unknown".into(),
        },
    );
    let _global = output.create_global::<AnvilState<X11Data>>(&display.handle());
    output.change_current_state(Some(mode), None, None, Some((0, 0).into()));
    output.set_preferred(mode);

    let damage_tracker = OutputDamageTracker::from_output(&output);

    let data = X11Data {
        render: true,
        mode,
        surface,
        renderer,
        damage_tracker,
        dmabuf_state,
        _dmabuf_global: dmabuf_global,
        _dmabuf_default_feedback: dmabuf_default_feedback,
        #[cfg(feature = "debug")]
        fps: fps_ticker::Fps::default(),
    };

    let mut state = AnvilState::init(display, event_loop.handle(), data, true);
    state
        .shm_state
        .update_formats(state.backend_data.renderer.shm_formats());
    state.space.map_output(&output, (0, 0));

    let output_clone = output.clone();
    if let Err(err) = event_loop
        .handle()
        .insert_source(backend, move |event, _, data| match event {
            X11Event::CloseRequested { .. } => {
                data.running.store(false, Ordering::SeqCst);
            }
            X11Event::Resized { new_size, .. } => {
                // A zero-sized X11 window is not a display mode.
                if new_size.w <= 0 || new_size.h <= 0 {
                    return;
                }
                let output = &output_clone;
                let size = { (new_size.w as i32, new_size.h as i32).into() };

                crate::shell::capture_relative_geometries(&data.space, output);
                data.backend_data.mode = Mode {
                    size,
                    refresh: 60_000,
                };
                if let Some(current) = output.current_mode() {
                    output.delete_mode(current);
                }
                output.change_current_state(Some(data.backend_data.mode), None, None, None);
                output.set_preferred(data.backend_data.mode);
                crate::shell::fixup_positions(&mut data.space, data.pointer.current_location());
                crate::shell::apply_relative_geometries(&mut data.space, output);

                data.backend_data.render = true;
            }
            X11Event::PresentCompleted { .. } | X11Event::Refresh { .. } => {
                data.backend_data.render = true;
            }
            X11Event::Input { event, .. } => data.process_input_event_windowed(event, OUTPUT_NAME),
            X11Event::Focus { focused: false, .. } => {
                data.release_all_keys();
            }
            _ => {}
        })
    {
        error!(?err, "Failed to insert the X11 backend into the event loop");
        return;
    }

    #[cfg(feature = "xwayland")]
    state.start_xwayland();

    info!("Initialization completed, starting the main loop.");

    let mut pointer_element = PointerElement::with_cursor(crate::cursor::Cursor::load());

    while state.running.load(Ordering::SeqCst) {
        // Dispatch pending Wayland client requests (configure acks and buffer
        // commits) BEFORE rendering so a commit is shown in this frame rather
        // than the next loop iteration.
        if event_loop
            .dispatch(Some(Duration::from_millis(16)), &mut state)
            .is_err()
        {
            state.running.store(false, Ordering::SeqCst);
            break;
        }
        state.reap_closing_windows();
        state.space.refresh();
        state.popups.cleanup();
        if let Err(err) = display_handle.flush_clients() {
            warn!(%err, "failed to flush a client");
        }

        state.tick_animations();

        if state.backend_data.render {
            profiling::scope!("render_frame");

            let now = state.clock.now();
            let frame_target = now
                + output
                    .current_mode()
                    .map(|mode| Duration::from_secs_f64(1_000f64 / mode.refresh as f64))
                    .unwrap_or_default();
            state.pre_repaint(&output, frame_target);

            let dim_alpha = state.dim_alpha(Instant::now());
            let blackout_alpha = state.blackout_alpha(Instant::now());
            let screensaver_alpha = state.screensaver_alpha(Instant::now());
            let lock_curtain_alpha = state.lock_curtain_alpha(Instant::now());

            crate::shell::capture_window_snapshots(&state.space, &mut state.backend_data.renderer);

            let backend_data = &mut state.backend_data;
            // We need to borrow everything we want to refer to inside the renderer callback otherwise rustc is unhappy.
            #[cfg(feature = "debug")]
            let fps = backend_data.fps.avg().round() as u32;
            #[cfg(feature = "debug")]
            fps_element.update_fps(fps);

            let (mut buffer, age) = match backend_data.surface.buffer() {
                Ok(buffer) => buffer,
                Err(err) => {
                    // A lost/reallocating buffer is a skipped frame, not a
                    // reason to take the compositor down. Resetting lets the
                    // next pass allocate one again.
                    warn!(?err, "X11 surface had no buffer; skipping this frame");
                    backend_data.surface.reset_buffers();
                    profiling::finish_frame!();
                    continue;
                }
            };
            let mut fb = match backend_data.renderer.bind(&mut buffer) {
                Ok(fb) => fb,
                Err(err) => {
                    error!("Error while binding buffer: {}", err);
                    profiling::finish_frame!();
                    continue;
                }
            };

            #[cfg(feature = "debug")]
            if let Some(renderdoc) = state.renderdoc.as_mut() {
                renderdoc.start_frame_capture(
                    backend_data.renderer.egl_context().get_context_handle(),
                    std::ptr::null(),
                );
            }

            let mut elements: Vec<CustomRenderElements<GlesRenderer>> = Vec::new();

            // draw the cursor as relevant
            // reset the cursor if the surface is no longer alive
            let mut reset = false;
            if let CursorImageStatus::Surface(ref surface) = state.cursor_status {
                reset = !surface.alive();
            }
            if reset {
                state.cursor_status = CursorImageStatus::default_named();
            }
            // The cursor is drawn by the compositor (including named shapes),
            // so keep the host cursor hidden.
            let cursor_visible = false;

            let scale = Scale::from(output.current_scale().fractional_scale());
            let cursor_hotspot = if let CursorImageStatus::Surface(ref surface) = state.cursor_status {
                compositor::with_states(surface, |states| {
                    states
                        .data_map
                        .get::<Mutex<CursorImageAttributes>>()
                        .and_then(|attrs| attrs.lock().ok().map(|a| a.hotspot))
                        .unwrap_or_default()
                })
            } else {
                (0, 0).into()
            };
            let cursor_pos = state.pointer.current_location();

            pointer_element.set_status(state.cursor_status.clone());
            elements.extend(
                pointer_element.render_elements(
                    &mut backend_data.renderer,
                    (cursor_pos - cursor_hotspot.to_f64())
                        .to_physical(scale)
                        .to_i32_round(),
                    scale,
                    1.0,
                ),
            );

            // draw the dnd icon if any
            if let Some(icon) = state.dnd_icon.as_ref() {
                let dnd_icon_pos = (cursor_pos + icon.offset.to_f64())
                    .to_physical(scale)
                    .to_i32_round();
                if icon.surface.alive() {
                    elements.extend(AsRenderElements::<GlesRenderer>::render_elements(
                        &smithay::desktop::space::SurfaceTree::from_surface(&icon.surface),
                        &mut backend_data.renderer,
                        dnd_icon_pos,
                        scale,
                        1.0,
                    ));
                }
            }

            #[cfg(feature = "debug")]
            elements.push(CustomRenderElements::Fps(fps_element.clone()));

            let render_res = render_output(
                &output,
                &state.space,
                elements,
                &mut backend_data.renderer,
                &mut fb,
                &mut backend_data.damage_tracker,
                age.into(),
                state.show_window_preview,
                dim_alpha,
                blackout_alpha,
                screensaver_alpha,
                lock_curtain_alpha,
            );

            match render_res {
                Ok(render_output_result) => {
                    trace!("Finished rendering");
                    let submitted = if let Err(err) = backend_data.surface.submit() {
                        backend_data.surface.reset_buffers();
                        warn!("Failed to submit buffer: {}. Retrying", err);
                        false
                    } else {
                        true
                    };

                    let states = render_output_result.states;

                    update_primary_scanout_output(
                        &state.space,
                        &output,
                        &state.dnd_icon,
                        &state.cursor_status,
                        &states,
                    );

                    #[cfg(feature = "debug")]
                    let rendered = render_output_result.damage.is_some();
                    if render_output_result.damage.is_some() {
                        let mut output_presentation_feedback =
                            take_presentation_feedback(&output, &state.space, &states);
                        output_presentation_feedback.presented(
                            frame_target,
                            output
                                .current_mode()
                                .map(|mode| {
                                    Refresh::fixed(Duration::from_secs_f64(1_000f64 / mode.refresh as f64))
                                })
                                .unwrap_or(Refresh::Unknown),
                            0,
                            wp_presentation_feedback::Kind::Vsync,
                        )
                    }

                    #[cfg(feature = "debug")]
                    if rendered {
                        if let Some(renderdoc) = state.renderdoc.as_mut() {
                            renderdoc.end_frame_capture(
                                state.backend_data.renderer.egl_context().get_context_handle(),
                                std::ptr::null(),
                            );
                        }
                    } else if let Some(renderdoc) = state.renderdoc.as_mut() {
                        renderdoc.discard_frame_capture(
                            state.backend_data.renderer.egl_context().get_context_handle(),
                            std::ptr::null(),
                        );
                    }

                    state.backend_data.render = !submitted;

                    // Send frame events so that client start drawing their next frame
                    state.post_repaint(&output, frame_target, None, &states);
                }
                Err(err) => {
                    #[cfg(feature = "debug")]
                    if let Some(renderdoc) = state.renderdoc.as_mut() {
                        renderdoc.discard_frame_capture(
                            backend_data.renderer.egl_context().get_context_handle(),
                            std::ptr::null(),
                        );
                    }

                    backend_data.surface.reset_buffers();
                    error!("Rendering error: {}", err);
                    // Render errors are logged and the buffers reset; context loss
                    // is not recovered here.
                }
            }

            // Prune the renderer's texture caches; nothing else does it here, so
            // unreferenced dmabuf imports would accumulate.
            if let Err(err) = state.backend_data.renderer.cleanup_texture_cache() {
                warn!("Failed to clean up renderer texture cache: {}", err);
            }

            #[cfg(feature = "debug")]
            state.backend_data.fps.tick();
            window.set_cursor_visible(cursor_visible);
            profiling::finish_frame!();
        }
    }
}
