"""#286 the Preferences of chat and the surveillance app: the timezone, the video rendering and the updates"""
import flet as ft

from rueckgrat_client.ui import theme
from rueckgrat_client.ui.message_box import MessageBox
from rueckgrat_client.ui.settings_section import SettingsSection
from rueckgrat_client.utils.hub import Hub


class PreferencesSettingsPage(ft.Column):
    """how the app behaves for the user: the timezone (on the hub), the video rendering and the updates (this device)"""

    # common IANA zones, east to west. the hub accepts any IANA name, one not listed here is added when it is the stored one
    TIMEZONES = [
        "Pacific/Auckland", "Australia/Sydney", "Asia/Tokyo", "Asia/Shanghai", "Asia/Singapore", "Australia/Perth",
        "Asia/Kolkata", "Asia/Dubai", "Europe/Moscow", "Europe/Istanbul", "Africa/Johannesburg", "Europe/Berlin",
        "Europe/London", "UTC", "America/Sao_Paulo", "America/New_York", "America/Chicago", "America/Denver",
        "America/Los_Angeles", "America/Anchorage", "Pacific/Honolulu",
    ]

    @staticmethod
    def timezone_options(timezone: str) -> list:
        # the stored zone is added in front when it is not one of the common ones
        timezones = PreferencesSettingsPage.TIMEZONES
        timezones = timezones if timezone in timezones or not timezone else [timezone, *timezones]
        return [ft.DropdownOption(key=tz, text=tz) for tz in timezones]

    def __init__(self, config, extra_sections: list | None = None):
        """config: the app's settings (auto_update). extra_sections: the app's own sections between Timezone and Updates,
        e.g. chat's voice of audio files and chat input"""
        # scrolls, so small screens can reach every section. STRETCH gives fields and buttons the same width
        super().__init__(expand=True, spacing=theme.scaled(28), scroll=ft.ScrollMode.AUTO, horizontal_alignment=ft.CrossAxisAlignment.STRETCH)
        self._config = config
        # the companions of all contacts plan their day and keep quiet hours in it
        timezone = Hub.get_timezone()   # "" if the hub can't be reached, then nothing is selected
        self.timezone_edit = ft.Dropdown(label="Timezone", value=timezone or None,
                                         options=self.timezone_options(timezone), **theme.STYLES["field"])
        # the video rendering of this device: software rendering for machines whose GPU or driver shows the camera
        # streams black or flickering. the cameras are built anew when they are opened again
        self.software_video_switch = ft.Switch(value=config.software_video_rendering,
                                               on_change=self.on_software_video_changed)
        # #285 the app updates itself from the GitHub release of its hub, this device only
        self.auto_update_switch = ft.Switch(value=config.auto_update, on_change=self.on_auto_update_changed)
        self.controls = [
            SettingsSection(
                "Timezone",
                self.timezone_edit,
                ft.Button("save timezone", on_click=self.on_click_save_timezone, style=theme.STYLES["button"]["style"]),
                ft.Button("use device timezone", on_click=self.on_click_device_timezone, style=theme.STYLES["button"]["style"]),
            ),
            *(extra_sections or []),
            SettingsSection(
                "Video",
                ft.Row([self.software_video_switch, ft.Text("Software video rendering", expand=True)]),
                ft.Text("draws the camera streams with the CPU instead of the GPU, if they stay black or flicker on this "
                        "machine", color=theme.TEXT_DIM, size=12),
            ),
            SettingsSection(
                "Updates",
                ft.Row([self.auto_update_switch, ft.Text("Update the app when a new build for the hub's release is there", expand=True)]),
            ),
        ]

    def on_click_save_timezone(self, e=None):
        if not self.timezone_edit.value:
            MessageBox.error(self.page, "please choose a timezone", title="Timezone not saved")
            return
        error = Hub.set_timezone(self.timezone_edit.value)
        if error:
            MessageBox.error(self.page, error, title="Timezone not saved")
            return
        MessageBox.show(self.page, "your timezone has been saved", title="Timezone saved")

    def on_click_device_timezone(self, e=None):
        """drops the saved timezone, the hub follows this device's again (it gets it at each login)"""
        error = Hub.clear_timezone()
        if error:
            MessageBox.error(self.page, error, title="Timezone not changed")
            return
        timezone = Hub.get_timezone()
        self.timezone_edit.options = self.timezone_options(timezone)
        self.timezone_edit.value = timezone or None
        self.timezone_edit.update()
        MessageBox.show(self.page, "your timezone follows this device again", title="Timezone changed")

    def on_software_video_changed(self, e=None):
        self._config.software_video_rendering = bool(self.software_video_switch.value)

    def on_auto_update_changed(self, e=None):
        self._config.auto_update = self.auto_update_switch.value

