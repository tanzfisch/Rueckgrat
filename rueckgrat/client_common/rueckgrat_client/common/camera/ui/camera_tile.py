import asyncio
from typing import Callable

import flet as ft

from ...logger import get_logger
from .camera_boxes import CameraBoxes

logger = get_logger()


class CameraTile(ft.Container):
    """#273 one camera: its live stream (flet-video, mpv with the low-latency profile) and its title. without flet-video
    or when the stream fails it shows a still image every SNAPSHOT_SECONDS instead, from snapshot() (jpeg bytes or None).
    it only plays what it is given: a url, the headers to send (auth) and the certificate to trust (a pinned hub)"""

    SNAPSHOT_SECONDS = 2
    SNAPSHOT_BACKOFF = (2, 5, 15)       # seconds until the next still after 1, 2, 3 and more failed ones in a row
    NO_STILL_STATUS = ("needs login", "no stream found")    # the camera has no stream the hub could take a still from

    def __init__(self, title: str, stream_url: str = "", headers: dict | None = None, ca_file: str = "",
                 snapshot: Callable[[], bytes | None] | None = None, on_click=None, status: str = "",
                 camera_disabled: bool = False, software_video_rendering: bool = False, **kwargs):
        self._stream_url = stream_url
        self._headers = dict(headers or {})
        self._ca_file = ca_file
        self._snapshot = snapshot
        self._polling = False
        self._loop_running = False     # a stills loop is running (it may be stopped and not ended yet)
        self._mounted = False
        self._failures = 0             # failed stills in a row
        self._status_text = status
        self._camera_disabled = bool(camera_disabled)
        self._muted = True
        self._software_video_rendering = bool(software_video_rendering)   # the CPU draws the stream instead of the GPU
        # positioned on all sides by the Stack below: tight constraints, so CONTAIN scales the still up to the tile
        self._image = ft.Image(src=b"", fit=ft.BoxFit.CONTAIN, gapless_playback=True, visible=False,
                               left=0, top=0, right=0, bottom=0)
        self._boxes = CameraBoxes()        # #273 what the detection found in the still, toggled (show_boxes)
        self._status = ft.Text(status, size=12, color=ft.Colors.WHITE_70, visible=bool(status))
        self._video = self._make_video() if (stream_url and not self._camera_disabled) else None
        # a Stack gives its children loose constraints, so each layer is positioned on all sides to fill the tile:
        # otherwise a still image stays at its own pixel size in the top-left corner when the tile is larger
        fill = dict(left=0, top=0, right=0, bottom=0)
        self._disabled_overlay = ft.Container(
            ft.Icon(ft.Icons.VIDEOCAM_OFF, size=64, color=ft.Colors.GREY_500),
            alignment=ft.Alignment.CENTER, visible=self._camera_disabled, **fill,
        )
        layers = [ft.Container(bgcolor=ft.Colors.BLACK, **fill)]
        if self._video:
            self._video.left = self._video.top = self._video.right = self._video.bottom = 0
            layers.append(self._video)
        layers += [
            self._disabled_overlay,        # shown instead of stream/still when the camera is disabled
            self._image,                   # no Container with alignment: it would loosen the constraints again
            self._boxes,                   # over the still, positioned on all sides like it
            ft.Container(
                ft.Column([ft.Text(title, color=ft.Colors.WHITE, weight=ft.FontWeight.BOLD), self._status], spacing=0, tight=True),
                left=8, bottom=6, padding=ft.Padding.symmetric(horizontal=6, vertical=2), border_radius=4,
                bgcolor=ft.Colors.with_opacity(0.5, ft.Colors.BLACK),
            ),
        ]
        super().__init__(content=ft.Stack(layers, expand=True), on_click=on_click, border_radius=6,
                         clip_behavior=ft.ClipBehavior.HARD_EDGE, **kwargs)

    def is_muted(self) -> bool:
        return self._muted

    def set_muted(self, muted: bool):
        """listen to the camera's sound or not. muted from the start, so a grid never plays several cameras at once.
        changes the running player, playback is not restarted"""
        self._muted = bool(muted)
        if self._video is not None:
            # flet-video reads muted only when it creates the player, volume reaches the running player. the player
            # starts at volume 0, so the first unmute (0 -> 100) is a change flet sends (100 is the default volume)
            self._video.volume = 0 if self._muted else 100
            if self._page():
                self._video.update()

    def toggle_mute(self) -> bool:
        """the other state, returned"""
        self.set_muted(not self._muted)
        return self._muted

    def plays_stream(self) -> bool:
        """the live stream is shown, not the stills"""
        return self._video is not None and not self._polling

    def show_still(self, image: bytes | None):
        """#273 a still image instead of the stream (the timeline's event snapshot), None: none any more"""
        if image:
            self._show_snapshot(image)
            return
        self._image.visible = False
        if self._page():
            self.update()

    def shows_still(self) -> bool:
        return bool(self._image.visible)

    def show_boxes(self, boxes: list[dict] | None, faded: bool = False) -> None:
        """#273 the detection's boxes of the still shown now (CameraBoxes), drawn while boxes_showing. faded: the still
        is not the frame they were detected on (#302)"""
        self._boxes.show(boxes, self._image.src if self._image.visible and isinstance(self._image.src, bytes) else None, faded)

    def show_live_boxes(self, boxes: list[dict] | None, picture: bytes | None) -> None:
        """the detection's boxes of the live picture (stream or stills), drawn while boxes_showing, in the same
        style as the timeline's. picture: a still of the camera (JPEG), for where the picture is in the tile (letterboxed
        like the stills, BoxFit.CONTAIN); the still shown now if it shows one"""
        if self._image.visible and isinstance(self._image.src, bytes) and self._image.src:
            picture = self._image.src
        self._boxes.show(boxes if not self._camera_disabled else None, picture)

    def set_boxes_showing(self, showing: bool) -> None:
        self._boxes.set_showing(showing)

    def boxes_overlay(self) -> CameraBoxes:
        return self._boxes

    def set_status(self, status: str):
        self._status.value = status
        self._status.visible = bool(status)
        self._status_text = status
        if self._has_no_stills():
            self._polling = False       # a running loop ends after its current wait
        elif self._video is None or not self._video.visible:
            self._start_snapshots()     # the camera has a stream again: stills again where they were shown
        if self._page():
            self.update()

    def is_camera_disabled(self) -> bool:
        return self._camera_disabled

    def set_camera_disabled(self, disabled: bool) -> None:
        """shows or hides the large centered disabled icon on this tile"""
        self._camera_disabled = bool(disabled)
        self._disabled_overlay.visible = self._camera_disabled
        if self._camera_disabled:
            self._polling = False
            self._image.visible = False
        if self._page():
            self.update()

    def _has_no_stills(self) -> bool:
        """the camera is disabled or its status says it gives no picture: no stills are asked for"""
        return self._camera_disabled or self._status_text in self.NO_STILL_STATUS

    def did_mount(self):
        self._mounted = True
        if self._video is None:
            self._start_snapshots()

    def will_unmount(self):
        self._mounted = False
        self._polling = False

    def _make_video(self):
        try:
            import flet_video as ftv
        except ImportError:
            logger.info("flet-video is not installed: camera stills only")
            return None
        properties = {"profile": "low-latency", "cache": "no", "untimed": "yes"}
        if self._ca_file:
            properties.update({"tls-verify": "yes", "tls-ca-file": self._ca_file})
        return ftv.Video(
            playlist=[ftv.VideoMedia(self._stream_url, http_headers=self._headers)],
            autoplay=True, muted=True, volume=0, controls=None, wakelock=False, expand=True,
            fill_color=ft.Colors.BLACK, fit=ft.BoxFit.CONTAIN,
            configuration=ftv.VideoConfiguration(
                mpv_properties=properties,
                enable_hardware_acceleration=not self._software_video_rendering),   # False: media_kit's S/W rendering
            on_error=self._on_video_error,
        )

    def _on_video_error(self, e):
        logger.warning(f"camera stream failed, showing stills: {getattr(e, 'data', '')}")
        if self._video is not None:
            self._video.visible = False
        self._start_snapshots()

    def _start_snapshots(self):
        page = self._page()
        if self._polling or self._loop_running or self._snapshot is None or page is None or self._has_no_stills():
            return
        self._polling = True
        page.run_task(self._snapshot_loop)      # the image shows with its first bytes (_show_snapshot)

    def _show_snapshot(self, image: bytes):
        """a still image, shown once there is one: flet shows an error box for an image without bytes"""
        self._image.src = image
        self._image.visible = True
        if self._page():
            self.update()

    def _page(self) -> ft.Page | None:
        """the page it is on, None before it is added (flet raises then)"""
        try:
            return self.page
        except RuntimeError:
            return None

    def _snapshot_wait(self) -> float:
        """seconds until the next still: SNAPSHOT_SECONDS after one, longer while they fail (SNAPSHOT_BACKOFF)"""
        if self._failures == 0:
            return self.SNAPSHOT_SECONDS
        return self.SNAPSHOT_BACKOFF[min(self._failures, len(self.SNAPSHOT_BACKOFF)) - 1]

    async def _snapshot_loop(self):
        self._loop_running = True
        try:
            await self._poll_snapshots()
        finally:
            self._loop_running = False
        # stopped by a status without stills, which changed back while it waited: stills again
        if self._mounted and not self._has_no_stills() and (self._video is None or not self._video.visible):
            self._start_snapshots()

    async def _poll_snapshots(self):
        while self._polling:
            image = await asyncio.to_thread(self._snapshot)
            if not self._polling:
                break
            if image:
                self._failures = 0
                self._show_snapshot(image)
            else:
                self._failures += 1
            await asyncio.sleep(self._snapshot_wait())
