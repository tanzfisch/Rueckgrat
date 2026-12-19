"""#287/#294 the surveillance alarms in the apps: priority-ordered alarm rules (multi-select What/Where, Mon-Sun
checked by default, visual ColorChooserDialog, delete confirmation) and category notify switches (no per-event urgency
dropdowns). no window, the hub is a stand-in"""
import asyncio
import types

import flet as ft

import app.main
from app.utils import Notifier
from rueckgrat_client.common.camera_alarm_rules import CameraAlarmRules
from rueckgrat_client.ui.app_dialog import AppDialog
from rueckgrat_client.ui.camera_categories_dialog import CameraCategoriesDialog
from rueckgrat_client.ui.camera_alarm_rule_dialog import CameraAlarmRuleDialog
from rueckgrat_client.ui.color_chooser_dialog import ColorChooserDialog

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


def all_controls(root):
    found = [root]
    for attr in ("content", "controls", "actions"):
        child = getattr(root, attr, None)
        if isinstance(child, list):
            for item in child:
                found.extend(all_controls(item))
        elif child is not None:
            found.extend(all_controls(child))
    return found


def test_per_event_urgency_section_is_removed_and_notify_switches_stay():
    dialog = loaded(FakeHub())
    assert rows(dialog, ft.Dropdown) == []
    assert not any("How urgent each event is" in t for t in texts(dialog))
    switches = rows(dialog, ft.Switch)
    assert [r.controls[0].value for r in switches] == ["Critical", "Important", "Normal", "Not important"]
    assert [r.controls[1].value for r in switches] == [True, False, False, False]


def test_a_notify_switch_is_changed_at_the_hub():
    hub = FakeHub()
    dialog = loaded(hub)
    important = rows(dialog, ft.Switch)[1].controls[1]
    important.value = True
    asyncio.run(important.on_change(None))
    assert hub.calls == [(None, {"important": ["notify"]})]
    assert rows(dialog, ft.Switch)[1].controls[1].value is True


def test_a_viewer_reads_them_and_changes_nothing():
    dialog = loaded(FakeHub(), read_only=True)
    assert all(r.controls[1].disabled for r in rows(dialog, ft.Switch))


def test_a_camera_alert_notifies_even_while_the_app_is_in_front(monkeypatch):
    shown = []
    monkeypatch.setattr(Notifier, "notify", classmethod(lambda cls, title, body, always=False: shown.append((title, body, always))))
    app.main.on_incomming_message({"camera_alert": {"camera": "Driveway", "kind": "fire", "category": "not_important",
                                                    "message": "flames detected"}})
    assert shown == [("Not important: Driveway", "flames detected", True)]


# ---------------------------------------------------------------- #294 the priority-ordered alarm rules
def rule(**changes):
    base = {"enabled": True, "kinds": [], "group_id": None, "camera_ids": [], "time_start": None, "time_end": None,
            "days": [], "category": "normal", "color": None}
    return {**base, **changes}


FAMILY = rule(kinds=["known_face"], group_id=3, category="not_important", color="group")
BACKYARD = rule(kinds=["unknown_face"], camera_ids=[2], time_start="22:00", time_end="06:00", days=["fri", "sat"],
                category="critical", color="#D32F2F")
FIRE = rule(kinds=["fire"], category="critical", color="#FF6600")
MULTI = rule(kinds=["animal", "motion", "barking"], camera_ids=[1, 2], days=list(CameraAlarmRules.DAYS),
             category="not_important", color="#78909C")


def rule_rows(dialog):
    return [c for c in dialog._list.controls if isinstance(c, ft.Row) and c.controls
            and isinstance(c.controls[0], ft.Checkbox)]


def texts(dialog):
    return [c.value for c in dialog._list.controls if isinstance(c, ft.Text)] +         [x.value for c in dialog._list.controls if isinstance(c, ft.Row) for x in c.controls if isinstance(x, ft.Text)]


def with_rules(*rules):
    hub = FakeHub()
    hub.rules = [dict(r, id=n + 1) for n, r in enumerate(rules)]
    return hub, loaded(hub)


