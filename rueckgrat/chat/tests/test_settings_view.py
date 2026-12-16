"""#286 chat's settings page must not have a view attribute: the navigator shows a page's view as its ft.View. after a
mode change the settings are opened again on Appearance (on_enter with the tab). no window"""
import flet as ft

from app.ui.settings_page import SettingsPage
from app.utils import RueckgratConfig
from rueckgrat_client.ui.settings_view import SettingsView
from rueckgrat_client.utils.hub import Hub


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
