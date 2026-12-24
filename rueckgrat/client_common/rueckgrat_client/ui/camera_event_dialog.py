import asyncio
import math
from datetime import datetime

import flet as ft

from . import theme
from ..common.i18n import t
from .app_dialog import AppDialog
from .camera_clip_cache import CameraClipCache
from rueckgrat_client.utils.clip_audio_player import ClipAudioPlayer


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
    #308 a face named already gets "Change" instead, to correct it.
    the dialog closes before the naming dialog opens. an event with a clip (frames: 5 a second (#302, before: one) from 5 s before its
    start to 5 s after its end) gets buttons to step through it and play it in real time, the frames come from clip
    (Hub: get_camera_event_frames, get_camera_event_frame) as they are shown. #301 a clip with sound (audio_at) plays it
    along while it plays (Hub: get_camera_event_audio, ClipAudioPlayer), stepping or the playhead moving silences it"""

    IMAGE_WIDTH = 640       # until the dialog is shown and knows the window's size
    IMAGE_HEIGHT = 360
    WIDTH_SHARE = 0.9       # the picture takes most of the window
    HEIGHT_SHARE = 0.66
    FALLBACK_WINDOW = (1280, 800)
    PLAY_SECONDS = 1.0      # a clip whose frames have no times between them: one frame a second, it plays in real time

    def __init__(self, camera_name: str, event: dict, image: bytes | None = None, on_name=None, clip=None, **kwargs):
        self._event = event
        self._on_name = on_name
        self._clip = clip if event.get("frames") else None
        self._frames: list[dict] = []
        self._frame_images: dict[int, bytes] = {}
        self._index = -1
        self._held = False          # #302 stepped or played with its own buttons: its frame stays until the playhead moves
        self._follow_at: float | None = None    # the playhead's time, the frame it shows is where stepping starts
        self._playing = False
        self._sound: ClipAudioPlayer | None = None      # #301 the clip's sound, once loaded
        self._frame_text = ft.Text(t("camera_event.clip_frames", count=event.get('frames', 0)), color=ft.Colors.GREY_500)
        self._play_button = ft.IconButton(ft.Icons.PLAY_ARROW, tooltip=t("camera_event.play_clip"), on_click=self._play_clicked)
        self._clip_row = ft.Row([ft.IconButton(self._beginning_icon(), tooltip=t("camera_event.jump_start"), on_click=self._beginning_clicked),
                                 ft.IconButton(ft.Icons.SKIP_PREVIOUS, tooltip=t("camera_event.prev_frame"), on_click=self._previous_clicked),
                                 self._play_button,
                                 ft.IconButton(ft.Icons.SKIP_NEXT, tooltip=t("camera_event.next_frame"), on_click=self._next_clicked),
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
            actions=[ft.TextButton(t("common.close"), on_click=self._close_clicked)], actions_alignment=ft.MainAxisAlignment.END,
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
        """which frames the clip has (the snapshot stays until one is stepped to or played) and its sound. loaded again
        (grow_clip): the frame shown and a clip playing go on, the sound from the frame shown on"""
        frames = await asyncio.to_thread(self._clip.get_camera_event_frames, self._event["id"])
        if frames:
            self._frames = frames               # a grown clip has more after them: the frame shown keeps its index
            self._follow_playhead()
            if not self._held:
                self._frame_text.value = t("camera_event.clip_frames", count=len(frames)) + self.rate_text(frames)
            self._refresh()
        if frames and self._event.get("audio_at") is not None:
            wav = await asyncio.to_thread(self._clip.get_camera_event_audio, self._event["id"])
            if wav:
                sound, self._sound = self._sound, ClipAudioPlayer(wav, float(self._event["audio_at"]))
                if sound is not None:
                    sound.stop()                # a clip playing plays the new sound on from its next frame

    async def grow_clip(self, event: dict) -> None:
        """the event's clip grew (a long event: the hub stored another chunk, more frames, more sound): its frames and
        sound are loaded again"""
        self._event = event
        if self._clip is not None:
            await self.load_clip()

    def sound(self) -> ClipAudioPlayer | None:
        """#301 the clip's sound, None without one (or while it loads)"""
        return self._sound

    def stop_playing(self) -> None:
        """#301 the clip stops playing, its sound with it (the camera on its own shows another event or none)"""
        if self._playing:
            self._set_playing(False)
        elif self._sound is not None:
            self._sound.stop()

    def follow_playhead(self, at: float, moved: bool) -> None:
        """#302 the playhead is at at: until its buttons step or play the clip, the frame shown is the playhead's, so
        stepping starts from it. the playhead moved: the clip follows it again"""
        self._follow_at = at
        if moved:
            self._held = False
            self.stop_playing()         # #301 the playhead took over: no clip playing, no sound
        self._follow_playhead()

    def clip_frames(self) -> list[dict]:
        """the clip's frames [{id, at}]"""
        return list(self._frames)

    def shown_frame_time(self) -> float | None:
        """#302 when the clip's frame shown was taken, None: none"""
        return self._frames[self._index]["at"] if 0 <= self._index < len(self._frames) else None

    def shown_frame(self) -> bytes | None:
        """the picture of the clip frame it shows, None while it is not loaded"""
        if not self._held or not 0 <= self._index < len(self._frames):
            return None
        return self._frame_images.get(self._frames[self._index]["id"])

    def _follow_playhead(self) -> None:
        if not self._held and self._frames and self._follow_at is not None:
            from .camera_event_cell import CameraEventCell      # the cell imports this dialog
            if CameraEventCell.detection_snapshot_at(self._event, [f["at"] for f in self._frames], self._follow_at):
                self._index = -1                # #302 detected after the clip's cap: the snapshot shows, stepping from it
            else:
                self._index = CameraClipCache.index_at(self._frames, self._follow_at)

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

    @staticmethod
    def rate_text(frames: list[dict]) -> str:
        """#302 ", 5 a second": how many frames a second the clip has, from the median time between its frames (old clips
        one, new ones five), empty with fewer than two frames"""
        gaps = sorted(b["at"] - a["at"] for a, b in zip(frames, frames[1:]) if b["at"] > a["at"])
        return f", {max(1, round(1 / gaps[len(gaps) // 2]))} a second" if gaps else ""

    def _play_seconds(self, index: int) -> float:
        """#302 how long the clip's frame index stays while it plays: until the next frame's time, so a clip plays in
        real time whatever its frame rate (old ones one a second, new ones five)"""
        if not self.PLAY_SECONDS:
            return 0.0                          # tests
        gap = self._frames[index + 1]["at"] - self._frames[index]["at"] if index + 1 < len(self._frames) else 0.0
        return gap if gap > 0 else self.PLAY_SECONDS

    async def _play(self) -> None:
        while self._playing and self.open and self._index < len(self._frames) - 1:
            await self.show_frame(self._index + 1)
            if self._playing and self._sound is not None and not self._sound.is_playing():
                self._sound.play(self._frames[self._index]["at"])   # #301 from the frame shown on, in real time
            if self._index < len(self._frames) - 1:
                await asyncio.sleep(self._play_seconds(self._index))
        self._set_playing(False)

    async def _play_clicked(self, e) -> None:
        if self._playing or not self._frames:
            self._set_playing(False)
            return
        self._held = True
        if self._index >= len(self._frames) - 1:
            self._index = -1                    # from the start again
        self._set_playing(True)
        await self._play()

    @staticmethod
    def _beginning_icon() -> ft.Stack:
        """|<< : a vertical bar and the two left triangles of FAST_REWIND, drawn from Material icons so it has their
        colour and size in both themes. the bar is HORIZONTAL_RULE turned upright and shortened to the triangles'
        height, placed before them with the gap SKIP_PREVIOUS has between its bar and its triangle"""
        unit = theme.scaled(24) / 24            # the clip buttons' icons are 24 px at text size 100 %
        bar = ft.Container(ft.Icon(ft.Icons.HORIZONTAL_RULE, scale=ft.Scale(scale_x=0.75)), rotate=math.pi / 2,
                           left=-9.75 * unit)
        return ft.Stack([bar, ft.Icon(ft.Icons.FAST_REWIND, left=2.5 * unit)], width=24 * unit, height=24 * unit)

    async def _beginning_clicked(self, e) -> None:
        """the clip's first frame again, so it can be played again (stops playing and its sound like stepping)"""
        self._set_playing(False)
        self._held = True
        await self.show_frame(0)

    async def _previous_clicked(self, e) -> None:
        self._set_playing(False)
        self._held = True
        await self.show_frame(self._index - 1)

    async def _next_clicked(self, e) -> None:
        self._set_playing(False)
        self._held = True
        await self.show_frame(self._index + 1)

    def _set_playing(self, playing: bool) -> None:
        self._playing = playing
        if not playing and self._sound is not None:
            self._sound.stop()                  # #301 paused, stepped or at the end: silent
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
        if not image and self._event.get("kind") in ("camera_disabled", "camera_enabled"):
            disabled = self._event.get("kind") == "camera_disabled"
            return ft.Container(ft.Column([ft.Icon(ft.Icons.VIDEOCAM_OFF if disabled else ft.Icons.VIDEOCAM,
                                                   size=64, color=ft.Colors.GREY_500),
                                           ft.Text(self._event.get("message") or ("camera disabled" if disabled else "camera enabled"),
                                                   size=18, color=ft.Colors.WHITE_70),
                                           ft.Text(self.summary(self._event), color=ft.Colors.WHITE_54)],
                                          tight=True, spacing=8, horizontal_alignment=ft.CrossAxisAlignment.CENTER),
                                width=width, height=height, bgcolor=ft.Colors.BLACK, alignment=ft.Alignment.CENTER)
        if not image:
            return ft.Container(ft.Text(t("camera_event.no_snapshot"), color=ft.Colors.WHITE_70), width=width, height=height,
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
        if event.get("transcript"):
            rows.append(("Said", '"' + event["transcript"] + '"'))      # #301 what was said in the clip's sound
        return rows

    @classmethod
    def summary(cls, event: dict) -> str:
        """one line under a camera's tile: when it happened and how long it went on"""
        return f"{cls.time_text(event['started_at'])}  ({cls.duration_text(event)})"

    def _face_controls(self, number: int, face: dict) -> list[ft.Control]:
        controls = [ft.Text("Face:" if number == 1 else "", color=ft.Colors.GREY_500),
                    ft.Text(f"{face['name']} ({face['group']})" if face.get("name") and face.get("group")
                            else face.get("name") or f"unknown person {number}")]
        if self._on_name is not None:
            async def name_clicked(e, face=face):
                self.open = False
                self._refresh()     # #302 not on a page itself under a camera on its own: its details are shown there
                await self._on_name(self._event, face)
            # #308 a face named already (wrong) can be named anew or made unknown again too
            controls.append(ft.TextButton(t("cameras.who_is_this"), icon=ft.Icons.PERSON_ADD, on_click=name_clicked) if not face.get("name")
                            else ft.TextButton(t("camera_event.change"), icon=ft.Icons.EDIT, tooltip=t("camera_event.change_tooltip"),
                                               on_click=name_clicked))
        return controls

    def _close_clicked(self, e) -> None:
        self._playing = False
        if self._sound is not None:
            self._sound.stop()
        self.open = False
        self.page.update()
