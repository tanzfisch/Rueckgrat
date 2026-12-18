"""#273 the surveillance app manages the known people and their groups with chat's widgets (#274 rueckgrat_client): CamerasPage's
People (CameraPeopleDialog) and the group fields of "Who is this?" (CameraGroupFields). no window"""
from app.ui import CamerasPage
from rueckgrat_client.ui.camera_people_dialog import CameraPeopleDialog
from rueckgrat_client.ui.camera_group_fields import CameraGroupFields


def test_the_people_widgets_are_the_shared_ones():
    """#274 from the rueckgrat_client package, the same code as chat's, no copy of their own"""
    import app.ui
    assert CameraPeopleDialog.__module__ == "rueckgrat_client.ui.camera_people_dialog"
    assert CameraGroupFields.__module__ == "rueckgrat_client.ui.camera_group_fields"
    assert app.ui.CamerasPage is CamerasPage and CamerasPage.__module__ == "rueckgrat_client.ui.cameras_page"


def test_the_surveillance_app_has_the_people_button(monkeypatch):
    shown = []
    cameras = CamerasPage(lambda: None)
    monkeypatch.setattr(CamerasPage, "page", property(lambda self: type("Page", (), {"show_dialog": lambda s, d: shown.append(d)})()),
                        raising=False)
    assert cameras._people is not None and any(item.content == "People" for item in cameras._menu.items)
    cameras._people_clicked(None)
    assert isinstance(shown[-1], CameraPeopleDialog)
    assert CameraGroupFields({"name": "family", "log_mode": "none"}).values() == {"name": "family", "log_mode": "none", "color": "#66BB6A"}


def test_a_cameras_edit_dialog_of_the_surveillance_app_holds_its_feed_settings(monkeypatch):
    """#273 the feed interruption settings are in the camera's existing edit dialog (chat's CameraDialog, rueckgrat_client), not a dialog of their own"""
    import flet as ft
    from rueckgrat_client.ui.camera_dialog import CameraDialog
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
