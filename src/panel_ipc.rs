//! Compositor side of the panel IPC.
//!
//! The panel is a separate Qt process and cannot read the compositor's window list
//! directly, so the two talk over a Unix socket speaking [`crate::panel_proto`] — the
//! length-prefixed framing defined there, which both halves of this connection share.
//!
//! Everything about *when* to speak lives here; everything about *how a message is
//! framed* lives in the protocol module. That split is deliberate: framing is the part
//! where a mistake is invisible until the panel stops working entirely.
//!
//! The socket is polled from [`AnvilState::tick_panel`] on the frame loop, so no calloop
//! source is needed and no panel message can arrive while the compositor is mid-frame.
//! That same tick keeps the panel process alive: one that exits or never connects is
//! respawned with a backoff, so a lost panel reappears instead of staying gone.

use std::{
    io::{ErrorKind, Read, Write},
    os::unix::net::{UnixListener, UnixStream},
    path::PathBuf,
    process::{Child, Command, Stdio},
    sync::atomic::Ordering,
    time::{Duration, Instant},
};

use tracing::{debug, info, warn};

use smithay::utils::{IsAlive, Point};

use crate::{
    focus::KeyboardFocusTarget,
    panel_proto::{self, FrameWriter},
    shell::WindowElement,
    state::{AnvilState, Backend, EndSession, PendingSessionEnd},
};

/// The windows that did not close, out of the ones that were asked to.
///
/// The asked-for and the still-there are both lists of the same ids, and the
/// answer is the ones in both.
fn windows_still_there(asked: &[u64], still_there: &[u64]) -> Vec<u64> {
    asked
        .iter()
        .copied()
        .filter(|id| still_there.contains(id))
        .collect()
}

const MAX_DOCK_APPS: usize = 256;

/// How long the apps are given to close before the ones that will not are
/// named.
///
/// Short on purpose: the person has already confirmed the logout, so this is
/// only long enough to let a well-behaved app answer, not a budget for saving.
const SESSION_CLOSE_GRACE: Duration = Duration::from_millis(250);

/// Once every app is gone, give their close animations this long to finish
/// before the desktop's own exit animation starts. Measured from the last
/// window leaving, not from the button press: a slow app must not eat into
/// the time its animation needs.
const CLOSE_ANIMATION_GRACE: Duration = Duration::from_millis(250);

/// How many window previews may be rendered in a single frame.
///
/// A preview is a bounded GPU downscale plus a small readback and an area average,
/// which is far too much to repeat for every window the panel happens to be asking about
/// at once. Capping it keeps the frame time flat; the panel re-asks, so the previews
/// take turns and each settles at frame_rate / n fps.
///
/// Two fits a 60Hz frame with room to spare, and is what lets four changing windows each
/// update at the panel's 30Hz. Drop it to 1 on a slower machine with
/// `OXIDE_PANEL_THUMBNAILS_PER_TICK`.
const PANEL_THUMBNAILS_PER_TICK: usize = 2;

/// How many queued requests one tick may look at, over and above the render budget.
///
/// Only a backstop: a window that needs no render is dropped from the queue as it is
/// seen, so this is not normally reached.
const PANEL_PREVIEWS_EXAMINED_PER_TICK: usize = 32;

/// Ceiling on unsent preview bytes before new previews are dropped.
///
/// Imagery is the first thing worth losing: a late preview is worth more than a stale
/// one, and the window list is what the panel needs to stay usable. The panel also
/// re-asks for anything it did not get, so a dropped frame is a delay rather than a
/// permanent blank.
const MAX_OUT_BACKLOG: usize = 4 << 20;

/// How long to wait before accepting a connection again after one has gone.
///
/// Without this, a panel that is restarted in a tight loop has the compositor accepting
/// and dropping a connection every tick. It also bounds how quickly a second client can
/// take over the socket, which matters because the socket has no authentication: see
/// [`PanelIpc::accept`].
const RECONNECT_GRACE: Duration = Duration::from_millis(250);

/// How long a freshly spawned panel may take to connect before we give up on
/// it and try again. A healthy panel connects well under a second after GTK
/// starts; anything longer means it hung before reaching us.
const CONNECT_TIMEOUT: Duration = Duration::from_secs(10);

/// Delay before the first respawn attempt after the panel went away.
const RESPAWN_DELAY: Duration = Duration::from_millis(500);

/// Cap on the respawn backoff, so a persistently broken panel still gets
/// retried about twice a minute instead of spinning.
const MAX_RESPAWN_DELAY: Duration = Duration::from_secs(30);

fn panel_thumbnails_per_tick() -> usize {
    std::env::var("OXIDE_PANEL_THUMBNAILS_PER_TICK")
        .ok()
        .and_then(|value| value.parse::<usize>().ok())
        .filter(|value| *value > 0)
        .unwrap_or(PANEL_THUMBNAILS_PER_TICK)
}

/// The socket the panel connects to for a given Wayland display name.
pub fn socket_path(socket_name: &str) -> PathBuf {
    let dir = std::env::var_os("XDG_RUNTIME_DIR")
        .map(PathBuf::from)
        .unwrap_or_else(|| PathBuf::from("/tmp"));
    dir.join(format!("oxide-panel-{socket_name}.sock"))
}

/// A message from the panel.
#[derive(Debug)]
pub enum PanelMessage {
    /// Focus the window with this id.
    Focus(u64),
    /// Close the window with this id, and only that one.
    Close(u64),
    /// Start the app with this id.
    ///
    /// An id rather than a command line, so the panel cannot ask for something
    /// to be run that was never an installed application: the compositor looks
    /// the id up in the desktop entries itself and runs what it finds, or
    /// nothing.
    Launch(String),
    /// The panel is showing a preview of this window and wants it scaled to fit
    /// inside the given box.
    Preview {
        id: u64,
        max_width: i32,
        max_height: i32,
        /// The panel has nothing for this window, so answer even if the pixels
        /// have not changed.
        ///
        /// A window that cannot be rendered — minimized, so unmapped and with
        /// nothing to capture — can only be answered from the last frame
        /// captured for it, and the panel is asking precisely because it does
        /// not have that frame. Without this the request would be dropped as
        /// already-current and the panel would never get one.
        wanted: bool,
    },
    /// The desktop accent color, as linear-ish sRGB components.
    Accent([f32; 3]),
    /// End the session: the compositor is what is running it, so it is what
    /// goes -- once the apps have been asked to close.
    Logout,
    /// Power the machine off, once the apps have been asked to close.
    Shutdown,
    /// End the session whatever the apps say.
    Force,
    /// Darken every output behind the panel's question, or take the dim off.
    ///
    /// The overlay is the compositor's to draw: it can cover every output and
    /// animate at the output's own rate, which a fullscreen client surface
    /// cannot (see [`crate::dim`]).
    Dim(bool),
    /// Take the request back.
    Cancel,
    /// Reserve this many pixels at the panel's edge as its strip.
    ///
    /// The Qt panel is an ordinary toplevel the compositor treats as a panel,
    /// so it is not a layer-shell exclusive zone and has to say how much room
    /// the bar keeps. Sent on every connect; 0 gives the room back.
    Reserve(i32),
    /// Give the panel the keyboard (true) or hand it back (false).
    Grab(bool),
    /// The panel told us where its app squares are.
    Dock(Vec<(String, f64, f64)>),
    /// A tray item was clicked; ask it to activate itself.
    TrayActivate(String),
    /// The lock screen finished successfully; the session may be shown again.
    Unlock,
}

/// A window preview on its way to the panel.
#[derive(Debug, Clone)]
pub struct PanelImage {
    pub id: u64,
    pub width: i32,
    pub height: i32,
    /// Tightly packed R, G, B, A rows, top-down, `width * height * 4` bytes.
    pub pixels: Vec<u8>,
}

