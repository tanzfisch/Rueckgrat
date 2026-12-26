"""Hub Management pages are fully translated: every tr() key exists in all 11 locales, pages rendered in a
non-English locale contain no known English UI phrases, and the bundled Indic fonts are served."""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
from fastapi import FastAPI, HTTPException, Request
from fastapi.testclient import TestClient

from app.cluster import ClusterManager, ClusterRouter, StackRenderer
from app.cluster.analytics_page import AnalyticsPage
from app.cluster.cluster_page import ClusterPage
from app.cluster.dashboard_page import DashboardPage
from app.cluster.debug_page import DebugPage
from app.cluster.logs_page import LogsPage
from app.cluster.protocols_page import ProtocolsPage
from app.cluster.users_page import UsersPage
from app.cluster.web_i18n import SUPPORTED_LANGUAGES
from app.utils.db import ChatDB

CLUSTER_DIR = Path(__file__).resolve().parents[1] / "app" / "cluster"
LOCALES_DIR = CLUSTER_DIR / "locales"

ALL_PAGES = [DashboardPage, ClusterPage, UsersPage, AnalyticsPage, LogsPage, ProtocolsPage, DebugPage]

# Keys built at runtime from a prefix or chosen by a condition.
DYNAMIC_KEYS = {
    "dash.hub_state_ok", "dash.hub_state_degraded", "dash.hub_state_unknown",
    "dash.llm_calls_one", "dash.llm_calls_many",
    "logs.line_one", "logs.line_many",
    "users.invite_open", "users.invite_used", "users.invite_expired",
    *("protocols.status_" + s for s in ("initializing", "running", "done", "done_with_warnings", "failed", "cancelled")),
    *("protocols.kind_" + k for k in ("job", "task", "companion")),
    "debug.job_summaries", "debug.job_files", "debug.job_retention",
    *("debug.detail_" + k for k in ("conversations", "summarized", "missing", "stale", "without_vector", "last_update", "volumes", "kinds", "removed")),
    *("dash.storage_kind_" + k for k in ("camera", "chats", "transcripts", "analytics", "calendar", "memories", "sandboxes", "map_tiles")),
}

# English UI phrases that were shown untranslated before the 0.55.0 sweep.
ENGLISH_PHRASES = [
    "Chat & Assistant", "Primary LLM, embeddings", "Primary LLM inference server", "Secondary instruct LLM server",
    "Text embeddings for memory", "Fast decision and routing model", "Decision routing", "Instruct model",
    "\"Advanced \" +", "Advanced \u25b8", "Advanced \u25be", ">Advanced<", "Loading...", "No services assigned", "Select node...", "No node chosen",
    "Hardware pending first heartbeat", "No paired nodes yet", "Update agent", "Remove node", "Preview Compose",
    "Reset to defaults", "Expand / collapse", "pending changes", "estimated from registry.json",
    "Suggesting...", "Exporting...", "Approve & Pair", "6-digit code", "Existing nodes on the LAN",
    "Total users", "Camera access", "Surveillance managers", "NSFW allowed", "Reset password", "Set password",
    "No invites", "No users", "LLM queue depth", "requests in flight", "LLM calls per hour", "Tokens/s (avg)",
    "Average over the last", "Hub version unknown", "Configure HTTPS", "Hub capability status", "Hub activity data",
    "GPU values last seen", "No log lines match", "Live paused", "refreshing every 3 s", "All online nodes",
    "No maintenance jobs", "No manual run since", "Nightly window", "Show long texts in full", "No tool calls",
    "Could not load", "Copy failed", "Admin account created", "Maintenance start (HH:MM)", "Caddy HTTPS proxy",
    "Optional gated model token", "Optional Cloudflare tunnel token", "File share kind", "Sandbox runtime",
]


def _catalog(code: str) -> dict[str, str]:
    return json.loads((LOCALES_DIR / f"{code}.json").read_text(encoding="utf-8"))


def _page_sources() -> dict[str, str]:
    return {p.name: p.read_text(encoding="utf-8") for p in sorted(CLUSTER_DIR.glob("*.py"))}


def _literal_tr_keys() -> set[str]:
    keys: set[str] = set()
    for src in _page_sources().values():
        keys |= set(re.findall(r"\btr\(\s*[\"']([A-Za-z0-9_.]+)[\"']", src))
        keys |= set(re.findall(r"\{\{i18n:([A-Za-z0-9_.]+)\}\}", src))
        keys |= set(re.findall(r"(?:titleKey|portLabelKey|labelKey)\s*:\s*[\"']([a-z]+\.[A-Za-z0-9_.]+)[\"']", src))
    return {k for k in keys if "." in k}


def test_every_tr_key_used_in_pages_exists_in_all_11_locales():
    keys = (_literal_tr_keys() - {"dash.hub_state_", "dash.storage_kind_", "debug.detail_", "debug.job_", "protocols.kind_"}) | DYNAMIC_KEYS
    assert len(keys) > 300
    for code in SUPPORTED_LANGUAGES:
        cat = _catalog(code)
        missing = sorted(k for k in keys if k not in cat or not str(cat[k]).strip())
        assert not missing, f"{code}.json lacks keys used by the pages: {missing}"


