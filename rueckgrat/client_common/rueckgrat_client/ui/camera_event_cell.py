import flet as ft

from rueckgrat_client.ui import theme

from rueckgrat_client.common.camera.ui.camera_tile import CameraTile
from .camera_event_dialog import CameraEventDialog


class CameraEventCell(ft.Container):
    """#273 one camera in the timeline (CamerasPage in Timeline mode): its tile without a stream, showing the snapshot
    (a frame of its clip, if it has one) of the event the timeline's playhead is at, and right under it what was detected (movement detected, person
    detected, face detected or the known person's name) and when and for how long. a click on it shows this camera on its own
    in the timeline (CamerasPage): on_open(cell), no dialog. a face nobody named yet gets a button to name it: on_name(event, face),
    async. a camera nothing happened at says so.
    #273 the boxes of what was detected (people, faces with their names, animals, fire) are drawn over the picture while
    boxes are switched on (set_boxes_showing, the page's toggle), and an event can be deleted: on_delete(event), async
    (the page asks first)"""

    CAPTION_HEIGHT = 46
    NOTHING = "nothing detected at this time"
    SHOW_ON_ITS_OWN = "Show this camera on its own"

    def __init__(self, camera: dict, on_name=None, on_open=None, on_delete=None, **kwargs):
        self._camera_id = camera["id"]
        self._camera_name = camera.get("name", "")
        self._on_name = on_name
        self._on_open = on_open
        self._on_delete = on_delete
        self._event: dict | None = None
        self._image: bytes | None = None
        self._tile = CameraTile(self._camera_name, expand=True)
        self._picture = ft.Container(self._tile, expand=True)     # holds the tile, or the tile in its viewer on its own
        self._caption = ft.Text(self.NOTHING, size=13, weight=ft.FontWeight.BOLD, color=ft.Colors.GREY_500, max_lines=1,
                                overflow=ft.TextOverflow.ELLIPSIS)
        self._details = ft.Text("", size=11, color=ft.Colors.GREY_500, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS)
        self._name_button = ft.IconButton(ft.Icons.PERSON_ADD, tooltip="Who is this?", icon_size=theme.scaled(18), visible=False,
                                          on_click=self._name_clicked)
        self._delete_button = ft.IconButton(ft.Icons.DELETE_OUTLINE, tooltip="Delete this event", icon_size=theme.scaled(18),
                                            visible=False, on_click=self._delete_clicked)
        super().__init__(content=ft.Column([
            self._picture,
            ft.Row([ft.Column([self._caption, self._details], spacing=0, tight=True, expand=True), self._name_button,
                    self._delete_button],
                   height=theme.scaled(self.CAPTION_HEIGHT), spacing=4, vertical_alignment=ft.CrossAxisAlignment.CENTER),
        ], spacing=2), on_click=self._clicked, **kwargs)

    def camera_id(self) -> int:
        return self._camera_id

    def camera_name(self) -> str:
        return self._camera_name

    def event(self) -> dict | None:
        return self._event

    def picture(self) -> bytes | None:
        """what the tile shows (not image(): a Container has that attribute)"""
        return self._image

    def caption(self) -> str:
        """what was detected, empty while nothing was"""
        return self._caption.value if self._event is not None else ""

    def details(self) -> str:
        """when and for how long, empty while nothing was detected"""
        return self._details.value or ""

    def tile(self) -> CameraTile:
        return self._tile

    def unnamed_face(self) -> dict | None:
        """the first face of the event nobody named yet"""
        return next((face for face in (self._event or {}).get("faces", []) if not face.get("name")), None)

    def show(self, event: dict | None, image: bytes | None = None) -> None:
        """the event (its snapshot when it is there) and its message, None: nothing happens on this camera now"""
        self._event = event
        self._image = image if event is not None else None
        self._caption.value = (event.get("message") or "event") if event else self.NOTHING
        self._caption.color = None if event else ft.Colors.GREY_500
        self._details.value = CameraEventDialog.summary(event) if event else ""
        self._name_button.visible = self._on_name is not None and self.unnamed_face() is not None
        self._delete_button.visible = self._on_delete is not None and event is not None
        self.tooltip = None if self.is_zoomable() else self.SHOW_ON_ITS_OWN
        self._tile.show_still(self._image)
        self._tile.show_boxes(self.overlay_boxes(event))
        try:
            self.update()
        except RuntimeError:
            pass    # not on a page

    @staticmethod
    def overlay_boxes(event: dict | None) -> list[dict]:
        """#273 what to draw over the picture: the event's boxes, its faces with their names (unknown: who nobody named)"""
        if not event:
            return []
        boxes = [dict(b) for b in event.get("boxes") or [] if b.get("kind") != "face"]
        faces = [{"kind": "face", "label": face.get("name") or "unknown", "box": face["box"], "score": face.get("score")}
                 for face in event.get("faces") or [] if len(face.get("box") or []) == 4]
        return boxes + (faces or [dict(b) for b in event.get("boxes") or [] if b.get("kind") == "face"])

    def set_boxes_showing(self, showing: bool) -> None:
        self._tile.set_boxes_showing(showing)

    def boxes_showing(self) -> bool:
        return self._tile.boxes_overlay().is_showing()

    def delete_button(self) -> ft.IconButton:
        return self._delete_button

    def set_zoomable(self, zoomable: bool) -> None:
        """on its own the picture can be zoomed and panned (pinch, trackpad scroll), in the grid not. the caption and
        the naming button stay outside the viewer, so they stay in place and clickable while zoomed"""
        self.tooltip = None if zoomable else self.SHOW_ON_ITS_OWN     # already on its own: no hint when hovering
        if zoomable:
            self._picture.content = ft.InteractiveViewer(
                self._tile, expand=True, min_scale=1.0, max_scale=6.0, pan_enabled=True, scale_enabled=True,
                trackpad_scroll_causes_scale=True, clip_behavior=ft.ClipBehavior.HARD_EDGE)
        else:
            self._picture.content = self._tile

    def is_zoomable(self) -> bool:
        return isinstance(self._picture.content, ft.InteractiveViewer)

    def _clicked(self, e) -> None:
        if self._on_open is not None:
            self._on_open(self)

    async def _delete_clicked(self, e) -> None:
        if self._event is not None and self._on_delete is not None:
            await self._on_delete(self._event)

    async def _name_clicked(self, e) -> None:
        face = self.unnamed_face()
        if face is not None and self._on_name is not None:
            await self._on_name(self._event, face)
