"""#310 client alarm sound player, spoken TTS, CameraAlarmController, CamerasPage toolbar/auto-switch,
and CameraCategoriesDialog situations UI"""
import asyncio

import flet as ft
import types
import wave
import io

from app.ui import CamerasPage
from rueckgrat_client.common.alarm_situation import AlarmSituation
from rueckgrat_client.ui.camera_categories_dialog import CameraCategoriesDialog
from rueckgrat_client.utils.alarm_sound_player import AlarmSoundPlayer
from rueckgrat_client.utils.alarm_tts import AlarmTts
from rueckgrat_client.utils.camera_alarm_controller import CameraAlarmController
from rueckgrat_client.utils.notifier import Notifier


def test_alarm_sound_player_synthesizes_valid_wav_for_each_sound():
    for sound in AlarmSoundPlayer.SOUNDS:
        data = AlarmSoundPlayer.synthesize_wav(sound, volume=0.7)
        with wave.open(io.BytesIO(data), "rb") as wf:
            assert wf.getnchannels() == 1
            assert wf.getsampwidth() == 2
            assert wf.getnframes() > 1000


def test_alarm_tts_formats_natural_announcements_and_degrades_gracefully(monkeypatch):
    assert AlarmTts.announcement_text({"camera": "Door", "message": "person detected"}) == "Person at Door"
    assert AlarmTts.announcement_text({"camera": "Garage", "message": "smoke detected"}) == "Smoke detected in Garage"
    assert AlarmTts.announcement_text({"camera": "Patio", "kind": "glass_break"}) == "Glass break at Patio"

    tts = AlarmTts()
    monkeypatch.setattr(AlarmTts, "_command", staticmethod(lambda text: (None, {})))
    assert tts.speak("Person at Door") is False


def test_alarm_controller_handles_pre_alarm_active_and_cleared(monkeypatch):
    notified = []
    played = []
    spoken = []
    shown_overlays = []
    hidden_overlays = []
    switched = []
    fronted = []

    monkeypatch.setattr(Notifier, "camera_alert", classmethod(lambda cls, a: notified.append(a)))
    monkeypatch.setattr(CameraAlarmController._sound, "play", lambda sound, volume=0.8, loop=False: played.append((sound, volume, loop)))
    monkeypatch.setattr(CameraAlarmController._sound, "stop", lambda: played.append("stop"))
    monkeypatch.setattr(CameraAlarmController._tts, "speak", lambda text: spoken.append(text))
    monkeypatch.setattr(CameraAlarmController._tts, "stop", lambda: spoken.append("stop"))

    fake_overlay = types.SimpleNamespace(
        show=lambda title, detail, flash=True, pre_alarm=False, color=None: shown_overlays.append((title, detail, flash, pre_alarm)),
        hide=lambda: hidden_overlays.append(True),
    )
    monkeypatch.setattr(CameraAlarmController, "_overlay", fake_overlay)
    monkeypatch.setattr(CameraAlarmController, "_page", None)
    monkeypatch.setattr(CameraAlarmController, "_bring_window_to_front", classmethod(lambda cls: fronted.append(True)))
    CameraAlarmController.register_camera_switcher(lambda cid: switched.append(cid) or True)

    try:
        # 1. Pre-alarm: notifies + shows amber banner, no loud sound or flash
        CameraAlarmController.handle_alert({
            "event_id": 10, "camera_id": 2, "camera": "Door", "category": "critical", "message": "person detected",
            "stage": "pre_alarm", "escalate_in": 15, "reason": "known_person_delay",
            "actions": {"notify": True},
        })
        assert len(notified) == 1
        assert played == [] and spoken == [] and switched == []
        assert shown_overlays[-1][2] is False and shown_overlays[-1][3] is True

        # 2. Active alarm: sound, TTS, flashing red border, bring-to-front, auto-switch camera
        CameraAlarmController.handle_alert({
            "event_id": 10, "camera_id": 2, "camera": "Door", "category": "critical", "message": "person detected",
            "stage": "active",
            "actions": {
                "notify": True, "sound": "siren", "sound_volume": 0.9, "sound_loop": True,
                "flash_overlay": True, "bring_to_front": True, "auto_switch_camera": True, "tts_announcement": True,
            },
        })
        assert played[-1] == ("siren", 0.9, True)
        assert spoken[-1] == "Person at Door"
        assert shown_overlays[-1][2] is True and shown_overlays[-1][3] is False
        assert fronted == [True]
        assert switched == [2]

        # 3. Cleared broadcast: stops sound, stops TTS, hides overlay
        CameraAlarmController.handle_cleared({"snoozed_until": 9999999999.0})
        assert played[-1] == "stop" and spoken[-1] == "stop" and len(hidden_overlays) == 1
    finally:
        CameraAlarmController.register_camera_switcher(None)
        monkeypatch.setattr(CameraAlarmController, "_overlay", None)


