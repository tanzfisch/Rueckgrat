import flet as ft

from rueckgrat_client.ui import theme
from rueckgrat_client.ui.account_settings_page import AccountSettingsPage
from rueckgrat_client.ui.appearance_settings_page import AppearanceSettingsPage
from rueckgrat_client.ui.doc_settings_page import DocSettingsPage
from rueckgrat_client.ui.network_settings_page import NetworkSettingsPage
from rueckgrat_client.ui.preferences_settings_page import PreferencesSettingsPage
from rueckgrat_client.ui.settings_section import SettingsSection
from rueckgrat_client.ui.settings_view import SettingsView
from app.surveillance_config import SurveillanceConfig


class SettingsPage(ft.Column):
    """#286 the surveillance app's settings, chat's sections shared in rueckgrat_client: Account (email, password, logout),
    Preferences (timezone, updates), Network (host, port, hub certificate), Appearance (dark mode, text size), Credits
    and Licenses. on_back(): back to the cameras, on_logged_out(): after the logout"""

    def __init__(self, on_back, on_logged_out, on_mode_changed, tab: str | None = None):
        """on_mode_changed(): dark mode or text size changed, the page is built anew. tab: the section to open"""
        super().__init__(expand=True, spacing=0)
        self._on_back = on_back
        header = ft.Row([
            ft.IconButton(ft.Icons.ARROW_BACK, tooltip="Back", on_click=self._back_clicked,
                          icon_size=theme.scaled(24), width=theme.scaled(40), height=theme.scaled(40),
                          style=theme.STYLES["icon_button"]["style"]),
            ft.Text("Settings", size=20),
        ])
        self.pages = {
            "Account": AccountSettingsPage(on_logged_out),
            "Preferences": PreferencesSettingsPage(SurveillanceConfig(), [self._video_section()]),
            "Network": NetworkSettingsPage(SurveillanceConfig()),
            "Appearance": AppearanceSettingsPage(SurveillanceConfig(), on_mode_changed),
            "Credits": DocSettingsPage("CREDITS.md"),
            "Licenses": DocSettingsPage("THIRD_PARTY_LICENSES.md"),
        }
        self._view = SettingsView(header, self.pages, tab)
        self.controls = [self._view]

    def _video_section(self) -> SettingsSection:
        """the video rendering of this device: software rendering for machines whose GPU or driver shows the camera
        streams black or flickering. the cameras are built anew when the settings are left"""
        config = SurveillanceConfig()
        self.software_video_switch = ft.Switch(value=config.software_video_rendering,
                                               on_change=self._software_video_changed)
        return SettingsSection(
            "Video",
            ft.Row([self.software_video_switch, ft.Text("Software video rendering", expand=True)]),
            ft.Text("draws the camera streams with the CPU instead of the GPU, if they stay black or flicker on this "
                    "machine", color=theme.TEXT_DIM, size=12),
        )

    def _software_video_changed(self, e=None):
        SurveillanceConfig().software_video_rendering = bool(self.software_video_switch.value)

    async def _back_clicked(self, e):
        await self._on_back()
