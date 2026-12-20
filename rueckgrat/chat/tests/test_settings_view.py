"""#286 chat's settings page must not have a view attribute: the navigator shows a page's view as its ft.View. after a
mode change the settings are opened again on Appearance (on_enter with the tab). also verifies single Save button per
settings page and unsaved-changes warnings when switching tabs or leaving settings. no window"""
import flet as ft
import pytest

from app.ui.settings_page import SettingsPage
from app.utils import RueckgratConfig
from rueckgrat_client.ui import theme
from rueckgrat_client.ui.settings_view import SettingsView
from rueckgrat_client.utils.hub import Hub


class FakeDialogPage:
    def __init__(self):
        self.dialogs = []
        self.tasks = []
        self.theme_mode = None
        self.bgcolor = None
        self.theme = None
        self.dark_theme = None
        self.fonts = None

    def show_dialog(self, dialog):
        self.dialogs.append(dialog)

    def pop_dialog(self):
        if self.dialogs:
            self.dialogs.pop()

    def run_task(self, handler, *args):
        self.tasks.append((handler, args))

    def update(self):
        pass


def button_labels(control) -> list[str]:
    found = []
    if isinstance(control, ft.Button):
        label = getattr(control, "content", None)
        if isinstance(label, str):
            found.append(label)
    for child in getattr(control, "controls", None) or []:
        found.extend(button_labels(child))
    content = getattr(control, "content", None)
    if isinstance(content, ft.Control):
        found.extend(button_labels(content))
    return found


def dialog_action(dialog, label: str):
    return next(btn for btn in dialog.actions if getattr(btn, "content", None) == label)


@pytest.fixture
def logged_in_chat(monkeypatch, tmp_path):
    monkeypatch.setenv("FLET_APP_STORAGE_DATA", str(tmp_path))
    config = RueckgratConfig()
    Hub.init(config)
    state = {
        "email": "martin@example.org",
        "timezone": "Pacific/Auckland",
        "location": {"location": "Palmerston North, New Zealand", "source": "device", "device_location": "Palmerston North, New Zealand"},
        "tts_voice": "",
        "password_changes": [],
        "cleared_timezone": 0,
    }
    monkeypatch.setattr(Hub, "access_token", "token")
    monkeypatch.setattr(Hub, "get_user_name", classmethod(lambda cls: "martin"))
    monkeypatch.setattr(Hub, "get_user_data", classmethod(lambda cls: {"profile": {"name": "Martin"}}))
    monkeypatch.setattr(Hub, "get_email", classmethod(lambda cls: state["email"]))
    monkeypatch.setattr(Hub, "set_email", classmethod(lambda cls, email: state.__setitem__("email", email) or None))
    monkeypatch.setattr(
        Hub,
        "change_password",
        classmethod(lambda cls, cur, new: state["password_changes"].append((cur, new)) or None),
    )
    monkeypatch.setattr(Hub, "get_timezone", classmethod(lambda cls: state["timezone"]))
    monkeypatch.setattr(Hub, "set_timezone", classmethod(lambda cls, tz: state.__setitem__("timezone", tz) or None))

    def fake_clear_tz(cls):
        state["cleared_timezone"] += 1
        state["timezone"] = "UTC"
        return None

    monkeypatch.setattr(Hub, "clear_timezone", classmethod(fake_clear_tz))
    monkeypatch.setattr(Hub, "get_location", classmethod(lambda cls: dict(state["location"])))

    def fake_set_location(cls, val):
        if val:
            state["location"]["location"] = val
            state["location"]["source"] = "setting"
        else:
            state["location"]["location"] = state["location"]["device_location"]
            state["location"]["source"] = "device"
        return None

    monkeypatch.setattr(Hub, "set_location", classmethod(fake_set_location))
    monkeypatch.setattr(Hub, "get_predefined_voices", classmethod(lambda cls: [{"id": "v1", "name": "Ava", "voice_id": "uuid-v1"}]))
    monkeypatch.setattr(Hub, "get_tts_voice", classmethod(lambda cls: state["tts_voice"]))
    monkeypatch.setattr(Hub, "voice_of", classmethod(lambda cls, sel: "uuid-v1" if sel else ""))
    monkeypatch.setattr(Hub, "set_tts_voice", classmethod(lambda cls, vid: state.__setitem__("tts_voice", vid) or None))
    monkeypatch.setattr(Hub, "get_file_share", classmethod(lambda cls: None))
    return config, state


def test_the_settings_page_leaves_the_view_to_the_navigator(monkeypatch, tmp_path):
    monkeypatch.setenv("FLET_APP_STORAGE_DATA", str(tmp_path))
    Hub.init(RueckgratConfig())
    monkeypatch.setattr(Hub, "access_token", "")
    page = SettingsPage(lambda *a, **k: None)
    assert getattr(page, "view", None) is None
    assert isinstance(page.controls[0], SettingsView)


def test_the_settings_view_shows_its_first_tab_before_it_is_on_the_page():
    pages = {"Account": ft.Text("account"), "Appearance": ft.Text("appearance")}
    view = SettingsView(ft.Text("header"), pages, "Appearance")
    assert view._content_slot.content is pages["Appearance"]


def test_each_editable_chat_settings_page_has_a_single_save_button(logged_in_chat):
    settings = SettingsPage(lambda *a, **k: None)
    for tab in ("Account", "Preferences", "Network", "Appearance"):
        labels = button_labels(settings.pages[tab])
        save_like = [l for l in labels if "save" in l.lower() or "change password" in l.lower()]
        assert save_like == ["Save"], f"{tab} had unexpected save buttons: {labels}"
    # Logout remains a separate action button on Account
    assert "logout" in button_labels(settings.pages["Account"])


