import flet as ft

from .app_dialog import AppDialog
from .camera_categories_dialog import CameraCategoriesDialog
from .camera_group_fields import CameraGroupFields
from ..common.camera_alarm_rules import CameraAlarmRules


class CameraAlarmRuleDialog(AppDialog):
    """#294 one alarm rule of the Alarms dialog, added or changed: what (the kind of event, known or unknown faces),
    who (a group of the known people), where (a camera), when (a time of day, days of the week), each Any unless
    chosen, and the rule's alarm category and colour on the timeline (a colour of the palette, a custom #RRGGBB, the
    colour of the people's group or of the category). result(): the rule, None while cancelled"""

    WIDTH = 460
    ANY = ""
    KINDS = {"known_face": "Known face", "unknown_face": "Unknown face", **CameraCategoriesDialog.KINDS}
    DAYS = {"mon": "Mon", "tue": "Tue", "wed": "Wed", "thu": "Thu", "fri": "Fri", "sat": "Sat", "sun": "Sun"}
    INHERIT = ""                        # the colour dropdown: the category's colour

    def __init__(self, rule: dict | None = None, groups: list[dict] | None = None, cameras: list[dict] | None = None,
                 categories: list[str] | None = None, on_done=None, **kwargs):
        rule = dict(rule or {})
        self._rule = rule
        self._on_done = on_done
        self._result: dict | None = None
        self._kind = self._dropdown("What", str(rule.get("kind") or self.ANY),
                                    [(self.ANY, "Any event")] + [(k, self.KINDS.get(k, k)) for k in CameraAlarmRules.KINDS])
        self._group = self._dropdown("Who", str(rule["group_id"]) if rule.get("group_id") is not None else self.ANY,
                                     [(self.ANY, "Anyone")] + [(str(g["id"]), g["name"]) for g in groups or []])
        self._kind.on_select = self._kind_selected
        self._show_who()                         # Who only for a known face
        self._camera = self._dropdown("Where", str(rule["camera_id"]) if rule.get("camera_id") is not None else self.ANY,
                                      [(self.ANY, "Any camera")] + [(str(c["id"]), c["name"]) for c in cameras or []])
        self._start = ft.TextField(label="From", hint_text="HH:MM", value=rule.get("time_start") or "", width=110,
                                   dense=True, max_length=5)
        self._end = ft.TextField(label="To", hint_text="HH:MM", value=rule.get("time_end") or "", width=110,
                                 dense=True, max_length=5)
        days = rule.get("days") or []
        self._days = {day: ft.Checkbox(label=text, value=day in days) for day, text in self.DAYS.items()}
        self._category = self._dropdown("Category", rule.get("category") or "normal",
                                        [(c, CameraCategoriesDialog.category_text(c))
                                         for c in categories or CameraAlarmRules.CATEGORIES])
        color = rule.get("color") or self.INHERIT
        if color == CameraAlarmRules.CATEGORY:
            color = self.INHERIT
        self._color_value = color
        self._color = ft.Dropdown(label="Colour", dense=True, expand=True, on_select=self._color_selected)
        self._fill_colors()
        self._enabled = ft.Switch(label="Enabled", value=bool(rule.get("enabled", True)))
        grey = dict(size=12, color=ft.Colors.GREY_500)
        content = ft.Column([
            self._kind, self._group, self._camera,
            ft.Text("When (empty: always, a time from later to earlier goes over midnight)", **grey),
            ft.Row([self._start, self._end], spacing=8),
            ft.Row(list(self._days.values()), wrap=True, spacing=0, run_spacing=0),
            ft.Divider(), self._category, self._color, self._enabled,
        ], spacing=8, tight=True, scroll=ft.ScrollMode.AUTO)
        content = ft.Container(content, width=self.WIDTH,
                               padding=ft.Padding.only(top=8))   # the floating "What" label is not clipped
        super().__init__(title=ft.Text("Change rule" if rule else "Add rule"), content=content,
                         actions=[ft.TextButton("Cancel", on_click=self._cancel_clicked),
                                  ft.TextButton("Save", on_click=self._save_clicked)],
                         actions_alignment=ft.MainAxisAlignment.END, **kwargs)

    @staticmethod
    def _dropdown(label: str, value: str, options: list[tuple[str, str]]) -> ft.Dropdown:
        if value not in [key for key, _ in options]:
            options = options + [(value, value)]         # a group or camera gone since
        return ft.Dropdown(label=label, value=value, dense=True,
                           options=[ft.DropdownOption(key=key, text=text) for key, text in options])

    def _show_who(self) -> None:
        """Who (a group of the known people) only while What is a known face, else Anyone"""
        known = self._kind.value == CameraAlarmRules.KNOWN_FACE
        self._group.visible = known
        if not known:
            self._group.value = self.ANY

    def _kind_selected(self, e) -> None:
        self._show_who()
        self._refresh_control(self._group)

    def result(self) -> dict | None:
        return self._result

    # ---------------------------------------------------------------- colour
    def _fill_colors(self) -> None:
        chosen = self._color_value
        palette = dict(CameraGroupFields.COLORS)
        if chosen not in (self.INHERIT, CameraAlarmRules.GROUP, *palette):
            palette[chosen] = chosen
        self._color.value = chosen
        self._color.leading_icon = ft.Icon(ft.Icons.CIRCLE, color=self._swatch(chosen))
        self._color.options = [ft.DropdownOption(key=self.INHERIT, text="Category colour",
                                                 leading_icon=ft.Icon(ft.Icons.CIRCLE, color=self._swatch(self.INHERIT))),
                               ft.DropdownOption(key=CameraAlarmRules.GROUP, text="Group colour",
                                                 leading_icon=ft.Icon(ft.Icons.GROUP))] + \
            [ft.DropdownOption(key=key, text=text, leading_icon=ft.Icon(ft.Icons.CIRCLE, color=key))
             for key, text in palette.items()] + \
            [ft.DropdownOption(key=CameraCategoriesDialog.CUSTOM_COLOR, text="Custom ...",
                               leading_icon=ft.Icon(ft.Icons.COLORIZE))]

    def _swatch(self, color: str) -> str:
        if color == self.INHERIT:
            return CameraAlarmRules.CATEGORY_COLORS.get(self._category.value, CameraAlarmRules.DEFAULT_COLOR)
        if color == CameraAlarmRules.GROUP:
            return ft.Colors.GREY_400
        return color

    def _color_selected(self, e) -> None:
        if self._color.value == CameraCategoriesDialog.CUSTOM_COLOR:
            self._ask_custom_color()
            return
        self._color_value = self._color.value or self.INHERIT

    def set_custom_color(self, text: str) -> bool:
        """a custom colour typed as #RRGGBB, False when it is not one"""
        color = CameraCategoriesDialog.hex_color(text)
        if color is None:
            return False
        self._color_value = color
        self._fill_colors()
        return True

    def _ask_custom_color(self) -> None:
        current = self._color_value if self._color_value.startswith("#") else ""
        dot = ft.Icon(ft.Icons.CIRCLE, color=CameraCategoriesDialog.hex_color(current) or ft.Colors.GREY_400)
        field = ft.TextField(label="Colour", hint_text="#RRGGBB", value=current, prefix="#", max_length=7, dense=True,
                             autofocus=True, expand=True)
        dialog = AppDialog(title=ft.Text("Custom colour"),
                           content=ft.Row([dot, field], spacing=8, vertical_alignment=ft.CrossAxisAlignment.CENTER,
                                          width=280))

        def preview(e):
            color = CameraCategoriesDialog.hex_color(field.value)
            if color:
                dot.color = color
                self._refresh_control(dot)

        def close():
            dialog.open = False
            self._refresh_control(dialog)
            self._fill_colors()                  # the dropdown shows the colour in use again
            self._refresh_control(self._color)

        def cancelled(e):
            close()

        def submitted(e):
            if not self.set_custom_color(field.value):
                field.error_text = "a colour as #RRGGBB"
                self._refresh_control(field)
                return
            close()

        field.on_change = preview
        field.on_submit = submitted
        dialog.actions = [ft.TextButton("Cancel", on_click=cancelled), ft.TextButton("Set", on_click=submitted)]
        dialog.actions_alignment = ft.MainAxisAlignment.END
        dialog.on_dismiss = cancelled
        try:
            self.page.show_dialog(dialog)
        except (RuntimeError, AttributeError):
            pass

    def _refresh_control(self, control) -> None:
        try:
            control.update()
        except (RuntimeError, AttributeError):
            pass

    # ---------------------------------------------------------------- done
    def rule(self) -> dict | None:
        """the rule as the fields say, None when a time is not HH:MM or only one of the two is given"""
        start, end = (self._start.value or "").strip(), (self._end.value or "").strip()
        rule = {"enabled": bool(self._enabled.value), "kind": self._kind.value or None,
                "group_id": int(self._group.value) if self._group.value and self._kind.value == CameraAlarmRules.KNOWN_FACE else None,
                "camera_id": int(self._camera.value) if self._camera.value else None,
                "time_start": start or None, "time_end": end or None,
                "days": [day for day, box in self._days.items() if box.value],
                "category": self._category.value or "normal", "color": self._color_value or None}
        return rule if CameraAlarmRules.normalized(rule) is not None else None

    async def _done(self) -> None:
        self.open = False
        self._refresh_control(self)
        if self._on_done is not None:
            await self._on_done(self._result)

    async def _cancel_clicked(self, e) -> None:
        self._result = None
        await self._done()

    async def _save_clicked(self, e) -> None:
        rule = self.rule()
        if rule is None:
            for field in (self._start, self._end):
                field.error_text = "both as HH:MM, or neither"
            self._refresh_control(self._start)
            self._refresh_control(self._end)
            return
        self._result = rule
        await self._done()
