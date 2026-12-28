"""#233 unit tests for shared I18n, all 11 locale catalogs, and Surveillance auto-saving UI language selector."""
import json
import re
from pathlib import Path

import pytest

from app.surveillance_config import SurveillanceConfig
from app.ui import SettingsPage
from rueckgrat_client.common.i18n import (
    AUTO_LANGUAGE,
    DEFAULT_LANGUAGE,
    SUPPORTED_UI_LANGUAGES,
    I18n,
    detect_system_language,
    get_configured_language,
    get_language,
    set_language,
    supported_languages,
    t,
)
from rueckgrat_client.utils.hub import Hub

LOCALES_DIR = Path(__file__).resolve().parents[2] / "client_common" / "rueckgrat_client" / "common" / "locales"
PLACEHOLDER_RE = re.compile(r"\{([a-zA-Z0-9_]+)\}")


@pytest.fixture(autouse=True)
def reset_language():
    set_language(DEFAULT_LANGUAGE)
    yield
    set_language(DEFAULT_LANGUAGE)


def _placeholders(text: str) -> list[str]:
    return sorted(PLACEHOLDER_RE.findall(text))


def test_all_11_locale_files_valid_with_full_parity_and_placeholders():
    en_path = LOCALES_DIR / "en.json"
    assert en_path.is_file(), f"Missing {en_path}"
    en_catalog = json.loads(en_path.read_text(encoding="utf-8"))
    assert isinstance(en_catalog, dict) and len(en_catalog) > 100
    en_keys = set(en_catalog.keys())

    assert len(SUPPORTED_UI_LANGUAGES) == 11
    for code in SUPPORTED_UI_LANGUAGES:
        path = LOCALES_DIR / f"{code}.json"
        assert path.is_file(), f"Missing locale file: {path}"
        catalog = json.loads(path.read_text(encoding="utf-8"))
        assert isinstance(catalog, dict)
        assert set(catalog.keys()) == en_keys, f"Key mismatch in {code}.json"
        for key, value in catalog.items():
            assert isinstance(value, str) and value.strip(), f"Empty value in {code}.json for {key}"
            assert _placeholders(value) == _placeholders(en_catalog[key]), (
                f"Placeholder mismatch in {code}.json for {key}: {value!r} vs {en_catalog[key]!r}"
            )


def test_supported_languages_returns_native_names():
    langs = supported_languages()
    codes = [code for code, _ in langs]
    names = dict(langs)
    assert codes == list(SUPPORTED_UI_LANGUAGES)
    assert names["en"] == "English"
    assert names["de"] == "Deutsch"
    assert names["vi"] == "Tiếng Việt"
    assert names["pl"] == "Polski"
    assert names["zh"] == "中文"
    assert names["hi"] == "हिन्दी"
    assert names["es"] == "Español"
    assert names["fr"] == "Français"
    assert names["bn"] == "বাংলা"
    assert names["pt"] == "Português"
    assert names["ru"] == "Русский"


def test_fallback_to_english_and_unknown_key(tmp_path):
    (tmp_path / "en.json").write_text(json.dumps({
        "greeting": "Hello {name}",
        "only_en": "English only",
    }), encoding="utf-8")
    (tmp_path / "de.json").write_text(json.dumps({
        "greeting": "Hallo {name}",
    }), encoding="utf-8")

    i18n = I18n(locales_dir=tmp_path, language="de")
    assert i18n.get_language() == "de"
    assert i18n.translate("greeting", name="Martin") == "Hallo Martin"
    # missing key in de -> falls back to en
    assert i18n.translate("only_en") == "English only"
    # missing key in both -> returns key itself
    assert i18n.translate("no.such.key") == "no.such.key"
    # missing placeholder does not crash
    assert i18n.translate("greeting", other="x") == "Hallo {name}"


def test_detect_system_language_and_auto_mode(monkeypatch):
    for var in ("LC_ALL", "LC_MESSAGES", "LANG", "LANGUAGE"):
        monkeypatch.delenv(var, raising=False)

    monkeypatch.setenv("LANG", "de_DE.UTF-8")
    assert detect_system_language() == "de"
    assert set_language(AUTO_LANGUAGE) == "de"
    assert get_configured_language() == AUTO_LANGUAGE
    assert get_language() == "de"
    assert t("common.save") == "Speichern"

    monkeypatch.setenv("LC_ALL", "zh_CN.UTF-8")
    assert detect_system_language() == "zh"

    monkeypatch.setenv("LC_ALL", "pt_BR.UTF-8")
    assert detect_system_language() == "pt"

    monkeypatch.setenv("LC_ALL", "C")
    monkeypatch.setenv("LANG", "xx_YY.UTF-8")
    monkeypatch.setattr("rueckgrat_client.common.i18n.locale.getlocale", lambda: (None, None))
    assert detect_system_language() == "en"


