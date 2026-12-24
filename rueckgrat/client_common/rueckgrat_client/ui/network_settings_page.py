"""#286 the Network settings of chat and the surveillance app: the hub's host and port, its pinned certificate"""
import flet as ft

from rueckgrat_client.common.i18n import t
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
        self._saved_host = self.config.host or ""
        self._saved_port = self.config.port or ""

        self.host_input = ft.TextField(label=t("settings.network.host"), value=self._saved_host, **theme.STYLES["field"])
        self.port_input = ft.TextField(label=t("settings.network.port"), value=self._saved_port, **theme.STYLES["field"])
        self._certificate_section = self._certificate()
        self.save_button = ft.Button(t("common.save"), on_click=self._ok, style=theme.STYLES["button"]["style"])

        self.controls = [
            SettingsSection(
                t("settings.network.hub_connection"),
                ft.Text(t("settings.network.hub_connection_hint"), color=theme.TEXT_DIM, size=12),
                self.host_input,
                self.port_input,
            ),
            *self._certificate_section,
            *(extra_sections or []),
            self.save_button,
        ]

    def _current_page(self):
        try:
            return self.page
        except RuntimeError:
            return None

    def _certificate(self) -> list:
        """#251 the certificate pinned for the connected hub and a way to forget it, nothing for a public one"""
        trust = Hub.hub_trust()
        fingerprint = trust.pinned_fingerprint() if trust else ""
        if not fingerprint:
            return []
        return [SettingsSection(
            t("settings.network.certificate"),
            ft.Text(t("settings.network.certificate_hint", hub=trust.key()),
                    color=theme.TEXT_DIM, size=12, no_wrap=False),
            ft.Row([ft.Text(f"SHA-256 {fingerprint}", size=12, no_wrap=False, selectable=True, expand=True),
                    CopyButton(fingerprint)], vertical_alignment=ft.CrossAxisAlignment.CENTER),
            ft.Button(t("settings.network.forget_certificate"), on_click=self._forget_certificate, style=theme.STYLES["button"]["style"]),
        )]

    def _forget_certificate(self, e=None):
        message = t("settings.network.forget_confirm_message", hub=Hub.hub_trust().key())
        MessageBox.confirm(
            self.page,
            message,
            self._forgotten,
            title=t("settings.network.forget_certificate"),
            ok_text=t("settings.network.forget_confirm_ok"),
        )

    def _forgotten(self):
        Hub.forget_certificate()
        self.controls = [c for c in self.controls if c not in self._certificate_section]
        self._certificate_section = []
        self.update()

    def has_unsaved_changes(self) -> bool:
        return (self.host_input.value or "") != self._saved_host or (self.port_input.value or "") != self._saved_port

    def discard_changes(self) -> None:
        self.host_input.value = self._saved_host
        self.port_input.value = self._saved_port
        if self._current_page() is not None:
            self.update()

    def save(self) -> bool:
        host = self.host_input.value or ""
        port = self.port_input.value or ""
        self.config.host = host
        self.config.port = port
        self._saved_host = host
        self._saved_port = port
        page = self._current_page()
        if page is not None and hasattr(page, "run_task"):
            page.run_task(Hub.switch_hub)     # #251 another hub is used right away
        return True

    def _ok(self, e=None):
        if self.save() and self.on_ok:
            self.on_ok()
