"""#286 the Appearance settings of chat and the surveillance app: dark mode and text size"""
import flet as ft

from rueckgrat_client.ui import theme
from rueckgrat_client.ui.settings_section import SettingsSection


class AppearanceSettingsPage(ft.Column):
    """light or dark mode and the text size, stored on this device (also used before login)"""
    def __init__(self, config, on_mode_changed):
        """config: the app's settings (theme, font_scale)"""
        super().__init__(expand=True, spacing=theme.scaled(28), scroll=ft.ScrollMode.AUTO, horizontal_alignment=ft.CrossAxisAlignment.STRETCH)
        self._config = config
        self.on_mode_changed = on_mode_changed
        self.dark_switch = ft.Switch(value=theme.is_dark(), on_change=self.on_dark_changed)
        options = [ft.DropdownOption(key=str(scale), text=f"{name} ({round(scale * 100)}%)") for name, scale in theme.FONT_SCALES.items()]
        if theme.font_scale not in theme.FONT_SCALES.values():
            options.append(ft.DropdownOption(key=str(theme.font_scale), text=f"custom ({round(theme.font_scale * 100)}%)"))
        self.font_scale_edit = ft.Dropdown(label="Text size", value=str(theme.font_scale), options=options,
                                           on_select=self.on_font_scale_changed, **theme.STYLES["field"])
        self.controls = [
            SettingsSection(
                "Mode",
                ft.Text("stored on this device", color=theme.TEXT_DIM, size=12),
                ft.Row([self.dark_switch, ft.Text("Dark mode", expand=True)]),
            ),
            SettingsSection(
                "Text size",
                ft.Text("on top of the system's text size, stored on this device", color=theme.TEXT_DIM, size=12),
                self.font_scale_edit,
            ),
        ]

    def on_dark_changed(self, e=None):
        mode = theme.DARK if self.dark_switch.value else theme.LIGHT
        self._config.theme = mode
        theme.apply_theme(self.page, mode)
        self.on_mode_changed()

    def on_font_scale_changed(self, e=None):
        scale = float(self.font_scale_edit.value)
        self._config.font_scale = scale
        theme.apply_theme(self.page, new_font_scale=scale)
        self.on_mode_changed()

