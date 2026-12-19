"""#273 the surveillance app's timeline: CameraTimeline (range, markers, playhead, play / pause, real time and event to
event, previous / next) and CamerasPage in Timeline mode (each event in its camera's cell: snapshot and message). no
window, no camera: the controls are never put on a page, the hub is a stand-in"""
import asyncio
import time
from datetime import datetime, time as dtime, timedelta, timezone
from types import SimpleNamespace

import flet as ft
import pytest

from app.utils import Hub
from app.ui.widgets import CamerasPage
from rueckgrat_client.ui.camera_clip_cache import CameraClipCache
from rueckgrat_client.ui.camera_event_cell import CameraEventCell
from rueckgrat_client.ui.camera_event_dialog import CameraEventDialog
from rueckgrat_client.ui.camera_timeline import CameraTimeline
from rueckgrat_client.ui.camera_filter_dialog import CameraFilterDialog
from rueckgrat_client.common.camera.ui.camera_tile import CameraTile

NOW = 1_800_000_000.0
CAMERAS = [{"id": 1, "name": "Master", "status": "ok", "streams": [{"kind": "main", "codec": "h264"}, {"kind": "sub", "codec": "h264"}]},
           {"id": 2, "name": "Door", "status": "ok", "streams": [{"kind": "main", "codec": "h264"}]}]


def event(event_id, camera_id, started, ended=None, kind="motion", message="movement detected", faces=()):
    return {"id": event_id, "camera_id": camera_id, "kind": kind, "started_at": started, "ended_at": ended,
            "label": "", "message": message, "boxes": [], "has_image": True, "faces": list(faces)}


EVENTS = [event(3, 2, NOW - 600, NOW - 590, "person", "person detected"),
          event(1, 1, NOW - 3600, NOW - 3590),
          event(2, 2, NOW - 3600, NOW - 3500, "face", "face detected", faces=[{"id": 7, "box": [0, 0, 1, 1], "score": 0.9, "name": ""}])]


class FakePage:
    def __init__(self):
        self.tasks, self.dialogs = [], []

    def run_task(self, handler, *args):
        self.tasks.append((handler, args))

    def update(self, *controls):
        pass

    def show_dialog(self, dialog):
        dialog.open = True
        self.dialogs.append(dialog)

    def pop_dialog(self):
        opened = [d for d in self.dialogs if getattr(d, "open", False)]
        if opened:
            opened[-1].open = False
            return opened[-1]
        return None

    def run(self):
        """runs the recorded tasks (and the ones they record) one after the other"""
        while self.tasks:
            handler, args = self.tasks.pop(0)
            asyncio.run(handler(*args))


class Loader:
    def __init__(self, events=EVENTS):
        self.events, self.asked = list(events), []

    def __call__(self, since, until):
        self.asked.append((since, until))
        return [dict(e) for e in self.events if e["started_at"] <= until and (e["ended_at"] or e["started_at"]) >= since]


def timeline(events=EVENTS):
    shown = []
    loader = Loader(events)
    line = CameraTimeline(loader, lambda active: shown.append(sorted(e["id"] for e in active)), now=lambda: NOW)
    line.loader, line.shown = loader, shown
    return line


def loaded(events=EVENTS):
    line = timeline(events)
    assert asyncio.run(line.load(show_latest=False))
    return line


########### CameraTimeline
def test_the_last_24_hours_load_sorted_with_a_marker_each():
    line = loaded()
    assert line.time_range() == (NOW - 86400, NOW) and line.loader.asked == [(NOW - 86400, NOW)]
    assert [e["id"] for e in line.events()] == [1, 2, 3] and line.position() == NOW      # at the latest end
    markers = [c for c in line._markers.controls if c.bottom == 0]
    assert len(markers) == 3 and line._info.value == ""
    line._track_resized(SimpleNamespace(width=1000))
    markers = [c for c in line._markers.controls if c.bottom == 0]
    assert line.marker_left(line.events()[2]) == pytest.approx((86400 - 600) / 86400 * 1000 - 3)
    assert markers[2].left == pytest.approx(line.marker_left(line.events()[2]))
    assert markers[1].bgcolor == "#EF5350"                             # #294 no rule matches: red


def test_the_latest_event_shows_when_the_timeline_opens_with_nothing_at_the_playhead():
    line = timeline()
    assert asyncio.run(line.load())
    assert line.current()["id"] == 3 and line.position() == NOW - 600 and line.shown[-1] == [3]
    asyncio.run(line.load())                                          # loaded again: where it is stays
    assert line.current()["id"] == 3
    line.seek(NOW - 100)
    asyncio.run(line.load(show_latest=False))                         # asked not to (the page after naming a face)
    assert line.current() is None
    assert asyncio.run(line.set_preset("15m")) and line.current()["id"] == 3


def test_the_range_has_short_presets():
    assert list(CameraTimeline.PRESETS)[:2] == ["15m", "1h"]
    line = loaded()
    assert asyncio.run(line.set_preset("15m")) and line.time_range() == (NOW - 900, NOW)
    assert [e["id"] for e in line.events()] == [3]
    line.open_range_dialog()
    assert line._start_field.value == line.format_time(NOW - 900)
    asyncio.run(line._preset_changed(SimpleNamespace(control=SimpleNamespace(selected=["6h"]))))
    assert line.time_range() == (NOW - 6 * 3600, NOW)
    asyncio.run(line._preset_changed(SimpleNamespace(control=SimpleNamespace(selected=[]))))   # the same tapped again
    assert line.time_range() == (NOW - 6 * 3600, NOW) and line._presets.selected == ["6h"]


def test_the_controls_wrap_side_by_side_without_expanding_or_scrolling_children():
    """wide windows put playback, filters and scope side by side; in a narrow one each goes on to the next line instead
    of being clipped. no expanding or scrolling child inside the wrapping row"""
    line = loaded()
    column = line.content
    rows = [c for c in column.controls if isinstance(c, ft.Row)]
    assert len(rows) == 4 and not rows[0].wrap and rows[3].wrap      # #305 the position and the events strip are rows too
    toolbar = rows[3]
    assert toolbar.wrap and not toolbar.scroll
    for item in toolbar.controls:
        assert not isinstance(item, ft.Row)                          # no group that would be clipped as a whole
        assert not getattr(item, "expand", None) and not getattr(item, "scroll", None)
    assert line._play_button in toolbar.controls and line._filter_button in toolbar.controls
    assert line._start_field not in toolbar.controls and line._end_field not in toolbar.controls   # in the custom range dialog
    at = toolbar.controls.index(line._presets)
    assert toolbar.controls[at + 1] is line._custom_button           # the calendar button after 7d
    assert line._custom_button.tooltip == "Custom date range" and not line._custom_button.selected


def test_a_hub_that_does_not_answer_keeps_the_events():
    line = loaded()
    line.loader.events = None
    line._load_events = lambda since, until: None
    assert not asyncio.run(line.load()) and len(line.events()) == 3 and "did not answer" in line._info.value


def test_the_playhead_shows_each_cameras_event_while_it_lasts_and_a_little_after():
    line = loaded()
    line.seek(NOW - 3600)
    assert sorted(e["id"] for e in line.active_events()) == [1, 2]
    line.seek(NOW - 3590 + CameraTimeline.HOLD_SECONDS + 1)       # camera 1's ended, camera 2's goes on
    assert [e["id"] for e in line.active_events()] == [2]
    line.seek(NOW - 1000)
    assert line.active_events() == []
    assert line.shown[-3:] == [[1, 2], [2], []]
    line.seek(NOW - 999)
    assert line.shown[-1] == []  and len(line.shown) == 4          # nothing changed: not shown again (1 from load)


def test_the_track_seeks_where_it_is_tapped_and_dragged():
    line = loaded()
    line._track_resized(SimpleNamespace(width=1000))
    line._track_tapped(SimpleNamespace(local_position=SimpleNamespace(x=500)))
    assert line.position() == pytest.approx(NOW - 43200)
    line._track_dragged(SimpleNamespace(local_position=SimpleNamespace(x=2000)))
    assert line.position() == NOW
    assert line.playhead_left() == pytest.approx(999)


def test_next_and_previous_go_through_every_event_also_two_at_the_same_time():
    line = loaded()
    line.seek(NOW - 86400)                          # from the oldest end
    assert line.next_event() and line.current()["id"] == 1 and line.position() == NOW - 3600
    assert line.next_event() and line.current()["id"] == 2 and line.position() == NOW - 3600
    assert [e["id"] for e in line.active_events() if e["camera_id"] == 2] == [2]
    assert line.next_event() and line.current()["id"] == 3
    assert not line.next_event() and line.current()["id"] == 3
    assert line.prev_event() and line.current()["id"] == 2
    assert line.prev_event() and line.prev_event() is False and line.current()["id"] == 1
    line.seek(NOW - 100)
    assert line.current() is None and line.prev_event() and line.current()["id"] == 3


def test_a_marker_jumps_to_its_event():
    line = loaded()
    marker = [c for c in line._markers.controls if c.bottom == 0][2]
    marker.on_click(None)
    assert line.current()["id"] == 3 and line.position() == NOW - 600 and line.shown[-1] == [3]


def test_real_time_moves_the_playhead_at_its_speed_and_stops_at_the_end():
    line = loaded()
    line.seek(NOW - 30)
    line.set_speed(60)
    line.play()
    assert line.is_playing() and line._play_button.icon == ft.Icons.PAUSE
    line.tick(0.25)
    assert line.position() == pytest.approx(NOW - 15)
    line.tick(0.25)
    assert line.position() == NOW and not line.is_playing() and line._play_button.icon == ft.Icons.PLAY_ARROW
    line.play()                                   # from the end: it starts over
    assert line.position() == NOW - 86400 and line.is_playing()
    line.pause()
    line.tick(10)
    assert line.position() == NOW - 86400


def test_events_mode_jumps_from_event_to_event_and_pauses_after_the_last():
    line = loaded()
    line.set_mode(CameraTimeline.EVENTS)
    assert not line._speed_menu.visible
    line.play()
    assert line.current()["id"] == 1                # straight to the first, the empty stretch skipped
    line.tick(CameraTimeline.EVENT_SECONDS - 0.5)
    assert line.current()["id"] == 1
    line.tick(0.5)
    assert line.current()["id"] == 2
    line.tick(CameraTimeline.EVENT_SECONDS)
    line.tick(CameraTimeline.EVENT_SECONDS)
    assert line.current()["id"] == 3 and not line.is_playing()


def test_events_mode_without_events_does_not_play():
    line = loaded([])
    line.set_mode(CameraTimeline.EVENTS)
    line.play()
    assert not line.is_playing() and line._info.value == ""


def test_play_runs_its_ticks_on_the_page(monkeypatch):
    page = FakePage()
    monkeypatch.setattr(CameraTimeline, "page", property(lambda self: page), raising=False)
    line = loaded()
    line.play()
    assert page.tasks == [(line._run, ())]
    line.close()
    assert not line.is_playing()
    asyncio.run(line._run())                     # closed: ends at once


def test_a_preset_is_the_last_hours_up_to_now():
    line = loaded()
    assert asyncio.run(line.set_preset("1h"))
    assert line.loader.asked[-1] == (NOW - 3600, NOW) and line._presets.selected == ["1h"]
    assert [e["id"] for e in line.events()] == [1, 2, 3]
    asyncio.run(line.set_preset("7d"))
    assert line.time_range() == (NOW - 7 * 86400, NOW)


def test_a_typed_range_in_local_time():
    line = loaded()
    start, end = datetime.fromtimestamp(NOW - 1200), datetime.fromtimestamp(NOW - 300)
    line.open_range_dialog()
    line._start_field.value, line._end_field.value = start.strftime("%Y-%m-%d %H:%M"), end.strftime("%Y-%m-%d %H:%M")
    asyncio.run(line._range_submitted(None))
    since, until = line.time_range()
    assert since == start.replace(second=0).timestamp() and until == end.replace(second=0).timestamp()
    assert [e["id"] for e in line.events()] == [3] and line._presets.selected == []
    assert line._custom_button.selected
    line.open_range_dialog()
    line._start_field.value = "yesterday"
    asyncio.run(line._range_submitted(None))
    assert line._start_field.error_text and line.time_range() == (since, until)
    assert not asyncio.run(line.set_range(until, since)) and line.time_range() == (since, until)


########### CamerasPage in Timeline mode
@pytest.fixture
def page(monkeypatch):
    fake = FakePage()
    monkeypatch.setattr(CamerasPage, "page", property(lambda self: fake), raising=False)
    monkeypatch.setattr(Hub, "access_token", "token")
    monkeypatch.setattr(Hub, "surveillance_manage_allowed", True)     # COD-95: the surveillance user of these tests may change it
    monkeypatch.setattr(Hub, "url", "https://hub.invalid", raising=False)
    monkeypatch.setattr(Hub, "get_cameras", classmethod(lambda cls: (list(CAMERAS), True)))
    monkeypatch.setattr(Hub, "get_camera_snapshot", classmethod(lambda cls, camera_id: None))
    # the page's timeline runs on the real clock: the events moved to now
    delta = time.time() - NOW
    fake.loaded = Loader([{**e, "started_at": e["started_at"] + delta, "ended_at": e["ended_at"] and e["ended_at"] + delta}
                          for e in EVENTS])
    fake.at = lambda ts: ts + delta
    fake.images, fake.named, fake.chosen, fake.groups = [], [], [], []
    monkeypatch.setattr(Hub, "get_camera_face_groups", classmethod(lambda cls: list(fake.groups)))
    monkeypatch.setattr(Hub, "get_camera_events", classmethod(lambda cls, since, until, camera_id=None: fake.loaded(since, until)))

    def image(cls, event_id):
        fake.images.append(event_id)
        return f"jpeg-{event_id}".encode()
    monkeypatch.setattr(Hub, "get_camera_event_image", classmethod(image))

    def add_face(cls, name, event_face_id, **group):
        fake.named.append((name, event_face_id))
        fake.chosen.append(group)
        return {"id": 1, "name": name, "event_id": 2}
    monkeypatch.setattr(Hub, "add_camera_face", classmethod(add_face))
    return fake


