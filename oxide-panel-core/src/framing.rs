//! Length-prefixed framing, the same rules as `src/panel_proto.rs`.
//!
//! Every message is `<decimal byte count> '\n' <exactly that many bytes>`.
//! Text frames are one tab-separated line; no field may contain a tab,
//! newline or carriage return. The reader resynchronises by construction: a
//! frame is either whole or absent, so a partial write can never be mistaken
//! for the start of the next message.

use std::collections::VecDeque;

use pyo3::{
    exceptions::PyException,
    prelude::*,
    types::PyBytes,
};

pyo3::create_exception!(
    oxide_panel_core,
    FrameError,
    PyException,
    "The stream itself is untrustworthy; the connection must be dropped."
);

/// Largest frame accepted, in bytes.
pub const MAX_FRAME_BYTES: usize = 8 << 20;
/// How many windows one snapshot may list.
pub const MAX_LIST_WINDOWS: usize = 1024;
/// Most fields a text frame may hold.
pub const MAX_TEXT_FIELDS: usize = MAX_LIST_WINDOWS * 5 + 2;
/// Longest single field, in bytes.
pub const MAX_FIELD_BYTES: usize = 1024;

/// A field that cannot break the frame, whatever the client sent.
fn sanitize(value: &str) -> String {
    value
        .chars()
        .map(|c| if c == '\t' || c == '\n' || c == '\r' { ' ' } else { c })
        .collect()
}

/// Shorten to the field limit in bytes without splitting a character.
fn truncate(value: &str) -> String {
    if value.len() <= MAX_FIELD_BYTES {
        return value.to_string();
    }
    let mut end = MAX_FIELD_BYTES;
    while end > 0 && !value.is_char_boundary(end) {
        end -= 1;
    }
    value[..end].to_string()
}

/// One length-prefixed text message, ready for the socket.
fn encode_text(message: &str) -> Vec<u8> {
    let payload = message.as_bytes();
    let mut frame = format!("{}\n", payload.len()).into_bytes();
    frame.extend_from_slice(payload);
    frame
}

/// Split a text frame, or `None` when it is not text this version knows.
///
/// A malformed message is not a desynchronised stream: the frame boundary was
/// still correct, so the next frame is readable and this one is skipped.
fn parse_text(frame: &[u8]) -> Option<Vec<String>> {
    // No trailing newline: the frame length ended the frame. Tolerating one
    // keeps a hand-written or older peer from costing us the message.
    let frame = frame.strip_suffix(b"\n").unwrap_or(frame);
    let text = std::str::from_utf8(frame).ok()?;
    let fields: Vec<String> = text.split('\t').map(str::to_string).collect();
    if fields.len() > MAX_TEXT_FIELDS {
        return None;
    }
    // A raw tab cannot survive the split, so this can only be a control
    // character that `sanitize` was meant to remove.
    if text.contains(['\n', '\r']) {
        return None;
    }
    Some(fields)
}

/// Turns bytes from the socket into frames.
#[pyclass(module = "oxide_panel_core")]
pub struct FrameReader {
    buffer: Vec<u8>,
    wanted: Option<usize>,
}

#[pymethods]
impl FrameReader {
    #[new]
    fn new() -> Self {
        Self {
            buffer: Vec::new(),
            wanted: None,
        }
    }

    fn reset(&mut self) {
        self.buffer.clear();
        self.wanted = None;
    }

    fn feed(&mut self, chunk: &[u8]) {
        self.buffer.extend_from_slice(chunk);
    }

    /// One frame, `None` when more bytes are needed, or raise `FrameError`.
    fn next_frame<'py>(&mut self, py: Python<'py>) -> PyResult<Option<Bound<'py, PyBytes>>> {
        if self.wanted.is_none() {
            let Some(newline) = self.buffer.iter().position(|byte| *byte == b'\n') else {
                // 20 digits of length, plus the newline: a peer that has sent
                // more than that without one is not speaking this protocol.
                if self.buffer.len() > 20 {
                    return Err(FrameError::new_err("no frame length"));
                }
                return Ok(None);
            };
            let digits = &self.buffer[..newline];
            if digits.is_empty() || !digits.iter().all(u8::is_ascii_digit) {
                return Err(FrameError::new_err("bad frame length"));
            }
            let length: usize = std::str::from_utf8(digits)
                .map_err(|_| FrameError::new_err("bad frame length"))?
                .parse()
                .map_err(|_| FrameError::new_err("bad frame length"))?;
            if length > MAX_FRAME_BYTES {
                return Err(FrameError::new_err("frame too large"));
            }
            self.buffer.drain(..=newline);
            self.wanted = Some(length);
        }
        let wanted = self.wanted.expect("just set");
        if self.buffer.len() < wanted {
            return Ok(None);
        }
        let frame: Vec<u8> = self.buffer.drain(..wanted).collect();
        self.wanted = None;
        Ok(Some(PyBytes::new(py, &frame)))
    }
}

