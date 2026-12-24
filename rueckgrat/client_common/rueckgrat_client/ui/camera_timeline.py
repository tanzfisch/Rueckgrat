import asyncio
import time
from datetime import date, datetime, time as clock_time
from typing import Callable

import flet as ft
from ..common.i18n import t

from .camera_clip_cache import CameraClipCache
from .camera_categories_dialog import CameraCategoriesDialog
from .camera_filter_dialog import CameraFilterDialog
from .app_dialog import AppDialog
from ..common.camera_alarm_rules import CameraAlarmRules
from .camera_event_dialog import CameraEventDialog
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
    shown, so its cell can go on to the frame of that second. close() stops it for good.
    #305 one slim lane for each camera, stacked, with the camera's name on its left: its merged episodes as the lane's
    background and its events' markers on the lane's lower edge, one playhead down through all lanes, the time axis
    above and below them over the lanes only. the cameras are the ones set_cameras() got (CamerasPage's), and a camera
    only its events know of. "Cameras" in the toolbar chooses which cameras' lanes show: the others' events are left out
    of previous / next, the EVENTS mode and on_show too. the lanes scroll when they are more than fit the height, which
    the divider under the timeline changes by dragging.
    #293 "Types" beside "Cameras" chooses which kinds of events show, in the lanes, previous / next, the EVENTS mode and
    on_show. set_view(LIST) (CamerasPage's List mode) shows the list of the range's events that show instead of the lanes
    and the playback (newest first: when, which camera, its kind's colour, what and how long), as high as it has room,
    a click on one calls on_open_event(event). the range and both filters are the same in both views.
    #294 "Filter" opens the Filter dialog (CameraFilterDialog): three columns of checkboxes, the cameras, the kinds of
    events and the importance (the alarm category of the first alarm rule that matches an event, Unmatched when no rule
    matches). an event shows when its camera, its kind and its importance all show"""

    REAL_TIME, EVENTS = "realtime", "events"
    PRESETS = {"15m": 900, "1h": 3600, "6h": 6 * 3600, "24h": 24 * 3600, "7d": 7 * 24 * 3600}
    DEFAULT_PRESET = "24h"
    SPEEDS = (1, 10, 60, 600)
    TICK_SECONDS = 0.2              # #302 a clip has up to 5 frames a second
    EVENT_SECONDS = 3.0
    HOLD_SECONDS = 10.0
    TIME_FORMAT = "%Y-%m-%d %H:%M"
    LANE_HEIGHT = 26                    # #305 one camera's lane
    LABEL_WIDTH = 112                   # #305 the cameras' names on the left of the lanes
    DEFAULT_LANES = 4                   # #305 lanes shown at most before the height was dragged
    MAX_LANES = 12                      # #305 lanes the dragged height shows at most
    DIVIDER_HEIGHT = 10
    EVENTS_LIMIT = 2000                 # events GET /cameras/events answers at most, oldest first
    EVENTS_STEP_GROWTH = 4              # previous / next beyond the range: a stretch without events lets the next be this much longer
    PAN_FRACTION = 0.1                  # the range moved back or forth by this share of its length
    RESIZE_SETTLE_SECONDS = 0.15        # the lanes are drawn for a new width once the track kept it this long
    LANES, LIST = "lanes", "list"        # #293 the views
    LIST_ROW_HEIGHT = 30
    LIST_TIME_WIDTH = 170
    LIST_CAMERA_WIDTH = 120
    CONTROL_HEIGHT = 40                 # the height of the segmented buttons, the speed pill matches it
    RANGE_FIELD_WIDTH = 230             # From / To: the whole "YYYY-MM-DD HH:MM" beside the calendar icon
    TOOLBAR_RUN_SPACING = 12             # between the rows of controls when they wrap in a narrow window
    POSITION_LABEL_WIDTH = 148
    POSITION_STRIP_HEIGHT = 20
    SPAN_TOP = 2                        # #305 the episode as the lane's background
    SPAN_HEIGHT = 22
    MARKER_HEIGHT = 10                  # the events of all cameras together in the strip above the lanes
    EVENTS_STRIP_HEIGHT = 14
    MARKER_WIDTH = 6
    MAX_MARKERS = 1000
    SPAN_MERGE_GAP = 30.0               # events within this gap (or overlapping) merge into one top-lane episode
    REFRESH_SECONDS = 5.0               # the events are loaded anew this often while the timeline shows
    NOW_SECONDS = 60.0                  # a range ending this close to now counts as ending at now and moves on with it
    PRIORITY = {"motion": 0, "camera_disabled": 0.2, "camera_enabled": 0.2, "animal": 0.5, "barking": 0.8, "person": 1,
                "face": 2, "feed_interrupted": 2, "camera_down": 2.5,
                "baby_cry": 3.5, "alarm": 4.6, "glass_break": 4.8, "fire": 5}      # #273 fire, glass and alarms above all
    GROUP_PRIORITY, UNKNOWN_PRIORITY = 3, 4     # #273 people of a group, above them anybody unknown or in no group
    # #273 a camera whose feed is interrupted (no picture): vivid magenta; one interrupted for its grace time (camera down):
    # dark purple. none of the others' colours (amber, orange, light blue, red for the unknown, a group's own:
    # CameraGroupFields.COLORS)
    # #273 animals teal, fire bright red-orange, breaking glass crimson, an alarm vivid yellow, barking tan, a baby
    # crying rose: none of them like another kind's
    COLORS = {"motion": ft.Colors.AMBER_400, "person": ft.Colors.ORANGE_600, "face": ft.Colors.LIGHT_BLUE_300,
              "feed_interrupted": ft.Colors.PURPLE_ACCENT_400, "camera_down": ft.Colors.DEEP_PURPLE_700,
              "camera_disabled": ft.Colors.GREY_500, "camera_enabled": ft.Colors.GREY_400,
              "animal": ft.Colors.TEAL_400, "fire": "#FF3D00", "glass_break": "#D50000", "alarm": "#FFEA00",
              "barking": ft.Colors.BROWN_300, "baby_cry": ft.Colors.PINK_200}
    SPAN_COLORS = {"motion": ft.Colors.AMBER_100, "person": ft.Colors.ORANGE_100, "face": ft.Colors.LIGHT_BLUE_100,
                   "feed_interrupted": ft.Colors.PURPLE_100, "camera_down": ft.Colors.DEEP_PURPLE_200,
                   "camera_disabled": ft.Colors.GREY_700, "camera_enabled": ft.Colors.GREY_300,
                   "animal": ft.Colors.TEAL_100, "fire": ft.Colors.DEEP_ORANGE_100, "glass_break": ft.Colors.RED_200,
                   "alarm": ft.Colors.YELLOW_100, "barking": ft.Colors.BROWN_100, "baby_cry": ft.Colors.PINK_50}
    KNOWN_COLOR = ft.Colors.GREEN_400           # a group without a colour of its own
    UNKNOWN_COLOR, UNKNOWN_SPAN_COLOR = ft.Colors.RED_400, ft.Colors.RED_100    # #273 not in a group: a potential threat
    GROUP_SPAN_OPACITY = 0.35

    def __init__(self, load_events: Callable[[float, float], list | None], on_show: Callable[[list[dict]], None],
                 now: Callable[[], float] = time.time, on_error: Callable[[str], None] | None = None,
                 cameras: list[dict] | None = None, on_open_event: Callable[[dict], object] | None = None,
                 on_info: Callable[[str], None] | None = None, **kwargs):
        self._load_events = load_events
        self._on_show = on_show
        self._on_error = on_error               # an error as a message box (CamerasPage), None: in the info text
        self._on_info = on_info                 # the info text (loading ...) for the page's status bar, None: in the toolbar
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
        self._width_known = False               # the track's width came from its layout
        self._resize_waiting = False            # a redraw for a new width is waiting for the width to settle
        self._resize_changed = 0.0              # when the width changed last (time.monotonic)
        self._preset: str | None = self.DEFAULT_PRESET
        self._refreshing = False
        self._stepping = False                  # previous / next is looking for an event beyond the range
        self._pick_field: ft.TextField | None = None     # the From or To field whose date and time are being picked
        self._pick_date: date | None = None
        self._range_dialog: AppDialog | None = None  # the custom range dialog, while it is open
        self._range_dialog_shown: AppDialog | None = None   # the one shown last (closed, it may still be mounted)
        self._cameras: list[dict] = []          # #305 the cameras (id, name), in their order
        self._hidden: set[int] = set()          # #305 the cameras unchecked in "Cameras"
        self._lanes_height: float | None = None  # #305 the lanes' height dragged to, None: the default
        self._on_open_event = on_open_event     # #293 a click on an event in the list
        self._hidden_kinds: set[str] = set()    # #293 the kinds unchecked in "Types"
        self._hidden_importances: set[str] = set()   # #294 the importance levels unchecked in the Filter dialog
        self._view = self.LANES                 # #293
        self._rules = CameraAlarmRules()       # #294 the priority-ordered alarm rules, red for an event no rule matches

        self._markers = ft.Stack([])            # #305 every lane's episodes and markers, as drawn (for the tests)
        self._playhead = ft.Container(width=2, top=0, bottom=0, left=0, bgcolor=ft.Colors.RED_400)
        self._labels = ft.Column([], spacing=0, width=theme.scaled(self.LABEL_WIDTH))
        self._lanes = ft.Column([], spacing=0)
        # #305 the names and the lanes side by side in one scrolling column: they scroll together, the playhead with them.
        # only a horizontal drag scrubs, so a vertical one scrolls the lanes
        # the lanes are a child of the stack that is not placed, so they give the stack its height and width (placed from
        # the left and right only they gave it no height, and with every child placed the stack is as high as its parent
        # allows, inside the scrolling view nothing: the lanes vanished). the playhead, placed, is as high as the stack
        self._lanes_wide = ft.Container(self._lanes, width=float("inf"))   # as wide as the track
        self._lanes_stack = ft.Stack([self._lanes_wide, self._playhead], expand=True)
        self._track = ft.GestureDetector(
            content=ft.Container(self._lanes_stack, bgcolor=ft.Colors.GREY_900, border_radius=4, expand=True),
            on_tap_down=self._track_tapped, on_horizontal_drag_update=self._track_dragged,
            on_size_change=self._track_resized, mouse_cursor=ft.MouseCursor.CLICK, expand=True)
        self._lanes_view = ft.Column([ft.Row([self._labels, self._track], spacing=0, vertical_alignment=ft.CrossAxisAlignment.START)],
                                     spacing=0, scroll=ft.ScrollMode.AUTO)
        # the events of all shown cameras together, in a fixed strip above the lanes: its own playhead at the same place
        self._strip_markers = ft.Stack([], expand=True)
        self._strip_playhead = ft.Container(width=2, top=0, bottom=0, left=0, bgcolor=ft.Colors.RED_400)
        self._events_strip = ft.GestureDetector(
            content=ft.Container(ft.Stack([self._strip_markers, self._strip_playhead], expand=True),
                                 height=theme.scaled(self.EVENTS_STRIP_HEIGHT), bgcolor=ft.Colors.GREY_900, border_radius=4,
                                 expand=True),
            on_tap_down=self._track_tapped, on_horizontal_drag_update=self._track_dragged,
            mouse_cursor=ft.MouseCursor.CLICK, expand=True)
        self._events_row = ft.Row([
            ft.Container(ft.Text(t("camera_timeline.events"), size=11, color=ft.Colors.GREY_400), width=theme.scaled(self.LABEL_WIDTH),
                         padding=ft.Padding.only(left=4, right=8), alignment=ft.Alignment.CENTER_LEFT),
            self._events_strip], spacing=0)
        self._start_label = ft.Text("", size=11, color=ft.Colors.GREY_500)
        self._middle_label = ft.Text("", size=11, color=ft.Colors.GREY_500)
        self._end_label = ft.Text("", size=11, color=ft.Colors.GREY_500)
        self._position_label = ft.Text("", size=12, weight=ft.FontWeight.BOLD, text_align=ft.TextAlign.CENTER)
        self._position_badge = ft.Container(self._position_label, width=theme.scaled(self.POSITION_LABEL_WIDTH), left=0, top=0,
                                            alignment=ft.Alignment.CENTER)
        self._position_strip = ft.Container(ft.Stack([self._position_badge], expand=True),
                                            height=self.POSITION_STRIP_HEIGHT, expand=True)
        label_space = ft.Container(width=theme.scaled(self.LABEL_WIDTH))      # #305 over the names' column
        self._position_row = ft.Row([label_space, self._position_strip], spacing=0)
        self._axis_row = ft.Row([ft.Container(width=theme.scaled(self.LABEL_WIDTH)), self._start_label, ft.Container(expand=True),
                                 self._middle_label, ft.Container(expand=True), self._end_label], spacing=0)
        self._info = ft.Text("", size=12, color=ft.Colors.GREY_500)
        self._play_button = ft.IconButton(ft.Icons.PLAY_ARROW, tooltip=t("chat.play"), on_click=lambda e: self.toggle_play())
        self._mode_buttons = ft.SegmentedButton(
            segments=[ft.Segment(self.REAL_TIME, label=t("camera_timeline.real_time"), icon=ft.Icons.SCHEDULE),
                      ft.Segment(self.EVENTS, label=t("camera_timeline.events"), icon=ft.Icons.SKIP_NEXT)],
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
            tooltip=t("camera_timeline.playback_speed"), menu_position=ft.PopupMenuPosition.UNDER)
        # "Filter": one pill that opens the Filter dialog, for which cameras' lanes, which kinds of events and which
        # importance levels show, highlighted while filtered
        self._filter_label = ft.Text(t("camera_filter.title"), size=14)
        self._filter_icon = ft.Icon(ft.Icons.FILTER_LIST, size=18)
        self._filter_button = ft.Container(
            ft.Row([self._filter_icon, self._filter_label], spacing=4, tight=True,
                   alignment=ft.MainAxisAlignment.CENTER, vertical_alignment=ft.CrossAxisAlignment.CENTER),
            height=theme.scaled(self.CONTROL_HEIGHT), padding=ft.Padding.symmetric(horizontal=12),
            border_radius=theme.scaled(self.CONTROL_HEIGHT) / 2, ink=True, on_click=self._filter_clicked,
            tooltip=t("camera_timeline.filter_tooltip"))
        self._filter_dialog: CameraFilterDialog | None = None   # #294 the one opened last
        self._list = ft.Column([], spacing=0, scroll=ft.ScrollMode.AUTO, expand=True)   # #293
        # #305 the divider under the timeline: dragged down, more lanes show, dragged up, fewer
        grip = ft.Container(width=theme.scaled(40), height=4, bgcolor=ft.Colors.GREY_600, border_radius=2)
        self._divider = ft.GestureDetector(
            content=ft.Container(grip, height=self.DIVIDER_HEIGHT, alignment=ft.Alignment.CENTER),
            on_vertical_drag_update=self._divider_dragged,
            mouse_cursor=ft.MouseCursor.RESIZE_UP_DOWN, drag_interval=16)
        self._presets = ft.SegmentedButton(
            segments=[ft.Segment(key, label=key) for key in self.PRESETS], selected=[self.DEFAULT_PRESET],
            allow_empty_selection=True, show_selected_icon=False, on_change=self._preset_changed)
        # the From and To fields of the custom range dialog: a click opens a date picker, then a time picker; typing and
        # Enter still work
        self._start_field = ft.TextField(label=t("alarms.rule.from"), width=theme.scaled(self.RANGE_FIELD_WIDTH), dense=True, on_submit=self._range_submitted,
                                         on_click=self._pick_clicked, tooltip=t("camera_timeline.pick_datetime"),
                                         suffix_icon=ft.Icons.EDIT_CALENDAR, mouse_cursor=ft.MouseCursor.CLICK)
        self._end_field = ft.TextField(label=t("alarms.rule.to"), width=theme.scaled(self.RANGE_FIELD_WIDTH), dense=True, on_submit=self._range_submitted,
                                       on_click=self._pick_clicked, tooltip=t("camera_timeline.pick_datetime"),
                                       suffix_icon=ft.Icons.EDIT_CALENDAR, mouse_cursor=ft.MouseCursor.CLICK)
        # tight, non-scrolling controls inside one wrapping row: side by side in wide mode, wrapping cleanly when narrow
        # (never put an expanding or scrolling child inside a wrapping row: flutter cannot lay that out)
        self._previous_button = ft.IconButton(ft.Icons.SKIP_PREVIOUS, tooltip=t("camera_timeline.prev_event"), on_click=self._previous_clicked)
        self._next_button = ft.IconButton(ft.Icons.SKIP_NEXT, tooltip=t("camera_timeline.next_event"), on_click=self._next_clicked)
        # a custom range is set in a dialog, opened by the calendar button after the presets (highlighted while one shows)
        self._custom_button = ft.IconButton(ft.Icons.DATE_RANGE, selected_icon=ft.Icons.DATE_RANGE, selected=False,
                                            tooltip=t("camera_timeline.custom_range"), on_click=self._custom_clicked)
        # all controls in one wrapping row: side by side in a wide window, each going on to the next line when the window
        # is too narrow (a group row of its own would be clipped there, a wrapping one would take the whole width)
        # the range moved back and forth by a tenth of its length, not past now
        self._back_button = ft.IconButton(ft.Icons.CHEVRON_LEFT, tooltip=t("camera_timeline.range_back"),
                                          on_click=self._back_clicked)
        self._forward_button = ft.IconButton(ft.Icons.CHEVRON_RIGHT, tooltip=t("camera_timeline.range_forward"),
                                             on_click=self._forward_clicked)
        self._toolbar = toolbar = ft.Row([
            self._play_button, self._mode_buttons, self._speed_menu,
            self._previous_button, self._next_button,
            self._filter_button,
            self._presets, self._custom_button,
            self._back_button, self._forward_button,
        ] + ([] if on_info is not None else [self._info]), spacing=8, wrap=True, run_spacing=self.TOOLBAR_RUN_SPACING, vertical_alignment=ft.CrossAxisAlignment.CENTER)
        self._column = ft.Column([
            self._position_row,
            self._events_row,
            self._lanes_view,
            self._divider,          # right below the lanes
            self._list,
            self._axis_row,
            toolbar,
        ], spacing=4, tight=True)
        super().__init__(padding=ft.Padding.only(left=8, right=8, top=6, bottom=2), content=self._column, **kwargs)
        self.set_cameras(cameras or [])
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

    def _visible_events(self) -> list[dict]:
        """#305 the loaded events of the cameras whose lanes show, #293 of the kinds that show, #294 of the importance
        levels that show"""
        return [e for e in self._events if e["camera_id"] not in self._hidden and self._event_shown(e)]

    def active_events(self) -> list[dict]:
        """of each camera the latest event at the playhead (started at or before it, ended at most HOLD_SECONDS before;
        one with a clip from its PRE_ROLL before). #305 only of the cameras whose lanes show"""
        latest: dict[int, dict] = {}
        for event in self._visible_events():
            if event.get("kind") == "camera_disabled":
                start = event["started_at"]
                ended = event.get("ended_at")
                if (ended is None and start <= self._position) or (ended is not None and start <= self._position < ended):
                    latest[event["camera_id"]] = event
                continue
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
        self._show_info("loading ...")
        self._update()
        events = await asyncio.to_thread(self._load_events, self._since, self._until)
        if self._closed:
            return False
        if events is None:
            self._show_error(t("common.hub_no_answer"))
            return False
        self._events = sorted(events, key=lambda e: (e["started_at"], e["id"]))
        if self._current is not None:
            self._current = next((e for e in self._events if e["id"] == self._current["id"]), None)
        self._show_info("")
        self._position = min(max(self._position, self._since), self._until)
        self._draw()
        visible = self._visible_events()
        if show_latest and visible and self._current is None and not self.active_events():
            self.jump(visible[-1])
        else:
            self._show_active(force=True)
        return True

    def _show_info(self, text: str) -> None:
        """the info text (loading ...): in the page's status bar (on_info), else at the end of the toolbar"""
        self._info.value = text
        if self._on_info is not None:
            self._on_info(text)

    def _show_error(self, text: str) -> None:
        """an error: the loading text goes, the error shows as a message box (on_error)"""
        self._show_info("")
        if self._on_error is not None:
            self._on_error(text)
        else:
            self._show_info(text)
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
            if self.ends_at_now() and not self._stepping:
                # a playhead the moving range would push out on the left stays in view: the range stays where it is
                moved = max(self._now(), until)
                if at_end or position >= moved - (until - since):
                    self._until = moved
                    self._since = moved - (until - since)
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
            self._show_info("")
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
        self._range_dialog = AppDialog(fit_width=False,
            modal=False, title=ft.Text(t("camera_timeline.custom_range")),
            content=ft.Column([self._start_field, self._end_field], tight=True, spacing=16,
                              horizontal_alignment=ft.CrossAxisAlignment.CENTER),
            actions=[ft.TextButton(t("common.cancel"), on_click=self._range_cancelled),
                     ft.Button(t("common.apply"), on_click=self._range_submitted)],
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

    async def shift(self, fraction: float) -> bool:
        """the range moved by fraction of its length (negative: back in time), not past now"""
        span = self._until - self._since
        until = min(self._until + fraction * span, self._now())
        if until == self._until:
            return True
        return await self.set_range(until - span, until)

    async def _back_clicked(self, e) -> None:
        await self.shift(-self.PAN_FRACTION)

    async def _forward_clicked(self, e) -> None:
        await self.shift(self.PAN_FRACTION)

    async def set_range(self, since: float, until: float) -> bool:
        if until <= since:
            self._start_field.error_text = self._end_field.error_text = None
            self._show_error(t("camera_timeline.from_before_to"))     # a message box, the range dialog stays open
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
        events = self._visible_events()
        index = self._current_index()
        if index is not None:
            following = events[index + 1] if index + 1 < len(events) else None
        else:
            following = next((e for e in events if self._after_playhead(e)), None)
        if following is None:
            return False
        self.jump(following)
        return True

    def prev_event(self) -> bool:
        events = self._visible_events()
        index = self._current_index()
        if index is not None:
            previous = events[index - 1] if index > 0 else None
        else:
            previous = next((e for e in reversed(events) if self._before_playhead(e)), None)
        if previous is None:
            return False
        self.jump(previous)
        return True

    def _after_playhead(self, event: dict) -> bool:
        """the event is jumped to after where the playhead is (by the time a jump puts it, jump_time)"""
        return self.jump_time(event) > self._position

    def _before_playhead(self, event: dict) -> bool:
        return self.jump_time(event) < self._position

    async def _previous_clicked(self, e) -> None:
        await self.step_event(False)

    async def _next_clicked(self, e) -> None:
        await self.step_event(True)

    async def step_event(self, forward: bool) -> bool:
        """the previous / next event buttons: the event before / after the playhead among the loaded ones that show
        (prev_event / next_event). none there: the nearest one before the range's start / after its end on the hub, the
        range moved to it (the same length, not past now) and the playhead to it. False if there is none, or the hub
        did not answer"""
        if self._closed or self._stepping:
            return False
        self._stepping = True
        try:
            if (self.next_event() if forward else self.prev_event()):
                event = self._current
                if self._since <= self.jump_time(event) <= self._until:
                    return True
                # a loaded event that began before the range (goes on past its end) is jumped to outside it: the range
                # moves to it, so the playhead gets there
            else:
                since, until = self._since, self._until
                found = await self._event_beyond(forward)
                if found is None or self._closed or (self._since, self._until) != (since, until):
                    return False
                event = found
            return await self._show_range_of(event, forward)
        finally:
            self._stepping = False

    async def _show_range_of(self, event: dict, forward: bool) -> bool:
        """the range moved toward the event (_moved_range), its events loaded, the playhead on the event. False if the
        hub did not answer"""
        found = await self._range_around(event, forward)
        if found is None or self._closed:
            return False
        self._move_range_to(self.jump_time(event), forward)
        self._events = sorted(found[1], key=lambda e: (e["started_at"], e["id"]))
        self._current = None
        self._show_info("")
        self._fill_range_fields()
        self.jump(next((e for e in self._events if e["id"] == event["id"]), event))
        self._draw()
        self._show_active(force=True)
        return True

    async def _event_beyond(self, forward: bool) -> dict | None:
        """the nearest event that shows before the range (forward: after it, not past now), with the events of the
        range. the hub is asked for stretches from the range's edge outward, one of the
        range's length first; a stretch without any event lets the next one be EVENTS_STEP_GROWTH times as long, so
        even a short range reaches the beginning (or now) in a few requests. None: none, or the hub did not answer"""
        span = self._until - self._since
        step = span
        edge = self._until if forward else self._since
        loaded = {e["id"] for e in self._events}
        now = self._now()        # once: the clock goes on while the hub answers, the search would never reach it
        while True:
            if forward:
                start, end = edge, min(edge + step, now)
                if start >= end:
                    return None
            else:
                start, end = max(0.0, edge - step), edge
                if end <= 0:
                    return None
            events = await asyncio.to_thread(self._load_events, start, end)
            if events is None:
                self._show_error(t("common.hub_no_answer"))
                return None
            if self._closed:
                return None
            shown = sorted((e for e in events if e["camera_id"] not in self._hidden and self._event_shown(e)),
                           key=lambda e: (e["started_at"], e["id"]))
            if forward:
                # oldest first: the first one after the range is the nearest, also when the answer was cut at the limit
                found = next((e for e in shown if e["id"] not in loaded and self._after_playhead(e)), None)
            else:
                found = next((e for e in reversed(shown) if e["id"] not in loaded and self._before_playhead(e)), None)
            if found is not None:
                return found
            if len(events) >= self.EVENTS_LIMIT and end - start > span:
                # cut at the limit: backward the newest ones nearest the range may be missing, forward the ones after the
                # last one that shows may be. a shorter stretch
                step = max(span, (end - start) / 2)
                continue
            if not events:
                step *= self.EVENTS_STEP_GROWTH
            edge = end if forward else start

    async def _range_around(self, event: dict, forward: bool) -> tuple[dict, list[dict]] | None:
        """the event and the events of the range moved to it (_moved_range)"""
        since, until = self._moved_range(self.jump_time(event), forward)
        events = await asyncio.to_thread(self._load_events, since, until)
        if events is None:
            self._show_error(t("common.hub_no_answer"))
            return None
        return event, events

    def _moved_range(self, at: float, forward: bool) -> tuple[float, float]:
        """the range of the same length moved toward "at" beyond it: by PAN_FRACTION of its length, like the range
        buttons, and at least far enough that "at" is PAN_FRACTION / 2 of the length inside its edge. not past now"""
        span = self._until - self._since
        if forward:
            until = min(max(self._until + span * self.PAN_FRACTION, at + span * self.PAN_FRACTION / 2), self._now())
            until = max(until, self._until)
            return until - span, until
        since = min(self._since - span * self.PAN_FRACTION, at - span * self.PAN_FRACTION / 2)
        return since, since + span

    def _move_range_to(self, at: float, forward: bool) -> None:
        self._since, self._until = self._moved_range(at, forward)
        if not self.ends_at_now():
            self._preset = None
            self._presets.selected = []
            self._custom_button.selected = True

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
        # an event jumped to before the range's start (after its end) has the playhead at that edge
        if self._current is None or min(max(self.jump_time(self._current), self._since), self._until) != self._position:
            return None
        return next((i for i, e in enumerate(self._visible_events()) if e["id"] == self._current["id"]), None)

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
            same_disabled = bool(spans) and (spans[-1]["lead"].get("kind") == "camera_disabled") == (event.get("kind") == "camera_disabled")
            if spans and same_disabled and start <= spans[-1]["ended_at"] + self.SPAN_MERGE_GAP:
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

    # ---------------------------------------------------------------- #305 the cameras' lanes
    def add_toolbar_control(self, control: ft.Control) -> None:
        """a control of the page (the detection boxes toggle) at the end of the toolbar, once"""
        if control not in self._toolbar.controls:
            self._toolbar.controls.append(control)

    def set_cameras(self, cameras: list[dict]) -> None:
        """the cameras (id, name) in their order. a camera unchecked in "Cameras" stays unchecked, a new one shows"""
        self._cameras = [{"id": c["id"], "name": c.get("name") or f"Camera {c['id']}"} for c in cameras]
        self._draw()

    def cameras(self) -> list[dict]:
        """the cameras with a lane: the ones set, then any camera only the loaded events know of"""
        cameras = list(self._cameras)
        known = {c["id"] for c in cameras}
        for event in self._events:
            if event["camera_id"] not in known:
                known.add(event["camera_id"])
                cameras.append({"id": event["camera_id"], "name": f"Camera {event['camera_id']}"})
        return cameras

    def camera_visible(self, camera_id: int) -> bool:
        return camera_id not in self._hidden

    def visible_cameras(self) -> list[dict]:
        """the cameras whose lanes show (checked in "Cameras")"""
        return [c for c in self.cameras() if c["id"] not in self._hidden]

    def set_camera_visible(self, camera_id: int, visible: bool) -> None:
        if visible:
            self._hidden.discard(camera_id)
        else:
            self._hidden.add(camera_id)
        self._cameras_changed()

    def show_all_cameras(self) -> None:
        self._hidden.clear()
        self._cameras_changed()

    def _cameras_changed(self) -> None:
        if self._current is not None and all(e["id"] != self._current["id"] for e in self._visible_events()):
            self._current = None
        self._draw()
        self._show_active(force=True)

    def _lane_height(self) -> float:
        return theme.scaled(self.LANE_HEIGHT)

    def _lanes_bounds(self) -> tuple[float, float]:
        """(lowest, highest) height of the lanes' view: one lane, and all lanes up to MAX_LANES"""
        lane = self._lane_height()
        return lane, max(1, min(len(self.visible_cameras()), self.MAX_LANES)) * lane

    def lanes_height(self) -> float:
        low, high = self._lanes_bounds()
        if self._lanes_height is None:
            wanted = max(1, min(len(self.visible_cameras()), self.DEFAULT_LANES)) * self._lane_height()
        else:
            wanted = self._lanes_height
        return min(max(wanted, low), high)

    def set_lanes_height(self, height: float) -> None:
        low, high = self._lanes_bounds()
        self._lanes_height = min(max(height, low), high)
        self._lanes_view.height = self.lanes_height()
        self._update_control(self._lanes_view)  # only the lanes' view, the lanes themselves stay as they are


    def _divider_dragged(self, e) -> None:
        delta = getattr(e, "primary_delta", None)                  # since the update before
        if delta is not None:
            self.set_lanes_height(self.lanes_height() + delta)     # the divider is under the lanes: down shows more

    def _draw_lanes(self) -> None:
        shown = self._events[-self.MAX_MARKERS:]
        cameras = self.visible_cameras()
        lane_height = self._lane_height()
        labels, lanes, drawn = [], [], []
        divider = ft.Border.only(bottom=ft.BorderSide(1, ft.Colors.GREY_800))
        for camera in cameras:
            events = [e for e in shown if e["camera_id"] == camera["id"] and self._event_shown(e)]
            controls = [self._span(s) for s in self.event_spans(events)]
            drawn += controls
            lanes.append(ft.Container(ft.Stack(controls, expand=True), height=lane_height, border=divider, data=camera["id"]))
            labels.append(ft.Container(
                ft.Text(camera["name"], size=11, color=ft.Colors.GREY_400, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS,
                        no_wrap=True),
                height=lane_height, border=divider, padding=ft.Padding.only(left=4, right=8),
                alignment=ft.Alignment.CENTER_LEFT, tooltip=camera["name"]))
        if not cameras:
            lanes.append(ft.Container(ft.Text(t("camera_timeline.no_cameras"), size=11, color=ft.Colors.GREY_500),
                                      height=lane_height, alignment=ft.Alignment.CENTER))
        strip = [self._marker(e) for c in cameras
                 for e in shown if e["camera_id"] == c["id"] and self._event_shown(e)]
        self._strip_markers.controls = strip
        self._labels.controls = labels
        self._lanes.controls = lanes
        self._markers.controls = drawn + strip
        self._playhead.visible = self._strip_playhead.visible = bool(cameras)
        self._lanes_view.height = self.lanes_height()
        self._fill_filter_button()
        listing = self._view == self.LIST
        self._list.visible = listing
        self._lanes_view.visible = self._position_row.visible = self._axis_row.visible = not listing
        self._events_row.visible = not listing
        self._divider.visible = not listing
        for control in (self._play_button, self._mode_buttons, self._previous_button, self._next_button):
            control.visible = not listing
        self._speed_menu.visible = not listing and self._mode == self.REAL_TIME
        self.expand = True if listing else None         # the list takes the room it has
        self._column.tight = not listing
        if listing:
            self._draw_list()

    # ---------------------------------------------------------------- #293 the kinds of events, the list
    def kinds(self) -> list[str]:
        """the kinds of events "Types" lists: the ones the Alarms dialog names, then any other kind loaded"""
        # #294 faces as known and unknown faces
        kinds = [k for kind in CameraCategoriesDialog.KINDS
                 for k in ((CameraAlarmRules.KNOWN_FACE, CameraAlarmRules.UNKNOWN_FACE) if kind == "face" else (kind,))]
        return kinds + sorted({CameraAlarmRules.kind_of(e) for e in self._events
                               if e.get("kind") and CameraAlarmRules.kind_of(e) not in kinds})

    def _kind_shown(self, event: dict) -> bool:
        """#293 the event's kind is checked in the Filter dialog"""
        return self.kind_visible(CameraAlarmRules.kind_of(event))

    def kind_visible(self, kind: str) -> bool:
        return kind not in self._hidden_kinds

    def kind_text(self, kind: str) -> str:
        return self._kind_text(kind)

    def kind_color(self, kind: str) -> str:
        """the colour dot of a kind in the Filter dialog"""
        return self._rules.kind_color(kind, self._events)

    def _event_shown(self, event: dict) -> bool:
        """#293 the event's kind and #294 its importance are checked in the Filter dialog"""
        return self._kind_shown(event) and self.importance_visible(self.importance_of(event))

    # ---------------------------------------------------------------- #294 the importance of the events
    def importance_of(self, event: dict) -> str:
        """the event's importance: the alarm category of the first alarm rule that matches it, UNMATCHED when no rule
        matches (red)"""
        rule = self._rules.matching_rule(event)
        if rule is None:
            return CameraFilterDialog.UNMATCHED
        return rule.get("category") or "normal"

    def importance_visible(self, level: str) -> bool:
        return level not in self._hidden_importances

    def set_importance_visible(self, level: str, visible: bool) -> None:
        if visible:
            self._hidden_importances.discard(level)
        else:
            self._hidden_importances.add(level)
        self._cameras_changed()

    def show_all_importances(self) -> None:
        self._hidden_importances.clear()
        self._cameras_changed()

    def reset_filters(self) -> None:
        """every camera, kind and importance level shows again"""
        self._hidden.clear()
        self._hidden_kinds.clear()
        self._hidden_importances.clear()
        self._cameras_changed()

    def set_kind_visible(self, kind: str, visible: bool) -> None:
        if visible:
            self._hidden_kinds.discard(kind)
        else:
            self._hidden_kinds.add(kind)
        self._cameras_changed()

    def show_all_kinds(self) -> None:
        self._hidden_kinds.clear()
        self._cameras_changed()


    def view(self) -> str:
        """LANES (the timeline) or LIST"""
        return self._view

    def set_view(self, view: str) -> None:
        self._view = view
        if view == self.LIST:
            self.pause()
        self._draw()

    def list_events(self) -> list[dict]:
        """the events the list shows: the loaded ones of the cameras and kinds that show, newest first"""
        return sorted(self._visible_events(), key=lambda e: (e["started_at"], e["id"]), reverse=True)

    def _list_row(self, event: dict) -> ft.Container:
        names = {c["id"]: c["name"] for c in self.cameras()}
        color, _ = self._event_colors(event)
        grey = ft.Colors.GREY_500
        return ft.Container(
            ft.Row([
                ft.Text(self.format_time(event["started_at"], seconds=True), size=12, width=theme.scaled(self.LIST_TIME_WIDTH),
                        color=grey, no_wrap=True),
                ft.Text(names.get(event["camera_id"], ""), size=12, width=theme.scaled(self.LIST_CAMERA_WIDTH), max_lines=1,
                        overflow=ft.TextOverflow.ELLIPSIS, no_wrap=True),
                ft.Container(width=10, height=10, border_radius=5, bgcolor=color),
                ft.Text(event.get("message") or "event", size=13, expand=True, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS),
                ft.Text(CameraEventDialog.duration_text(event), size=12, color=grey, no_wrap=True),
            ], spacing=10, vertical_alignment=ft.CrossAxisAlignment.CENTER),
            height=theme.scaled(self.LIST_ROW_HEIGHT), padding=ft.Padding.symmetric(horizontal=8),
            border=ft.Border.only(bottom=ft.BorderSide(1, ft.Colors.GREY_800)), data=event, ink=True,
            on_click=lambda e, ev=event: self._list_clicked(ev), tooltip=t("camera_timeline.show_event"))

    def _list_clicked(self, event: dict):
        if self._on_open_event is None:
            return None
        result = self._on_open_event(event)
        if asyncio.iscoroutine(result):
            page = self._page()
            if page is not None:
                async def open_event():
                    await result
                page.run_task(open_event)
            else:
                return result           # not on a page (tests): the caller runs it
        return None

    def _draw_list(self) -> None:
        events = self.list_events()
        self._list.controls = [self._list_row(e) for e in events] or [
            ft.Container(ft.Text(t("camera_timeline.no_events"), size=12, color=ft.Colors.GREY_500), padding=8)]

    def _fill_filter_button(self) -> None:
        """the Filter button: how many cameras, kinds and importance levels are unchecked, highlighted while any is"""
        cameras = self.cameras()
        hidden = (len(cameras) - len(self.visible_cameras())) + len([k for k in self.kinds() if not self.kind_visible(k)]) \
            + len([level for level in CameraFilterDialog.LEVELS if not self.importance_visible(level)])
        self._filter_label.value = "Filter" if hidden == 0 else f"Filter ({hidden})"
        colour = None if hidden == 0 else ft.Colors.LIGHT_BLUE_300
        self._filter_label.color = self._filter_icon.color = colour

    # ---------------------------------------------------------------- #294 the Filter dialog
    def filter_dialog(self) -> CameraFilterDialog | None:
        """the Filter dialog while it is open"""
        return self._filter_dialog

    def _filter_clicked(self, e) -> None:
        self.open_filter_dialog()

    def open_filter_dialog(self) -> None:
        page = self._page()
        if page is None or (self._filter_dialog is not None and self._filter_dialog.open):
            return
        self._filter_dialog = CameraFilterDialog(self, on_dismiss=self._filter_dismissed)
        page.show_dialog(self._filter_dialog)

    def _filter_dismissed(self, e) -> None:
        """closed by Done, Escape or a tap beside it"""
        if getattr(e, "control", None) is self._filter_dialog:
            self._filter_dialog = None

    def _draw(self) -> None:
        self._draw_lanes()
        self._forward_button.disabled = self._until >= self._now()
        self._start_label.value = self.format_time(self._since)
        self._middle_label.value = self.format_time((self._since + self._until) / 2)
        self._end_label.value = self.format_time(self._until)
        self._draw_playhead()

    def position_label_left(self) -> float:
        half = theme.scaled(self.POSITION_LABEL_WIDTH) / 2
        return min(max(0.0, self._x(self._position) - half), max(0.0, self._width - theme.scaled(self.POSITION_LABEL_WIDTH)))

    def _draw_playhead(self) -> None:
        self._playhead.left = self._strip_playhead.left = self.playhead_left()
        self._position_badge.left = self.position_label_left()
        self._position_label.value = self.format_time(self._position, seconds=True)
        self._update()

    def _event_colors(self, event: dict) -> tuple[str, str]:
        """(marker / border, episode fill): the colour of the first alarm rule that matches the event, red when none
        does (#294)"""
        color = self._rules.color(event)
        return color, ft.Colors.with_opacity(self.GROUP_SPAN_OPACITY, color)

    def set_alarm_rules(self, rules: list[dict] | None) -> None:
        """#294 the priority-ordered alarm rules from the hub, drawn anew"""
        self._rules = CameraAlarmRules(rules)
        self._draw()

    @staticmethod
    def _kind_text(kind: str) -> str:
        """#293 what "Types" calls a kind, #294 known and unknown faces"""
        return {CameraAlarmRules.KNOWN_FACE: "Known faces", CameraAlarmRules.UNKNOWN_FACE: "Unknown faces"}.get(
            kind, CameraCategoriesDialog.KINDS.get(kind, kind))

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

    def _update_control(self, control) -> None:
        if self._page() is None:
            return
        try:
            control.update()
        except RuntimeError:
            pass

    def _update(self) -> None:
        if self._page() is None:
            return
        try:
            self.update()
        except RuntimeError:
            pass

    def _track_resized(self, e) -> None:
        """the track's size changed. only another width needs the lanes drawn anew (the divider changes the height
        only). the first width draws at once, a later one once it settled (RESIZE_SETTLE_SECONDS), so dragging the
        window edge does not draw all lanes again for every pixel"""
        width = float(getattr(e, "width", 0) or 0)
        if not width or (self._width_known and abs(width - self._width) < 0.5):
            return
        page = self._page()
        if not self._width_known or page is None:
            self._width_known = True
            self._width = width
            self._draw()
            return
        self._width = width
        self._resize_changed = time.monotonic()
        if not self._resize_waiting:
            self._resize_waiting = True
            page.run_task(self._draw_when_width_settled)

    async def _draw_when_width_settled(self) -> None:
        while not self._closed:
            left = self.RESIZE_SETTLE_SECONDS - (time.monotonic() - self._resize_changed)
            if left <= 0:
                break
            await asyncio.sleep(left)
        self._resize_waiting = False
        if not self._closed:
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
