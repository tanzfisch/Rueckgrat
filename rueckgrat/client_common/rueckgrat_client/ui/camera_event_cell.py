import flet as ft
from ..common.i18n import t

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
        self._snapshot: bytes | None = None     # #302 the event's snapshot, once the page gave it (events without detected_at)
        self._shown_at: float | None = None     # #302 when the clip frame shown was taken, None: the snapshot
        self._frame_times: list[float] = []     # #302 when the event's clip frames were taken
        self._tile = CameraTile(self._camera_name, expand=True)
        self._picture = ft.Container(self._tile, expand=True)     # holds the tile, or the tile in its viewer on its own
        self._caption = ft.Text(self.NOTHING, size=13, weight=ft.FontWeight.BOLD, color=ft.Colors.GREY_500, max_lines=1,
                                overflow=ft.TextOverflow.ELLIPSIS)
        self._details = ft.Text("", size=11, color=ft.Colors.GREY_500, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS)
        self._name_button = ft.IconButton(ft.Icons.PERSON_ADD, tooltip=t("cameras.who_is_this"), icon_size=theme.scaled(18), visible=False,
                                          on_click=self._name_clicked)
        self._delete_button = ft.IconButton(ft.Icons.DELETE_OUTLINE, tooltip=t("cameras.delete_this_event"), icon_size=theme.scaled(18),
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

    def show_clip_frame(self, image: bytes, at: float | None = None) -> None:
        """#302 a frame of the event's clip, stepped or played to with the clip controls, taken at at"""
        self._image = image
        if at is not None:
            self._shown_at = at
        self._tile.show_still(image)
        self._show_boxes()

    def _show_boxes(self) -> None:
        self._tile.show_boxes(self.overlay_boxes(self._event),
                              self.boxes_faded(self._event, self._image, self._snapshot, self._shown_at, self._frame_times))

    @staticmethod
    def detection_frame(times: list[float], detected_at: float) -> float | None:
        """#302 the clip frame the boxes belong on: the one taken at detected_at, else the nearest one within half a
        frame interval of it. None: none is that close"""
        if not times:
            return None
        nearest = min(times, key=lambda t: abs(t - detected_at))
        gaps = sorted(b - a for a, b in zip(times, times[1:]) if b > a)
        half = gaps[len(gaps) // 2] / 2 if gaps else 0.0
        return nearest if abs(nearest - detected_at) <= half + 1e-6 else None

    @staticmethod
    def detection_snapshot_at(event: dict | None, times: list[float], at: float | None) -> bool:
        """#302 whether at (the playhead) is the event's detected_at and no clip frame is near it: the clip stopped at its
        cap before the detection. the stored snapshot is that detection's frame then, not the clip's nearest frame.
        False while the clip's frame times are not loaded"""
        detected_at = (event or {}).get("detected_at")
        if not times or at is None or not isinstance(detected_at, (int, float)):
            return False
        return abs(at - float(detected_at)) <= 1e-6 and CameraEventCell.detection_frame(times, float(detected_at)) is None

    @staticmethod
    def boxes_faded(event: dict | None, image: bytes | None, snapshot: bytes | None, shown_at: float | None = None,
                    times: list[float] | None = None) -> bool:
        """#302 whether the boxes are drawn faded: the clip frame shown (taken at shown_at) is not the frame the boxes
        were detected on. that is the clip frame at the event's detected_at (detection_frame). an event stored before
        detected_at was kept: its snapshot's frame, the same JPEG, as before. the snapshot itself is not faded"""
        if not event or not event.get("frames") or not image:
            return False
        detected_at = event.get("detected_at")
        if isinstance(detected_at, (int, float)):
            if shown_at is None:
                return False                    # the snapshot
            frame = CameraEventCell.detection_frame(times or [], float(detected_at))
            return frame is None or abs(shown_at - frame) > 1e-6
        if not snapshot:
            return False                        # the snapshot not loaded yet
        return image != snapshot

    def shown_at(self) -> float | None:
        """#302 when the clip frame shown was taken, None: the snapshot"""
        return self._shown_at

    def frame_times(self) -> list[float]:
        """#302 when the event's clip frames were taken"""
        return list(self._frame_times)

    def snapshot(self) -> bytes | None:
        """#302 the event's snapshot, the frame its boxes were detected on, None while it is not loaded"""
        return self._snapshot

    def tile(self) -> CameraTile:
        return self._tile

    def is_camera_disabled(self) -> bool:
        return self._tile.is_camera_disabled()

    def unnamed_face(self) -> dict | None:
        """the first face of the event nobody named yet"""
        return next((face for face in (self._event or {}).get("faces", []) if not face.get("name")), None)

    def show(self, event: dict | None, image: bytes | None = None, snapshot: bytes | None = None,
             shown_at: float | None = None, times: list[float] | None = None) -> None:
        """the event (its snapshot when it is there) and its message, None: nothing happens on this camera now. snapshot:
        the event's snapshot, when image is a frame of its clip (#302). shown_at: when that clip frame was taken, None:
        image is the snapshot. times: when the clip's frames were taken"""
        if event is None or self._event is None or event["id"] != self._event["id"]:
            self._snapshot = None                       # another event's snapshot
            self._frame_times = []
        self._shown_at = shown_at
        if times is not None:
            self._frame_times = list(times)
        self._event = event
        self._image = image if event is not None else None
        if snapshot is not None:
            self._snapshot = snapshot
        self._caption.value = (event.get("message") or "event") if event else self.NOTHING
        self._caption.color = None if event else ft.Colors.GREY_500
        self._details.value = CameraEventDialog.summary(event) if event else ""
        self._name_button.visible = self._on_name is not None and self.unnamed_face() is not None
        self._delete_button.visible = self._on_delete is not None and event is not None
        self.tooltip = None if self.is_zoomable() else self.SHOW_ON_ITS_OWN
        is_disabled = event is not None and event.get("kind") == "camera_disabled"
        self._tile.set_camera_disabled(is_disabled)
        self._tile.show_still(None if is_disabled else self._image)
        self._show_boxes()
        try:
            self.update()
        except RuntimeError:
            pass    # not on a page

    @staticmethod
    def overlay_boxes(event: dict | None) -> list[dict]:
        """#273 what to draw over the picture: the event's boxes, its faces with their names (unknown: who nobody named,
        with the face's number in the event's faces, the same as "unknown person N" under the picture)"""
        if not event:
            return []
        boxes = [dict(b) for b in event.get("boxes") or [] if b.get("kind") != "face"]
        faces = [{"kind": "face", "label": face.get("name") or f"unknown {number}", "box": face["box"],
                  "score": face.get("score")}
                 for number, face in enumerate(event.get("faces") or [], 1) if len(face.get("box") or []) == 4]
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