/// Whole frames in, in order, whatever the socket accepts at a time.
///
/// The socket is non-blocking. A partial write must not interleave two
/// frames, so everything is queued whole and the written prefix remembered.
#[pyclass(module = "oxide_panel_core")]
pub struct FrameWriter {
    frames: VecDeque<(Vec<u8>, usize)>,
    queued: usize,
}

#[pymethods]
impl FrameWriter {
    #[new]
    fn new() -> Self {
        Self {
            frames: VecDeque::new(),
            queued: 0,
        }
    }

    fn clear(&mut self) {
        self.frames.clear();
        self.queued = 0;
    }

    fn queued(&self) -> usize {
        self.queued
    }

    fn push_text(&mut self, message: &str) {
        self.push(&encode_text(message));
    }

    fn next_chunk<'py>(&self, py: Python<'py>) -> Option<Bound<'py, PyBytes>> {
        let (frame, offset) = self.frames.front()?;
        Some(PyBytes::new(py, &frame[*offset..]))
    }

    fn advance(&mut self, written: usize) {
        let Some((frame, offset)) = self.frames.front_mut() else {
            return;
        };
        *offset += written;
        self.queued -= written;
        if *offset >= frame.len() {
            self.frames.pop_front();
        }
    }
}

impl FrameWriter {
    fn push(&mut self, frame: &[u8]) {
        self.queued += frame.len();
        self.frames.push_back((frame.to_vec(), 0));
    }
}

pub fn register(module: &Bound<'_, PyModule>) -> PyResult<()> {
    module.add("MAX_FRAME_BYTES", MAX_FRAME_BYTES)?;
    module.add("MAX_LIST_WINDOWS", MAX_LIST_WINDOWS)?;
    module.add("MAX_TEXT_FIELDS", MAX_TEXT_FIELDS)?;
    module.add("MAX_FIELD_BYTES", MAX_FIELD_BYTES)?;
    module.add("FrameError", module.py().get_type::<FrameError>())?;
    module.add_class::<FrameReader>()?;
    module.add_class::<FrameWriter>()?;
    module.add_function(wrap_pyfunction!(py_sanitize, module)?)?;
    module.add_function(wrap_pyfunction!(py_truncate, module)?)?;
    module.add_function(wrap_pyfunction!(py_encode_text, module)?)?;
    module.add_function(wrap_pyfunction!(py_parse_text, module)?)?;
    Ok(())
}

#[pyfunction(name = "sanitize")]
fn py_sanitize(value: &str) -> String {
    sanitize(value)
}

#[pyfunction(name = "truncate")]
fn py_truncate(value: &str) -> String {
    truncate(value)
}

#[pyfunction(name = "encode_text")]
fn py_encode_text<'py>(py: Python<'py>, message: &str) -> Bound<'py, PyBytes> {
    PyBytes::new(py, &encode_text(message))
}

#[pyfunction(name = "parse_text")]
fn py_parse_text(frame: &[u8]) -> Option<Vec<String>> {
    parse_text(frame)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_field_cannot_break_the_frame() {
        assert_eq!(sanitize("a\tb\nc\rd"), "a b c d");
    }

    #[test]
    fn truncation_never_splits_a_character() {
        let long = "é".repeat(MAX_FIELD_BYTES);
        let cut = truncate(&long);
        assert!(cut.len() <= MAX_FIELD_BYTES);
        assert!(long.starts_with(&cut));
    }

    #[test]
    fn a_frame_round_trips() {
        let frame = encode_text("list\t1\t42");
        // The length prefix is the reader's business; parse_text sees the body.
        let body = &frame[frame.iter().position(|b| *b == b'\n').unwrap() + 1..];
        assert_eq!(
            parse_text(body).expect("a valid frame"),
            vec!["list".to_string(), "1".to_string(), "42".to_string()]
        );
    }

    #[test]
    fn a_partial_frame_is_not_a_frame() {
        pyo3::Python::initialize();
        let mut reader = FrameReader::new();
        let frame = encode_text("hello");
        reader.feed(&frame[..3]);
        pyo3::Python::attach(|py| {
            assert!(reader.next_frame(py).unwrap().is_none());
            reader.feed(&frame[3..]);
            assert_eq!(
                reader.next_frame(py).unwrap().unwrap().as_bytes(),
                b"hello"
            );
        });
    }

    #[test]
    fn a_broken_length_takes_the_connection() {
        pyo3::Python::initialize();
        let mut reader = FrameReader::new();
        reader.feed(b"not-a-number\n");
        pyo3::Python::attach(|py| {
            assert!(reader.next_frame(py).is_err());
        });
    }
}
