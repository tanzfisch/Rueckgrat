"""#273 the detection in the surveillance app: the boxes over a still (CameraBoxes, letterboxed), the toggle on the page,
the new kinds on the timeline, the details, deleting an event (cell button, confirmation, hub client), the camera dialog's
Detection and Ignore zones cards and the zone editor. no window, no camera, the hub is a stand-in"""
import asyncio

import flet as ft
import pytest

from app.utils import Hub
from rueckgrat_client.common.camera.ui.camera_boxes import CameraBoxes
from rueckgrat_client.common.camera.ui.camera_tile import CameraTile
from rueckgrat_client.ui.camera_dialog import CameraDialog
from rueckgrat_client.ui.camera_event_cell import CameraEventCell
from rueckgrat_client.ui.camera_event_dialog import CameraEventDialog
from rueckgrat_client.ui.camera_timeline import CameraTimeline
from rueckgrat_client.ui.camera_zone_dialog import CameraZoneDialog
from tests.test_camera_timeline import NOW, event, loaded, managed, body, page  # noqa: F401  (the page fixture)


def jpeg(width: int, height: int) -> bytes:
    """the start of a JPEG: an APP0 segment, then the frame header with the size"""
    return (b"\xff\xd8\xff\xe0\x00\x06JFIF\xff\xc0\x00\x11\x08" + height.to_bytes(2, "big") + width.to_bytes(2, "big")
            + b"\x03" + b"\x00" * 12 + b"\xff\xd9")


def run(handler, *args):
    result = handler(*args)
    return asyncio.run(result) if asyncio.iscoroutine(result) else result


########### CameraBoxes
def test_the_size_comes_from_the_jpeg_header():
    assert CameraBoxes.jpeg_size(jpeg(1920, 1080)) == (1920, 1080)
    assert CameraBoxes.jpeg_size(b"not a jpeg") == (0, 0) and CameraBoxes.jpeg_size(b"\xff\xd8\xff") == (0, 0)


def test_boxes_are_drawn_where_the_letterboxed_picture_is():
    boxes = CameraBoxes()
    boxes.show([{"kind": "animal", "label": "dog", "box": [0.5, 0.5, 1.0, 1.0], "score": 0.81}], jpeg(1600, 900))
    assert boxes.picture_rect(800, 900) == pytest.approx((0, 225, 800, 450))     # bars above and below
    assert boxes.picture_rect(1000, 450) == pytest.approx((100, 0, 800, 450))    # bars at the sides
    rect, text = boxes.shapes_for(1000, 450)
    assert (rect.x, rect.y, rect.width, rect.height) == pytest.approx((500, 225, 400, 225))
    assert rect.paint.color == CameraBoxes.COLORS["animal"] and text.value == "dog 81%"


def test_boxes_show_only_when_switched_on_and_there_are_some():
    boxes = CameraBoxes()
    boxes.set_canvas_size(320, 180)
    boxes.show([{"kind": "person", "box": [0, 0, 0.5, 0.5], "score": 0.9}, {"kind": "glass_break", "box": []}], jpeg(320, 180))
    assert len(boxes.boxes()) == 1 and not boxes.visible and boxes.shapes == []    # a sound has no rectangle
    boxes.set_showing(True)
    assert boxes.visible and len(boxes.shapes) == 2
    boxes.show([], None)
    assert not boxes.visible and boxes.shapes == []
    assert CameraBoxes.label({"kind": "face", "label": "Martin", "score": 0.7}) == "Martin"   # names without a score


def test_the_tile_keeps_the_boxes_over_its_still():
    tile = CameraTile("Barn")
    layers = tile.content.controls
    assert tile.boxes_overlay() in layers and layers.index(tile.boxes_overlay()) == len(layers) - 2   # under the name
    tile.show_still(jpeg(640, 360))
    tile.show_boxes([{"kind": "fire", "label": "fire", "box": [0.1, 0.1, 0.2, 0.2]}])
    tile.set_boxes_showing(True)
    assert tile.boxes_overlay().visible and tile.boxes_overlay().boxes()[0]["kind"] == "fire"


########### CameraEventCell
def test_the_cell_draws_the_events_boxes_and_its_faces_with_their_names():
    shown = event(5, 1, NOW, kind="face", faces=[{"id": 1, "box": [0.1, 0.1, 0.2, 0.2], "score": 0.9, "name": "Martin"},
                                                  {"id": 2, "box": [0.3, 0.1, 0.4, 0.2], "score": 0.8, "name": ""}])
    shown["boxes"] = [{"kind": "person", "box": [0, 0, 0.5, 1], "score": 0.9}, {"kind": "face", "box": [0.1, 0.1, 0.2, 0.2]},
                      {"kind": "animal", "label": "dog", "box": [0.6, 0.5, 0.9, 1], "score": 0.7}]
    boxes = CameraEventCell.overlay_boxes(shown)
    assert [b["kind"] for b in boxes] == ["person", "animal", "face", "face"]
    assert [b["label"] for b in boxes[2:]] == ["Martin", "unknown 2"] and CameraEventCell.overlay_boxes(None) == []


