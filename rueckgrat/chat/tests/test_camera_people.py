"""#273 the groups of the known people in the apps: the timeline's colours (red for anybody unknown or in no group, else
their group's), "Who is this?" with a group (one there is, none or a new one) and the surveillance app's People
(CameraPeopleDialog: groups and people changed). no window, the hub is a stand-in"""
import asyncio

import flet as ft

from app.utils import Hub
from app.ui.widgets import CamerasPage
from rueckgrat_client.ui.camera_group_fields import CameraGroupFields
from rueckgrat_client.ui.camera_people_dialog import CameraPeopleDialog
from rueckgrat_client.ui.camera_timeline import CameraTimeline
from test_camera_timeline import page, managed, event, loaded, NOW      # noqa: F401  (the page fixture)


def face(face_id, name="", group_id=None, color=None, importance=None, group=""):
    return {"id": face_id, "box": [0, 0, 1, 1], "score": 0.9, "name": name, "group_id": group_id, "group": group,
            "color": color, "importance": importance}


FAMILY = face(1, "Ann", 1, "#AB47BC", 0.1, "family")
FRIEND = face(2, "Bob", 2, "#42A5F5", 0.4, "friends")


def markers(line):
    return [c for c in line._markers.controls if c.bottom == 0]


def spans(line):
    return [c for c in line._markers.controls if c.top == CameraTimeline.SPAN_TOP]


# ---------------------------------------------------------------- the timeline's colours
def test_people_of_a_group_show_in_its_colour_anybody_else_in_red():
    line = loaded([event(1, 1, NOW - 3000, NOW - 2990, "face", faces=[FAMILY]),
                   event(2, 1, NOW - 2000, NOW - 1990, "face", faces=[FAMILY, FRIEND]),
                   event(3, 1, NOW - 1000, NOW - 990, "face", faces=[face(3, "Cy")]),          # known, no group
                   event(4, 1, NOW - 500, NOW - 490, "face", faces=[FRIEND, face(4)]),          # a stranger next to Bob
                   event(5, 1, NOW - 100, NOW - 90, "person", "person detected")])
    # #294 rules: the known faces in their group's colour, everything else unmatched and so red
    line.set_alarm_rules([{"kind": "known_face", "color": "group", "category": "normal"}])
    assert [m.bgcolor for m in markers(line)] == ["#AB47BC", "#42A5F5", "#EF5350", "#EF5350", "#EF5350"]
    assert spans(line)[0].bgcolor == ft.Colors.with_opacity(CameraTimeline.GROUP_SPAN_OPACITY, "#AB47BC")


def test_red_wins_an_episode_over_people_of_a_group_and_movement():
    line = loaded([event(1, 1, NOW - 400, NOW - 390, "face", faces=[FAMILY]),
                   event(2, 1, NOW - 380, NOW - 370, "face", faces=[face(5)]),
                   event(3, 1, NOW - 360, NOW - 350, "motion")])
    asyncio.run(line.set_preset("15m"))
    line.set_alarm_rules([{"kind": "known_face", "color": "group", "category": "normal"}])
    assert len(spans(line)) == 1 and spans(line)[0].bgcolor == ft.Colors.with_opacity(CameraTimeline.GROUP_SPAN_OPACITY, "#EF5350")
    grouped = loaded([event(1, 1, NOW - 400, NOW - 390, "person", "person detected"),
                      event(2, 1, NOW - 380, NOW - 370, "face", faces=[FRIEND])])
    asyncio.run(grouped.set_preset("15m"))
    assert spans(grouped)[0].data["id"] == 2                     # a group's people over a person without a face


# ---------------------------------------------------------------- "Who is this?"
def naming_dialog(page, groups):
    page.groups[:] = groups
    cameras = managed(page)
    cameras.show_timeline()
    page.run()
    door = cameras.timeline_cells()[1]
    cameras.timeline().seek(page.at(NOW - 3600))
    page.run()
    asyncio.run(door._name_clicked(None))
    dialog = page.dialogs[-1]
    name, group, new_group = dialog.content.controls
    name.text = "Ann"
    return dialog, group, new_group


def test_without_groups_the_new_groups_fields_show_at_once(page):
    dialog, group, new_group = naming_dialog(page, [])
    assert not group.visible and new_group.visible and group.value == CamerasPage.NEW_GROUP
    new_group.controls[0].value = " family "
    new_group.controls[1].value = "none"
    asyncio.run(dialog.actions[1].on_click(None))
    assert page.named == [("Ann", 7)] and page.chosen == [{"group": {"name": "family", "log_mode": "none", "color": "#66BB6A"}}]


def test_a_group_there_is_none_or_a_new_one_can_be_chosen(page):
    groups = [{"id": 3, "name": "family"}, {"id": 4, "name": "friends"}]
    dialog, group, new_group = naming_dialog(page, groups)
    assert group.visible and not new_group.visible and group.value == CamerasPage.NO_GROUP
    assert [o.text for o in group.options] == ["no group", "family", "friends", "New group…"]
    group.value = "4"
    asyncio.run(dialog.actions[1].on_click(None))
    assert page.chosen[-1] == {"group_id": 4}
    dialog, group, new_group = naming_dialog(page, groups)
    group.value = CamerasPage.NEW_GROUP
    group.on_select(None)
    assert new_group.visible
    new_group.controls[0].value = "guests"
    asyncio.run(dialog.actions[1].on_click(None))
    assert page.chosen[-1] == {"group": {"name": "guests", "log_mode": "images", "color": "#66BB6A"}}
    dialog, group, new_group = naming_dialog(page, groups)
    asyncio.run(dialog.actions[1].on_click(None))
    assert page.chosen[-1] == {}                                 # no group: everything kept, red