/// The compositor's end of the panel connection.
#[derive(Debug)]
pub struct PanelIpc {
    listener: UnixListener,
    conn: Option<UnixStream>,
    reader: panel_proto::FrameReader,
    last_snapshot: String,
    /// Whole frames waiting to be handed to the kernel.
    out: FrameWriter,
    /// When a connection was last lost, so a flapping client cannot spin the compositor.
    last_disconnect: Option<Instant>,
    /// The panel process. `None` means the next tick should try to spawn one.
    child: Option<Child>,
    exe: PathBuf,
    socket_name: String,
    /// When the current child was spawned, for the connect timeout.
    spawned_at: Instant,
    /// Whether the child ever connected since it was spawned.
    child_connected: bool,
    /// Consecutive failures, driving the respawn backoff. Reset when a panel
    /// actually connects.
    spawn_failures: u32,
    /// Earliest moment the next spawn attempt may happen.
    next_spawn_at: Instant,
}

/// What one parsed frame turned out to be.
#[derive(Debug)]
enum Incoming {
    Message(PanelMessage),
    /// Well-framed but not a message we know, or not one we will act on.
    ///
    /// Never fatal. A frame that is framed correctly has, by definition, been read past
    /// exactly: the length said where it ended, so a message we cannot interpret costs
    /// that one message and nothing else. Only the framer itself can report that a stream
    /// is unreadable, and it does so separately.
    Ignored,
}

impl PanelIpc {
    pub fn new(listener: UnixListener, exe: PathBuf, socket_name: String) -> Self {
        Self {
            listener,
            conn: None,
            reader: panel_proto::FrameReader::new(),
            last_snapshot: String::new(),
            out: FrameWriter::new(),
            last_disconnect: None,
            child: None,
            exe,
            socket_name,
            spawned_at: Instant::now(),
            child_connected: false,
            spawn_failures: 0,
            next_spawn_at: Instant::now(),
        }
    }

    /// Whether a panel is attached.
    pub fn is_connected(&self) -> bool {
        self.conn.is_some()
    }

    /// Keep a panel process running: respawn one that exited, and give up on
    /// one that spawned but never connected. The backoff keeps a panel that
    /// crashes on startup from turning into a tight respawn loop, while a
    /// panel that ran fine and died is retried almost immediately.
    fn supervise(&mut self) {
        let exited = match self.child.as_mut() {
            Some(child) => child.try_wait().ok().flatten(),
            None => None,
        };
        if let Some(status) = exited {
            warn!(?status, "panel exited; respawning");
            self.child = None;
            self.queue_respawn();
        }
        if self.child.is_none() {
            self.spawn_child();
            return;
        }
        if !self.child_connected
            && self.conn.is_none()
            && self.spawned_at.elapsed() >= CONNECT_TIMEOUT
        {
            warn!("panel never connected; respawning");
            if let Some(mut child) = self.child.take() {
                let _ = child.kill();
                let _ = child.wait();
            }
            self.queue_respawn();
            self.spawn_child();
        }
    }

    /// Spawn the panel process. The listener survives across restarts, so a
    /// respawned panel just connects to the same socket.
    fn spawn_child(&mut self) {
        if Instant::now() < self.next_spawn_at {
            return;
        }
        let path = socket_path(&self.socket_name);
        self.spawned_at = Instant::now();
        self.child_connected = false;
        match Command::new(&self.exe)
            .arg("--panel")
            .env("WAYLAND_DISPLAY", &self.socket_name)
            .env("QT_QPA_PLATFORM", "wayland")
            .env("OXIDE_PANEL_SOCKET", &path)
            .stdin(Stdio::null())
            .spawn()
        {
            Ok(child) => {
                self.child = Some(child);
                tracing::info!(socket = %self.socket_name, "Started the panel");
            }
            Err(err) => {
                warn!(%err, "Failed to start the panel");
                self.queue_respawn();
            }
        }
    }

    fn queue_respawn(&mut self) {
        self.spawn_failures = self.spawn_failures.saturating_add(1);
        self.next_spawn_at = Instant::now() + respawn_delay(self.spawn_failures);
    }

    /// Accept a pending connection and return the messages received since the last call.
    pub fn poll(&mut self) -> Vec<PanelMessage> {
        self.accept();
        let Some(conn) = self.conn.as_mut() else {
            return Vec::new();
        };

        // Read everything the socket has, then hand it to the framer. Read and parse are
        // separate steps because a frame may be split across any number of reads; the
        // framer holds the partial one and this function does not need to care.
        let mut buf = [0u8; 64 * 1024];
        let mut fatal = None;
        loop {
            match conn.read(&mut buf) {
                Ok(0) => {
                    debug!("panel disconnected");
                    fatal = Some(panel_proto::FrameError::Closed);
                    break;
                }
                Ok(n) => self.reader.feed(&buf[..n]),
                Err(err) if err.kind() == ErrorKind::WouldBlock => break,
                Err(err) if err.kind() == ErrorKind::Interrupted => continue,
                Err(err) => {
                    debug!(%err, "panel: read failed");
                    fatal = Some(panel_proto::FrameError::Closed);
                    break;
                }
            }
        }

        // A dying socket can still have whole frames buffered after it:
        // parse those first, so a final "grab 0" is not lost with the
        // connection, then drop what is left.
        let mut messages = Vec::new();
        loop {
            let Some(frame) = self.reader.next_frame() else {
                break;
            };
            match frame {
                Err(err) => {
                    // A stream we cannot parse has no recoverable position, so there is
                    // nothing to do but close it and wait for the panel to come back.
                    debug!(%err, "panel: dropping connection");
                    self.drop_connection();
                    return Vec::new();
                }
                Ok(frame) => match parse_frame(&frame) {
                    Incoming::Message(message) => messages.push(message),
                    Incoming::Ignored => {}
                },
            }
        }
        if fatal.is_some() {
            self.drop_connection();
        }
        messages
    }

    /// Take a pending connection, if the grace period has passed.
    ///
    /// The socket is unauthenticated, so anything that can `connect()` to it becomes
    /// *the* panel and the real one is displaced — and with it the ability to ask the
    /// compositor for a preview of any size it likes. That is a same-user nuisance
    /// rather than a privilege boundary (the socket is in the user's runtime directory,
    /// so only the user can reach it at all), but it is also a bug for the ordinary
    /// case: two panels started at once, or one restarting, would fight over the
    /// connection every frame. So the first connection wins and holds it until it
    /// drops.
    fn accept(&mut self) {
        if self.conn.is_some() {
            return;
        }
        if let Some(last) = self.last_disconnect
            && last.elapsed() < RECONNECT_GRACE
        {
            return;
        }
        match self.listener.accept() {
            Ok((stream, _)) => {
                if stream.set_nonblocking(true).is_err() {
                    warn!("panel: could not make the connection non-blocking");
                    return;
                }
                self.conn = Some(stream);
                self.reader.reset();
                self.last_snapshot.clear();
                self.out.reset();
                // The panel is healthy: the respawn backoff resets, and the
                // connect timeout stops watching for this child.
                self.child_connected = true;
                self.spawn_failures = 0;
                tracing::info!("Panel connected");
            }
            Err(err) if err.kind() == ErrorKind::WouldBlock => {}
            Err(err) if err.kind() == ErrorKind::Interrupted => {}
            Err(err) => debug!(%err, "panel: accept failed"),
        }
    }

    /// Forget the current panel, so a new one can take the socket.
    fn drop_connection(&mut self) {
        self.conn = None;
        self.reader.reset();
        // Whatever was queued was for a panel that is no longer listening,
        // including a partly transmitted frame the dead socket already took.
        self.out.reset();
        self.last_snapshot.clear();
        self.last_disconnect = Some(Instant::now());
    }

