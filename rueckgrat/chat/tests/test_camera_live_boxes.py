"""the detection boxes in the live view: the shared cameras page (surveillance app and chat's cameras tool)
asks the hub for the detection's latest boxes while Live shows and the boxes toggle is on, and draws them on the live
tiles in the timeline's style. no window, no camera, the hub is a stand-in"""
import asyncio

import pytest

from rueckgrat_client.common.camera.ui.camera_tile import CameraTile
from rueckgrat_client.ui.cameras_page import CamerasPage
from rueckgrat_client.utils.hub import Hub
from tests.test_camera_detection_ui import jpeg
from tests.test_camera_timeline import managed, page  # noqa: F401

PERSON = {"kind": "person", "label": "person", "box": [0.1, 0.1, 0.4, 0.9], "score": 0.9}


@pytest.fixture
def hub(monkeypatch):
    answers = {"detections": {"1": [PERSON], "2": []}, "asked": 0}

    def detections(cls):
        answers["asked"] += 1
        return answers["detections"]

    monkeypatch.setattr(Hub, "get_camera_detections", classmethod(detections))
    monkeypatch.setattr(Hub, "get_camera_snapshot", classmethod(lambda cls, camera_id: jpeg(640, 360)))
    return answers


def tiles(cameras):
    return dict(cameras._live_tiles)


def test_the_live_tile_draws_the_boxes_over_the_stream_where_the_picture_is():
    tile = CameraTile("Door", "")
    tile.show_live_boxes([PERSON], jpeg(640, 360))
    overlay = tile.boxes_overlay()
    assert not overlay.visible                                   # off until the toggle
    tile.set_boxes_showing(True)
    assert overlay.visible and overlay.boxes() == [PERSON]
    assert overlay.picture_rect(800, 900) == pytest.approx((0, 225, 800, 450))   # letterboxed like the timeline
    tile.show_live_boxes([], jpeg(640, 360))
    assert not overlay.visible and overlay.shapes == []          # nothing found: no boxes


def test_the_boxes_toggle_shows_in_live_and_timeline(page, hub):
    cameras = managed(page)
    button = cameras.boxes_button()
    assert button.visible and button in cameras._bar_controls.controls
    cameras.toggle_boxes()
    assert all(t.boxes_overlay().is_showing() for t in tiles(cameras).values())
    cameras.show_timeline()
    assert button.visible and button not in cameras._bar_controls.controls
    cameras.show_live()
    assert button.visible and button in cameras._bar_controls.controls and cameras.boxes_showing()
    assert all(t.boxes_overlay().is_showing() for t in tiles(cameras).values())


def test_the_live_view_draws_the_latest_boxes_and_clears_them_when_gone(page, hub):
    cameras = managed(page)
    cameras.toggle_boxes()
    asyncio.run(cameras._refresh_live_boxes())
    shown = tiles(cameras)
    assert shown[1].boxes_overlay().boxes() == [PERSON] and shown[1].boxes_overlay().visible
    assert shown[2].boxes_overlay().boxes() == [] and not shown[2].boxes_overlay().visible
    hub["detections"] = {"2": [PERSON]}                           # camera 1: nothing any more, or stale at the node
    asyncio.run(cameras._refresh_live_boxes())
    assert shown[1].boxes_overlay().boxes() == [] and not shown[1].boxes_overlay().visible
    assert shown[2].boxes_overlay().boxes() == [PERSON]
    cameras.toggle_boxes()
    assert not any(t.boxes_overlay().visible for t in shown.values())
    asked = hub["asked"]
    asyncio.run(cameras._live_boxes_loop())                      # switched off: the loop does not ask and ends
    assert hub["asked"] == asked and not cameras._live_boxes_running


def test_the_live_boxes_loop_ends_when_live_is_left_or_the_page_closes(page, hub, monkeypatch):
    cameras = managed(page)
    cameras.toggle_boxes()

    async def leave_live(seconds):
        cameras.show_timeline()

    monkeypatch.setattr(asyncio, "sleep", leave_live)
    cameras._live_boxes_running = True
    asyncio.run(cameras._live_boxes_loop())
    assert hub["asked"] == 1 and not cameras._live_boxes_running
    cameras.show_live()
    assert cameras._live_boxes_running and page.tasks[-1][0] == cameras._live_boxes_loop   # back in Live: started again
    page.tasks.clear()

    async def close(seconds):
        cameras.close()

    monkeypatch.setattr(asyncio, "sleep", close)
    asyncio.run(cameras._live_boxes_loop())
    assert hub["asked"] == 2 and not cameras._live_boxes_running


def test_the_camera_on_its_own_gets_the_live_boxes_too(page, hub):
    cameras = managed(page)
    cameras.toggle_boxes()
    cameras._open_single(cameras._cameras[0])
    assert cameras._live_tiles_shown() == [(1, cameras._single_tile)]
    asyncio.run(cameras._refresh_live_boxes())
    assert cameras._single_tile.boxes_overlay().boxes() == [PERSON]


def test_chat_cameras_tool_has_the_live_boxes_toggle(page, hub):
    viewer = CamerasPage(manage=False)
    asyncio.run(viewer.reload())
    assert viewer.boxes_button() is not None and viewer.boxes_button().visible and not viewer._bar.visible
    viewer.toggle_boxes()
    asyncio.run(viewer._refresh_live_boxes())
    assert tiles(viewer)[1].boxes_overlay().boxes() == [PERSON]