def managed(page) -> CamerasPage:
    cameras = CamerasPage(lambda: None)
    asyncio.run(cameras.reload())
    return cameras


def body(cameras):
    return cameras.content.controls[1].content


def test_only_the_surveillance_app_has_the_timeline():
    assert CamerasPage(lambda: None)._modes is not None
    assert CamerasPage(manage=False)._modes is None


def test_timeline_mode_shows_every_camera_above_the_timeline(page):
    cameras = managed(page)
    cameras.show_timeline()
    line, grid = body(cameras).controls                                  # the timeline on top
    assert cameras.mode() == CamerasPage.TIMELINE and line is cameras.timeline()
    assert [c.camera_id() for c in grid.controls] == [1, 2] and all(isinstance(c, CameraEventCell) for c in grid.controls)
    assert all(not c.tile().plays_stream() for c in grid.controls)       # stills only, no players
    page.run()                                                           # the events load
    assert len(cameras.timeline().events()) == 3


def test_an_event_shows_its_snapshot_and_message_in_its_cameras_cell(page):
    cameras = managed(page)
    cameras.show_timeline()
    page.run()
    master, door = cameras.timeline_cells()
    assert door.caption() == "person detected" and master.caption() == ""      # opened at the latest event
    assert master.details() == "" and master.caption() == "" and master._caption.value == CameraEventCell.NOTHING
    cameras.timeline().jump(cameras.timeline().events()[0])      # camera 1 (Master): movement
    page.run()                                            # its snapshot from the hub
    assert master.caption() == "movement detected" and master.tile().shows_still()
    assert master.tile()._image.src == b"jpeg-1" and door.caption() == "face detected"
    assert "(10 s)" in master.details() and "(1 min 40 s)" in door.details()
    cameras.timeline().seek(page.at(NOW - 600))
    page.run()
    assert master.caption() == "" and not master.tile().shows_still()
    assert door.caption() == "person detected" and door.tile()._image.src == b"jpeg-3"
    cameras.timeline().seek(page.at(NOW - 3600))
    page.run()
    assert sorted(page.images) == [1, 2, 3]               # a snapshot seen before comes from the cache


def timeline_body(cameras) -> list:
    return body(cameras).controls


def details_texts(cameras) -> list[str]:
    return [t.value for t in cameras._timeline_details.controls if isinstance(t, ft.Text)]


def viewers(control) -> list:
    found = []

    def walk(c):
        if isinstance(c, ft.InteractiveViewer):
            found.append(c)
        children = list(getattr(c, "controls", None) or [])
        if isinstance(getattr(c, "content", None), ft.Control):
            children.append(c.content)
        for child in children:
            walk(child)
    walk(control)
    return found


def test_a_click_on_a_camera_shows_it_on_its_own_inline_with_its_events_details(page, monkeypatch):
    monkeypatch.setattr(CameraEventDialog, "page", property(lambda self: page), raising=False)
    cameras = managed(page)
    cameras.show_timeline()
    page.run()
    master, door = cameras.timeline_cells()
    assert not door.is_zoomable() and viewers(cameras) == []          # the grid does not zoom
    cameras.timeline().seek(page.at(NOW - 3600))
    page.run()
    door._clicked(None)
    assert page.dialogs == []                                         # no overlay dialog
    assert cameras.timeline_camera() == 2
    line, bar, cell, details = timeline_body(cameras)
    assert line is cameras.timeline() and cell is door               # the same cell as in the grid, under the timeline
    assert [c.camera_id() for c in cameras.timeline_cells()] == [1, 2]
    assert door.is_zoomable() and viewers(cameras) == [door._picture.content]
    zoom = door._picture.content
    assert zoom.content is door.tile() and zoom.min_scale == 1.0 and zoom.max_scale >= 4.0
    assert zoom.pan_enabled and zoom.scale_enabled and zoom.trackpad_scroll_causes_scale
    assert door.caption() == "face detected" and door.tile()._image.src == b"jpeg-2"
    assert "Door" in details_texts(cameras) and "1 min 40 s" in details_texts(cameras)
    assert "unknown person 1" in details_texts(cameras)
    button = details.controls[-1]
    asyncio.run(button.on_click(None))
    assert page.dialogs[-1].title.value == "Who is this?"            # naming still asks, in its own dialog


def test_a_camera_without_an_event_can_be_shown_on_its_own_too(page):
    cameras = managed(page)
    cameras.show_timeline()
    page.run()
    master = cameras.timeline_cells()[0]
    master._clicked(None)
    assert cameras.timeline_camera() == 1 and page.dialogs == []
    assert timeline_body(cameras)[2] is master and master.is_zoomable() and cameras._timeline_details is None


def test_back_returns_the_timeline_to_its_grid(page):
    cameras = managed(page)
    cameras.show_timeline()
    page.run()
    cameras.timeline_cells()[1]._clicked(None)
    bar = timeline_body(cameras)[1]
    bar.controls[0].on_click(None)
    assert cameras.timeline_camera() is None and page.dialogs == []
    line, grid = timeline_body(cameras)
    assert [c.camera_id() for c in grid.controls] == [1, 2]
    assert viewers(cameras) == [] and not any(c.is_zoomable() for c in cameras.timeline_cells())


def test_the_playhead_moving_updates_the_details_of_the_camera_on_its_own(page):
    cameras = managed(page)
    cameras.show_timeline()
    page.run()
    cameras.timeline_cells()[1]._clicked(None)
    cameras.timeline().seek(page.at(NOW - 600))
    page.run()
    assert "person detected" in cameras.timeline_cells()[1].caption()
    assert "person detected" in details_texts(cameras) and "unknown person 1" not in details_texts(cameras)
    cameras.timeline().seek(page.at(NOW - 100))
    page.run()
    assert cameras._timeline_details is None and cameras.timeline_camera() == 2


def test_live_and_a_reload_without_that_camera_leave_the_timeline_camera_on_its_own(page, monkeypatch):
    cameras = managed(page)
    cameras.show_timeline()
    page.run()
    cameras.timeline_cells()[1]._clicked(None)
    cameras.show_live()
    assert cameras.timeline_camera() is None and cameras._timeline_single is None
    cameras.show_timeline()
    page.run()
    assert cameras.timeline_camera() is None and len(timeline_body(cameras)[1].controls) == 2
    cameras.timeline_cells()[1]._clicked(None)
    monkeypatch.setattr(Hub, "get_cameras", classmethod(lambda cls: (CAMERAS[:1], True)))
    asyncio.run(cameras.reload())
    page.run()
    assert cameras.timeline_camera() is None
    assert [c.camera_id() for c in timeline_body(cameras)[1].controls] == [1]


def test_an_unnamed_face_can_be_named(page):
    cameras = managed(page)
    cameras.show_timeline()
    page.run()
    door = cameras.timeline_cells()[1]
    cameras.timeline().seek(page.at(NOW - 3600))
    page.run()
    assert door._name_button.visible and door.unnamed_face()["id"] == 7
    asyncio.run(door._name_clicked(None))
    dialog = page.dialogs[-1]
    dialog.content.controls[0].text = "  Ann "
    asyncio.run(dialog.actions[1].on_click(None))
    assert page.named == [("Ann", 7)] and not dialog.open
    assert len(page.loaded.asked) == 2                    # the events again, with the name


def test_back_to_live_stops_the_playback_and_shows_the_live_tiles(page):
    cameras = managed(page)
    cameras.show_timeline()
    page.run()
    cameras.timeline()._playing = True
    cameras.show_live()
    assert cameras.mode() == CamerasPage.LIVE and cameras.timeline() is None and cameras.timeline_cells() == []
    assert not cameras._timeline.is_playing()
    assert all(isinstance(t, CameraTile) for t in body(cameras).controls) and len(body(cameras).controls) == 2


def test_the_mode_buttons_switch(page):
    cameras = managed(page)
    asyncio.run(cameras._mode_changed(SimpleNamespace(control=SimpleNamespace(selected=["timeline"]))))
    assert cameras.mode() == CamerasPage.TIMELINE and cameras._modes.selected == ["timeline"]
    asyncio.run(cameras.reload())                         # Reload keeps the timeline (and loads its events again)
    assert cameras.mode() == CamerasPage.TIMELINE
    asyncio.run(cameras._mode_changed(SimpleNamespace(control=SimpleNamespace(selected=["live"]))))
    assert cameras.mode() == CamerasPage.LIVE


def test_close_stops_the_timeline(page):
    cameras = managed(page)
    cameras.show_timeline()
    cameras.close()
    assert cameras._timeline._closed


def test_timeline_draws_duration_spans_above_start_markers():
    line = loaded([
        event(1, 1, NOW - 600, kind="motion", ended=NOW - 595, message="movement detected"),
        event(2, 1, NOW - 400, kind="person", ended=NOW - 200, message="person detected"),
    ])
    asyncio.run(line.set_preset("15m"))
    spans = [c for c in line._markers.controls if c.top == CameraTimeline.SPAN_TOP]
    markers = [c for c in line._markers.controls if c.bottom == 0]
    assert len(spans) == 2 and len(markers) == 2
    assert spans[1].width > spans[0].width and spans[0].width >= CameraTimeline.MARKER_WIDTH
    assert all(m.width == CameraTimeline.MARKER_WIDTH for m in markers)


def test_timeline_merges_nearby_events_into_one_top_span_with_highest_priority_color():
    line = loaded([
        event(1, 1, NOW - 400, kind="face", ended=NOW - 390, message="face detected"),
        event(2, 1, NOW - 370, kind="motion", ended=NOW - 360, message="movement detected"),
        event(3, 1, NOW - 340, kind="motion", ended=NOW - 330, message="movement detected"),
        event(4, 1, NOW - 100, kind="motion", ended=NOW - 95, message="movement detected"),
    ])
    asyncio.run(line.set_preset("15m"))
    spans = [c for c in line._markers.controls if c.top == CameraTimeline.SPAN_TOP]
    markers = [c for c in line._markers.controls if c.bottom == 0]
    assert len(spans) == 2 and len(markers) == 4
    assert spans[0].bgcolor == ft.Colors.with_opacity(CameraTimeline.GROUP_SPAN_OPACITY, "#EF5350")   # #294 no rule: red
    assert spans[0].width > spans[1].width
    assert markers[0].bgcolor == "#EF5350"
    assert markers[1].bgcolor == "#EF5350"


def test_an_interrupted_feed_has_a_colour_of_its_own_and_outlasts_motion_in_its_episode():
    line = loaded([event(1, 1, NOW - 3000, NOW - 2000, kind="feed_interrupted", message="feed interrupted: stream lost"),
                   event(2, 1, NOW - 2995, NOW - 2990, kind="motion", message="movement detected"),
                   event(3, 1, NOW - 500, None, kind="feed_interrupted", message="feed interrupted: black screen")])
    asyncio.run(line.set_preset("1h"))
    line.set_alarm_rules([{"kind": "feed_interrupted", "color": "#AB47BC", "category": "normal"},   # #294 by rules
                          {"kind": "motion", "color": "#42A5F5", "category": "normal"}])
    colour = "#AB47BC"
    drawn = [c for c in line._markers.controls if c.bottom == 0]
    assert [m.bgcolor for m in drawn] == [colour, "#42A5F5", colour]
    spans = [c for c in line._markers.controls if c.top == CameraTimeline.SPAN_TOP]
    assert [s.bgcolor for s in spans] == [ft.Colors.with_opacity(CameraTimeline.GROUP_SPAN_OPACITY, colour)] * 2   # the motion inside it does not win
    assert line._event_tooltip(line.events()[0]).endswith("feed interrupted: stream lost")
    assert line._event_tooltip(line.events()[2]).endswith("feed interrupted: black screen")


def test_camera_down_has_its_own_colour_and_wins_an_episode_over_an_interrupted_feed_and_motion():
    line = loaded([event(1, 1, NOW - 3000, NOW - 2500, kind="feed_interrupted", message="feed interrupted: stream lost"),
                   event(2, 1, NOW - 2490, NOW - 2000, kind="camera_down", message="camera down: stream lost"),
                   event(3, 1, NOW - 2480, NOW - 2470, kind="motion", message="movement detected"),
                   event(4, 1, NOW - 500, None, kind="camera_down", message="camera down: black screen")])
    asyncio.run(line.set_preset("1h"))
    line.set_alarm_rules([{"kind": "feed_interrupted", "color": "#AB47BC", "category": "normal"},   # #294 by rules
                          {"kind": "camera_down", "color": "#FF6600", "category": "important"},
                          {"kind": "motion", "color": "#42A5F5", "category": "normal"}])
    magenta, purple = "#AB47BC", "#FF6600"
    drawn = [c for c in line._markers.controls if c.bottom == 0]
    assert [m.bgcolor for m in drawn] == [magenta, purple, "#42A5F5", purple]
    spans = [c for c in line._markers.controls if c.top == CameraTimeline.SPAN_TOP]
    assert [s.bgcolor for s in spans] == [ft.Colors.with_opacity(CameraTimeline.GROUP_SPAN_OPACITY, purple)] * 2
    assert line._event_priority(line.events()[1]) > line._event_priority(line.events()[0])
    assert line._event_tooltip(line.events()[1]).endswith("camera down: stream lost")
    assert line._event_tooltip(line.events()[3]).endswith("camera down: black screen")