def face_labels_under_the_picture(event: dict) -> list[str]:
    """the faces as the details under the picture name them (CameraEventDialog)"""
    dialog = CameraEventDialog("Barn", event, b"snap")
    row = dialog.content.controls[-1].controls
    start = next(i for i, c in enumerate(row) if isinstance(c, ft.Text) and c.value == "Face:")
    return [c.value for c in row[start + 1:] if isinstance(c, ft.Text) and c.value]


FACE_BOX = [0.1, 0.1, 0.2, 0.2]


@pytest.mark.parametrize("names", [[""], ["", ""], ["Martin", "", ""], ["", "Martin", ""], ["Martin", "Ann"]])
def test_the_unknown_faces_boxes_have_the_number_of_the_details_under_the_picture(names):
    shown = event(5, 1, NOW, kind="face", faces=[{"id": i, "box": FACE_BOX, "score": 0.9, "name": name}
                                                  for i, name in enumerate(names, 1)])
    boxes = [b["label"] for b in CameraEventCell.overlay_boxes(shown) if b["kind"] == "face"]
    under = face_labels_under_the_picture(shown)
    assert len(boxes) == len(under) == len(names)
    for box, detail in zip(boxes, under):
        assert box == detail.replace("unknown person", "unknown")
    if names == ["Martin", "", ""]:
        assert boxes == ["Martin", "unknown 2", "unknown 3"] and under == ["Martin", "unknown person 2", "unknown person 3"]
    if names == [""]:
        assert boxes == ["unknown 1"] and under == ["unknown person 1"]


def test_a_face_without_a_box_still_counts_for_the_numbers():
    shown = event(5, 1, NOW, kind="face", faces=[{"id": 1, "box": [], "score": 0.9, "name": ""},
                                                  {"id": 2, "box": FACE_BOX, "score": 0.8, "name": ""}])
    assert [b["label"] for b in CameraEventCell.overlay_boxes(shown)] == ["unknown 2"]
    assert face_labels_under_the_picture(shown) == ["unknown person 1", "unknown person 2"]


def test_the_cell_has_a_delete_button_only_with_an_event_and_a_handler():
    deleted = []

    async def on_delete(e):
        deleted.append(e["id"])
    cell = CameraEventCell({"id": 1, "name": "Barn"}, on_delete=on_delete)
    cell.show(None, None)
    assert not cell.delete_button().visible
    cell.show(event(9, 1, NOW), jpeg(64, 36))
    assert cell.delete_button().visible
    run(cell.delete_button().on_click, None)
    assert deleted == [9]
    plain = CameraEventCell({"id": 1, "name": "Barn"})
    plain.show(event(9, 1, NOW), None)
    assert not plain.delete_button().visible
    plain.set_boxes_showing(True)
    assert plain.boxes_showing()


########### CameraTimeline and the details
def test_the_new_kinds_have_colours_of_their_own():
    kinds = ["animal", "fire", "glass_break", "alarm", "barking", "baby_cry"]
    colors = [CameraTimeline.COLORS[k] for k in kinds]
    assert len(set(colors)) == len(kinds) and not set(colors) & {CameraTimeline.COLORS[k] for k in ("motion", "person", "face")}
    assert all(k in CameraTimeline.PRIORITY for k in kinds)


def test_a_deleted_event_goes_from_the_timeline():
    line = loaded()
    assert line.remove_event(2) and [e["id"] for e in line.events()] == [1, 3]
    assert not line.remove_event(2)


def test_the_details_count_people_and_list_what_was_found():
    shown = {"person_count": 3, "boxes": [{"kind": "animal", "label": "dog", "box": [0, 0, 1, 1], "score": 0.81},
                                         {"kind": "fire", "label": "fire", "box": [0, 0, 1, 1]}]}
    assert CameraEventDialog._detection_details(shown) == [("People", "3 at once"), ("Found", "dog 81%, fire")]
    assert CameraEventDialog._detection_details({"person_count": 1, "boxes": []}) == []


