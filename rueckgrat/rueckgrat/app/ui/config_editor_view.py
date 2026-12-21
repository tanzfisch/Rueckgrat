"""Main two-pane view for creating, opening, editing, validating, and saving Rückgrat install configurations."""

import asyncio
from pathlib import Path
from typing import Callable

import flet as ft

from rueckgrat_client.ui import theme
from rueckgrat_client.ui.app_dialog import AppDialog

from app.model.host_config import HostConfig
from app.model.install_config import InstallConfig
from app.model.lan_discovery import LanDiscovery
from app.model.model_registry import ModelRegistry
from app.ui.discovery_panel import DiscoveryPanel
from app.ui.extras_panel import ExtrasPanel
from app.ui.host_editor_panel import HostEditorPanel
from app.ui.summary_panel import SummaryPanel


class ConfigEditorView(ft.Column):
    """Top toolbar, left host/section navigation, and active editor pane."""

    NAV_DISCOVERY = "discovery"
    NAV_EXTRAS = "extras"
    NAV_SUMMARY = "summary"

    def __init__(
        self,
        config: InstallConfig,
        registry: ModelRegistry,
        on_toggle_theme: Callable[[], None],
        initial_path: Path | None = None,
        discovery: LanDiscovery | None = None,
    ):
        self._config = config
        self._registry = registry
        self._on_toggle_theme = on_toggle_theme
        self._current_path: Path | None = initial_path
        self._unsaved_changes: bool = False
        self._selected: int | str = 0 if config.get_hosts() else self.NAV_SUMMARY
        self._file_picker: ft.FilePicker | None = None
        self._status_message: str = ""
        self._discovery = discovery or LanDiscovery()
        self._discovery.set_user(self._config.get_sudo_user())
        self._discovery_panel: DiscoveryPanel | None = None

        self._sidebar_col = ft.Column(spacing=6, scroll=ft.ScrollMode.AUTO, expand=True)
        self._content_host = ft.Container(expand=True, padding=20)
        self._path_text = ft.Text("", color=theme.TEXT_LABEL, size=theme.scaled(12))
        self._status_text = ft.Text("", color=theme.TEAL_BRIGHT, size=theme.scaled(12))

        super().__init__(spacing=0, expand=True)
        self._build_layout()

    def get_config(self) -> InstallConfig:
        return self._config

    def get_current_path(self) -> Path | None:
        return self._current_path

    def rebuild_for_theme(self) -> None:
        """Rebuilds all controls after a dark/light theme switch."""
        if self._discovery_panel is not None:
            self._discovery_panel.refresh_configured()
        self._build_layout()
        if self.page is not None:
            self.update()

    def _build_layout(self) -> None:
        self._update_header_labels()
        toolbar = ft.Container(
            content=ft.Row(
                [
                    ft.Image(src="icon.png", width=28, height=28, error_content=ft.Icon(ft.Icons.TUNE, size=24)),
                    ft.Column(
                        [
                            ft.Text("Rückgrat", weight=ft.FontWeight.BOLD, size=theme.scaled(16)),
                            self._path_text,
                        ],
                        spacing=0,
                        expand=True,
                    ),
                    self._status_text,
                    ft.TextButton("New", icon=ft.Icons.NOTE_ADD_OUTLINED, on_click=self._on_new_clicked),
                    ft.TextButton("Open...", icon=ft.Icons.FOLDER_OPEN_OUTLINED, on_click=self._on_open_clicked),
                    ft.FilledButton("Save", icon=ft.Icons.SAVE_OUTLINED, on_click=self._on_save_clicked),
                    ft.OutlinedButton("Save As...", icon=ft.Icons.SAVE_AS_OUTLINED, on_click=self._on_save_as_clicked),
                    ft.IconButton(
                        icon=ft.Icons.LIGHT_MODE_OUTLINED if theme.is_dark() else ft.Icons.DARK_MODE_OUTLINED,
                        tooltip="Switch light/dark theme",
                        on_click=lambda e: self._on_toggle_theme(),
                    ),
                ],
                spacing=10,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            ),
            bgcolor=theme.SURFACE,
            padding=ft.Padding(left=16, top=10, right=16, bottom=10),
            border=ft.Border(bottom=ft.BorderSide(1, theme.SURFACE_3)),
        )

        sidebar = ft.Container(
            content=self._sidebar_col,
            width=260,
            bgcolor=theme.SURFACE,
            padding=12,
            border=ft.Border(right=ft.BorderSide(1, theme.SURFACE_3)),
        )

        body = ft.Row([sidebar, self._content_host], spacing=0, expand=True)
        self.controls = [toolbar, body]
        self._refresh_sidebar()
        self._refresh_content()

    def _update_header_labels(self) -> None:
        base = str(self._current_path) if self._current_path is not None else "Unsaved configuration"
        self._path_text.value = f"{base} *" if self._unsaved_changes else base
        self._status_text.value = self._status_message

    def _mark_dirty(self) -> None:
        self._unsaved_changes = True
        self._status_message = ""
        self._update_header_labels()
        self._refresh_sidebar()
        if self.parent is not None:  # on the page
            self._path_text.update()
            self._status_text.update()
            self._sidebar_col.update()

    def _set_status(self, message: str) -> None:
        self._status_message = message
        self._update_header_labels()
        if self.page is not None:
            self._path_text.update()
            self._status_text.update()

    def _nav_tile(self, title: str, subtitle: str, selected: bool, icon: str, on_click: Callable) -> ft.Control:
        return ft.Container(
            content=ft.Row(
                [
                    ft.Icon(icon, size=18, color=theme.ON_ACCENT if selected else theme.TEXT_LABEL),
                    ft.Column(
                        [
                            ft.Text(
                                title,
                                weight=ft.FontWeight.W_600 if selected else ft.FontWeight.NORMAL,
                                color=theme.ON_ACCENT if selected else theme.TEXT,
                                size=theme.scaled(13),
                                overflow=ft.TextOverflow.ELLIPSIS,
                            ),
                            ft.Text(
                                subtitle,
                                color=theme.ON_ACCENT if selected else theme.TEXT_DIM,
                                size=theme.scaled(11),
                                overflow=ft.TextOverflow.ELLIPSIS,
                            ),
                        ],
                        spacing=1,
                        expand=True,
                    ),
                ],
                spacing=10,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            ),
            bgcolor=theme.TEAL_FILL if selected else theme.SURFACE_2,
            border_radius=8,
            padding=ft.Padding(left=10, top=8, right=10, bottom=8),
            on_click=on_click,
        )

    def _refresh_sidebar(self) -> None:
        hosts = self._config.get_hosts()
        issues = self._config.validate(self._registry)
        err_count = sum(1 for i in issues if i.is_error())
        warn_count = sum(1 for i in issues if i.is_warning())
        summary_sub = (
            f"{err_count} error(s), {warn_count} warning(s)"
            if (err_count or warn_count)
            else "Ready to install"
        )

        items: list[ft.Control] = [
            ft.Row(
                [
                    ft.Text("Hosts", weight=ft.FontWeight.W_600, color=theme.TEXT_LABEL, expand=True),
                    ft.IconButton(
                        icon=ft.Icons.ADD,
                        tooltip="Add host",
                        icon_size=18,
                        on_click=self._on_add_host,
                    ),
                ],
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            )
        ]

        for idx, host in enumerate(hosts):
            title = host.get_addr() or f"Host #{idx + 1}"
            badges = host.summary_badges()
            subtitle = ", ".join(badges) if badges else "No features"
            items.append(
                self._nav_tile(
                    title=title,
                    subtitle=subtitle,
                    selected=(self._selected == idx),
                    icon=ft.Icons.COMPUTER_OUTLINED,
                    on_click=lambda e, i=idx: self._select(i),
                )
            )

        items.append(ft.Divider(height=12, color=theme.SURFACE_3))
        items.append(
            self._nav_tile(
                title="Discovery",
                subtitle="Find machines on the LAN",
                selected=(self._selected == self.NAV_DISCOVERY),
                icon=ft.Icons.TRAVEL_EXPLORE,
                on_click=lambda e: self._select(self.NAV_DISCOVERY),
            )
        )
        items.append(
            self._nav_tile(
                title="Extras",
                subtitle="Cloudflare, users, HF token, APK",
                selected=(self._selected == self.NAV_EXTRAS),
                icon=ft.Icons.EXTENSION_OUTLINED,
                on_click=lambda e: self._select(self.NAV_EXTRAS),
            )
        )
        items.append(
            self._nav_tile(
                title="Summary & Install",
                subtitle=summary_sub,
                selected=(self._selected == self.NAV_SUMMARY),
                icon=ft.Icons.CHECKLIST_OUTLINED,
                on_click=lambda e: self._select(self.NAV_SUMMARY),
            )
        )
        self._sidebar_col.controls = items

    def _select(self, target: int | str) -> None:
        self._selected = target
        self._refresh_sidebar()
        self._refresh_content()
        if self.page is not None:
            self._sidebar_col.update()
            self._content_host.update()

    def _refresh_content(self) -> None:
        hosts = self._config.get_hosts()
        if isinstance(self._selected, int):
            if 0 <= self._selected < len(hosts):
                idx = self._selected
                self._content_host.content = HostEditorPanel(
                    host=hosts[idx],
                    registry=self._registry,
                    on_change=self._mark_dirty,
                    on_remove=lambda i=idx: self._remove_host(i),
                    can_remove=len(hosts) > 1,
                )
                return
            self._selected = self.NAV_SUMMARY

        if self._selected == self.NAV_DISCOVERY:
            if self._discovery_panel is None:
                self._discovery_panel = DiscoveryPanel(
                    discovery=self._discovery,
                    configured_addrs=lambda: {h.get_addr() for h in self._config.get_hosts() if h.get_addr()},
                    on_add_host=self._add_discovered_host,
                    get_sudo_user=lambda: self._config.get_sudo_user(),
                    on_sudo_user_change=self._set_sudo_user,
                )
            else:
                self._discovery_panel.refresh_configured(update=False)
            self._content_host.content = self._discovery_panel
            return

        if self._selected == self.NAV_EXTRAS:
            self._content_host.content = ExtrasPanel(
                config=self._config,
                on_change=self._mark_dirty,
            )
            return

        self._content_host.content = SummaryPanel(
            config=self._config,
            registry=self._registry,
            current_path=self._current_path,
            on_save=lambda: self.page.run_task(self._save_async) if self.page is not None else None,
            on_save_as=lambda: self.page.run_task(self._save_as_async) if self.page is not None else None,
        )

    def _set_sudo_user(self, user: str) -> None:
        """Stores the user for ssh login and sudo in the configuration. Discovery uses it from the next search."""
        if user == self._config.get_sudo_user():
            return
        self._config.set_sudo_user(user)
        self._mark_dirty()

    def _sync_discovery_user(self) -> None:
        """After New or Open: discovery uses the user of the current configuration."""
        self._discovery.set_user(self._config.get_sudo_user())
        if self._discovery_panel is not None:
            self._discovery_panel.refresh_configured(update=False)

    def _add_host(self, addr: str = "") -> None:
        """Adds a host (blank or from discovery) and opens it in the editor."""
        self._config.add_host(HostConfig(addr=addr))
        self._unsaved_changes = True
        self._selected = len(self._config.get_hosts()) - 1
        self._update_header_labels()
        self._refresh_sidebar()
        self._refresh_content()
        if self.parent is not None:  # on the page
            self.update()

    def _add_discovered_host(self, addr: str) -> None:
        """Adds a host from the Discovery page and stays there, so several hosts can be added before editing them."""
        self._config.add_host(HostConfig(addr=addr))
        self._unsaved_changes = True
        self._update_header_labels()
        self._refresh_sidebar()
        self._refresh_content()
        if self.parent is not None:  # on the page
            self.update()

    def _on_add_host(self, _e) -> None:
        self._add_host()

    def _remove_host(self, idx: int) -> None:
        self._config.remove_host(idx)
        self._unsaved_changes = True
        hosts = self._config.get_hosts()
        if hosts:
            self._selected = min(idx, len(hosts) - 1)
        else:
            self._selected = self.NAV_SUMMARY
        self._update_header_labels()
        self._refresh_sidebar()
        self._refresh_content()
        if self.page is not None:
            self.update()

    def _on_new_clicked(self, _e) -> None:
        self._config = InstallConfig.create_starter(self._registry)
        self._sync_discovery_user()
        self._current_path = None
        self._unsaved_changes = False
        self._selected = 0 if self._config.get_hosts() else self.NAV_SUMMARY
        self._set_status("Started new configuration")
        self._refresh_sidebar()
        self._refresh_content()
        if self.page is not None:
            self.update()

    def _show_error(self, title: str, message: str) -> None:
        if self.page is None:
            return

        def close(_e):
            dlg.open = False
            self.page.update()

        dlg = AppDialog(
            fit_width=False,
            modal=True,
            title=ft.Text(title),
            content=ft.Text(message, selectable=True),
            actions=[ft.TextButton("OK", on_click=close)],
        )
        self.page.show_dialog(dlg)

    async def _on_open_clicked(self, _e) -> None:
        if self._file_picker is None:
            self._file_picker = ft.FilePicker()
        files = await self._file_picker.pick_files(
            dialog_title="Open Rückgrat configuration",
            file_type=ft.FilePickerFileType.CUSTOM,
            allowed_extensions=["json"],
            with_data=True,
        )
        if not files:
            return
        picked = files[0]
        try:
            if getattr(picked, "path", None):
                loaded = await asyncio.to_thread(InstallConfig.load_file, picked.path, self._registry)
                self._current_path = Path(picked.path)
            else:
                raw = picked.bytes or b""
                loaded = InstallConfig.from_json(raw.decode("utf-8"), self._registry)
                self._current_path = None
        except (OSError, ValueError, UnicodeDecodeError) as ex:
            self._show_error("Could not open configuration", str(ex))
            return

        self._config = loaded
        self._sync_discovery_user()
        self._unsaved_changes = False
        self._selected = 0 if self._config.get_hosts() else self.NAV_SUMMARY
        self._set_status("Configuration loaded")
        self._refresh_sidebar()
        self._refresh_content()
        if self.page is not None:
            self.update()

    async def _on_save_clicked(self, _e) -> None:
        await self._save_async()

    async def _on_save_as_clicked(self, _e) -> None:
        await self._save_as_async()

    async def _save_async(self) -> None:
        if self._current_path is None:
            await self._save_as_async()
            return
        try:
            await asyncio.to_thread(self._config.save_file, self._current_path)
        except OSError as ex:
            self._show_error("Could not save configuration", str(ex))
            return
        self._unsaved_changes = False
        self._set_status(f"Saved {self._current_path.name}")
        if self._selected == self.NAV_SUMMARY:
            self._refresh_content()
            if self.page is not None:
                self._content_host.update()

    async def _save_as_async(self) -> None:
        if self._file_picker is None:
            self._file_picker = ft.FilePicker()
        default_name = self._current_path.name if self._current_path is not None else "rueckgrat_config.json"
        text = self._config.to_json(mask_secrets=False).encode("utf-8")
        try:
            path = await self._file_picker.save_file(
                dialog_title="Save Rückgrat configuration",
                file_name=default_name,
                file_type=ft.FilePickerFileType.CUSTOM,
                allowed_extensions=["json"],
                src_bytes=text,
            )
            if not path:
                return
            target = Path(path)
            if not target.suffix:
                target = target.with_suffix(".json")
            await asyncio.to_thread(self._config.save_file, target)
            self._current_path = target
        except OSError as ex:
            self._show_error("Could not save configuration", str(ex))
            return
        self._unsaved_changes = False
        self._set_status(f"Saved {self._current_path.name}")
        if self._selected == self.NAV_SUMMARY:
            self._refresh_content()
            if self.page is not None:
                self._content_host.update()
