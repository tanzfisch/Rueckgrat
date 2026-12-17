import asyncio
import time
from datetime import date, datetime, time as clock_time
from typing import Callable

import flet as ft

from .camera_clip_cache import CameraClipCache
from rueckgrat_client.ui import theme


class CameraTimeline(ft.Container):
    """#273 the surveillance app's timeline: the bar at the bottom of the cameras page in Timeline mode. a dark track of
    the range (since .. until) with a marker for each event the camera detection saw (at its start, on the track's lower
    edge, a tap jumps to it) and the playhead, which a tap or drag on the track moves. below it play / pause, the mode
    (REAL_TIME: the playhead runs at speed x real time; EVENTS: it jumps from event to event every EVENT_SECONDS, the
    empty stretches between them skipped), the previous and next event, and the range: a preset (the last 1h, 6h, 24h,
    7d) or its start and end typed in (local time, TIME_FORMAT), and the range moved back and forth by half its length.
    the events come from load_events(since, until) (the hub's GET /cameras/events, run in a thread), what is at the
    playhead goes to on_show(events): of each camera the latest event that started at or before it and ended at most
    HOLD_SECONDS before (a short one would only flash by), every time that changes. an event with a clip (frames) is
    there from the clip's start, PRE_ROLL before its own, and on_show runs on every move of the playhead while one is
    shown, so its cell can go on to the frame of that second. close() stops it for good"""

    REAL_TIME, EVENTS = "realtime", "events"
    PRESETS = {"15m": 900, "1h": 3600, "6h": 6 * 3600, "24h": 24 * 3600, "7d": 7 * 24 * 3600}
    DEFAULT_PRESET = "24h"
    SPEEDS = (1, 10, 60, 600)
    TICK_SECONDS = 0.2              # #302 a clip has up to 5 frames a second
    EVENT_SECONDS = 3.0
    HOLD_SECONDS = 10.0
    TIME_FORMAT = "%Y-%m-%d %H:%M"
    TRACK_HEIGHT = 50
    CONTROL_HEIGHT = 40                 # the height of the segmented buttons, the speed pill matches it
    RANGE_FIELD_WIDTH = 230             # From / To: the whole "YYYY-MM-DD HH:MM" beside the calendar icon
    TOOLBAR_RUN_SPACING = 12             # between the rows of controls when they wrap in a narrow window
    POSITION_LABEL_WIDTH = 148
    POSITION_STRIP_HEIGHT = 20
    SPAN_TOP = 6
    SPAN_HEIGHT = 22
    MARKER_HEIGHT = 12
    MARKER_WIDTH = 6
    MAX_MARKERS = 1000
    SPAN_MERGE_GAP = 30.0               # events within this gap (or overlapping) merge into one top-lane episode
    REFRESH_SECONDS = 5.0               # the events are loaded anew this often while the timeline shows
    NOW_SECONDS = 60.0                  # a range ending this close to now counts as ending at now and moves on with it
    PRIORITY = {"motion": 0, "animal": 0.5, "barking": 0.8, "person": 1, "face": 2, "feed_interrupted": 2, "camera_down": 2.5,
                "baby_cry": 3.5, "alarm": 4.6, "glass_break": 4.8, "fire": 5}      # #273 fire, glass and alarms above all
    GROUP_PRIORITY, UNKNOWN_PRIORITY = 3, 4     # #273 people of a group, above them anybody unknown or in no group
    # #273 a camera whose feed is interrupted (no picture): vivid magenta; one interrupted for its grace time (camera down):
    # dark purple. none of the others' colours (amber, orange, light blue, red for the unknown, a group's own:
    # CameraGroupFields.COLORS)
    # #273 animals teal, fire bright red-orange, breaking glass crimson, an alarm vivid yellow, barking tan, a baby
    # crying rose: none of them like another kind's
    COLORS = {"motion": ft.Colors.AMBER_400, "person": ft.Colors.ORANGE_600, "face": ft.Colors.LIGHT_BLUE_300,
              "feed_interrupted": ft.Colors.PURPLE_ACCENT_400, "camera_down": ft.Colors.DEEP_PURPLE_700,
              "animal": ft.Colors.TEAL_400, "fire": "#FF3D00", "glass_break": "#D50000", "alarm": "#FFEA00",
              "barking": ft.Colors.BROWN_300, "baby_cry": ft.Colors.PINK_200}
    SPAN_COLORS = {"motion": ft.Colors.AMBER_100, "person": ft.Colors.ORANGE_100, "face": ft.Colors.LIGHT_BLUE_100,
                   "feed_interrupted": ft.Colors.PURPLE_100, "camera_down": ft.Colors.DEEP_PURPLE_200,
                   "animal": ft.Colors.TEAL_100, "fire": ft.Colors.DEEP_ORANGE_100, "glass_break": ft.Colors.RED_200,
                   "alarm": ft.Colors.YELLOW_100, "barking": ft.Colors.BROWN_100, "baby_cry": ft.Colors.PINK_50}
    KNOWN_COLOR = ft.Colors.GREEN_400           # a group without a colour of its own
    UNKNOWN_COLOR, UNKNOWN_SPAN_COLOR = ft.Colors.RED_400, ft.Colors.RED_100    # #273 not in a group: a potential threat
    GROUP_SPAN_OPACITY = 0.35

    def __init__(self, load_events: Callable[[float, float], list | None], on_show: Callable[[list[dict]], None],
                 now: Callable[[], float] = time.time, on_error: Callable[[str], None] | None = None, **kwargs):
        self._load_events = load_events
        self._on_show = on_show
        self._on_error = on_error               # an error as a message box (CamerasPage), None: in the info text
        self._now = now
        self._until = now()
        self._since = self._until - self.PRESETS[self.DEFAULT_PRESET]
        self._events: list[dict] = []
        self._position = self._until            # opens at the latest end of the range (now)
        self._current: dict | None = None       # the event jumped to last (prev / next / a marker, the EVENTS mode)
        self._shown: tuple = ()
        self._playing = False
        self._closed = False
        self._mode = self.REAL_TIME
        self._speed = self.SPEEDS[0]
        self._dwell = 0.0
        self._width = 800.0
        self._preset: str | None = self.DEFAULT_PRESET
        self._refreshing = False
        self._pick_field: ft.TextField | None = None     # the From or To field whose date and time are being picked
        self._pick_date: date | None = None
        self._range_dialog: ft.AlertDialog | None = None  # the custom range dialog, while it is open
        self._range_dialog_shown: ft.AlertDialog | None = None   # the one shown last (closed, it may still be mounted)

        self._markers = ft.Stack([], expand=True)
        self._playhead = ft.Container(width=2, top=0, bottom=0, left=0, bgcolor=ft.Colors.RED_400)
        self._track = ft.GestureDetector(
            content=ft.Container(ft.Stack([self._markers, self._playhead], expand=True), height=theme.scaled(self.TRACK_HEIGHT),
                                 bgcolor=ft.Colors.GREY_900, border_radius=4),
            on_tap_down=self._track_tapped, on_horizontal_drag_update=self._track_dragged,
            on_size_change=self._track_resized, mouse_cursor=ft.MouseCursor.CLICK)
        self._start_label = ft.Text("", size=11, color=ft.Colors.GREY_500)
        self._middle_label = ft.Text("", size=11, color=ft.Colors.GREY_500)
        self._end_label = ft.Text("", size=11, color=ft.Colors.GREY_500)
        self._position_label = ft.Text("", size=12, weight=ft.FontWeight.BOLD, text_align=ft.TextAlign.CENTER)
        self._position_badge = ft.Container(self._position_label, width=theme.scaled(self.POSITION_LABEL_WIDTH), left=0, top=0,
                                            alignment=ft.Alignment.CENTER)
        self._position_strip = ft.Container(ft.Stack([self._position_badge], expand=True),
                                            height=self.POSITION_STRIP_HEIGHT)
        self._info = ft.Text("", size=12, color=ft.Colors.GREY_500)
        self._play_button = ft.IconButton(ft.Icons.PLAY_ARROW, tooltip="Play", on_click=lambda e: self.toggle_play())
        self._mode_buttons = ft.SegmentedButton(
            segments=[ft.Segment(self.REAL_TIME, label="Real time", icon=ft.Icons.SCHEDULE),
                      ft.Segment(self.EVENTS, label="Events", icon=ft.Icons.SKIP_NEXT)],
            selected=[self._mode], show_selected_icon=False, on_change=self._mode_changed)
        # a small pill "1x v" without an outline, as tall as the segmented buttons beside it: a Dropdown cannot be that low, its
        # arrow sits in an IconButton of at least 48 x 48
        self._speed_label = ft.Text(f"{self._speed}x", size=14)
        self._speed_menu = ft.PopupMenuButton(
            content=ft.Container(
                ft.Row([self._speed_label, ft.Icon(ft.Icons.ARROW_DROP_DOWN, size=18)], spacing=2, tight=True,
                       alignment=ft.MainAxisAlignment.CENTER, vertical_alignment=ft.CrossAxisAlignment.CENTER),
                height=theme.scaled(self.CONTROL_HEIGHT), padding=ft.Padding.only(left=14, right=8),
                border_radius=theme.scaled(self.CONTROL_HEIGHT) / 2, ink=True),
            items=[ft.PopupMenuItem(content=f"{s}x", height=theme.scaled(40), checked=s == self._speed,
                                    on_click=lambda e, speed=s: self.set_speed(speed)) for s in self.SPEEDS],
            tooltip="Playback speed", menu_position=ft.PopupMenuPosition.UNDER)
        self._presets = ft.SegmentedButton(
            segments=[ft.Segment(key, label=key) for key in self.PRESETS], selected=[self.DEFAULT_PRESET],
            allow_empty_selection=True, show_selected_icon=False, on_change=self._preset_changed)
        # the From and To fields of the custom range dialog: a click opens a date picker, then a time picker; typing and
        # Enter still work
        self._start_field = ft.TextField(label="From", width=theme.scaled(self.RANGE_FIELD_WIDTH), dense=True, on_submit=self._range_submitted,
                                         on_click=self._pick_clicked, tooltip="Click to pick the date and time",
                                         suffix_icon=ft.Icons.EDIT_CALENDAR, mouse_cursor=ft.MouseCursor.CLICK)
        self._end_field = ft.TextField(label="To", width=theme.scaled(self.RANGE_FIELD_WIDTH), dense=True, on_submit=self._range_submitted,
                                       on_click=self._pick_clicked, tooltip="Click to pick the date and time",
                                       suffix_icon=ft.Icons.EDIT_CALENDAR, mouse_cursor=ft.MouseCursor.CLICK)
        # tight, non-scrolling groups inside one wrapping row: side by side in wide mode, wrapping cleanly when narrow
        # (never put an expanding or scrolling child inside a wrapping row: flutter cannot lay that out)
        playback = ft.Row([
            self._play_button, self._mode_buttons, self._speed_menu,
            ft.IconButton(ft.Icons.SKIP_PREVIOUS, tooltip="Previous event", on_click=lambda e: self.prev_event()),
            ft.IconButton(ft.Icons.SKIP_NEXT, tooltip="Next event", on_click=lambda e: self.next_event()),
            self._info,
        ], spacing=8, tight=True, vertical_alignment=ft.CrossAxisAlignment.CENTER)
        # a custom range is set in a dialog, opened by the calendar button after the presets (highlighted while one shows)
        self._custom_button = ft.IconButton(ft.Icons.DATE_RANGE, selected_icon=ft.Icons.DATE_RANGE, selected=False,
                                            tooltip="Custom date range", on_click=self._custom_clicked)
        presets = ft.Row([
            self._presets, self._custom_button,
        ], spacing=8, tight=True, vertical_alignment=ft.CrossAxisAlignment.CENTER)
        toolbar = ft.Row([playback, presets], wrap=True, spacing=16, run_spacing=self.TOOLBAR_RUN_SPACING,
                         vertical_alignment=ft.CrossAxisAlignment.CENTER)
        super().__init__(padding=ft.Padding.only(left=8, right=8, top=6, bottom=12), content=ft.Column([
            self._position_strip,
            self._track,
            ft.Row([self._start_label, ft.Container(expand=True), self._middle_label, ft.Container(expand=True), self._end_label]),
            toolbar,
        ], spacing=4, tight=True), **kwargs)
        self._fill_range_fields()
        self._draw()

    # ---------------------------------------------------------------- state
    def events(self) -> list[dict]:
        return list(self._events)

    def time_range(self) -> tuple[float, float]:
        return self._since, self._until

    def position(self) -> float:
        return self._position

    def is_playing(self) -> bool:
        return self._playing

    def mode(self) -> str:
        return self._mode

    def speed(self) -> int:
        return self._speed

    def current(self) -> dict | None:
        return self._current

    @staticmethod
    def jump_time(event: dict) -> float:
        """#302 where a jump to the event puts the playhead: when the frame its boxes were detected on was taken
        (detected_at), its start for an event stored before that was kept"""
        at = event.get("detected_at")
        return float(at) if isinstance(at, (int, float)) else event["started_at"]

    def active_events(self) -> list[dict]:
        """of each camera the latest event at the playhead (started at or before it, ended at most HOLD_SECONDS before;
        one with a clip from its PRE_ROLL before)"""
        latest: dict[int, dict] = {}
        for event in self._events:
            end = (event.get("ended_at") or event["started_at"]) + self.HOLD_SECONDS
            start = event["started_at"] - (CameraClipCache.PRE_ROLL if event.get("frames") else 0.0)
            if start <= self._position <= end:
                latest[event["camera_id"]] = event
        if self._current is not None and self.jump_time(self._current) == self._position:
            latest[self._current["camera_id"]] = self._current     # the one jumped to, also when its camera had two at once
        return list(latest.values())

    def marker_left(self, event: dict) -> float:
        """where the event's marker is on the track (pixels from its left): at the frame its boxes were detected on
        (#302, jump_time), where a tap jumps to. a merged episode (event_spans) has no detection time: at its start"""
        at = self.jump_time(event) if "id" in event else event["started_at"]
        return self._x(at) - self.MARKER_WIDTH / 2

    def playhead_left(self) -> float:
        return self._x(self._position) - 1

    # ---------------------------------------------------------------- the range
    async def load(self, show_latest: bool = True) -> bool:
        """the range's events from the hub, False if it did not answer. show_latest: when nothing is at the playhead,
        it goes to the latest event, so there is something to see right away"""
        self._info.value = "loading ..."
        self._update()
        events = await asyncio.to_thread(self._load_events, self._since, self._until)
        if self._closed:
            return False
        if events is None:
            self._show_error("the hub did not answer")
            return False
        self._events = sorted(events, key=lambda e: (e["started_at"], e["id"]))
        if self._current is not None:
            self._current = next((e for e in self._events if e["id"] == self._current["id"]), None)
        self._info.value = ""
        self._position = min(max(self._position, self._since), self._until)
        self._draw()
        if show_latest and self._events and self._current is None and not self.active_events():
            self.jump(self._events[-1])
        else:
            self._show_active(force=True)
        return True

    def _show_error(self, text: str) -> None:
        """an error: the loading text goes, the error shows as a message box (on_error)"""
        self._info.value = ""
        if self._on_error is not None:
            self._on_error(text)
        else:
            self._info.value = text
        self._update()

    def remove_event(self, event_id: int) -> bool:
        """#273 a deleted event goes from the track at once (the next refresh does not bring it back: the hub deleted
        it), what is at the playhead is shown anew. False if it was not loaded"""
        events = [e for e in self._events if e["id"] != event_id]
        if len(events) == len(self._events):
            return False
        self._events = events
        if self._current is not None and self._current["id"] == event_id:
            self._current = None
        self._draw()
        self._show_active(force=True)
        return True

    def ends_at_now(self) -> bool:
        """the range ends at (or close to) now: a preset, or typed up to now"""
        return self._preset is not None or self._until >= self._now() - self.NOW_SECONDS

    async def refresh(self) -> bool:
        """the events loaded anew, every REFRESH_SECONDS while the timeline shows. a range ending at now moves on to
        now (the same length), a historical one stays. the playhead stays where it is, unless it was at the end of a
        range ending at now: then it stays at the end. nothing changed: nothing is drawn again"""
        if self._closed or self._refreshing:
            return False
        self._refreshing = True
        try:
            since, until, position = self._since, self._until, self._position
            at_end = position >= until
            if self.ends_at_now():
                self._until = max(self._now(), until)
                self._since = self._until - (until - since)
            events = await asyncio.to_thread(self._load_events, self._since, self._until)
            if self._closed:
                return False
            if events is None:
                self._since, self._until = since, until          # the hub did not answer: as it was
                return False
            events = sorted(events, key=lambda e: (e["started_at"], e["id"]))
            if events == self._events and (self._since, self._until) == (since, until):
                return True
            self._events = events
            if self._current is not None:
                self._current = next((e for e in self._events if e["id"] == self._current["id"]), None)
            self._info.value = ""
            self._position = self._until if at_end and self.ends_at_now() else min(max(position, self._since), self._until)
            if self._current is not None and self.jump_time(self._current) != self._position:
                self._current = None
            self._fill_range_fields()
            self._draw()
            self._show_active(force=True)
            return True
        finally:
            self._refreshing = False

    # ---------------------------------------------------------------- the custom range dialog
    def range_dialog_open(self) -> bool:
        return self._range_dialog is not None

    async def _custom_clicked(self, e) -> None:
        self.open_range_dialog()

    def open_range_dialog(self) -> None:
        """From and To of the range shown, to be changed: Apply shows them, Cancel leaves the range as it is"""
        page = self._page()
        if page is None or self._range_dialog is not None:
            return
        self._fill_range_fields()
        self._range_dialog = ft.AlertDialog(
            modal=False, title=ft.Text("Custom date range"),
            content=ft.Column([self._start_field, self._end_field], tight=True, spacing=16,
                              horizontal_alignment=ft.CrossAxisAlignment.CENTER),
            actions=[ft.TextButton("Cancel", on_click=self._range_cancelled),
                     ft.Button("Apply", on_click=self._range_submitted)],
            actions_alignment=ft.MainAxisAlignment.END, on_dismiss=self._range_dismissed)
        if self._range_dialog is self._range_dialog_shown:
            self._range_dialog.open = True      # closed but not yet removed from the page: shown again
            self._range_dialog.update()
        else:
            self._range_dialog_shown = self._range_dialog
            page.show_dialog(self._range_dialog)

    def _close_range_dialog(self) -> None:
        page = self._page()
        if self._range_dialog is None or page is None:
            return
        dialog, self._range_dialog = self._range_dialog, None
        dialog.open = False         # this dialog, not a picker that may still be closing above it
        try:
            dialog.update()
        except RuntimeError:
            pass

    async def _range_cancelled(self, e) -> None:
        self._close_range_dialog()

    async def _range_dismissed(self, e) -> None:
        """closed from outside (Escape, a tap beside it). a later dialog may already be open: only this one counts"""
        if getattr(e, "control", None) is self._range_dialog:
            self._range_dialog = None

    # ---------------------------------------------------------------- picking the range
    def _field_time(self, field: ft.TextField) -> datetime:
        ts = self.parse_time(field.value or "")
        if ts is None:
            ts = self._since if field is self._start_field else self._until
        return datetime.fromtimestamp(ts)

    async def _pick_clicked(self, e) -> None:
        """From or To clicked: the date first"""
        page = self._page()
        if page is None:
            return
        self._pick_field = e.control
        self._pick_date = None
        current = self._field_time(self._pick_field)
        page.show_dialog(ft.DatePicker(value=current.date(), current_date=datetime.fromtimestamp(self._now()).date(),
                                       help_text=f"{self._pick_field.label}: date", on_change=self._date_picked))

    def _picked_day(self, picked: date | datetime) -> date:
        """the day picked in the date picker. flet sends it back as a UTC datetime (local midnight of the day), so
        east of UTC (NZ) its UTC date is the day before: the local date is the one picked"""
        if isinstance(picked, datetime):
            return (picked.astimezone() if picked.tzinfo is not None else picked).date()
        return picked

    async def _date_picked(self, e) -> None:
        """the date picked: the time next"""
        page = self._page()
        picked = e.control.value
        if page is None or self._pick_field is None or picked is None:
            return
        self._pick_date = self._picked_day(picked)
        current = self._field_time(self._pick_field)
        page.show_dialog(ft.TimePicker(value=clock_time(current.hour, current.minute),
                                       hour_format=ft.TimePickerHourFormat.H24,
                                       help_text=f"{self._pick_field.label}: time", on_change=self._time_picked))

    async def _time_picked(self, e) -> None:
        """the time picked: the field gets it and the range shows"""
        picked = e.control.value
        if self._pick_field is None or self._pick_date is None or picked is None:
            return
        if isinstance(picked, str):
            hour, minute = (int(part) for part in picked.split(":")[:2])
        else:
            hour, minute = picked.hour, picked.minute
        chosen = datetime.combine(self._pick_date, clock_time(hour, minute))
        self._pick_field.value = chosen.strftime(self.TIME_FORMAT)
        self._pick_field, self._pick_date = None, None
        self._update_dialog()       # only the field changes: the range shows on Apply

    async def set_preset(self, key: str) -> bool:
        """the last PRESETS[key] seconds up to now"""
        self._until = self._now()
        self._since = self._until - self.PRESETS[key]
        self._preset = key
        self._presets.selected = [key]
        self._custom_button.selected = False
        self._fill_range_fields()
        self._position = self._until
        return await self.load()

    async def set_range(self, since: float, until: float) -> bool:
        if until <= since:
            self._start_field.error_text = self._end_field.error_text = None
            self._show_error("From must be before To")     # a message box, the range dialog stays open
            return False
        self._since, self._until = since, until
        self._preset = None
        self._presets.selected = []
        self._custom_button.selected = True
        self._fill_range_fields()
        self._position = self._until
        return await self.load()

    def parse_time(self, text: str) -> float | None:
        """a typed time (local, TIME_FORMAT) in unix seconds, None if it is none"""
        try:
            return datetime.strptime(text.strip(), self.TIME_FORMAT).timestamp()
        except ValueError:
            return None

    def format_time(self, ts: float, seconds: bool = False) -> str:
        local = datetime.fromtimestamp(ts)
        return local.strftime("%a %d %b %H:%M:%S") if seconds else local.strftime(self.TIME_FORMAT)

    # ---------------------------------------------------------------- the playhead
    def seek(self, ts: float) -> None:
        self._position = min(max(ts, self._since), self._until)
        if self._current is not None and self.jump_time(self._current) != self._position:
            self._current = None
        self._draw_playhead()
        self._show_active()

    def jump(self, event: dict) -> None:
        """the playhead to the event: to the frame its boxes were detected on (#302, jump_time), it shows"""
        self._current = event
        self._dwell = 0.0
        self._position = min(max(self.jump_time(event), self._since), self._until)
        self._draw_playhead()
        self._show_active()

    def next_event(self) -> bool:
        index = self._current_index()
        if index is not None:
            following = self._events[index + 1] if index + 1 < len(self._events) else None
        else:
            following = next((e for e in self._events if e["started_at"] > self._position), None)
        if following is None:
            return False
        self.jump(following)
        return True

    def prev_event(self) -> bool:
        index = self._current_index()
        if index is not None:
            previous = self._events[index - 1] if index > 0 else None
        else:
            previous = next((e for e in reversed(self._events) if e["started_at"] < self._position), None)
        if previous is None:
            return False
        self.jump(previous)
        return True

    def play(self) -> None:
        if self._closed or self._playing:
            return
        if self._position >= self._until:
            self.seek(self._since)
        self._playing = True
        self._dwell = 0.0
        if self._mode == self.EVENTS and self._current_index() is None and not self.next_event():
            self._playing = False
        self._show_play_state()
        if self._playing and self._page() is not None:
            self._page().run_task(self._run)

    def pause(self) -> None:
        self._playing = False
        self._show_play_state()

    def toggle_play(self) -> None:
        self.pause() if self._playing else self.play()

    def set_mode(self, mode: str) -> None:
        self._mode = mode
        self._mode_buttons.selected = [mode]
        self._speed_menu.visible = mode == self.REAL_TIME
        self._dwell = 0.0
        self._update()

    def set_speed(self, speed: int) -> None:
        self._speed = speed
        self._speed_label.value = f"{speed}x"
        for item, s in zip(self._speed_menu.items, self.SPEEDS):
            item.checked = s == speed
        self._update()

    def tick(self, seconds: float) -> None:
        """seconds of playing went by: REAL_TIME moves the playhead speed times as far, EVENTS goes on to the next
        event after EVENT_SECONDS. at the end of the range or the last event it pauses"""
        if not self._playing:
            return
        if self._mode == self.REAL_TIME:
            self.seek(self._position + seconds * self._speed)
            if self._position >= self._until:
                self.pause()
            return
        self._dwell += seconds
        if self._dwell >= self.EVENT_SECONDS:
            self._dwell = 0.0
            if not self.next_event():
                self.pause()

    def close(self) -> None:
        self._closed = True
        self._playing = False

    # ---------------------------------------------------------------- inside
    async def _run(self):
        while self._playing and not self._closed:
            await asyncio.sleep(self.TICK_SECONDS)
            self.tick(self.TICK_SECONDS)

    def _current_index(self) -> int | None:
        if self._current is None or self.jump_time(self._current) != self._position:
            return None
        return next((i for i, e in enumerate(self._events) if e["id"] == self._current["id"]), None)

    def _show_active(self, force: bool = False) -> None:
        active = self.active_events()
        shown = tuple(sorted((e["camera_id"], e["id"], e.get("message", "")) for e in active))
        if force or shown != self._shown or any(e.get("frames") for e in active):
            self._shown = shown
            self._on_show(active)

    def _x(self, ts: float) -> float:
        span = max(1.0, self._until - self._since)
        return (min(max(ts, self._since), self._until) - self._since) / span * self._width

    def _event_priority(self, event: dict) -> int:
        faces = event.get("faces", [])
        if faces:
            return self.UNKNOWN_PRIORITY if self._uncategorized(event) else self.GROUP_PRIORITY
        return self.PRIORITY.get(event.get("kind"), -1)

    @staticmethod
    def _uncategorized(event: dict) -> bool:
        """#273 one of its faces is unknown or of a person in no group"""
        return any(face.get("group_id") is None for face in event.get("faces", []))

    def event_spans(self, events: list[dict] | None = None) -> list[dict]:
        """merges overlapping or back-to-back events (within SPAN_MERGE_GAP) into top-lane episode blocks;
        each span keeps the highest-priority event (unknown or ungrouped face > grouped face > camera down > face or interrupted
        feed > person > motion) for its colour"""
        source = self._events[-self.MAX_MARKERS:] if events is None else events
        spans: list[dict] = []
        for event in source:
            start = event["started_at"]
            if event.get("ended_at"):
                end = event["ended_at"] if event["ended_at"] > start else start
            else:                               # #302 going on: drawn up to now
                end = max(start, self._now())
            if spans and start <= spans[-1]["ended_at"] + self.SPAN_MERGE_GAP:
                cur = spans[-1]
                cur["ended_at"] = max(cur["ended_at"], end)
                cur["events"].append(event)
                if self._event_priority(event) > self._event_priority(cur["lead"]):
                    cur["lead"] = event
            else:
                spans.append({"started_at": start, "ended_at": end, "lead": event, "events": [event]})
        return spans

    def span_bounds(self, span: dict) -> tuple[float, float]:
        """(left, width) of a merged episode block in the track's top lane"""
        left = self.marker_left(span)
        end = span.get("ended_at")
        if end is None or end <= span["started_at"]:
            return left, float(self.MARKER_WIDTH)
        right = min(self._width, self._x(end))
        return left, max(float(self.MARKER_WIDTH), right - left)

    def _draw(self) -> None:
        shown = self._events[-self.MAX_MARKERS:]
        self._markers.controls = [self._span(s) for s in self.event_spans(shown)] + [self._marker(e) for e in shown]
        self._start_label.value = self.format_time(self._since)
        self._middle_label.value = self.format_time((self._since + self._until) / 2)
        self._end_label.value = self.format_time(self._until)
        self._draw_playhead()

    def position_label_left(self) -> float:
        half = theme.scaled(self.POSITION_LABEL_WIDTH) / 2
        return min(max(0.0, self._x(self._position) - half), max(0.0, self._width - theme.scaled(self.POSITION_LABEL_WIDTH)))

    def _draw_playhead(self) -> None:
        self._playhead.left = self.playhead_left()
        self._position_badge.left = self.position_label_left()
        self._position_label.value = self.format_time(self._position, seconds=True)
        self._update()

    def _event_colors(self, event: dict) -> tuple[str, str]:
        """(marker / border, episode fill): red for anybody unknown or in no group, else the colour of the group of its
        most important face, without faces by its kind"""
        faces = event.get("faces", [])
        if self._uncategorized(event):
            return self.UNKNOWN_COLOR, self.UNKNOWN_SPAN_COLOR
        if faces:
            color = max(faces, key=lambda face: face.get("importance") or 0).get("color") or self.KNOWN_COLOR
            return color, ft.Colors.with_opacity(self.GROUP_SPAN_OPACITY, color)
        kind = event.get("kind")
        return self.COLORS.get(kind, ft.Colors.GREY_400), self.SPAN_COLORS.get(kind, ft.Colors.GREY_200)

    def _event_tooltip(self, event: dict) -> str:
        return f"{self.format_time(event['started_at'], seconds=True)} {event.get('message', '')}"

    def _span(self, span: dict) -> ft.Container:
        lead = span["lead"]
        border_color, fill_color = self._event_colors(lead)
        left, width = self.span_bounds(span)
        count = len(span["events"])
        tip = (f"{self.format_time(span['started_at'], seconds=True)} – "
               f"{self.format_time(span['ended_at'], seconds=True)} · {count} events ({lead.get('message', '')})"
               if count > 1 else self._event_tooltip(lead))
        return ft.Container(left=left, top=self.SPAN_TOP, width=width, height=self.SPAN_HEIGHT, bgcolor=fill_color,
                            border=ft.Border.all(1, border_color), border_radius=2, data=lead,
                            on_click=lambda e, ev=lead: self.jump(ev), tooltip=tip)

    def _marker(self, event: dict) -> ft.Container:
        color, _ = self._event_colors(event)
        return ft.Container(left=self.marker_left(event), bottom=0, width=self.MARKER_WIDTH, height=self.MARKER_HEIGHT,
                            bgcolor=color, border_radius=2, data=event, on_click=lambda e, ev=event: self.jump(ev),
                            tooltip=self._event_tooltip(event))

    def _fill_range_fields(self) -> None:
        """the fields of the custom range dialog show the range (not while it is open: the user may be editing them)"""
        if self._range_dialog is not None:
            return
        self._start_field.value = self.format_time(self._since)
        self._end_field.value = self.format_time(self._until)
        self._start_field.error_text = self._end_field.error_text = None

    def _update_dialog(self) -> None:
        if self._range_dialog is None or self._page() is None:
            return
        try:
            self._range_dialog.update()
        except RuntimeError:
            pass

    def _show_play_state(self) -> None:
        self._play_button.icon = ft.Icons.PAUSE if self._playing else ft.Icons.PLAY_ARROW
        self._play_button.tooltip = "Pause" if self._playing else "Play"
        self._update()

    def _page(self) -> ft.Page | None:
        try:
            return self.page
        except RuntimeError:
            return None

    def _update(self) -> None:
        if self._page() is None:
            return
        try:
            self.update()
        except RuntimeError:
            pass

    def _track_resized(self, e) -> None:
        if getattr(e, "width", 0):
            self._width = float(e.width)
            self._draw()

    def _track_tapped(self, e) -> None:
        self._seek_to_x(e.local_position.x)

    def _track_dragged(self, e) -> None:
        self._seek_to_x(e.local_position.x)

    def _seek_to_x(self, x: float) -> None:
        self.seek(self._since + max(0.0, min(1.0, x / self._width)) * (self._until - self._since))

    def _mode_changed(self, e) -> None:
        selected = list(e.control.selected or [self._mode])
        self.set_mode(selected[0])

    async def _preset_changed(self, e) -> None:
        selected = list(e.control.selected or [])
        key = selected[0] if selected else self._preset      # the preset tapped again: it shows again
        if key is not None:
            await self.set_preset(key)

    async def _range_submitted(self, e) -> None:
        since, until = self.parse_time(self._start_field.value or ""), self.parse_time(self._end_field.value or "")
        self._start_field.error_text = None if since is not None else "YYYY-MM-DD HH:MM"
        self._end_field.error_text = None if until is not None else "YYYY-MM-DD HH:MM"
        if since is None or until is None:
            self._update()
            self._update_dialog()
            return
        await self.set_range(since, until)
        if (self._since, self._until) == (since, until) or self._page() is None:
            self._close_range_dialog()      # shown (also when the hub did not answer), or no page to show the dialog on
        else:
            self._update_dialog()           # From not before To: the error shows as a message box, the dialog stays open
