import asyncio

import flet as ft

from .app_dialog import AppDialog
from .camera_dialog import CameraDialog


class CameraCategoriesDialog(AppDialog):
    """#287 how urgent each kind of surveillance event is (its category: critical, important, normal, not important) and
    which categories set off an alarm (notify: a notification on the apps of the surveillance users), the surveillance
    app's Alarms. the companions hear the category too. the changes count for the next events. hub: the Hub's
    get_camera_categories and update_camera_categories. read_only (a user who may look at the surveillance but not
    change it): as they are, nothing to change"""

    WIDTH = 520
    HEIGHT_SHARE = 0.8                  # of the window's height, at most
    KINDS = {"fire": "Fire and smoke", "person": "People", "face": "Faces", "animal": "Animals", "motion": "Movement",
             **CameraDialog.SOUNDS, "feed_interrupted": "Feed interrupted", "camera_down": "Camera down",
             "camera_disabled": "Camera disabled", "camera_enabled": "Camera enabled"}
    ALARMS = {"notify": "Notify"}       # what an alarm is called, the hub's alarm kinds (only notify so far)

    def __init__(self, hub, read_only: bool = False, **kwargs):
        self._hub = hub
        self._read_only = read_only
        self._categories: dict = {}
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
        grey = dict(size=12, color=ft.Colors.GREY_500)
        self._list.controls = [ft.Text("How urgent each event is, for the companion and the alarms", **grey)] + \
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

    def _kind_row(self, kind: str) -> ft.Row:
        category = ft.Dropdown(value=self._categories["kinds"][kind], width=200, dense=True, disabled=self._read_only,
                               options=[ft.DropdownOption(key=c, text=self.category_text(c)) for c in self._categories["categories"]])

        async def changed(e):
            await self._run(kinds={kind: category.value})
        category.on_select = changed
        return ft.Row([ft.Text(self.KINDS.get(kind, kind), expand=True), category],
                      vertical_alignment=ft.CrossAxisAlignment.CENTER)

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

    async def _run(self, kinds: dict | None = None, alarms: dict | None = None):
        """a change at the hub, then everything anew: its answer (None: it refused, said in a message box)"""
        done = await asyncio.to_thread(self._hub.update_camera_categories, kinds, alarms)
        await self.load()
        if not done:
            AppDialog.show_error(self, "the hub refused it")
        return done

    def _close_clicked(self, e) -> None:
        self.open = False
        self._refresh()
