import re


class LanguageDetector:
    """the language of a text as an ISO 639-1 code, or "" when it cannot be told.
    a distinctive non-Latin script decides at once, otherwise langid (normalised probabilities), limited to the
    candidate languages. below min_confidence, or when the script's language is not a candidate, the result is "",
    so the caller uses its own fallback (the hub: the user's UI language, tts: its default language).
    shared by the hub (reply language) and the node (tts voice language), mounted as app.common in both"""

    # checked in this order: kana before the CJK ideographs, which Japanese also uses
    _SCRIPTS = (
        ("ja", re.compile(r"[\u3040-\u30ff]")),                               # Hiragana, Katakana
        ("ko", re.compile(r"[\uac00-\ud7af\u1100-\u11ff]")),                  # Hangul
        ("zh", re.compile(r"[\u4e00-\u9fff\u3400-\u4dbf]")),                  # CJK ideographs
        ("hi", re.compile(r"[\u0900-\u097f]")),                               # Devanagari
        ("bn", re.compile(r"[\u0980-\u09ff]")),                               # Bengali
        ("ru", re.compile(r"[\u0400-\u04ff]")),                               # Cyrillic
        ("el", re.compile(r"[\u0370-\u03ff]")),                               # Greek
        ("he", re.compile(r"[\u0590-\u05ff]")),                               # Hebrew
        ("ar", re.compile(r"[\u0600-\u06ff]")),                               # Arabic
        ("th", re.compile(r"[\u0e00-\u0e7f]")),                               # Thai
    )

    def __init__(self, candidates: list[str], min_confidence: float):
        self._candidates = list(candidates)
        self._min_confidence = min_confidence
        self._identifier = None     # langid, loaded on the first Latin text

    def detect(self, text: str) -> str:
        text = (text or "").strip()
        if not text:
            return ""
        script = self._script_language(text)
        if script:
            return script if script in self._candidates else ""
        language, confidence = self._langid().classify(text)
        if confidence < self._min_confidence or language not in self._candidates:
            return ""
        return language

    def _script_language(self, text: str) -> str:
        """the language of the first distinctive non-Latin script in text, "" for Latin or no letters"""
        for code, pattern in self._SCRIPTS:
            if pattern.search(text):
                return code
        return ""

    def _langid(self):
        if self._identifier is None:
            from langid.langid import LanguageIdentifier, model
            identifier = LanguageIdentifier.from_modelstring(model, norm_probs=True)
            identifier.set_languages(self._candidates)
            self._identifier = identifier
        return self._identifier