def test_position_label_sits_above_track_and_follows_playhead():
    line = loaded()
    assert line.content.controls[0] is line._position_row and line._position_strip in line._position_row.controls
    assert line.content.controls[1] is line._events_row and line.content.controls[2] is line._lanes_view
    assert line._track in line._lanes_view.controls[0].controls
    line._track_resized(SimpleNamespace(width=1000))
    line.seek(NOW - 86400)
    assert line._position_badge.left == 0.0
    line.seek(NOW - 43200)
    assert line._position_badge.left == pytest.approx(500.0 - CameraTimeline.POSITION_LABEL_WIDTH / 2)
    line.seek(NOW)
    assert line._position_badge.left == pytest.approx(1000.0 - CameraTimeline.POSITION_LABEL_WIDTH)



class FakeClip:
    """the Hub's clip of an event: three frames, each a second apart"""

    def __init__(self):
        self.asked = []

    def get_camera_event_frames(self, event_id):
        return [{"id": 11, "at": NOW - 10}, {"id": 12, "at": NOW - 9}, {"id": 13, "at": NOW - 8}]

    def get_camera_event_frame(self, event_id, frame_id):
        self.asked.append(frame_id)
        return f"frame-{frame_id}".encode()


def test_an_event_with_a_clip_steps_and_plays_through_its_frames(page, monkeypatch):
    monkeypatch.setattr(CameraEventDialog, "page", property(lambda self: page), raising=False)
    monkeypatch.setattr(CameraEventDialog, "PLAY_SECONDS", 0)
    clip = FakeClip()
    dialog = CameraEventDialog("Door", {**event(5, 2, NOW - 5, NOW - 3), "frames": 3}, b"snap", clip=clip)
    beginning, previous, play, following, label = dialog.content.controls[1].controls
    asyncio.run(dialog.load_clip())
    assert dialog.content.controls[0].src == b"snap" and dialog.frame_index() == -1 and "3 frames" in label.value
    asyncio.run(following.on_click(None))
    assert dialog.frame_index() == 0 and dialog.content.controls[0].src == b"frame-11" and label.value.startswith("1/3")
    asyncio.run(previous.on_click(None))
    assert dialog.frame_index() == 0
    dialog.open = True                                        # shown (page.show_dialog): it plays while open
    asyncio.run(play.on_click(None))                          # plays to the last frame, then stops
    assert dialog.frame_index() == 2 and dialog.content.controls[0].src == b"frame-13"
    assert play.icon == ft.Icons.PLAY_ARROW and clip.asked == [11, 12, 13]
    asyncio.run(play.on_click(None))                          # from the start again, the frames come from the cache
    assert dialog.frame_index() == 2 and clip.asked == [11, 12, 13]


def test_a_clip_without_a_snapshot_takes_its_place_and_no_clip_shows_no_buttons(page, monkeypatch):
    monkeypatch.setattr(CameraEventDialog, "page", property(lambda self: page), raising=False)
    dialog = CameraEventDialog("Door", {**event(5, 2, NOW - 5, NOW - 3), "frames": 3}, None, clip=FakeClip())
    asyncio.run(dialog.load_clip())
    asyncio.run(dialog.show_frame(1))
    assert isinstance(dialog.content.controls[0], ft.Image) and dialog.content.controls[0].src == b"frame-12"
    plain = CameraEventDialog("Door", event(5, 2, NOW - 5, NOW - 3), b"snap", clip=FakeClip())
    icons = [c.icon for row in plain.content.controls[1:] if isinstance(row, ft.Row) for c in row.controls
             if isinstance(c, ft.IconButton)]
    assert ft.Icons.SKIP_NEXT not in icons


########### the timeline's cells play the clips of the events
def clip_events(page, monkeypatch, frames=15, has_clip=True):
    """one event of the Door camera, 4 s long, with a clip of frames (a second apart, from 5 s before its start: ids
    100 ..) the Hub serves: page.frames_asked the lists, page.frame_asked the frames fetched"""
    start = page.at(NOW - 600)
    page.start = start
    page.loaded = Loader([{**event(5, 2, start, start + 4), "frames": frames}])
    page.frames_asked, page.frame_asked = [], []

    def get_frames(cls, event_id):
        page.frames_asked.append(event_id)
        return [{"id": 100 + i, "at": start + (i - 5)} for i in range(frames)] if has_clip else []

    def get_frame(cls, event_id, frame_id):
        page.frame_asked.append(frame_id)
        return f"frame-{frame_id}".encode()
    monkeypatch.setattr(Hub, "get_camera_event_frames", classmethod(get_frames))
    monkeypatch.setattr(Hub, "get_camera_event_frame", classmethod(get_frame))
    cameras = managed(page)
    cameras.show_timeline()
    page.run()
    return cameras, cameras.timeline_cells()[1]         # the Door camera


def shown_at(page, cameras, cell, ts):
    cameras.timeline().seek(ts)
    page.run()
    return cell.tile()._image.src


def test_the_clip_frame_of_a_second_is_the_latest_one_taken_at_or_before_it():
    frames = [{"id": 1, "at": 10.0}, {"id": 2, "at": 11.0}, {"id": 3, "at": 12.0}]
    assert CameraClipCache.index_at(frames, 11.0) == 1 and CameraClipCache.index_at(frames, 11.9) == 1
    assert CameraClipCache.index_at(frames, 9.0) == 0 and CameraClipCache.index_at(frames, 99.0) == 2
    assert CameraClipCache.index_at([], 11.0) == -1


def test_an_event_with_a_clip_is_at_the_playhead_from_its_pre_roll_on():
    clip = {**event(5, 2, NOW - 100, NOW - 96), "frames": 15}
    plain = event(6, 1, NOW - 100, NOW - 96)
    line = loaded([clip, plain])
    line.seek(NOW - 104)
    assert [e["id"] for e in line.active_events()] == [5]       # the pre-roll: the clip has begun, the plain event not
    line.seek(NOW - 100)
    assert sorted(e["id"] for e in line.active_events()) == [5, 6]
    line.seek(NOW - 106)
    assert line.active_events() == []
    line.shown.clear()
    for step in range(4):                                       # a clip's cell is told on every move, a plain one's not
        line.seek(NOW - 104 + step * 0.25)
    assert len(line.shown) == 4
    line.seek(NOW - 100 + 20)
    line.shown.clear()
    line.seek(NOW - 100 + 20.25)
    assert line.shown == []


def test_a_cell_plays_the_clip_with_the_playhead_and_fetches_every_frame_once(page, monkeypatch):
    cameras, door = clip_events(page, monkeypatch)
    start = page.start
    assert page.frames_asked == [5] and door.caption() == "movement detected"
    assert door.tile()._image.src == b"frame-105"                   # opened at the event's start: the frame of that second
    assert shown_at(page, cameras, door, start - 5) == b"frame-100"          # pre-roll
    assert shown_at(page, cameras, door, start + 2.5) == b"frame-107"        # during the event
    assert shown_at(page, cameras, door, start + 4 + 3) == b"frame-112"      # post-roll
    shown = []
    for step in range(60):                                          # playing at 1x: a tick every quarter of a second
        shown.append(shown_at(page, cameras, door, start - 5 + step * 0.25))
    assert [s for i, s in enumerate(shown) if i == 0 or s != shown[i - 1]] == [f"frame-{100 + i}".encode() for i in range(15)]
    asked = list(page.frame_asked)
    assert len(asked) == len(set(asked)) and page.frames_asked == [5]
    for step in range(60):                                          # and again, and backwards: all from the cache
        shown_at(page, cameras, door, start + 9 - step * 0.25)
    assert page.frame_asked == asked and page.frames_asked == [5]
    assert shown_at(page, cameras, door, start + 3) == b"frame-108"          # fast forward lands on the frame of its second
    assert shown_at(page, cameras, door, start + 8) == b"frame-113"


def test_an_event_without_a_clip_keeps_its_snapshot(page, monkeypatch):
    cameras, door = clip_events(page, monkeypatch, frames=0)
    assert door.tile()._image.src == b"jpeg-5"
    assert shown_at(page, cameras, door, page.start + 2) == b"jpeg-5"
    assert page.frames_asked == [] and page.frame_asked == []
    cameras, door = clip_events(page, monkeypatch, has_clip=False)    # it says it has one, the hub has none (yet)
    for step in range(8):
        assert shown_at(page, cameras, door, page.start + step) == b"jpeg-5"
    assert page.frames_asked == [5] and page.frame_asked == []        # asked once, not on every tick


def test_a_late_frame_never_overwrites_a_newer_playhead(page, monkeypatch):
    cameras, door = clip_events(page, monkeypatch)
    page.frame_asked.clear()
    cameras.timeline().seek(page.start - 5)
    cameras.timeline().seek(page.start + 2.5)
    cameras.timeline().seek(page.start + 6)
    while page.tasks:                                                # the answers come in the opposite order
        handler, args = page.tasks.pop(-1)
        asyncio.run(handler(*args))
        assert door.tile()._image.src not in (b"frame-100", b"frame-107") or not page.tasks
    assert door.tile()._image.src == b"frame-111"
    cameras.show_live()                                              # a frame arriving after the timeline went does nothing
    assert asyncio.run(cameras._load_clip(5, 105)) is None and cameras.timeline_cells() == []


########### the timeline refreshes itself
def ticking(line, clock):
    line._now = lambda: clock[0]
    return line


def test_a_refresh_moves_a_range_ending_at_now_on_and_keeps_the_playhead():
    clock = [NOW]
    line = ticking(loaded(), clock)
    line.seek(NOW - 3000)
    since, until = line.time_range()
    clock[0] = NOW + 300
    line.loader.events.append(event(4, 1, NOW + 100, NOW + 110))
    assert asyncio.run(line.refresh())
    assert line.time_range() == (since + 300, until + 300) and line.position() == NOW - 3000
    assert 4 in [e["id"] for e in line.events()] and line.loader.asked[-1] == (since + 300, until + 300)
    assert line._end_field.value == line.format_time(until + 300)
    line.seek(line.time_range()[1])                          # at the end: it stays at the end (now)
    clock[0] = NOW + 600
    asyncio.run(line.refresh())
    assert line.position() == NOW + 600 == line.time_range()[1]


def test_a_refresh_leaves_a_historical_range_and_its_playhead_alone():
    clock = [NOW]
    line = ticking(timeline(), clock)
    asyncio.run(line.set_range(NOW - 7200, NOW - 3600))
    line.seek(NOW - 3600)                                    # at the end of the historical range
    line.loader.events.append(event(4, 1, NOW - 5000, NOW - 4990))
    asyncio.run(line.refresh())
    assert line.time_range() == (NOW - 7200, NOW - 3600) and line.position() == NOW - 3600
    assert 4 in [e["id"] for e in line.events()]


def test_a_refresh_without_changes_draws_nothing_again_and_a_silent_hub_keeps_the_range():
    clock = [NOW]
    line = ticking(loaded(), clock)
    shown = len(line.shown)
    assert asyncio.run(line.refresh()) and len(line.shown) == shown      # same events, same range
    before = line.time_range()
    clock[0] = NOW + 60
    line.loader.__call__ = None
    line._load_events = lambda since, until: None
    assert not asyncio.run(line.refresh()) and line.time_range() == before


def test_the_timeline_refreshes_itself_and_has_no_reload_button(page, monkeypatch):
    cameras = managed(page)
    assert cameras._reload.visible
    cameras.show_timeline()
    page.run()
    assert not cameras._reload.visible                       # the timeline refreshes itself
    assert not cameras._refreshing                           # (the loop only runs on a real page)
    calls = []

    async def refresh():
        calls.append(cameras.mode())
        if len(calls) == 2:
            cameras.show_live()
    monkeypatch.setattr(cameras.timeline(), "refresh", refresh)
    monkeypatch.setattr(CameraTimeline, "REFRESH_SECONDS", 0)
    cameras._unmounted = False
    asyncio.run(cameras._auto_refresh())
    assert calls == [CamerasPage.TIMELINE, CamerasPage.TIMELINE] and cameras._reload.visible


########### picking From and To with a date and a time
def test_clicking_from_or_to_picks_a_date_then_a_time_into_the_field(monkeypatch):
    fake = FakePage()
    monkeypatch.setattr(CameraTimeline, "page", property(lambda self: fake), raising=False)
    line = loaded()
    line.open_range_dialog()
    dialog = fake.dialogs[-1]
    asyncio.run(line._start_field.on_click(SimpleNamespace(control=line._start_field)))
    dates = fake.dialogs[-1]
    start = datetime.fromtimestamp(line.time_range()[0])
    assert isinstance(dates, ft.DatePicker) and dates.value == datetime.fromtimestamp(line.time_range()[0]).date()
    day = (start - timedelta(days=1)).date()
    dates.value = day
    asyncio.run(dates.on_change(SimpleNamespace(control=dates)))
    times = fake.dialogs[-1]
    assert isinstance(times, ft.TimePicker) and (times.value.hour, times.value.minute) == (start.hour, start.minute)
    times.value = dtime(8, 15)
    asyncio.run(times.on_change(SimpleNamespace(control=times)))
    since = datetime.combine(day, dtime(8, 15)).timestamp()
    assert line._start_field.value == datetime.fromtimestamp(since).strftime("%Y-%m-%d %H:%M")
    assert line.time_range()[1] == NOW and line._presets.selected == ["24h"]    # not before Apply
    assert dialog.open and line.range_dialog_open()

    asyncio.run(line._end_field.on_click(SimpleNamespace(control=line._end_field)))
    dates = fake.dialogs[-1]
    dates.value = datetime.combine(day, dtime(0, 0))    # a datetime works as well
    asyncio.run(dates.on_change(SimpleNamespace(control=dates)))
    times = fake.dialogs[-1]
    times.value = "09:30"
    asyncio.run(times.on_change(SimpleNamespace(control=times)))
    assert line._end_field.value == datetime.combine(day, dtime(9, 30)).strftime("%Y-%m-%d %H:%M")
    assert line.time_range()[1] == NOW
    asyncio.run(dialog.actions[1].on_click(None))                           # Apply
    assert datetime.fromtimestamp(line.time_range()[0]) == datetime.combine(day, dtime(8, 15))
    assert datetime.fromtimestamp(line.time_range()[1]) == datetime.combine(day, dtime(9, 30))
    assert not dialog.open and not line.range_dialog_open()
    assert line._presets.selected == [] and line._custom_button.selected


