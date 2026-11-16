from __future__ import annotations

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import (
    QFrame,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from oxide_settings import drivers

from .. import widgets
from ..tasks import error_text
from .base import Page


class InstallProgress(QFrame):
    """The in-page screen shown while authentication and installation run."""

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("GroupCard")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(10)

        title = QLabel("Installing updates…")
        title.setObjectName("RowTitle")
        layout.addWidget(title)

        self.status = QLabel("Waiting for authentication…")
        self.status.setObjectName("RowSubtitle")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)

        self.bar = widgets.AnimatedProgressBar()
        self.bar.setRange(0, 100)
        self.bar.setValue(0)
        self._highest = 0
        self.bar.setTextVisible(False)
        layout.addWidget(self.bar)

        hint = QLabel(
            "This can take a few minutes. You may be asked to authenticate."
        )
        hint.setObjectName("FieldHint")
        hint.setWordWrap(True)
        layout.addWidget(hint)

        self.error = QLabel("")
        self.error.setObjectName("FieldHint")
        self.error.setWordWrap(True)
        self.error.setVisible(False)
        layout.addWidget(self.error)

    def set_status(self, text: str) -> None:
        self.status.setText(text)

    def set_progress(self, value: int, text: str = "") -> None:
        # PackageKit's percentage restarts for each phase; a bar that moves
        # back to 15% after reaching 100% looks like a failure.
        value = max(0, min(100, value))
        self._highest = max(self._highest, value)
        self.bar.set_smooth_value(self._highest)
        self.status.setText(text or f"Installing updates… {self._highest}%")

    def set_error(self, text: str) -> None:
        self.error.setText(text)
        self.error.setVisible(True)
        self.status.setText("Update failed.")


