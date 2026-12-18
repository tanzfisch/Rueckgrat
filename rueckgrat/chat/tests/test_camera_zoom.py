"""#309 the optical zoom slider of the camera on its own (CamerasPage, shared by surveillance and chat): shown only when
the hub says the camera has a zoom, releasing it moves the zoom to its position. no window and no camera: the hub is a
stand-in"""
import asyncio
import inspect
from types import SimpleNamespace

import flet as ft

from test_camera_viewer import CAMERAS, body, hub, page  # noqa: F401  (fixtures)
from app.ui.widgets import CamerasPage
from rueckgrat_client.utils.hub import Hub


def run_tasks(page):
    while page.tasks:
        handler, args = page.tasks.pop(0)
        asyncio.run(handler(*args))


def single(page):
    viewer = CamerasPage(manage=False)
    asyncio.run(viewer.reload())
    viewer._show_single(CAMERAS[0])
    run_tasks(page)
    return viewer


async def release(slider, value):
    """the slider released at value, as flet delivers it: flet awaits an async handler, a plain handler (a lambda too)
    is only called, so a coroutine it returns is never run"""
    slider.value = value
    if inspect.iscoroutinefunction(slider.on_change_end):
        await slider.on_change_end(SimpleNamespace(control=slider))
    elif slider.on_change_end is not None:
        slider.on_change_end(SimpleNamespace(control=slider))


def test_a_camera_with_zoom_gets_a_zoom_slider_at_its_position(hub, page, monkeypatch):
    asked = []
    monkeypatch.setattr(Hub, "get_camera_zoom", classmethod(lambda cls, camera_id: asked.append(camera_id) or {"supported": True, "position": 0.2}))
    viewer = single(page)
    assert asked == [CAMERAS[0]["id"]]
    slider = viewer.zoom_slider()
    assert isinstance(slider, ft.Slider) and slider.visible and slider.value == 0.2
    assert slider.min == 0.0 and slider.max == 1.0
    bar = body(viewer).controls[0]
    assert slider in bar.controls and bar.controls.index(slider) < bar.controls.index(viewer.talk_button())
    assert ft.Icons.ZOOM_OUT not in [getattr(c, "icon", None) for c in bar.controls if isinstance(c, ft.IconButton)]


def test_an_unknown_position_starts_the_slider_wide(hub, page, monkeypatch):
    monkeypatch.setattr(Hub, "get_camera_zoom", classmethod(lambda cls, camera_id: {"supported": True, "position": None}))
    slider = single(page).zoom_slider()
    assert slider.visible and slider.value == 0.0


def test_a_camera_without_zoom_or_an_error_has_no_zoom_slider(hub, page, monkeypatch):
    for answer in ({"supported": False, "position": None}, None):
        monkeypatch.setattr(Hub, "get_camera_zoom", classmethod(lambda cls, camera_id, a=answer: a))
        assert not single(page).zoom_slider().visible


def test_releasing_the_slider_moves_the_zoom_to_its_position(hub, page, monkeypatch):
    moved = []
    monkeypatch.setattr(Hub, "get_camera_zoom", classmethod(lambda cls, camera_id: {"supported": True, "position": 0.2}))
    monkeypatch.setattr(Hub, "set_camera_zoom", classmethod(lambda cls, camera_id, direction=None, position=None:
                                                            moved.append((camera_id, direction, position)) or {"supported": True, "position": position}))
    viewer = single(page)
    slider = viewer.zoom_slider()
    assert inspect.iscoroutinefunction(slider.on_change_end)
    asyncio.run(release(slider, 0.7))
    assert moved == [(CAMERAS[0]["id"], None, 0.7)]
    assert slider.value == 0.7 and not slider.disabled


def test_the_slider_is_disabled_while_the_zoom_moves(hub, page, monkeypatch):
    viewer_box = {}
    seen = []

    def set_zoom(cls, camera_id, direction=None, position=None):
        seen.append(viewer_box["viewer"].zoom_slider().disabled)
        return {"supported": True, "position": 0.5}      # the camera ended a bit off the target
    monkeypatch.setattr(Hub, "get_camera_zoom", classmethod(lambda cls, camera_id: {"supported": True, "position": 0.2}))
    monkeypatch.setattr(Hub, "set_camera_zoom", classmethod(set_zoom))
    viewer = viewer_box["viewer"] = single(page)
    asyncio.run(release(viewer.zoom_slider(), 0.6))
    assert seen == [True] and not viewer.zoom_slider().disabled and viewer.zoom_slider().value == 0.5


def test_back_to_the_grid_hides_the_zoom_slider_and_a_late_answer_does_not_show_it(hub, page, monkeypatch):
    monkeypatch.setattr(Hub, "get_camera_zoom", classmethod(lambda cls, camera_id: {"supported": True, "position": 0.2}))
    viewer = CamerasPage(manage=False)
    asyncio.run(viewer.reload())
    viewer._show_single(CAMERAS[0])
    viewer._show_grid()
    run_tasks(page)         # the answer arrives after going back
    assert not viewer.zoom_slider().visible
