"""#233 unit tests for Chat UI language config, auto-saving Preferences selector, and translated tool labels."""
import pytest

from app.ui.settings_page import ChatPreferencesSettingsPage, SettingsPage
from app.ui.widgets.header import Header
from app.utils import Capabilities, RueckgratConfig
from rueckgrat_client.common.i18n import DEFAULT_LANGUAGE, SUPPORTED_UI_LANGUAGES, I18n, get_language, set_language
from rueckgrat_client.utils.hub import Hub


@pytest.fixture(autouse=True)
def reset_language():
    set_language(DEFAULT_LANGUAGE)
    yield
    set_language(DEFAULT_LANGUAGE)


def test_chat_config_persists_ui_language(tmp_path, monkeypatch):
    monkeypatch.setenv("FLET_APP_STORAGE_DATA", str(tmp_path))
    cfg = RueckgratConfig()
    assert cfg.ui_language == "auto"
    cfg.ui_language = "vi"
    assert RueckgratConfig().ui_language == "vi"


def test_chat_preferences_language_selector_auto_saves_and_rebuilds(tmp_path, monkeypatch):
    monkeypatch.setenv("FLET_APP_STORAGE_DATA", str(tmp_path))
    cfg = RueckgratConfig()
    Hub.init(cfg)
    monkeypatch.setattr(Hub, "access_token", "token")
    monkeypatch.setattr(Hub, "get_user_name", classmethod(lambda cls: "martin"))
    monkeypatch.setattr(Hub, "get_user_data", classmethod(lambda cls: {"profile": {"name": "Martin"}}))
    monkeypatch.setattr(Hub, "get_email", classmethod(lambda cls: "martin@example.org"))
    monkeypatch.setattr(Hub, "get_timezone", classmethod(lambda cls: "Pacific/Auckland"))
    monkeypatch.setattr(Hub, "get_location", classmethod(lambda cls: {"location": "", "source": "none", "device_location": ""}))
    monkeypatch.setattr(Hub, "get_predefined_voices", classmethod(lambda cls: []))
    monkeypatch.setattr(Hub, "get_tts_voice", classmethod(lambda cls: ""))
    monkeypatch.setattr(Hub, "get_file_share", classmethod(lambda cls: None))

    rebuilt = []
    prefs = ChatPreferencesSettingsPage(on_language_changed=lambda tab="Preferences": rebuilt.append(tab))
    option_keys = [opt.key for opt in prefs.language_edit.options]
    assert option_keys[0] == "auto"
    assert option_keys[1:] == list(SUPPORTED_UI_LANGUAGES)

    prefs.language_edit.value = "pl"
    prefs._on_language_selected()
    assert RueckgratConfig().ui_language == "pl"
    assert get_language() == "pl"
    assert not prefs.has_unsaved_changes()
    assert rebuilt == ["Preferences"]

    # SettingsPage keeps internal keys while translating UI controls
    page = SettingsPage(lambda *a, **k: None)
    assert "Preferences" in page.pages
    assert page.pages["Account"].save_button.content == "Zapisz"


def test_header_offered_tools_translates_dynamically(monkeypatch):
    monkeypatch.setattr(Capabilities, "has", classmethod(lambda cls, *needs: True))
    monkeypatch.setattr(Hub, "camera_access", classmethod(lambda cls: True))

    set_language("en")
    en_labels = {route: label for route, _, label in Header.offered_tools()}
    assert en_labels["translate"] == "translate"
    assert en_labels["cameras"] == "cameras"

    set_language("de")
    de_labels = {route: label for route, _, label in Header.offered_tools()}
    assert de_labels["translate"] == "Übersetzen"
    assert de_labels["cameras"] == "Kameras"


def test_bundled_indic_fonts_exist_and_are_registered():
    from pathlib import Path
    from types import SimpleNamespace
    from rueckgrat_client.ui import theme

    for font_name, font_path in (
        (theme.DEVANAGARI_FONT, theme.DEVANAGARI_FONT_FILE),
        (theme.BENGALI_FONT, theme.BENGALI_FONT_FILE),
    ):
        path = Path(font_path)
        assert path.is_file(), f"Missing bundled font: {path}"
        data = path.read_bytes()
        assert len(data) > 50_000, f"Bundled font too small: {path}"
        assert data[:4] in (bytes([0, 1, 0, 0]), b"OTTO", b"true"), f"Invalid TTF header in {path}"
        assert font_name in theme.SCRIPT_FALLBACK
        assert font_name in theme.EMOJI_FALLBACK

    page = SimpleNamespace(fonts=None, theme_mode=None, bgcolor=None, theme=None, dark_theme=None)
    theme.apply_theme(page)
    assert page.fonts[theme.DEVANAGARI_FONT] == theme.DEVANAGARI_FONT_FILE
    assert page.fonts[theme.BENGALI_FONT] == theme.BENGALI_FONT_FILE
    assert page.theme.text_theme.body_medium.font_family_fallback == theme.SCRIPT_FALLBACK


EXPECTED_FLAGS = {
    "en": "🇬🇧", "de": "🇩🇪", "vi": "🇻🇳", "pl": "🇵🇱", "zh": "🇨🇳", "hi": "🇮🇳",
    "es": "🇪🇸", "fr": "🇫🇷", "bn": "🇧🇩", "pt": "🇵🇹", "ru": "🇷🇺",
}


def test_chat_language_picker_shows_a_flag_for_every_language(tmp_path, monkeypatch):
    monkeypatch.setenv("FLET_APP_STORAGE_DATA", str(tmp_path))
    cfg = RueckgratConfig()
    Hub.init(cfg)
    monkeypatch.setattr(Hub, "get_timezone", classmethod(lambda cls: "Pacific/Auckland"))
    assert set(EXPECTED_FLAGS) == set(SUPPORTED_UI_LANGUAGES)
    for code in SUPPORTED_UI_LANGUAGES:
        assert I18n.flag(code) == EXPECTED_FLAGS[code]
    prefs = ChatPreferencesSettingsPage()
    texts = {opt.key: opt.text for opt in prefs.language_edit.options}
    for code in SUPPORTED_UI_LANGUAGES:
        assert texts[code] == f"{EXPECTED_FLAGS[code]} {I18n.native_name(code)}"
    assert not texts["auto"].startswith(tuple(EXPECTED_FLAGS.values()))
    # the flags come from the bundled flag font (Windows' emoji font has none)
    from rueckgrat_client.ui import theme
    assert theme.FLAG_FONT in prefs.language_edit.text_style.font_family_fallback
