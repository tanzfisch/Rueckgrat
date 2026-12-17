"""the text size setting also sizes the controls: theme.scaled() and the settings' section buttons, column and back
button follow it, smaller and bigger. no window"""
import pytest

from app.ui import SettingsPage
from rueckgrat_client.ui import theme
from rueckgrat_client.ui.settings_view import SettingsView


@pytest.fixture
def scale():
    before = theme.font_scale
    yield theme.set_font_scale
    theme.set_font_scale(before)


def settings_sizes():
    page = SettingsPage(None, None, None)
    view = page._view
    column = view.content.controls[1].controls[0]
    buttons = view._page_selector.buttons
    back = page.controls[0].content.controls[0].controls[0]
    return view.padding.left if hasattr(view.padding, "left") else view.padding, column.width, buttons[0].height, back.width


def test_scaled_follows_the_text_size_smaller_and_bigger(scale):
    scale(1.0)
    assert theme.scaled(48) == 48
    scale(0.8)
    assert theme.scaled(48) == 38
    scale(1.2)
    assert theme.scaled(48) == 58


def test_the_settings_buttons_and_back_button_follow_the_text_size(scale):
    scale(1.0)
    assert settings_sizes() == (20, 120, 48, 40)
    scale(0.8)
    assert settings_sizes() == (16, 96, 38, 32)
    scale(1.2)
    assert settings_sizes() == (24, 144, 58, 48)


def test_the_theme_icons_follow_the_text_size(scale):
    page = type("Page", (), {"fonts": None})()
    scale(0.8)
    theme.apply_theme(page, theme.DARK)
    assert page.theme.icon_theme.size == 19 and page.theme.icon_button_theme.style.icon_size == 19
    scale(1.0)
    theme.apply_theme(page, theme.DARK)
