import asyncio
from pathlib import Path

import flet as ft
from rueckgrat_client.common.i18n import t

from .app_dialog import AppDialog
from .camera_dialog import CameraDialog
from .color_chooser_dialog import ColorChooserDialog
from ..common.camera_alarm_rules import CameraAlarmRules
from ..common.alarm_situation import AlarmSituation
from ..utils.camera_alarm_controller import CameraAlarmController


class CameraCategoriesDialog(AppDialog):
    """#287/#294 the surveillance app's Alarms dialog: the priority-ordered alarm rules (which decide each event's
    urgency category and colour on the timeline) and which categories trigger alarms (notify: a notification on the
    apps of the surveillance users). on_changed: async, after a change (the timeline's colours anew). read_only (a
    user who may look at the surveillance but not change it): as they are, nothing to change"""

    WIDTH = 680
    HEIGHT_SHARE = 0.8                  # of the window's height, at most
    KINDS = {"fire": "Fire and smoke", "person": "People", "face": "Faces", "animal": "Animals", "motion": "Movement",
             **CameraDialog.SOUNDS, "feed_interrupted": "Feed interrupted", "camera_down": "Camera down",
             "camera_disabled": "Camera disabled", "camera_enabled": "Camera enabled"}
    ALARMS = {"notify": "Notify"}       # what an alarm is called, the hub's alarm kinds (only notify so far)
    CUSTOM_COLOR = "custom"             # #294 the colour dropdown's choice that opens ColorChooserDialog
    FLASH_COLORS = {
        "#EF5350": "Red",
        "#FFA726": "Amber",
        "#FFEE58": "Yellow",
        "#66BB6A": "Green",
        "#42A5F5": "Blue",
        "#AB47BC": "Purple",
        "#FFFFFF": "White",
    }

    def __init__(self, hub, read_only: bool = False, on_changed=None, **kwargs):
        self._hub = hub
        self._on_changed = on_changed
        self._read_only = read_only
        self._categories: dict = {}
        self._rules: list[dict] = []           # #294 the priority-ordered alarm rules
        self._groups: list[dict] = []
        self._cameras: list[dict] = []
        # #310 alarm situations, available scripts and warning clips
        self._situations: list[dict] = []
        self._active_situation_id: int | None = None
        self._selected_situation_id: int | None = None
        self._scripts: list[str] = []
        self._warning_clips: list[str] = []
        self._list = ft.Column(spacing=6, scroll=ft.ScrollMode.AUTO, tight=True,
                               horizontal_alignment=ft.CrossAxisAlignment.STRETCH)   # every section, for the tests
        # #310 one tab each for the alarm situation settings and the rules. everything below the top tab bar scrolls
        # as one area, so a small window can reach all of it
        self._situations_tab = self._tab_column()
        self._rules_tab = self._tab_column()
        # the Situation selector (dropdown, add, rename, delete) stays above the scroll area: it picks the situation
        # whose settings scroll below it, inside a framed group
        self._situation_header = ft.Column(spacing=0, horizontal_alignment=ft.CrossAxisAlignment.STRETCH)
        self._situation_divider = ft.Divider()
        self._situation_group = ft.Container(
            self._situations_tab, expand=True, padding=ft.Padding.symmetric(horizontal=12, vertical=8),
            border=ft.Border.all(1, ft.Colors.OUTLINE_VARIANT), border_radius=10,
            bgcolor=ft.Colors.with_opacity(0.04, ft.Colors.ON_SURFACE))
        self._situations_page = ft.Column(
            [self._situation_header, self._situation_divider, self._situation_group], spacing=6, expand=True,
            horizontal_alignment=ft.CrossAxisAlignment.STRETCH)
        self._tabs = ft.Tabs(
            length=2, selected_index=0, expand=True,
            content=ft.Column(expand=True, controls=[
                ft.TabBar(tabs=[ft.Tab(label=t("alarms.tab_rules")), ft.Tab(label=t("alarms.tab_settings"))]),
                ft.TabBarView(expand=True, controls=[
                    ft.Container(self._rules_tab, padding=ft.Padding.only(top=8)),
                    ft.Container(self._situations_page, padding=ft.Padding.only(top=16)),   # room for the Situation label above its border
                ]),
            ]),
        )
        # #310 the shown category's actions, under the category tab bar (no TabBarView: it needs a fixed height)
        self._category_pages: list[ft.Control] = []
        self._category_page_holder = ft.Column(spacing=0, horizontal_alignment=ft.CrossAxisAlignment.STRETCH)
        self._category_widgets: dict[str, dict] = {}   # #310 the action editors of each category, for Test and Browse
        self._flash_colors: dict[str, str] = {}
        # #310 one tab per category inside the alarm situation settings, kept across reloads
        self._category_tabs: ft.Tabs | None = None
        self._category_tab_index = 0
        self._test_buttons: dict[str, ft.OutlinedButton] = {}   # #310 each category's Test / Stop button
        self._file_picker: ft.FilePicker | None = None
        # #310 the situation whose editors are shown, and what the hub has stored for it (saved on change)
        self._control_fields: dict[str, ft.TextField] = {}
        self._editing_situation_id: int | None = None
        self._saved_controls: dict = {}
        self._saved_categories: dict = {}
        super().__init__(title=ft.Text(t("alarms.title")), content=ft.Container(self._tabs, width=self.WIDTH),
                         actions=[ft.TextButton(t("common.close"), on_click=self._close_clicked)],
                         actions_alignment=ft.MainAxisAlignment.END, **kwargs)

    @staticmethod
    def _tab_column() -> ft.Column:
        return ft.Column(spacing=6, scroll=ft.ScrollMode.AUTO, expand=True,
                         horizontal_alignment=ft.CrossAxisAlignment.STRETCH)

    def _fit_window(self) -> None:
        """as wide as AppDialog fits it, as high as HEIGHT_SHARE of the window: follows the window while it is open"""
        super()._fit_window()
        height = round(self.window_size()[1] * self.HEIGHT_SHARE)
        self._tabs.height = height
        self._list.height = height

    def categories(self) -> dict:
        """the hub's answer: {kinds: {kind: category}, alarms: {category: [alarm]}, categories, alarm_kinds}"""
        return self._categories

    def did_mount(self):
        super().did_mount()
        CameraAlarmController.register_state_listener(self._alarm_state_changed)
        self.page.run_task(self.load)

    def will_unmount(self):
        CameraAlarmController.unregister_state_listener(self._alarm_state_changed)
        super().will_unmount()

    async def load(self) -> None:
        categories = await asyncio.to_thread(self._hub.get_camera_categories)
        if categories is None:
            AppDialog.show_error(self, t("common.hub_no_answer"))
        self._categories = categories or {"kinds": {}, "alarms": {}, "categories": [], "alarm_kinds": []}
        rules = await asyncio.to_thread(getattr(self._hub, "get_camera_alarm_rules", lambda: None))
        self._rules = list((rules or {}).get("rules") or [])
        self._groups = await asyncio.to_thread(getattr(self._hub, "get_camera_face_groups", lambda: None)) or []
        cameras = await asyncio.to_thread(getattr(self._hub, "get_cameras", lambda: None))
        self._cameras = (cameras[0] if isinstance(cameras, tuple) else cameras) or []
        grey = dict(size=12, color=ft.Colors.GREY_500)
        sit_data = await asyncio.to_thread(getattr(self._hub, "get_camera_alarm_situations", lambda: None))
        status_data = await asyncio.to_thread(getattr(self._hub, "get_camera_alarm_status", lambda: None))
        if isinstance(sit_data, dict):
            self._situations = list(sit_data.get("situations") or [])
            self._active_situation_id = sit_data.get("active_id")
            if self._selected_situation_id is None or not any(s.get("id") == self._selected_situation_id for s in self._situations):
                self._selected_situation_id = self._active_situation_id or (self._situations[0]["id"] if self._situations else None)
        else:
            self._situations = []
        if isinstance(status_data, dict):
            self._scripts = list(status_data.get("scripts") or [])
            self._warning_clips = list(status_data.get("warning_clips") or [])
        if self._category_tabs is not None:      # the category tab shown stays shown after a reload
            self._category_tab_index = self._category_tabs.selected_index
        self._category_tabs = None
        rules = self._rule_controls(grey)
        header = []
        if self._situations:
            situations, categories = self._situation_controls(grey)
            header, situations = situations[:1], situations[1:]      # the Situation selector sits above the scroll area
            situations = situations + [ft.Divider()] + categories
            categories = []
        else:
            self._category_widgets = {}
            situations = [ft.Text(t("alarms.no_situations"), **grey)]
            categories = [ft.Text(t("alarms.categories_title"), **grey)] + \
                [self._category_row(category) for category in self._categories["categories"]]
        self._situation_header.controls = header
        self._situation_header.visible = self._situation_divider.visible = bool(header)
        self._rules_tab.controls = rules
        # without alarm situations (an older hub) the fallback notify switches of each category stay reachable here
        self._situations_tab.controls = situations + ([ft.Divider()] + categories if not self._situations else [])
        self._list.controls = rules + categories + header + situations
        self.fit_window()                # the height of the window it is shown in, and shown anew

    @staticmethod
    def category_text(category: str) -> str:
        return category.replace("_", " ").capitalize()

    @staticmethod
    def hex_color(text: str | None) -> str | None:
        """#294 a colour as #RRGGBB or RRGGBB, in upper case like the groups' colours, None when it is not one"""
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
            AppDialog.show_error(self, t("common.hub_refused"))
        return done

    # ---------------------------------------------------------------- #294 the priority-ordered alarm rules
    RULE_KINDS = {"known_face": "Known face", "unknown_face": "Unknown face"}
    NO_RULE_NOTE = "Events not matched by any rule default to critical (red)."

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
        kinds_map = {**self.KINDS, **self.RULE_KINDS}
        rule_kinds = CameraAlarmRules.rule_kinds(rule)
        what = ", ".join(kinds_map.get(k, k) for k in rule_kinds) if rule_kinds else "Any event"
        group = next((g["name"] for g in self._groups if g["id"] == rule.get("group_id")), None)
        who = f"group {group or rule['group_id']}" if rule.get("group_id") is not None else "anyone"
        cam_names = {c["id"]: c["name"] for c in self._cameras}
        rule_cameras = CameraAlarmRules.rule_camera_ids(rule)
        where = ", ".join(cam_names.get(cid, f"camera {cid}") for cid in rule_cameras) if rule_cameras else "any camera"
        when = f"{rule['time_start']}-{rule['time_end']}" if rule.get("time_start") and rule.get("time_end") else "always"
        days = rule.get("days") or []
        if days and len(days) < len(CameraAlarmRules.DAYS):
            when += " " + ", ".join(day.capitalize() for day in days)
        return f"{what} · {who} · {where} · {when}"

    def _rule_controls(self, grey: dict) -> list:
        add = ft.IconButton(ft.Icons.ADD, tooltip=t("alarms.add_rule"), on_click=self._add_rule_clicked, disabled=self._read_only)
        controls = [ft.Row([ft.Text(t("alarms.rules_hint"),
                                    expand=True, **grey), add], vertical_alignment=ft.CrossAxisAlignment.CENTER)]
        controls += [self._rule_row(index) for index in range(len(self._rules))]
        if not self._rules:
            controls.append(ft.Text(t("alarms.no_rules"), size=12, italic=True, color=ft.Colors.GREY_500))
        controls.append(ft.Row([ft.Container(width=10, height=10, border_radius=5, bgcolor=CameraAlarmRules.DEFAULT_COLOR),
                                ft.Text(self.NO_RULE_NOTE, **grey)], spacing=8))
        return controls

    def _rule_row(self, index: int) -> ft.Row:
        rule = self._rules[index]
        enabled = ft.Checkbox(value=bool(rule.get("enabled", True)), tooltip=t("alarms.enabled"), disabled=self._read_only)

        async def toggled(e, i=index):
            await self._store_rules([dict(r, enabled=bool(enabled.value)) if n == i else r for n, r in enumerate(self._rules)])
        enabled.on_change = toggled
        text_color = None if rule.get("enabled", True) else ft.Colors.GREY_600
        return ft.Row([
            enabled,
            ft.Container(width=12, height=12, border_radius=6, bgcolor=self.rule_color(rule), tooltip=t("alarms.colour")),
            ft.Column([ft.Text(self.rule_summary(rule), size=13, color=text_color, max_lines=2),
                       ft.Text(self.category_text(rule.get("category") or "normal"), size=11, color=ft.Colors.GREY_500)],
                      spacing=0, expand=True),
            ft.IconButton(ft.Icons.ARROW_UPWARD, tooltip=t("alarms.move_up"), icon_size=18, disabled=self._read_only or index == 0,
                          on_click=lambda e, i=index: self.page.run_task(self.move_rule, i, -1)),
            ft.IconButton(ft.Icons.ARROW_DOWNWARD, tooltip=t("alarms.move_down"), icon_size=18,
                          disabled=self._read_only or index == len(self._rules) - 1,
                          on_click=lambda e, i=index: self.page.run_task(self.move_rule, i, 1)),
            ft.IconButton(ft.Icons.EDIT, tooltip=t("common.edit"), icon_size=18, disabled=self._read_only,
                          on_click=lambda e, i=index: self._edit_rule(i)),
            ft.IconButton(ft.Icons.DELETE_OUTLINE, tooltip=t("common.delete"), icon_size=18, disabled=self._read_only,
                          on_click=lambda e, i=index: self._confirm_delete_rule(i)),
        ], spacing=2, vertical_alignment=ft.CrossAxisAlignment.CENTER)

    def _confirm_delete_rule(self, index: int) -> AppDialog | None:
        """asks before a rule is deleted (Cancel, red Delete), deletes it only on Delete"""
        if not 0 <= index < len(self._rules):
            return None
        summary = self.rule_summary(self._rules[index])

        async def delete(e):
            dialog.open = False
            self._refresh_control(dialog)
            await self.delete_rule(index)

        def cancel(e):
            dialog.open = False
            self._refresh_control(dialog)

        dialog = AppDialog(
            title=ft.Text(t("alarms.delete_rule")),
            content=ft.Text(t("alarms.delete_rule_confirm", summary=summary), no_wrap=False),
            actions=[ft.TextButton(t("common.cancel"), on_click=cancel),
                     ft.TextButton(t("common.delete"), on_click=delete, style=ft.ButtonStyle(color=ft.Colors.RED_400))],
            actions_alignment=ft.MainAxisAlignment.END,
        )
        try:
            self.page.show_dialog(dialog)
        except (RuntimeError, AttributeError):
            pass
        return dialog

    async def _store_rules(self, rules: list[dict]) -> bool:
        """the rules at the hub, then everything anew"""
        done = await asyncio.to_thread(self._hub.update_camera_alarm_rules, rules)
        await self.load()
        if done and self._on_changed is not None:
            await self._on_changed()
        if not done:
            AppDialog.show_error(self, t("common.hub_refused"))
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

    # ---------------------------------------------------------------- #310 alarm situations & actions
    # all six value fields the same width, wide enough for the longest label "Known-person delay (s)" on one line
    CONTROL_FIELD_WIDTH = 210
    CONTROL_NOTES = {
        "persistence_seconds": "A detection starts the alarm only once detections of its category on the same camera "
                               "have kept coming for this many seconds. 0: no wait.",
        "persistence_count": "How many detections of its category on the same camera are needed before the alarm "
                             "starts. 1: the first one.",
        "escalation_delay_seconds": "Two-stage escalation: after the alarm starts, the clients first show a pre-alarm "
                                    "for this many seconds before the alarm's actions run. 0: at once.",
        "known_person_delay_seconds": "When a known person is seen, the alarm is not suppressed but held back for this "
                                      "many seconds (or the pre-alarm delay, if longer), to mark safe or whitelist.",
        "camera_cooldown_seconds": "After an alarm on a camera, further detections on that camera start no new alarm "
                                   "for this many seconds.",
        "snooze_minutes": "How many minutes \"We're safe / False alarm / Snooze\" stops alarms.",
    }

    def situations(self) -> list[dict]:
        return [dict(s) for s in self._situations]

    def _selected_situation(self) -> dict | None:
        return next((s for s in self._situations if s.get("id") == self._selected_situation_id), None)

    def _situation_controls(self, grey: dict) -> list:
        selected = self._selected_situation()
        if selected is None:
            return [], []
        sid = selected["id"]
        dropdown = ft.Dropdown(
            label=t("alarms.situation"),
            value=str(sid),
            width=self.CONTROL_FIELD_WIDTH,
            options=[
                ft.dropdown.Option(
                    str(s["id"]),
                    f"{s['name']} (active)" if s["id"] == self._active_situation_id else s["name"],
                )
                for s in self._situations
            ],
            on_select=self._situation_selected,
        )
        add_btn = ft.IconButton(ft.Icons.ADD, tooltip=t("alarms.add_situation"), disabled=self._read_only,
                                on_click=lambda e: self._prompt_situation_name(create=True))
        rename_btn = ft.IconButton(ft.Icons.EDIT, tooltip=t("alarms.rename_situation"), disabled=self._read_only,
                                   on_click=lambda e: self._prompt_situation_name(create=False))
        delete_btn = ft.IconButton(
            ft.Icons.DELETE_OUTLINE, tooltip=t("alarms.delete_situation"),
            disabled=self._read_only or len(self._situations) <= 1,
            on_click=self._confirm_delete_situation,
        )

        controls = [
            ft.Row([dropdown, add_btn, rename_btn, delete_btn],
                   wrap=True, vertical_alignment=ft.CrossAxisAlignment.CENTER),
        ]

        # False-alarm & escalation controls
        ctrl = AlarmSituation.normalize_controls(selected.get("controls"))
        f_persist_s = ft.TextField(label=t("alarms.persistence"), value=str(ctrl["persistence_seconds"]), width=self.CONTROL_FIELD_WIDTH, disabled=self._read_only)
        f_persist_n = ft.TextField(label=t("alarms.confirm_count"), value=str(ctrl["persistence_count"]), width=self.CONTROL_FIELD_WIDTH, disabled=self._read_only)
        f_escalate = ft.TextField(label=t("alarms.pre_alarm_delay"), value=str(ctrl["escalation_delay_seconds"]), width=self.CONTROL_FIELD_WIDTH, disabled=self._read_only)
        f_known = ft.TextField(label=t("alarms.known_person_delay"), value=str(ctrl["known_person_delay_seconds"]), width=self.CONTROL_FIELD_WIDTH, disabled=self._read_only)
        f_cooldown = ft.TextField(label=t("alarms.camera_cooldown"), value=str(ctrl["camera_cooldown_seconds"]), width=self.CONTROL_FIELD_WIDTH, disabled=self._read_only)
        f_snooze = ft.TextField(label=t("alarms.snooze_min"), value=str(ctrl["snooze_minutes"]), width=self.CONTROL_FIELD_WIDTH, disabled=self._read_only)
        for field, explanation in (
            (f_persist_s, self.CONTROL_NOTES["persistence_seconds"]),
            (f_persist_n, self.CONTROL_NOTES["persistence_count"]),
            (f_escalate, self.CONTROL_NOTES["escalation_delay_seconds"]),
            (f_known, self.CONTROL_NOTES["known_person_delay_seconds"]),
            (f_cooldown, self.CONTROL_NOTES["camera_cooldown_seconds"]),
            (f_snooze, self.CONTROL_NOTES["snooze_minutes"]),
        ):
            controls.append(ft.Row([field, ft.Text(explanation, expand=True, size=12, color=ft.Colors.GREY_500)],
                                   spacing=12, vertical_alignment=ft.CrossAxisAlignment.CENTER,
                                   margin=ft.Margin.symmetric(vertical=4)))

        # Per-category action editors
        cats = AlarmSituation.normalize_categories(selected.get("categories"))
        cat_widgets: dict[str, dict] = {}
        sound_options = [ft.dropdown.Option(k, v) for k, v in AlarmSituation.SOUND_LABELS.items()]
        clip_options = [ft.dropdown.Option("", t("common.none"))] + [ft.dropdown.Option(c, c) for c in self._warning_clips]
        script_options = [ft.dropdown.Option("", t("common.none"))] + [ft.dropdown.Option(s, s) for s in self._scripts]

        category_controls = [ft.Text("Actions per category of the situation " + str(selected["name"]), **grey),
                             ft.Text(self.FILES_NOTE, **grey)]
        self._category_widgets = {}
        self._flash_colors = {}
        self._test_buttons = {}
        category_tabs = []
        for cat in AlarmSituation.CATEGORIES:
            cfg = cats[cat]
            cur_clip = cfg.get("warning_clip") or ""
            cur_script = cfg.get("script") or ""
            c_opts = clip_options if any(o.key == cur_clip for o in clip_options) else clip_options + [ft.dropdown.Option(cur_clip, cur_clip)]
            s_opts = script_options if any(o.key == cur_script for o in script_options) else script_options + [ft.dropdown.Option(cur_script, cur_script)]

            w = {
                "notify": ft.Checkbox(value=bool(cfg["notify"]), disabled=self._read_only),
                "sound": ft.Dropdown(label=t("alarms.sound"), value=cfg["sound"], options=sound_options, width=self.CONTROL_FIELD_WIDTH, disabled=self._read_only),
                "sound_volume": ft.Slider(min=0.0, max=1.0, divisions=10, value=float(cfg["sound_volume"]),
                                          width=self.CONTROL_FIELD_WIDTH - 16,
                                          label="{value}", disabled=self._read_only),
                "sound_loop": ft.Checkbox(value=bool(cfg["sound_loop"]), disabled=self._read_only),
                "flash_overlay": ft.Checkbox(value=bool(cfg["flash_overlay"]), disabled=self._read_only),
                "flash_color": ft.Dropdown(label=t("alarms.border_colour"), width=self.CONTROL_FIELD_WIDTH, disabled=self._read_only),
                "bring_to_front": ft.Checkbox(value=bool(cfg["bring_to_front"]), disabled=self._read_only),
                "auto_switch_camera": ft.Checkbox(value=bool(cfg["auto_switch_camera"]), disabled=self._read_only),
                "tts_announcement": ft.Checkbox(value=bool(cfg["tts_announcement"]), disabled=self._read_only),
                "camera_spotlight": ft.Checkbox(value=bool(cfg["camera_spotlight"]), disabled=self._read_only),
                "camera_siren": ft.Checkbox(value=bool(cfg["camera_siren"]), disabled=self._read_only),
                "warning_clip": ft.Dropdown(label=t("alarms.warning_clip"), value=cur_clip, options=c_opts, width=self.CONTROL_FIELD_WIDTH, disabled=self._read_only),
                "script": ft.Dropdown(label=t("alarms.script"), value=cur_script, options=s_opts, width=self.CONTROL_FIELD_WIDTH, disabled=self._read_only),
            }
            cat_widgets[cat] = w
            self._category_widgets[cat] = w
            self._flash_colors[cat] = AlarmSituation.normalize_flash_color(cfg.get("flash_color"))
            self._fill_flash_colors(cat)
            self._test_buttons[cat] = ft.OutlinedButton(t("common.test"), icon=ft.Icons.PLAY_ARROW, tooltip=self.TEST_TOOLTIP,
                                                       on_click=lambda e, c=cat: self.test_button_clicked(c))
            category_tabs.append(ft.Container(
                padding=ft.Padding.only(top=8),
                content=ft.Column([
                    ft.Row([self._test_buttons[cat]], alignment=ft.MainAxisAlignment.END),
                    self._action_row(self._outlined_action("Notify", w["notify"]), self.ACTION_NOTES["notify"]),
                    self._action_row(w["sound"], self.ACTION_NOTES["sound"]),
                    self._action_row(self._outlined_action("Volume", w["sound_volume"]), self.ACTION_NOTES["sound_volume"]),
                    self._action_row(self._outlined_action("Loop sound", w["sound_loop"]), self.ACTION_NOTES["sound_loop"]),
                    self._action_row(self._outlined_action("Flash border", w["flash_overlay"]), self.ACTION_NOTES["flash_overlay"]),
                    self._action_row(w["flash_color"], self.ACTION_NOTES["flash_color"]),
                    self._action_row(self._outlined_action("Bring to front", w["bring_to_front"]), self.ACTION_NOTES["bring_to_front"]),
                    self._action_row(self._outlined_action("Auto-switch camera", w["auto_switch_camera"]), self.ACTION_NOTES["auto_switch_camera"]),
                    self._action_row(self._outlined_action("Spoken TTS", w["tts_announcement"]), self.ACTION_NOTES["tts_announcement"]),
                    self._action_row(self._outlined_action("Camera spotlight", w["camera_spotlight"]), self.ACTION_NOTES["camera_spotlight"]),
                    self._action_row(self._outlined_action("Camera siren", w["camera_siren"]), self.ACTION_NOTES["camera_siren"]),
                    self._action_row(w["warning_clip"], self.ACTION_NOTES["warning_clip"], self._browse_button("clip", cat)),
                    self._action_row(w["script"], self.ACTION_NOTES["script"], self._browse_button("script", cat)),
                ], spacing=0, horizontal_alignment=ft.CrossAxisAlignment.STRETCH),
            ))
        # the category tabs scroll with the whole tab: the selected category's actions sit under the tab bar and
        # take their own height, instead of a TabBarView that needs a fixed height and scrolls on its own
        self._category_tab_index = min(self._category_tab_index, len(category_tabs) - 1)
        self._category_pages = category_tabs
        self._category_page_holder.controls = [category_tabs[self._category_tab_index]]
        self._category_tabs = ft.Tabs(
            length=len(category_tabs), selected_index=self._category_tab_index,
            on_change=self._category_tab_changed,
            content=ft.Column(spacing=0, horizontal_alignment=ft.CrossAxisAlignment.STRETCH, controls=[
                ft.TabBar(secondary=True, tabs=[ft.Tab(label=self.category_text(cat))
                                                for cat in AlarmSituation.CATEGORIES]),
                self._category_page_holder,
            ]),
        )
        category_controls.append(self._category_tabs)
        self._show_test_buttons()

        # #310 no Save button: every change of the situation is saved on its own (save_situation)
        self._control_fields = {
            "persistence_seconds": f_persist_s, "persistence_count": f_persist_n,
            "escalation_delay_seconds": f_escalate, "known_person_delay_seconds": f_known,
            "camera_cooldown_seconds": f_cooldown, "snooze_minutes": f_snooze,
        }
        self._editing_situation_id = sid
        self._saved_controls = dict(ctrl)
        self._saved_categories = {cat: dict(c) for cat, c in cats.items()}
        if not self._read_only:
            for key, field in self._control_fields.items():
                field.on_blur = lambda e, k=key: self.page.run_task(self._control_field_done, k)
                field.on_submit = lambda e, k=key: self.page.run_task(self._control_field_done, k)
            for cat, w in cat_widgets.items():
                for key in ("notify", "sound_loop", "flash_overlay", "bring_to_front", "auto_switch_camera",
                            "tts_announcement", "camera_spotlight", "camera_siren"):
                    w[key].on_change = self._setting_changed
                for key in ("sound", "warning_clip", "script"):
                    w[key].on_select = self._setting_changed
                w["flash_color"].on_select = lambda e, c=cat: self._flash_color_selected(c, e)
                w["sound_volume"].on_change_end = self._setting_changed
        return controls, category_controls

    def _category_tab_changed(self, e) -> None:
        """shows the selected category's actions under the category tab bar"""
        if self._category_tabs is None or not self._category_pages:
            return
        self._category_tab_index = self._category_tabs.selected_index
        self._category_page_holder.controls = [self._category_pages[self._category_tab_index]]
        self._refresh_control(self._category_page_holder)

    # ---------------------------------------------------------------- #310 saving a situation on change
    CONTROL_LIMITS = {
        "persistence_seconds": (0.0, 300.0, False),
        "persistence_count": (1, 20, True),
        "escalation_delay_seconds": (0.0, 300.0, False),
        "known_person_delay_seconds": (0.0, 600.0, False),
        "camera_cooldown_seconds": (0.0, 3600.0, False),
        "snooze_minutes": (1, 1440, True),
    }

    @classmethod
    def _parsed_control(cls, key: str, text) -> float | int | None:
        """the number a control field holds, None when it is not a valid value (empty, "3.", out of range)"""
        low, high, whole = cls.CONTROL_LIMITS[key]
        try:
            value = float(str(text).strip())
        except (TypeError, ValueError):
            return None
        if value != value or value < low or value > high:
            return None
        if whole:
            return int(value) if value == int(value) else None
        return value

    def _setting_changed(self, e=None) -> None:
        if self.page is not None:
            self.page.run_task(self.save_situation)

    async def _control_field_done(self, key: str) -> None:
        """a control field finished editing (left or Enter): saved when valid, else back to its saved value"""
        field = self._control_fields.get(key)
        if field is None:
            return
        if self._parsed_control(key, field.value) is None:
            field.value = str(self._saved_controls.get(key, ""))
            self._refresh_control(field)
            return
        await self.save_situation()

    def _situation_values(self) -> tuple[dict, dict]:
        """the escalation controls and all categories' actions as the editors show them now. a control field that is
        not a valid number (being typed) keeps its saved value"""
        controls = dict(self._saved_controls)
        for key, field in self._control_fields.items():
            value = self._parsed_control(key, field.value)
            if value is not None:
                controls[key] = value
        cats = {
            cat: {
                "notify": bool(w["notify"].value),
                "sound": w["sound"].value or "",
                "sound_volume": float(w["sound_volume"].value),
                "sound_loop": bool(w["sound_loop"].value),
                "flash_overlay": bool(w["flash_overlay"].value),
                "flash_color": self._category_flash_color(cat),
                "bring_to_front": bool(w["bring_to_front"].value),
                "auto_switch_camera": bool(w["auto_switch_camera"].value),
                "tts_announcement": bool(w["tts_announcement"].value),
                "camera_spotlight": bool(w["camera_spotlight"].value),
                "camera_siren": bool(w["camera_siren"].value),
                "warning_clip": w["warning_clip"].value or "",
                "script": w["script"].value or "",
            }
            for cat, w in self._category_widgets.items()
        }
        return controls, cats or {cat: dict(c) for cat, c in self._saved_categories.items()}

    async def save_situation(self) -> bool:
        """#310 stores the edited situation (the one its editors belong to) with all its escalation controls and all
        categories' actions, without reloading the dialog: focus, typed text and the selected tabs stay. nothing is
        sent when nothing changed"""
        if self._read_only or self._editing_situation_id is None or not self._control_fields:
            return False
        controls, cats = self._situation_values()
        if controls == self._saved_controls and cats == self._saved_categories:
            return True
        updated = await asyncio.to_thread(
            self._hub.update_camera_alarm_situation, self._editing_situation_id, controls=controls, categories=cats)
        if not updated:
            AppDialog.show_error(self, t("common.hub_refused"))
            return False
        self._saved_controls = dict(controls)
        self._saved_categories = {cat: dict(c) for cat, c in cats.items()}
        if self._on_changed is not None:
            await self._on_changed()
        return True

    async def save_pending(self) -> bool:
        """saves the edited situation before it is left (another situation selected, the dialog closed)"""
        if self._read_only:
            return False
        for key, field in self._control_fields.items():
            if self._parsed_control(key, field.value) is None:
                field.value = str(self._saved_controls.get(key, ""))
        return await self.save_situation()

    # ---------------------------------------------------------------- #320 category actions: key, value, description
    # same layout as the situation settings above: the key is the label on the border of the value field,
    # all value fields have the same width, and the grey description sits to the right
    ACTION_FIELD_HEIGHT = 56
    ACTION_NOTES = {
        "notify": "Shows a notification for an alarm of this category.",
        "sound": "The sound this app plays during an alarm of this category.",
        "sound_volume": "The volume of that sound.",
        "sound_loop": "Repeats the sound until the alarm is stopped.",
        "flash_overlay": "Flashes a coloured border around the app during the alarm.",
        "flash_color": "The colour of the flashing border around the app.",
        "bring_to_front": "Brings the app window to the front when the alarm starts.",
        "auto_switch_camera": "Switches the view to the camera that triggered the alarm.",
        "tts_announcement": "Speaks an announcement of the alarm.",
        "camera_spotlight": "Turns on the spotlight of the camera that triggered a real alarm. "
                            + "The camera spotlight is not run during the test.",
        "camera_siren": "Sounds the siren of the camera that triggered a real alarm. "
                        + "The camera siren is not run during the test.",
        "warning_clip": "Audio played by the hub on the camera's speaker. Browse uploads a clip from this computer to the hub.",
        "script": "A Python or shell script the hub runs during a real alarm. The script is not run during the test. "
                  "Browse uploads a script from this computer to the hub.",
    }

    def _outlined_action(self, label: str, control: ft.Control) -> ft.Stack:
        """a check box or slider in an outlined field of the same width as the text fields, with its key as the
        label on the border"""
        box = ft.Container(
            content=control,
            width=self.CONTROL_FIELD_WIDTH,
            height=self.ACTION_FIELD_HEIGHT,
            alignment=ft.Alignment.CENTER_LEFT,
            padding=ft.Padding.only(left=8),
            border=ft.Border.all(1, ft.Colors.OUTLINE),
            border_radius=4,
            top=8,
        )
        caption = ft.Container(
            content=ft.Text(label, size=12, color=ft.Colors.ON_SURFACE_VARIANT),
            bgcolor=ft.Colors.SURFACE_CONTAINER_HIGH,
            padding=ft.Padding.symmetric(horizontal=4),
            left=8,
            top=0,
        )
        return ft.Stack([box, caption], width=self.CONTROL_FIELD_WIDTH, height=self.ACTION_FIELD_HEIGHT + 8)

    def _fill_flash_colors(self, category: str) -> None:
        color = self._flash_colors.get(category, AlarmSituation.DEFAULT_FLASH_COLOR)
        options = [ft.DropdownOption(k, text=label, leading_icon=ft.Icon(ft.Icons.CIRCLE, color=k, size=16))
                   for k, label in self.FLASH_COLORS.items()]
        if color not in self.FLASH_COLORS:
            options.append(ft.DropdownOption(color, text=color, leading_icon=ft.Icon(ft.Icons.CIRCLE, color=color, size=16)))
        options.append(ft.DropdownOption(self.CUSTOM_COLOR, text=t("common.custom_ellipsis"), leading_icon=ft.Icon(ft.Icons.COLORIZE, size=16)))
        dropdown = self._category_widgets[category]["flash_color"]
        dropdown.options = options
        dropdown.value = color

    def _category_flash_color(self, category: str) -> str:
        w = self._category_widgets.get(category)
        value = w["flash_color"].value if w is not None else None
        if value and value != self.CUSTOM_COLOR:
            return AlarmSituation.normalize_flash_color(value)
        return self._flash_colors.get(category, AlarmSituation.DEFAULT_FLASH_COLOR)

    def _flash_color_selected(self, category: str, e) -> None:
        dropdown = self._category_widgets[category]["flash_color"]
        if dropdown.value != self.CUSTOM_COLOR:
            self._flash_colors[category] = AlarmSituation.normalize_flash_color(dropdown.value)
            self._setting_changed(e)
            return

        async def done(color):
            if color is not None:
                self._flash_colors[category] = AlarmSituation.normalize_flash_color(color)
            self._fill_flash_colors(category)
            self._refresh_control(dropdown)
            if color is not None:
                await self.save_situation()

        dialog = ColorChooserDialog(initial=self._flash_colors.get(category, AlarmSituation.DEFAULT_FLASH_COLOR), on_done=done)
        try:
            self.page.show_dialog(dialog)
        except (RuntimeError, AttributeError):
            pass

    def _action_row(self, value: ft.Control, description: str, extra: ft.Control | None = None) -> ft.Row:
        """one category action as key, value and description, like the situation settings"""
        controls = [value]
        if extra is not None:
            controls.append(extra)
        controls.append(ft.Text(description, expand=True, size=12, color=ft.Colors.GREY_500))
        return ft.Row(controls, spacing=12, vertical_alignment=ft.CrossAxisAlignment.CENTER,
                      margin=ft.Margin.symmetric(vertical=4))

    # ---------------------------------------------------------------- #310 testing a category's alarm
    TEST_TOOLTIP = ("Try this category's alarm on this app with the settings shown here: sound, flashing border, bring to "
                    "front, auto-switch, spoken TTS and notification, and its warning clip played by the hub on the camera's speaker. "
                    "The camera spotlight, the camera siren and the script are not run")

    def category_actions(self, category: str) -> dict:
        """the category's actions as its editors show them now (unsaved changes included), the stored ones of the
        selected situation without editors"""
        w = self._category_widgets.get(category)
        if w is None:
            selected = self._selected_situation() or {}
            return AlarmSituation.normalize_categories(selected.get("categories"))[category]
        return AlarmSituation.normalize_category_actions({
            "notify": bool(w["notify"].value),
            "sound": w["sound"].value or "",
            "sound_volume": float(w["sound_volume"].value),
            "sound_loop": bool(w["sound_loop"].value),
            "flash_overlay": bool(w["flash_overlay"].value),
            "flash_color": self._category_flash_color(category),
            "bring_to_front": bool(w["bring_to_front"].value),
            "auto_switch_camera": bool(w["auto_switch_camera"].value),
            "tts_announcement": bool(w["tts_announcement"].value),
            "camera_spotlight": bool(w["camera_spotlight"].value),
            "camera_siren": bool(w["camera_siren"].value),
            "warning_clip": w["warning_clip"].value or "",
            "script": w["script"].value or "",
        })

    STOP_TOOLTIP = "Stop this test alarm: its sound, spoken announcement, flashing border, banner and warning clip"

    def test_button_clicked(self, category: str) -> None:
        """#310 Test starts the category's test alarm, and the button is Stop while it runs: Stop ends it"""
        if CameraAlarmController.test_alarm_category() == category:
            CameraAlarmController.stop_test()
        else:
            self.test_alarm(category)
        self._show_test_buttons()

    def _alarm_state_changed(self) -> None:
        """the test ended elsewhere ("We're safe", a real alarm, the hub cleared it) or another test started"""
        self._show_test_buttons()
        self._refresh()

    def _show_test_buttons(self) -> None:
        """each category's button: Stop while its test alarm runs, Test otherwise"""
        running = CameraAlarmController.test_alarm_category()
        for cat, button in self._test_buttons.items():
            stop = cat == running
            button.content = "Stop" if stop else "Test"
            button.icon = ft.Icons.STOP if stop else ft.Icons.PLAY_ARROW
            button.tooltip = self.STOP_TOOLTIP if stop else self.TEST_TOOLTIP
            self._refresh_control(button)

    def test_alarm(self, category: str) -> None:
        """#310 a test alarm of the category, labelled as a test: its client actions as shown, and its warning clip as
        shown played by the hub on the first camera's speaker. #320 the camera spotlight and the camera siren are not
        run during this test. never the script. "We're safe" stops it without marking a false alarm"""
        camera = self._cameras[0] if self._cameras else {}
        CameraAlarmController.handle_test(category, self.category_actions(category), camera.get("id"),
                                          camera.get("name") or "test camera")

    # ---------------------------------------------------------------- #310 Browse: warning clips and scripts onto the hub
    FILES_NOTE = ("Warning clips and scripts are stored on the hub. Browse uploads a file from this computer: audio ("
                  + ", ".join(AlarmSituation.CLIP_EXTENSIONS) + ") as a warning clip, .py or .sh as a script. "
                  "Scripts run inside the hub container.")
    UPLOADS = {
        "clip": ("warning clip", "warning_clip", "warning_clips", "_warning_clips", "upload_camera_alarm_clip"),
        "script": ("script", "script", "scripts", "_scripts", "upload_camera_alarm_script"),
    }

    def _browse_button(self, kind: str, category: str) -> ft.OutlinedButton:
        what = self.UPLOADS[kind][0]
        return ft.OutlinedButton(t("common.browse"), icon=ft.Icons.UPLOAD_FILE, disabled=self._read_only,
                                 tooltip=t("alarms.upload_tooltip", what=what),
                                 on_click=lambda e: self.page.run_task(self.browse_file, kind, category))

    async def browse_file(self, kind: str, category: str) -> None:
        """picks a local file and uploads it to the hub, then the dropdowns list it and this category's selects it"""
        if self._read_only or self.page is None:
            return
        extensions = AlarmSituation.CLIP_EXTENSIONS if kind == "clip" else AlarmSituation.SCRIPT_EXTENSIONS
        if self._file_picker is None:
            self._file_picker = ft.FilePicker()
        files = await self._file_picker.pick_files(dialog_title=f"Choose a {self.UPLOADS[kind][0]}",
                                                  file_type=ft.FilePickerFileType.CUSTOM,
                                                  allowed_extensions=[e.lstrip(".") for e in extensions],
                                                  with_data=True)
        if not files:
            return
        picked = files[0]
        name = Path(picked.name or picked.path or "").name
        valid = AlarmSituation.valid_clip_name(name) if kind == "clip" else AlarmSituation.valid_script_name(name)
        if not valid:
            AppDialog.show_error(self, f"{name!r} is not a {self.UPLOADS[kind][0]} (" + ", ".join(extensions) + ")")
            return
        try:
            data = picked.bytes if getattr(picked, "bytes", None) else (
                await asyncio.to_thread(Path(picked.path).read_bytes) if picked.path else b"")
        except OSError as ex:
            AppDialog.show_error(self, t("alarms.read_error", name=name, error=ex))
            return
        await self.upload_file(kind, category, name, data)

    async def upload_file(self, kind: str, category: str, name: str, data: bytes, overwrite: bool = False) -> dict | None:
        """the file to the hub. a name already there (409): asks Replace / Keep both / Cancel"""
        upload = getattr(self._hub, self.UPLOADS[kind][4], None)
        answer = await asyncio.to_thread(upload, name, data, overwrite) if upload is not None else None
        if not isinstance(answer, dict):
            AppDialog.show_error(self, t("alarms.upload_error", what=self.UPLOADS[kind][0]))
            return None
        if answer.get("exists"):
            self._ask_existing_file(kind, category, name, data)
            return answer
        stored = str(answer.get("name") or name)
        names = answer.get(self.UPLOADS[kind][2])
        if isinstance(names, list):
            setattr(self, self.UPLOADS[kind][3], list(names))
        self._refresh_file_dropdowns(kind, category, stored)
        await self.save_situation()     # the uploaded file is this category's selection now
        return answer

    def _refresh_file_dropdowns(self, kind: str, category: str, stored: str) -> None:
        """every category's dropdown of the kind lists the hub's files anew, this category's selects the uploaded one.
        the editors keep their unsaved values"""
        field, names = self.UPLOADS[kind][1], getattr(self, self.UPLOADS[kind][3])
        for cat, w in self._category_widgets.items():
            dropdown = w[field]
            current = stored if cat == category else (dropdown.value or "")
            options = [""] + list(names) + ([current] if current and current not in names else [])
            dropdown.options = [ft.dropdown.Option(o, o or "None") for o in options]
            dropdown.value = current
            self._refresh_control(dropdown)

    def _ask_existing_file(self, kind: str, category: str, name: str, data: bytes) -> AppDialog:
        """a file of that name is on the hub already: Replace it, Keep both (the hub adds a number), or Cancel"""
        what = self.UPLOADS[kind][0]

        def close():
            dialog.open = False
            self._refresh_control(dialog)

        async def replace(e):
            close()
            await self.upload_file(kind, category, name, data, overwrite=True)

        async def keep_both(e):
            close()
            upload = getattr(self._hub, self.UPLOADS[kind][4], None)
            answer = await asyncio.to_thread(upload, name, data, False, True) if upload is not None else None
            if not isinstance(answer, dict) or answer.get("exists"):
                AppDialog.show_error(self, t("alarms.upload_error", what=what))
                return
            stored = str(answer.get("name") or name)
            names = answer.get(self.UPLOADS[kind][2])
            if isinstance(names, list):
                setattr(self, self.UPLOADS[kind][3], list(names))
            self._refresh_file_dropdowns(kind, category, stored)
            await self.save_situation()

        dialog = AppDialog(
            title=ft.Text(t("alarms.already_on_hub_title", what=what.capitalize())),
            content=ft.Text(t("alarms.already_on_hub_body", what=what, name=name), no_wrap=False),
            actions=[ft.TextButton(t("common.cancel"), on_click=lambda e: close()),
                     ft.TextButton(t("alarms.keep_both"), on_click=keep_both),
                     ft.TextButton(t("alarms.replace"), on_click=replace)],
            actions_alignment=ft.MainAxisAlignment.END,
        )
        try:
            self.page.show_dialog(dialog)
        except (RuntimeError, AttributeError):
            pass
        return dialog

    async def _situation_selected_async(self, value) -> None:
        try:
            selected = int(value)
        except (TypeError, ValueError):
            return
        await self.save_pending()     # edits of the situation being left are saved for that situation
        self._selected_situation_id = selected
        await self.load()

    def _situation_selected(self, e) -> None:
        if self.page is not None:
            self.page.run_task(self._situation_selected_async, e.control.value)

    def _confirm_delete_situation(self, e=None) -> AppDialog | None:
        """asks before the selected situation is deleted (Cancel, red Delete), naming it; deletes it only on Delete"""
        selected = self._selected_situation()
        if selected is None or len(self._situations) <= 1 or self._read_only:
            return None

        async def delete(e):
            dialog.open = False
            self._refresh_control(dialog)
            await self._delete_selected_situation()

        def cancel(e):
            dialog.open = False
            self._refresh_control(dialog)

        dialog = AppDialog(
            title=ft.Text(t("alarms.delete_situation")),
            content=ft.Text(t("alarms.delete_situation_confirm", name=selected["name"]), no_wrap=False),
            actions=[ft.TextButton(t("common.cancel"), on_click=cancel),
                     ft.TextButton(t("common.delete"), on_click=delete, style=ft.ButtonStyle(color=ft.Colors.RED_400))],
            actions_alignment=ft.MainAxisAlignment.END,
        )
        try:
            self.page.show_dialog(dialog)
        except (RuntimeError, AttributeError):
            pass
        return dialog

    async def _delete_selected_situation(self) -> None:
        if self._selected_situation_id is None or len(self._situations) <= 1:
            return
        ok = await asyncio.to_thread(self._hub.delete_camera_alarm_situation, self._selected_situation_id)
        self._selected_situation_id = None
        await self.load()
        if ok and self._on_changed is not None:
            await self._on_changed()

    def _prompt_situation_name(self, create: bool) -> None:
        selected = self._selected_situation()
        field = ft.TextField(label=t("alarms.situation_name"), value="" if create else (selected["name"] if selected else ""), autofocus=True)

        async def submit(e):
            name = (field.value or "").strip()
            if not name:
                return
            dlg.open = False
            self._refresh_control(dlg)
            if create:
                created = await asyncio.to_thread(self._hub.create_camera_alarm_situation, name)
                if created:
                    self._selected_situation_id = created["id"]
                else:
                    AppDialog.show_error(self, t("alarms.invalid_situation_name"))
            elif selected is not None:
                updated = await asyncio.to_thread(self._hub.update_camera_alarm_situation, selected["id"], name=name)
                if not updated:
                    AppDialog.show_error(self, t("alarms.invalid_situation_name"))
            await self.load()
            if self._on_changed is not None:
                await self._on_changed()

        def cancel(e):
            dlg.open = False
            self._refresh_control(dlg)

        dlg = AppDialog(
            title=ft.Text("New situation" if create else "Rename situation"),
            content=field,
            actions=[ft.TextButton(t("common.cancel"), on_click=cancel), ft.TextButton(t("common.save"), on_click=submit)],
            actions_alignment=ft.MainAxisAlignment.END,
        )
        try:
            self.page.show_dialog(dlg)
        except (RuntimeError, AttributeError):
            pass

    async def _close_async(self) -> None:
        await self.save_pending()     # a field still being edited when Close is pressed
        self.open = False
        self._refresh()

    def _close_clicked(self, e) -> None:
        if self.page is not None and not self._read_only and self._editing_situation_id is not None:
            self.page.run_task(self._close_async)
            return
        self.open = False
        self._refresh()