@pytest.fixture
def nz_time(monkeypatch):
    """the process in NZ time (UTC+13 in December) for one test, the old zone afterwards"""
    monkeypatch.setenv("TZ", "Pacific/Auckland")
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()


@pytest.mark.parametrize("field", ["_start_field", "_end_field"])
def test_date_picker_utc_value_gives_the_local_day(monkeypatch, nz_time, field):
    fake = FakePage()
    monkeypatch.setattr(CameraTimeline, "page", property(lambda self: fake), raising=False)
    line = loaded()
    line.open_range_dialog()
    target = getattr(line, field)
    asyncio.run(target.on_click(SimpleNamespace(control=target)))
    dates = fake.dialogs[-1]
    dates.value = datetime(2026, 12, 23, 11, 0, tzinfo=timezone.utc)    # flet 1.0.4: 24.12.2026 picked in NZ, as UTC
    asyncio.run(dates.on_change(SimpleNamespace(control=dates)))
    times = fake.dialogs[-1]
    times.value = dtime(23, 45)
    asyncio.run(times.on_change(SimpleNamespace(control=times)))
    assert target.value == "2026-12-24 23:45"


def test_the_custom_range_dialog_validates_and_cancel_keeps_the_range(monkeypatch):
    fake = FakePage()
    monkeypatch.setattr(CameraTimeline, "page", property(lambda self: fake), raising=False)
    line = loaded()
    before = line.time_range()
    asyncio.run(line._custom_button.on_click(None))
    dialog = fake.dialogs[-1]
    assert isinstance(dialog, ft.AlertDialog) and dialog.open and line.range_dialog_open()
    assert dialog.content.controls == [line._start_field, line._end_field]
    assert [a.text if hasattr(a, "text") else a.content for a in dialog.actions] == ["Cancel", "Apply"]
    assert line._start_field.value == line.format_time(before[0]) and line._end_field.value == line.format_time(before[1])

    line._start_field.value, line._end_field.value = line._end_field.value, line._start_field.value   # From after To
    asyncio.run(line._start_field.on_submit(None))                          # Enter applies
    assert len(fake.dialogs) == 1 and dialog.open and line.time_range() == before   # not on a page: no message box

    asyncio.run(dialog.actions[0].on_click(None))                           # Cancel
    assert not dialog.open and not line.range_dialog_open() and line.time_range() == before
    assert line._presets.selected == ["24h"] and not line._custom_button.selected

    line.open_range_dialog()
    start = datetime.fromtimestamp(NOW - 7200)
    line._start_field.value = start.strftime("%Y-%m-%d %H:%M")
    asyncio.run(fake.dialogs[-1].actions[1].on_click(None))
    assert line.time_range() == (start.replace(second=0).timestamp(), NOW)
    assert line._custom_button.selected and line._presets.selected == []
    line.open_range_dialog()                                                # a custom range can be adjusted again
    assert fake.dialogs[-1].open
    asyncio.run(fake.dialogs[-1].actions[0].on_click(None))

    asyncio.run(line.set_preset("1h"))                                      # a preset ends the custom range
    assert not line._custom_button.selected and line._presets.selected == ["1h"]


def test_a_clip_keeps_its_controls_under_the_camera_on_its_own(page, monkeypatch):
    cameras, door = clip_events(page, monkeypatch)
    cameras.timeline().seek(page.start + 1)
    page.run()
    door._clicked(None)
    page.run()
    assert page.dialogs == [] and cameras.timeline_camera() == 2
    rows = timeline_body(cameras)
    assert rows[2] is door and rows[3] is cameras._timeline_dialog.content.controls[1]   # the clip controls
    assert rows[4] is cameras._timeline_details
    beginning, previous, play, following, label = rows[3].controls
    asyncio.run(following.on_click(None))                                   # #302 from the playhead's frame (start + 1 s)
    assert cameras._timeline_dialog.frame_index() == 7 and door.tile()._image.src == b"frame-107"
    asyncio.run(following.on_click(None))
    assert door.tile()._image.src == b"frame-108" and label.value.startswith("9/")
    asyncio.run(previous.on_click(None))
    assert door.tile()._image.src == b"frame-107" and label.value.startswith("8/")
    cameras.timeline().seek(page.start + 2)                  # the playhead shows its own frame again
    page.run()
    assert cameras.timeline_camera() == 2 and door.is_zoomable()
    bar = timeline_body(cameras)[1]
    bar.controls[0].on_click(None)
    assert cameras.timeline_camera() is None and not door.is_zoomable()


########### the timeline opens at the latest end of the range
def test_the_timeline_opens_at_the_latest_end_of_its_range():
    line = timeline([])
    assert line.position() == NOW                                   # before anything loaded
    asyncio.run(line.load())
    assert line.position() == NOW == line.time_range()[1]
    assert asyncio.run(line.set_preset("1h")) and line.position() == NOW
    assert asyncio.run(line.set_range(NOW - 7200, NOW - 3600))      # a historical range: its end
    assert line.position() == NOW - 3600


def test_playing_from_the_latest_end_starts_over_in_both_modes():
    line = loaded([])
    assert line.position() == NOW
    line.play()                                                     # real time: from the oldest end
    assert line.is_playing() and line.position() == NOW - 86400
    line.pause()
    line = loaded()
    line.set_mode(CameraTimeline.EVENTS)
    line.play()                                                     # events: straight to the first
    assert line.is_playing() and line.current()["id"] == 1


########### #302 the clip controls under the camera on its own
def test_the_clip_controls_start_from_the_frame_shown_and_keep_their_frame_over_a_refresh(page, monkeypatch):
    cameras, door = clip_events(page, monkeypatch)
    cameras.timeline().seek(page.start + 1)
    page.run()
    door._clicked(None)
    page.run()
    dialog = cameras._timeline_dialog
    beginning, previous, play, following, label = timeline_body(cameras)[3].controls
    assert door.tile()._image.src == b"frame-106" and dialog.frame_index() == 6
    asyncio.run(previous.on_click(None))                    # the frame before the one shown, not the first
    assert door.tile()._image.src == b"frame-105" and label.value.startswith("6/")
    asyncio.run(cameras.timeline().refresh())               # every few seconds, the range ends at now
    page.run()
    assert door.tile()._image.src == b"frame-105" and label.value.startswith("6/")
    asyncio.run(following.on_click(None))
    assert door.tile()._image.src == b"frame-106"
    cameras.timeline().seek(page.start + 3)                 # the playhead moved: its frame again
    page.run()
    assert door.tile()._image.src == b"frame-108"
    asyncio.run(previous.on_click(None))                    # and stepping goes on from it
    assert door.tile()._image.src == b"frame-107"


########### #302 a jump to an event lands on the frame its boxes were detected on
def test_a_jump_lands_on_the_detection_frame_and_an_old_event_on_its_start(page, monkeypatch):
    start = page.at(NOW - 600)
    detected = {**event(5, 2, start, start + 40, "face", "3 people detected"), "frames": 15, "detected_at": start + 3.2}
    old = {**event(6, 2, start + 100, start + 104), "frames": 15}
    page.loaded = Loader([detected, old])

    def get_frames(cls, event_id):
        at = start if event_id == 5 else start + 100
        return [{"id": event_id * 100 + i, "at": at + (i - 5)} for i in range(15)]

    monkeypatch.setattr(Hub, "get_camera_event_frames", classmethod(get_frames))
    monkeypatch.setattr(Hub, "get_camera_event_frame", classmethod(lambda cls, e, f: f"frame-{f}".encode()))
    cameras = managed(page)
    cameras.show_timeline()
    page.run()
    line = cameras.timeline()
    door = cameras.timeline_cells()[1]
    line.seek(NOW)
    page.run()
    assert line.prev_event() and line.current()["id"] == 6 and line.position() == start + 100
    page.run()
    assert door.tile()._image.src == b"frame-605"                    # stored before: its start
    assert line.prev_event() and line.current()["id"] == 5 and line.position() == start + 3.2
    page.run()
    assert door.tile()._image.src == b"frame-508"                    # the clip frame nearest to 3.2 s after the start
    assert not door.tile().boxes_overlay()._faded
    line.seek(start + 3.2 + 0.5)                                     # moved on: the playhead's frame, boxes faded
    page.run()
    assert door.tile()._image.src == b"frame-508" or door.tile()._image.src == b"frame-509"
    line.seek(start)
    page.run()
    assert door.tile()._image.src == b"frame-505" and door.tile().boxes_overlay()._faded


########### #302 events going on, and markers at the detection time
def test_an_event_going_on_is_drawn_up_to_now():
    line = loaded([event(1, 1, NOW - 300, kind="person", message="person detected")])      # no end yet
    asyncio.run(line.set_preset("15m"))
    span = line.event_spans()[0]
    assert span["ended_at"] == NOW
    left, width = line.span_bounds(span)
    assert width > CameraTimeline.MARKER_WIDTH * 10
    drawn = [c for c in line._markers.controls if c.top == CameraTimeline.SPAN_TOP]
    assert len(drawn) == 1 and drawn[0].width == width


def test_markers_are_at_the_detection_time_and_at_the_start_without_one():
    detected = {**event(1, 1, NOW - 600, NOW - 540, "face", "2 people detected"), "detected_at": NOW - 580}
    old = event(2, 1, NOW - 300, NOW - 290)
    line = loaded([detected, old])
    half = CameraTimeline.MARKER_WIDTH / 2
    assert line.marker_left(detected) == line._x(NOW - 580) - half
    assert line.marker_left(old) == line._x(NOW - 300) - half
    markers = [c for c in line._markers.controls if c.bottom == 0]
    assert [m.left for m in markers] == [line._x(NOW - 580) - half, line._x(NOW - 300) - half]
    spans = [c for c in line._markers.controls if c.top == CameraTimeline.SPAN_TOP]
    assert spans[0].left == line._x(NOW - 600) - half                   # the bar still begins at the start



########### #301 the clip's sound plays along with it
import io
import wave

from rueckgrat_client.utils.clip_audio_player import ClipAudioPlayer


def wav(seconds: float, rate: int = 16000) -> bytes:
    out = io.BytesIO()
    with wave.open(out, "wb") as data:
        data.setnchannels(1)
        data.setsampwidth(2)
        data.setframerate(rate)
        data.writeframes(b"".join(int(i).to_bytes(2, "little", signed=True) for i in range(int(seconds * rate))))
    return out.getvalue()


class FakeStream:
    """sounddevice's RawOutputStream: started, stopped, what it was made with"""
    made = []

    def __init__(self, **kwargs):
        self.kwargs, self.started, self.stopped = kwargs, False, False
        FakeStream.made.append(self)

    def start(self):
        self.started = True

    def stop(self):
        self.stopped = True

    def close(self):
        pass


def test_the_clip_sound_plays_from_a_frames_moment_and_is_silence_after_its_end():
    player = ClipAudioPlayer(wav(1.0, 8000), 100.0, stream=FakeStream)
    assert player.has_sound() and not player.is_playing()
    assert player.play(100.5) and player.is_playing() and player.position() == 100.5
    stream = FakeStream.made[-1]
    assert stream.started and stream.kwargs["samplerate"] == 8000 and stream.kwargs["dtype"] == "int16"
    chunk = player.fill(4)
    assert chunk == (4000).to_bytes(2, "little") + (4001).to_bytes(2, "little")          # the samples of 100.5 s on
    assert len(player.fill(20000)) == 20000 and player.fill(4) == bytes(4)               # past its end: silence
    player.stop()
    assert stream.stopped and not player.is_playing()
    assert not player.play(102.0) and not player.is_playing()                           # after the sound: nothing
    assert player.play(90.0) and player.position() == 100.0                             # before it: from its start
    assert not ClipAudioPlayer(b"no wav", 100.0, stream=FakeStream).has_sound()


class SoundClip(FakeClip):
    def get_camera_event_audio(self, event_id):
        return wav(4.0, 8000)


def test_a_clip_with_sound_plays_it_while_playing_and_stepping_silences_it(page, monkeypatch):
    monkeypatch.setattr(CameraEventDialog, "page", property(lambda self: page), raising=False)
    monkeypatch.setattr(CameraEventDialog, "PLAY_SECONDS", 0)
    monkeypatch.setattr(ClipAudioPlayer, "_open", lambda self: FakeStream(samplerate=self._rate))
    mute = CameraEventDialog("Door", {**event(5, 2, NOW - 5, NOW - 3), "frames": 3}, b"snap", clip=FakeClip())
    asyncio.run(mute.load_clip())
    assert mute.sound() is None                                     # no audio_at: a camera without a microphone
    dialog = CameraEventDialog("Door", {**event(5, 2, NOW - 5, NOW - 3), "frames": 3, "audio_at": NOW - 10.5}, b"snap",
                               clip=SoundClip())
    beginning, previous, play, following, label = dialog.content.controls[1].controls
    asyncio.run(dialog.load_clip())
    sound = dialog.sound()
    assert sound is not None and sound.has_sound()
    dialog.open = True
    FakeStream.made.clear()
    asyncio.run(play.on_click(None))                                # plays to the end, then stops
    assert len(FakeStream.made) == 1 and FakeStream.made[0].started and FakeStream.made[0].stopped
    assert sound.position() == NOW - 10 and not sound.is_playing()  # from the first frame shown on
    dialog.open = True
    sound.play(NOW - 9)                                             # playing again ...
    asyncio.run(previous.on_click(None))                            # ... stepping: silent
    assert not sound.is_playing()
    sound.play(NOW - 9)
    dialog.follow_playhead(NOW - 9, True)                           # the playhead moved: silent too
    assert not sound.is_playing()


