import flet as ft
from ..common.i18n import t

from .app_dialog import AppDialog
from .camera_categories_dialog import CameraCategoriesDialog
from .camera_group_fields import CameraGroupFields
from .color_chooser_dialog import ColorChooserDialog
from ..common.camera_alarm_rules import CameraAlarmRules


class CameraAlarmRuleDialog(AppDialog):
    """#294 one alarm rule of the Alarms dialog, added or changed: what (one or more kinds of event, known or unknown
    faces), who (a group of the known people, only when known face is chosen), where (one or more cameras) and when (a
    time of day, days of the week, Mon-Sun checked by default), and the rule's alarm category and colour on the
    timeline (a colour of the palette, a custom colour via ColorChooserDialog, the colour of the people's group or of
    the category). result(): the rule, None while cancelled"""

    WIDTH = 500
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
        selected_kinds = set(CameraAlarmRules.rule_kinds(rule))
        self._kinds: dict[str, ft.Checkbox] = {
            kind: ft.Checkbox(label=self.KINDS.get(kind, kind), value=kind in selected_kinds,
                              on_change=self._kinds_changed)
            for kind in CameraAlarmRules.KINDS
        }
        self._group = self._dropdown("Who", str(rule["group_id"]) if rule.get("group_id") is not None else self.ANY,
                                     [(self.ANY, "Anyone")] + [(str(g["id"]), g["name"]) for g in groups or []])
        self._show_who()                         # Who only while known_face is selected

        selected_cameras = set(CameraAlarmRules.rule_camera_ids(rule))
        camera_items = [(c["id"], c["name"]) for c in cameras or []]
        known_camera_ids = {cid for cid, _ in camera_items}
        for cid in CameraAlarmRules.rule_camera_ids(rule):
            if cid not in known_camera_ids:
                camera_items.append((cid, f"Camera {cid}"))
        self._cameras: dict[int, ft.Checkbox] = {
            cid: ft.Checkbox(label=name, value=cid in selected_cameras)
            for cid, name in camera_items
        }

        self._start = ft.TextField(label=t("alarms.rule.from"), hint_text="HH:MM", value=rule.get("time_start") or "", width=110,
                                   dense=True, max_length=5)
        self._end = ft.TextField(label=t("alarms.rule.to"), hint_text="HH:MM", value=rule.get("time_end") or "", width=110,
                                 dense=True, max_length=5)
        days = set(rule.get("days") or self.DAYS)          # all weekdays Mon-Sun checked by default
        self._days = {day: ft.Checkbox(label=text, value=day in days) for day, text in self.DAYS.items()}
        self._category = self._dropdown("Category", rule.get("category") or "normal",
                                        [(c, CameraCategoriesDialog.category_text(c))
                                         for c in categories or CameraAlarmRules.CATEGORIES])
        self._category.on_select = self._category_selected
        color = rule.get("color") or self.INHERIT
        if color == CameraAlarmRules.CATEGORY:
            color = self.INHERIT
        self._color_value = color
        self._color = ft.Dropdown(label=t("alarms.colour"), dense=True, expand=True, on_select=self._color_selected)
        self._fill_colors()
        self._enabled = ft.Switch(label=t("alarms.enabled"), value=bool(rule.get("enabled", True)))
        grey = dict(size=12, color=ft.Colors.GREY_500)
        what_box = self._checkbox_grid(list(self._kinds.values()), max_height=150)
        where_controls: list[ft.Control] = [
            ft.Row([ft.Text(t("alarms.rule.where"), **grey, expand=True),
                    ft.TextButton(t("common.any"), on_click=self._clear_cameras)],
                   vertical_alignment=ft.CrossAxisAlignment.CENTER),
        ]
        if self._cameras:
            where_controls.append(self._checkbox_grid(list(self._cameras.values()), max_height=110))
        else:
            where_controls.append(ft.Text(t("alarms.rule.no_cameras"), italic=True, **grey))
        content = ft.Column([
            ft.Row([ft.Text(t("alarms.rule.what"), **grey, expand=True),
                    ft.TextButton(t("common.any"), on_click=self._clear_kinds)],
                   vertical_alignment=ft.CrossAxisAlignment.CENTER),
            what_box,
            self._group,
            *where_controls,
            ft.Text(t("alarms.rule.when"), **grey),
            ft.Row([self._start, self._end], spacing=8),
            ft.Row(list(self._days.values()), wrap=True, spacing=0, run_spacing=0),
            ft.Divider(), self._category, self._color, self._enabled,
        ], spacing=8, tight=True, scroll=ft.ScrollMode.AUTO)
        content = ft.Container(content, width=self.WIDTH, padding=ft.Padding.only(top=8))
        super().__init__(title=ft.Text("Change rule" if rule else "Add rule"), content=content,
                         actions=[ft.TextButton(t("common.cancel"), on_click=self._cancel_clicked),
                                  ft.TextButton(t("common.save"), on_click=self._save_clicked)],
                         actions_alignment=ft.MainAxisAlignment.END, **kwargs)

    @staticmethod
    def _checkbox_grid(boxes: list[ft.Checkbox], max_height: int) -> ft.Container:
        rows = []
        for i in range(0, len(boxes), 2):
            pair = boxes[i:i + 2]
            row_items = [ft.Container(box, expand=True) for box in pair]
            if len(row_items) == 1:
                row_items.append(ft.Container(expand=True))
            rows.append(ft.Row(row_items, spacing=4))
        height = min(max_height, max(40, len(rows) * 34 + 12))
        return ft.Container(
            ft.Column(rows, spacing=0, tight=True, scroll=ft.ScrollMode.AUTO),
            height=height,
            padding=ft.Padding.symmetric(horizontal=6, vertical=4),
            border=ft.Border.all(1, ft.Colors.OUTLINE_VARIANT),
            border_radius=6,
        )

    @staticmethod
    def _dropdown(label: str, value: str, options: list[tuple[str, str]]) -> ft.Dropdown:
        if value not in [key for key, _ in options]:
            options = options + [(value, value)]         # a group gone since
        return ft.Dropdown(label=label, value=value, dense=True,
                           options=[ft.DropdownOption(key=key, text=text) for key, text in options])

    def _known_face_selected(self) -> bool:
        return bool(self._kinds[CameraAlarmRules.KNOWN_FACE].value)

    def _show_who(self) -> None:
        """Who (a group of the known people) only while Known face is selected, else Anyone"""
        known = self._known_face_selected()
        self._group.visible = known
        if not known:
            self._group.value = self.ANY

    def _kinds_changed(self, e) -> None:
        self._show_who()
        self._refresh_control(self._group)

    def _clear_kinds(self, e) -> None:
        for box in self._kinds.values():
            box.value = False
        self._show_who()
        self._refresh()

    def _clear_cameras(self, e) -> None:
        for box in self._cameras.values():
            box.value = False
        self._refresh()

    def _category_selected(self, e) -> None:
        if self._color_value == self.INHERIT:
            self._fill_colors()
            self._refresh_control(self._color)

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
        self._color.options = [ft.DropdownOption(key=self.INHERIT, text=t("alarms.rule.category_colour"),
                                                 leading_icon=ft.Icon(ft.Icons.CIRCLE, color=self._swatch(self.INHERIT))),
                               ft.DropdownOption(key=CameraAlarmRules.GROUP, text=t("alarms.rule.group_colour"),
                                                 leading_icon=ft.Icon(ft.Icons.GROUP))] +             [ft.DropdownOption(key=key, text=text, leading_icon=ft.Icon(ft.Icons.CIRCLE, color=key))
             for key, text in palette.items()] +             [ft.DropdownOption(key=CameraCategoriesDialog.CUSTOM_COLOR, text=t("common.custom_ellipsis"),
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
        self._color.leading_icon = ft.Icon(ft.Icons.CIRCLE, color=self._swatch(self._color_value))
        self._refresh_control(self._color)

    def set_custom_color(self, text: str) -> bool:
        """sets a custom #RRGGBB colour, False when it is not one"""
        color = CameraCategoriesDialog.hex_color(text)
        if color is None:
            return False
        self._color_value = color
        self._fill_colors()
        return True

    def _ask_custom_color(self) -> ColorChooserDialog:
        initial = self._color_value if self._color_value.startswith("#") else self._swatch(self._color_value)

        async def done(color: str | None) -> None:
            if color is not None:
                self.set_custom_color(color)
            else:
                self._fill_colors()
            self._refresh_control(self._color)

        dialog = ColorChooserDialog(initial=initial, on_done=done)
        try:
            self.page.show_dialog(dialog)
        except (RuntimeError, AttributeError):
            pass
        return dialog

    def _refresh_control(self, control) -> None:
        try:
            control.update()
        except (RuntimeError, AttributeError):
            pass

    # ---------------------------------------------------------------- done
    def rule(self) -> dict | None:
        """the rule as the fields say, None when a time is not HH:MM or only one of the two is given"""
        start, end = (self._start.value or "").strip(), (self._end.value or "").strip()
        kinds = [kind for kind, box in self._kinds.items() if box.value]
        camera_ids = [cid for cid, box in self._cameras.items() if box.value]
        rule = {
            "enabled": bool(self._enabled.value),
            "kinds": kinds,
            "group_id": int(self._group.value) if self._group.value and self._known_face_selected() else None,
            "camera_ids": camera_ids,
            "time_start": start or None,
            "time_end": end or None,
            "days": [day for day, box in self._days.items() if box.value],
            "category": self._category.value or "normal",
            "color": self._color_value or None,
        }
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
                field.error_text = t("alarms.rule.time_error")
            self._refresh_control(self._start)
            self._refresh_control(self._end)
            return
        self._result = rule
        await self._done()
