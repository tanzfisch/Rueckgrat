"""#286 the Appearance settings of chat and the surveillance app: dark mode and text size"""
import inspect
import flet as ft

from rueckgrat_client.common.i18n import t
from rueckgrat_client.ui import theme
from rueckgrat_client.ui.settings_section import SettingsSection


class AppearanceSettingsPage(ft.Column):
    """light or dark mode and the text size, stored on this device (also used before login)"""
    def __init__(self, config, on_mode_changed):
        """config: the app's settings (theme, font_scale)"""
        super().__init__(expand=True, spacing=theme.scaled(28), scroll=ft.ScrollMode.AUTO, horizontal_alignment=ft.CrossAxisAlignment.STRETCH)
        self._config = config
        self.on_mode_changed = on_mode_changed
        self._saved_dark = theme.is_dark()
        self._saved_font_scale = str(theme.font_scale)
        self.dark_switch = ft.Switch(value=self._saved_dark)
        scale_labels = {
            "small": t("settings.appearance.scale_small"),
            "normal": t("settings.appearance.scale_normal"),
            "large": t("settings.appearance.scale_large"),
        }
        options = [
            ft.DropdownOption(key=str(scale), text=f"{scale_labels.get(name, name)} ({round(scale * 100)}%)")
            for name, scale in theme.FONT_SCALES.items()
        ]
        if theme.font_scale not in theme.FONT_SCALES.values():
            options.append(ft.DropdownOption(
                key=str(theme.font_scale),
                text=f"{t('settings.appearance.scale_custom')} ({round(theme.font_scale * 100)}%)",
            ))
        self.font_scale_edit = ft.Dropdown(label=t("settings.appearance.text_size"), value=self._saved_font_scale, options=options,
                                           **theme.STYLES["field"])
        self.save_button = ft.Button(t("common.save"), on_click=self.on_click_save, style=theme.STYLES["button"]["style"])
        self.controls = [
            SettingsSection(
                t("settings.appearance.mode"),
                ft.Text(t("settings.appearance.stored_device"), color=theme.TEXT_DIM, size=12),
                ft.Row([self.dark_switch, ft.Text(t("settings.appearance.dark_mode"), expand=True)]),
            ),
            SettingsSection(
                t("settings.appearance.text_size"),
                ft.Text(t("settings.appearance.text_size_hint"), color=theme.TEXT_DIM, size=12),
                self.font_scale_edit,
            ),
            self.save_button,
        ]

    def _current_page(self):
        try:
            return self.page
        except RuntimeError:
            return None

    def has_unsaved_changes(self) -> bool:
        return bool(self.dark_switch.value) != self._saved_dark or str(self.font_scale_edit.value) != self._saved_font_scale

    def discard_changes(self) -> None:
        self.dark_switch.value = self._saved_dark
        self.font_scale_edit.value = self._saved_font_scale
        if self._current_page() is not None:
            self.update()

    def _notify_mode_changed(self, target_tab: str | None = None):
        if not self.on_mode_changed:
            return
        if target_tab is not None:
            params = inspect.signature(self.on_mode_changed).parameters
            if params:
                self.on_mode_changed(target_tab)
                return
        self.on_mode_changed()

    def save(self, rebuild: bool = True, target_tab: str | None = None) -> bool:
        if not self.has_unsaved_changes():
            return True
        dark = bool(self.dark_switch.value)
        mode = theme.DARK if dark else theme.LIGHT
        scale = float(self.font_scale_edit.value)
        self._config.theme = mode
        self._config.font_scale = scale
        self._saved_dark = dark
        self._saved_font_scale = str(scale)
        page = self._current_page()
        if page is not None:
            theme.apply_theme(page, mode, new_font_scale=scale)
        if rebuild:
            self._notify_mode_changed(target_tab)
        return True

    def save_before_leave(self, target_tab: str | None = None) -> bool:
        return self.save(rebuild=target_tab is not None, target_tab=target_tab)

    def on_click_save(self, e=None):
        self.save()
