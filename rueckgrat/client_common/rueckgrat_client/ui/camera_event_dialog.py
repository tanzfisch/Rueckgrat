import asyncio
from datetime import datetime

import flet as ft

from .app_dialog import AppDialog


class _ZoomablePicture(ft.InteractiveViewer, ft.Image):
    """the event's picture in an InteractiveViewer, so it can be zoomed and panned like a camera on its own
    (CamerasPage._zoomable). it is an ft.Image as well, its src is the picture's, so whoever shows a frame of the clip
    in the dialog's picture (and the tests that look at it) keeps working unchanged"""

    @property
    def src(self):
        return self.content.src

    @src.setter
    def src(self, value):
        self.content.src = value


class CameraEventDialog(AppDialog):
    """#273 one event of the camera detection, looked at closely (a click on its cell in the timeline): its snapshot
    large and everything the hub knows about it: what was detected, which camera, when it started and ended, how
    long it went on and its faces. a face nobody named yet gets a button to name it: on_name(event, face), async.
    the dialog closes before the naming dialog opens. an event with a clip (frames: one a second from 5 s before its
    start to 5 s after its end) gets buttons to step through it and play it in real time, the frames come from clip
    (Hub: get_camera_event_frames, get_camera_event_frame) as they are shown"""

    IMAGE_WIDTH = 640       # until the dialog is shown and knows the window's size
    IMAGE_HEIGHT = 360
    WIDTH_SHARE = 0.9       # the picture takes most of the window
    HEIGHT_SHARE = 0.66
    FALLBACK_WINDOW = (1280, 800)
    PLAY_SECONDS = 1.0      # the clip has one frame a second: it plays in real time

    def __init__(self, camera_name: str, event: dict, image: bytes | None = None, on_name=None, clip=None, **kwargs):
        self._event = event
        self._on_name = on_name
        self._clip = clip if event.get("frames") else None
        self._frames: list[dict] = []
        self._frame_images: dict[int, bytes] = {}
        self._index = -1
        self._playing = False
        self._frame_text = ft.Text(f"clip: {event.get('frames', 0)} frames", color=ft.Colors.GREY_500)
        self._play_button = ft.IconButton(ft.Icons.PLAY_ARROW, tooltip="Play the clip", on_click=self._play_clicked)
        self._clip_row = ft.Row([ft.IconButton(ft.Icons.SKIP_PREVIOUS, tooltip="Previous frame", on_click=self._previous_clicked),
                                 self._play_button,
                                 ft.IconButton(ft.Icons.SKIP_NEXT, tooltip="Next frame", on_click=self._next_clicked),
                                 self._frame_text], spacing=4)
        self._image_width, self._image_height = self.IMAGE_WIDTH, self.IMAGE_HEIGHT
        picture = self._zoomable(image)
        details = []                        # one slim strip: Camera: Door   Detected: ...   ...
        for name, value in [("Camera", camera_name), ("Detected", event.get("message", "")),
                            ("Started", self.time_text(event["started_at"])),
                            ("Ended", self.time_text(event["ended_at"]) if event.get("ended_at") else "still going on"),
                            ("Duration", self.duration_text(event))] + self._detection_details(event):
            details += [ft.Text(f"{name}:", color=ft.Colors.GREY_500), ft.Text(value, selectable=True)]
        for number, face in enumerate(event.get("faces", []), 1):
            details += self._face_controls(number, face)
        self._details = ft.Row(details, wrap=True, spacing=6, run_spacing=2,
                               vertical_alignment=ft.CrossAxisAlignment.CENTER)
        clip_rows = [self._clip_row] if self._clip is not None else []
        # tight, not scrolling: the dialog is as high as its content, no empty space above Close
        super().__init__(title=ft.Text(event.get("message", "") or "event"), content=ft.Column(
            [picture] + clip_rows + [self._details], tight=True, width=self.IMAGE_WIDTH, spacing=4),
            actions=[ft.TextButton("Close", on_click=self._close_clicked)], actions_alignment=ft.MainAxisAlignment.END,
            inset_padding=ft.Padding.symmetric(horizontal=16, vertical=12),
            content_padding=ft.Padding.only(left=12, right=12, top=8, bottom=0),
            title_padding=ft.Padding.only(left=16, right=16, top=12),
            actions_padding=ft.Padding.only(right=12, bottom=6, top=0),
            **kwargs)

    def event(self) -> dict:
        return self._event

    def did_mount(self):
        super().did_mount()     # fits the picture to the window (AppDialog calls _fit_window)
        if self._clip is not None:
            self.page.run_task(self.load_clip)

    def frame_index(self) -> int:
        """the clip's frame shown, -1: the snapshot"""
        return self._index

    async def load_clip(self) -> None:
        """which frames the clip has (the snapshot stays until one is stepped to or played)"""
        frames = await asyncio.to_thread(self._clip.get_camera_event_frames, self._event["id"])
        if frames:
            self._frames = frames
            self._frame_text.value = f"clip: {len(frames)} frames, 1 a second"
            self._refresh()

    async def show_frame(self, index: int) -> None:
        """the clip's frame index instead of the snapshot, with when it was taken"""
        if not self._frames:
            return
        self._index = max(0, min(index, len(self._frames) - 1))
        frame = self._frames[self._index]
        image = self._frame_images.get(frame["id"])
        if image is None:
            image = await asyncio.to_thread(self._clip.get_camera_event_frame, self._event["id"], frame["id"])
            if image:
                self._frame_images[frame["id"]] = image
        if image:
            self._show_picture(image)
        self._frame_text.value = f"{self._index + 1}/{len(self._frames)}  {self.time_text(frame['at'])}"
        self._refresh()

    async def _play(self) -> None:
        while self._playing and self.open and self._index < len(self._frames) - 1:
            await self.show_frame(self._index + 1)
            if self._index < len(self._frames) - 1:
                await asyncio.sleep(self.PLAY_SECONDS)
        self._set_playing(False)

    async def _play_clicked(self, e) -> None:
        if self._playing or not self._frames:
            self._set_playing(False)
            return
        if self._index >= len(self._frames) - 1:
            self._index = -1                    # from the start again
        self._set_playing(True)
        await self._play()

    async def _previous_clicked(self, e) -> None:
        self._set_playing(False)
        await self.show_frame(self._index - 1)

    async def _next_clicked(self, e) -> None:
        self._set_playing(False)
        await self.show_frame(self._index + 1)

    def _set_playing(self, playing: bool) -> None:
        self._playing = playing
        self._play_button.icon = ft.Icons.PAUSE if playing else ft.Icons.PLAY_ARROW
        self._play_button.tooltip = "Pause" if playing else "Play the clip"
        self._refresh()

    def _show_picture(self, image: bytes) -> None:
        picture = self.content.controls[0]
        if isinstance(picture, ft.Image):
            picture.src = image
        else:                                   # no snapshot: the frame takes its place
            self.content.controls[0] = self._zoomable(image)

    def _zoomable(self, image: bytes | None) -> ft.Control:
        """the picture in its viewer, or (no snapshot yet) a plain placeholder of the same size"""
        width, height = self._image_width, self._image_height
        if not image and self._event.get("kind") in ("feed_interrupted", "camera_down"):
            icon = ft.Colors.DEEP_PURPLE_200 if self._event.get("kind") == "camera_down" else ft.Colors.PURPLE_ACCENT_200
            return ft.Container(ft.Column([ft.Icon(ft.Icons.VIDEOCAM_OFF, size=64, color=icon),
                                           ft.Text(self._event.get("message") or "feed interrupted", size=18, color=ft.Colors.WHITE_70),
                                           ft.Text(self.interruption_text(self._event), color=ft.Colors.WHITE_54)],
                                          tight=True, spacing=8, horizontal_alignment=ft.CrossAxisAlignment.CENTER),
                                width=width, height=height, bgcolor=ft.Colors.BLACK, alignment=ft.Alignment.CENTER)
        if not image:
            return ft.Container(ft.Text("no snapshot", color=ft.Colors.WHITE_70), width=width, height=height,
                                bgcolor=ft.Colors.BLACK, alignment=ft.Alignment.CENTER)
        picture = ft.Image(src=image, fit=ft.BoxFit.CONTAIN, width=width, height=height, gapless_playback=True)
        return _ZoomablePicture(picture, width=width, height=height, min_scale=1.0, max_scale=6.0, pan_enabled=True,
                                scale_enabled=True, trackpad_scroll_causes_scale=True,
                                clip_behavior=ft.ClipBehavior.HARD_EDGE)

    def _fit_window(self) -> None:
        """the picture takes most of the window it is shown in"""
        try:
            window_width, window_height = self.page.width, self.page.height
        except (RuntimeError, AttributeError):
            window_width = window_height = None
        window_width = window_width or self.FALLBACK_WINDOW[0]
        window_height = window_height or self.FALLBACK_WINDOW[1]
        self._image_width = round(window_width * self.WIDTH_SHARE)
        self._image_height = round(window_height * self.HEIGHT_SHARE)
        self.content.width = self._image_width
        viewer = self.content.controls[0]
        viewer.width = self._image_width
        viewer.height = self._image_height
        if isinstance(viewer, ft.InteractiveViewer):
            viewer.content.width = self._image_width
            viewer.content.height = self._image_height

    def _refresh(self) -> None:
        try:
            self.page.update()
        except (RuntimeError, AttributeError):
            pass                                # not shown (yet)

    @staticmethod
    def time_text(ts: float) -> str:
        """local time with the day and seconds, as the timeline's position shows it"""
        return datetime.fromtimestamp(ts).strftime("%a %d %b %H:%M:%S")

    @staticmethod
    def duration_text(event: dict) -> str:
        """how long the event went on: 12 s, 3 min 05 s, an event without an end yet is still going on"""
        if not event.get("ended_at"):
            return "going on"
        seconds = max(0, round(event["ended_at"] - event["started_at"]))
        return f"{seconds} s" if seconds < 60 else f"{seconds // 60} min {seconds % 60:02d} s"

    @classmethod
    def interruption_text(cls, event: dict) -> str:
        """under the placeholder of an interrupted feed that has no picture: since when and for how long"""
        since = f"since {cls.time_text(event['started_at'])}"
        return since + (f", {cls.duration_text(event)}" if event.get("ended_at") else ", still going on")

    @staticmethod
    def _detection_details(event: dict) -> list[tuple[str, str]]:
        """#273 how many people were there at once and what else was found (dog 81%, fire, smoke), what was heard"""
        rows = []
        if (event.get("person_count") or 0) > 1:
            rows.append(("People", f"{event['person_count']} at once"))
        found = [b for b in event.get("boxes") or [] if b.get("kind") in ("animal", "fire")]
        if found:
            rows.append(("Found", ", ".join(dict.fromkeys(
                f"{b.get('label') or b['kind']} {round(float(b['score']) * 100)}%" if b.get("score") else b.get("label") or b["kind"]
                for b in found))))
        return rows

    @classmethod
    def summary(cls, event: dict) -> str:
        """one line under a camera's tile: when it happened and how long it went on"""
        return f"{cls.time_text(event['started_at'])}  ({cls.duration_text(event)})"

    def _face_controls(self, number: int, face: dict) -> list[ft.Control]:
        controls = [ft.Text("Face:" if number == 1 else "", color=ft.Colors.GREY_500),
                    ft.Text(f"{face['name']} ({face['group']})" if face.get("name") and face.get("group")
                            else face.get("name") or f"unknown person {number}")]
        if not face.get("name") and self._on_name is not None:
            async def name_clicked(e, face=face):
                self.open = False
                self.page.update()
                await self._on_name(self._event, face)
            controls.append(ft.TextButton("Who is this?", icon=ft.Icons.PERSON_ADD, on_click=name_clicked))
        return controls

    def _close_clicked(self, e) -> None:
        self._playing = False
        self.open = False
        self.page.update()
