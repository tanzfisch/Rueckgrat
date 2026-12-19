"""#313 surveillance camera map UI (CameraMap + CamerasPage Map mode): empty state, background image + FOV cones,
aspect-ratio coordinate mapping, placing/dragging/rotating/FOV/unplacing cameras, read-only user restrictions,
clicking a camera in view mode to open single-camera view, and Flet serialization without None holes."""
import asyncio
import math
import inspect
import struct
import zlib
from types import SimpleNamespace

import flet as ft
import flet.canvas as cv
import msgpack
import pytest
from flet.controls.base_control import BaseControl
from flet.controls.object_patch import ObjectPatch
from flet.messaging.protocol import configure_encode_object_for_msgpack

from app.ui.widgets import CamerasPage
from rueckgrat_client.ui.camera_map import CameraMap
from rueckgrat_client.utils.hub import Hub
from test_camera_viewer import CAMERAS, body, hub, page  # noqa: F401


def make_png(width: int, height: int) -> bytes:
    def chunk(tag: bytes, payload: bytes) -> bytes:
        return struct.pack(">I", len(payload)) + tag + payload + struct.pack(">I", zlib.crc32(tag + payload) & 0xFFFFFFFF)
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    raw = zlib.compress((b"\x00" + b"\x20\x40\x60" * width) * height)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", raw) + chunk(b"IEND", b"")


def run_tasks(page):
    while page.tasks:
        handler, args = page.tasks.pop(0)
        asyncio.run(handler(*args))


def holes(control) -> list[str]:
    patch, _, _ = ObjectPatch.from_diff(None, control, control_cls=BaseControl)
    data = msgpack.packb(patch.to_message(), default=configure_encode_object_for_msgpack(BaseControl))
    tree = msgpack.unpackb(data, raw=False, strict_map_key=False)
    found = []
    def walk(node, path=""):
        if isinstance(node, dict):
            for k, v in node.items():
                if k in ("controls", "actions", "segments") and isinstance(v, list):
                    found.extend(f"{path}.{k}[{i}]" for i, c in enumerate(v) if c is None)
                walk(v, f"{path}.{k}")
        elif isinstance(node, list):
            for i, v in enumerate(node):
                walk(v, f"{path}[{i}]")
    walk(tree)
    return found


@pytest.fixture
def map_hub(monkeypatch):
    png = make_png(400, 200)
    state = {
        "image": png,
        "width": 400,
        "height": 200,
        "cameras": [
            {"id": CAMERAS[0]["id"], "name": CAMERAS[0]["name"], "x": 0.5, "y": 0.5, "angle": 90.0, "fov": 90.0},
            {"id": CAMERAS[1]["id"], "name": CAMERAS[1]["name"], "x": None, "y": None, "angle": None, "fov": None},
        ],
        "saved": [],
        "cleared": [],
        "ranges": [],
    }

    def get_map(cls):
        return {"image": bool(state["image"]), "width": state["width"] if state["image"] else 0,
                "height": state["height"] if state["image"] else 0,
                "cameras": [dict(c) for c in state["cameras"]]}

    def get_img(cls):
        return state["image"]

    def upload_img(cls, data):
        w, h = CameraMap.image_size(data)
        state["image"], state["width"], state["height"] = data, w, h
        return get_map(cls)

    def delete_img(cls):
        state["image"], state["width"], state["height"] = None, 0, 0
        return get_map(cls)

    def set_pos(cls, camera_id, x, y, angle, fov, range=None):
        state["saved"].append((camera_id, round(x, 4), round(y, 4), round(angle, 2), round(fov, 2)))
        state["ranges"].append(range)
        for c in state["cameras"]:
            if c["id"] == camera_id:
                c.update(x=x, y=y, angle=angle, fov=fov)
                if range is not None:
                    c["range"] = range
                return dict(c)
        return None

    def clear_pos(cls, camera_id):
        state["cleared"].append(camera_id)
        for c in state["cameras"]:
            if c["id"] == camera_id:
                c.update(x=None, y=None, angle=None, fov=None)
                return True
        return False

    monkeypatch.setattr(Hub, "get_camera_map", classmethod(get_map))
    monkeypatch.setattr(Hub, "get_camera_map_image", classmethod(get_img))
    monkeypatch.setattr(Hub, "upload_camera_map_image", classmethod(upload_img))
    monkeypatch.setattr(Hub, "delete_camera_map_image", classmethod(delete_img))
    monkeypatch.setattr(Hub, "set_camera_map_position", classmethod(set_pos))
    monkeypatch.setattr(Hub, "clear_camera_map_position", classmethod(clear_pos))
    return state