def test_the_people_button_is_the_surveillance_apps(page):
    cameras = managed(page)
    assert cameras._people is not None and CamerasPage(manage=False)._people is None
    cameras._people_clicked(None)
    assert isinstance(page.dialogs[-1], CameraPeopleDialog)


def test_the_companion_setting_is_offered_only_to_users_of_the_surveillance_tool():
    from app.ui import profile_page
    path = ["companion_settings", "surveillance_events"]
    assert tuple(path) in profile_page.SURVEILLANCE_FIELDS
    assert [o.key for o in profile_page._select_field("Surveillance events", path).options] == ["off", "on"]


# ---------------------------------------------------------------- People
class FakeHub:
    def __init__(self):
        self.groups = [{"id": 1, "name": "family", "log_mode": "none", "color": "#AB47BC", "importance": 0.1, "people": 1}]
        self.faces = [{"id": 10, "name": "Ann", "group_id": 1, "group": "family"},
                      {"id": 11, "name": "Cy", "group_id": None, "group": ""}]
        self.calls = []

    def get_camera_face_groups(self):
        return [dict(g) for g in self.groups]

    def get_camera_faces(self):
        return [dict(f) for f in self.faces]

    def update_camera_face_group(self, group_id, **changes):
        self.calls.append(("group", group_id, changes))
        return {"id": group_id}

    def create_camera_face_group(self, name, log_mode, color):
        self.calls.append(("new", name, log_mode, color))
        if name == "family":
            return None
        self.groups.append({"id": 2, "name": name, "log_mode": log_mode, "color": color, "importance": 0.4, "people": 0})
        return self.groups[-1]

    def delete_camera_face_group(self, group_id):
        self.calls.append(("delete group", group_id))
        return True

    def update_camera_face(self, face_id, **changes):
        self.calls.append(("face", face_id, changes))
        return True

    def delete_camera_face(self, face_id):
        self.calls.append(("forget", face_id))
        return True


shown: list = []


def people_dialog(monkeypatch=None):
    hub, changed = FakeHub(), []
    shown.clear()
    if monkeypatch is not None:
        monkeypatch.setattr(CameraPeopleDialog, "page", property(lambda self: type("Page", (), {
        "show_dialog": lambda s, d: shown.append(d), "update": lambda s, *a: None})()), raising=False)

    async def on_changed():
        changed.append(1)
    dialog = CameraPeopleDialog(hub, on_changed=on_changed)
    asyncio.run(dialog.load())
    return dialog, hub, changed


def test_people_are_listed_under_their_groups_and_the_ungrouped_last():
    dialog, hub, changed = people_dialog()
    family, ann, nobody, cy = dialog.rows()
    assert isinstance(family.controls[0], CameraGroupFields) and family.controls[0].values() == \
        {"name": "family", "log_mode": "none", "color": "#AB47BC"}
    assert ann.controls[1].value == "Ann" and ann.controls[2].value == "1"
    assert "No group" in nobody.controls[1].value and cy.controls[1].value == "Cy" and cy.controls[2].value == "0"


def test_a_group_is_changed_added_and_deleted(monkeypatch):
    dialog, hub, changed = people_dialog(monkeypatch)
    fields = dialog.rows()[0].controls[0]
    asyncio.run(fields._changed(None))                          # nothing changed: no call
    assert hub.calls == []
    fields.controls[1].value = "text"
    asyncio.run(fields.controls[1].on_select(None))
    assert hub.calls == [("group", 1, {"name": "family", "log_mode": "text", "color": "#AB47BC"})] and changed == [1]
    dialog._new_group.controls[0].value = "family"
    asyncio.run(dialog._add_clicked(None))
    assert len(changed) == 1                                         # refused: said in a message box (test_camera_errors.py)
    dialog._new_group.controls[0].value = "guests"
    asyncio.run(dialog._add_clicked(None))
    assert hub.calls[-1] == ("new", "guests", "images", "#66BB6A") and [g["name"] for g in dialog.groups()] == ["family", "guests"]
    assert dialog._new_group.controls[0].value == ""
    dialog.rows()[0].controls[1].on_click(None)                 # asks first (test_group_delete_confirm.py)
    confirm = shown[-1]
    assert hub.calls[-1] != ("delete group", 1)
    asyncio.run(confirm.actions[1].on_click(None))
    assert hub.calls[-1] == ("delete group", 1)


def test_a_person_is_renamed_moved_and_forgotten():
    dialog, hub, changed = people_dialog()
    cy = dialog.rows()[3]
    cy.controls[1].value = " Cyrus "
    asyncio.run(cy.controls[1].on_submit(None))
    assert hub.calls == [("face", 11, {"name": "Cyrus"})]
    cy = dialog.rows()[3]
    cy.controls[2].value = "1"
    asyncio.run(cy.controls[2].on_select(None))
    assert hub.calls[-1] == ("face", 11, {"group_id": 1})
    asyncio.run(dialog.rows()[3].controls[3].on_click(None))
    assert hub.calls[-1] == ("forget", 11) and len(changed) == 3
