import flet as ft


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

    def __init__(self, group: dict | None = None, on_change=None, **kwargs):
        group = group or {}
        self._on_change = on_change
        colors = {**self.COLORS, **({group["color"]: group["color"]} if group.get("color") not in (None, *self.COLORS) else {})}
        self._name = ft.TextField(label="Group", value=group.get("name", ""), max_length=100, counter="", expand=3,
                                  dense=True, on_submit=self._changed, on_blur=self._changed)
        self._log_mode = ft.Dropdown(label="Keeps", value=group.get("log_mode") or "images", expand=2, dense=True,
                                     tooltip="; ".join(f"{text}: {self.LOG_MODES[key]}" for key, text in self.LOG_MODE_TEXTS.items()),
                                     options=[ft.DropdownOption(key=key, text=text) for key, text in self.LOG_MODE_TEXTS.items()],
                                     on_select=self._changed)
        self._color = ft.Dropdown(label="Colour", value=group.get("color") or self.DEFAULT_COLOR, expand=2, dense=True,
                                  options=[ft.DropdownOption(key=key, text=text, leading_icon=ft.Icon(ft.Icons.CIRCLE, color=key))
                                           for key, text in colors.items()], on_select=self._changed)
        self._saved = self.values()
        # one row at every width: the fields share it (expand), they never wrap under each other
        super().__init__([self._name, self._log_mode, self._color], spacing=8,
                         vertical_alignment=ft.CrossAxisAlignment.CENTER, **kwargs)

    def values(self) -> dict:
        """{name (stripped), log_mode, color}"""
        return {"name": (self._name.value or "").strip(), "log_mode": self._log_mode.value, "color": self._color.value}

    async def _changed(self, e) -> None:
        values = self.values()
        if self._on_change is None or not values["name"] or values == self._saved:
            return
        self._saved = values
        await self._on_change(values)