    /// Whether the backlog is too full to be worth adding to.
    ///
    /// Asked *before* a window is rendered, not after. Rendering a preview costs a GPU
    /// readback of the window's whole content plus an area average over it, and if the
    /// result then has nowhere to go the window is not marked as previewed, so it is
    /// rendered again on the next tick — which fills the backlog further. With enough
    /// windows open that loop runs every tick: the compositor spends its whole frame
    /// re-rendering previews nobody receives, and the session drags. Skipping the render
    /// while the backlog is full breaks it, because the window is simply still owed a
    /// preview and is asked again when there is room.
    pub fn backlog_full(&self) -> bool {
        self.out.queued() > MAX_OUT_BACKLOG / 2
    }

    /// Send a window preview, if it fits the backlog and the frame is well-formed.
    ///
    /// Returns whether it was queued. A caller that has marked a window's preview as
    /// delivered must only do so when this says yes: a preview dropped here is one the
    /// panel never sees, and the panel has no way to ask again except by reporting that
    /// it has nothing.
    pub fn send_image(&mut self, image: &PanelImage) -> bool {
        if self.conn.is_none() {
            return false;
        }
        let Some(frame) = panel_proto::encode_image(
            image.id,
            image.width,
            image.height,
            &image.pixels,
        ) else {
            // Our own renderer produced something the framing cannot describe. Not
            // recoverable by retrying, and not the panel's fault.
            warn!(
                id = image.id,
                width = image.width,
                height = image.height,
                len = image.pixels.len(),
                "Refusing to send a preview whose size does not match its pixels",
            );
            return false;
        };
        if self.out.queued() + frame.len() > MAX_OUT_BACKLOG {
            debug!("panel: dropping preview, too far behind");
            return false;
        }
        self.out.push_image(frame);
        true
    }

    /// Hand as much of the backlog to the kernel as it will take.
    ///
    /// A short write or `WouldBlock` only means the panel has not caught up yet, so the
    /// remainder stays queued for the next tick — and stays a *whole frame*, since
    /// [`FrameWriter`] never lets a frame be split across the queue. Only a real error
    /// drops the connection.
    pub fn flush(&mut self) {
        let Some(conn) = self.conn.as_mut() else {
            self.out.clear();
            return;
        };
        loop {
            let Some(chunk) = self.out.next_chunk() else {
                return;
            };
            // The kernel cannot block here (the stream is non-blocking) and the chunk
            // borrows the writer, so the borrow is released before the write is recorded.
            let result = {
                let chunk = chunk.to_vec();
                conn.write(&chunk)
            };
            match result {
                Ok(0) => return,
                Ok(written) => self.out.advance(written),
                Err(err) if err.kind() == ErrorKind::WouldBlock => return,
                Err(err) if err.kind() == ErrorKind::Interrupted => continue,
                Err(err) => {
                    debug!(?err, "panel: write failed");
                    self.drop_connection();
                    return;
                }
            }
        }
    }

    /// Say something to the panel.
    ///
    /// A plain text frame at the back of the queue, not a priority one: the
    /// priority slot belongs to the window list, and a message that went in
    /// front of it would be read before the list it is about.
    pub fn send_message(&mut self, message: &str) {
        if self.conn.is_none() {
            return;
        }
        self.out.push_text(message);
    }

    /// Ask the panel to open its app menu.
    ///
    /// A plain text frame at the back of the queue, not a priority one: the
    /// priority slot belongs to the window list, and a menu that opened by
    /// dropping the list would be a menu that opened a window list behind it.
    pub fn open_menu(&mut self) {
        if self.conn.is_none() {
            return;
        }
        self.out.push_text("menu");
    }

    /// Queue a window-list snapshot if it differs from the last one sent.
    ///
    /// It supersedes any *older window list* still queued. A preview is not
    /// touched: the panel asked for those pixels, and the sender has recorded
    /// them as delivered, so dropping one here would leave the panel waiting
    /// for a frame it will never ask for again. The one thing that cannot be
    /// dropped is a frame already part way into the socket — see
    /// [`FrameWriter::push_priority`].
    pub fn send(&mut self, snapshot: &str) {
        if snapshot == self.last_snapshot || self.conn.is_none() {
            return;
        }
        self.out.push_priority(snapshot);
        self.last_snapshot.clear();
        self.last_snapshot.push_str(snapshot);
    }
}

/// Read one frame into a message, or say why it is not one.
///
/// Everything here is written to be *total*: no input reaches the state machine without
/// going through a parse that has checked it, because these are the only values that
/// reach the rest of the compositor. An app id is a string a client chose; a window id
/// and a preview size are numbers that arrive over a socket with no authentication on
/// it. Anything that cannot be understood is dropped, and anything that cannot be read
/// *past* takes the connection with it.
fn parse_dock(fields: &[String]) -> Option<Vec<(String, f64, f64)>> {
    let count: usize = fields.get(1)?.parse().ok()?;
    if count > MAX_DOCK_APPS || fields.len() != 2 + count * 3 {
        return None;
    }
    let mut items = Vec::with_capacity(count);
    for index in 0..count {
        let base = 2 + index * 3;
        let id = panel_proto::sanitize(&panel_proto::truncate(&fields[base]));
        let x: f64 = fields[base + 1].parse().ok()?;
        let y: f64 = fields[base + 2].parse().ok()?;
        if id.is_empty() || !x.is_finite() || !y.is_finite() {
            return None;
        }
        items.push((id, x.clamp(-10000.0, 10000.0), y.clamp(-10000.0, 10000.0)));
    }
    Some(items)
}

fn parse_frame(frame: &[u8]) -> Incoming {
    // A preview is the only frame carrying pixels, and it is distinguished by the header
    // inside it rather than by the frame length. The compositor never receives one; the
    // check is for a peer that is not the panel.
    if frame.starts_with(b"img\t") {
        debug!("panel: ignoring an image frame, images only go the other way");
        return Incoming::Ignored;
    }

    let Some(fields) = panel_proto::parse_text(frame) else {
        return Incoming::Ignored;
    };
    match fields.first().map(String::as_str) {
        Some("focus") => match one_number(&fields) {
            Some(id) => Incoming::Message(PanelMessage::Focus(id)),
            None => Incoming::Ignored,
        },
        Some("close") => match one_number(&fields) {
            Some(id) => Incoming::Message(PanelMessage::Close(id)),
            None => Incoming::Ignored,
        },
        Some("launch") => match fields.get(1) {
            // Already sanitized by the framing rule on the sending side, and bounded
            // here in case it was not.
            Some(id) if !id.is_empty() => {
                Incoming::Message(PanelMessage::Launch(panel_proto::truncate(id).to_string()))
            }
            _ => Incoming::Ignored,
        },
        Some("logout") => Incoming::Message(PanelMessage::Logout),
        Some("shutdown") => Incoming::Message(PanelMessage::Shutdown),
        Some("force") => Incoming::Message(PanelMessage::Force),
        Some("dim") => match fields.as_slice() {
            [_, on] if on == "1" => Incoming::Message(PanelMessage::Dim(true)),
            [_, on] if on == "0" => Incoming::Message(PanelMessage::Dim(false)),
            _ => Incoming::Ignored,
        },
        Some("cancel") => Incoming::Message(PanelMessage::Cancel),
        Some("reserve") => match one_number(&fields) {
            Some(height) => Incoming::Message(PanelMessage::Reserve(height.min(4096) as i32)),
            None => Incoming::Ignored,
        },
        Some("grab") => match fields.as_slice() {
            [_, on] if on == "1" => Incoming::Message(PanelMessage::Grab(true)),
            [_, on] if on == "0" => Incoming::Message(PanelMessage::Grab(false)),
            _ => Incoming::Ignored,
        },
        Some("dock") => match parse_dock(&fields) {
            Some(items) => Incoming::Message(PanelMessage::Dock(items)),
            None => Incoming::Ignored,
        },
        Some("tray-activate") => match fields.as_slice() {
            [_, id] if !id.is_empty() => Incoming::Message(PanelMessage::TrayActivate(
                panel_proto::truncate(id).to_string(),
            )),
            _ => Incoming::Ignored,
        },
        Some("unlock") if fields.len() == 1 => Incoming::Message(PanelMessage::Unlock),
        Some("accent") => match parse_accent(&fields) {
            Some(rgb) => Incoming::Message(PanelMessage::Accent(rgb)),
            None => Incoming::Ignored,
        },
        Some("preview") => match parse_preview(&fields) {
            Some(preview) => Incoming::Message(preview),
            None => Incoming::Ignored,
        },
        // A verb from a future version, or one that has been retired. Both are fine: the
        // framing held, so the next frame is still readable.
        _ => Incoming::Ignored,
    }
}