def test_surveillance_language_selector_auto_saves_and_rebuilds(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    config = SurveillanceConfig()
    assert config.ui_language == "auto"

    Hub.init(config)
    monkeypatch.setattr(Hub, "get_email", classmethod(lambda cls: "ann@example.org"))
    monkeypatch.setattr(Hub, "get_user_name", classmethod(lambda cls: "ann"))
    monkeypatch.setattr(Hub, "get_timezone", classmethod(lambda cls: "Pacific/Auckland"))
    monkeypatch.setattr(Hub, "access_token", "token")

    rebuilt_tabs = []
    settings = SettingsPage(lambda: None, lambda: None, lambda tab="Appearance": rebuilt_tabs.append(tab))
    prefs = settings.pages["Preferences"]

    option_keys = [opt.key for opt in prefs.language_edit.options]
    assert option_keys[0] == "auto"
    assert option_keys[1:] == list(SUPPORTED_UI_LANGUAGES)

    # Selecting a language saves immediately with no Save button and no unsaved-changes flag
    prefs.language_edit.value = "de"
    prefs._on_language_selected()
    assert SurveillanceConfig().ui_language == "de"
    assert get_language() == "de"
    assert not prefs.has_unsaved_changes()
    assert rebuilt_tabs == ["Preferences"]

    # Rebuilt SettingsPage renders German labels while preserving internal tab keys
    rebuilt = SettingsPage(lambda: None, lambda: None, lambda tab="Appearance": None, tab="Preferences")
    assert list(rebuilt.pages.keys()) == ["Account", "Preferences", "Network", "Appearance", "Credits", "Licenses"]
    assert rebuilt.pages["Account"].save_button.content == "Speichern"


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


def test_surveillance_language_picker_shows_a_flag_for_every_language(tmp_path, monkeypatch):
    from rueckgrat_client.common.i18n import I18n
    from rueckgrat_client.ui import theme
    from rueckgrat_client.ui.preferences_settings_page import PreferencesSettingsPage
    from rueckgrat_client.utils.hub import Hub

    monkeypatch.setattr(Hub, "get_timezone", classmethod(lambda cls: "Pacific/Auckland"))
    assert set(EXPECTED_FLAGS) == set(SUPPORTED_UI_LANGUAGES)
    for code in SUPPORTED_UI_LANGUAGES:
        assert I18n.flag(code) == EXPECTED_FLAGS[code]
    prefs = PreferencesSettingsPage(SurveillanceConfig())
    texts = {opt.key: opt.text for opt in prefs.language_edit.options}
    for code in SUPPORTED_UI_LANGUAGES:
        assert texts[code] == f"{EXPECTED_FLAGS[code]} {I18n.native_name(code)}"
    assert theme.FLAG_FONT in prefs.language_edit.text_style.font_family_fallback


def test_bundled_catalogs_load_from_a_zip_like_the_android_apk(tmp_path):
    """flet build apk packs rueckgrat_client into assets/sitepackages.zip, where Path(__file__) is not a real file"""
    import shutil
    import subprocess
    import sys
    import zipfile

    package_root = Path(__file__).resolve().parents[2] / "client_common"
    staging = tmp_path / "src"
    shutil.copytree(package_root / "rueckgrat_client", staging / "rueckgrat_client",
                    ignore=shutil.ignore_patterns("__pycache__"))
    zip_path = tmp_path / "sitepackages.zip"
    shutil.make_archive(str(tmp_path / "sitepackages"), "zip", staging)
    with zipfile.ZipFile(zip_path) as archive:
        assert "rueckgrat_client/common/locales/en.json" in archive.namelist()

    script = (
        "import sys\n"
        "sys.path.insert(0, sys.argv[1])\n"
        "import rueckgrat_client.common.i18n as i18n\n"
        "assert isinstance(i18n.__loader__, __import__('zipimport').zipimporter), i18n.__file__\n"
        "de = i18n.I18n(language='de')\n"
        "assert de.translate('auth.login') == 'Anmelden', de.translate('auth.login')\n"
        "assert de.translate('auth.sign_up') == 'Registrieren', de.translate('auth.sign_up')\n"
        "vi = i18n.I18n(language='vi')\n"
        "assert vi.translate('auth.change_user') == 'Đổi người dùng', vi.translate('auth.change_user')\n"
        "assert vi.translate('common.save') != 'common.save'\n"
        "en = i18n.I18n(language='en')\n"
        "assert en.translate('auth.login') == 'Login'\n"
        "print('zip ok')\n"
    )
    result = subprocess.run([sys.executable, "-I", "-c", script, str(zip_path)], capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stderr
    assert "zip ok" in result.stdout