########### #301 what was said in a clip's sound
def test_an_events_transcript_is_shown_with_its_details():
    assert ("Said", '"come here"') in CameraEventDialog._detection_details({"transcript": "come here"})
    assert not any(name == "Said" for name, _ in CameraEventDialog._detection_details({}))
    assert not any(name == "Said" for name, _ in CameraEventDialog._detection_details({"transcript": ""}))


def test_jump_to_beginning_stops_the_clip_and_its_sound_and_shows_the_first_frame(page, monkeypatch):
    monkeypatch.setattr(CameraEventDialog, "page", property(lambda self: page), raising=False)
    monkeypatch.setattr(ClipAudioPlayer, "_open", lambda self: FakeStream(samplerate=self._rate))
    dialog = CameraEventDialog("Door", {**event(5, 2, NOW - 5, NOW - 3), "frames": 3, "audio_at": NOW - 10.5}, b"snap",
                               clip=SoundClip())
    beginning, previous, play, following, label = dialog.content.controls[1].controls
    asyncio.run(dialog.load_clip())
    sound = dialog.sound()
    dialog.open = True
    asyncio.run(following.on_click(None))
    asyncio.run(following.on_click(None))
    assert dialog.frame_index() == 1
    sound.play(NOW - 9)                                             # playing ...
    asyncio.run(beginning.on_click(None))                           # ... jump to beginning: first frame, silent
    assert dialog.frame_index() == 0 and dialog.content.controls[0].src == b"frame-11"
    assert not sound.is_playing() and play.icon == ft.Icons.PLAY_ARROW


########### #302 a long event: detected after its clip stopped at the cap, the snapshot is the detection's frame
def long_event(page, monkeypatch, detected_offset):
    """a Door event of 5 minutes whose clip has 15 frames (a second apart, from 5 s before its start: ids 100 .. 114),
    detected detected_offset s after its start"""
    start = page.at(NOW - 600)
    page.start = start
    page.loaded = Loader([{**event(5, 2, start, start + 300, "face", "face detected"), "frames": 15,
                           "detected_at": start + detected_offset}])
    monkeypatch.setattr(Hub, "get_camera_event_frames",
                        classmethod(lambda cls, e: [{"id": 100 + i, "at": start + (i - 5)} for i in range(15)]))
    monkeypatch.setattr(Hub, "get_camera_event_frame", classmethod(lambda cls, e, f: f"frame-{f}".encode()))
    cameras = managed(page)
    cameras.show_timeline()
    page.run()
    line = cameras.timeline()
    line.seek(NOW)
    page.run()
    assert line.prev_event() and line.current()["id"] == 5
    page.run()
    return cameras, cameras.timeline_cells()[1]


def test_a_jump_to_an_event_detected_after_its_clip_shows_the_snapshot(page, monkeypatch):
    cameras, door = long_event(page, monkeypatch, 200)
    start = page.start
    assert cameras.timeline().position() == start + 200
    assert door.tile()._image.src == b"jpeg-5"                       # the stored snapshot, not the clip's last frame
    assert door.shown_at() is None and not door.tile().boxes_overlay()._faded
    assert shown_at(page, cameras, door, start + 3) == b"frame-108"  # scrubbing inside the clip: its frames as before
    assert door.shown_at() == start + 3
    assert shown_at(page, cameras, door, start + 200) == b"jpeg-5"   # back at the detection: the snapshot again


def test_a_jump_to_an_event_detected_after_its_clip_fetches_the_snapshot(page, monkeypatch):
    start = page.at(NOW - 600)
    cameras, door = long_event(page, monkeypatch, 200)
    cameras._images.pop(5, None)                                    # not kept any more
    cameras.timeline().seek(start + 3)
    page.run()
    cameras._images.pop(5, None)
    before = page.images.count(5)
    cameras.timeline().jump(page.loaded.events[0])
    page.run()
    assert page.images.count(5) == before + 1                       # the snapshot came from the hub
    assert door.tile()._image.src == b"jpeg-5" and door.shown_at() is None


def test_a_jump_to_an_event_detected_in_its_clip_still_shows_that_clip_frame(page, monkeypatch):
    cameras, door = long_event(page, monkeypatch, 3.2)
    assert door.tile()._image.src == b"frame-108" and not door.tile().boxes_overlay()._faded


def test_the_clip_controls_follow_the_playhead_to_the_snapshot_after_the_clip(page, monkeypatch):
    cameras, door = long_event(page, monkeypatch, 200)
    start = page.start
    door._clicked(None)                                             # on its own, at the detection
    page.run()
    dialog = cameras._timeline_dialog
    beginning, previous, play, following, label = timeline_body(cameras)[3].controls
    assert dialog.frame_index() == -1 and door.tile()._image.src == b"jpeg-5"
    asyncio.run(following.on_click(None))                           # stepping starts from the snapshot: the first frame
    assert dialog.frame_index() == 0 and door.tile()._image.src == b"frame-100"
    asyncio.run(cameras.timeline().refresh())                       # the stepped frame stays over a refresh
    page.run()
    assert door.tile()._image.src == b"frame-100"
    asyncio.run(play.on_click(None))                                # plays on from there
    page.run()
    assert door.tile()._image.src == b"frame-114"
    asyncio.run(beginning.on_click(None))
    assert dialog.frame_index() == 0 and door.tile()._image.src == b"frame-100"
    cameras.timeline().seek(start + 3)                              # the playhead moved: the clip follows it again
    page.run()
    assert door.tile()._image.src == b"frame-108"
    cameras.timeline().seek(start + 200)                            # ... to the detection: the snapshot
    page.run()
    assert dialog.frame_index() == -1 and door.tile()._image.src == b"jpeg-5" and door.shown_at() is None
    assert not door.tile().boxes_overlay()._faded


########### a long event's clip grows while it goes on (the hub stores it chunk by chunk)
def test_the_clip_cache_fetches_a_frame_list_again_once_the_event_has_more_frames():
    class Source:
        def __init__(self):
            self.lists = [[{"id": 1, "at": 10.0}, {"id": 2, "at": 10.2}], [{"id": 1, "at": 10.0}, {"id": 2, "at": 10.2}, {"id": 3, "at": 10.4}]]

        def get_camera_event_frames(self, event_id):
            return self.lists.pop(0)
    cache = CameraClipCache(Source())
    assert cache.claim_frames(5, 2) and asyncio.run(cache.fetch_frames(5)) and len(cache.frames(5)) == 2
    assert not cache.claim_frames(5) and not cache.claim_frames(5, 2) and not cache.claim_frames(5, 1)
    assert cache.claim_frames(5, 3) and not cache.claim_frames(5, 3)          # on its way: claimed once
    assert asyncio.run(cache.fetch_frames(5)) and [f["id"] for f in cache.frames(5)] == [1, 2, 3]
    assert not cache.claim_frames(5, 3)


def test_a_long_events_clip_that_grew_is_fetched_again_and_its_controls_go_on(page, monkeypatch):
    cameras, door = clip_events(page, monkeypatch)
    start = page.start
    cameras.timeline().seek(start + 1)
    page.run()
    door._clicked(None)
    page.run()
    dialog = cameras._timeline_dialog
    assert len(dialog.clip_frames()) == 15
    asked = len(page.frames_asked)

    def grown(cls, event_id):
        page.frames_asked.append(event_id)
        return [{"id": 100 + i, "at": start + (i - 5)} for i in range(20)]
    monkeypatch.setattr(Hub, "get_camera_event_frames", classmethod(grown))
    page.loaded.events[0] = {**page.loaded.events[0], "ended_at": start + 9, "frames": 20}
    asyncio.run(cameras.timeline().refresh())
    page.run()
    assert cameras._timeline_dialog is dialog and len(dialog.clip_frames()) == 20     # the same controls, more frames
    assert shown_at(page, cameras, door, start + 13) == b"frame-118"                 # a frame of the new chunk
    assert len(page.frames_asked) == asked + 2                  # the cells' cache and the clip controls, once each
    shown_at(page, cameras, door, start + 14)
    assert len(page.frames_asked) == asked + 2


class GrowingClip(SoundClip):
    def __init__(self):
        super().__init__()
        self.count = 3

    def get_camera_event_frames(self, event_id):
        return [{"id": 11 + i, "at": NOW - 10 + i} for i in range(self.count)]


def test_a_grown_clip_keeps_the_frame_shown_and_gets_its_new_frames_and_sound(page, monkeypatch):
    monkeypatch.setattr(CameraEventDialog, "page", property(lambda self: page), raising=False)
    monkeypatch.setattr(CameraEventDialog, "PLAY_SECONDS", 0)
    monkeypatch.setattr(ClipAudioPlayer, "_open", lambda self: FakeStream(samplerate=self._rate))
    clip = GrowingClip()
    dialog = CameraEventDialog("Door", {**event(5, 2, NOW - 5), "frames": 3, "audio_at": NOW - 10.5}, b"snap", clip=clip)
    beginning, previous, play, following, label = dialog.content.controls[1].controls
    asyncio.run(dialog.load_clip())
    asyncio.run(following.on_click(None))
    asyncio.run(following.on_click(None))
    first = dialog.sound()
    assert dialog.frame_index() == 1 and first is not None
    clip.count = 5
    asyncio.run(dialog.grow_clip({**dialog.event(), "frames": 5}))
    assert len(dialog.clip_frames()) == 5 and dialog.frame_index() == 1 and dialog.event()["frames"] == 5
    assert dialog.sound() is not first and dialog.sound().has_sound()       # its sound loaded again
    dialog.open = True
    asyncio.run(play.on_click(None))                            # plays on into the new frames
    assert dialog.frame_index() == 4 and label.value.startswith("5/5")


########### #305 one lane for each camera
CAMERAS_3 = CAMERAS + [{"id": 3, "name": "Garden gate with a long name", "status": "ok", "streams": []}]


def lanes_line(cameras=CAMERAS_3, events=EVENTS):
    shown = []
    line = CameraTimeline(Loader(events), lambda active: shown.append(sorted(e["id"] for e in active)), now=lambda: NOW,
                          cameras=cameras)
    line.shown = shown
    assert asyncio.run(line.load(show_latest=False))
    line._track_resized(SimpleNamespace(width=1000))
    return line


def lane_spans(lane):
    return [c for c in lane.content.controls if c.top == CameraTimeline.SPAN_TOP]


def lane_markers(lane):
    return [c for c in lane.content.controls if c.bottom == 0]


def test_each_camera_has_its_own_lane_with_its_name_and_its_events():
    line = lanes_line()
    lanes = line._lanes.controls
    assert [lane.data for lane in lanes] == [1, 2, 3]
    assert [label.content.value for label in line._labels.controls] == ["Master", "Door", "Garden gate with a long name"]
    assert all(lane.height == CameraTimeline.LANE_HEIGHT for lane in lanes)
    assert all(lane_markers(lane) == [] for lane in lanes)                     # the events are together above the lanes
    assert lane_spans(lanes[2]) == []                                           # a camera without events: an empty lane
    assert len(lane_spans(lanes[0])) == 1 and len(lane_spans(lanes[1])) == 2
    strip = line._strip_markers.controls
    assert sorted(m.data["id"] for m in strip) == [1, 2, 3]                     # all cameras' events together
    # aligned to the shared range
    assert strip[-1].left == pytest.approx(line.marker_left(line.events()[2]))
    # one playhead over all lanes, the axis over the lanes only (after the names)
    assert line._playhead in line._lanes_stack.controls and line._playhead.top == 0 and line._playhead.bottom == 0
    assert line._axis_row.controls[1] is line._start_label and line._axis_row.controls[0].width == CameraTimeline.LABEL_WIDTH
    strip[-1].on_click(None)
    assert line.current()["id"] == 3
    assert line._strip_playhead.left == line._playhead.left                     # the playhead in the strip and the lanes alike
    line.set_camera_visible(2, False)
    assert [m.data["id"] for m in line._strip_markers.controls] == [1]
    line.show_all_cameras()
    line.set_kind_visible("motion", False)
    assert sorted(m.data["id"] for m in line._strip_markers.controls) == [2, 3]


def test_episodes_merge_within_a_cameras_lane_only():
    events = [event(1, 1, NOW - 600, NOW - 590), event(2, 2, NOW - 585, NOW - 580)]
    line = lanes_line(CAMERAS, events)
    assert [len(lane_spans(lane)) for lane in line._lanes.controls] == [1, 1]


def test_without_cameras_given_the_lanes_are_the_events_cameras():
    line = loaded()
    assert [c["id"] for c in line.cameras()] == [1, 2] and [lane.data for lane in line._lanes.controls] == [1, 2]