/// The window id in a one-argument message.
///
/// Exactly two fields, verb and id. A message carrying more is not one this version
/// knows how to read, and guessing which field it meant is how a protocol starts
/// meaning different things to each end.
fn one_number(fields: &[String]) -> Option<u64> {
    match fields {
        [verb, id] if !verb.is_empty() => id.parse::<u64>().ok(),
        _ => None,
    }
}

/// `accent\t<red>\t<green>\t<blue>`.
fn parse_accent(fields: &[String]) -> Option<[f32; 3]> {
    let [_verb, red, green, blue, ..] = fields else {
        return None;
    };
    let components = [
        red.parse::<f32>().ok()?,
        green.parse::<f32>().ok()?,
        blue.parse::<f32>().ok()?,
    ];
    // A component outside 0..=1 is a NaN waiting to reach a shader, and `f32::parse`
    // accepts "inf" and "nan" outright.
    if components.iter().any(|c| !c.is_finite() || !(0.0..=1.0).contains(c)) {
        return None;
    }
    Some(components)
}

/// `preview\t<id>\t<width>\t<height>\t<wanted>`.
///
/// The size is checked against the ceiling rather than clamped: clamping would render at
/// one size and announce another, and the panel would then be waiting forever for a frame
/// whose length does not match its header.
fn parse_preview(fields: &[String]) -> Option<PanelMessage> {
    // `wanted` is optional; absent means the panel has nothing, which is the reading that
    // costs at most one cached image.
    let (Some(id), Some(width), Some(height)) = (
        fields.get(1)?.parse::<u64>().ok(),
        fields.get(2)?.parse::<i32>().ok(),
        fields.get(3)?.parse::<i32>().ok(),
    ) else {
        return None;
    };
    panel_proto::image_len(width, height)?;
    let wanted = match fields.get(4) {
        Some(flag) => flag == "1",
        None => true,
    };
    Some(PanelMessage::Preview {
        id,
        max_width: width,
        max_height: height,
        wanted,
    })
}

impl<BackendData: Backend> AnvilState<BackendData> {
    /// Publish the tray list when a client registers or leaves.
    fn send_tray_list(&mut self) {
        if !crate::tray::take_changed() {
            return;
        }
        let items = crate::tray::snapshot();
        let mut message = format!("tray\t{}", items.len());
        for item in items {
            // Titles and icon paths come from tray clients, so they are
            // untrusted: a tab or newline in one would shift every later field.
            message.push('\t');
            message.push_str(&panel_proto::sanitize(&panel_proto::truncate(&item.id)));
            message.push('\t');
            message.push_str(&panel_proto::sanitize(&panel_proto::truncate(&item.icon)));
            message.push('\t');
            message.push_str(&panel_proto::sanitize(&panel_proto::truncate(&item.title)));
        }
        if let Some(ipc) = self.panel_ipc.as_mut() {
            ipc.send_message(&message);
        }
    }

