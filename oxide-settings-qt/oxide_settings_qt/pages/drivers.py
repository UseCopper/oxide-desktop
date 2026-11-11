from __future__ import annotations

from PySide6.QtWidgets import QPushButton, QVBoxLayout, QWidget

from oxide_settings import drivers

from .. import widgets
from ..tasks import error_text
from .base import Page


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
        self._checking = False
        self._installing = False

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
        self.reload()

    def reload(self) -> None:
        if self._checking or self._installing:
            return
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
                "info",
            )

        if not groups.gpus:
            self._notice(
                "No graphics card found",
                "No display adapter was detected.",
                "info",
            )
        for gpu, updates in groups.gpus:
            item = next(
                (entry for entry in self._report if entry.gpu == gpu), None
            )
            self._add_gpu(item, updates)

        for section, updates in groups.drivers:
            group = widgets.Group(section)
            for package in updates:
                group.add(self._package_row(package))
            self.cards_layout.addWidget(group)

        if groups.packages:
            group = widgets.Group("Package Updates")
            for package in groups.packages:
                group.add(self._package_row(package))
            self.cards_layout.addWidget(group)

    def _render_gpu_info(
        self, report: list[drivers.GpuDriver], *, check_failed: bool
    ) -> None:
        for item in report:
            self._add_gpu(item, (), check_failed=check_failed)

    def _add_gpu(
        self,
        item: drivers.GpuDriver | None,
        updates: tuple[drivers.UpdatePackage, ...],
        *,
        check_failed: bool = False,
    ) -> None:
        if item is None:
            return
        group = widgets.Group(item.gpu.display_name)
        module = item.gpu.module or item.gpu.driver or "no kernel module"
        details = [module]
        if item.version:
            details.append(f"version {item.version}")
        details.append("loaded" if item.loaded else "not loaded")
        row = widgets.Row("Driver", " · ".join(details), "gpu")
        if updates:
            button = QPushButton("Update")
            button.setProperty("flat", True)
            button.clicked.connect(
                lambda _checked=False, ids=tuple(p.package_id for p in updates), name=item.gpu.display_name: self._confirm_ids(
                    ids, name
                )
            )
            row.add_suffix(button)
        group.add(row)

        if updates:
            for package in updates:
                group.add(self._package_row(package))
        elif check_failed:
            group.add(
                widgets.Row(
                    "Could not check for updates",
                    "The software manager did not answer for this card.",
                )
            )
        else:
            group.add(
                widgets.Row(
                    "Up to date",
                    "No driver update is available for this card.",
                )
            )
        self.cards_layout.addWidget(group)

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
        self._confirm_ids(self._all_ids, "all updates")

    def _confirm_ids(self, ids: tuple[str, ...], label: str) -> None:
        if not ids or self._installing:
            return
        dialog = widgets.Dialog(
            f"Install {label}?",
            f"{len(ids)} update{'s' if len(ids) != 1 else ''} will be installed. "
            "This can take a few minutes, and may ask for a restart.",
            self.window(),
        )
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("install", "Install", "suggested")
        dialog.set_default_response("install")

        def answered(response: str) -> None:
            if response == "install":
                self._install(ids)

        dialog.response.connect(answered)
        dialog.present()

    def _install(self, ids: tuple[str, ...]) -> None:
        self._installing = True
        self.refresh.setEnabled(False)
        self.update_all.setText("Installing…")
        self.update_all.setEnabled(False)
        self._clear()
        self._notice(
            "Installing updates…",
            "The software manager is applying the selected updates.",
            "info",
        )
        try:
            drivers.install_packages(ids, self._installed, self._install_failed)
        except Exception as err:  # noqa: BLE001 - shown as a toast
            self._install_failed(err)

    def _installed(self, ok: bool) -> None:
        self._installing = False
        if not ok:
            self.show_error(RuntimeError("The software manager did not finish the update."))
        self.reload()

    def _install_failed(self, err: BaseException) -> None:
        self._installing = False
        self.show_error(err)
        self.reload()
