"""#286 the Network settings of chat and the surveillance app: the hub's host and port, its pinned certificate"""
import flet as ft

from rueckgrat_client.ui import theme
from rueckgrat_client.ui.copy_button import CopyButton
from rueckgrat_client.ui.message_box import MessageBox
from rueckgrat_client.ui.settings_section import SettingsSection
from rueckgrat_client.utils.hub import Hub


class NetworkSettingsPage(ft.Column):
    def __init__(self, config, extra_sections: list | None = None):
        """config: the app's settings (host, port). extra_sections: the app's own sections below the hub certificate,
        e.g. chat's network drive (its file share)"""
        # same layout as the profile tab: scrolls, fields and buttons share the width
        super().__init__(expand=True, spacing=theme.scaled(28), scroll=ft.ScrollMode.AUTO, horizontal_alignment=ft.CrossAxisAlignment.STRETCH)
        self.on_ok = None
        self.config = config

        self.host_input = ft.TextField(label="Host", value=self.config.host, **theme.STYLES["field"])
        self.port_input = ft.TextField(label="Port", value=self.config.port, **theme.STYLES["field"])
        self._certificate_section = self._certificate()

        self.controls = [
            SettingsSection(
                "Hub connection",
                ft.Text("host name or IP address and port of your Rueckgrat hub", color=theme.TEXT_DIM, size=12),
                self.host_input,
                self.port_input,
                ft.Button("Save", on_click=self._ok, style=theme.STYLES["button"]["style"]),
            ),
            *self._certificate_section,
            *(extra_sections or []),
        ]

    def _certificate(self) -> list:
        """#251 the certificate pinned for the connected hub and a way to forget it, nothing for a public one"""
        trust = Hub.hub_trust()
        fingerprint = trust.pinned_fingerprint() if trust else ""
        if not fingerprint:
            return []
        return [SettingsSection(
            "Hub certificate",
            ft.Text(f"the app trusts only this certificate for {trust.key()}, other hubs keep their own",
                    color=theme.TEXT_DIM, size=12, no_wrap=False),
            ft.Row([ft.Text(f"SHA-256 {fingerprint}", size=12, no_wrap=False, selectable=True, expand=True),
                    CopyButton(fingerprint)], vertical_alignment=ft.CrossAxisAlignment.CENTER),
            ft.Button("Forget certificate", on_click=self._forget_certificate, style=theme.STYLES["button"]["style"]),
        )]

    def _forget_certificate(self, e=None):
        message = (f"Forget the certificate of {Hub.hub_trust().key()}? Only do this when the hub got a new certificate. "
                   f"The app asks again to trust the certificate the hub shows next.")
        MessageBox.confirm(self.page, message, self._forgotten, title="Forget certificate", ok_text="Forget")

    def _forgotten(self):
        Hub.forget_certificate()
        self.controls = [c for c in self.controls if c not in self._certificate_section]
        self._certificate_section = []
        self.update()

    def _ok(self, e=None):
        self.config.host = self.host_input.value or ""
        self.config.port = self.port_input.value or ""
        self.page.run_task(Hub.switch_hub)     # #251 another hub is used right away
        if self.on_ok:
            self.on_ok()