    /// Publish the window list to the panel and handle its messages.
    /// Called once per frame; does nothing when no panel is connected.
    pub fn tick_panel(&mut self) {
        let Some(ipc) = self.panel_ipc.as_mut() else {
            return;
        };
        ipc.supervise();
        let messages = ipc.poll();
        if self.panel_ipc.as_ref().is_some_and(|ipc| !ipc.is_connected()) {
            self.forget_panel_previews();
            // A panel that has gone cannot take its dim down, and a question
            // that is no longer on screen must not leave the desktop dark.
            self.dim = crate::dim::Dim::off();
            return;
        }
        if self.panel_ipc.as_ref().is_some_and(|ipc| ipc.is_connected()) {
            self.send_tray_list();
        }

        // Windows the panel said it had nothing for.
        let mut panel_wants: Vec<u64> = Vec::new();
        // Preview renders are budgeted per tick. One costs a readback of the window's
        // whole content plus an area-average over it, so answering every request that has
        // piled up would put all of that in a single frame and blow the frame time.
        //
        // Requests are *queued*, coalesced by window, rather than answered from the socket
        // in the order they arrived. The panel asks for every window on a timer, so
        // answering in arrival order meant the same first couple of windows were served on
        // every tick and everything after them was never answered at all — one preview
        // updating and the rest frozen. Queued, each window waits its turn, and the whole
        // set settles at frame_rate / n fps.
        // A session that was asked to end: the apps were asked to close, and
        // the ones that would not are named for the panel, so the panel can
        // name them for the person at the keyboard.
        if let Some(mut pending) = self.pending_session_end.take() {
            let still_there: Vec<u64> = self
                .space
                .elements()
                .chain(self.minimized.iter().map(|(window, _)| window))
                .filter(|window| !window.is_ghosting())
                .filter_map(|window| window.with_state(|state| state.panel_id))
                .collect();
            let refusing = windows_still_there(&pending.windows, &still_there);
            if refusing.is_empty() {
                // Every app that was asked has gone. Let their close
                // animations finish before the desktop starts leaving; a
                // slow app does not get to eat into this span.
                let closed_at = *pending.all_closed_at.get_or_insert_with(Instant::now);
                if closed_at.elapsed() >= CLOSE_ANIMATION_GRACE {
                    self.end_session(pending.what);
                } else {
                    self.pending_session_end = Some(pending);
                }
            } else {
                // An app came back before the grace was up: restart the
                // post-close wait once it is gone again.
                pending.all_closed_at = None;
                // The panel shows the apps going, however long that takes,
                // rather than a question with nothing behind it.
                if still_there != pending.sent {
                    pending.sent = still_there.clone();
                    let message = std::iter::once("closing".to_string())
                        .chain(still_there.iter().map(u64::to_string))
                        .collect::<Vec<_>>()
                        .join("\t");
                    if let Some(ipc) = self.panel_ipc.as_mut() {
                        ipc.send_message(&message);
                    }
                }
                // Name the apps that will not close, and keep that list
                // current if one of them closes while the question is up.
                if pending.asked_at.elapsed() >= SESSION_CLOSE_GRACE
                    && (!pending.reported || refusing != pending.refusing)
                {
                    let message = std::iter::once("refusing".to_string())
                        .chain(refusing.iter().map(u64::to_string))
                        .collect::<Vec<_>>()
                        .join("\t");
                    pending.reported = true;
                    pending.refusing = refusing;
                    if let Some(ipc) = self.panel_ipc.as_mut() {
                        ipc.send_message(&message);
                    }
                }
                self.pending_session_end = Some(pending);
            }
        }

        for message in messages {
            match message {
                PanelMessage::Focus(id) => {
                    // A click on a card is a decision: the grid is over, and
                    // that is the window. (The panel has taken itself down; the
                    // end message is for any other way focus can be asked for
                    // while the cards are up.)
                    if self.switcher.take().is_some() {
                        self.hide_switcher();
                    }
                    self.focus_panel_window(id);
                }
                PanelMessage::Close(id) => self.close_panel_window(id),
                PanelMessage::Launch(id) => self.launch_app(&id),
                PanelMessage::Logout => self.begin_session_end(EndSession::Logout),
                PanelMessage::Shutdown => self.begin_session_end(EndSession::Shutdown),
                PanelMessage::Force => {
                    // The panel says anyway: the apps that said no are not
                    // going to get a second chance at it.
                    if let Some(pending) = self.pending_session_end.take() {
                        info!("panel asked to go ahead anyway");
                        self.end_session(pending.what);
                    }
                }
                PanelMessage::Dim(on) => {
                    tracing::debug!(on, "panel asked for the dim");
                    self.set_dim(on);
                }
                PanelMessage::Cancel => {
                    // The panel changed its mind. The apps that were asked to
                    // close may still close: they were asked, and the answer
                    // is theirs to give.
                    self.pending_session_end = None;
                }
                PanelMessage::Accent(rgb) => crate::shell::set_preview_color(rgb),
                PanelMessage::Reserve(height) => crate::shell::set_panel_reserve(height),
                PanelMessage::Grab(on) => self.panel_grab(on),
                PanelMessage::Dock(items) => {
                    self.dock_targets = items
                        .into_iter()
                        .map(|(id, x, y)| (id, Point::from((x, y))))
                        .collect();
                }
                PanelMessage::TrayActivate(id) => crate::tray::activate(&id),
                PanelMessage::Unlock => {
                    self.lock_engaged = false;
                    self.lock_missing_since = None;
                    // The cover comes back down over LOCK_FADE; the desktop
                    // and the bar return through it.
                    if let Some(curtain) = self.lock_curtain.as_mut() {
                        curtain.unlock(Instant::now());
                    }
                    self.refocus_after_lock();
                }
                PanelMessage::Preview {
                    id,
                    max_width,
                    max_height,
                    wanted,
                } => {
                    if wanted {
                        panel_wants.push(id);
                    }
                    if self.panel_preview_queued.insert(id) {
                        self.panel_preview_queue.push_back(id);
                    }
                    // The most recent ask wins for the size. Kept here, on the state,
                    // rather than in a map rebuilt every tick: a window asked for now is
                    // usually served several ticks later, by which time a per-tick map had
                    // forgotten it and the request was dropped unanswered.
                    self.panel_preview_sizes.insert(id, (max_width, max_height));
                }
            }
        }

        // The budget counts *renders*, not requests looked at. A window already showing
        // the right pixels costs nothing to skip and must not use a slot: otherwise the
        // same windows at the front of the queue are examined every tick, render nothing
        // because they are static, and a window that has actually changed behind them is
        // never reached at all. That is what a multi-window preview row looks like from
        // here — the frames never arrive.
        let budget = panel_thumbnails_per_tick();
        // The window list goes out *before* any preview is rendered this tick.
        //
        // The order matters, and it was the wrong way round: a new snapshot supersedes
        // whatever is still queued, so rendering first meant every preview produced on a
        // tick where the window list also changed was discarded before it left. Worse, the
        // window had already been recorded as previewed by then, so it was never asked for
        // again — the cell stayed blank until the menu was closed and reopened.
        let snapshot = self.panel_snapshot();
        if let Some(ipc) = self.panel_ipc.as_mut() {
            ipc.send(&snapshot);
        }

        let mut rendered = 0;
        let mut examined = 0;
        while rendered < budget && examined < PANEL_PREVIEWS_EXAMINED_PER_TICK {
            let Some(id) = self.panel_preview_queue.front().copied() else {
                break;
            };
            examined += 1;
            let forget = |state: &mut Self, id: u64| {
                state.panel_preview_queue.pop_front();
                state.panel_preview_queued.remove(&id);
                state.panel_preview_sizes.remove(&id);
            };
            // No size recorded means a stale entry left over from an earlier request.
            let Some((max_width, max_height)) = self.panel_preview_sizes.get(&id).copied() else {
                forget(self, id);
                continue;
            };
            // A window that has gone is not worth a special case: popping it and finding
            // nothing to render is the same outcome, and this way there is one place that
            // knows what a live window is. Forget it and drop its cached pixels while we
            // are here, so a closed window does not sit in the cache for the rest of the
            // session.
            if self.panel_window(id).is_none() {
                forget(self, id);
                self.panel_cached_previews.remove(&id);
                continue;
            }
            // Nowhere to put it yet. Asked for again later, deliberately: this is the
            // check that stops a full backlog from turning into a re-render every tick.
            if self.panel_ipc.as_ref().is_some_and(|ipc| ipc.backlog_full()) {
                forget(self, id);
                continue;
            }
            if self.panel_preview_is_current(id) && !panel_wants.contains(&id) {
                // Already right on the panel's screen. Drop the request, and do not spend
                // one of the renders on finding that out.
                forget(self, id);
                continue;
            }
            forget(self, id);
            self.answer_preview_request(id, max_width, max_height, &mut rendered);
        }
        // The queue only ever holds windows somebody asked for. A window that
        // was previewed and then closed without a pending request never passes
        // through the loop above, so sweep the cache itself: otherwise closed
        // windows sit in it for the rest of the session.
        let dead: Vec<u64> = self
            .panel_cached_previews
            .keys()
            .copied()
            .filter(|id| self.panel_window(*id).is_none())
            .collect();
        for id in dead {
            self.panel_cached_previews.remove(&id);
        }

        if let Some(ipc) = self.panel_ipc.as_mut() {
            ipc.flush();
        }
    }

    /// Render, or recall, the preview one queued request asked for.
    ///
    /// Split out of [`Self::tick_panel`] so the one thing that has to be right — a window
    /// is not marked as previewed until the panel is actually going to be sent the pixels
    /// — is in one place.
    fn answer_preview_request(
        &mut self,
        id: u64,
        max_width: i32,
        max_height: i32,
        rendered: &mut usize,
    ) {
        // A live render if there is one, and the last captured frame if there is not: a
        // minimized window is unmapped, so there is nothing to capture and the panel is
        // left showing whatever it last had, which for a window it has never seen is
        // nothing at all. Holding the frame here is what lets a minimized window keep a
        // preview instead of going blank.
        //
        // Which of the two happened is tracked explicitly, rather than inferred from
        // whether the window is "current": a stale cache entry can be sent for a window
        // that is still changing, and that must neither consume a render slot nor be
        // recorded as the current pixels.
        let (image, from_cache) = match self.render_panel_thumbnail(id, max_width, max_height) {
            Some(image) => (Some(image), false),
            None => (self.panel_cached_preview(id), true),
        };
        let Some(image) = image else {
            return;
        };
        // Only a real render costs a render slot. Answering from the cache hands over
        // bytes that are already in memory, and charging it for one would let a row of
        // minimized windows starve the live ones behind them.
        if !from_cache {
            *rendered += 1;
        }

        // The window's pixels must be marked as sent only once they are on their way. It
        // used to be marked at the moment of the render, before the backlog check, so a
        // preview dropped for being too far behind was never asked for again.
        let delivered = self
            .panel_ipc
            .as_mut()
            .is_some_and(|ipc| ipc.send_image(&image));
        if delivered && !from_cache {
            self.mark_previewed(id);
        }
        if !delivered {
            return;
        }
        // Our copy, which is what a later request for a now-unmappable window is answered
        // from. It is also the only reason a minimized window keeps a preview at all.
        self.panel_cached_previews.insert(id, image);
    }

    /// Render a preview of the window the panel asked about, if it is still around.
    fn render_panel_thumbnail(
        &mut self,
        id: u64,
        max_width: i32,
        max_height: i32,
    ) -> Option<PanelImage> {
        let window = self.panel_window(id)?;
        let max = smithay::utils::Size::<i32, smithay::utils::Buffer>::from((max_width, max_height));
        let (size, pixels) = self.backend_data.panel_thumbnail(&window, max)?;
        Some(PanelImage {
            id,
            width: size.w,
            height: size.h,
            pixels,
        })
    }