def test_cameras_page_has_situation_menu_safe_button_and_open_camera_by_id():
    page = CamerasPage(lambda: None)
    assert page.safe_button() is not None
    assert page.situation_menu() is not None
    page._cameras = [{"id": 5, "name": "Driveway", "enabled": True}]
    assert page.open_camera_by_id(5) is True
    assert page.single_camera()["id"] == 5
    assert page.open_camera_by_id(999) is False


def test_categories_dialog_loads_situations_scripts_and_clips():
    defaults = [s.to_dict() for s in AlarmSituation.defaults()]
    for i, s in enumerate(defaults, start=1):
        s["id"] = i

    class FakeHub:
        def get_camera_categories(self):
            return {"kinds": {"fire": "critical"}, "alarms": {"critical": ["notify"]},
                    "categories": list(AlarmSituation.CATEGORIES), "alarm_kinds": ["notify"]}
        def get_camera_alarm_rules(self):
            return {"rules": []}
        def get_camera_face_groups(self):
            return []
        def get_cameras(self):
            return ([], True)
        def get_camera_alarm_situations(self):
            return {"situations": defaults, "active_id": 1}
        def get_camera_alarm_status(self):
            return {"scripts": ["siren.py", "lights.sh"], "warning_clips": ["dog_bark.wav"]}

    dlg = CameraCategoriesDialog(FakeHub())
    asyncio.run(dlg.load())
    assert len(dlg.situations()) == 3
    assert dlg._scripts == ["siren.py", "lights.sh"]
    assert dlg._warning_clips == ["dog_bark.wav"]


# ---------------------------------------------------------------- #310 tabs, test button and Browse uploads
class SituationsHub:
    def __init__(self):
        self.defaults = [s.to_dict() for s in AlarmSituation.defaults()]
        for i, s in enumerate(self.defaults, start=1):
            s["id"] = i
        self.uploads = []
        self.existing = set()

    def get_camera_categories(self):
        return {"kinds": {"fire": "critical"}, "alarms": {"critical": ["notify"]},
                "categories": list(AlarmSituation.CATEGORIES), "alarm_kinds": ["notify"]}

    def get_camera_alarm_rules(self):
        return {"rules": [{"id": 1, "enabled": True, "kinds": ["fire"], "category": "critical", "color": None}]}

    def get_camera_face_groups(self):
        return []

    def get_cameras(self):
        return ([{"id": 4, "name": "Driveway"}], True)

    def get_camera_alarm_situations(self):
        return {"situations": self.defaults, "active_id": 1}

    def get_camera_alarm_status(self):
        return {"scripts": ["siren.py"], "warning_clips": ["dog_bark.wav"]}

    def _upload(self, kind, name, data, overwrite, keep_both):
        self.uploads.append((kind, name, data, overwrite, keep_both))
        if name in self.existing and not overwrite and not keep_both:
            return {"exists": True, "name": name}
        stored = f"{name.rsplit('.', 1)[0]}-2.{name.rsplit('.', 1)[1]}" if name in self.existing and keep_both else name
        key = "warning_clips" if kind == "clip" else "scripts"
        base = ["dog_bark.wav"] if kind == "clip" else ["siren.py"]
        return {"name": stored, key: base + [stored]}

    def update_camera_alarm_situation(self, situation_id, name=None, controls=None, categories=None):
        self.saved = getattr(self, "saved", []) + [(situation_id, controls, categories)]
        return {"id": situation_id}

    def upload_camera_alarm_clip(self, name, data, overwrite=False, keep_both=False):
        return self._upload("clip", name, data, overwrite, keep_both)

    def upload_camera_alarm_script(self, name, data, overwrite=False, keep_both=False):
        return self._upload("script", name, data, overwrite, keep_both)


def _walk(root):
    found = [root]
    for attr in ("content", "controls", "actions"):
        child = getattr(root, attr, None)
        if isinstance(child, list):
            for item in child:
                found.extend(_walk(item))
        elif child is not None and not isinstance(child, str):
            found.extend(_walk(child))
    return found


def test_alarms_dialog_has_the_situation_settings_and_rules_tabs():
    dlg = CameraCategoriesDialog(SituationsHub())
    asyncio.run(dlg.load())
    bar = dlg._tabs.content.controls[0]
    assert [t.label for t in bar.tabs] == ["Detection Rules", "Alarm settings"]
    assert dlg._tabs.length == 2
    assert not hasattr(dlg, "_categories_tab")
    sit = _walk(dlg._situations_page) + [c for page in dlg._category_pages if page not in dlg._category_page_holder.controls for c in _walk(page)]
    assert any(isinstance(c, ft.Dropdown) and c.label == "Situation" for c in sit)
    assert any(isinstance(c, ft.TextField) and c.label == "Snooze (min)" for c in sit)
    assert any(isinstance(c, ft.Dropdown) and c.label == "Warning clip" for c in sit)
    assert sum(1 for c in sit if isinstance(c, ft.OutlinedButton) and c.content == "Browse") == 8
    assert sum(1 for c in sit if isinstance(c, ft.OutlinedButton) and c.content == "Test") == 4
    assert not any(isinstance(c, ft.Button) and c.content == "Save situation" for c in sit)
    assert any(isinstance(c, ft.Checkbox) for c in _walk(dlg._rules_tab))


