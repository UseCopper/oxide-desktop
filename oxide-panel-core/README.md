# oxide-panel-core

The panel's logic, in Rust, exposed to the Qt front end as the
`oxide_panel_core` Python module through PyO3.

The Qt UI stays Python; what moves here is the part that is not drawing. The
first piece is the panel/compositor framing, which also exists in the
compositor (`src/panel_proto.rs`) - one implementation of the wire format
instead of two kept in step by hand.

## Build

```sh
./build.sh     # cargo build --release, then copy the .so to python/
```

The panel's launcher puts `python/` on `PYTHONPATH` when it exists. Without a
built extension, `oxide_panel_qt.protocol` keeps using its pure-Python
fallback, so the panel runs either way.

## Test

```sh
cargo test --no-default-features
```

`extension-module` (the default feature) leaves Python's symbols to the
interpreter; a test binary is a standalone executable and must link them, so
tests run with the feature off.

The Python side is tested by the panel's own suite:

```sh
cd ../oxide-panel-qt
PYTHONPATH=../oxide-panel-core/python python3 -m pytest
```