    /// Answer a request from the last frame captured for that window, if any.
    fn panel_cached_preview(&self, id: u64) -> Option<PanelImage> {
        self.panel_cached_previews.get(&id).cloned()
    }

    /// Whether the panel is already showing the right pixels for this window.
    ///
    /// Rendering a preview reads the window's full content back off the GPU, so a window
    /// whose contents have not moved on is skipped. That is what lets the panel poll fast
    /// enough to look live — and it is why skipping must not cost the same as rendering.
    fn panel_preview_is_current(&self, id: u64) -> bool {
        let Some(window) = self.panel_window(id) else {
            return false;
        };
        // Through `with_state`, so the borrow cannot span anything. Two
        // `decoration_state()` calls in a single expression are two `RefMut`s alive at
        // once and the second panics, which is what asking about more than one window
        // did.
        window.with_state(|state| state.previewed_generation == Some(state.content_generation))
    }

    /// Note that the panel has been sent this window's current pixels.
    fn mark_previewed(&self, id: u64) {
        if let Some(window) = self.panel_window(id) {
            let generation = window.with_state(|state| state.content_generation);
            window.with_state(|state| state.previewed_generation = Some(generation));
        }
    }

    /// The window with this panel id, if it is still open (minimized windows included,
    /// since the panel lists those too).
    fn panel_window(&self, id: u64) -> Option<WindowElement> {
        self.space
            .elements()
            .chain(self.minimized.iter().map(|(window, _)| window))
            .find(|window| {
                !window.is_ghosting()
                    && window.with_state(|state| state.panel_id) == Some(id)
            })
            .cloned()
    }

    /// Drop everything remembered about a panel that is no longer there.
    fn forget_panel_previews(&mut self) {
        if self.panel_cached_previews.is_empty()
            && self.panel_preview_queue.is_empty()
            && self.panel_preview_sizes.is_empty()
            && self.panel_preview_queued.is_empty()
        {
            return;
        }
        self.panel_cached_previews.clear();
        self.panel_preview_queue.clear();
        self.panel_preview_sizes.clear();
        self.panel_preview_queued.clear();
        // The windows' own marks, too: the pixels are gone with the cached frames, so a
        // window that thinks it has been previewed would never be sent again. Marking
        // them unpreviewed is what makes the panel's first request after a reconnect —
        // which is every window, since the panel starts with nothing — actually render.
        for window in self
            .space
            .elements()
            .chain(self.minimized.iter().map(|(window, _)| window))
        {
            window.with_state(|state| state.previewed_generation = None);
        }
    }

    /// Close one specific window, as asked by a preview's close button.
    fn close_panel_window(&mut self, id: u64) {
        let Some(window) = self.panel_window(id) else {
            return;
        };
        self.send_close(&window);
    }

    /// Ask every app to close, and wait a short moment to see which will not.
    ///
    /// The client is told, and the client decides: an app with unsaved work
    /// can say no. Nothing is killed here, and the session does not end until
    /// the apps have had their say -- or until the person at the keyboard says
    /// that they do not need to. The grace is deliberately short: the person
    /// has already confirmed the logout.
    fn begin_session_end(&mut self, what: EndSession) {
        info!(?what, "the panel asked to end the session");
        let mut windows = Vec::new();
        // The windows are collected first: asking one to close takes the
        // state, and the list is still being walked. Minimized windows are
        // unmapped and live outside `space`, but their apps still hold the
        // document the person asked to save: they are asked too.
        let open: Vec<WindowElement> = self
            .space
            .elements()
            .cloned()
            .chain(self.minimized.iter().map(|(window, _)| window.clone()))
            .filter(|window| !window.is_ghosting())
            .filter(|window| !crate::shell::is_panel_window(window))
            .collect();
        for window in open {
            let Some(id) = window.with_state(|state| state.panel_id) else {
                continue;
            };
            windows.push(id);
            self.send_close(&window);
        }
        self.pending_session_end = Some(PendingSessionEnd {
            what,
            windows,
            asked_at: Instant::now(),
            all_closed_at: None,
            reported: false,
            sent: Vec::new(),
            refusing: Vec::new(),
        });
    }

    /// End the session, or bring the machine down, once the screen has gone
    /// black.
    ///
    /// The screen goes black first and the session goes away behind it:
    /// stopping on the frame the last app closed is a cut to whatever is behind
    /// the compositor, and there is nothing behind it to come back to. What was
    /// asked for happens in [`Self::tick_ending`], once the fade has arrived.
    fn end_session(&mut self, what: EndSession) {
        if self.blackout.is_some() {
            return;
        }
        info!(?what, "the session is ending");
        self.blackout = Some(crate::dim::Blackout::start(Instant::now()));
        self.ending = Some(what);
        // The desktop leaves the way it arrived: the wallpaper plays its
        // arrival backwards and the panel slides back out of its edge. The
        // blackout underneath catches the frame when compositing stops.
        crate::background::begin_exit();
        if let Some(ipc) = self.panel_ipc.as_mut() {
            ipc.send_message("leaving");
        }
    }

    /// Do what the session was asked for, once the screen is black.
    ///
    /// Called every frame. A logout stops the loop here and the blackout is
    /// never taken down. A poweroff is asked for at the same point and then
    /// watched: systemd can refuse, and a machine that is not going anywhere
    /// must not leave a black screen with no way to say anything else.
    pub fn tick_ending(&mut self, now: Instant) {
        if self.blackout.is_none_or(|blackout| !blackout.finished(now)) {
            return;
        }
        if let Some(what) = self.ending.take() {
            match what {
                EndSession::Logout => {
                    // The compositor is the session, so the compositor is what
                    // stops.
                    self.running.store(false, Ordering::SeqCst);
                }
                EndSession::Shutdown => {
                    // Asked through systemd, so the machine is brought down the
                    // way it is meant to be brought down -- and so whatever
                    // usually asks for permission to do it still gets to.
                    info!("the machine is going down");
                    match Command::new("systemctl").arg("poweroff").spawn() {
                        Ok(child) => self.poweroff = Some(child),
                        Err(err) => {
                            warn!(%err, "could not ask for the machine to power off");
                            self.blackout = None;
                            self.restore_after_failed_shutdown();
                        }
                    }
                }
            }
            return;
        }

        // A poweroff that has been asked for. Its answer is the only thing that
        // can bring the screen back.
        let Some(child) = self.poweroff.as_mut() else {
            return;
        };
        match child.try_wait() {
            // Reaped either way, so nothing is left for the system to wait on.
            Ok(Some(status)) if status.success() => self.poweroff = None,
            Ok(Some(status)) => {
                warn!(?status, "the machine is not going down");
                self.poweroff = None;
                self.blackout = None;
                self.restore_after_failed_shutdown();
            }
            Ok(None) => {}
            Err(err) => {
                warn!(%err, "could not wait for the machine to power off");
                self.poweroff = None;
                self.blackout = None;
                self.restore_after_failed_shutdown();
            }
        }
    }

    /// A refused shutdown must leave the desktop as it was: stop the wallpaper's
    /// departure and tell the panel to slide back in.
    fn restore_after_failed_shutdown(&mut self) {
        crate::background::cancel_exit();
        if let Some(ipc) = self.panel_ipc.as_mut() {
            ipc.send_message("staying");
        }
    }