def test_browse_upload_selects_the_uploaded_file_and_keeps_unsaved_edits():
    hub = SituationsHub()
    dlg = CameraCategoriesDialog(hub)
    asyncio.run(dlg.load())
    dlg._category_widgets["normal"]["notify"].value = True
    asyncio.run(dlg.upload_file("clip", "critical", "bell.wav", b"RIFF"))
    assert hub.uploads == [("clip", "bell.wav", b"RIFF", False, False)]
    clip = dlg._category_widgets["critical"]["warning_clip"]
    assert clip.value == "bell.wav" and "bell.wav" in [o.key for o in clip.options]
    assert "bell.wav" in [o.key for o in dlg._category_widgets["normal"]["warning_clip"].options]
    assert dlg._category_widgets["normal"]["notify"].value is True


def test_browse_upload_of_an_existing_name_asks_before_replacing(monkeypatch):
    hub = SituationsHub()
    hub.existing.add("siren.py")
    dlg = CameraCategoriesDialog(hub)
    asyncio.run(dlg.load())
    shown = []
    monkeypatch.setattr(type(dlg), "page", property(lambda self: types.SimpleNamespace(
        show_dialog=lambda d: shown.append(d), run_task=None)))
    asyncio.run(dlg.upload_file("script", "critical", "siren.py", b"echo hi"))
    assert len(shown) == 1 and [b.content for b in shown[0].actions] == ["Cancel", "Keep both", "Replace"]
    assert dlg._category_widgets["critical"]["script"].value == ""
    asyncio.run(shown[0].actions[1].on_click(None))
    assert hub.uploads[-1] == ("script", "siren.py", b"echo hi", False, True)
    assert dlg._category_widgets["critical"]["script"].value == "siren-2.py"


def test_a_category_test_runs_its_client_actions_labelled_as_a_test_and_safe_does_not_reach_the_hub(monkeypatch):
    from rueckgrat_client.utils import hub as hub_module
    played, overlays, safe_calls = [], [], []
    monkeypatch.setattr(CameraAlarmController._sound, "play",
                        lambda sound, volume=0.8, loop=False: played.append((sound, volume, loop)))
    monkeypatch.setattr(CameraAlarmController._sound, "stop", lambda: None)
    monkeypatch.setattr(CameraAlarmController._tts, "stop", lambda: None)
    monkeypatch.setattr(Notifier, "camera_alert", classmethod(lambda cls, a: None))
    monkeypatch.setattr(CameraAlarmController, "_overlay", types.SimpleNamespace(
        show=lambda title, detail, flash=True, pre_alarm=False, color=None: overlays.append(title), hide=lambda: None))
    monkeypatch.setattr(hub_module.Hub, "mark_camera_alarm_safe", classmethod(lambda cls, **kw: safe_calls.append(kw)))
    dlg = CameraCategoriesDialog(SituationsHub())
    asyncio.run(dlg.load())
    dlg._category_widgets["critical"]["sound"].value = "chime"
    dlg.test_alarm("critical")
    assert played[-1][0] == "chime" and overlays[-1].startswith("TEST ")
    assert CameraAlarmController.test_alarm_active()
    CameraAlarmController.mark_safe()
    assert safe_calls == [] and not CameraAlarmController.test_alarm_active()


# ---------------------------------------------------------------- #310 category tabs and the Test / Stop button
def test_alarm_situation_settings_have_a_tab_per_category_that_stays_selected_after_a_reload():
    dlg = CameraCategoriesDialog(SituationsHub())
    asyncio.run(dlg.load())
    tabs = dlg._category_tabs
    assert tabs in dlg._situations_tab.controls
    bar, view = tabs.content.controls
    assert [t.label for t in bar.tabs] == ["Critical", "Important", "Normal", "Not important"]
    for page, category in zip(view.controls, AlarmSituation.CATEGORIES):
        inside = _walk(page)
        assert dlg._test_buttons[category] in inside
        assert dlg._category_widgets[category]["warning_clip"] in inside
        assert dlg._category_widgets[category]["script"] in inside
        assert sum(1 for c in inside if isinstance(c, ft.OutlinedButton) and c.content == "Browse") == 2
    # the situation and escalation controls stay above the category tabs, one Save below them
    above = dlg._situations_tab.controls[:dlg._situations_tab.controls.index(tabs)]
    assert any(isinstance(c, ft.TextField) and c.label == "Persistence (s)" for c in _walk(ft.Column(above)))
    assert any(isinstance(c, ft.TextField) and c.label == "Snooze (min)" for c in _walk(ft.Column(above)))
    assert not any(isinstance(c, ft.Button) and c.content == "Save situation" for c in _walk(dlg._situations_tab))
    tabs.selected_index = 2
    dlg._category_widgets["normal"]["notify"].value = not dlg._category_widgets["normal"]["notify"].value
    asyncio.run(dlg.load())
    assert dlg._category_tabs.selected_index == 2


