"""#286 the Preferences of chat and the surveillance app: the timezone, the video rendering and the updates"""
import inspect
import flet as ft

from rueckgrat_client.common.i18n import (
    AUTO_LANGUAGE,
    I18n,
    detect_system_language,
    set_language,
    supported_languages,
    t,
)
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

    @staticmethod
    def language_options() -> list:
        detected = I18n.native_name(detect_system_language())
        options = [ft.DropdownOption(key=AUTO_LANGUAGE, text=t("settings.language.auto", language=detected))]
        for code, _native_name in supported_languages():
            options.append(ft.DropdownOption(key=code, text=I18n.picker_label(code)))
        return options

    def __init__(self, config, extra_sections: list | None = None, on_language_changed=None):
        """config: the app's settings (auto_update, ui_language). extra_sections: the app's own sections between
        Timezone and Updates, e.g. chat's voice of audio files and chat input.
        on_language_changed: called immediately after language changes so the UI rebuilds in the new language"""
        # scrolls, so small screens can reach every section. STRETCH gives fields and buttons the same width
        super().__init__(expand=True, spacing=theme.scaled(28), scroll=ft.ScrollMode.AUTO, horizontal_alignment=ft.CrossAxisAlignment.STRETCH)
        self._config = config
        self._on_language_changed = on_language_changed
        # #233 UI language saves automatically on change (no Save button) and applies immediately
        current_lang = getattr(config, "ui_language", AUTO_LANGUAGE) or AUTO_LANGUAGE
        self.language_edit = ft.Dropdown(
            label=t("settings.language.label"),
            value=current_lang,
            options=self.language_options(),
            on_select=self._on_language_selected,
            # the flags come from the bundled Noto Color Emoji ("Rueckgrat Flags"): Windows' emoji font has no flags
            text_style=ft.TextStyle(font_family_fallback=[theme.FLAG_FONT, *theme.SCRIPT_FALLBACK]),
            **theme.STYLES["field"],
        )
        # the companions of all contacts plan their day and keep quiet hours in it
        timezone = Hub.get_timezone() or ""   # "" if the hub can't be reached, then nothing is selected
        self._saved_timezone = timezone
        self._use_device_timezone = False
        self.timezone_edit = ft.Dropdown(label=t("settings.preferences.timezone"), value=timezone or None,
                                         options=self.timezone_options(timezone),
                                         on_select=self._on_timezone_selected, **theme.STYLES["field"])
        # the video rendering of this device: software rendering for machines whose GPU or driver shows the camera
        # streams black or flickering. the cameras are built anew when they are opened again
        self._saved_software_video = bool(config.software_video_rendering)
        self.software_video_switch = ft.Switch(value=self._saved_software_video)
        # #285 the app updates itself from the GitHub release of its hub, this device only
        self._saved_auto_update = bool(config.auto_update)
        self.auto_update_switch = ft.Switch(value=self._saved_auto_update)
        self.save_button = ft.Button(t("common.save"), on_click=self.on_click_save, style=theme.STYLES["button"]["style"])
        self.controls = [
            SettingsSection(
                t("settings.language.section"),
                ft.Text(t("settings.language.hint"), color=theme.TEXT_DIM, size=12),
                self.language_edit,
            ),
            SettingsSection(
                t("settings.preferences.timezone"),
                self.timezone_edit,
                ft.Button(t("settings.preferences.use_device_timezone"), on_click=self.on_click_device_timezone, style=theme.STYLES["button"]["style"]),
            ),
            *(extra_sections or []),
            SettingsSection(
                t("settings.preferences.video"),
                ft.Row([self.software_video_switch, ft.Text(t("settings.preferences.software_video"), expand=True)]),
                ft.Text(t("settings.preferences.software_video_hint"), color=theme.TEXT_DIM, size=12),
            ),
            SettingsSection(
                t("settings.preferences.updates"),
                ft.Row([self.auto_update_switch, ft.Text(t("settings.preferences.auto_update"), expand=True)]),
            ),
            self.save_button,
        ]

    def _on_language_selected(self, e=None):
        """persists and applies the chosen UI language immediately without requiring a Save button"""
        chosen = (self.language_edit.value or AUTO_LANGUAGE).strip() or AUTO_LANGUAGE
        self._config.ui_language = chosen
        set_language(chosen)
        if self._on_language_changed:
            params = inspect.signature(self._on_language_changed).parameters
            if params:
                self._on_language_changed("Preferences")
            else:
                self._on_language_changed()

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
                MessageBox.error(page, error, title=t("settings.preferences.timezone_not_changed"))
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
                MessageBox.error(page, t("settings.preferences.timezone_choose"), title=t("settings.preferences.timezone_not_saved"))
                return False
            error = Hub.set_timezone(self.timezone_edit.value)
            if error:
                MessageBox.error(page, error, title=t("settings.preferences.timezone_not_saved"))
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
            MessageBox.show(page, t("settings.preferences.saved_message"), title=t("settings.preferences.saved_title"))
        return True

    def on_click_save(self, e=None):
        self.save()
