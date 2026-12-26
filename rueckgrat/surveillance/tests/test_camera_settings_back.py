"""Camera settings saved, then Back: the late save reloads the cameras and must not reopen the camera the user went
back from. no window"""
import asyncio
import threading

from app.ui import CamerasPage
from rueckgrat_client.utils.hub import Hub

CAMERAS = [{"id": 1, "name": "Front", "enabled": True, "status": "ok", "streams": []},
           {"id": 2, "name": "Back yard", "enabled": True, "status": "ok", "streams": []}]


def cameras_page(monkeypatch) -> CamerasPage:
    monkeypatch.setattr(Hub, "get_cameras", classmethod(lambda cls: ([dict(c) for c in CAMERAS], True)))
    monkeypatch.setattr(Hub, "get_camera_zoom", classmethod(lambda cls, camera_id: None))
    monkeypatch.setattr(Hub, "get_camera_alarm_situations", classmethod(lambda cls: None))
    monkeypatch.setattr(Hub, "get_camera_alarm_status", classmethod(lambda cls: None))
    page = CamerasPage(lambda: None)
    page._cameras = [dict(c) for c in CAMERAS]
    return page


def test_back_after_save_stays_on_all_cameras(monkeypatch):
    page = cameras_page(monkeypatch)
    release = threading.Event()

    def slow_save():
        release.wait(5)
        return dict(CAMERAS[0], name="Front door")

    async def run():
        page._show_single(page._cameras[0])
        save = asyncio.create_task(page._changed(slow_save, "saved"))
        await asyncio.sleep(0.05)           # the save is still waiting for the hub
        page._show_grid()                   # Back
        release.set()
        await asyncio.wait_for(save, 5)
        await asyncio.sleep(0.05)

    asyncio.run(asyncio.wait_for(run(), 15))
    assert page.single_camera() is None


def test_save_without_back_keeps_the_camera_shown_with_its_new_name(monkeypatch):
    page = cameras_page(monkeypatch)
    monkeypatch.setattr(Hub, "get_cameras", classmethod(lambda cls: ([dict(CAMERAS[0], name="Front door"), dict(CAMERAS[1])], True)))

    async def run():
        page._show_single(page._cameras[0])
        await asyncio.wait_for(page._changed(lambda: dict(CAMERAS[0], name="Front door"), "saved"), 5)

    asyncio.run(asyncio.wait_for(run(), 15))
    assert page.single_camera() is not None and page.single_camera()["id"] == 1 and page.single_camera()["name"] == "Front door"


def test_back_while_the_save_reloads_stays_on_all_cameras(monkeypatch):
    page = cameras_page(monkeypatch)
    release = threading.Event()

    def slow_get(cls):
        release.wait(5)
        return [dict(c) for c in CAMERAS], True

    async def run():
        page._show_single(page._cameras[0])
        monkeypatch.setattr(Hub, "get_cameras", classmethod(slow_get))
        save = asyncio.create_task(page._changed(lambda: dict(CAMERAS[0]), "saved"))
        await asyncio.sleep(0.05)           # the save is done, its reload waits for the hub
        page._show_grid()                   # Back
        release.set()
        await asyncio.wait_for(save, 5)

    asyncio.run(asyncio.wait_for(run(), 15))
    assert page.single_camera() is None