def test_the_cameras_menu_hides_lanes_and_scopes_events_and_what_shows():
    line = lanes_line()
    dialog = CameraFilterDialog(line)
    assert line._filter_label.value == "Filter" and column_title(dialog, 0) == "Cameras"
    assert [column_buttons(dialog, 0), box_texts(dialog, 0)] == [["All", "None"], ["Master", "Door", "Garden gate with a long name"]]
    toggle(dialog, 0, 1, False)                                                 # Door off
    dialog = CameraFilterDialog(line)
    assert [lane.data for lane in line._lanes.controls] == [1, 3]
    assert line._filter_label.value == "Filter (1)" and dialog.boxes(0)[1].value is False
    line.seek(NOW - 3600)
    assert line.shown[-1] == [1]                                               # Door's face event not shown
    line.seek(NOW - 86400)
    assert line.next_event() and line.current()["id"] == 1
    assert not line.next_event()                                               # Door's events skipped
    assert not line.prev_event()
    column_buttons_click(dialog, 0, "All")                                      # All cameras
    assert [lane.data for lane in line._lanes.controls] == [1, 2, 3] and line._filter_label.value == "Filter"
    dialog = CameraFilterDialog(line)
    column_buttons_click(dialog, 0, "None")
    assert line._lanes.controls[0].content.value == "no cameras selected" and not line._playhead.visible
    assert line.shown[-1] == [] and not line.next_event()


def test_the_events_mode_only_steps_through_the_shown_cameras():
    line = lanes_line()
    line.set_camera_visible(2, False)
    line.seek(NOW - 86400)
    line.set_mode(CameraTimeline.EVENTS)
    line.play()
    assert line.current()["id"] == 1
    line.tick(CameraTimeline.EVENT_SECONDS)
    assert not line.is_playing() and line.current()["id"] == 1


def test_cameras_set_again_keep_the_choice_and_a_new_camera_shows():
    line = lanes_line(CAMERAS)
    line.set_camera_visible(2, False)
    line.set_cameras(CAMERAS_3)
    assert [lane.data for lane in line._lanes.controls] == [1, 3]


def test_the_lanes_height_shows_up_to_four_lanes_and_the_divider_changes_it_within_bounds():
    many = [{"id": i, "name": f"Cam {i}"} for i in range(1, 7)]
    line = lanes_line(many, [])
    lane = CameraTimeline.LANE_HEIGHT
    assert line.lanes_height() == 4 * lane and line._lanes_view.height == 4 * lane
    assert line._lanes_view.scroll == ft.ScrollMode.AUTO
    line._divider.on_vertical_drag_update(SimpleNamespace(primary_delta=lane))
    assert line.lanes_height() == 5 * lane
    line._divider.on_vertical_drag_update(SimpleNamespace(primary_delta=100 * lane))
    assert line.lanes_height() == 6 * lane                                     # all lanes, no more
    line._divider.on_vertical_drag_update(SimpleNamespace(primary_delta=-100 * lane))
    assert line.lanes_height() == lane                                         # never less than one lane
    line._divider.on_vertical_drag_update(SimpleNamespace(primary_delta=2 * lane))
    assert line.lanes_height() == 3 * lane
    line.set_camera_visible(1, False)
    for camera in many[2:]:
        line.set_camera_visible(camera["id"], False)
    assert line.lanes_height() == lane                                         # one lane shown: no empty room


def test_the_timeline_page_gives_the_timeline_its_cameras(page):
    cameras = managed(page)
    cameras.show_timeline()
    assert [label.content.value for label in cameras.timeline()._labels.controls] == ["Master", "Door"]


########### #293 the types of events, and the list of the events
def spans_and_markers(line):
    return ([c for c in line._markers.controls if c.top == CameraTimeline.SPAN_TOP],
            [c for c in line._markers.controls if c.bottom == 0])


def test_the_types_menu_hides_kinds_in_the_lanes_and_scopes_events_and_what_shows():
    line = lanes_line()
    kinds = line.kinds()
    dialog = CameraFilterDialog(line)
    assert kinds[:4] == ["fire", "person", "known_face", "unknown_face"] and line._filter_label.value == "Filter"   # #294
    assert column_title(dialog, 1) == "Event types" and column_buttons(dialog, 1) == ["All", "None"]
    assert len(dialog.boxes(1)) == len(kinds)
    assert all(b.value for b in dialog.boxes(0) + dialog.boxes(1) + dialog.boxes(2))
    line.set_kind_visible("unknown_face", False)
    line.set_kind_visible("person", False)
    assert line._filter_label.value == "Filter (2)"
    spans, markers = spans_and_markers(line)
    assert [m.data["id"] for m in markers] == [1] and [s.data["id"] for s in spans] == [1]
    line.seek(NOW - 86400)
    assert line.next_event() and line.current()["id"] == 1
    assert not line.next_event()
    line.seek(NOW - 3600)
    assert line.shown[-1] == [1]                                  # the unknown face of camera 2 hidden
    line.set_camera_visible(1, False)                             # with the camera filter: nothing left
    assert spans_and_markers(line)[1] == [] and not line.next_event()
    line.show_all_cameras()
    column_buttons_click(CameraFilterDialog(line), 1, "All")                    # All types
    assert line._filter_label.value == "Filter" and sorted(m.data["id"] for m in spans_and_markers(line)[1]) == [1, 2, 3]


def test_the_events_mode_only_steps_through_the_shown_types():
    line = lanes_line()
    line.set_kind_visible("person", False)
    line.seek(NOW - 86400)
    line.set_mode(CameraTimeline.EVENTS)
    line.play()
    assert line.current()["id"] == 1
    line.tick(CameraTimeline.EVENT_SECONDS)
    assert line.current()["id"] == 2                              # event 3 (person) skipped
    line.tick(CameraTimeline.EVENT_SECONDS)
    assert not line.is_playing()


def test_the_list_shows_the_filtered_events_newest_first_and_follows_the_range():
    line = lanes_line()
    line.set_view(CameraTimeline.LIST)
    assert line.view() == CameraTimeline.LIST and line._list.visible and not line._lanes_view.visible
    assert not line._position_row.visible and not line._axis_row.visible and not line._divider.visible
    assert not line._play_button.visible and not line._previous_button.visible and line._presets.visible is not False
    assert line.expand is True
    rows = line._list.controls
    assert [r.data["id"] for r in rows] == [3, 2, 1]
    texts = [c.value for c in rows[0].content.controls if isinstance(c, ft.Text)]
    assert texts[0] == line.format_time(NOW - 600, seconds=True) and texts[1] == "Door" and texts[2] == "person detected"
    assert texts[3] == "10 s"
    line.set_camera_visible(2, False)
    assert [r.data["id"] for r in line._list.controls] == [1]
    line.show_all_cameras()
    line.set_kind_visible("motion", False)
    assert [r.data["id"] for r in line._list.controls] == [3, 2]
    line.show_all_kinds()
    asyncio.run(line.set_preset("15m"))
    assert [r.data["id"] for r in line._list.controls] == [3]
    line.set_kind_visible("person", False)
    assert line._list.controls[0].content.value == "no events"
    line.set_view(CameraTimeline.LANES)
    assert line._lanes_view.visible and not line._list.visible and line._play_button.visible and line.expand is None


def test_the_page_switches_between_live_timeline_and_list_keeping_range_and_filters(page):
    cameras = managed(page)
    assert [s.value for s in cameras._modes.segments] == [CamerasPage.LIVE, CamerasPage.TIMELINE, CamerasPage.LIST, CamerasPage.MAP]
    cameras.show_timeline()
    page.run()
    line = cameras.timeline()
    asyncio.run(line.set_preset("1h"))
    line.set_camera_visible(1, False)
    line.set_kind_visible("motion", False)
    asyncio.run(cameras._mode_changed(SimpleNamespace(control=SimpleNamespace(selected=[CamerasPage.LIST]))))
    page.run()
    assert cameras.mode() == CamerasPage.LIST and cameras.timeline() is line and line.view() == CameraTimeline.LIST
    assert body(cameras) is line and cameras.timeline_cells() == []
    assert line.time_range()[1] - line.time_range()[0] == 3600
    assert [lane.data for lane in line._lanes.controls] == [2] and "person" not in line._hidden_kinds
    assert [r.data["id"] for r in line._list.controls] == [3, 2]
    cameras.show_timeline()
    page.run()
    assert line.view() == CameraTimeline.LANES and [r.data["id"] for r in line._list.controls] == [3, 2]
    assert line._filter_label.value == "Filter (2)"                  # one camera and one kind hidden
    cameras.show_list()
    page.run()
    row = line._list.controls[0]
    pending = row.on_click(None)                                  # the timeline is not on a page here
    if asyncio.iscoroutine(pending):
        asyncio.run(pending)
    page.run()
    dialog = page.dialogs[-1]
    assert isinstance(dialog, CameraEventDialog) and dialog.event()["id"] == 3
    asyncio.run(cameras._mode_changed(SimpleNamespace(control=SimpleNamespace(selected=[CamerasPage.LIVE]))))
    assert cameras.mode() == CamerasPage.LIVE and cameras.timeline() is None


def test_the_lanes_give_the_track_its_height_and_width():
    """#305 the lanes and the playhead showed nothing: every child of the lanes' stack was placed, and inside the
    scrolling view such a stack is 0 high. the lanes are not placed, so they give it its height, and as wide as the track"""
    line = lanes_line()
    stack = line._lanes_stack
    sizing = [c for c in stack.controls if c.top is None and c.bottom is None and c.left is None and c.right is None]
    assert sizing == [line._lanes_wide] and line._lanes_wide.content is line._lanes
    assert line._lanes_wide.width == float("inf") and len(line._lanes.controls) == 3
    assert line._playhead in stack.controls and line._playhead.top == 0 and line._playhead.bottom == 0
    line.set_view(CameraTimeline.LIST)
    line.set_view(CameraTimeline.LANES)
    assert line._lanes_stack.controls[0] is line._lanes_wide and len(line._lanes.controls) == 3


def test_the_top_bar_wraps_in_a_narrow_window(page):
    cameras = managed(page)
    assert cameras._bar_controls.wrap and cameras._bar_controls in cameras._bar.controls
    assert cameras._modes in cameras._bar_controls.controls
    assert not any(getattr(c, "expand", None) for c in cameras._bar_controls.controls)
    assert cameras._bar.controls[-1].icon == ft.Icons.LOGOUT          # stays at the right


def test_resizing_the_lanes_height_and_width_does_not_redraw_the_lanes_again_and_again(monkeypatch):
    line = lanes_line()
    draws = []
    draw = line._draw
    monkeypatch.setattr(line, "_draw", lambda: (draws.append(1), draw()))
    lanes = list(line._lanes.controls)
    line._track_resized(SimpleNamespace(width=1000, height=104))     # the width lanes_line() already laid out
    assert draws == []
    # the divider: only the lanes' view gets its new height, the lanes and the events strip are not drawn again
    updates = []
    monkeypatch.setattr(line, "_update", lambda: updates.append("timeline"))
    monkeypatch.setattr(line, "_update_control", lambda control: updates.append(control))
    for _ in range(5):
        line._divider.on_vertical_drag_update(SimpleNamespace(primary_delta=-3))
    line._track_resized(SimpleNamespace(width=1000, height=80))       # the height changed, the width not
    assert draws == [] and updates == [line._lanes_view] * 5
    assert line._lanes.controls == lanes

    # a window dragged narrower: one redraw once the width settled, not one per pixel
    page = FakePage()
    monkeypatch.setattr(CameraTimeline, "page", property(lambda self: page), raising=False)
    monkeypatch.setattr(CameraTimeline, "RESIZE_SETTLE_SECONDS", 0.05)
    for width in range(999, 900, -1):
        line._track_resized(SimpleNamespace(width=width, height=80))
    assert draws == [] and len(page.tasks) == 1 and line._width == 901
    page.run()
    assert len(draws) == 1
    assert line._lanes.controls[0] is not lanes[0]                   # drawn for the new width


def test_the_filter_dialog_holds_cameras_types_and_importance_and_shows_when_filtered():
    line = lanes_line()
    dialog = CameraFilterDialog(line)
    assert [column_title(dialog, n) for n in range(3)] == ["Cameras", "Event types", "Importance"]
    assert line._filter_label.color is None and line._filter_icon.color is None
    line.set_kind_visible("motion", False)
    line.set_camera_visible(1, False)
    assert line._filter_label.value == "Filter (2)" and line._filter_label.color == ft.Colors.LIGHT_BLUE_300
    line.show_all_kinds()
    line.show_all_cameras()
    assert line._filter_label.value == "Filter" and line._filter_label.color is None


def test_the_range_moves_back_and_forth_by_a_tenth_of_its_length_not_past_now():
    line = loaded()
    assert asyncio.run(line.set_preset("1h")) and line.time_range() == (NOW - 3600, NOW)
    assert line._forward_button.disabled and line._forward_button in line._toolbar.controls
    assert line._toolbar.controls.index(line._back_button) == line._toolbar.controls.index(line._custom_button) + 1
    asyncio.run(line._back_button.on_click(None))
    assert line.time_range() == (NOW - 3960, NOW - 360) and not line._forward_button.disabled
    assert line._presets.selected == [] and line._custom_button.selected
    asyncio.run(line._back_button.on_click(None))
    assert line.time_range() == (NOW - 4320, NOW - 720)
    asyncio.run(line._forward_button.on_click(None))
    assert line.time_range() == (NOW - 3960, NOW - 360)
    asyncio.run(line._forward_button.on_click(None))
    assert line.time_range() == (NOW - 3600, NOW) and line._forward_button.disabled
    asyncio.run(line._forward_button.on_click(None))                  # at now: stays
    assert line.time_range() == (NOW - 3600, NOW)
    line.set_view(CameraTimeline.LIST)                                 # the same in List mode
    assert line._back_button.visible is not False
    asyncio.run(line._back_button.on_click(None))
    assert line.time_range() == (NOW - 3960, NOW - 360)


def test_the_divider_sits_right_below_the_lanes():
    line = lanes_line()
    controls = line.content.controls
    assert controls.index(line._divider) == controls.index(line._lanes_view) + 1
    assert controls.index(line._divider) < controls.index(line._axis_row)


