"""#311 Discovery page of the Installation tab: the machines on the LAN that Rückgrat can be installed on."""

import asyncio
from typing import Callable

import flet as ft

from rueckgrat_client.ui import theme
from rueckgrat_client.ui.settings_section import SettingsSection

from app.model.discovered_host import DiscoveredHost
from app.model.lan_discovery import LanDiscovery
from app.model.ssh_key_setup import SshKeySetup
from app.ui.described_setting_row import DescribedSettingRow
from app.ui.ssh_key_setup_dialog import SshKeySetupDialog


class DiscoveryPanel(ft.Column):
    """Scans the LAN in the background and lists the machines found, each usable one with an "Add host" button."""

    def __init__(
        self,
        discovery: LanDiscovery,
        configured_addrs: Callable[[], set[str]],
        on_add_host: Callable[[str], None],
        get_sudo_user: Callable[[], str] | None = None,
        on_sudo_user_change: Callable[[str], None] | None = None,
    ):
        self._discovery = discovery
        self._configured_addrs = configured_addrs
        self._on_add_host = on_add_host
        self._get_sudo_user = get_sudo_user or discovery.get_user
        self._on_sudo_user_change = on_sudo_user_change
        self._scanning = False
        self._scanned = False
        self._hosts: list[DiscoveredHost] = []
        self._key_setup = SshKeySetup()
        self._message = ""
        super().__init__(spacing=16, expand=True, scroll=ft.ScrollMode.AUTO)
        self._rebuild()

    def is_scanning(self) -> bool:
        return self._scanning

    def get_hosts(self) -> list[DiscoveredHost]:
        return list(self._hosts)

    def refresh_configured(self, update: bool = True) -> None:
        """Rebuilds the list, e.g. after a host was added to or removed from the configuration."""
        self._rebuild()
        if update and self.parent is not None:  # on the page
            self.update()

    def _card(self, *controls: ft.Control) -> ft.Container:
        return ft.Container(
            content=ft.Column(list(controls), spacing=10, horizontal_alignment=ft.CrossAxisAlignment.STRETCH),
            bgcolor=theme.SURFACE,
            border_radius=12,
            padding=16,
        )

    async def _scan(self, _e=None) -> None:
        if self._scanning:
            return
        self._scanning = True
        self._message = ""
        self._rebuild()
        if self.parent is not None:  # on the page
            self.update()
        try:
            self._hosts = await asyncio.to_thread(self._discovery.discover)
        except Exception:  # a failed scan shows an empty result instead of breaking the page
            self._hosts = []
        self._scanning = False
        self._scanned = True
        self._rebuild()
        if self.parent is not None:  # on the page
            self.update()

    def _user_changed(self, e) -> None:
        user = (e.control.value or "").strip()
        if self._on_sudo_user_change is not None:
            self._on_sudo_user_change(user)
        self._discovery.set_user(user)

    def _status_text(self) -> str:
        if self._scanning:
            return "Searching the LAN for machines with ssh..."
        if not self._scanned:
            return "Not searched yet."
        subnets = ", ".join(self._discovery.get_subnets()) or "no LAN subnet found"
        usable = sum(1 for h in self._hosts if h.is_usable())
        return f"Searched {subnets}: {len(self._hosts)} machine(s) checked, {usable} usable."

    def _host_row(self, host: DiscoveredHost) -> ft.Control:
        configured = host.get_addr() in self._configured_addrs()
        label = host.get_addr()
        if host.get_name():
            label = f"{label}  {host.get_name()}"
        field = ft.TextField(label="Host", value=label, read_only=True)
        notes = host.get_notes()
        if configured:
            notes = ["already in the configuration", *notes]
        description = ". ".join(n[0].upper() + n[1:] for n in notes) + "." if notes else "Can be used to install Rückgrat."
        buttons: list[ft.Control] = []
        if host.is_usable():
            buttons.append(ft.OutlinedButton(
                "Add host",
                icon=ft.Icons.ADD,
                disabled=configured,
                on_click=lambda e, addr=host.get_addr(): self._on_add_host(addr),
            ))
        elif host.needs_ssh_key_setup():
            buttons.append(ft.OutlinedButton(
                "Set up SSH key",
                icon=ft.Icons.KEY_OUTLINED,
                disabled=self._scanning,
                on_click=lambda e, addr=host.get_addr(): self._open_key_setup(addr),
            ))
        return DescribedSettingRow(field, description, *buttons)

    def _open_key_setup(self, addr: str) -> None:
        try:
            page = self.page
        except RuntimeError:
            return
        user = self._discovery.get_user()

        async def finished(result: str, message: str) -> None:
            await self._key_setup_finished(addr, result, message)

        page.show_dialog(SshKeySetupDialog(self._key_setup, user, addr, finished))

    async def _key_setup_finished(self, addr: str, result: str, message: str) -> None:
        """Rechecks the machine read-only after a key setup and updates its row."""
        if result in (SshKeySetup.WRONG_PASSWORD, SshKeySetup.FAILED):
            # the dialog stays open and shows the failure
            return
        if result == SshKeySetup.HOST_KEY_CHANGED:
            for host in self._hosts:
                if host.get_addr() == addr:
                    host.set_host_key_changed(True)
            self._message = message
        else:
            checked = await asyncio.to_thread(self._discovery.reprobe, addr)
            self._hosts = [checked if h.get_addr() == addr else h for h in self._hosts]
            if checked.is_reachable():
                self._message = f"{message} The key login as {self._discovery.get_user()} works now."
            else:
                self._message = f"{message} The key login still doesn't work: {checked.get_unusable_reason()}."
        self._rebuild()
        if self.parent is not None:  # on the page
            self.update()

    def _rebuild(self) -> None:
        scan_button = ft.OutlinedButton(
            "Search again" if self._scanned else "Search LAN",
            icon=ft.Icons.SEARCH,
            disabled=self._scanning,
            on_click=self._scan,
        )
        status: list[ft.Control] = [scan_button]
        if self._scanning:
            status.append(ft.ProgressRing(width=18, height=18, stroke_width=2))
        status.append(ft.Text(self._status_text(), size=12, color=ft.Colors.GREY_500, expand=True))

        user_field = ft.TextField(
            label="User",
            value=self._get_sudo_user(),
            disabled=self._scanning,
            on_change=self._user_changed,
        )
        items: list[ft.Control] = [
            DescribedSettingRow(
                user_field,
                "The user used for the ssh login and sudo on the target machines, like install.sh -u. "
                "Default: the user this application was started with. Saved in the configuration as sudo_user.",
            ),
            ft.Row(status, spacing=12, vertical_alignment=ft.CrossAxisAlignment.CENTER),
            ft.Text(
                "The LAN is searched for machines with an open ssh port, and each one is checked with a read-only "
                f"ssh key login as {self._discovery.get_user()}. This machine is checked directly. Nothing is changed "
                "on any machine.",
                size=12,
                color=ft.Colors.GREY_500,
            ),
        ]
        if self._message:
            items.append(ft.Text(self._message, size=12, selectable=True))
        if self._scanned and not self._scanning:
            if not self._hosts:
                items.append(ft.Text("No machine found.", color=theme.TEXT_DIM))
            for host in self._hosts:
                items.append(self._host_row(host))
        self.controls = [self._card(SettingsSection("Discovery", *items))]
