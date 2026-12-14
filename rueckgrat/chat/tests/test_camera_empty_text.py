"""the text while there are no cameras fits where the cameras page is: the surveillance app with Scan, the surveillance
app without the right to scan, and chat's cameras tool. no window, the hub is a stand-in"""
import asyncio

from app.utils import Hub
from app.ui.widgets import CamerasPage
from tests.test_camera_timeline import page  # noqa: F401  (the page fixture)


def empty_text(manage, monkeypatch, change=True) -> str:
    monkeypatch.setattr(Hub, "surveillance_manage_allowed", change)
    monkeypatch.setattr(Hub, "get_cameras", classmethod(lambda cls: ([], True)))
    cameras = CamerasPage(lambda: None, manage=manage)
    asyncio.run(cameras.reload())
    return cameras._info.value


def test_the_surveillance_app_with_scan_points_to_scanning(page, monkeypatch):
    assert empty_text(True, monkeypatch) == "no cameras yet, scan for them"


def test_the_surveillance_app_without_scan_says_an_admin_adds_them(page, monkeypatch):
    assert empty_text(True, monkeypatch, change=False) == "no cameras yet, an admin has to add them"


def test_chats_cameras_tool_points_to_the_surveillance_app(page, monkeypatch):
    assert empty_text(False, monkeypatch) == "no cameras yet, the surveillance app scans for them"