def test_the_test_button_becomes_stop_while_its_test_runs_and_stop_tells_the_hub_nothing(monkeypatch):
    from rueckgrat_client.utils import hub as hub_module
    stopped, hidden, safe_calls = [], [], []
    monkeypatch.setattr(CameraAlarmController._sound, "play", lambda sound, volume=0.8, loop=False: None)
    monkeypatch.setattr(CameraAlarmController._sound, "stop", lambda: stopped.append("sound"))
    monkeypatch.setattr(CameraAlarmController._tts, "stop", lambda: stopped.append("tts"))
    monkeypatch.setattr(Notifier, "camera_alert", classmethod(lambda cls, a: None))
    monkeypatch.setattr(CameraAlarmController, "_overlay", types.SimpleNamespace(
        show=lambda title, detail, flash=True, pre_alarm=False, color=None: None, hide=lambda: hidden.append(True)))
    monkeypatch.setattr(hub_module.Hub, "mark_camera_alarm_safe", classmethod(lambda cls, **kw: safe_calls.append(kw)))
    dlg = CameraCategoriesDialog(SituationsHub())
    CameraAlarmController.register_state_listener(dlg._alarm_state_changed)
    try:
        asyncio.run(dlg.load())
        labels = lambda: {c: b.content for c, b in dlg._test_buttons.items()}
        assert set(labels().values()) == {"Test"}

        dlg.test_button_clicked("critical")
        assert labels() == {"critical": "Stop", "important": "Test", "normal": "Test", "not_important": "Test"}
        dlg.test_button_clicked("critical")
        assert set(labels().values()) == {"Test"}
        assert not CameraAlarmController.test_alarm_active()
        assert "sound" in stopped and "tts" in stopped and hidden
        assert safe_calls == []

        # another category's test takes over, a reload keeps the buttons right
        dlg.test_button_clicked("critical")
        dlg.test_button_clicked("normal")
        assert labels()["critical"] == "Test" and labels()["normal"] == "Stop"
        asyncio.run(dlg.load())
        assert dlg._test_buttons["normal"].content == "Stop" and dlg._test_buttons["critical"].content == "Test"

        # "We're safe" stops the test without the hub, and the button is Test again
        CameraAlarmController.mark_safe()
        assert dlg._test_buttons["normal"].content == "Test" and safe_calls == []
    finally:
        CameraAlarmController.unregister_state_listener(dlg._alarm_state_changed)
        CameraAlarmController.stop_test()
        monkeypatch.setattr(CameraAlarmController, "_overlay", None)


# ---------------------------------------------------------------- #310 scrolling below the top tab bar, fallback
def _scrolls_inside(root) -> list:
    return [c for c in _walk(root)[1:] if getattr(c, "scroll", None)]


def test_everything_below_the_top_tab_bar_scrolls_as_one_area():
    dlg = CameraCategoriesDialog(SituationsHub())
    asyncio.run(dlg.load())
    for tab in (dlg._situations_tab, dlg._rules_tab):
        assert tab.scroll == ft.ScrollMode.AUTO
        assert _scrolls_inside(tab) == []          # no nested scroll trapping a small area
    tabs = dlg._category_tabs
    assert not any(isinstance(c, ft.TabBarView) for c in _walk(tabs))
    assert not tabs.expand
    # the selected category's actions and Save situation are in the scrolling column
    page = dlg._category_page_holder.controls[0]
    assert dlg._test_buttons["critical"] in _walk(page)
    tabs.selected_index = 3
    dlg._category_tab_changed(None)
    assert dlg._category_page_holder.controls[0] is dlg._category_pages[3]
    assert dlg._test_buttons["not_important"] in _walk(dlg._category_page_holder.controls[0])
    asyncio.run(dlg.load())
    assert dlg._category_tabs.selected_index == 3
    assert dlg._test_buttons["not_important"] in _walk(dlg._category_page_holder.controls[0])
    assert not any(isinstance(c, ft.Button) and c.content == "Save situation" for c in _walk(dlg._situations_tab))


