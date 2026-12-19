import asyncio

import flet as ft

from .app_dialog import AppDialog
from .camera_dialog import CameraDialog
from ..common.camera_alarm_rules import CameraAlarmRules


class CameraCategoriesDialog(AppDialog):
    """#287 how urgent each kind of surveillance event is (its category: critical, important, normal, not important) and
    which categories set off an alarm (notify: a notification on the apps of the surveillance users), the surveillance
    app's Alarms. #294 and each kind's colour on the timeline (the colours of the groups of people, plus the kind's own
    colour as "Default"). on_changed: async, after a change (the timeline's colours anew). the companions hear the category too. the changes count for the next events. hub: the Hub's
    get_camera_categories and update_camera_categories. read_only (a user who may look at the surveillance but not
    change it): as they are, nothing to change"""

    WIDTH = 680                         # #294 with the kinds' colour dropdowns
    HEIGHT_SHARE = 0.8                  # of the window's height, at most
    KINDS = {"fire": "Fire and smoke", "person": "People", "face": "Faces", "animal": "Animals", "motion": "Movement",
             **CameraDialog.SOUNDS, "feed_interrupted": "Feed interrupted", "camera_down": "Camera down",
             "camera_disabled": "Camera disabled", "camera_enabled": "Camera enabled"}
    ALARMS = {"notify": "Notify"}       # what an alarm is called, the hub's alarm kinds (only notify so far)
    CUSTOM_COLOR = "custom"             # #294 the colour dropdown's choice that asks for a colour as #RRGGBB

    def __init__(self, hub, read_only: bool = False, on_changed=None, **kwargs):
        self._hub = hub
        self._on_changed = on_changed
        self._read_only = read_only
        self._categories: dict = {}
        self._rules: list[dict] = []           # #294 the priority-ordered alarm rules
        self._groups: list[dict] = []
        self._cameras: list[dict] = []
        self._list = ft.Column(spacing=6, scroll=ft.ScrollMode.AUTO, tight=True,
                               horizontal_alignment=ft.CrossAxisAlignment.STRETCH)
        super().__init__(title=ft.Text("Alarms"), content=ft.Container(self._list, width=self.WIDTH),
                         actions=[ft.TextButton("Close", on_click=self._close_clicked)],
                         actions_alignment=ft.MainAxisAlignment.END, **kwargs)

    def categories(self) -> dict:
        """the hub's answer: {kinds: {kind: category}, alarms: {category: [alarm]}, categories, alarm_kinds}"""
        return self._categories

    def did_mount(self):
        super().did_mount()
        self.page.run_task(self.load)

    async def load(self) -> None:
        categories = await asyncio.to_thread(self._hub.get_camera_categories)
        if categories is None:
            AppDialog.show_error(self, "the hub did not answer")
        self._categories = categories or {"kinds": {}, "alarms": {}, "categories": [], "alarm_kinds": []}
        rules = await asyncio.to_thread(getattr(self._hub, "get_camera_alarm_rules", lambda: None))
        self._rules = list((rules or {}).get("rules") or [])
        self._groups = await asyncio.to_thread(getattr(self._hub, "get_camera_face_groups", lambda: None)) or []
        cameras = await asyncio.to_thread(getattr(self._hub, "get_cameras", lambda: None))
        self._cameras = (cameras[0] if isinstance(cameras, tuple) else cameras) or []
        grey = dict(size=12, color=ft.Colors.GREY_500)
        self._list.controls = self._rule_controls(grey) + \
            [ft.Divider(), ft.Text("How urgent each event is, for the companion and the alarms", **grey)] + \
            [self._kind_row(kind) for kind in self._kinds()] + \
            [ft.Divider(), ft.Text("Alarms of each category", **grey)] + \
            [self._category_row(category) for category in self._categories["categories"]]
        self._list.height = min(len(self._list.controls) * 48, round(self.window_size()[1] * self.HEIGHT_SHARE))
        self._refresh()

    def _kinds(self) -> list[str]:
        """the hub's kinds in KINDS' order, a kind KINDS does not name yet last"""
        kinds = self._categories["kinds"]
        return [kind for kind in self.KINDS if kind in kinds] + sorted(kind for kind in kinds if kind not in self.KINDS)

    @staticmethod
    def category_text(category: str) -> str:
        return category.replace("_", " ").capitalize()

    @staticmethod
    def hex_color(text: str | None) -> str | None:
        """#294 a colour typed as #RRGGBB or RRGGBB, in upper case like the groups' colours, None when it is not one"""
        text = (text or "").strip().upper()
        text = text if text.startswith("#") else "#" + text
        if len(text) == 7 and all(c in "0123456789ABCDEF" for c in text[1:]):
            return text
        return None

    def _refresh_control(self, control) -> None:
        try:
            control.update()
        except (RuntimeError, AttributeError):
            pass

    def _kind_row(self, kind: str) -> ft.Row:
        category = ft.Dropdown(value=self._categories["kinds"][kind], width=200, dense=True, disabled=self._read_only,
                               options=[ft.DropdownOption(key=c, text=self.category_text(c)) for c in self._categories["categories"]])

        async def changed(e):
            await self._run(kinds={kind: category.value})
        category.on_select = changed
        return ft.Row([ft.Text(self.KINDS.get(kind, kind), expand=True), category],   # #294 colours: the rules
                      spacing=8, vertical_alignment=ft.CrossAxisAlignment.CENTER)

    def _category_row(self, category: str) -> ft.Row:
        alarms = self._categories["alarms"].get(category, [])
        switches = {alarm: ft.Switch(label=self.ALARMS.get(alarm, alarm), value=alarm in alarms, disabled=self._read_only)
                    for alarm in self._categories["alarm_kinds"]}

        async def changed(e):
            await self._run(alarms={category: [alarm for alarm, switch in switches.items() if switch.value]})
        for switch in switches.values():
            switch.on_change = changed
        return ft.Row([ft.Text(self.category_text(category), expand=True)] + list(switches.values()),
                      vertical_alignment=ft.CrossAxisAlignment.CENTER)

    async def _run(self, kinds: dict | None = None, alarms: dict | None = None, colors: dict | None = None):
        """a change at the hub, then everything anew: its answer (None: it refused, said in a message box)"""
        done = await asyncio.to_thread(self._hub.update_camera_categories, kinds, alarms, colors)
        await self.load()
        if done and self._on_changed is not None:
            await self._on_changed()
        if not done:
            AppDialog.show_error(self, "the hub refused it")
        return done


    # ---------------------------------------------------------------- #294 the priority-ordered alarm rules
    RULE_KINDS = {"known_face": "Known face", "unknown_face": "Unknown face"}
    NO_RULE_NOTE = "Events not matched by any rule default to red."

    def rules(self) -> list[dict]:
        return [dict(rule) for rule in self._rules]

    def rule_color(self, rule: dict) -> str:
        """the rule's colour as a dot: its own, the category's, or grey for the people's group's colour"""
        color = rule.get("color")
        if color == CameraAlarmRules.GROUP:
            return ft.Colors.GREY_400
        if not color or color == CameraAlarmRules.CATEGORY:
            return CameraAlarmRules.CATEGORY_COLORS.get(rule.get("category"), CameraAlarmRules.DEFAULT_COLOR)
        return color

    def rule_summary(self, rule: dict) -> str:
        """who, what, where and when of the rule"""
        kinds = {**self.KINDS, **self.RULE_KINDS}
        what = kinds.get(rule["kind"], rule["kind"]) if rule.get("kind") else "Any event"
        group = next((g["name"] for g in self._groups if g["id"] == rule.get("group_id")), None)
        who = f"group {group or rule['group_id']}" if rule.get("group_id") is not None else "anyone"
        camera = next((c["name"] for c in self._cameras if c["id"] == rule.get("camera_id")), None)
        where = (camera or f"camera {rule['camera_id']}") if rule.get("camera_id") is not None else "any camera"
        when = f"{rule['time_start']}-{rule['time_end']}" if rule.get("time_start") and rule.get("time_end") else "always"
        if rule.get("days"):
            when += " " + ", ".join(day.capitalize() for day in rule["days"])
        return f"{what} · {who} · {where} · {when}"

    def _rule_controls(self, grey: dict) -> list:
        add = ft.IconButton(ft.Icons.ADD, tooltip="Add rule", on_click=self._add_rule_clicked, disabled=self._read_only)
        controls = [ft.Row([ft.Text("Rules: the first rule that matches an event gives its category and colour",
                                    expand=True, **grey), add], vertical_alignment=ft.CrossAxisAlignment.CENTER)]
        controls += [self._rule_row(index) for index in range(len(self._rules))]
        if not self._rules:
            controls.append(ft.Text("No rules yet", size=12, italic=True, color=ft.Colors.GREY_500))
        controls.append(ft.Row([ft.Container(width=10, height=10, border_radius=5, bgcolor=CameraAlarmRules.DEFAULT_COLOR),
                                ft.Text(self.NO_RULE_NOTE, **grey)], spacing=8))
        return controls

    def _rule_row(self, index: int) -> ft.Row:
        rule = self._rules[index]
        enabled = ft.Checkbox(value=bool(rule.get("enabled", True)), tooltip="Enabled", disabled=self._read_only)

        async def toggled(e, i=index):
            await self._store_rules([dict(r, enabled=bool(enabled.value)) if n == i else r for n, r in enumerate(self._rules)])
        enabled.on_change = toggled
        text_color = None if rule.get("enabled", True) else ft.Colors.GREY_600
        return ft.Row([
            enabled,
            ft.Container(width=12, height=12, border_radius=6, bgcolor=self.rule_color(rule), tooltip="Colour"),
            ft.Column([ft.Text(self.rule_summary(rule), size=13, color=text_color, max_lines=2),
                       ft.Text(self.category_text(rule.get("category") or "normal"), size=11, color=ft.Colors.GREY_500)],
                      spacing=0, expand=True),
            ft.IconButton(ft.Icons.ARROW_UPWARD, tooltip="Move up", icon_size=18, disabled=self._read_only or index == 0,
                          on_click=lambda e, i=index: self.page.run_task(self.move_rule, i, -1)),
            ft.IconButton(ft.Icons.ARROW_DOWNWARD, tooltip="Move down", icon_size=18,
                          disabled=self._read_only or index == len(self._rules) - 1,
                          on_click=lambda e, i=index: self.page.run_task(self.move_rule, i, 1)),
            ft.IconButton(ft.Icons.EDIT, tooltip="Edit", icon_size=18, disabled=self._read_only,
                          on_click=lambda e, i=index: self._edit_rule(i)),
            ft.IconButton(ft.Icons.DELETE_OUTLINE, tooltip="Delete", icon_size=18, disabled=self._read_only,
                          on_click=lambda e, i=index: self.page.run_task(self.delete_rule, i)),
        ], spacing=2, vertical_alignment=ft.CrossAxisAlignment.CENTER)

    async def _store_rules(self, rules: list[dict]) -> bool:
        """the rules at the hub, then everything anew"""
        done = await asyncio.to_thread(self._hub.update_camera_alarm_rules, rules)
        await self.load()
        if done and self._on_changed is not None:
            await self._on_changed()
        if not done:
            AppDialog.show_error(self, "the hub refused it")
        return bool(done)

    async def move_rule(self, index: int, step: int) -> bool:
        target = index + step
        if not 0 <= index < len(self._rules) or not 0 <= target < len(self._rules):
            return False
        rules = self.rules()
        rules[index], rules[target] = rules[target], rules[index]
        return await self._store_rules(rules)

    async def delete_rule(self, index: int) -> bool:
        return await self._store_rules([r for n, r in enumerate(self._rules) if n != index])

    async def save_rule(self, rule: dict, index: int | None = None) -> bool:
        """a new rule at the end, or the rule at index changed"""
        rules = self.rules()
        if index is None:
            rules.append(rule)
        else:
            rules[index] = rule
        return await self._store_rules(rules)

    def _add_rule_clicked(self, e) -> None:
        self._edit_rule(None)

    def _edit_rule(self, index: int | None) -> None:
        from .camera_alarm_rule_dialog import CameraAlarmRuleDialog

        async def done(rule):
            if rule is not None:
                await self.save_rule(rule, index)
        dialog = CameraAlarmRuleDialog(self._rules[index] if index is not None else None, self._groups, self._cameras,
                                       self._categories.get("categories"), on_done=done)
        try:
            self.page.show_dialog(dialog)
        except (RuntimeError, AttributeError):
            pass

    def _close_clicked(self, e) -> None:
        self.open = False
        self._refresh()