def test_catalog_labels_are_translated_in_every_locale():
    from app.cluster.cluster_planner import ClusterPlanner

    keys = set()
    for feature in ClusterPlanner.FEATURES:
        keys |= {f"catalog.feature.{feature['id']}", f"catalog.feature_desc.{feature['id']}"}
    for role in list(ClusterPlanner.ROLE_META) + ["hub"]:
        keys |= {f"catalog.role.{role}", f"catalog.role_desc.{role}"}
    en = _catalog("en")
    for code in SUPPORTED_LANGUAGES:
        cat = _catalog(code)
        assert keys <= set(cat), f"{code}.json lacks catalog labels: {sorted(keys - set(cat))}"
        if code != "en":
            same = sorted(k for k in keys if cat[k] == en[k] and k not in ("catalog.role.hub", "catalog.role.embedding"))
            assert not same, f"{code}.json leaves catalog labels in English: {same}"
    # the page translates catalog labels by id instead of showing the Hub's English text
    source = (CLUSTER_DIR / "cluster_page.py").read_text(encoding="utf-8")
    assert "function catalogText(" in source
    assert 'catalogText("feature", f.id' in source and 'catalogText("role_desc", sv.id' in source


def _visible_source(html: str) -> str:
    # comments are not shown
    html = re.sub(r"<!--.*?-->", "", html, flags=re.S)
    html = re.sub(r"/\*.*?\*/", "", html, flags=re.S)
    html = re.sub(r"^\s*//.*$", "", html, flags=re.M)
    return html


ENGLISH_LITERAL = re.compile(
    r"(?:textContent|innerHTML|placeholder|title)\s*=\s*[\"']([A-Z][a-z]+(?: [A-Za-z]+){1,}[^\"']*)[\"']"
    r"|(?:confirm|alert)\(\s*[\"']([A-Z][a-z]+ [^\"']+)[\"']"
)


TECHNICAL = {"SFW", "NSFW"}


# English fallbacks of catalog labels, only used if a catalog key were missing (checked above).
CATALOG_FALLBACKS = re.compile(r"^const ROLE_DESCRIPTIONS = \{.*?^\};", re.S | re.M)


@pytest.mark.parametrize("lang", ["fr", "de", "hi"])
def test_pages_rendered_in_other_locales_have_no_known_english_ui_phrases(lang):
    en = _catalog("en")
    translated = {v for k, v in en.items() if _catalog(lang).get(k) != v and len(v) >= 4}
    for page_cls in ALL_PAGES:
        html = _visible_source(page_cls().render(cluster_name="lab", lang=lang))
        html = CATALOG_FALLBACKS.sub("", html)
        assert "{{i18n:" not in html
        found = [p for p in ENGLISH_PHRASES if p in html]
        assert not found, f"{page_cls.__name__} ({lang}) still shows English: {found}"
        literals = [a or b for a, b in ENGLISH_LITERAL.findall(html)]
        leftovers = sorted({s for s in literals if s in translated and s not in TECHNICAL})
        assert not leftovers, f"{page_cls.__name__} ({lang}) sets English UI text from JS: {leftovers}"


def test_hub_serves_bundled_indic_fonts_and_pages_use_them(tmp_path):
    db = ChatDB(str(tmp_path / "fonts.db"))
    manager = ClusterManager(db, renderer=StackRenderer())

    def no_user(request: Request):
        raise HTTPException(status_code=401, detail="Unauthorized")

    app = FastAPI()
    app.include_router(ClusterRouter(lambda: manager, no_user).get_router())
    client = TestClient(app)
    for name in ("NotoSansDevanagari-Regular.ttf", "NotoSansBengali-Regular.ttf"):
        res = client.get(f"/hub-fonts/{name}")
        assert res.status_code == 200
        assert res.headers["content-type"].startswith("font/ttf")
        assert res.content == (CLUSTER_DIR / "fonts" / name).read_bytes()
        assert len(res.content) > 100000
    assert client.get("/hub-fonts/LICENSE").status_code == 404
    assert client.get("/hub-fonts/..%2Fcluster_manager.py").status_code == 404
    assert (CLUSTER_DIR / "fonts" / "LICENSE").is_file()
    for page_cls in ALL_PAGES:
        html = page_cls().render(cluster_name="lab", lang="hi")
        assert '@font-face' in html
        assert '/hub-fonts/NotoSansDevanagari-Regular.ttf' in html
        assert '/hub-fonts/NotoSansBengali-Regular.ttf' in html
        assert '"Noto Sans Devanagari", "Noto Sans Bengali"' in html


def test_hub_serves_bundled_flag_font(tmp_path):
    db = ChatDB(str(tmp_path / "flagfont.db"))
    manager = ClusterManager(db, renderer=StackRenderer())

    def no_user(request: Request):
        raise HTTPException(status_code=401, detail="Unauthorized")

    app = FastAPI()
    app.include_router(ClusterRouter(lambda: manager, no_user).get_router())
    client = TestClient(app)
    res = client.get("/hub-fonts/RueckgratFlags.ttf")
    assert res.status_code == 200
    assert res.headers["content-type"].startswith("font/ttf")
    assert res.content == (CLUSTER_DIR / "fonts" / "RueckgratFlags.ttf").read_bytes()
    assert len(res.content) < 200000   # a flag-only subset, not the full 10 MB emoji font