def test_without_situations_the_category_notify_switches_stay_on_the_situation_settings_tab():
    hub = SituationsHub()
    hub.get_camera_alarm_situations = lambda: None
    dlg = CameraCategoriesDialog(hub)
    asyncio.run(dlg.load())
    inside = _walk(dlg._situations_tab)
    assert any(getattr(c, "value", None) == "Alarms of each category" for c in inside)
    assert sum(1 for c in inside if isinstance(c, ft.Switch)) == len(AlarmSituation.CATEGORIES)


# ---------------------------------------------------------------- #310 the flashing red border
def _overlay_page():
    tasks = []
    page = types.SimpleNamespace(overlay=[], update=lambda: None, run_task=lambda f, *a: tasks.append(f(*a)))
    return page, tasks


def test_alarm_overlay_mounts_a_window_border_that_flashes_and_a_clickable_banner():
    from rueckgrat_client.ui.alarm_overlay import AlarmOverlay

    async def run():
        page, tasks = _overlay_page()
        overlay = AlarmOverlay(on_safe=lambda: None)
        overlay.attach(page)
        overlay.show("TEST Critical alarm: Driveway", "test", flash=True)
        await tasks.pop()
        border, banner = page.overlay
        # the border spans the whole window and lets clicks through
        assert (border.left, border.top, border.right, border.bottom) == (0, 0, 0, 0)
        assert border.ignore_interactions is True and border.border.top.width == 8
        # the banner sits at the top, is only as tall as it is, and has the We're safe button
        assert (banner.left, banner.top, banner.right, banner.bottom) == (0, 0, 0, None)
        assert not banner.ignore_interactions
        assert any(isinstance(c, ft.Button) and str(c.content).startswith("We're safe") for c in _walk(banner))
        seen = {border.border.top.color}
        for _ in range(6):
            await asyncio.sleep(0.25)
            seen.add(border.border.top.color)
        assert seen == {AlarmOverlay.RED_BRIGHT, AlarmOverlay.RED_DIM}     # it flashes
        overlay.hide()
        assert page.overlay == []

    asyncio.run(run())


def test_alarm_overlay_without_flash_shows_only_the_banner():
    from rueckgrat_client.ui.alarm_overlay import AlarmOverlay

    async def run():
        page, tasks = _overlay_page()
        overlay = AlarmOverlay(on_safe=lambda: None)
        overlay.attach(page)
        overlay.show("Pre-alarm: Driveway", "soon", flash=False, pre_alarm=True)
        await tasks.pop()
        assert len(page.overlay) == 1
        overlay.hide()
        assert page.overlay == []

    asyncio.run(run())


def test_a_category_test_with_flash_asks_the_overlay_to_flash(monkeypatch):
    shown = []
    monkeypatch.setattr(CameraAlarmController._sound, "play", lambda sound, volume=0.8, loop=False: None)
    monkeypatch.setattr(CameraAlarmController._sound, "stop", lambda: None)
    monkeypatch.setattr(CameraAlarmController._tts, "stop", lambda: None)
    monkeypatch.setattr(Notifier, "camera_alert", classmethod(lambda cls, a: None))
    monkeypatch.setattr(CameraAlarmController, "_overlay", types.SimpleNamespace(
        show=lambda title, detail, flash=True, pre_alarm=False, color=None: shown.append(flash), hide=lambda: None))
    try:
        dlg = CameraCategoriesDialog(SituationsHub())
        asyncio.run(dlg.load())
        dlg._category_widgets["critical"]["flash_overlay"].value = True
        CameraAlarmController.handle_test("critical", dlg.category_actions("critical"))
        assert shown[-1] is True
    finally:
        CameraAlarmController.stop_test()
        monkeypatch.setattr(CameraAlarmController, "_overlay", None)


# ---------------------------------------------------------------- #310 saving on change, delete confirmation, layout
def _situation_hub():
    hub = SituationsHub()
    hub.situations = [dict(s) for s in hub.defaults]

    def update(situation_id, name=None, controls=None, categories=None):
        hub.saved = getattr(hub, "saved", []) + [(situation_id, controls, categories)]
        for s in hub.situations:
            if s["id"] == situation_id:
                s["controls"] = {**s["controls"], **(controls or {})}
                s["categories"] = {**s["categories"], **(categories or {})}
        return {"id": situation_id}
    hub.update_camera_alarm_situation = update
    hub.get_camera_alarm_situations = lambda: {"situations": hub.situations, "active_id": 1}
    hub.deleted = []
    hub.delete_camera_alarm_situation = lambda sid: hub.deleted.append(sid) or True
    return hub


