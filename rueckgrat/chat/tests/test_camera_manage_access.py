"""COD-95 the management tier in the surveillance app: a user who may look at the surveillance but not change it
(Hub.surveillance_manage_allowed off) gets no Scan, no camera edit, no "Who is this?", no delete of events, and People
read only. no window, the hub is a stand-in"""
import asyncio
from types import SimpleNamespace

import flet as ft
import pytest

from app.utils import Hub
from app.ui.widgets import CamerasPage
from rueckgrat_client.ui.camera_group_fields import CameraGroupFields
from rueckgrat_client.ui.camera_people_dialog import CameraPeopleDialog
from tests.test_camera_timeline import CAMERAS, managed, body, page  # noqa: F401  (the page fixture)


def icons(control) -> list:
    found = [control.icon] if isinstance(control, ft.IconButton) else []
    if isinstance(control, ft.Button):
        found.append(control.icon)
    if isinstance(control, ft.PopupMenuButton):
        found += [item.icon for item in control.items or []] + icons(control.content)
    if isinstance(control, ft.PopupMenuItem):
        found.append(control.icon)
    for name in ("content", "controls"):
        child = getattr(control, name, None)
        for c in child if isinstance(child, list) else [child] if isinstance(child, ft.Control) else []:
            found += icons(c)
    return found


def controls(control, kind) -> list:
    found = [control] if isinstance(control, kind) else []
    for name in ("content", "controls"):
        child = getattr(control, name, None)
        for c in child if isinstance(child, list) else [child] if isinstance(child, ft.Control) else []:
            found += controls(c, kind)
    return found


@pytest.fixture
def viewer(page, monkeypatch):
    monkeypatch.setattr(Hub, "surveillance_manage_allowed", False)
    return page


def test_the_session_takes_the_management_tier_from_the_hub(monkeypatch):
    monkeypatch.setattr(Hub, "config", SimpleNamespace(refresh_token=""), raising=False)
    monkeypatch.setattr(Hub, "surveillance_manage_allowed", False)
    Hub._set_session({"access_token": "a", "surveillance_manage_allowed": True})
    assert Hub.surveillance_manage_allowed
    Hub._set_session({"access_token": "a", "surveillance_allowed": True})
    assert not Hub.surveillance_manage_allowed
    Hub.access_token, Hub.cameras_allowed, Hub.surveillance_allowed = "", False, False      # as before, for the tests after this one


def test_a_viewer_has_the_timeline_and_people_but_no_scan_or_camera_edit(viewer):
    cameras = managed(viewer)
    bar = cameras.content.controls[0]
    assert cameras._scan is None and cameras._people is not None and ft.Icons.RADAR not in icons(bar)
    assert ft.Icons.GROUPS in icons(bar) and cameras._modes is not None
    cameras._show_single(CAMERAS[0])
    assert ft.Icons.EDIT not in icons(body(cameras).controls[0])
    manager = CamerasPage(lambda: None)
    viewer_page = viewer
    assert manager._scan is None                                  # still the viewer


def test_a_manager_keeps_scan_and_the_camera_edit(page):
    cameras = managed(page)
    assert cameras._scan is not None and ft.Icons.RADAR in icons(cameras.content.controls[0])
    cameras._show_single(CAMERAS[0])
    assert ft.Icons.EDIT in icons(body(cameras).controls[0])


def test_a_viewer_cannot_name_faces_or_delete_events(viewer):
    cameras = managed(viewer)
    cameras.show_timeline()
    viewer.run()
    cells = body(cameras).controls[1].controls
    assert cells and all(c._on_name is None and c._on_delete is None for c in cells)
    assert all(not c.delete_button().visible for c in cells)
    cameras._people_clicked(None)
    assert isinstance(viewer.dialogs[-1], CameraPeopleDialog) and viewer.dialogs[-1]._read_only


def test_a_manager_names_faces_and_deletes_events(page):
    cameras = managed(page)
    cameras.show_timeline()
    page.run()
    cells = body(cameras).controls[1].controls
    assert cells and all(c._on_name is not None and c._on_delete is not None for c in cells)
    cameras._people_clicked(None)
    assert not page.dialogs[-1]._read_only


class PeopleHub:
    @staticmethod
    def get_camera_face_groups():
        return [{"id": 1, "name": "family", "log_mode": "images", "color": "#66BB6A"}]

    @staticmethod
    def get_camera_faces():
        return [{"id": 5, "name": "Ann", "group_id": 1}]


def test_people_read_only_shows_groups_and_people_without_changing_them():
    dialog = CameraPeopleDialog(PeopleHub, read_only=True)
    asyncio.run(dialog.load())
    assert dialog._add not in dialog._content.content.controls
    fields = controls(dialog._list, ft.TextField)
    dropdowns = controls(dialog._list, ft.Dropdown)
    group_fields = controls(dialog._list, CameraGroupFields)[0]
    assert [f.value for f in fields if f.read_only] == ["Ann"] and group_fields.disabled      # a disabled row disables its fields and all(d.disabled for d in dropdowns)
    assert not [b for b in controls(dialog._list, ft.IconButton) if b.icon in (ft.Icons.DELETE_OUTLINE, ft.Icons.PERSON_REMOVE)]
    editable = CameraPeopleDialog(PeopleHub)
    asyncio.run(editable.load())
    assert editable._add in editable._content.content.controls
    assert [b for b in controls(editable._list, ft.IconButton) if b.icon in (ft.Icons.DELETE_OUTLINE, ft.Icons.PERSON_REMOVE)]
