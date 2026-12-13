//! The panel's logic, in Rust.
//!
//! The Qt front end stays Python; the parts that are not drawing - framing,
//! layout bookkeeping, protocol parsing - live here and are imported as
//! `oxide_panel_core`. One implementation of the wire format, shared with the
//! compositor instead of kept in step by hand.

use pyo3::prelude::*;

mod framing;

#[pymodule]
fn oxide_panel_core(module: &Bound<'_, PyModule>) -> PyResult<()> {
    framing::register(module)
}
