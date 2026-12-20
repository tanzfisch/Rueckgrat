"""#286 the surveillance app's settings, chat's sections shared in rueckgrat_client: Account, Preferences, Network,
Appearance, Credits and Licenses, opened with the settings button that replaced the log out one. no window, the hub is a
stand-in"""
import asyncio

import flet as ft
import pytest

from app.main import SurveillanceApp
from app.surveillance_config import SurveillanceConfig
from app.ui import CamerasPage, LoginView, SettingsPage
from rueckgrat_client.ui import theme
from rueckgrat_client.ui.account_settings_page import AccountSettingsPage
from rueckgrat_client.ui.appearance_settings_page import AppearanceSettingsPage
from rueckgrat_client.ui.doc_settings_page import DocSettingsPage
from rueckgrat_client.ui.network_settings_page import NetworkSettingsPage
from rueckgrat_client.ui.preferences_settings_page import PreferencesSettingsPage
from rueckgrat_client.ui.settings_view import SettingsView
from rueckgrat_client.utils.hub import Hub


class FakePage:
    def __init__(self):
        self.controls, self.title, self.padding, self.tasks, self.dialogs = [], "", 0, [], []
        self.theme_mode = None
        self.bgcolor = None
        self.theme = None
        self.dark_theme = None
        self.fonts = None

    def run_task(self, handler, *args):
        self.tasks.append((handler, args))

    def show_dialog(self, dialog):
        self.dialogs.append(dialog)

    def pop_dialog(self):
        if self.dialogs:
            self.dialogs.pop()

    def update(self):
        pass