def test_situation_settings_save_on_change_without_reloading_and_invalid_text_is_not_saved():
    hub = _situation_hub()
    dlg = CameraCategoriesDialog(hub)
    asyncio.run(dlg.load())
    fields = dlg._control_fields
    dlg._category_widgets["normal"]["notify"].value = True
    asyncio.run(dlg.save_situation())
    sid, controls, cats = hub.saved[-1]
    assert sid == 1 and set(cats) == set(AlarmSituation.CATEGORIES) and cats["normal"]["notify"] is True
    assert set(controls) == set(CameraCategoriesDialog.CONTROL_LIMITS)

    fields["persistence_seconds"].value = "abc"
    fields["snooze_minutes"].value = ""
    asyncio.run(dlg.save_situation())
    assert hub.saved[-1][1]["persistence_seconds"] == 0.0
    count = len(hub.saved)
    asyncio.run(dlg._control_field_done("snooze_minutes"))
    assert fields["snooze_minutes"].value == "15" and len(hub.saved) == count
    fields["persistence_seconds"].value = "3.5"
    asyncio.run(dlg._control_field_done("persistence_seconds"))
    assert hub.saved[-1][1]["persistence_seconds"] == 3.5
    assert dlg._control_fields is fields

    fields["camera_cooldown_seconds"].value = "44"
    asyncio.run(dlg._situation_selected_async("2"))
    assert hub.saved[-1][0] == 1 and hub.saved[-1][1]["camera_cooldown_seconds"] == 44.0
    assert dlg._selected_situation_id == 2 and dlg._editing_situation_id == 2


def test_deleting_a_situation_asks_first_and_names_it():
    import unittest.mock as mock
    hub = _situation_hub()
    dlg = CameraCategoriesDialog(hub)
    asyncio.run(dlg.load())
    shown = []
    fake_page = types.SimpleNamespace(show_dialog=lambda d: shown.append(d), run_task=None)
    with mock.patch.object(type(dlg), "page", property(lambda self: fake_page)):
        confirm = dlg._confirm_delete_situation()
        assert hub.deleted == [] and len(shown) == 1
        assert "Home" in confirm.content.value
        assert [b.content for b in confirm.actions] == ["Cancel", "Delete"]
        asyncio.run(confirm.actions[1].on_click(None))
    assert hub.deleted == [1]


def test_alarm_settings_layout_without_labels_and_active_button_with_vertical_explained_settings():
    dlg = CameraCategoriesDialog(_situation_hub())
    asyncio.run(dlg.load())
    inside = _walk(dlg._situations_tab)
    texts = [getattr(c, "value", None) for c in inside if isinstance(c, ft.Text)]
    assert "Alarm situations" not in texts and "False-alarm & escalation controls" not in texts
    assert not any(isinstance(c, ft.OutlinedButton) and c.content in ("Active", "Set active") for c in inside)
    rows = [c for c in dlg._situations_tab.controls if isinstance(c, ft.Row) and len(c.controls) == 2
            and isinstance(c.controls[0], ft.TextField) and isinstance(c.controls[1], ft.Text)]
    assert [r.controls[0].label for r in rows] == ["Persistence (s)", "Confirm count", "Pre-alarm delay (s)",
                                                  "Known-person delay (s)", "Camera cooldown (s)", "Snooze (min)"]
    assert all(r.controls[1].value for r in rows)


# ---------------------------------------------------------------- #310 a category test plays its warning clip on the camera
def test_a_category_test_plays_its_warning_clip_on_the_camera_through_the_hub_and_stop_ends_it(monkeypatch):
    from rueckgrat_client.utils import hub as hub_module
    calls, safe_calls = [], []
    monkeypatch.setattr(CameraAlarmController._sound, "play", lambda sound, volume=0.8, loop=False: None)
    monkeypatch.setattr(CameraAlarmController._sound, "stop", lambda: None)
    monkeypatch.setattr(CameraAlarmController._tts, "stop", lambda: None)
    monkeypatch.setattr(Notifier, "camera_alert", classmethod(lambda cls, a: None))
    monkeypatch.setattr(CameraAlarmController, "_overlay", types.SimpleNamespace(
        show=lambda title, detail, flash=True, pre_alarm=False, color=None: None, hide=lambda: None))
    monkeypatch.setattr(hub_module.Hub, "mark_camera_alarm_safe", classmethod(lambda cls, **kw: safe_calls.append(kw)))
    monkeypatch.setattr(hub_module.Hub, "play_camera_alarm_test_clip",
                        classmethod(lambda cls, camera_id, clip: calls.append(("play", camera_id, clip))))
    monkeypatch.setattr(hub_module.Hub, "stop_camera_alarm_test_clip", classmethod(lambda cls: calls.append(("stop",))))

    def wait_for(n):
        import time
        for _ in range(100):
            if len(calls) >= n:
                return
            time.sleep(0.02)

    dlg = CameraCategoriesDialog(SituationsHub())
    try:
        asyncio.run(dlg.load())
        dlg._warning_clips.append("dev.mp3")
        dlg._category_widgets["critical"]["warning_clip"].value = "dev.mp3"      # shown, not saved
        dlg.test_button_clicked("critical")
        wait_for(1)
        assert calls == [("play", 4, "dev.mp3")]
        dlg.test_button_clicked("critical")                                       # Stop
        wait_for(2)
        assert calls == [("play", 4, "dev.mp3"), ("stop",)]

        # a category without a warning clip sends nothing to the hub, and stopping it neither
        dlg._category_widgets["normal"]["warning_clip"].value = ""
        dlg.test_button_clicked("normal")
        CameraAlarmController.mark_safe()
        import time
        time.sleep(0.2)
        assert calls == [("play", 4, "dev.mp3"), ("stop",)]
        assert safe_calls == []
        assert "warning clip" in CameraCategoriesDialog.TEST_TOOLTIP and "camera" in CameraCategoriesDialog.TEST_TOOLTIP
    finally:
        CameraAlarmController.stop_test()
        monkeypatch.setattr(CameraAlarmController, "_overlay", None)


