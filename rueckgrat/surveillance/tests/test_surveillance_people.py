"""#273 the surveillance app manages the known people and their groups with chat's widgets, shared by symlink: CamerasPage's
People (CameraPeopleDialog) and the group fields of "Who is this?" (CameraGroupFields). no window"""
from pathlib import Path

from app.ui import CamerasPage
from app.ui.camera_people_dialog import CameraPeopleDialog
from app.ui.camera_group_fields import CameraGroupFields

UI = Path(__file__).resolve().parents[1] / "app" / "ui"


def test_the_people_widgets_are_chats_by_symlink():
    for name in ("camera_people_dialog.py", "camera_group_fields.py"):
        link = UI / name
        assert link.is_symlink() and link.resolve() == (UI / "../../../chat/app/ui/widgets" / name).resolve()


def test_the_surveillance_app_has_the_people_button(monkeypatch):
    shown = []
    cameras = CamerasPage(lambda: None)
    monkeypatch.setattr(CamerasPage, "page", property(lambda self: type("Page", (), {"show_dialog": lambda s, d: shown.append(d)})()),
                        raising=False)
    assert cameras._people is not None and cameras._people.content == "People"
    cameras._people_clicked(None)
    assert isinstance(shown[-1], CameraPeopleDialog)
    assert CameraGroupFields({"name": "family", "log_mode": "none"}).values() == {"name": "family", "log_mode": "none", "color": "#66BB6A"}


def test_a_cameras_edit_dialog_of_the_surveillance_app_holds_its_feed_settings(monkeypatch):
    """#273 the feed interruption settings are in the camera's existing edit dialog (chat's CameraDialog by symlink), not a dialog of their own"""
    import flet as ft
    from app.ui.camera_dialog import CameraDialog
    shown = []
    cameras = CamerasPage(lambda: None)
    monkeypatch.setattr(CamerasPage, "page", property(lambda self: type("Page", (), {"show_dialog": lambda s, d: shown.append(d)})()),
                        raising=False)
    settings = {"feed_interrupted_enabled": True, "feed_interrupted_grace_seconds": 300, "feed_interrupted_black_threshold": 8}
    cameras._edit({"id": 3, "name": "Master", "model": "C100", "status": "ok", "streams": [], "settings": settings})
    dialog = shown[-1]
    assert isinstance(dialog, CameraDialog) and isinstance(dialog.content.controls[-1], ft.Container)
    dialog._feed_grace.value = "2"
    assert dialog.changes()["settings"] == {"feed_interrupted_grace_seconds": 120}
