"""the scan result in the cameras page's top bar counts cameras: "1 camera", "2 cameras". no window, the hub is a
stand-in"""
import asyncio

from app.utils import Hub
from tests.test_camera_timeline import managed, page  # noqa: F401  (the page fixture)


def scan_text(page, monkeypatch, count: int) -> str:
    found = [{"id": n, "name": f"cam {n}", "streams": []} for n in range(count)]
    monkeypatch.setattr(Hub, "scan_cameras", classmethod(lambda cls: found))
    monkeypatch.setattr(Hub, "get_cameras", classmethod(lambda cls: (found, True)))
    cameras = managed(page)
    asyncio.run(cameras._scan_clicked(None))
    return cameras._info.value


def test_one_found_camera_is_singular(page, monkeypatch):
    assert scan_text(page, monkeypatch, 1) == "1 camera"


def test_several_or_no_found_cameras_are_plural(page, monkeypatch):
    assert scan_text(page, monkeypatch, 2) == "2 cameras"
    assert scan_text(page, monkeypatch, 0) == "0 cameras"
