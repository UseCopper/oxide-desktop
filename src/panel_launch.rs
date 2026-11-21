//! Start the desktop's panel.
//!
//! The compositor supervises `<exe> --panel` and knows nothing about what the
//! panel is written in. It is the Qt application in `oxide-panel-qt/`, and this
//! entry point is the seam: it finds the launcher that belongs to this build
//! and replaces itself with it, so the pid the compositor started is the pid it
//! supervises.

use std::{
    os::unix::process::CommandExt,
    path::{Path, PathBuf},
};

pub fn run_panel() -> ! {
    let Some(launcher) = launcher() else {
        eprintln!("oxide-desktop: could not find the Qt panel (oxide-panel-qt)");
        std::process::exit(1);
    };
    let error = std::process::Command::new(&launcher).arg("--panel").exec();
    eprintln!(
        "oxide-desktop: could not start the panel {}: {error}",
        launcher.display()
    );
    std::process::exit(1);
}

/// Where the panel launcher is, from the most specific answer to the least.
///
/// 1. `OXIDE_PANEL_QT`, for running a panel from somewhere else.
/// 2. The checkout this binary was built in: `target/debug/oxide-desktop` sits
///    two directories below the repository root, where `oxide-panel-qt/` is.
/// 3. The installed location, for a binary that was copied out of its tree.
/// 4. `oxide-panel-qt` on `PATH`.
fn launcher() -> Option<PathBuf> {
    if let Some(path) = std::env::var_os("OXIDE_PANEL_QT").map(PathBuf::from) {
        if is_executable(&path) {
            return Some(path);
        }
    }
    if let Ok(exe) = std::env::current_exe() {
        // target/debug/oxide-desktop -> target/debug -> target -> the checkout.
        if let Some(root) = exe
            .parent()
            .and_then(Path::parent)
            .and_then(Path::parent)
        {
            let candidate = root.join("oxide-panel-qt").join("oxide-panel-qt");
            if is_executable(&candidate) {
                return Some(candidate);
            }
        }
    }
    let installed = PathBuf::from("/usr/local/libexec/oxide-desktop/oxide-panel-qt");
    if is_executable(&installed) {
        return Some(installed);
    }
    let path = std::env::var_os("PATH")?;
    std::env::split_paths(&path)
        .map(|dir| dir.join("oxide-panel-qt"))
        .find(|candidate| is_executable(candidate))
}

fn is_executable(path: &Path) -> bool {
    use std::os::unix::fs::PermissionsExt;
    path.metadata()
        .map(|metadata| metadata.is_file() && metadata.permissions().mode() & 0o111 != 0)
        .unwrap_or(false)
}