# ---------------------------------------------------------------- #320 a category test does not switch the camera spotlight or siren
def test_a_category_test_does_not_switch_the_camera_spotlight_or_siren(monkeypatch):
    import time
    from rueckgrat_client.utils import hub as hub_module
    calls = []
    monkeypatch.setattr(CameraAlarmController._sound, "play", lambda sound, volume=0.8, loop=False: None)
    monkeypatch.setattr(CameraAlarmController._sound, "stop", lambda: None)
    monkeypatch.setattr(CameraAlarmController._tts, "stop", lambda: None)
    monkeypatch.setattr(Notifier, "camera_alert", classmethod(lambda cls, a: None))
    monkeypatch.setattr(CameraAlarmController, "_overlay", types.SimpleNamespace(
        show=lambda title, detail, flash=True, pre_alarm=False, color=None: None, hide=lambda: None))
    monkeypatch.setattr(hub_module.Hub, "play_camera_alarm_test_clip", classmethod(lambda cls, camera_id, clip: None))
    monkeypatch.setattr(hub_module.Hub, "stop_camera_alarm_test_clip", classmethod(lambda cls: None))
    monkeypatch.setattr(hub_module.Hub, "start_camera_alarm_test_deterrence",
                        classmethod(lambda cls, camera_id, spotlight, siren: calls.append(("start", camera_id, spotlight, siren))))
    monkeypatch.setattr(hub_module.Hub, "stop_camera_alarm_test_deterrence", classmethod(lambda cls: calls.append(("stop",))))

    dlg = CameraCategoriesDialog(SituationsHub())
    try:
        asyncio.run(dlg.load())
        w = dlg._category_widgets["critical"]
        w["camera_spotlight"].value = True
        w["camera_siren"].value = True
        w["warning_clip"].value = ""
        dlg.test_button_clicked("critical")
        time.sleep(0.3)
        dlg.test_button_clicked("critical")                                       # Stop
        time.sleep(0.3)
        assert not any(call[0] == "start" for call in calls)

        texts = []

        def collect(control):
            if isinstance(control, ft.Text):
                texts.append(control.value)
            for attr in ("controls", "content"):
                child = getattr(control, attr, None)
                if isinstance(child, list):
                    for c in child:
                        collect(c)
                elif child is not None and not isinstance(child, str):
                    collect(child)

        for page in dlg._category_pages:
            collect(page)
        assert sum("The camera spotlight is not run during the test." in t for t in texts) == len(dlg._category_pages)
        assert sum("The camera siren is not run during the test." in t for t in texts) == len(dlg._category_pages)
        for note in CameraCategoriesDialog.ACTION_NOTES.values():
            assert texts.count(note) == len(dlg._category_pages)
        for key in ("Notify", "Volume", "Loop sound", "Flash border", "Bring to front", "Auto-switch camera",
                    "Spoken TTS", "Camera spotlight", "Camera siren"):
            assert texts.count(key) == len(dlg._category_pages)
        assert "not run" in CameraCategoriesDialog.TEST_TOOLTIP
    finally:
        CameraAlarmController.stop_test()
        monkeypatch.setattr(CameraAlarmController, "_overlay", None)



def test_flash_color_normalization_and_overlay_flashing():
    from rueckgrat_client.common.alarm_situation import AlarmSituation
    from rueckgrat_client.ui.alarm_overlay import AlarmOverlay

    assert AlarmSituation.normalize_flash_color(None) == "#EF5350"
    assert AlarmSituation.normalize_flash_color("not-a-color") == "#EF5350"
    assert AlarmSituation.normalize_flash_color("#42a5f5") == "#42A5F5"
    normalized = AlarmSituation.normalize_category_actions({"flash_overlay": True, "flash_color": "#00e5ff"})
    assert normalized["flash_color"] == "#00E5FF"

    async def run():
        page, tasks = _overlay_page()
        overlay = AlarmOverlay(on_safe=lambda: None)
        overlay.attach(page)
        overlay.show("CRITICAL alarm: Door", "person detected", flash=True, pre_alarm=False, color="#42A5F5")
        await tasks.pop()
        border, _banner = page.overlay
        seen = {border.border.top.color}
        for _ in range(6):
            await asyncio.sleep(0.25)
            seen.add(border.border.top.color)
        assert seen == {"#42A5F5", "#6642A5F5"}
        overlay.hide()
        assert page.overlay == []

    asyncio.run(run())