def test_the_alarms_dialog_lists_the_rules_in_their_order_with_colour_summary_and_category():
    hub, dialog = with_rules(FAMILY, BACKYARD, dict(FIRE, enabled=False), MULTI)
    rows_ = rule_rows(dialog)
    assert len(rows_) == 4
    assert [r.controls[1].bgcolor for r in rows_] == [ft.Colors.GREY_400, "#D32F2F", "#FF6600", "#78909C"]
    summaries = [r.controls[2].controls[0].value for r in rows_]
    assert summaries == ["Known face · group Family · any camera · always",
                         "Unknown face · anyone · Back yard · 22:00-06:00 Fri, Sat",
                         "Fire and smoke · anyone · any camera · always",
                         "Animals, Movement, Barking · anyone · Front door, Back yard · always"]
    assert [r.controls[2].controls[1].value for r in rows_] == ["Not important", "Critical", "Critical", "Not important"]
    assert [r.controls[0].value for r in rows_] == [True, True, False, True]
    assert rows_[0].controls[3].disabled and not rows_[0].controls[4].disabled        # first: no move up
    assert rows_[3].controls[4].disabled and not rows_[3].controls[3].disabled        # last: no move down
    note = [c for c in dialog._list.controls if isinstance(c, ft.Row) and len(c.controls) == 2
            and isinstance(c.controls[1], ft.Text) and c.controls[1].value == dialog.NO_RULE_NOTE]
    assert note and note[0].controls[0].bgcolor == "#EF5350"


def test_without_rules_the_dialog_says_so():
    dialog = loaded(FakeHub())
    assert rule_rows(dialog) == [] and "No rules yet" in texts(dialog)


def test_rules_are_moved_up_and_down_and_deleted_at_the_hub():
    hub, dialog = with_rules(FAMILY, BACKYARD, FIRE)
    asyncio.run(dialog.move_rule(2, -1))
    assert [r["kinds"] for r in hub.rules] == [["known_face"], ["fire"], ["unknown_face"]]
    assert [r.controls[2].controls[0].value.split(" · ")[0] for r in rule_rows(dialog)] ==         ["Known face", "Fire and smoke", "Unknown face"]
    asyncio.run(dialog.move_rule(0, 1))
    assert [r["kinds"] for r in hub.rules] == [["fire"], ["known_face"], ["unknown_face"]]
    assert asyncio.run(dialog.move_rule(0, -1)) is False
    asyncio.run(dialog.delete_rule(1))
    assert [r["kinds"] for r in hub.rules] == [["fire"], ["unknown_face"]] and len(rule_rows(dialog)) == 2


def test_deleting_a_rule_asks_for_confirmation_before_removing_it(monkeypatch):
    hub, dialog = with_rules(FAMILY, FIRE)
    shown = []
    fake_page = types.SimpleNamespace(show_dialog=lambda d: shown.append(d), update=lambda *a, **kw: None)
    monkeypatch.setattr(type(dialog), "page", property(lambda self: fake_page))
    trash = rule_rows(dialog)[0].controls[-1]
    trash.on_click(None)
    assert len(shown) == 1 and isinstance(shown[0], AppDialog)
    assert "Known face" in shown[0].content.value
    assert len(hub.rules) == 2                                # not deleted until confirmed
    cancel_btn, delete_btn = shown[0].actions
    cancel_btn.on_click(None)
    assert len(hub.rules) == 2                                # still there after Cancel
    trash.on_click(None)
    asyncio.run(shown[-1].actions[1].on_click(None))
    assert [r["kinds"] for r in hub.rules] == [["fire"]]      # removed only after clicking Delete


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
    assert [r["kinds"] for r in hub.rules] == [["known_face"], ["unknown_face"]]
    asyncio.run(dialog.save_rule(dict(FIRE), 0))
    assert [r["kinds"] for r in hub.rules] == [["fire"], ["unknown_face"]] and changed == [2, 2]


def test_a_viewer_sees_the_rules_and_changes_none():
    hub, _ = with_rules(FAMILY, FIRE)
    dialog = loaded(hub, read_only=True)
    for r in rule_rows(dialog):
        assert r.controls[0].disabled and all(b.disabled for b in r.controls[3:])