@pytest.fixture
def config(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    return SurveillanceConfig()


@pytest.fixture
def hub(monkeypatch, config):
    Hub.init(config)     # its trust of the hub's certificate
    monkeypatch.setattr(Hub, "get_email", classmethod(lambda cls: "ann@example.org"))
    monkeypatch.setattr(Hub, "get_user_name", classmethod(lambda cls: "ann"))
    monkeypatch.setattr(Hub, "get_timezone", classmethod(lambda cls: "Pacific/Auckland"))
    monkeypatch.setattr(Hub, "access_token", "token")
    monkeypatch.setattr(Hub, "has_stored_session", classmethod(lambda cls: False))


def icons(control) -> list:
    found = [control.icon] if isinstance(control, ft.IconButton) else []
    for child in getattr(control, "controls", None) or []:
        found += icons(child)
    if isinstance(getattr(control, "content", None), ft.Control):
        found += icons(control.content)
    return found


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


def test_the_settings_file_keeps_the_updates_theme_and_text_size(config):
    assert config.auto_update is True and config.theme == "dark" and config.font_scale == 1.0
    config.auto_update, config.theme, config.font_scale = False, "light", 1.2
    again = SurveillanceConfig()
    assert again.auto_update is False and again.theme == "light" and again.font_scale == 1.2
    config.font_scale = -1
    assert SurveillanceConfig().font_scale == 1.0


def test_the_cameras_have_the_settings_button_instead_of_log_out(monkeypatch):
    opened = []
    cameras = CamerasPage(on_settings=lambda: opened.append(True))
    bar = cameras.content.controls[0]
    assert ft.Icons.SETTINGS in icons(bar) and ft.Icons.LOGOUT not in icons(bar)
    bar.controls[-1].on_click(None)
    assert opened == [True]
    assert ft.Icons.LOGOUT in icons(CamerasPage(lambda: None).content.controls[0])     # a log out stays possible


def test_the_settings_page_has_chats_sections(config, hub):
    page = SettingsPage(lambda: None, lambda: None, lambda: None)
    view = page.controls[0]
    assert isinstance(view, SettingsView)
    assert list(view.pages()) == ["Account", "Preferences", "Network", "Appearance", "Credits", "Licenses"]
    kinds = [AccountSettingsPage, PreferencesSettingsPage, NetworkSettingsPage, AppearanceSettingsPage,
             DocSettingsPage, DocSettingsPage]
    assert [type(p) for p in view.pages().values()] == kinds
    assert view.pages()["Account"].email_edit.value == "ann@example.org"
    assert view.pages()["Preferences"].timezone_edit.value == "Pacific/Auckland"


def test_each_editable_surveillance_settings_page_has_a_single_save_button(config, hub):
    settings = SettingsPage(lambda: None, lambda: None, lambda: None)
    for tab in ("Account", "Preferences", "Network", "Appearance"):
        labels = button_labels(settings.pages[tab])
        save_like = [l for l in labels if "save" in l.lower() or "change password" in l.lower()]
        assert save_like == ["Save"], f"{tab} had unexpected save buttons: {labels}"
    assert "logout" in button_labels(settings.pages["Account"])


def test_the_updates_switch_writes_the_surveillance_settings_file_on_save(config, hub):
    preferences = PreferencesSettingsPage(SurveillanceConfig())
    assert preferences.auto_update_switch.value is True
    preferences.auto_update_switch.value = False
    assert preferences.has_unsaved_changes() is True
    assert SurveillanceConfig().auto_update is True
    assert preferences.save() is True
    assert preferences.has_unsaved_changes() is False
    assert SurveillanceConfig().auto_update is False
    assert "auto_update = false" in config.config_path.read_text()


def test_the_appearance_is_stored_in_the_surveillance_settings_file_on_save(config, hub):
    changed = []
    appearance = AppearanceSettingsPage(SurveillanceConfig(), lambda: changed.append(True))
    monkeypatch_page = FakePage()
    monkeypatch = pytest.MonkeyPatch()
    monkeypatch.setattr(AppearanceSettingsPage, "page", property(lambda self: monkeypatch_page))
    try:
        appearance.dark_switch.value = False
        appearance.font_scale_edit.value = "0.8"
        assert appearance.has_unsaved_changes() is True
        assert SurveillanceConfig().theme == "dark"
        assert appearance.save() is True
        assert appearance.has_unsaved_changes() is False
    finally:
        monkeypatch.undo()
        theme.set_mode(theme.DEFAULT_MODE)
        theme.set_font_scale(1.0)
    again = SurveillanceConfig()
    assert again.theme == "light" and again.font_scale == 0.8 and changed == [True]


def test_unsaved_changes_warning_on_tab_switch_and_back_in_surveillance(config, hub, monkeypatch):
    left = []
    mode_tabs = []
    settings = SettingsPage(lambda: left.append(True), lambda: None, lambda tab="Appearance": mode_tabs.append(tab))
    view = settings._view
    fake_page = FakePage()
    monkeypatch.setattr(SettingsView, "page", property(lambda self: fake_page))
    monkeypatch.setattr(AppearanceSettingsPage, "page", property(lambda self: fake_page))

    # clean back leaves immediately with no dialog
    settings._back_clicked()
    assert fake_page.dialogs == []
    assert left == [True]

    # dirty Preferences -> switching tab warns; Discard resets and switches
    view._page_changed("Preferences")
    prefs = settings.pages["Preferences"]
    prefs.auto_update_switch.value = False
    view._page_changed("Appearance")
    assert view.current_tab() == "Preferences"
    assert len(fake_page.dialogs) == 1
    dialog_action(fake_page.dialogs[-1], "Discard").on_click(None)
    assert view.current_tab() == "Appearance"
    assert prefs.auto_update_switch.value is True
    assert SurveillanceConfig().auto_update is True

    # dirty Appearance -> Save on tab switch passes target tab to on_mode_changed
    try:
        appearance = settings.pages["Appearance"]
        appearance.dark_switch.value = False
        view._page_changed("Network")
        assert len(fake_page.dialogs) == 1
        dialog_action(fake_page.dialogs[-1], "Save").on_click(None)
        assert SurveillanceConfig().theme == "light"
        assert mode_tabs == ["Network"]

        # dirty Appearance -> Back -> Save saves without reopening Settings
        view._page_changed("Appearance")
        appearance.font_scale_edit.value = "1.2"
        settings._back_clicked()
        assert len(fake_page.dialogs) == 1
        dialog_action(fake_page.dialogs[-1], "Save").on_click(None)
        assert SurveillanceConfig().font_scale == 1.2
        assert mode_tabs == ["Network"]
        assert left == [True, True]
    finally:
        theme.set_mode(theme.DEFAULT_MODE)
        theme.set_font_scale(1.0)


def test_the_settings_button_opens_the_settings_and_back_returns_to_the_cameras(config, hub):
    app = SurveillanceApp(FakePage(), config)
    app._open_settings()
    assert isinstance(app._page.controls[0], SettingsPage)
    asyncio.run(app._close_settings())
    assert isinstance(app._page.controls[0], CamerasPage)


def test_back_from_the_settings_after_switching_to_another_hub_shows_the_login(config, hub, monkeypatch):
    monkeypatch.setattr(Hub, "access_token", "")
    app = SurveillanceApp(FakePage(), config)
    app._open_settings()
    asyncio.run(app._close_settings())
    assert isinstance(app._page.controls[0], LoginView)


def test_the_credits_and_licenses_are_found(config):
    for name in ("CREDITS.md", "THIRD_PARTY_LICENSES.md"):
        doc = DocSettingsPage(name)
        assert isinstance(doc.controls[0], ft.Markdown), name


def test_the_settings_reopen_on_appearance_after_a_mode_change_before_they_are_on_the_page(config, hub):
    """switching dark mode rebuilds the settings on Appearance while they are not added to the page yet"""
    app = SurveillanceApp(FakePage(), config)
    app._mode_changed()
    settings = app._page.controls[0]
    assert isinstance(settings, SettingsPage)
    assert settings._view._content_slot.content is settings.pages["Appearance"]