def test_account_settings_saves_email_and_password_together_and_validates(logged_in_chat):
    _, state = logged_in_chat
    settings = SettingsPage(lambda *a, **k: None)
    account = settings.pages["Account"]

    assert account.has_unsaved_changes() is False

    # mismatched passwords fail validation before saving email
    account.email_edit.value = "new@example.org"
    account.current_pass_edit.value = "old-pass"
    account.new_pass_edit.value = "new-pass"
    account.confirm_pass_edit.value = "different"
    assert account.has_unsaved_changes() is True
    assert account.save() is False
    assert state["email"] == "martin@example.org"
    assert state["password_changes"] == []

    # fixing confirmation saves both email and password in one Save
    account.confirm_pass_edit.value = "new-pass"
    assert account.save() is True
    assert state["email"] == "new@example.org"
    assert state["password_changes"] == [("old-pass", "new-pass")]
    assert account.current_pass_edit.value == ""
    assert account.new_pass_edit.value == ""
    assert account.confirm_pass_edit.value == ""
    assert account.has_unsaved_changes() is False


def test_chat_preferences_saves_all_changed_sections_in_one_click(logged_in_chat):
    _, state = logged_in_chat
    settings = SettingsPage(lambda *a, **k: None)
    prefs = settings.pages["Preferences"]

    assert prefs.has_unsaved_changes() is False
    prefs.timezone_edit.value = "Europe/Berlin"
    prefs._location._location_edit.value = "Wellington, New Zealand"
    prefs._tts_voice.selector.voice_select.value = "v1"
    prefs.enter_sends_switch.value = True
    prefs.software_video_switch.value = True
    prefs.auto_update_switch.value = False
    assert prefs.has_unsaved_changes() is True

    # nothing written until Save
    assert state["timezone"] == "Pacific/Auckland"
    assert state["location"]["source"] == "device"
    assert state["tts_voice"] == ""
    assert RueckgratConfig().enter_sends is False
    assert RueckgratConfig().software_video_rendering is False
    assert RueckgratConfig().auto_update is True

    assert prefs.save() is True
    assert prefs.has_unsaved_changes() is False
    assert state["timezone"] == "Europe/Berlin"
    assert state["location"]["location"] == "Wellington, New Zealand"
    assert state["location"]["source"] == "setting"
    assert state["tts_voice"] == "uuid-v1"
    reloaded = RueckgratConfig()
    assert reloaded.enter_sends is True
    assert reloaded.software_video_rendering is True
    assert reloaded.auto_update is False


def test_unsaved_changes_warning_on_tab_switch_and_back_in_chat(logged_in_chat, monkeypatch):
    _, state = logged_in_chat
    nav_calls = []

    class FakeNav:
        def __call__(self, route, **kwargs):
            nav_calls.append((route, kwargs))

        def back(self):
            nav_calls.append(("back", {}))
            return True

    settings = SettingsPage(FakeNav())
    view = settings._settings_view
    fake_page = FakeDialogPage()
    monkeypatch.setattr(SettingsView, "page", property(lambda self: fake_page))

    # clean tab switch: no dialog
    view._page_changed("Account")
    assert view.current_tab() == "Account"
    assert fake_page.dialogs == []

    # dirty tab switch -> Cancel stays on Account and keeps edits
    account = settings.pages["Account"]
    account.email_edit.value = "unsaved@example.org"
    view._page_changed("Preferences")
    assert view.current_tab() == "Account"
    assert len(fake_page.dialogs) == 1
    dialog_action(fake_page.dialogs[-1], "Cancel").on_click(None)
    assert fake_page.dialogs == []
    assert view.current_tab() == "Account"
    assert account.email_edit.value == "unsaved@example.org"

    # dirty tab switch -> Discard resets edits and switches tab
    view._page_changed("Preferences")
    assert len(fake_page.dialogs) == 1
    dialog_action(fake_page.dialogs[-1], "Discard").on_click(None)
    assert fake_page.dialogs == []
    assert view.current_tab() == "Preferences"
    assert account.email_edit.value == "martin@example.org"
    assert state["email"] == "martin@example.org"

    # dirty tab switch -> Save saves edits and switches tab
    prefs = settings.pages["Preferences"]
    prefs.timezone_edit.value = "UTC"
    view._page_changed("Network")
    assert len(fake_page.dialogs) == 1
    dialog_action(fake_page.dialogs[-1], "Save").on_click(None)
    assert fake_page.dialogs == []
    assert view.current_tab() == "Network"
    assert state["timezone"] == "UTC"

    # clean Back leaves immediately with no dialog
    settings._on_back_clicked()
    assert fake_page.dialogs == []
    assert nav_calls == [("back", {})]

    # dirty Back warns -> Cancel stays, Save saves and leaves
    network = settings.pages["Network"]
    network.host_input.value = "hub.local"
    settings._on_back_clicked()
    assert len(fake_page.dialogs) == 1
    assert len(nav_calls) == 1
    dialog_action(fake_page.dialogs[-1], "Cancel").on_click(None)
    assert len(nav_calls) == 1
    assert RueckgratConfig().host != "hub.local"

    settings._on_back_clicked()
    assert len(fake_page.dialogs) == 1
    dialog_action(fake_page.dialogs[-1], "Save").on_click(None)
    assert fake_page.dialogs == []
    assert RueckgratConfig().host == "hub.local"
    assert len(nav_calls) == 2
