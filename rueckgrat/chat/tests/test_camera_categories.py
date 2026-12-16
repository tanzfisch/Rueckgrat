"""#287 the surveillance alarms in the apps: the categories of the events and which notify (CameraCategoriesDialog, the
surveillance app's Alarms) and the camera_alert notification. no window, the hub is a stand-in"""
import asyncio

import flet as ft

import app.main
from app.utils import Notifier
from rueckgrat_client.ui.camera_categories_dialog import CameraCategoriesDialog

KINDS = {"fire": "critical", "animal": "not_important", "barking": "not_important", "motion": "normal"}
CATEGORIES = ["critical", "important", "normal", "not_important"]


class FakeHub:
    def __init__(self, refuse=False):
        self.kinds, self.alarms, self.calls, self.refuse = dict(KINDS), {"critical": ["notify"]}, [], refuse

    def get_camera_categories(self):
        return {"kinds": dict(self.kinds), "alarms": {c: list(self.alarms.get(c, [])) for c in CATEGORIES},
                "categories": CATEGORIES, "alarm_kinds": ["notify"]}

    def update_camera_categories(self, kinds=None, alarms=None):
        self.calls.append((kinds, alarms))
        if self.refuse:
            return None
        self.kinds.update(kinds or {})
        self.alarms.update(alarms or {})
        return self.get_camera_categories()


def loaded(hub, read_only=False):
    dialog = CameraCategoriesDialog(hub, read_only=read_only)
    asyncio.run(dialog.load())
    return dialog


def rows(dialog, kind):
    return [c for c in dialog._list.controls if isinstance(c, ft.Row) and any(isinstance(x, kind) for x in c.controls)]


def test_each_kind_has_its_category_and_each_category_its_notify_switch():
    dialog = loaded(FakeHub())
    kinds = rows(dialog, ft.Dropdown)
    assert [r.controls[0].value for r in kinds] == ["Fire and smoke", "Animals", "Movement", "Barking"]
    assert [r.controls[1].value for r in kinds] == ["critical", "not_important", "normal", "not_important"]
    switches = rows(dialog, ft.Switch)
    assert [r.controls[0].value for r in switches] == ["Critical", "Important", "Normal", "Not important"]
    assert [r.controls[1].value for r in switches] == [True, False, False, False]


def test_a_category_and_a_notify_switch_are_changed_at_the_hub():
    hub = FakeHub()
    dialog = loaded(hub)
    animals = rows(dialog, ft.Dropdown)[1].controls[1]
    animals.value = "critical"
    asyncio.run(animals.on_select(None))
    important = rows(dialog, ft.Switch)[1].controls[1]
    important.value = True
    asyncio.run(important.on_change(None))
    assert hub.calls == [({"animal": "critical"}, None), (None, {"important": ["notify"]})]
    assert dialog.categories()["kinds"]["animal"] == "critical" and rows(dialog, ft.Switch)[1].controls[1].value is True


def test_a_viewer_reads_them_and_changes_nothing():
    dialog = loaded(FakeHub(), read_only=True)
    assert all(r.controls[1].disabled for r in rows(dialog, ft.Dropdown) + rows(dialog, ft.Switch))


def test_a_camera_alert_notifies_even_while_the_app_is_in_front(monkeypatch):
    shown = []
    monkeypatch.setattr(Notifier, "notify", classmethod(lambda cls, title, body, always=False: shown.append((title, body, always))))
    app.main.on_incomming_message({"camera_alert": {"camera": "Driveway", "kind": "fire", "category": "not_important",
                                                    "message": "flames detected"}})
    assert shown == [("Not important: Driveway", "flames detected", True)]
