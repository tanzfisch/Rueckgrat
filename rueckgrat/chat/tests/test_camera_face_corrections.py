"""#308 a face of an event named wrong can be changed in its details ("Change"): the naming dialog's name is an editable
dropdown of the people known already (one picked, or a new name typed), and a named face can be nobody known again
("Not this person"). no window, the hub is a stand-in"""
import asyncio

import flet as ft

from app.utils import Hub
from app.ui.widgets import CamerasPage
from rueckgrat_client.ui.camera_event_dialog import CameraEventDialog
from test_camera_timeline import page, managed      # noqa: F401  (the page fixture)

PEOPLE = [{"id": 10, "name": "Ann", "group_id": 1, "group": "family"},
          {"id": 11, "name": "Bob", "group_id": None, "group": ""},
          {"id": 12, "name": "Cy", "group_id": 2, "group": "friends"}]
GROUPS = [{"id": 1, "name": "family"}, {"id": 2, "name": "friends"}]


def setup(page, monkeypatch, cleared=True):
    page.groups[:] = GROUPS
    page.cleared = []
    monkeypatch.setattr(Hub, "get_camera_faces", classmethod(lambda cls: [dict(p) for p in PEOPLE]))

    def clear(cls, event_face_id):
        page.cleared.append(event_face_id)
        return cleared
    monkeypatch.setattr(Hub, "clear_camera_event_face", classmethod(clear))


def event_details(faces):
    named = []

    async def on_name(event, face):
        named.append(face["id"])
    dialog = CameraEventDialog("Door", {"id": 2, "camera_id": 2, "started_at": 0.0, "ended_at": 2.0, "message": "Ann detected",
                                        "faces": faces, "frames": 0}, b"snap", on_name=on_name)
    return dialog, named


def naming(page, face):
    cameras = managed(page)
    asyncio.run(cameras._name_face({"id": 2}, face))
    dialog = page.dialogs[-1]
    name, group, new_group = dialog.content.controls
    return dialog, name, group, new_group


def buttons(dialog):
    return {a.content if isinstance(a.content, str) else a.text: a for a in dialog.actions}


def test_a_named_face_gets_change_and_an_unknown_one_who_is_this():
    dialog, named = event_details([{"id": 7, "name": ""}, {"id": 8, "name": "Ann", "group": "family"}])
    face_buttons = [c for c in dialog._details.controls if isinstance(c, ft.TextButton)]
    assert [b.content for b in face_buttons] == ["Who is this?", "Change"]
    asyncio.run(face_buttons[1].on_click(None))
    assert named == [8]
    viewer, _ = event_details([{"id": 8, "name": "Ann"}])
    viewer._on_name = None                                   # a user who may only look: nothing to change
    assert viewer._face_controls(1, {"id": 8, "name": "Ann"})[-1].value == "Ann"


def test_the_name_is_an_editable_dropdown_of_the_known_people(page, monkeypatch):
    setup(page, monkeypatch)
    dialog, name, group, new_group = naming(page, {"id": 7, "name": ""})
    assert isinstance(name, ft.Dropdown) and name.editable and name.enable_filter
    assert [o.text for o in name.options] == ["Ann", "Bob", "Cy"]
    assert list(buttons(dialog)) == ["Cancel", "Save"]         # an unknown face: nothing to make unknown


def test_a_known_person_picked_gets_the_face_and_keeps_their_group(page, monkeypatch):
    setup(page, monkeypatch)
    dialog, name, group, new_group = naming(page, {"id": 7, "name": ""})
    name.value, name.text = "Cy", "Cy"                         # picked from the list
    name.on_select(None)
    assert group.value == "2"                                  # Cy's group, shown
    asyncio.run(buttons(dialog)["Save"].on_click(None))
    assert page.named == [("Cy", 7)] and page.chosen == [{"group_id": 2}] and not dialog.open
    dialog, name, group, new_group = naming(page, {"id": 7, "name": ""})
    name.text = "bob"                                          # typed in other case: a new name as typed? no, Bob only if exact
    name.on_text_change(None)
    assert group.value == CamerasPage.NO_GROUP
    name.text = "Bob"
    name.on_text_change(None)
    asyncio.run(buttons(dialog)["Save"].on_click(None))
    assert page.named[-1] == ("Bob", 7) and page.chosen[-1] == {}   # Bob has no group: none sent, nothing changed


def test_a_custom_new_name_can_be_typed_with_a_group(page, monkeypatch):
    setup(page, monkeypatch)
    dialog, name, group, new_group = naming(page, {"id": 7, "name": ""})
    name.value, name.text = "Ann", "Ann"
    name.on_select(None)
    name.text = " Dee "                                        # typed over the picked one: the typed name counts
    asyncio.run(buttons(dialog)["Save"].on_click(None))
    assert page.named == [("Dee", 7)]
    dialog, name, group, new_group = naming(page, {"id": 7, "name": ""})
    name.text = "Eve"
    group.value = CamerasPage.NEW_GROUP
    group.on_select(None)
    new_group.controls[0].value = "guests"
    asyncio.run(buttons(dialog)["Save"].on_click(None))
    assert page.named[-1] == ("Eve", 7) and page.chosen[-1] == {"group": {"name": "guests", "log_mode": "images", "color": "#66BB6A"}}


def test_a_named_face_starts_with_its_name_and_group_and_can_be_changed(page, monkeypatch):
    setup(page, monkeypatch)
    dialog, name, group, new_group = naming(page, {"id": 8, "name": "Ann", "group_id": 1, "group": "family"})
    assert name.text == "Ann" and group.value == "1"
    assert list(buttons(dialog)) == ["Not this person", "Cancel", "Save"]
    asyncio.run(buttons(dialog)["Save"].on_click(None))         # saved as it is: Ann, her group
    assert page.named == [("Ann", 8)] and page.chosen == [{"group_id": 1}]
    dialog, name, group, new_group = naming(page, {"id": 8, "name": "Ann", "group_id": 1, "group": "family"})
    name.value, name.text = "Cy", "Cy"
    name.on_select(None)
    assert group.value == "2"
    asyncio.run(buttons(dialog)["Save"].on_click(None))
    assert page.named[-1] == ("Cy", 8) and page.chosen[-1] == {"group_id": 2}


def test_a_named_face_can_be_nobody_known_again(page, monkeypatch):
    setup(page, monkeypatch)
    dialog, name, group, new_group = naming(page, {"id": 8, "name": "Ann", "group_id": 1})
    asyncio.run(buttons(dialog)["Not this person"].on_click(None))
    assert page.cleared == [8] and page.named == [] and not dialog.open
    cameras = managed(page)
    cameras.show_timeline()
    page.run()
    asked = len(page.loaded.asked)
    asyncio.run(cameras._name_face({"id": 2}, {"id": 8, "name": "Ann", "group_id": 1}))
    asyncio.run(buttons(page.dialogs[-1])["Not this person"].on_click(None))
    assert page.cleared == [8, 8] and len(page.loaded.asked) == asked + 1     # the events again, without the name
    setup(page, monkeypatch, cleared=False)
    dialog, name, group, new_group = naming(page, {"id": 8, "name": "Ann"})
    asyncio.run(buttons(dialog)["Not this person"].on_click(None))
    assert page.cleared == [8]
