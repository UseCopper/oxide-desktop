#!/bin/sh
# Build the Rust core as a Python extension for this checkout.
#
# The panel imports it as `oxide_panel_core`. Without it the panel falls back
# to the pure-Python framing, so a checkout that has not run this still works.
set -eu
HERE=$(dirname "$(readlink -f "$0")")
cd "$HERE"
cargo build --release
mkdir -p python
cp target/release/liboxide_panel_core.so python/oxide_panel_core.so
echo "built $HERE/python/oxide_panel_core.so"