    /// Start the app the panel named, from its desktop entry.
    ///
    /// Spawned here rather than by the panel, for two reasons. The app becomes a child
    /// of the session rather than of the panel, which the compositor can outlive; and
    /// the command that runs is one the compositor looked up itself, out of the
    /// installed entries, rather than a string the panel sent over a socket.
    ///
    /// An id with no entry, or an entry with nothing runnable in it, is reported and
    /// otherwise ignored. A pinned app whose entry has since been uninstalled is the
    /// case that actually happens.
    fn launch_app(&mut self, id: &str) {
        use std::process::{Command, Stdio};

        let Some(app) = crate::desktop::lookup(id) else {
            warn!(app = %id, "Panel asked to launch an app with no desktop entry");
            return;
        };
        let Some((program, arguments)) = app.command() else {
            warn!(app = %id, exec = %app.exec, "Desktop entry has nothing runnable");
            return;
        };

        let mut command = Command::new(&program);
        command.args(&arguments);
        // The app has to land on *this* compositor, not on whatever this process
        // inherited. A nested session's compositor is itself a Wayland client of the
        // one above it, so its `WAYLAND_DISPLAY` is the outer display and an app
        // launched with it would open a window somewhere else entirely.
        //
        // Unless the entry sets one itself — `Exec=env WAYLAND_DISPLAY=foo app` is a
        // thing people write, and overriding that would break it.
        if !crate::desktop::split_command(&app.exec)
            .iter()
            .any(|word| word.starts_with("WAYLAND_DISPLAY="))
            && let Some(socket_name) = self.socket_name.clone()
        {
            command.env("WAYLAND_DISPLAY", &socket_name);
        }
        let spawned = command
            // Nothing of ours on its standard streams: the app would otherwise inherit
            // this process's terminal and be killed with it.
            .stdin(Stdio::null())
            .stdout(Stdio::null())
            .stderr(Stdio::null())
            .spawn();
        match spawned {
            Ok(child) => {
                tracing::info!(app = %id, name = %app.label(), pid = child.id(), "Launched");
                // Deliberately not waited on. Reaping it would mean holding a list of
                // children for a panel that is a UI and has better things to do, and a
                // child that exits on its own is reaped by init either way.
                drop(child);
            }
            Err(err) => warn!(app = %id, program = %program, %err, "Failed to launch app"),
        }
    }

    /// Build the `list\t...` snapshot of every open window, including minimized ones
    /// (which are unmapped from `Space`). Each window gets its own entry, so several
    /// instances of the same app stay distinct.
    ///
    /// Minimized windows are sent, and flagged. They are not gone — the app still has
    /// them, and the panel should say so — but there is nothing on screen to capture a
    /// preview from, so a live render of them is answered from the cache instead.
    /// The id the panel knows this window by, assigning one on first sight.
    ///
    /// Stable for the window's whole life: the panel keys its cells, its
    /// previews and its focus requests on it, so two snapshots of one window
    /// must never disagree about what to call it.
    pub(crate) fn panel_id(&mut self, window: &WindowElement) -> u64 {
        if let Some(id) = window.with_state(|state| state.panel_id) {
            return id;
        }
        let id = self.next_panel_id;
        self.next_panel_id += 1;
        window.with_state(|state| state.panel_id = Some(id));
        id
    }

    fn panel_snapshot(&mut self) -> String {
        let mut windows: Vec<(WindowElement, bool)> = self
            .space
            .elements()
            // The panel is not something the panel lists: it is the bar those
            // entries are drawn on.
            .filter(|window| !crate::shell::is_panel_window(window))
            .cloned()
            .map(|window| {
                // A window shrinking into the panel is already minimized to
                // the panel, even though it is still mapped so it can be drawn.
                let minimizing = window.with_state(|state| state.visibility.minimizing);
                (window, minimizing)
            })
            .collect();
        windows.extend(
            self.minimized
                .iter()
                .filter(|(window, _)| !crate::shell::is_panel_window(window))
                .map(|(window, _)| (window.clone(), true)),
        );

        // Highlight whatever actually has keyboard focus, not the newest window.
        let focused = self
            .seat
            .get_keyboard()
            .and_then(|keyboard| keyboard.current_focus())
            .and_then(|target| match target {
                KeyboardFocusTarget::Window(window) => Some(WindowElement(window)),
                _ => None,
            });

        let mut entries = String::new();
        let mut count = 0u32;
        for (window, minimized) in &windows {
            if window.is_ghosting() {
                continue;
            }
            // Assign a stable id the first time the window is published.
            let id = self.panel_id(window);

            // One tab-separated field each, in this order, which is what the panel's
            // parser reads: focused, minimized, app id, title. Bounded, because a title
            // is whatever a client passed to `set_title`.
            entries.push('\t');
            entries.push_str(&id.to_string());
            entries.push('\t');
            entries.push(if focused.as_ref() == Some(window) { '1' } else { '0' });
            entries.push('\t');
            entries.push(if *minimized { '1' } else { '0' });
            entries.push('\t');
            entries.push_str(&panel_proto::sanitize(&panel_proto::truncate(
                &window.app_id().unwrap_or_default(),
            )));
            entries.push('\t');
            entries.push_str(&panel_proto::sanitize(&panel_proto::truncate(
                &window.title().unwrap_or_default(),
            )));
            count += 1;
        }
        format!("list\t{count}{entries}")
    }

    /// Take the keyboard for the panel, or hand it back.
    ///
    /// The panel is one window that draws the bar, the launcher and the
    /// questions; the bar must not steal the keys, but a search field and a
    /// password field are useless without them. The panel says when, and what
    /// had the keyboard before gets it back.
    fn panel_grab(&mut self, on: bool) {
        let Some(keyboard) = self.seat.get_keyboard() else {
            return;
        };
        self.panel_grab_active = on;
        if on {
            let panel = self
                .space
                .elements()
                .find(|window| crate::shell::is_panel_window(window))
                .cloned();
            if self.panel_focus_restore.is_none() {
                let current = keyboard.current_focus();
                if matches!(current, Some(KeyboardFocusTarget::Window(_))) {
                    self.panel_focus_restore = current;
                }
            }
            if let Some(panel) = panel {
                self.keep_panel_on_top();
                keyboard.set_focus(
                    self,
                    Some(panel.into()),
                    smithay::utils::SERIAL_COUNTER.next_serial(),
                );
            }
        } else {
            let restore = self.panel_focus_restore.take();
            let target = restore.filter(|focus| focus.alive());
            // A window goes back through focus_window: focusing without it
            // leaves the window holding the keyboard while sitting underneath
            // another one. Anything else keeps the direct handoff.
            match target {
                Some(KeyboardFocusTarget::Window(window)) => {
                    self.focus_window(&WindowElement(window));
                }
                target => {
                    if let Some(keyboard) = self.seat.get_keyboard() {
                        keyboard.set_focus(
                            self,
                            target,
                            smithay::utils::SERIAL_COUNTER.next_serial(),
                        );
                    }
                }
            }
        }
    }

    /// Focus and raise the window the panel asked for.
    fn focus_panel_window(&mut self, id: u64) {
        let Some(window) = self.panel_window(id) else {
            return;
        };

        if self.minimized.iter().any(|(w, _)| w == &window) || window.is_minimizing() {
            self.unminimize_request(window.clone());
        }
        self.focus_window(&window);
    }
}

/// Backoff before the next spawn attempt: half a second to start, doubling
/// with each consecutive failure, capped at [`MAX_RESPAWN_DELAY`].
fn respawn_delay(failures: u32) -> Duration {
    let doublings = failures.saturating_sub(1).min(7);
    RESPAWN_DELAY
        .saturating_mul(1 << doublings)
        .min(MAX_RESPAWN_DELAY)
}

