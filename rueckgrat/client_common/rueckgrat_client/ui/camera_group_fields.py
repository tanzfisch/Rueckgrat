import flet as ft
from ..common.i18n import t

from .color_chooser_dialog import ColorChooserDialog


class CameraGroupFields(ft.Row):
    """#273 a group of the people the camera detection knows as fields: its name, what its people's events keep (log
    mode: images, text or none) and its colour on the timeline. a new group ("Who is this?", CameraPeopleDialog) or one
    to change: on_change(values), async, after a change of one of them (CameraPeopleDialog)"""

    LOG_MODES = {"images": "keep snapshots and clips", "text": "keep only what was seen", "none": "keep nothing"}
    LOG_MODE_TEXTS = {"images": "Images", "text": "Text only", "none": "Nothing"}     # short, the tooltip says the rest
    # no red (anybody unknown or in no group), amber or orange (movement, people without a face) on the timeline
    COLORS = {"#66BB6A": "green", "#42A5F5": "blue", "#AB47BC": "purple", "#26A69A": "teal", "#5C6BC0": "indigo",
              "#8D6E63": "brown", "#78909C": "grey"}
    DEFAULT_COLOR = "#66BB6A"
    CUSTOM_COLOR = "custom"

    def __init__(self, group: dict | None = None, on_change=None, **kwargs):
        group = group or {}
        self._on_change = on_change
        self._color_value = group.get("color") or self.DEFAULT_COLOR
        self._name = ft.TextField(label=t("cameras.group"), value=group.get("name", ""), max_length=100, counter="", expand=3,
                                  dense=True, on_submit=self._changed, on_blur=self._changed)
        self._log_mode = ft.Dropdown(label=t("camera_group.keeps"), value=group.get("log_mode") or "images", expand=2, dense=True,
                                     tooltip="; ".join(f"{text}: {self.LOG_MODES[key]}" for key, text in self.LOG_MODE_TEXTS.items()),
                                     options=[ft.DropdownOption(key=key, text=text) for key, text in self.LOG_MODE_TEXTS.items()],
                                     on_select=self._changed)
        self._color = ft.Dropdown(label=t("alarms.colour"), expand=2, dense=True, on_select=self._color_selected)
        self._fill_colors()
        self._saved = self.values()
        # one row at every width: the fields share it (expand), they never wrap under each other
        super().__init__([self._name, self._log_mode, self._color], spacing=8,
                         vertical_alignment=ft.CrossAxisAlignment.CENTER, **kwargs)

    def _fill_colors(self) -> None:
        colors = dict(self.COLORS)
        if self._color_value not in colors:
            colors[self._color_value] = self._color_value
        self._color.value = self._color_value
        self._color.options = [
            ft.DropdownOption(key=key, text=text, leading_icon=ft.Icon(ft.Icons.CIRCLE, color=key))
            for key, text in colors.items()
        ] + [ft.DropdownOption(key=self.CUSTOM_COLOR, text=t("common.custom_ellipsis"), leading_icon=ft.Icon(ft.Icons.COLORIZE))]

    def values(self) -> dict:
        """{name (stripped), log_mode, color}"""
        return {"name": (self._name.value or "").strip(), "log_mode": self._log_mode.value, "color": self._color_value}

    async def _color_selected(self, e) -> None:
        if self._color.value == self.CUSTOM_COLOR:
            self._open_color_chooser()
            return
        self._color_value = self._color.value or self.DEFAULT_COLOR
        await self._changed(e)

    def _open_color_chooser(self) -> ColorChooserDialog:
        async def done(color: str | None) -> None:
            if color is not None:
                self._color_value = color
            self._fill_colors()
            try:
                self._color.update()
            except (RuntimeError, AttributeError):
                pass
            if color is not None:
                await self._changed(None)

        dialog = ColorChooserDialog(initial=self._color_value, on_done=done)
        try:
            self.page.show_dialog(dialog)
        except (RuntimeError, AttributeError):
            pass
        return dialog

    async def _changed(self, e) -> None:
        values = self.values()
        if self._on_change is None or not values["name"] or values == self._saved:
            return
        self._saved = values
        await self._on_change(values)
