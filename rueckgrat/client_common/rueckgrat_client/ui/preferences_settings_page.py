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
        timezone = Hub.get_timezone() or ""   # "" if the hub can't be reached, then nothing is selected
        self._saved_timezone = timezone
        self._use_device_timezone = False
        self.timezone_edit = ft.Dropdown(label="Timezone", value=timezone or None,
                                         options=self.timezone_options(timezone),
                                         on_select=self._on_timezone_selected, **theme.STYLES["field"])
        # the video rendering of this device: software rendering for machines whose GPU or driver shows the camera
        # streams black or flickering. the cameras are built anew when they are opened again
        self._saved_software_video = bool(config.software_video_rendering)
        self.software_video_switch = ft.Switch(value=self._saved_software_video)
        # #285 the app updates itself from the GitHub release of its hub, this device only
        self._saved_auto_update = bool(config.auto_update)
        self.auto_update_switch = ft.Switch(value=self._saved_auto_update)
        self.save_button = ft.Button("Save", on_click=self.on_click_save, style=theme.STYLES["button"]["style"])
        self.controls = [
            SettingsSection(
                "Timezone",
                self.timezone_edit,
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
            self.save_button,
        ]

    def _current_page(self):
        try:
            return self.page
        except RuntimeError:
            return None

    def _on_timezone_selected(self, e=None):
        self._use_device_timezone = False

    def on_click_device_timezone(self, e=None):
        """marks the timezone to follow this device again when saved"""
        self._use_device_timezone = True
        self.timezone_edit.value = None
        if self._current_page() is not None:
            self.timezone_edit.update()

    def has_unsaved_changes(self) -> bool:
        timezone_changed = self._use_device_timezone or ((self.timezone_edit.value or "") != self._saved_timezone)
        video_changed = bool(self.software_video_switch.value) != self._saved_software_video
        update_changed = bool(self.auto_update_switch.value) != self._saved_auto_update
        return timezone_changed or video_changed or update_changed

    def discard_changes(self) -> None:
        self._use_device_timezone = False
        self.timezone_edit.options = self.timezone_options(self._saved_timezone)
        self.timezone_edit.value = self._saved_timezone or None
        self.software_video_switch.value = self._saved_software_video
        self.auto_update_switch.value = self._saved_auto_update
        if self._current_page() is not None:
            self.update()

    def _save_extra(self) -> tuple[bool, bool]:
        """subclasses save their own sections; returns (ok, changed)"""
        return True, False

    def save(self) -> bool:
        page = self._current_page()
        changed = False

        if self._use_device_timezone:
            error = Hub.clear_timezone()
            if error:
                MessageBox.error(page, error, title="Timezone not changed")
                return False
            timezone = Hub.get_timezone() or ""
            self._saved_timezone = timezone
            self._use_device_timezone = False
            self.timezone_edit.options = self.timezone_options(timezone)
            self.timezone_edit.value = timezone or None
            if page is not None:
                self.timezone_edit.update()
            changed = True
        elif (self.timezone_edit.value or "") != self._saved_timezone:
            if not self.timezone_edit.value:
                MessageBox.error(page, "please choose a timezone", title="Timezone not saved")
                return False
            error = Hub.set_timezone(self.timezone_edit.value)
            if error:
                MessageBox.error(page, error, title="Timezone not saved")
                return False
            self._saved_timezone = self.timezone_edit.value
            changed = True

        extra_ok, extra_changed = self._save_extra()
        if not extra_ok:
            return False
        changed = changed or extra_changed

        software_video = bool(self.software_video_switch.value)
        if software_video != self._saved_software_video:
            self._config.software_video_rendering = software_video
            self._saved_software_video = software_video
            changed = True

        auto_update = bool(self.auto_update_switch.value)
        if auto_update != self._saved_auto_update:
            self._config.auto_update = auto_update
            self._saved_auto_update = auto_update
            changed = True

        if changed:
            MessageBox.show(page, "your preferences have been saved", title="Preferences saved")
        return True

    def on_click_save(self, e=None):
        self.save()
