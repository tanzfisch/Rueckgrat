"""deleting a people group in People asks first (Cancel, a red Delete), like deleting an event. no window, the hub is a
stand-in"""
import asyncio

import flet as ft

from rueckgrat_client.ui.app_dialog import AppDialog
from test_camera_people import people_dialog, shown


def ask(monkeypatch):
    dialog, hub, changed = people_dialog(monkeypatch)
    dialog.rows()[0].controls[1].on_click(None)
    return dialog, hub, shown[-1]


def test_deleting_a_group_asks_first_and_deletes_nothing_yet(monkeypatch):
    dialog, hub, confirm = ask(monkeypatch)
    assert isinstance(confirm, AppDialog) and confirm.title.value == "Delete group"
    assert '"family"' in confirm.content.value and "people stay" in confirm.content.value
    assert [a.content for a in confirm.actions] == ["Cancel", "Delete"]
    assert confirm.actions[1].style.color == ft.Colors.RED_400
    assert hub.calls == []


def test_cancel_keeps_the_group(monkeypatch):
    dialog, hub, confirm = ask(monkeypatch)
    confirm.actions[0].on_click(None)
    assert not confirm.open and hub.calls == []


def test_delete_deletes_the_group(monkeypatch):
    dialog, hub, confirm = ask(monkeypatch)
    asyncio.run(confirm.actions[1].on_click(None))
    assert not confirm.open and hub.calls == [("delete group", 1)]
