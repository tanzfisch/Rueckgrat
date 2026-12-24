import asyncio

import flet as ft
from ..common.i18n import t

from .app_dialog import AppDialog
from .camera_group_fields import CameraGroupFields


class CameraPeopleDialog(AppDialog):
    """#273 the people the camera detection knows and their groups (the surveillance app's People): a group renamed, what
    its people's events keep and its colour changed, a new group, a group deleted (its people stay, without one); a
    person renamed, moved to another group or forgotten. the changes count for the next events. hub: the Hub's camera
    face calls (get_camera_faces, get_camera_face_groups, ...), on_changed: async, after a change (the timeline anew).
    COD-95 read_only (a user who may look at the surveillance but not change it): the groups and people as they are,
    nothing to change, no new group"""

    NO_GROUP = "0"
    WIDTH, HEIGHT = 680, 600            # at most: the width less only in a narrower window (AppDialog), the height too
    HEIGHT_SHARE = 0.8                  # of the window's height
    ADD_HEIGHT = 76                     # the new group's card with its info line, about
    ROW_HEIGHT = 52                     # a group's fields or a person's row, about
    CARD_SPACING = 8
    NO_GROUP_COLOR = ft.Colors.RED_400      # like the timeline's anybody in no group

    def __init__(self, hub, on_changed=None, read_only: bool = False, **kwargs):
        self._hub = hub
        self._on_changed = on_changed
        self._read_only = read_only
        self._groups: list[dict] = []
        self._faces: list[dict] = []
        self._rows: list[ft.Control] = []
        self._new_group = CameraGroupFields(expand=True)
        add = ft.TextButton(t("camera_people.add_group"), icon=ft.Icons.GROUP_ADD, tooltip=t("camera_people.new_group"), on_click=self._add_clicked)
        # one row: the new group's fields and Add group, where the group cards have their delete button
        self._add = self._card([ft.Row([self._new_group, add], spacing=8, vertical_alignment=ft.CrossAxisAlignment.CENTER)])
        self._list = ft.Column(spacing=self.CARD_SPACING, scroll=ft.ScrollMode.AUTO,
                               horizontal_alignment=ft.CrossAxisAlignment.STRETCH)
        # as high as its content (tight), at most HEIGHT: many groups scroll the list
        self._content = ft.Container(ft.Column([self._list] if read_only else [self._add, self._list],
                                               spacing=self.CARD_SPACING, tight=True,
                                               horizontal_alignment=ft.CrossAxisAlignment.STRETCH),
                                     width=self.WIDTH)
        super().__init__(title=ft.Text(t("cameras.people")), content=self._content,
                         actions=[ft.TextButton(t("common.close"), on_click=self._close_clicked)],
                         actions_alignment=ft.MainAxisAlignment.END, **kwargs)

    def groups(self) -> list[dict]:
        return self._groups

    def faces(self) -> list[dict]:
        return self._faces

    def rows(self) -> list[ft.Control]:
        """a row per group (the last: no group), under each its people's rows"""
        return self._rows

    def did_mount(self):
        super().did_mount()
        self.page.run_task(self.load)

    def _fit_window(self) -> None:
        """as wide as AppDialog fits it, the list as high as wanted, less in a lower window"""
        super()._fit_window()
        self._fit_list()

    def _card_height(self, group: dict | None) -> float:
        people = sum(1 for face in self._faces if face.get("group_id") == (group["id"] if group else None))
        return 24 + self.ROW_HEIGHT * (1 + people) + 10 * people

    @staticmethod
    def _card(controls: list[ft.Control]) -> ft.Container:
        """one group (or the new one) with its people, set apart from the others"""
        return ft.Container(ft.Column(controls, spacing=6, horizontal_alignment=ft.CrossAxisAlignment.STRETCH),
                            padding=ft.Padding.symmetric(horizontal=10, vertical=8),
                            border=ft.Border.all(1, ft.Colors.OUTLINE_VARIANT), border_radius=10,
                            bgcolor=ft.Colors.with_opacity(0.04, ft.Colors.ON_SURFACE))

    async def load(self) -> None:
        groups, faces = await asyncio.gather(asyncio.to_thread(self._hub.get_camera_face_groups),
                                             asyncio.to_thread(self._hub.get_camera_faces))
        self._groups, self._faces = groups or [], faces or []
        if groups is None or faces is None:
            AppDialog.show_error(self, t("common.hub_no_answer"))
        self._rows = [row for group in self._groups + [None] for row in self._group_rows(group)]
        self._list.controls = [self._card(self._group_rows(group)) for group in self._groups + [None]]
        # the list's part of the height: its cards, or what is left under the new group when they are more
        cards = sum(self._card_height(group) for group in self._groups + [None]) + self.CARD_SPACING * len(self._groups)
        self._cards_height = cards
        self._fit_list()
        self._refresh()

    def _fit_list(self) -> None:
        if not hasattr(self, "_cards_height"):
            return
        limit = min(self.HEIGHT, round(self.window_size()[1] * self.HEIGHT_SHARE)) - \
            (0 if self._read_only else self.ADD_HEIGHT)
        self._list.height = min(self._cards_height, limit)

    def _group_rows(self, group: dict | None) -> list[ft.Control]:
        group_id = group["id"] if group else None
        if group is None:
            head = ft.Row([ft.Icon(ft.Icons.CIRCLE, color=self.NO_GROUP_COLOR, size=14),
                           ft.Text(t("camera_people.no_group_desc"), weight=ft.FontWeight.BOLD)])
        else:
            async def changed(values, group=group):
                await self._run(self._hub.update_camera_face_group, group["id"], **values)

            def delete(e, group=group):
                self._confirm_delete_group(group)
            fields = CameraGroupFields(group, on_change=changed, expand=True)
            if self._read_only:
                fields.disabled = True
            head = ft.Row([fields] if self._read_only else
                          [fields, ft.IconButton(ft.Icons.DELETE_OUTLINE, tooltip=t("camera_people.delete_group_tooltip"), on_click=delete)],
                          spacing=8, vertical_alignment=ft.CrossAxisAlignment.CENTER)
        return [head] + [self._person_row(face) for face in self._faces if face.get("group_id") == group_id]

    def _confirm_delete_group(self, group: dict) -> None:
        """asks before a group is deleted (the app's way: Cancel, a red Delete), deletes it on Delete. its people stay"""
        async def delete(e):
            dialog.open = False
            self.page.update()
            await self._run(self._hub.delete_camera_face_group, group["id"])

        def cancel(e):
            dialog.open = False
            self.page.update()

        dialog = AppDialog(title=ft.Text(t("camera_people.delete_group_title")),
                           content=ft.Text(f'Delete the group "{group["name"]}"? Its people stay, without a group.',
                                           no_wrap=False),
                           actions=[ft.TextButton(t("common.cancel"), on_click=cancel),
                                    ft.TextButton(t("common.delete"), on_click=delete,
                                                  style=ft.ButtonStyle(color=ft.Colors.RED_400))],
                           actions_alignment=ft.MainAxisAlignment.END)
        self.page.show_dialog(dialog)

    def _person_row(self, face: dict) -> ft.Row:
        name = ft.TextField(value=face["name"], max_length=100, counter="", expand=1, dense=True)
        group = ft.Dropdown(value=str(face.get("group_id") or self.NO_GROUP), expand=1, dense=True,
                            options=[ft.DropdownOption(key=self.NO_GROUP, text=t("cameras.no_group"))] +
                                    [ft.DropdownOption(key=str(g["id"]), text=g["name"]) for g in self._groups])

        async def renamed(e):
            if (name.value or "").strip() and name.value.strip() != face["name"]:
                await self._run(self._hub.update_camera_face, face["id"], name=name.value.strip())

        async def moved(e):
            await self._run(self._hub.update_camera_face, face["id"], group_id=int(group.value))

        async def forget(e):
            await self._run(self._hub.delete_camera_face, face["id"])
        name.on_submit = name.on_blur = renamed
        group.on_select = moved
        if self._read_only:
            name.read_only = group.disabled = True
        return ft.Row([ft.Container(width=24), name, group] + ([] if self._read_only else
                       [ft.IconButton(ft.Icons.PERSON_REMOVE, tooltip=t("camera_people.forget_person"), on_click=forget)]),
                      spacing=8, vertical_alignment=ft.CrossAxisAlignment.CENTER)

    async def _add_clicked(self, e) -> None:
        values = self._new_group.values()
        if values["name"] and await self._run(self._hub.create_camera_face_group, values["name"], values["log_mode"], values["color"]):
            self._new_group.controls[0].value = ""

    async def _run(self, call, *args, **kwargs):
        """a change at the hub, then everything anew: its answer (falsy: it refused, said in a message box)"""
        done = await asyncio.to_thread(call, *args, **kwargs)
        await self.load()
        if not done:
            AppDialog.show_error(self, t("camera_people.name_taken_error"))
        elif self._on_changed is not None:
            await self._on_changed()
        return done

    def _close_clicked(self, e) -> None:
        self.open = False
        self._refresh()