def test_the_status_text_is_in_a_status_bar_at_the_bottom(page):
    cameras = managed(page)
    assert cameras.content.controls[-1] is cameras._status_bar
    assert cameras._status_bar.content is cameras._info
    assert cameras._info not in cameras._bar_controls.controls
    cameras.show_timeline()
    line = cameras.timeline()
    assert line._info not in line._toolbar.controls                  # its "loading ..." goes to the status bar too
    line._show_info("loading ...")
    assert cameras._info.value == "loading ..."


def test_chat_cameras_have_the_status_bar_at_the_bottom_and_no_top_bar():
    viewer = CamerasPage(manage=False)
    assert not viewer._bar.visible and viewer._bar.controls == []
    assert viewer.content.controls[-1] is viewer._status_bar and viewer._status_bar.content is viewer._info


# ---------------------------------------------------------------- #294 the priority-ordered alarm rules colour the events
def type_dots(line):
    """{kind: colour} of the dots in the Filter dialog's Event types"""
    boxes = CameraFilterDialog(line).boxes(1)
    return {kind: boxes[n].label.controls[0].bgcolor for n, kind in enumerate(line.kinds())}

def rule(**changes):
    return {"enabled": True, "kind": None, "group_id": None, "camera_id": None, "time_start": None, "time_end": None,
            "days": [], "category": "normal", "color": None, **changes}


def strip_colors(line):
    return [m.bgcolor for m in line._strip_markers.controls]


def face_of(face_id, name="", group_id=None, color=None):
    return {"id": face_id, "box": [0, 0, 1, 1], "score": 0.9, "name": name, "group_id": group_id, "color": color,
            "importance": 0.5}


def test_without_rules_every_event_is_red_in_the_lanes_the_strip_the_list_and_the_types():
    line = loaded([event(1, 1, NOW - 3000, NOW - 2000, kind="motion"),
                   event(2, 1, NOW - 1000, NOW - 900, kind="face", faces=[face_of(8, "Ann", 3, "#66BB6A")])])
    assert strip_colors(line) == ["#EF5350", "#EF5350"]
    assert all(d == "#EF5350" for d in type_dots(line).values())
    line.set_view(CameraTimeline.LIST)
    dots = [row.content.controls[2].bgcolor for row in line._list.controls if isinstance(row, ft.Container) and row.data]
    assert dots == ["#EF5350", "#EF5350"]


def test_rules_colour_known_and_unknown_faces_by_group_and_camera_the_first_rule_wins():
    line = loaded([event(1, 1, NOW - 3000, NOW - 2000, kind="face", faces=[face_of(8, "Ann", 3, "#66BB6A")]),
                   event(2, 1, NOW - 1900, NOW - 1800, kind="face", faces=[face_of(9, "Zed", 4, "#AB47BC")]),
                   event(3, 2, NOW - 1000, NOW - 900, kind="face", faces=[face_of(7)]),
                   event(4, 1, NOW - 500, NOW - 400, kind="face", faces=[face_of(7)])])
    line.set_alarm_rules([rule(kind="unknown_face", camera_id=2, color="#D32F2F", category="critical"),
                          rule(kind="known_face", group_id=3, color="group", category="not_important"),
                          rule(kind="known_face", color="#42A5F5"),
                          rule(kind="unknown_face", color="#FFA726", category="important")])
    colors = {m.data["id"]: m.bgcolor for m in line._strip_markers.controls}
    assert colors == {1: "#66BB6A", 2: "#42A5F5", 3: "#D32F2F", 4: "#FFA726"}
    dots = type_dots(line)
    assert dots["known_face"] == "#42A5F5" and dots["unknown_face"] == "#D32F2F"
    spans = [c for c in line._lanes.controls[0].content.controls if c.top == CameraTimeline.SPAN_TOP]
    assert spans[0].border.top.color == "#66BB6A"
    line.set_view(CameraTimeline.LIST)
    rows = [row.content.controls[2].bgcolor for row in line._list.controls if isinstance(row, ft.Container) and row.data]
    assert rows == ["#FFA726", "#D32F2F", "#42A5F5", "#66BB6A"]            # newest first


def test_the_types_filter_splits_known_and_unknown_faces():
    line = loaded([event(1, 1, NOW - 3000, NOW - 2000, kind="face", faces=[face_of(8, "Ann", 3, "#66BB6A")]),
                   event(2, 1, NOW - 1000, NOW - 900, kind="face", faces=[face_of(7)]),
                   event(3, 1, NOW - 500, NOW - 400, kind="motion")])
    kinds = line.kinds()
    assert "face" not in kinds and kinds.index("known_face") < kinds.index("unknown_face")
    labels = box_texts(CameraFilterDialog(line), 1)
    assert "Known faces" in labels and "Unknown faces" in labels
    line.set_kind_visible("unknown_face", False)
    assert sorted(e["id"] for e in line._visible_events()) == [1, 3]
    assert [m.data["id"] for m in line._strip_markers.controls] == [1, 3]
    line.set_kind_visible("unknown_face", True)
    line.set_kind_visible("known_face", False)
    assert sorted(e["id"] for e in line._visible_events()) == [2, 3]


def test_rules_can_share_a_colour_and_a_disabled_rule_does_not_count():
    line = loaded([event(1, 1, NOW - 3000, NOW - 2000, kind="motion"),
                   event(2, 1, NOW - 1000, NOW - 900, kind="animal", message="animal detected"),
                   event(3, 1, NOW - 500, NOW - 400, kind="fire", message="fire detected")])
    line.set_alarm_rules([rule(kind="fire", color="#123456", enabled=False),
                          rule(kind="motion", color="#26C6DA"), rule(kind="animal", color="#26C6DA")])
    assert strip_colors(line) == ["#26C6DA", "#26C6DA", "#EF5350"]


# ---------------------------------------------------------------- #294 the Filter dialog
def column_title(dialog, column):
    return dialog.columns()[column].content.controls[0].controls[0].value


def column_buttons(dialog, column):
    return [c.content for c in dialog.columns()[column].content.controls[0].controls[1:]]


def column_buttons_click(dialog, column, text):
    button = next(c for c in dialog.columns()[column].content.controls[0].controls[1:] if c.content == text)
    button.on_click(None)


def box_texts(dialog, column):
    return [b.label if isinstance(b.label, str) else b.label.controls[1].value for b in dialog.boxes(column)]


def toggle(dialog, column, index, checked):
    """a checkbox of the dialog clicked: it takes the new value, then tells the dialog"""
    box = dialog.boxes(column)[index]
    box.value = checked
    box.on_change(SimpleNamespace(control=box))


def importance_line():
    """events of Master and Door: a known face, an unknown face, a person and movement, with rules giving them
    not important, critical, important, and none (unmatched)"""
    line = lanes_line(CAMERAS, [
        event(1, 1, NOW - 3000, NOW - 2900, kind="face", faces=[face_of(8, "Ann", 3, "#66BB6A")]),
        event(2, 2, NOW - 2000, NOW - 1900, kind="face", faces=[face_of(7)]),
        event(3, 1, NOW - 1000, NOW - 900, kind="person", message="person detected"),
        event(4, 2, NOW - 500, NOW - 400, kind="motion")])
    line.set_alarm_rules([rule(kind="known_face", category="not_important"), rule(kind="unknown_face", category="critical"),
                          rule(kind="person", category="important")])
    return line


def strip_ids(line):
    return sorted(m.data["id"] for m in line._strip_markers.controls)


def test_the_filter_dialog_lists_the_importance_levels_with_their_colours():
    line = importance_line()
    dialog = CameraFilterDialog(line)
    assert box_texts(dialog, 2) == ["Critical", "Important", "Normal", "Not important", "Unmatched"]
    assert [b.label.controls[0].bgcolor for b in dialog.boxes(2)] == ["#EF5350", "#FFA726", "#42A5F5", "#78909C", "#EF5350"]
    assert [line.importance_of(e) for e in sorted(line.events(), key=lambda e: e["id"])] == [
        "not_important", "critical", "important", "unmatched"]
    assert [column_buttons(dialog, n) for n in range(3)] == [["All", "None"]] * 3
    assert [a.content if hasattr(a, "content") else a for a in dialog.actions] == ["Reset all", "Done"]


def test_the_filter_button_opens_the_dialog_and_done_closes_it():
    line = importance_line()
    page = FakePage()
    line._page = lambda: page
    line._filter_button.on_click(None)
    dialog = line.filter_dialog()
    assert page.dialogs == [dialog] and isinstance(dialog, CameraFilterDialog) and dialog.open
    line.open_filter_dialog()
    assert len(page.dialogs) == 1                                   # not a second one while it is open
    toggle(dialog, 2, 0, False)                                     # a change shows at once, the dialog stays open
    assert strip_ids(line) == [1, 3, 4] and dialog.open
    dialog.actions[1].on_click(None)
    assert not dialog.open


def test_the_importance_filter_hides_events_in_the_lanes_the_strip_and_what_shows():
    line = importance_line()
    dialog = CameraFilterDialog(line)
    toggle(dialog, 2, 4, False)                                     # Unmatched off
    assert strip_ids(line) == [1, 2, 3]
    assert sorted(e["id"] for e in line._visible_events()) == [1, 2, 3]
    line.set_importance_visible("critical", False)
    assert strip_ids(line) == [1, 3] and line._filter_label.value == "Filter (2)"
    line.seek(NOW - 86400)
    assert line.next_event() and line.current()["id"] == 1
    assert line.next_event() and line.current()["id"] == 3          # the critical unknown face skipped
    assert not line.next_event()
    line.show_all_importances()
    assert strip_ids(line) == [1, 2, 3, 4] and line._filter_label.value == "Filter"


def test_the_importance_filter_works_with_the_cameras_and_types_in_the_list():
    line = importance_line()
    line.set_view(CameraTimeline.LIST)
    line.set_importance_visible("unmatched", False)
    assert [r.data["id"] for r in line._list.controls] == [3, 2, 1]
    line.set_camera_visible(2, False)
    assert [r.data["id"] for r in line._list.controls] == [3, 1]
    line.set_kind_visible("person", False)
    assert [r.data["id"] for r in line._list.controls] == [1]
    assert line._filter_label.value == "Filter (3)"
    line.set_view(CameraTimeline.LANES)
    assert strip_ids(line) == [1]
    line.reset_filters()
    assert strip_ids(line) == [1, 2, 3, 4]


def test_none_all_and_reset_all_in_the_filter_dialog():
    line = importance_line()
    dialog = CameraFilterDialog(line)
    column_buttons_click(dialog, 2, "None")
    assert strip_ids(line) == [] and all(not b.value for b in dialog.boxes(2))
    assert line._filter_label.value == "Filter (5)"
    column_buttons_click(dialog, 2, "All")
    assert strip_ids(line) == [1, 2, 3, 4] and all(b.value for b in dialog.boxes(2))
    column_buttons_click(dialog, 1, "None")
    assert strip_ids(line) == [] and all(not b.value for b in dialog.boxes(1))
    column_buttons_click(dialog, 0, "None")
    assert [lane.data for lane in line._lanes.controls] == [] or line._lanes.controls[0].content.value == "no cameras selected"
    toggle(dialog, 2, 0, False)
    assert line._filter_label.value == f"Filter ({2 + len(line.kinds()) + 1})"
    dialog.actions[0].on_click(None)                                # Reset all
    assert strip_ids(line) == [1, 2, 3, 4] and line._filter_label.value == "Filter"
    assert all(b.value for n in range(3) for b in dialog.boxes(n))


def test_the_filter_button_counts_the_unchecked_of_all_three_columns():
    line = importance_line()
    assert line._filter_label.value == "Filter" and line._filter_label.color is None
    line.set_camera_visible(1, False)
    line.set_kind_visible("motion", False)
    line.set_importance_visible("normal", False)
    assert line._filter_label.value == "Filter (3)" and line._filter_label.color == ft.Colors.LIGHT_BLUE_300
    line.reset_filters()
    assert line._filter_label.value == "Filter" and line._filter_icon.color is None


def test_the_filter_dialog_columns_wrap_in_a_narrow_window():
    dialog = CameraFilterDialog(importance_line())
    assert dialog.content.controls[0].wrap and dialog.content.scroll == ft.ScrollMode.AUTO
    dialog.fit_window()
    assert dialog.content.width == CameraFilterDialog.WIDTH


def test_the_filter_dialog_columns_are_as_tall_as_their_entries_and_the_dialog_no_taller():
    line = importance_line()
    dialog = CameraFilterDialog(line)
    lists = [column.content.controls[1] for column in dialog.columns()]
    assert all(boxes.scroll is None and boxes.height is None for boxes in lists)    # no column scrolls on its own
    assert len(dialog.boxes(1)) >= 11                                               # every event type
    tallest = max(len(dialog.boxes(n)) for n in range(3))
    needed = CameraFilterDialog.HEAD_HEIGHT + CameraFilterDialog.ROW_HEIGHT * tallest
    dialog.fit_window()                                                            # not on a page: 1280 x 800
    assert dialog.content.height == dialog.columns_height() == needed              # as tall as the columns
    assert dialog.content.height < 800 - CameraFilterDialog.CHROME_HEIGHT          # no empty space below them
    dialog.window_size = lambda: (700, 1400)                                       # two columns a row, the third below
    dialog.fit_window()
    assert dialog.content.height == needed + CameraFilterDialog.RUN_SPACING + \
        CameraFilterDialog.HEAD_HEIGHT + CameraFilterDialog.ROW_HEIGHT * len(dialog.boxes(2))
    dialog.window_size = lambda: (400, 1600)                                       # one column a row
    dialog.fit_window()
    assert dialog.content.height == sum(CameraFilterDialog.HEAD_HEIGHT + CameraFilterDialog.ROW_HEIGHT *
                                        len(dialog.boxes(n)) for n in range(3)) + 2 * CameraFilterDialog.RUN_SPACING