def test_empty_state_and_image_upload(map_hub):
    map_hub["image"] = None
    cm = CameraMap(CAMERAS, can_manage=True)
    asyncio.run(cm.load())
    assert not cm.has_image()
    assert cm._stage.content is cm._empty_view
    assert cm._edit_button.disabled
    assert holes(cm) == []

    png = make_png(300, 150)
    assert asyncio.run(cm.upload_image_bytes(png))
    assert cm.has_image()
    assert cm._stage.content is cm._map_stack
    assert not cm._edit_button.disabled
    assert cm.image_rect(600, 600) == (0.0, 150.0, 600.0, 300.0)


def test_coordinate_mapping_preserves_aspect_ratio(map_hub):
    cm = CameraMap(CAMERAS, can_manage=True)
    asyncio.run(cm.load())
    # 400x200 image inside 800x800 canvas -> shown rect is (0, 200, 800, 400)
    cm.set_canvas_size(800, 800)
    assert cm.image_rect(800, 800) == (0.0, 200.0, 800.0, 400.0)
    assert cm.to_canvas(0.5, 0.5) == (400.0, 400.0)
    assert cm.to_canvas(0.0, 0.0) == (0.0, 200.0)
    assert cm.to_canvas(1.0, 1.0) == (800.0, 600.0)
    assert cm.to_normalized(400.0, 400.0) == (0.5, 0.5)
    # Out-of-bounds clicks clamp to [0, 1]
    assert cm.to_normalized(-50.0, 50.0) == (0.0, 0.0)
    assert cm.to_normalized(900.0, 900.0) == (1.0, 1.0)


def test_renders_fov_cones_markers_and_labels(map_hub):
    cm = CameraMap(CAMERAS, can_manage=True)
    asyncio.run(cm.load())
    cm.set_canvas_size(800, 600)
    shapes = cm.shapes_for(800, 600)
    # One placed camera: 2 Path (fill + stroke), 2 Circle (ring + fill), 1 Text (label)
    assert sum(isinstance(s, cv.Path) for s in shapes) == 2
    assert sum(isinstance(s, cv.Circle) for s in shapes) == 2
    assert sum(isinstance(s, cv.Text) for s in shapes) == 1
    assert holes(cm) == []


def test_edit_place_drag_rotate_fov_and_unplace(map_hub):
    cm = CameraMap(CAMERAS, can_manage=True)
    asyncio.run(cm.load())
    cm.set_canvas_size(800, 800)       # image rect: (0, 200, 800, 400)
    cm.set_editing(True)
    assert cm.is_editing() and cm._edit_panel.visible

    # Select unplaced camera and tap map at (200, 300) -> normalized (0.25, 0.25)
    cm.select_camera(CAMERAS[1]["id"])
    assert inspect.iscoroutinefunction(cm._gesture.on_tap_up)
    asyncio.run(cm._map_tapped(SimpleNamespace(local_position=SimpleNamespace(x=200.0, y=300.0))))
    assert map_hub["saved"][-1] == (CAMERAS[1]["id"], 0.25, 0.25, 0.0, 90.0)

    # Drag camera 1 from (400, 400) to (600, 500) -> normalized (0.75, 0.75)
    cm._pan_started(SimpleNamespace(local_position=SimpleNamespace(x=400.0, y=400.0)))
    cm._pan_updated(SimpleNamespace(local_position=SimpleNamespace(x=600.0, y=500.0)))
    assert inspect.iscoroutinefunction(cm._gesture.on_pan_end)
    asyncio.run(cm._pan_ended(SimpleNamespace()))
    assert map_hub["saved"][-1] == (CAMERAS[0]["id"], 0.75, 0.75, 90.0, 90.0)

    # Rotate & change FOV via sliders
    cm.select_camera(CAMERAS[0]["id"])
    cm._angle_slider.value = 180
    cm._angle_changing(SimpleNamespace(control=cm._angle_slider))
    cm._fov_slider.value = 120
    cm._fov_changing(SimpleNamespace(control=cm._fov_slider))
    assert inspect.iscoroutinefunction(cm._angle_slider.on_change_end)
    assert inspect.iscoroutinefunction(cm._fov_slider.on_change_end)
    asyncio.run(cm._slider_committed(SimpleNamespace(control=cm._fov_slider)))
    assert map_hub["saved"][-1] == (CAMERAS[0]["id"], 0.75, 0.75, 180.0, 120.0)

    # Remove from map
    assert inspect.iscoroutinefunction(cm._unplace_button.on_click)
    asyncio.run(cm._unplace_clicked(SimpleNamespace()))
    assert CAMERAS[0]["id"] in map_hub["cleared"]
    assert next(c for c in cm.cameras() if c["id"] == CAMERAS[0]["id"])["x"] is None


