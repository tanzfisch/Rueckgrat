"""#295 the translator remembers the languages last chosen. no window"""
import pytest

from app.utils.config import RueckgratConfig


@pytest.fixture
def config(tmp_path, monkeypatch):
    monkeypatch.setenv("FLET_APP_STORAGE_DATA", str(tmp_path))
    return RueckgratConfig()


def test_the_translator_starts_with_english_and_german(config):
    assert config.translate_languages == ("en", "de")


def test_the_languages_last_chosen_are_read_again_after_a_restart(config):
    config.translate_languages = ("fr", "ja")
    assert RueckgratConfig().translate_languages == ("fr", "ja")


def test_an_unknown_or_missing_language_is_its_default(config):
    config.translate_languages = ("xx", "")
    assert RueckgratConfig().translate_languages == ("en", "de")