def test_the_rule_form_supports_multi_select_what_and_where_and_gives_it_back():
    form = CameraAlarmRuleDialog(dict(BACKYARD, id=2), [{"id": 3, "name": "Family"}],
                                 [{"id": 1, "name": "Front door"}, {"id": 2, "name": "Back yard"}],
                                 ["critical", "important", "normal", "not_important"])
    assert [k for k, b in form._kinds.items() if b.value] == ["unknown_face"]
    assert [cid for cid, b in form._cameras.items() if b.value] == [2]
    assert form._group.value == ""
    assert form._start.value == "22:00" and form._end.value == "06:00"
    assert [d for d, box in form._days.items() if box.value] == ["fri", "sat"]
    assert form._category.value == "critical" and form._color.value == "#D32F2F"
    assert form.rule() == BACKYARD
    assert "face" not in form._kinds
    colors = [o.key for o in form._color.options]
    assert colors[:2] == ["", "group"] and colors[-1] == "custom" and "#D32F2F" in colors

    # select multiple kinds and multiple cameras
    form._kinds["person"].value = True
    form._cameras[1].value = True
    saved = form.rule()
    assert saved["kinds"] == ["unknown_face", "person"]
    assert saved["camera_ids"] == [1, 2]
    form._clear_kinds(None)
    form._clear_cameras(None)
    assert form.rule()["kinds"] == [] and form.rule()["camera_ids"] == []


def test_a_new_rule_defaults_mon_to_sun_checked_and_times_must_be_both_hh_mm():
    form = CameraAlarmRuleDialog()
    assert [d for d, box in form._days.items() if box.value] == list(CameraAlarmRules.DAYS)
    assert form.rule() == rule(days=list(CameraAlarmRules.DAYS))
    form._days["sun"].value = False
    assert form.rule()["days"] == ["mon", "tue", "wed", "thu", "fri", "sat"]
    form._start.value = "22:00"
    assert form.rule() is None                           # only one time
    form._end.value = "6:00"
    assert form.rule() is None                           # not HH:MM
    form._end.value = "06:00"
    assert form.rule()["time_start"] == "22:00" and form.rule()["time_end"] == "06:00"
    asyncio.run(form._save_clicked(None))
    assert form.result()["time_end"] == "06:00"


def test_visual_color_chooser_picks_by_swatches_and_sliders_with_no_hex_input():
    chosen = []

    async def on_done(color):
        chosen.append(color)

    chooser = ColorChooserDialog(initial="#42A5F5", on_done=on_done)
    assert not any(isinstance(c, ft.TextField) for c in all_controls(chooser))   # no hex typing!
    assert chooser.color() == "#42A5F5" and chooser._preview.bgcolor == "#42A5F5"
    # clicking a swatch updates colour, preview and sliders
    chooser._swatch_clicked("#D32F2F")
    assert chooser.color() == "#D32F2F" and chooser._preview.bgcolor == "#D32F2F"
    # dragging HSV sliders updates colour and preview
    slider_color = chooser.set_hsv(120, 100, 50)
    assert slider_color == "#008000" and chooser._preview.bgcolor == "#008000"
    asyncio.run(chooser._choose_clicked(None))
    assert chooser.result() == "#008000" and chosen == ["#008000"]

    # cancel returns None
    cancelled = ColorChooserDialog(initial="#42A5F5")
    asyncio.run(cancelled._cancel_clicked(None))
    assert cancelled.result() is None

    # wired from CameraAlarmRuleDialog Custom ...
    form = CameraAlarmRuleDialog(FIRE)
    popup = form._ask_custom_color()
    assert isinstance(popup, ColorChooserDialog)
    popup._swatch_clicked("#26A69A")
    asyncio.run(popup._choose_clicked(None))
    assert form.rule()["color"] == "#26A69A"
    form_cat = CameraAlarmRuleDialog(rule(category="important"))
    assert form_cat._color.value == "" and form_cat._color.leading_icon.color == "#FFA726"


def test_the_rule_form_shows_who_only_when_known_face_is_selected():
    form = CameraAlarmRuleDialog(rule(kinds=["known_face"], group_id=3))
    assert form._group.visible and form.rule()["group_id"] == 3
    form._kinds["person"].value = True
    form._kinds_changed(None)
    assert form._group.visible and form.rule()["group_id"] == 3          # still visible while known_face is checked
    form._kinds["known_face"].value = False
    form._kinds_changed(None)
    assert not form._group.visible and form.rule()["group_id"] is None   # hidden & cleared once known_face unchecked
    form._kinds["known_face"].value = True
    form._kinds_changed(None)
    assert form._group.visible and form.rule()["group_id"] is None       # cleared, chosen anew
    assert not CameraAlarmRuleDialog(rule(kinds=["barking"], group_id=3))._group.visible
    assert form.content.padding.top == 8
