"""TextToSpeech._detect_language uses the shared LanguageDetector limited to the multilingual model's languages and
falls back to DEFAULT_LANGUAGE when the language cannot be told, as before."""
import pytest

tts = pytest.importorskip("app.utils.tts")


@pytest.fixture
def speech():
    obj = tts.TextToSpeech.__new__(tts.TextToSpeech)
    obj._language_detector = None
    return obj


@pytest.mark.parametrize("text,expected", [
    ("Hallo! Wie geht es dir heute?", "de"),
    ("Bonjour, comment ça va ?", "fr"),
    ("Привет, как дела?", "ru"),
    ("你好！你今天好吗？", "zh"),
    ("こんにちは、元気ですか", "ja"),
    ("안녕하세요", "ko"),
])
def test_detects_supported_languages(speech, text, expected):
    assert speech._detect_language(text) == expected


@pytest.mark.parametrize("text", ["ok", "hi", "Danke", ""])
def test_unsure_text_uses_default_language(speech, text):
    assert speech._detect_language(text) == tts.DEFAULT_LANGUAGE


def test_language_outside_the_tts_languages_uses_default(speech):
    # Bengali script, but the multilingual model has no Bengali voice
    assert "bn" not in tts.MULTILINGUAL_LANGUAGES
    assert speech._detect_language("হ্যালো, আপনি কেমন আছেন?") == tts.DEFAULT_LANGUAGE
