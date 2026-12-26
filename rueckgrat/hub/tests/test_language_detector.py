"""LanguageDetector (app.common, shared by the hub's reply language and the node's tts): script detection, langid for
Latin text limited to the caller's candidates, and "" when the language cannot be told."""
import pytest

from app.common.i18n import SUPPORTED_UI_LANGUAGES
from app.common.language_detector import LanguageDetector

UI = list(SUPPORTED_UI_LANGUAGES)


@pytest.fixture
def detector():
    return LanguageDetector(UI, 0.5)


@pytest.mark.parametrize("text,expected", [
    ("नमस्ते! आप कैसे हैं?", "hi"),
    ("হ্যালো, আপনি কেমন আছেন?", "bn"),
    ("你好！你今天好吗？", "zh"),
    ("Привет, как дела?", "ru"),
])
def test_non_latin_scripts_decide_at_once(detector, text, expected):
    assert detector.detect(text) == expected
    assert detector._identifier is None     # langid is not needed for a script


@pytest.mark.parametrize("text,expected", [
    ("Hallo! Wie geht es dir heute?", "de"),
    ("Bonjour, comment ça va ?", "fr"),
    ("Hola, ¿puedes dibujar un pequeño velero?", "es"),
    ("Cześć! Jak się masz?", "pl"),
    ("Xin chào! Bạn khỏe không?", "vi"),
    ("Olá, como você está hoje?", "pt"),
    ("Please remember that my favourite tea is Earl Grey", "en"),
])
def test_latin_languages_with_clear_sentences(detector, text, expected):
    assert detector.detect(text) == expected


@pytest.mark.parametrize("text", ["ok", "hi", "Danke", "hello", "hola", "Hallo", "", "   ", "123 ???"])
def test_short_or_ambiguous_text_is_not_decided(detector, text):
    assert detector.detect(text) == ""


def test_candidates_limit_the_result():
    german_only = LanguageDetector(["de", "en"], 0.5)
    assert german_only.detect("Xin chào! Bạn khỏe không?") != "vi"
    assert LanguageDetector(["de", "fr"], 0.5).detect("Please remember that my favourite tea is Earl Grey") != "en"
    # a script whose language is not a candidate is not decided by langid either
    assert LanguageDetector(["en", "de"], 0.5).detect("नमस्ते! आप कैसे हैं?") == ""
    assert LanguageDetector(["hi", "en"], 0.5).detect("नमस्ते! आप कैसे हैं?") == "hi"


def test_threshold_is_the_callers():
    assert LanguageDetector(UI, 0.5).detect("thanks") == "en"
    assert LanguageDetector(UI, 0.99).detect("thanks") == ""


def test_langid_loads_once(detector):
    detector.detect("Hallo! Wie geht es dir heute?")
    first = detector._identifier
    detector.detect("Bonjour, comment ça va ?")
    assert first is not None and detector._identifier is first
