"""#233 Hub Management web UI internationalisation.

JSON catalogs live under app/cluster/locales/<code>.json.
Language resolution order:
  1. rg_lang cookie
  2. Accept-Language request header (quality-weighted)
  3. en fallback
"""
from __future__ import annotations

import html
import json
import re
from pathlib import Path
from typing import Any

DEFAULT_LANGUAGE = "en"
COOKIE_NAME = "rg_lang"

# 11 LTR UI languages (#233): priority 4 (de, vi, pl, zh) + LTR top-10 (en, hi, es, fr, bn, pt, ru)
SUPPORTED_LANGUAGES: tuple[str, ...] = (
    "en", "de", "vi", "pl", "zh", "hi", "es", "fr", "bn", "pt", "ru",
)

NATIVE_NAMES: dict[str, str] = {
    "en": "English",
    "de": "Deutsch",
    "vi": "Tiếng Việt",
    "pl": "Polski",
    "zh": "中文",
    "hi": "हिन्दी",
    "es": "Español",
    "fr": "Français",
    "bn": "বাংলা",
    "pt": "Português",
    "ru": "Русский",
}

# the flag shown before each language in the header language picker (#langSelect)
LANGUAGE_FLAGS: dict[str, str] = {
    "en": "🇬🇧", "de": "🇩🇪", "vi": "🇻🇳", "pl": "🇵🇱", "zh": "🇨🇳", "hi": "🇮🇳",
    "es": "🇪🇸", "fr": "🇫🇷", "bn": "🇧🇩", "pt": "🇵🇹", "ru": "🇷🇺",
}

_I18N_TOKEN_RE = re.compile(r"\{\{i18n:([a-zA-Z0-9_.-]+)\}\}")


class _SafeFormatDict(dict):
    """Leaves unknown {placeholders} intact instead of raising KeyError."""

    def __missing__(self, key: str) -> str:
        return "{" + key + "}"


class WebI18n:
    """Loads Hub Management web UI translation catalogs and resolves strings with English fallback."""

    _catalog_cache: dict[tuple[Path, str], dict[str, str]] = {}

    def __init__(self, language: str = DEFAULT_LANGUAGE, locales_dir: Path | None = None) -> None:
        self._locales_dir = Path(locales_dir) if locales_dir is not None else Path(__file__).resolve().parent / "locales"
        normalized = self.normalize_code(language)
        self._language: str = normalized or DEFAULT_LANGUAGE

    @classmethod
    def normalize_code(cls, raw: str | None) -> str | None:
        """Maps locale strings like de-DE, zh_Hans, pt-BR to a supported language code, or None."""
        if not raw:
            return None
        cleaned = str(raw).strip().replace("-", "_")
        if not cleaned:
            return None
        cleaned = cleaned.split(".", 1)[0].split("@", 1)[0]
        primary = cleaned.split("_", 1)[0].lower()
        if primary in SUPPORTED_LANGUAGES:
            return primary
        return None

    @classmethod
    def parse_accept_language(cls, header: str | None) -> str | None:
        """Parses an HTTP Accept-Language header in quality order and returns the first supported code."""
        if not header:
            return None
        candidates: list[tuple[float, int, str]] = []
        for idx, part in enumerate(str(header).split(",")):
            item = part.strip()
            if not item:
                continue
            pieces = [p.strip() for p in item.split(";")]
            tag = pieces[0]
            if not tag or tag == "*":
                continue
            q = 1.0
            for param in pieces[1:]:
                if param.lower().startswith("q="):
                    try:
                        q = float(param[2:].strip())
                    except ValueError:
                        q = 0.0
                    break
            if q <= 0.0:
                continue
            code = cls.normalize_code(tag)
            if code:
                candidates.append((q, -idx, code))
        if not candidates:
            return None
        candidates.sort(reverse=True)
        return candidates[0][2]

    @classmethod
    def resolve_request_language(cls, request: Any) -> str:
        """Resolves the UI language for a FastAPI/Starlette Request: rg_lang cookie -> Accept-Language -> en."""
        if request is None:
            return DEFAULT_LANGUAGE
        cookies = getattr(request, "cookies", None)
        if cookies is not None:
            cookie_lang = cls.normalize_code(cookies.get(COOKIE_NAME))
            if cookie_lang:
                return cookie_lang
        headers = getattr(request, "headers", None)
        if headers is not None:
            header_lang = cls.parse_accept_language(headers.get("accept-language"))
            if header_lang:
                return header_lang
        return DEFAULT_LANGUAGE

    @classmethod
    def supported_languages(cls) -> list[tuple[str, str]]:
        """Returns [(code, native_name), ...] in canonical order."""
        return [(code, NATIVE_NAMES.get(code, code)) for code in SUPPORTED_LANGUAGES]

    @classmethod
    def native_name(cls, code: str) -> str:
        return NATIVE_NAMES.get(code, code)

    @classmethod
    def picker_label(cls, code: str) -> str:
        """Returns the language picker entry, e.g. '🇩🇪 Deutsch'."""
        flag = LANGUAGE_FLAGS.get(code, "")
        native = cls.native_name(code)
        return f"{flag} {native}" if flag else native

    def get_language(self) -> str:
        return self._language

    def _load_raw_catalog(self, code: str) -> dict[str, str]:
        cache_key = (self._locales_dir, code)
        if cache_key in self._catalog_cache:
            return self._catalog_cache[cache_key]
        path = self._locales_dir / f"{code}.json"
        if not path.is_file():
            self._catalog_cache[cache_key] = {}
            return self._catalog_cache[cache_key]
        try:
            with open(path, encoding="utf-8") as fh:
                data = json.load(fh)
            catalog = {str(k): str(v) for k, v in data.items()} if isinstance(data, dict) else {}
        except (OSError, ValueError):
            catalog = {}
        self._catalog_cache[cache_key] = catalog
        return catalog

    def get_catalog(self) -> dict[str, str]:
        """Returns the merged catalog for this language (English fallback + active language overrides)."""
        base = dict(self._load_raw_catalog(DEFAULT_LANGUAGE))
        if self._language != DEFAULT_LANGUAGE:
            for key, value in self._load_raw_catalog(self._language).items():
                if value:
                    base[key] = value
        return base

    def translate(self, key: str, **kwargs: Any) -> str:
        """Translates a key using the active language with English fallback and safe {placeholder} formatting."""
        text = self._load_raw_catalog(self._language).get(key)
        if not text and self._language != DEFAULT_LANGUAGE:
            text = self._load_raw_catalog(DEFAULT_LANGUAGE).get(key)
        if not text:
            text = key
        if kwargs:
            try:
                return text.format_map(_SafeFormatDict(kwargs))
            except (ValueError, KeyError, IndexError):
                return text
        return text

    def render_template(self, template: str) -> str:
        """Replaces {{i18n:key}} tokens in HTML templates with HTML-escaped translated text."""
        return _I18N_TOKEN_RE.sub(lambda m: html.escape(self.translate(m.group(1))), template)

    def to_js_json(self) -> str:
        """Serializes the merged catalog as script-safe JSON."""
        raw = json.dumps(self.get_catalog(), ensure_ascii=False, separators=(",", ":"))
        return raw.replace("</", "<\\/").replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")