/// Create the panel's listening socket and start the panel process.
pub fn spawn_panel(state: &mut AnvilState<impl Backend>) {
    if std::env::var_os("OXIDE_NO_PANEL").is_some() {
        return;
    }
    let Some(socket_name) = state.socket_name.clone() else {
        return;
    };

    let path = socket_path(&socket_name);
    let _ = std::fs::remove_file(&path);
    let listener = match UnixListener::bind(&path) {
        Ok(listener) => listener,
        Err(err) => {
            warn!(path = %path.display(), %err, "Failed to bind panel socket");
            return;
        }
    };
    if let Err(err) = listener.set_nonblocking(true) {
        warn!(%err, "Failed to set panel socket non-blocking");
    }
    let exe = match std::env::current_exe() {
        Ok(exe) => exe,
        Err(err) => {
            warn!("Failed to locate the panel executable: {}", err);
            return;
        }
    };

    let mut ipc = PanelIpc::new(listener, exe, socket_name.clone());
    ipc.spawn_child();
    state.panel_ipc = Some(ipc);
    tracing::info!("Panel socket ready on {}", socket_name);
}

#[cfg(test)]
mod tests {
    use super::*;

    /// The body of a frame carrying `message`, which is what the framer hands to
    /// [`parse_frame`] once it has taken the length prefix off.
    fn body(message: &str) -> Vec<u8> {
        let framed = panel_proto::encode_text(message);
        let newline = framed.iter().position(|&b| b == b'\n').unwrap();
        framed[newline + 1..].to_vec()
    }

    fn message(frame: &str) -> Option<PanelMessage> {
        match parse_frame(&body(frame)) {
            Incoming::Message(message) => Some(message),
            other => panic!("{frame:?} was not a message: {other:?}"),
        }
    }

    fn ignored(frame: &str) -> bool {
        parse_frame(&body(frame)).is_ignored()
    }

    #[test]
    fn dock_positions_are_parsed_for_each_app() {
        assert!(matches!(
            message("dock\t2\tfirefox\t120\t18\tcode\t240\t18"),
            Some(PanelMessage::Dock(items))
                if items == vec![
                    ("firefox".to_string(), 120.0, 18.0),
                    ("code".to_string(), 240.0, 18.0),
                ]
        ));
        assert!(ignored("dock\t1\tfirefox"));
        assert!(ignored("dock\t1\tfirefox\tx\t18"));
    }

    #[test]
    fn a_tray_click_is_forwarded_to_the_item() {
        assert!(matches!(
            message("tray-activate\titem.one"),
            Some(PanelMessage::TrayActivate(id)) if id == "item.one"
        ));
        assert!(ignored("tray-activate"));
        assert!(ignored("tray-activate\t"));
    }

    #[test]
    fn an_unlock_is_a_message_of_its_own() {
        assert!(matches!(message("unlock"), Some(PanelMessage::Unlock)));
        assert!(ignored("unlock\t1"));
    }

    #[test]
    fn the_windows_that_did_not_close_are_the_ones_asked_for_that_are_still_there() {
        assert_eq!(windows_still_there(&[1, 2, 3], &[2, 3]), vec![2, 3]);
        assert_eq!(windows_still_there(&[1, 2, 3], &[3]), vec![3]);
        // Everything closed: nothing is holding the session up.
        assert!(windows_still_there(&[1, 2, 3], &[]).is_empty());
        // And a window that was never asked for is not one of them.
        assert!(windows_still_there(&[], &[7]).is_empty());
    }

    #[test]
    fn the_panel_can_ask_for_the_things_it_needs() {
        assert!(matches!(message("focus\t7"), Some(PanelMessage::Focus(7))));
        assert!(matches!(message("close\t7"), Some(PanelMessage::Close(7))));
        assert!(matches!(
            message("launch\tfirefox"),
            Some(PanelMessage::Launch(a)) if a == "firefox"
        ));
        assert!(matches!(
            message("preview\t7\t360\t118\t0"),
            Some(PanelMessage::Preview { id: 7, max_width: 360, max_height: 118, wanted: false })
        ));
        assert!(matches!(
            message("accent\t0.5\t0.5\t0.5"),
            Some(PanelMessage::Accent([0.5, 0.5, 0.5]))
        ));
    }

    #[test]
    fn the_panel_can_ask_for_the_dim() {
        assert!(matches!(
            message("dim\t1"),
            Some(PanelMessage::Dim(true))
        ));
        assert!(matches!(
            message("dim\t0"),
            Some(PanelMessage::Dim(false))
        ));
        // A flag this version does not know, or a frame with fields missing or
        // extra, is not one to guess at.
        for bad in ["dim", "dim\t", "dim\t2", "dim\ttrue", "dim\t1\t1", "dim\t-1"] {
            assert!(ignored(bad), "{bad:?} should have been ignored");
        }
    }

    #[test]
    fn an_app_id_arrives_as_one_field_however_awkward_it_is() {
        // The panel sanitizes before sending, so this is belt and braces — but an id
        // that reached `Command::new` with a newline in it would be worth refusing.
        match parse_frame(&body("launch\tan\tapp\twith\ttabs")) {
            Incoming::Message(PanelMessage::Launch(id)) => assert_eq!(id, "an"),
            other => panic!("{other:?}"),
        }
        // And a long one is bounded rather than passed on whole.
        let long = "x".repeat(panel_proto::MAX_FIELD_BYTES * 2);
        match parse_frame(&body(&format!("launch\t{long}"))) {
            Incoming::Message(PanelMessage::Launch(id)) => {
                assert_eq!(id.len(), panel_proto::MAX_FIELD_BYTES)
            }
            other => panic!("{other:?}"),
        }
    }

    #[test]
    fn an_absent_wanted_flag_means_the_panel_has_nothing() {
        // The safe reading: the cost of answering from the last frame is one cached image.
        assert!(matches!(
            message("preview\t7\t360\t118"),
            Some(PanelMessage::Preview { wanted: true, .. })
        ));
    }

    #[test]
    fn a_request_for_an_impossible_preview_is_refused_rather_than_honoured() {
        // A preview is a GPU readback of the window's whole content plus an area average,
        // on the frame loop. A client that can reach this socket could otherwise ask for a
        // 100000x100000 image.
        for absurd in [
            "preview\t1\t100000\t100000\t1",
            "preview\t1\t100000\t100\t1",
            "preview\t1\t0\t118\t1",
            "preview\t1\t-360\t118\t1",
            "preview\t1\t360\t100000\t1",
        ] {
            assert!(
                ignored(absurd),
                "{absurd} should not have been honoured"
            );
        }
        // And the size the panel itself asks for still works.
        assert!(message("preview\t1\t360\t118\t1").is_some());
    }

    #[test]
    fn a_malformed_message_is_dropped_and_the_stream_is_not() {
        // Every one of these is a well-framed frame that says nothing actionable. The
        // frame length held, so the message after it still arrives — which is the property
        // that matters, and the reason these are `Ignored` rather than `Fatal`.
        for bad in [
            "",
            "focus",
            "focus\t",
            "focus\tseven",
            "focus\t-1",
            "focus\t99999999999999999999",
            "close",
            "close\tnope",
            "preview",
            "preview\t1",
            "preview\tx\t360\t118",
            "preview\t1\t360",
            "accent",
            "accent\t1",
            "accent\tx\ty\tz",
            "nonsense\t1\t2\t3",
            "focus\t1\t2\t3\t4",
        ] {
            assert!(
                ignored(bad),
                "{bad:?} should have been ignored"
            );
        }
    }

    #[test]
    fn an_accent_that_would_reach_a_shader_as_nan_is_refused() {
        // `f32::parse` accepts these three outright.
        for bad in [
            "accent\tnan\tnan\tnan",
            "accent\tinf\t0\t0",
            "accent\t-0.5\t0\t0",
            "accent\t1.5\t0\t0",
        ] {
            assert!(
                ignored(bad),
                "{bad} should have been ignored"
            );
        }
        // The extremes that *are* in range are accepted.
        assert!(message("accent\t0\t0\t0").is_some());
        assert!(message("accent\t1\t1\t1").is_some());
    }

    impl Incoming {
        fn is_ignored(&self) -> bool {
            matches!(self, Incoming::Ignored)
        }
    }
}