########### CamerasPage: the boxes toggle and deleting
def test_the_boxes_toggle_switches_every_cells_overlay(page):
    cameras = managed(page)
    cameras.show_timeline()
    page.run()
    cells = body(cameras).controls[1].controls
    assert cameras.boxes_button().visible and not cameras.boxes_showing()
    assert cameras.toggle_boxes() and all(c.boxes_showing() for c in cells) and cameras.boxes_button().selected
    assert not cameras.toggle_boxes() and not any(c.boxes_showing() for c in cells)
    cameras.show_live()
    assert cameras.boxes_button().visible      # the toggle shows in Live too


def test_deleting_asks_first_then_the_hub_deletes_and_the_timeline_drops_it(page, monkeypatch):
    asked = []
    monkeypatch.setattr(Hub, "delete_camera_event", classmethod(lambda cls, event_id: asked.append(event_id) or True))
    cameras = managed(page)
    cameras.show_timeline()
    page.run()
    target = next(e for e in cameras.timeline().events() if e["id"] == 3)
    asyncio.run(cameras._confirm_delete(target))
    dialog = page.dialogs[-1]
    assert dialog.open and dialog.title.value == "Delete event"
    cancel, delete = dialog.actions
    run(cancel.on_click, None)
    assert not dialog.open and asked == []
    asyncio.run(cameras._confirm_delete(target))
    run(page.dialogs[-1].actions[1].on_click, None)
    assert asked == [3] and [e["id"] for e in cameras.timeline().events()] == [1, 2]
    assert cameras._info.value == "event deleted"


def test_an_event_the_hub_refused_to_delete_stays(page, monkeypatch):
    monkeypatch.setattr(Hub, "delete_camera_event", classmethod(lambda cls, event_id: False))
    cameras = managed(page)
    cameras.show_timeline()
    page.run()
    assert not asyncio.run(cameras.delete_event({"id": 3}))
    assert len(cameras.timeline().events()) == 3 and cameras._info.value == ""
    assert page.dialogs[-1].content.value == "the hub refused it"      # a message box, not the top bar


def test_the_hub_client_deletes_with_the_events_route(monkeypatch):
    sent = []
    monkeypatch.setattr(Hub, "_json", classmethod(lambda cls, send, path, timeout=10, **kw: sent.append((send.__name__, path)) or {"status": "deleted"}))
    assert Hub.delete_camera_event(12) and sent == [("delete", "/cameras/events/12")]
    monkeypatch.setattr(Hub, "_json", classmethod(lambda cls, send, path, timeout=10, **kw: None))
    assert not Hub.delete_camera_event(12)


########### CameraDialog: Detection and Ignore zones
SETTINGS = {"feed_interrupted_enabled": True, "feed_interrupted_grace_seconds": 300, "feed_interrupted_black_threshold": 16,
            "log_mode": "images", "motion_enabled": True, "person_enabled": True, "face_enabled": True, "animal_enabled": True,
            "fire_enabled": True, "audio_enabled": False, "glass_break_enabled": True, "alarm_enabled": True,
            "barking_enabled": True, "baby_cry_enabled": True,
            "ignore_zones": [{"name": "road", "box": [0, 0, 0.3, 0.2], "scope": "motion", "mask_snapshot": False}]}


async def nothing(*a):
    pass


def camera_dialog(settings=SETTINGS) -> CameraDialog:
    return CameraDialog({"id": 1, "name": "Barn", "label": "Barn", "settings": dict(settings)}, nothing)


def texts(control) -> list[str]:
    """every Text's value under a control"""
    found = [control.value] if isinstance(control, ft.Text) else []
    for name in ("content", "controls", "title"):
        child = getattr(control, name, None)
        for c in child if isinstance(child, list) else [child] if isinstance(child, ft.Control) else []:
            found += texts(c)
    return found


def fields(control) -> list[ft.TextField]:
    found = [control] if isinstance(control, ft.TextField) else []
    for name in ("content", "controls"):
        child = getattr(control, name, None)
        for c in child if isinstance(child, list) else [child] if isinstance(child, ft.Control) else []:
            found += fields(c)
    return found


def test_a_hub_without_detection_settings_shows_no_detection_cards():
    settings = {k: v for k, v in SETTINGS.items() if k.startswith("feed_interrupted_")}
    dialog = camera_dialog(settings)
    assert "Detection" not in texts(dialog.content) and set(dialog.settings()) == set(settings)


