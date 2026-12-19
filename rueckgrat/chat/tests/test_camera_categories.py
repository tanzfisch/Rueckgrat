"""#287 the surveillance alarms in the apps: the categories of the events and which notify (CameraCategoriesDialog, the
surveillance app's Alarms) and the camera_alert notification. #294 the priority-ordered alarm rules, which give the
events their colours on the timeline. no window, the hub is a stand-in"""
import asyncio

import flet as ft

import app.main
from app.utils import Notifier
from rueckgrat_client.ui.camera_categories_dialog import CameraCategoriesDialog
from rueckgrat_client.ui.camera_alarm_rule_dialog import CameraAlarmRuleDialog

KINDS = {"fire": "critical", "animal": "not_important", "barking": "not_important", "motion": "normal"}
CATEGORIES = ["critical", "important", "normal", "not_important"]


class FakeHub:
    def __init__(self, refuse=False):
        self.kinds, self.alarms, self.calls, self.refuse = dict(KINDS), {"critical": ["notify"]}, [], refuse
        self.colors = {}
        self.rules, self.rule_calls, self.refuse_rules = [], [], False

    def get_camera_alarm_rules(self):
        return {"rules": [dict(r) for r in self.rules]}

    def update_camera_alarm_rules(self, rules):
        self.rule_calls.append([dict(r) for r in rules])
        if self.refuse_rules:
            return None
        self.rules = [dict(r, id=n + 1) for n, r in enumerate(rules)]
        return self.get_camera_alarm_rules()

    def get_camera_face_groups(self):
        return [{"id": 3, "name": "Family", "color": "#66BB6A"}, {"id": 4, "name": "Unwelcome", "color": "#AB47BC"}]

    def get_cameras(self):
        return [{"id": 1, "name": "Front door"}, {"id": 2, "name": "Back yard"}], True

    def get_camera_categories(self):
        return {"kinds": dict(self.kinds), "alarms": {c: list(self.alarms.get(c, [])) for c in CATEGORIES},
                "categories": CATEGORIES, "alarm_kinds": ["notify"], "colors": dict(self.colors)}

    def update_camera_categories(self, kinds=None, alarms=None, colors=None):
        self.calls.append((kinds, alarms))
        if self.refuse:
            return None
        self.kinds.update(kinds or {})
        self.alarms.update(alarms or {})
        for kind, color in (colors or {}).items():
            if color is None:
                self.colors.pop(kind, None)
            else:
                self.colors[kind] = color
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
    assert [r.controls[1].value for r in kinds] == ["critical", "not_important", "normal", "not_important"]   # #294 no colour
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
    assert all(d.disabled for r in rows(dialog, ft.Dropdown) for d in r.controls if isinstance(d, ft.Dropdown))
    assert all(r.controls[1].disabled for r in rows(dialog, ft.Switch))


def test_a_camera_alert_notifies_even_while_the_app_is_in_front(monkeypatch):
    shown = []
    monkeypatch.setattr(Notifier, "notify", classmethod(lambda cls, title, body, always=False: shown.append((title, body, always))))
    app.main.on_incomming_message({"camera_alert": {"camera": "Driveway", "kind": "fire", "category": "not_important",
                                                    "message": "flames detected"}})
    assert shown == [("Not important: Driveway", "flames detected", True)]



# ---------------------------------------------------------------- #294 the priority-ordered alarm rules
def rule(**changes):
    base = {"enabled": True, "kind": None, "group_id": None, "camera_id": None, "time_start": None, "time_end": None,
            "days": [], "category": "normal", "color": None}
    return {**base, **changes}


FAMILY = rule(kind="known_face", group_id=3, category="not_important", color="group")
BACKYARD = rule(kind="unknown_face", camera_id=2, time_start="22:00", time_end="06:00", days=["fri", "sat"],
                category="critical", color="#D32F2F")
FIRE = rule(kind="fire", category="critical", color="#FF6600")


