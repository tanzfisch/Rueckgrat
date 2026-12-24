import asyncio
from typing import Callable

import flet as ft
from ..common.i18n import t

from .app_dialog import AppDialog
from rueckgrat_client.common.camera.ui.camera_boxes import CameraBoxes


class CameraZoneDialog(AppDialog):
    """#273 a new ignore zone of a camera (CameraDialog), drawn on the camera's picture: a drag across it marks the
    rectangle (the picture is shown in its own aspect ratio, so where it was dragged is where the zone is: shares 0..1 of
    the picture). without a picture the same black 16:9 area is drawn on. what the zone ignores: everything (SCOPES "all")
    or one detector (a fireplace: only fire, the street: only motion); privacy (mask_snapshot, only for everything) paints
    it black in every snapshot and clip. snapshot(): the camera's picture (jpeg, run in a thread when the dialog shows),
    on_add(zone): {name, box, scope, mask_snapshot} on Add (only once something was drawn)"""

    WIDTH = 480
    DEFAULT_RATIO = 9 / 16
    MIN_SIZE = 0.01             # a click is no zone
    SCOPES = {"all": "Everything", "motion": "Motion", "person": "People", "animal": "Animals", "fire": "Fire & smoke"}
    ZONE_COLOR = ft.Colors.CYAN_ACCENT_400

    def __init__(self, on_add, snapshot: Callable[[], bytes | None] | None = None, **kwargs):
        self._on_add = on_add
        self._snapshot = snapshot
        self._start: tuple[float, float] | None = None
        self._box: list[float] | None = None
        self._width, self._height = float(self.WIDTH), round(self.WIDTH * self.DEFAULT_RATIO)
        self._picture = ft.Image(src=b"", fit=ft.BoxFit.FILL, visible=False, left=0, top=0, right=0, bottom=0)
        self._hint = ft.Text(t("camera_zone.drag_hint"), color=ft.Colors.WHITE_70, size=12)
        self._selection = ft.Container(border=ft.Border.all(2, self.ZONE_COLOR), visible=False,
                                       bgcolor=ft.Colors.with_opacity(0.25, self.ZONE_COLOR))
        self._area = ft.Container(ft.Stack([ft.Container(bgcolor=ft.Colors.BLACK, left=0, top=0, right=0, bottom=0),
                                            self._picture, ft.Container(self._hint, left=8, top=6), self._selection]),
                                  width=self._width, height=self._height, border_radius=4, clip_behavior=ft.ClipBehavior.HARD_EDGE)
        self._drawing = ft.GestureDetector(content=self._area, on_pan_start=self._drag_started, on_pan_update=self._dragged,
                                           mouse_cursor=ft.MouseCursor.PRECISE)
        self._name = ft.TextField(label=t("camera_zone.name_label"), hint_text=t("camera_zone.name_hint"), max_length=60,
                                  counter="", dense=True)
        self._scope = ft.Dropdown(label=t("camera_zone.ignore"), value="all", dense=True, width=180, on_select=self._scope_changed,
                                  options=[ft.DropdownOption(key=key, text=text) for key, text in self.SCOPES.items()])
        self._privacy = ft.Checkbox(label=t("camera_zone.privacy"), value=False)
        self._add = ft.Button(t("common.add"), on_click=self._add_clicked, disabled=True)
        super().__init__(
            modal=False, title=ft.Text(t("camera_zone.title")),
            content=ft.Column([self._drawing, self._name, ft.Row([self._scope, self._privacy], wrap=True, spacing=12)],
                              tight=True, spacing=12, width=self.WIDTH),
            actions=[ft.TextButton(t("common.cancel"), on_click=lambda e: self._close()), self._add],
            actions_alignment=ft.MainAxisAlignment.END, **kwargs)

    def did_mount(self):
        super().did_mount()
        if self._snapshot is not None:
            self.page.run_task(self.load_picture)

    def _fit_window(self) -> None:
        """the picture as wide as the content the window leaves (AppDialog), in its aspect ratio"""
        super()._fit_window()
        ratio = self._height / self._width
        self._width = float(self.content.width)
        self._height = round(self._width * ratio)
        self._area.width, self._area.height = self._width, self._height
        self._show_selection()

    async def load_picture(self) -> None:
        """the camera's picture to draw on, in its own aspect ratio"""
        image = await asyncio.to_thread(self._snapshot)
        if image:
            self.set_picture(image)

    def set_picture(self, image: bytes) -> None:
        width, height = CameraBoxes.jpeg_size(image)
        self._height = round(self._width * height / width) if width and height else self._height
        self._area.height = self._height
        self._picture.src, self._picture.visible = image, True
        self._show_selection()

    def box(self) -> list[float] | None:
        """the zone drawn: [x0, y0, x1, y1], shares of the picture, None while none is"""
        return list(self._box) if self._box else None

    def start_drag(self, x: float, y: float) -> None:
        """a drag starts at x, y (pixels on the picture)"""
        self._start = (self._share(x, self._width), self._share(y, self._height))
        self._box = None
        self._show_selection()

    def drag_to(self, x: float, y: float) -> None:
        """the drag is at x, y now: the zone is the rectangle from its start to here"""
        if self._start is None:
            return
        x0, y0 = self._start
        x1, y1 = self._share(x, self._width), self._share(y, self._height)
        box = [round(min(x0, x1), 4), round(min(y0, y1), 4), round(max(x0, x1), 4), round(max(y0, y1), 4)]
        self._box = box if box[2] - box[0] >= self.MIN_SIZE and box[3] - box[1] >= self.MIN_SIZE else None
        self._show_selection()

    def zone(self) -> dict | None:
        """the zone as the hub keeps it, None while none is drawn"""
        if self._box is None:
            return None
        scope = self._scope.value or "all"
        return {"name": (self._name.value or "").strip(), "box": list(self._box), "scope": scope,
                "mask_snapshot": bool(self._privacy.value) and scope == "all"}

    @staticmethod
    def _share(value: float, size: float) -> float:
        return min(1.0, max(0.0, float(value) / size)) if size else 0.0

    def _show_selection(self) -> None:
        box = self._box
        self._selection.visible = box is not None
        if box is not None:
            self._selection.left, self._selection.top = box[0] * self._width, box[1] * self._height
            self._selection.width = (box[2] - box[0]) * self._width
            self._selection.height = (box[3] - box[1]) * self._height
        self._hint.visible = box is None
        self._add.disabled = box is None
        self._refresh()

    def _scope_changed(self, e) -> None:
        """only a zone ignored by everything can be a privacy zone"""
        self._privacy.disabled = self._scope.value != "all"
        if self._privacy.disabled:
            self._privacy.value = False
        self._refresh()

    def _drag_started(self, e) -> None:
        self.start_drag(e.local_position.x, e.local_position.y)

    def _dragged(self, e) -> None:
        self.drag_to(e.local_position.x, e.local_position.y)

    async def _add_clicked(self, e) -> None:
        zone = self.zone()
        if zone is None:
            return
        self._close()
        await self._on_add(zone)

    def _close(self) -> None:
        self.open = False
        self._refresh()

    def _refresh(self) -> None:
        try:
            self.update()
        except (RuntimeError, AttributeError):
            pass        # not shown (yet)
