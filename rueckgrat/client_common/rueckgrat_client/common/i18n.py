"""#233 client UI internationalisation (shared by chat and the surveillance app).

JSON catalogs live under common/locales/<code>.json. English ('en') is the default
fallback so missing keys or locales never break the UI, and headless unit tests
start in English unless explicitly switched.
"""
from __future__ import annotations

import importlib.resources
import json
import locale
import os
from pathlib import Path

from .languages import LANGUAGES

AUTO_LANGUAGE = "auto"
DEFAULT_LANGUAGE = "en"

# 11 LTR UI languages (#233): priority 4 (de, vi, pl, zh) + LTR top-10 (en, hi, es, fr, bn, pt, ru)
SUPPORTED_UI_LANGUAGES: tuple[str, ...] = (
    "en", "de", "vi", "pl", "zh", "hi", "es", "fr", "bn", "pt", "ru",
)

# the flag shown before each language in the interface language picker (Settings -> Preferences)
UI_LANGUAGE_FLAGS: dict[str, str] = {
    "en": "🇬🇧", "de": "🇩🇪", "vi": "🇻🇳", "pl": "🇵🇱", "zh": "🇨🇳", "hi": "🇮🇳",
    "es": "🇪🇸", "fr": "🇫🇷", "bn": "🇧🇩", "pt": "🇵🇹", "ru": "🇷🇺",
}


class _SafeFormatDict(dict):
    """leaves unknown {placeholders} intact instead of raising KeyError"""

    def __missing__(self, key: str) -> str:
        return "{" + key + "}"


class I18n:
    """loads JSON translation catalogs on demand and resolves keys with fallback to English"""

    def __init__(self, locales_dir: Path | None = None, language: str = DEFAULT_LANGUAGE):
        # None: the bundled locales, read as package data so they also load from a zip (Android sitepackages.zip)
        self._locales_dir = Path(locales_dir) if locales_dir is not None else None
        self._catalogs: dict[str, dict[str, str]] = {}
        self._configured_language: str = DEFAULT_LANGUAGE
        self._language: str = DEFAULT_LANGUAGE
        self.set_language(language)

    @classmethod
    def normalize_code(cls, raw: str | None) -> str | None:
        """maps locale strings like 'de_DE.UTF-8', 'zh-Hans', 'pt_BR' to a supported UI code, or None"""
        if not raw:
            return None
        cleaned = str(raw).strip().replace("-", "_")
        if not cleaned:
            return None
        # strip encoding (.UTF-8) and modifiers (@euro)
        cleaned = cleaned.split(".", 1)[0].split("@", 1)[0]
        primary = cleaned.split("_", 1)[0].lower()
        if primary in SUPPORTED_UI_LANGUAGES:
            return primary
        return None

    @classmethod
    def detect_system_language(cls) -> str:
        """detects the OS locale language and maps it to a supported UI language, falling back to 'en'"""
        for env_var in ("LC_ALL", "LC_MESSAGES", "LANG", "LANGUAGE"):
            raw = os.environ.get(env_var, "")
            if not raw:
                continue
            for part in raw.split(":"):
                code = cls.normalize_code(part)
                if code:
                    return code
        try:
            loc = locale.getlocale()[0]
        except Exception:
            loc = None
        code = cls.normalize_code(loc)
        if code:
            return code
        return DEFAULT_LANGUAGE

    @classmethod
    def supported_languages(cls) -> list[tuple[str, str]]:
        """returns [(code, native_display_name), ...] in canonical order"""
        result: list[tuple[str, str]] = []
        for code in SUPPORTED_UI_LANGUAGES:
            info = LANGUAGES.get(code)
            native = info["native_name"] if info and info.get("native_name") else code
            result.append((code, native))
        return result

    @classmethod
    def flag(cls, code: str) -> str:
        """returns the flag emoji of a supported UI language code, or '' if it has none"""
        return UI_LANGUAGE_FLAGS.get(code, "")

    @classmethod
    def picker_label(cls, code: str) -> str:
        """returns the language picker entry, e.g. '🇩🇪 Deutsch'"""
        flag = cls.flag(code)
        native = cls.native_name(code)
        return f"{flag} {native}" if flag else native

    @classmethod
    def native_name(cls, code: str) -> str:
        """returns the native display name for a supported UI language code"""
        info = LANGUAGES.get(code)
        if info and info.get("native_name"):
            return info["native_name"]
        return code

    def get_language(self) -> str:
        """returns the resolved active language code (never 'auto')"""
        return self._language

    def get_configured_language(self) -> str:
        """returns the configured setting ('auto' or a supported language code)"""
        return self._configured_language

    def set_language(self, code: str | None) -> str:
        """sets the active language ('auto', a supported code, or a locale tag); returns the resolved code"""
        raw = (code or "").strip()
        if raw.lower() == AUTO_LANGUAGE:
            self._configured_language = AUTO_LANGUAGE
            self._language = self.detect_system_language()
        else:
            normalized = self.normalize_code(raw)
            if normalized:
                self._configured_language = normalized
                self._language = normalized
            else:
                self._configured_language = DEFAULT_LANGUAGE
                self._language = DEFAULT_LANGUAGE
        return self._language

    def _read_catalog(self, code: str) -> str:
        """returns the JSON text of locales/<code>.json: from the custom locales directory, or from the bundled
        package data (works on the file system and inside a zip archive, e.g. the Android APK)"""
        if self._locales_dir is not None:
            return (self._locales_dir / f"{code}.json").read_text(encoding="utf-8")
        resource = importlib.resources.files(__package__).joinpath("locales", f"{code}.json")
        return resource.read_text(encoding="utf-8")

    def _load_catalog(self, code: str) -> dict[str, str]:
        if code in self._catalogs:
            return self._catalogs[code]
        try:
            data = json.loads(self._read_catalog(code))
            catalog = {str(k): str(v) for k, v in data.items()} if isinstance(data, dict) else {}
        except (OSError, ValueError):
            catalog = {}
        self._catalogs[code] = catalog
        return catalog

    def translate(self, key: str, **kwargs) -> str:
        """looks up key in active catalog -> 'en' fallback -> key itself, with safe {placeholder} formatting"""
        catalog = self._load_catalog(self._language)
        text = catalog.get(key)
        if not text and self._language != DEFAULT_LANGUAGE:
            text = self._load_catalog(DEFAULT_LANGUAGE).get(key)
        if not text:
            text = key
        if kwargs:
            try:
                return text.format_map(_SafeFormatDict(kwargs))
            except (ValueError, KeyError, IndexError):
                return text
        return text


_default_i18n = I18n()


def t(key: str, **kwargs) -> str:
    return _default_i18n.translate(key, **kwargs)


def set_language(code: str | None) -> str:
    return _default_i18n.set_language(code)


def get_language() -> str:
    return _default_i18n.get_language()


def get_configured_language() -> str:
    return _default_i18n.get_configured_language()


def detect_system_language() -> str:
    return I18n.detect_system_language()


def supported_languages() -> list[tuple[str, str]]:
    return I18n.supported_languages()