def rule_rows(dialog):
    return [c for c in dialog._list.controls if isinstance(c, ft.Row) and c.controls
            and isinstance(c.controls[0], ft.Checkbox)]


def texts(dialog):
    return [c.value for c in dialog._list.controls if isinstance(c, ft.Text)] + \
        [x.value for c in dialog._list.controls if isinstance(c, ft.Row) for x in c.controls if isinstance(x, ft.Text)]


def with_rules(*rules):
    hub = FakeHub()
    hub.rules = [dict(r, id=n + 1) for n, r in enumerate(rules)]
    return hub, loaded(hub)


def test_the_alarms_dialog_lists_the_rules_in_their_order_with_colour_summary_and_category():
    hub, dialog = with_rules(FAMILY, BACKYARD, dict(FIRE, enabled=False))
    rows_ = rule_rows(dialog)
    assert len(rows_) == 3
    assert [r.controls[1].bgcolor for r in rows_] == [ft.Colors.GREY_400, "#D32F2F", "#FF6600"]   # group: grey
    summaries = [r.controls[2].controls[0].value for r in rows_]
    assert summaries == ["Known face · group Family · any camera · always",
                         "Unknown face · anyone · Back yard · 22:00-06:00 Fri, Sat",
                         "Fire and smoke · anyone · any camera · always"]
    assert [r.controls[2].controls[1].value for r in rows_] == ["Not important", "Critical", "Critical"]
    assert [r.controls[0].value for r in rows_] == [True, True, False]
    assert rows_[0].controls[3].disabled and not rows_[0].controls[4].disabled        # first: no move up
    assert rows_[2].controls[4].disabled and not rows_[2].controls[3].disabled        # last: no move down
    note = [c for c in dialog._list.controls if isinstance(c, ft.Row) and len(c.controls) == 2
            and isinstance(c.controls[1], ft.Text) and c.controls[1].value == dialog.NO_RULE_NOTE]
    assert note and note[0].controls[0].bgcolor == "#EF5350"
    assert not any(isinstance(x, ft.Dropdown) and x.tooltip == "Colour on the timeline"
                   for r in rows(dialog, ft.Dropdown) for x in r.controls)          # the kinds' colour dropdowns are gone


def test_without_rules_the_dialog_says_so():
    dialog = loaded(FakeHub())
    assert rule_rows(dialog) == [] and "No rules yet" in texts(dialog)


def test_rules_are_moved_up_and_down_and_deleted_at_the_hub():
    hub, dialog = with_rules(FAMILY, BACKYARD, FIRE)
    asyncio.run(dialog.move_rule(2, -1))
    assert [r["kind"] for r in hub.rules] == ["known_face", "fire", "unknown_face"]
    assert [r.controls[2].controls[0].value.split(" · ")[0] for r in rule_rows(dialog)] == \
        ["Known face", "Fire and smoke", "Unknown face"]
    asyncio.run(dialog.move_rule(0, 1))
    assert [r["kind"] for r in hub.rules] == ["fire", "known_face", "unknown_face"]
    assert asyncio.run(dialog.move_rule(0, -1)) is False
    asyncio.run(dialog.delete_rule(1))
    assert [r["kind"] for r in hub.rules] == ["fire", "unknown_face"] and len(rule_rows(dialog)) == 2


def test_a_rule_is_disabled_and_enabled_again():
    hub, dialog = with_rules(FAMILY, FIRE)
    box = rule_rows(dialog)[1].controls[0]
    box.value = False
    asyncio.run(box.on_change(None))
    assert [r["enabled"] for r in hub.rules] == [True, False]
    box = rule_rows(dialog)[1].controls[0]
    box.value = True
    asyncio.run(box.on_change(None))
    assert [r["enabled"] for r in hub.rules] == [True, True]