def test_the_detection_card_changes_the_settings_without_importance_numbers():
    dialog = camera_dialog()
    shown = texts(dialog.content)
    assert "Detection" in shown and "Ignore zones" in shown
    assert not any("mportance" in (f.label or "") for f in fields(dialog.content))
    assert "settings" not in dialog.changes()                            # nothing changed yet
    dialog._log_mode.selected = ["text"]
    dialog._detectors["animal"].value = False
    dialog._detectors["person"].value = False
    dialog._detectors_changed(None)
    assert dialog._detectors["face"].disabled                             # faces are looked for in people
    assert all(box.disabled for box in dialog._sounds.values())           # sound off
    dialog._audio.value = True
    dialog._audio_changed(None)
    assert not any(box.disabled for box in dialog._sounds.values())
    dialog._sounds["barking"].value = False
    settings = dialog.settings()
    assert settings["log_mode"] == "text" and not settings["animal_enabled"] and not settings["person_enabled"]
    assert settings["audio_enabled"] and not settings["barking_enabled"] and settings["glass_break_enabled"]


def test_zones_are_listed_added_and_removed():
    dialog = camera_dialog()
    assert len(dialog.zone_rows()) == 1 and "road" in texts(dialog.zone_rows()[0]) and "Motion" in texts(dialog.zone_rows()[0])
    dialog.add_zone({"name": "", "box": [0.5, 0.5, 0.9, 0.9], "scope": "all", "mask_snapshot": True})
    assert "Zone 2" in texts(dialog.zone_rows()[1]) and dialog.zone_rows()[1].controls[0].icon == ft.Icons.VISIBILITY_OFF
    assert len(dialog.settings()["ignore_zones"]) == 2
    dialog.remove_zone(0)
    assert [z["scope"] for z in dialog.settings()["ignore_zones"]] == ["all"]
    dialog.remove_zone(0)
    assert dialog.settings()["ignore_zones"] == [] and texts(dialog.zone_rows()[0]) == ["none yet"]


########### CameraZoneDialog
def test_a_dragged_rectangle_becomes_a_zone_in_shares_of_the_picture():
    zone_dialog = CameraZoneDialog(nothing)
    assert zone_dialog.zone() is None and zone_dialog._add.disabled
    width, height = zone_dialog._width, zone_dialog._height
    zone_dialog.start_drag(width * 0.8, height * 0.9)
    zone_dialog.drag_to(width * 0.2, height * 0.5)                     # dragged up and left: still a box
    assert zone_dialog.box() == pytest.approx([0.2, 0.5, 0.8, 0.9]) and not zone_dialog._add.disabled
    zone_dialog.drag_to(width * 2, -10)                                # beyond the picture: up to its edge
    assert zone_dialog.box() == pytest.approx([0.8, 0.0, 1.0, 0.9])
    zone_dialog.start_drag(10, 10)
    zone_dialog.drag_to(11, 11)                                        # a click is no zone
    assert zone_dialog.box() is None and zone_dialog._add.disabled


def test_only_a_zone_everything_ignores_can_black_out_snapshots():
    added = []

    async def on_add(zone):
        added.append(zone)
    zone_dialog = CameraZoneDialog(on_add)
    zone_dialog.start_drag(0, 0)
    zone_dialog.drag_to(100, 100)
    zone_dialog._name.value = "  neighbour "
    zone_dialog._privacy.value = True
    assert zone_dialog.zone()["mask_snapshot"] and zone_dialog.zone()["name"] == "neighbour"
    zone_dialog._scope.value = "person"
    zone_dialog._scope_changed(None)
    assert zone_dialog._privacy.disabled and not zone_dialog._privacy.value and not zone_dialog.zone()["mask_snapshot"]
    run(zone_dialog._add_clicked, None)
    assert added and added[0]["scope"] == "person" and not zone_dialog.open


def test_the_drawing_area_takes_the_pictures_aspect_ratio():
    zone_dialog = CameraZoneDialog(nothing)
    zone_dialog.set_picture(jpeg(400, 300))
    assert zone_dialog._height == round(zone_dialog._width * 0.75) and zone_dialog._picture.visible


########### the smoke threshold slider
def smoke_dialog(threshold=60, **changes) -> CameraDialog:
    return camera_dialog({**SETTINGS, "smoke_threshold": threshold, **changes})


def test_a_hub_without_the_smoke_threshold_shows_no_slider():
    assert camera_dialog().smoke_slider() is None


