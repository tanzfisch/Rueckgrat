"""#233 Phase 3 tests: Hub Management web UI i18n, 11 LTR locale catalogs, and installers."""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.cluster.analytics_page import AnalyticsPage
from app.cluster.cluster_page import ClusterPage
from app.cluster.dashboard_page import DashboardPage
from app.cluster.debug_page import DebugPage
from app.cluster.logs_page import LogsPage
from app.cluster.protocols_page import ProtocolsPage
from app.cluster.users_page import UsersPage
from app.cluster.web_i18n import COOKIE_NAME, DEFAULT_LANGUAGE, NATIVE_NAMES, SUPPORTED_LANGUAGES, WebI18n

LOCALES_DIR = Path(__file__).resolve().parents[1] / "app" / "cluster" / "locales"
PLACEHOLDER_RE = re.compile(r"\{[a-zA-Z0-9_]+\}")

ALL_PAGES = [
    ("dashboard", DashboardPage),
    ("cluster", ClusterPage),
    ("users", UsersPage),
    ("analytics", AnalyticsPage),
    ("logs", LogsPage),
    ("protocols", ProtocolsPage),
    ("debug", DebugPage),
]


def _load_catalog(code: str) -> dict[str, str]:
    path = LOCALES_DIR / f"{code}.json"
    assert path.is_file(), f"Missing locale catalog: {path}"
    data = json.loads(path.read_text(encoding="utf-8"))
    assert isinstance(data, dict)
    return data


def test_all_11_hub_web_locale_catalogs_have_full_key_and_placeholder_parity():
    assert SUPPORTED_LANGUAGES == ("en", "de", "vi", "pl", "zh", "hi", "es", "fr", "bn", "pt", "ru")
    en_cat = _load_catalog("en")
    assert len(en_cat) >= 150
    en_keys = set(en_cat.keys())
    for code in SUPPORTED_LANGUAGES:
        cat = _load_catalog(code)
        assert set(cat.keys()) == en_keys, f"Key mismatch in {code}.json"
        for key, value in cat.items():
            assert isinstance(value, str) and value.strip(), f"Empty value for {code}:{key}"
            en_ph = sorted(PLACEHOLDER_RE.findall(en_cat[key]))
            loc_ph = sorted(PLACEHOLDER_RE.findall(value))
            assert loc_ph == en_ph, f"Placeholder mismatch for {code}:{key}: {loc_ph} != {en_ph}"


def test_language_resolution_cookie_header_and_fallback():
    # Cookie wins over Accept-Language
    req_cookie = SimpleNamespace(cookies={COOKIE_NAME: "de"}, headers={"accept-language": "fr-FR,fr;q=0.9"})
    assert WebI18n.resolve_request_language(req_cookie) == "de"

    # Accept-Language respects quality weights and normalizes regional tags
    req_hdr = SimpleNamespace(cookies={}, headers={"accept-language": "ja-JP,ja;q=0.9,pt-BR;q=0.8,de;q=0.7"})
    assert WebI18n.resolve_request_language(req_hdr) == "pt"

    req_zh = SimpleNamespace(cookies={}, headers={"accept-language": "zh-Hans-CN;q=0.9,en;q=0.5"})
    assert WebI18n.resolve_request_language(req_zh) == "zh"

    # Unsupported cookie falls through to Accept-Language
    req_bad_cookie = SimpleNamespace(cookies={COOKIE_NAME: "xx"}, headers={"accept-language": "pl,en;q=0.5"})
    assert WebI18n.resolve_request_language(req_bad_cookie) == "pl"

    # Unsupported header and no cookie falls back to English
    req_fallback = SimpleNamespace(cookies={}, headers={"accept-language": "ja,ko;q=0.9"})
    assert WebI18n.resolve_request_language(req_fallback) == DEFAULT_LANGUAGE
    assert WebI18n.resolve_request_language(None) == DEFAULT_LANGUAGE


def test_rendered_pages_include_language_switcher_and_reflect_selected_language():
    for _key, page_cls in ALL_PAGES:
        html_en = page_cls().render(cluster_name="lab", lang="en")
        html_de = page_cls().render(cluster_name="lab", lang="de")

        assert '<html lang="en">' in html_en
        assert '<html lang="de">' in html_de
        assert "{{i18n:" not in html_en
        assert "{{i18n:" not in html_de
        assert 'id="langSelect"' in html_en
        assert 'id="langSelect"' in html_de
        assert '<option value="de" selected>🇩🇪 Deutsch</option>' in html_de
        for code, native in NATIVE_NAMES.items():
            assert f'value="{code}"' in html_de
            assert native in html_de

        # Shared nav + login strings switch cleanly between English and German
        assert "Sign in to Hub" in html_en
        assert "Am Hub anmelden" in html_de
        assert ">Sign out</button>" in html_en
        assert ">Abmelden</button>" in html_de
        assert ">Users</a>" in html_en
        assert ">Benutzer</a>" in html_de


def test_rendered_pages_js_syntax_with_gjs(tmp_path):
    gjs = shutil.which("gjs")
    if not gjs:
        pytest.skip("gjs not installed")
    for name, page_cls in ALL_PAGES:
        for lang in ("en", "de", "zh"):
            html = page_cls().render(cluster_name="lab", lang=lang)
            scripts = re.findall(r"<script>(.*?)</script>", html, re.S)
            assert scripts
            js_file = tmp_path / f"{name}_{lang}.js"
            js_file.write_text("\n".join(scripts), encoding="utf-8")
            proc = subprocess.run(
                [gjs, "-c", f"new Function(new TextDecoder().decode(imports.gi.GLib.file_get_contents({str(js_file)!r})[1]));"],
                capture_output=True, text=True, timeout=15,
            )
            assert proc.returncode == 0, f"gjs syntax check failed for {name} ({lang}): {proc.stderr}"


EXPECTED_FLAGS = {
    "en": "🇬🇧", "de": "🇩🇪", "vi": "🇻🇳", "pl": "🇵🇱", "zh": "🇨🇳", "hi": "🇮🇳",
    "es": "🇪🇸", "fr": "🇫🇷", "bn": "🇧🇩", "pt": "🇵🇹", "ru": "🇷🇺",
}


def test_every_supported_language_has_a_flag_in_the_picker():
    from app.cluster.web_i18n import LANGUAGE_FLAGS, WebI18n

    assert set(LANGUAGE_FLAGS) == set(NATIVE_NAMES)
    assert LANGUAGE_FLAGS == EXPECTED_FLAGS
    for code, native in WebI18n.supported_languages():
        assert WebI18n.picker_label(code) == f"{EXPECTED_FLAGS[code]} {native}"
    for _key, page_cls in ALL_PAGES:
        html = page_cls().render(cluster_name="lab", lang="en")
        for code, native in WebI18n.supported_languages():
            assert f'<option value="{code}"' in html
            assert f">{EXPECTED_FLAGS[code]} {native}</option>" in html
        assert '"Rueckgrat Flags"' in html
        assert '/hub-fonts/RueckgratFlags.ttf' in html