def test_border_color_setting_saves_and_passes_to_overlay_and_custom_chooser(monkeypatch):
    shown_colors = []
    monkeypatch.setattr(CameraAlarmController._sound, "play", lambda sound, volume=0.8, loop=False: None)
    monkeypatch.setattr(CameraAlarmController._sound, "stop", lambda: None)
    monkeypatch.setattr(CameraAlarmController._tts, "stop", lambda: None)
    monkeypatch.setattr(Notifier, "camera_alert", classmethod(lambda cls, a: None))
    monkeypatch.setattr(CameraAlarmController, "_overlay", types.SimpleNamespace(
        show=lambda title, detail, flash=True, pre_alarm=False, color=None: shown_colors.append((flash, color)),
        hide=lambda: None,
    ))

    hub = SituationsHub()
    dlg = CameraCategoriesDialog(hub)
    opened = []
    fake_page = types.SimpleNamespace(show_dialog=lambda d: opened.append(d), run_task=lambda fn, *a: None)
    monkeypatch.setattr(CameraCategoriesDialog, "page", property(lambda self: fake_page))
    try:
        asyncio.run(dlg.load())
        w = dlg._category_widgets["critical"]
        assert w["flash_color"].value == "#EF5350"

        w["flash_overlay"].value = True
        w["flash_color"].value = "#42A5F5"
        dlg._flash_color_selected("critical", None)
        assert asyncio.run(dlg.save_situation()) is True
        assert hub.saved[-1][2]["critical"]["flash_color"] == "#42A5F5"

        dlg.test_alarm("critical")
        assert shown_colors[-1] == (True, "#42A5F5")

        # Choosing "Custom ..." opens ColorChooserDialog and saves the picked colour
        w["flash_color"].value = CameraCategoriesDialog.CUSTOM_COLOR
        dlg._flash_color_selected("critical", None)
        assert len(opened) == 1
        asyncio.run(opened[0]._on_done("#12AB34"))
        assert w["flash_color"].value == "#12AB34"
        assert hub.saved[-1][2]["critical"]["flash_color"] == "#12AB34"
    finally:
        CameraAlarmController.stop_test()
        monkeypatch.setattr(CameraAlarmController, "_overlay", None)


# ---------------------------------------------------------------- the Situation selector stays above the scrolling settings
def test_the_situation_selector_sits_above_the_scroll_area_and_the_settings_of_the_situation_in_a_framed_group():
    dlg = CameraCategoriesDialog(SituationsHub())
    asyncio.run(dlg.load())
    header, divider, group = dlg._situations_page.controls
    assert header is dlg._situation_header and divider is dlg._situation_divider and group is dlg._situation_group
    assert dlg._situations_page.scroll is None
    selector = header.controls[0]
    assert isinstance(selector, ft.Row) and isinstance(selector.controls[0], ft.Dropdown)
    assert selector.controls[0].label == "Situation"
    assert [b.tooltip for b in selector.controls[1:]] == ["Add situation", "Rename situation", "Delete situation"]
    # the selector is not part of what scrolls
    assert selector not in _walk(dlg._situations_tab)
    assert not any(isinstance(c, ft.Dropdown) and c.label == "Situation" for c in _walk(dlg._situations_tab))
    # the framed group holds the scroll area with the settings of the selected situation
    assert group.content is dlg._situations_tab and dlg._situations_tab.scroll == ft.ScrollMode.AUTO
    assert group.border is not None and group.border_radius
    inside = _walk(dlg._situations_tab)
    assert any(isinstance(c, ft.TextField) and c.label == "Persistence (s)" for c in inside)
    assert dlg._category_tabs in dlg._situations_tab.controls
    assert any(isinstance(c, ft.Text) and str(c.value).startswith("Actions per category of the situation") for c in inside)
    # the Alarm settings tab shows the page with the pinned selector, the rules tab is unchanged
    pages = dlg._tabs.content.controls[1].controls
    assert pages[1].content is dlg._situations_page
    assert pages[0].content is dlg._rules_tab


def test_without_situations_the_pinned_situation_selector_is_hidden():
    hub = SituationsHub()
    hub.get_camera_alarm_situations = lambda: None
    dlg = CameraCategoriesDialog(hub)
    asyncio.run(dlg.load())
    assert dlg._situation_header.controls == []
    assert not dlg._situation_header.visible and not dlg._situation_divider.visible
    assert any(getattr(c, "value", None) == "Alarms of each category" for c in _walk(dlg._situation_group))