class DriversPage(Page):
    def __init__(self) -> None:
        super().__init__(
            "Updates & Drivers",
            "updates",
            keywords=(
                "updates",
                "packages",
                "drivers",
                "firmware",
                "graphics",
                "gpu",
                "wifi",
                "bluetooth",
                "nvidia",
                "amd",
                "intel",
                "mesa",
            ),
        )
        self._report: list[drivers.GpuDriver] = []
        self._all_ids: tuple[str, ...] = ()
        self._update_count = 0
        self._checking = False
        self._installing = False
        self._loaded_once = False
        self._check_scheduled = False
        self._progress_widget: InstallProgress | None = None
        self._poll_timer: QTimer | None = None

        self.refresh = QPushButton("Refresh")
        self.refresh.setProperty("flat", True)
        self.refresh.clicked.connect(self.reload)
        self.add_action(self.refresh)

        self.update_all = QPushButton("Update All")
        self.update_all.setProperty("kind", "suggested")
        self.update_all.setEnabled(False)
        self.update_all.clicked.connect(self._confirm_all)
        self.add_action(self.update_all)

        self.cards = QWidget()
        self.cards_layout = QVBoxLayout(self.cards)
        self.cards_layout.setContentsMargins(0, 0, 0, 0)
        self.cards_layout.setSpacing(14)
        self.add(self.cards)

    def on_shown(self) -> None:
        # Checking on every visit made the page stutter: the slide, the
        # PackageKit transaction, and the rebuild all landed together. The
        # first check waits for the slide to finish, and later visits show
        # the result that is already there until Refresh is clicked.
        if self._loaded_once or self._check_scheduled:
            return
        self._check_scheduled = True
        QTimer.singleShot(320, self._first_check)

    def _first_check(self) -> None:
        self._check_scheduled = False
        if self._loaded_once or not self.isVisible():
            return
        self._loaded_once = True
        self.reload()

    def reload(self) -> None:
        if self._checking or self._installing:
            return
        self._loaded_once = True
        self._checking = True
        self.refresh.setEnabled(False)
        self.update_all.setText("Update All")
        self.update_all.setEnabled(False)
        self._clear()
        self._notice(
            "Checking for updates…", "Reading the package database.", "info"
        )
        self.load(
            lambda: (drivers.report(), drivers.packagekit_available()),
            self._loaded,
            self._failed,
        )

    def _clear(self) -> None:
        while self.cards_layout.count():
            item = self.cards_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()

    def _notice(self, title: str, body: str, tone: str) -> None:
        self.cards_layout.addWidget(widgets.Notice(title, body, tone))

    def _loaded(self, result) -> None:
        report, packagekit = result
        self._report = report
        if not packagekit:
            self._checking = False
            self.refresh.setEnabled(True)
            self._clear()
            self._notice(
                "Updates need the software manager",
                "PackageKit is not running or not installed.",
                "warning",
            )
            self._render_gpu_info(report, check_failed=True)
            return
        try:
            drivers.available_updates(self._updates_ready, self._updates_failed)
        except Exception as err:  # noqa: BLE001 - shown in the page
            self._updates_failed(err)

    def _updates_ready(self, packages) -> None:
        self._checking = False
        self.refresh.setEnabled(True)
        groups = drivers.group_updates(
            [item.gpu for item in self._report], list(packages)
        )
        self._all_ids = groups.all_ids
        self._update_count = groups.count
        self._render(groups)
        if groups.count:
            self.update_all.setText(f"Update All ({groups.count})")
            self.update_all.setEnabled(not self._installing)
        else:
            self.update_all.setText("Update All")
            self.update_all.setEnabled(False)

    def _updates_failed(self, err: BaseException) -> None:
        self._checking = False
        self.refresh.setEnabled(True)
        self._clear()
        self._notice("Could not check for updates", error_text(err), "warning")
        self._render_gpu_info(self._report, check_failed=True)
        self.update_all.setText("Update All")
        self.update_all.setEnabled(False)

    def _failed(self, err: BaseException) -> None:
        self._checking = False
        self.refresh.setEnabled(True)
        self._clear()
        self._notice("Could not read update information", error_text(err), "warning")
        self.update_all.setText("Update All")
        self.update_all.setEnabled(False)

    @staticmethod
    def _unique_count(items) -> int:
        return len({package.package_id for package in items})

    def _render(self, groups: drivers.UpdateGroups) -> None:
        self._clear()
        if groups.count:
            noun = "update" if groups.count == 1 else "updates"
            self._notice(
                f"{groups.count} {noun} available",
                "Use Update All to install them at once.",
                "warning",
            )
        else:
            self._notice(
                "Everything is up to date",
                "No package or driver updates are available.",
                "check",
            )

        if groups.gpus:
            gpu_updates = [package for _gpu, items in groups.gpus for package in items]
            self.cards_layout.addWidget(
                widgets.CollapsibleGroup(
                    "GPU Drivers",
                    self._unique_count(gpu_updates),
                    lambda: self._gpu_widgets(groups),
                )
            )
        else:
            self._notice(
                "No graphics card found",
                "No display adapter was detected.",
                "info",
            )

        for section, updates in groups.drivers:
            self.cards_layout.addWidget(
                widgets.CollapsibleGroup(
                    section,
                    self._unique_count(updates),
                    lambda updates=updates: [
                        self._package_row(package) for package in updates
                    ],
                )
            )

        if groups.packages:
            self.cards_layout.addWidget(
                widgets.CollapsibleGroup(
                    "Package Updates",
                    self._unique_count(groups.packages),
                    lambda: [
                        self._package_row(package) for package in groups.packages
                    ],
                )
            )

    def _render_gpu_info(
        self, report: list[drivers.GpuDriver], *, check_failed: bool
    ) -> None:
        if not report:
            self._notice(
                "No graphics card found",
                "No display adapter was detected.",
                "info",
            )
            return

        def widgets_for_report() -> list[QWidget]:
            rows: list[QWidget] = []
            for item in report:
                rows.extend(
                    self._gpu_rows(item, (), check_failed=check_failed)
                )
            return rows

        self.cards_layout.addWidget(
            widgets.CollapsibleGroup(
                "GPU Drivers",
                0,
                widgets_for_report,
            )
        )

    def _gpu_widgets(self, groups: drivers.UpdateGroups) -> list[QWidget]:
        rows: list[QWidget] = []
        for gpu, updates in groups.gpus:
            item = next(
                (entry for entry in self._report if entry.gpu == gpu), None
            )
            if item is not None:
                rows.extend(self._gpu_rows(item, updates))
        return rows

    def _gpu_rows(
        self,
        item: drivers.GpuDriver,
        updates: tuple[drivers.UpdatePackage, ...],
        *,
        check_failed: bool = False,
    ) -> list[QWidget]:
        rows: list[QWidget] = []
        module = item.gpu.module or item.gpu.driver or "no kernel module"
        details = [module]
        if item.version:
            details.append(f"version {item.version}")
        details.append("loaded" if item.loaded else "not loaded")
        row = widgets.Row(item.gpu.display_name, " · ".join(details), "gpu")
        if updates:
            ids = tuple(package.package_id for package in updates)
            button = QPushButton("Update")
            button.setProperty("flat", True)
            button.clicked.connect(
                lambda _checked=False, ids=ids, name=item.gpu.display_name: self._confirm_packages(
                    ids, name
                )
            )
            row.add_suffix(button)
        rows.append(row)

        if updates:
            rows.extend(self._package_row(package) for package in updates)
        elif check_failed:
            rows.append(
                widgets.Row(
                    "Could not check for updates",
                    "The software manager did not answer for this card.",
                )
            )
        else:
            rows.append(
                widgets.Row(
                    "Up to date",
                    "No driver update is available for this card.",
                )
            )
        return rows

    @staticmethod
    def _package_row(package: drivers.UpdatePackage) -> widgets.Row:
        summary = package.summary.strip()
        details = [f"{package.version} · {package.repo}"]
        if summary:
            details.insert(0, summary)
        return widgets.Row(package.name, " · ".join(details))

    def _confirm_all(self) -> None:
        if not self._all_ids or self._installing:
            return
        self._confirm_packages(self._all_ids, "all updates")

    def _confirm_packages(self, package_ids: tuple[str, ...], label: str) -> None:
        if not package_ids or self._installing:
            return
        count = len(package_ids)
        dialog = widgets.Dialog(
            f"Install {label}?",
            f"{count} update{'s' if count != 1 else ''} will be installed. "
            "This can take a few minutes, and may ask for a restart. "
            "The panel will ask for your password.",
            self.window(),
        )
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("install", "Install", "suggested")
        dialog.set_default_response("install")

        def answered(response: str) -> None:
            if response == "install":
                self._install(package_ids)

        dialog.response.connect(answered)
        dialog.present()

    def _install(self, package_ids: tuple[str, ...]) -> None:
        self._installing = True
        self.refresh.setEnabled(False)
        self.update_all.setText("Installing…")
        self.update_all.setEnabled(False)
        self._clear()
        self._progress_widget = InstallProgress()
        self.cards_layout.addWidget(self._progress_widget)
        try:
            drivers.start_update(list(package_ids))
        except Exception as err:  # noqa: BLE001 - shown on the installing screen
            self._install_failed(err)
            return
        self._poll_timer = QTimer(self)
        self._poll_timer.setInterval(250)
        self._poll_timer.timeout.connect(self._poll_update)
        self._poll_timer.start()

    def _stop_poll(self) -> None:
        if self._poll_timer is not None:
            self._poll_timer.stop()
            self._poll_timer.deleteLater()
            self._poll_timer = None

    def _poll_update(self) -> None:
        try:
            percent, status, finished, ok = drivers.update_status()
        except Exception as err:  # noqa: BLE001 - shown on the installing screen
            self._stop_poll()
            self._install_failed(err)
            return
        if self._progress_widget is not None:
            self._progress_widget.set_progress(percent, status)
        if not finished:
            return
        self._stop_poll()
        self._installing = False
        if ok:
            self._progress_widget = None
            self.reload()
        else:
            self._install_failed(
                RuntimeError(status or "The update did not finish.")
            )

    def _install_failed(self, err: BaseException) -> None:
        self._stop_poll()
        self._installing = False
        if self._progress_widget is not None:
            self._progress_widget.set_error(error_text(err))
        self.refresh.setEnabled(True)
        if self._update_count:
            self.update_all.setText(f"Update All ({self._update_count})")
            self.update_all.setEnabled(True)
        else:
            self.update_all.setText("Update All")
            self.update_all.setEnabled(False)