def test_read_only_user_has_no_edit_controls_and_click_opens_camera(map_hub):
    opened = []
    cm = CameraMap(CAMERAS, can_manage=False, on_open_camera=opened.append)
    asyncio.run(cm.load())
    cm.set_canvas_size(800, 800)
    assert cm._edit_button is None
    assert cm._upload_button is None
    assert cm._remove_image_button is None
    assert not cm._edit_panel.visible
    cm.set_editing(True)
    assert not cm.is_editing()
    assert holes(cm) == []

    # Clicking placed camera at (400, 400) opens it
    asyncio.run(cm._map_tapped(SimpleNamespace(local_position=SimpleNamespace(x=400.0, y=400.0))))
    assert len(opened) == 1 and opened[0]["id"] == CAMERAS[0]["id"]


def test_cameras_page_switches_to_map_mode_and_opens_single_camera(hub, page, map_hub, monkeypatch):
    monkeypatch.setattr(Hub, "surveillance_manage_allowed", True)
    monkeypatch.setattr(Hub, "get_camera_zoom", classmethod(lambda cls, cid: {"supported": False, "position": None}))
    cp = CamerasPage(manage=True)
    asyncio.run(cp.reload())
    assert [s.value for s in cp._modes.segments] == [cp.LIVE, cp.TIMELINE, cp.LIST, cp.MAP]

    cp.show_map()
    run_tasks(page)
    assert cp.mode() == cp.MAP
    cm = cp.camera_map()
    assert isinstance(cm, CameraMap) and cm.has_image()
    assert holes(cp) == []

    # Clicking placed camera opens single-camera view and switches back to LIVE mode
    cm.set_canvas_size(800, 800)
    asyncio.run(cm._map_tapped(SimpleNamespace(local_position=SimpleNamespace(x=400.0, y=400.0))))
    run_tasks(page)
    assert cp.mode() == cp.LIVE
    assert cp.single_camera()["id"] == CAMERAS[0]["id"]


def cone_radius(shapes):
    """distance from a placed camera's marker to the far end of its FOV cone (the first path starts at the marker)"""
    path = next(s for s in shapes if isinstance(s, cv.Path))
    start = path.elements[0]
    return max(math.hypot(e.x - start.x, e.y - start.y) for e in path.elements[1:] if hasattr(e, "x"))


def test_a_camera_without_a_range_keeps_the_default_cone_and_a_range_scales_it(map_hub):
    cm = CameraMap(CAMERAS, can_manage=True)
    asyncio.run(cm.load())
    # 800x600 canvas: the 400x200 image is shown 800x400, shorter side 400 -> default cone 64 px
    assert abs(cone_radius(cm.shapes_for(800, 600)) - 64.0) < 0.01
    map_hub["cameras"][0]["range"] = 0.5
    asyncio.run(cm.load())
    assert abs(cone_radius(cm.shapes_for(800, 600)) - 200.0) < 0.01
    # proportional to the shown image: half the size, half the cone
    assert abs(cone_radius(cm.shapes_for(400, 300)) - 100.0) < 0.01
    map_hub["cameras"][0]["range"] = 0.1
    asyncio.run(cm.load())
    assert abs(cone_radius(cm.shapes_for(800, 600)) - 40.0) < 0.01


def test_the_range_slider_previews_and_saves_the_range(map_hub):
    cm = CameraMap(CAMERAS, can_manage=True)
    asyncio.run(cm.load())
    cm.set_canvas_size(800, 600)
    cm.set_editing(True)
    cm.select_camera(CAMERAS[0]["id"])
    assert cm._placed_controls.visible and cm._range_slider in cm._placed_controls.controls
    assert abs(cm._range_slider.value - 0.16) < 1e-9 and cm._range_text.value == "16%"

    cm._range_slider.value = 0.4
    cm._range_changing(SimpleNamespace(control=cm._range_slider))
    assert cm._range_text.value == "40%"
    assert abs(cone_radius(cm.shapes_for(800, 600)) - 160.0) < 0.01      # live preview, not saved yet
    assert map_hub["saved"] == []

    assert inspect.iscoroutinefunction(cm._range_slider.on_change_end)
    asyncio.run(cm._slider_committed(SimpleNamespace(control=cm._range_slider)))
    assert map_hub["ranges"][-1] == 0.4
    assert map_hub["cameras"][0]["range"] == 0.4

    # moving it keeps its range
    asyncio.run(cm.place_camera(CAMERAS[0]["id"], 0.3, 0.3))
    assert map_hub["ranges"][-1] == 0.4


def test_a_read_only_user_sees_ranges_but_no_range_slider(map_hub):
    map_hub["cameras"][0]["range"] = 0.25
    cm = CameraMap(CAMERAS, can_manage=False)
    asyncio.run(cm.load())
    assert abs(cone_radius(cm.shapes_for(800, 600)) - 100.0) < 0.01
    assert not cm._edit_panel.visible