def test_the_detection_card_has_a_smoke_threshold_slider_showing_the_percentage():
    dialog = smoke_dialog()
    slider = dialog.smoke_slider()
    assert isinstance(slider, ft.Slider) and slider.value == 60 and (slider.min, slider.max) == (45, 95)
    assert slider.divisions == 50 and dialog._smoke_label.value == "Smoke from 60%"
    card = next(c for c in dialog.content.controls if isinstance(c, ft.Container) and "Detection" in texts(c))
    rows = card.content.controls
    assert rows.index(next(r for r in rows if isinstance(r, ft.Row) and slider in r.controls)) == rows.index(next(r for r in rows if isinstance(r, ft.Row) and dialog._detectors["fire"] in r.controls)) + 1
    assert "settings" not in dialog.changes()
    slider.value = 75
    dialog._smoke_changed(None)
    assert dialog._smoke_label.value == "Smoke from 75%" and dialog.changes()["settings"] == {"smoke_threshold": 75}
    dialog._detectors["fire"].value = False
    dialog._detectors_changed(None)
    assert slider.disabled                                             # matters only while fire is looked for


def test_a_smoke_threshold_outside_the_sliders_range_stays_as_it_is():
    slider = smoke_dialog(30).smoke_slider()
    assert slider.value == 30 and slider.min == 30
    assert "settings" not in smoke_dialog(30).changes()


########### #302 the recording fps and the detection interval
def test_the_detection_card_has_the_recording_fps_and_detection_interval_sliders():
    assert camera_dialog().recording_fps_slider() is None and camera_dialog().detection_slider() is None   # a hub without them
    dialog = camera_dialog({**SETTINGS, "recording_fps": 5, "detection_ms": 1000})
    fps, detect = dialog.recording_fps_slider(), dialog.detection_slider()
    assert (fps.min, fps.max, fps.value) == (1, 15, 5) and dialog._fps_label.value == "Record 5 fps"
    assert (detect.min, detect.max, detect.value) == (0.5, 10.0, 1.0) and dialog._detect_label.value == "Detect every 1 s"
    assert "settings" not in dialog.changes()
    fps.value = 10
    dialog._fps_changed(None)
    detect.value = 2.5
    dialog._detect_changed(None)
    assert dialog._fps_label.value == "Record 10 fps" and dialog._detect_label.value == "Detect every 2.5 s"
    assert dialog.changes()["settings"] == {"recording_fps": 10, "detection_ms": 2500}


########### #302 boxes faded on frames other than the one they were detected on
def test_boxes_are_faded_only_on_clip_frames_other_than_the_snapshot():
    clip = {"id": 5, "frames": 15}
    assert not CameraEventCell.boxes_faded(clip, b"snap", b"snap")             # the frame the detection was made on
    assert CameraEventCell.boxes_faded(clip, b"frame-3", b"snap")              # another frame of the clip
    assert not CameraEventCell.boxes_faded(clip, b"frame-3", None)              # the snapshot not loaded yet
    assert not CameraEventCell.boxes_faded({"id": 6, "frames": 0}, b"other", b"snap")   # no clip: the snapshot
    assert not CameraEventCell.boxes_faded(None, b"other", b"snap")


def test_faded_boxes_are_drawn_at_40_percent():
    boxes = CameraBoxes()
    boxes.set_showing(True)
    found = [{"kind": "person", "box": [0.1, 0.1, 0.5, 0.5], "score": 0.9}]
    boxes.show(found, None)
    full = boxes.shapes_for(640, 360)
    boxes.show(found, None, faded=True)
    faded = boxes.shapes_for(640, 360)
    assert full[0].paint.color == CameraBoxes.COLORS["person"]
    assert faded[0].paint.color == ft.Colors.with_opacity(0.4, CameraBoxes.COLORS["person"])
    assert faded[1].style.bgcolor == ft.Colors.with_opacity(0.4, CameraBoxes.COLORS["person"])


########### #302 boxes faded by the time of the frame they were detected on
def test_boxes_are_faded_by_time_on_frames_other_than_the_detection_frame():
    times = [10.0 + 0.2 * i for i in range(20)]
    clip = {"id": 5, "frames": 20, "detected_at": 11.2}
    faded = lambda at, ev=clip: CameraEventCell.boxes_faded(ev, b"frame", b"snap", at, times)
    assert not faded(11.2)                                   # the frame the detection was made on
    assert faded(11.0) and faded(11.4) and faded(10.0)
    assert not faded(None)                                   # the snapshot itself
    later = {**clip, "detected_at": 11.27}                   # detected between two clip frames: the nearest one
    assert not faded(11.2, later) and faded(11.4, later)
    assert CameraEventCell.detection_frame(times, 20.0) is None   # none within half a frame interval
    assert faded(13.8, {**clip, "detected_at": 20.0})
    # stored before detected_at was kept: the snapshot's frame by its JPEG, as before
    old = {"id": 6, "frames": 20, "detected_at": None}
    assert not CameraEventCell.boxes_faded(old, b"snap", b"snap", 10.0, times)
    assert CameraEventCell.boxes_faded(old, b"frame", b"snap", 10.0, times)