def test_a_rule_is_added_at_the_end_and_changed_and_the_timeline_hears_it():
    hub, changed = FakeHub(), []

    async def on_changed():
        changed.append(len(hub.rules))
    hub.rules = [dict(FAMILY, id=1)]
    dialog = CameraCategoriesDialog(hub, on_changed=on_changed)
    asyncio.run(dialog.load())
    asyncio.run(dialog.save_rule(BACKYARD))
    assert [r["kind"] for r in hub.rules] == ["known_face", "unknown_face"]
    asyncio.run(dialog.save_rule(dict(FIRE), 0))
    assert [r["kind"] for r in hub.rules] == ["fire", "unknown_face"] and changed == [2, 2]


def test_a_viewer_sees_the_rules_and_changes_none():
    hub, _ = with_rules(FAMILY, FIRE)
    dialog = loaded(hub, read_only=True)
    for r in rule_rows(dialog):
        assert r.controls[0].disabled and all(b.disabled for b in r.controls[3:])


def test_the_rule_form_shows_the_rule_and_gives_it_back():
    form = CameraAlarmRuleDialog(dict(BACKYARD, id=2), [{"id": 3, "name": "Family"}],
                                 [{"id": 2, "name": "Back yard"}], ["critical", "important", "normal", "not_important"])
    assert form._kind.value == "unknown_face" and form._camera.value == "2" and form._group.value == ""
    assert form._start.value == "22:00" and form._end.value == "06:00"
    assert [d for d, box in form._days.items() if box.value] == ["fri", "sat"]
    assert form._category.value == "critical" and form._color.value == "#D32F2F"
    assert form.rule() == BACKYARD
    kinds = [o.key for o in form._kind.options]
    assert kinds[:3] == ["", "known_face", "unknown_face"] and "face" not in kinds
    colors = [o.key for o in form._color.options]
    assert colors[:2] == ["", "group"] and colors[-1] == "custom" and "#D32F2F" in colors


def test_a_new_rule_is_any_everywhere_and_times_must_be_both_hh_mm():
    form = CameraAlarmRuleDialog()
    assert form.rule() == rule()
    form._start.value = "22:00"
    assert form.rule() is None                           # only one time
    form._end.value = "6:00"
    assert form.rule() is None                           # not HH:MM
    form._end.value = "06:00"
    assert form.rule()["time_start"] == "22:00" and form.rule()["time_end"] == "06:00"
    asyncio.run(form._save_clicked(None))
    assert form.result()["time_end"] == "06:00"


def test_a_custom_colour_is_typed_as_hex_for_a_rule_and_rules_can_share_a_colour():
    form = CameraAlarmRuleDialog(FIRE)
    assert form.set_custom_color("ff6600") and form.rule()["color"] == "#FF6600"
    assert not form.set_custom_color("orange") and form.rule()["color"] == "#FF6600"
    hub, dialog = with_rules()
    asyncio.run(dialog.save_rule(rule(kind="motion", color="#FF6600")))
    asyncio.run(dialog.save_rule(rule(kind="animal", color="#FF6600")))
    assert [r.controls[1].bgcolor for r in rule_rows(dialog)] == ["#FF6600", "#FF6600"]
    form = CameraAlarmRuleDialog(rule(category="important"))
    assert form._color.value == "" and form._color.leading_icon.color == "#FFA726"      # the category's colour


def test_the_rule_form_shows_who_only_for_a_known_face():
    form = CameraAlarmRuleDialog(rule(kind="known_face", group_id=3))
    assert form._group.visible and form.rule()["group_id"] == 3
    for kind in ("unknown_face", "barking", "fire", ""):
        form._kind.value = kind
        form._kind_selected(None)
        assert not form._group.visible and form.rule()["group_id"] is None
    form._kind.value = "known_face"
    form._kind_selected(None)
    assert form._group.visible and form.rule()["group_id"] is None          # cleared, chosen anew
    assert not CameraAlarmRuleDialog(rule(kind="barking", group_id=3))._group.visible
    assert form.content.padding.top == 8                                    # the "What" label is not clipped