def test_the_filter_dialog_content_scrolls_as_a_whole_in_a_low_window():
    dialog = CameraFilterDialog(importance_line())
    dialog.window_size = lambda: (400, 400)
    dialog.fit_window()
    assert dialog.content.scroll == ft.ScrollMode.AUTO
    assert dialog.content.height == 400 - CameraFilterDialog.CHROME_HEIGHT < dialog.columns_height()


########### previous / next beyond the range
class HistoryLoader(Loader):
    """the hub: at most `limit` events of the asked stretch, oldest first"""

    def __init__(self, events, limit=2000, fail=False):
        super().__init__(events)
        self.limit, self.fail = limit, fail

    def __call__(self, since, until):
        if self.fail:
            self.asked.append((since, until))
            return None
        return super().__call__(since, until)[:self.limit]


def history(events, **kwargs):
    line = CameraTimeline(HistoryLoader(events, **kwargs), lambda active: None, now=lambda: NOW)
    line.loader = line._load_events
    return line


def test_next_past_the_end_of_a_past_range_moves_the_range_to_the_next_event():
    events = [event(1, 1, NOW - 30 * 3600), event(2, 1, NOW - 20 * 3600), event(3, 1, NOW - 2 * 3600)]
    line = history(events)
    asyncio.run(line.set_range(NOW - 31 * 3600, NOW - 25 * 3600))         # 6h, in the past
    line.jump(line.events()[0])
    assert line.current()["id"] == 1 and not line.next_event()           # nothing loaded after it
    assert asyncio.run(line.step_event(True)) and line.current()["id"] == 2
    since, until = line.time_range()
    assert until - since == pytest.approx(6 * 3600)                       # the length stays
    assert since < NOW - 20 * 3600 < until and line.position() == NOW - 20 * 3600
    assert line._preset is None


def test_previous_before_the_start_of_the_range_moves_the_range_back_over_empty_stretches():
    events = [event(1, 1, NOW - 5 * 86400), event(2, 1, NOW - 3600)]
    line = history(events)
    line.seek(NOW - 86400)
    assert not line.prev_event()
    asked = len(line.loader.asked)
    assert asyncio.run(line.step_event(False)) and line.current()["id"] == 1
    since, until = line.time_range()
    assert until - since == pytest.approx(86400) and since == pytest.approx(NOW - 5 * 86400 - 86400 / 20)  # 5% inside
    assert len(line.loader.asked) - asked < 10                             # widening stretches back, then the range around it


def test_next_beyond_the_range_keeps_the_filters_and_stops_at_now():
    events = [event(1, 1, NOW - 30 * 3600), event(2, 2, NOW - 20 * 3600, kind="person"),
              event(3, 1, NOW - 19 * 3600, kind="person"), event(4, 1, NOW - 3600, kind="person")]
    line = history(events)
    asyncio.run(line.set_range(NOW - 31 * 3600, NOW - 25 * 3600))
    line.set_camera_visible(2, False)
    line.set_kind_visible("motion", False)
    line.seek(NOW - 25 * 3600)
    assert asyncio.run(line.step_event(True)) and line.current()["id"] == 3   # Door's and the motion skipped
    line.seek(line.time_range()[1])
    assert asyncio.run(line.step_event(True)) and line.current()["id"] == 4
    since, until = line.time_range()
    assert until <= NOW and since < NOW - 3600 < until                    # not past now, the event in view
    line.seek(line.time_range()[1])
    before = line.time_range()
    assert not asyncio.run(line.step_event(True)) and line.time_range() == before and line.position() == before[1]


def test_nothing_beyond_the_range_or_no_hub_leaves_the_range_as_it_was():
    line = history([event(1, 1, NOW - 3600)])
    before = line.time_range()
    line.seek(NOW - 86400)
    assert not asyncio.run(line.step_event(False)) and line.time_range() == before
    line = history([event(1, 1, NOW - 3 * 86400), event(2, 1, NOW - 3600)])
    line.seek(NOW - 86400)
    line.loader.fail = True
    assert not asyncio.run(line.step_event(False)) and line.time_range() == before


def test_next_inside_the_range_does_not_ask_the_hub():
    line = loaded()
    line.seek(NOW - 86400)
    asked = len(line.loader.asked)
    assert asyncio.run(line.step_event(True)) and line.current()["id"] == 1
    assert len(line.loader.asked) == asked


def test_previous_with_no_earlier_event_asks_the_hub_only_a_few_times():
    real_now = 1_766_000_000.0
    loader = HistoryLoader([event(1, 1, real_now - 600)])
    line = CameraTimeline(loader, lambda active: None, now=lambda: real_now)
    asyncio.run(line.set_preset("1h"))
    line.seek(real_now - 3600)
    before = line.time_range()
    asked = len(loader.asked)
    assert not asyncio.run(line.step_event(False)) and line.time_range() == before
    assert len(loader.asked) - asked < 25
    assert loader.asked[-1][0] == 0.0                                      # looked back to the beginning


def test_previous_finds_an_event_days_earlier_across_widened_stretches():
    real_now = 1_766_000_000.0
    loader = HistoryLoader([event(1, 1, real_now - 9 * 86400), event(2, 1, real_now - 600)])
    line = CameraTimeline(loader, lambda active: None, now=lambda: real_now)
    asyncio.run(line.set_preset("1h"))
    line.seek(real_now - 3600)
    asked = len(loader.asked)
    assert asyncio.run(line.step_event(False)) and line.current()["id"] == 1
    assert len(loader.asked) - asked < 25
    since, until = line.time_range()
    assert until - since == pytest.approx(3600) and since < real_now - 9 * 86400 < until


def test_previous_over_a_widened_stretch_cut_at_the_hubs_limit_finds_the_nearest_event():
    real_now = 1_766_000_000.0
    # older motion events fill the hub's oldest-first answer, the nearest person event before the range comes after them
    old = [event(i, 1, real_now - 20 * 86400 + i * 60) for i in range(1, 2101)]
    near = event(5000, 1, real_now - 3 * 86400, kind="person")
    loader = HistoryLoader(old + [near, event(5001, 1, real_now - 600)], limit=CameraTimeline.EVENTS_LIMIT)
    line = CameraTimeline(loader, lambda active: None, now=lambda: real_now)
    asyncio.run(line.set_preset("1h"))
    line.set_kind_visible("motion", False)
    line.seek(real_now - 3600)
    assert asyncio.run(line.step_event(False)) and line.current()["id"] == 5000


def test_next_beyond_the_range_moves_it_by_a_tenth_when_the_event_is_near_its_end():
    span = 6 * 3600
    events = [event(1, 1, NOW - 30 * 3600), event(2, 1, NOW - 25 * 3600 + 600)]    # 10 min past the end
    line = history(events)
    asyncio.run(line.set_range(NOW - 31 * 3600, NOW - 25 * 3600))
    line.seek(NOW - 27 * 3600)                                            # not near the edge
    assert asyncio.run(line.step_event(True)) and line.current()["id"] == 2
    assert line.time_range() == pytest.approx((NOW - 31 * 3600 + span / 10, NOW - 25 * 3600 + span / 10))


def test_previous_beyond_the_range_moves_it_by_a_tenth_when_the_event_is_near_its_start():
    span = 6 * 3600
    events = [event(1, 1, NOW - 31 * 3600 - 300), event(2, 1, NOW - 26 * 3600)]
    line = history(events)
    asyncio.run(line.set_range(NOW - 31 * 3600, NOW - 25 * 3600))
    line.seek(NOW - 28 * 3600)
    assert asyncio.run(line.step_event(False)) and line.current()["id"] == 1
    assert line.time_range() == pytest.approx((NOW - 31 * 3600 - span / 10, NOW - 25 * 3600 - span / 10))


def test_a_far_event_beyond_the_range_moves_it_just_far_enough_to_have_it_inside():
    span = 6 * 3600
    events = [event(1, 1, NOW - 30 * 3600), event(2, 1, NOW - 20 * 3600)]    # 5h past the end
    line = history(events)
    asyncio.run(line.set_range(NOW - 31 * 3600, NOW - 25 * 3600))
    line.seek(NOW - 30 * 3600)
    assert asyncio.run(line.step_event(True)) and line.current()["id"] == 2
    assert line.time_range()[1] == pytest.approx(NOW - 20 * 3600 + span / 20)
    assert line.time_range()[1] - line.time_range()[0] == pytest.approx(span)
    line = history([event(1, 1, NOW - 40 * 3600), event(2, 1, NOW - 26 * 3600)])
    asyncio.run(line.set_range(NOW - 31 * 3600, NOW - 25 * 3600))
    line.seek(NOW - 26 * 3600)
    assert asyncio.run(line.step_event(False)) and line.current()["id"] == 1
    assert line.time_range()[0] == pytest.approx(NOW - 40 * 3600 - span / 20)


def test_next_and_previous_go_by_where_the_event_is_jumped_to():
    start = NOW - 7200
    # detected 20 min after it started: started before the playhead, jumped to after it
    late = {**event(2, 1, start, start + 1500, "face"), "detected_at": start + 1200}
    line = loaded([event(1, 1, start - 600), late, event(3, 1, start + 3000)])
    line.seek(start + 600)
    assert line.next_event() and line.current()["id"] == 2 and line.position() == start + 1200
    line.seek(start + 900)
    assert line.prev_event() and line.current()["id"] == 1


def test_a_refresh_does_not_push_a_playhead_near_the_start_of_a_range_ending_at_now():
    clock = [NOW]
    line = ticking(loaded(), clock)
    asyncio.run(line.set_preset("1h"))
    line.seek(NOW - 3500)
    before = line.time_range()
    clock[0] = NOW + 600
    asyncio.run(line.refresh())
    assert line.time_range() == before and line.position() == NOW - 3500
    line.seek(NOW - 1800)                                                 # stays in view when it moves on
    asyncio.run(line.refresh())
    assert line.time_range() == (NOW + 600 - 3600, NOW + 600) and line.position() == NOW - 1800


def test_the_timeline_shown_again_keeps_the_playhead_where_it_was(page):
    cameras = managed(page)
    cameras.show_timeline()
    page.run()
    line = cameras.timeline()
    at = line.time_range()[0] + 3600                        # nothing at the playhead there
    line.seek(at)
    cameras.show_live()
    cameras.show_timeline()
    page.run()
    assert cameras.timeline().position() == at and cameras.timeline().current() is None


def _at(h, m, s):
    from datetime import datetime
    return datetime(2026, 12, 20, h, m, s).timestamp()


def test_previous_at_the_left_edge_reaches_an_event_that_began_before_the_range_and_goes_on():
    since, until = _at(3, 27, 0), _at(4, 27, 0)
    straddling = {**event(2, 1, _at(3, 26, 40), _at(3, 28, 0)), "detected_at": _at(3, 26, 47)}
    line = history([event(1, 1, _at(3, 10, 0), _at(3, 10, 5)), straddling, event(3, 1, _at(3, 50, 0))])
    line._now = lambda: until
    asyncio.run(line.set_range(since, until))
    line.seek(_at(3, 27, 14))                                              # the playhead on the left edge
    assert asyncio.run(line.step_event(False)) and line.current()["id"] == 2
    assert line.position() == _at(3, 26, 47)                              # not clamped to the edge
    assert line.time_range()[0] <= _at(3, 26, 47) and line.time_range()[1] - line.time_range()[0] == pytest.approx(3600)
    assert asyncio.run(line.step_event(False)) and line.current()["id"] == 1   # on past it
    assert line.position() == _at(3, 10, 0) and line.time_range()[0] <= _at(3, 10, 0)
    before = line.time_range()
    assert not asyncio.run(line.step_event(False)) and line.time_range() == before


def test_next_at_the_right_edge_reaches_an_event_detected_after_the_range():
    since, until = _at(1, 0, 0), _at(2, 0, 0)
    straddling = {**event(2, 1, _at(1, 59, 0), _at(2, 5, 0), "face"), "detected_at": _at(2, 0, 30)}
    line = history([event(1, 1, _at(1, 30, 0)), straddling, event(3, 1, _at(2, 20, 0))])
    line._now = lambda: _at(4, 0, 0)
    asyncio.run(line.set_range(since, until))
    line.seek(_at(1, 59, 50))
    assert asyncio.run(line.step_event(True)) and line.current()["id"] == 2
    assert line.position() == _at(2, 0, 30) and line.time_range()[1] >= _at(2, 0, 30)
    assert line.time_range()[1] - line.time_range()[0] == pytest.approx(3600)
    assert asyncio.run(line.step_event(True)) and line.current()["id"] == 3
    assert line.position() == _at(2, 20, 0) and line.time_range()[1] >= _at(2, 20, 0)


def test_next_with_no_later_event_ends_although_the_clock_goes_on_and_previous_still_works():
    from datetime import datetime
    at = lambda h, m, s: datetime(2026, 12, 20, h, m, s).timestamp()
    clock = [at(5, 38, 0)]
    def now():                                  # the wall clock, a little later on every call
        clock[0] += 0.05
        return clock[0]
    loader = HistoryLoader([event(1, 1, at(4, 58, 0)), event(2, 2, at(5, 14, 15), at(5, 14, 31)),
                            event(3, 1, at(5, 14, 16), at(5, 14, 24))])
    line = CameraTimeline(loader, lambda a: None, now=now)
    asyncio.run(line.set_range(at(4, 31, 0), at(5, 31, 0)))          # a custom range ending before now
    line.jump(next(e for e in line.events() if e["id"] == 3))
    asked = len(loader.asked)
    async def bounded(forward):
        return await asyncio.wait_for(line.step_event(forward), 5)
    assert not asyncio.run(bounded(True)) and not line._stepping
    assert len(loader.asked) - asked == 1
    assert asyncio.run(bounded(False)) and line.current()["id"] == 2 and not line._stepping
