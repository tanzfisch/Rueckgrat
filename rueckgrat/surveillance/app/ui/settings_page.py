"""#286 the surveillance app's settings: chat's sections shared in rueckgrat_client"""
import flet as ft

from rueckgrat_client.ui import theme
from rueckgrat_client.ui.account_settings_page import AccountSettingsPage
from rueckgrat_client.ui.appearance_settings_page import AppearanceSettingsPage
from rueckgrat_client.common.i18n import t
from rueckgrat_client.ui.doc_settings_page import DocSettingsPage
from rueckgrat_client.ui.network_settings_page import NetworkSettingsPage
from rueckgrat_client.ui.preferences_settings_page import PreferencesSettingsPage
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
            ft.IconButton(ft.Icons.ARROW_BACK, tooltip=t("common.back"), on_click=self._back_clicked,
                          icon_size=theme.scaled(24), width=theme.scaled(40), height=theme.scaled(40),
                          style=theme.STYLES["icon_button"]["style"]),
            ft.Text(t("settings.title"), size=20),
        ])
        self.pages = {
            "Account": AccountSettingsPage(on_logged_out),
            "Preferences": PreferencesSettingsPage(SurveillanceConfig(), on_language_changed=on_mode_changed),
            "Network": NetworkSettingsPage(SurveillanceConfig()),
            "Appearance": AppearanceSettingsPage(SurveillanceConfig(), on_mode_changed),
            "Credits": DocSettingsPage("CREDITS.md"),
            "Licenses": DocSettingsPage("THIRD_PARTY_LICENSES.md"),
        }
        tab_labels = {
            "Account": t("settings.tab.account"),
            "Preferences": t("settings.tab.preferences"),
            "Network": t("settings.tab.network"),
            "Appearance": t("settings.tab.appearance"),
            "Credits": t("settings.tab.credits"),
            "Licenses": t("settings.tab.licenses"),
        }
        self._view = SettingsView(header, self.pages, tab, labels=tab_labels)
        self.controls = [self._view]

    def _back_clicked(self, e=None):
        self._view.confirm_leave(self._on_back)
