"""#335 unit tests for Hub GitHub token methods, Chat GitHubTokenPreference widget, and 11-locale parity"""
import json
from pathlib import Path

from app.ui.settings_page import GitHubTokenPreference
from rueckgrat_client.common.i18n import I18n, t
from rueckgrat_client.utils.hub import Hub


class _FakeResponse:
    def __init__(self, status_code: int, payload: dict):
        self.status_code = status_code
        self._payload = payload
        self.reason = "OK" if status_code == 200 else "ERR"

    def json(self):
        return self._payload


def test_hub_github_token_endpoints(monkeypatch):
    Hub.url = "https://hub.example"
    Hub.access_token = "tok"
    Hub.server_cert = True
    calls = []

    def fake_get(url, **kwargs):
        calls.append(("GET", url, kwargs.get("json")))
        return _FakeResponse(200, {"has_github_token": True})

    def fake_put(url, **kwargs):
        calls.append(("PUT", url, kwargs.get("json")))
        return _FakeResponse(200, {"status": "ok", "has_github_token": True})

    def fake_delete(url, **kwargs):
        calls.append(("DELETE", url, kwargs.get("json")))
        return _FakeResponse(200, {"status": "ok", "has_github_token": False})

    monkeypatch.setattr("rueckgrat_client.utils.hub.requests.get", fake_get)
    monkeypatch.setattr("rueckgrat_client.utils.hub.requests.put", fake_put)
    monkeypatch.setattr("rueckgrat_client.utils.hub.requests.delete", fake_delete)

    assert Hub.has_github_token() is True
    assert calls[-1] == ("GET", "https://hub.example/users/me/github_token", None)

    assert Hub.set_github_token("ghp_abc123") is None
    assert calls[-1] == ("PUT", "https://hub.example/users/me/github_token", {"token": "ghp_abc123"})

    assert Hub.set_github_token("   ") is not None

    assert Hub.clear_github_token() is None
    assert calls[-1] == ("DELETE", "https://hub.example/users/me/github_token", None)


def test_github_token_preference_auto_saves_and_clears(monkeypatch):
    state = {"configured": False, "saved": []}
    monkeypatch.setattr(Hub, "has_github_token", classmethod(lambda cls: state["configured"]))

    def fake_set(cls, token):
        state["configured"] = True
        state["saved"].append(token)
        return None

    def fake_clear(cls):
        state["configured"] = False
        return None

    monkeypatch.setattr(Hub, "set_github_token", classmethod(fake_set))
    monkeypatch.setattr(Hub, "clear_github_token", classmethod(fake_clear))

    pref = GitHubTokenPreference()
    assert pref._token_edit.password is True
    assert pref._token_edit.value == ""
    assert pref._clear_button.visible is False
    assert pref._status.value == t("settings.preferences.github_token_none")

    # Auto-save on blur/submit: no Save button, field cleared after save, never displays token
    pref._token_edit.value = "ghp_agent_token_42"
    assert pref._on_token_commit() is True
    assert state["saved"] == ["ghp_agent_token_42"]
    assert pref._token_edit.value == ""
    assert pref._clear_button.visible is True
    assert pref._status.value == t("settings.preferences.github_token_configured")
    assert "ghp_agent_token_42" not in pref._status.value

    # Clear removes token immediately
    assert pref.on_click_clear() is True
    assert state["configured"] is False
    assert pref._clear_button.visible is False
    assert pref._status.value == t("settings.preferences.github_token_none")


def test_github_token_locale_parity_all_11_languages():
    locales_dir = Path(I18n.__module__.replace(".", "/"))  # unused; resolve via client_common file
    locales_dir = Path(__file__).resolve().parents[2] / "client_common" / "rueckgrat_client" / "common" / "locales"
    expected_langs = {"en", "de", "vi", "pl", "zh", "hi", "es", "fr", "bn", "pt", "ru"}
    expected_keys = {
        "settings.preferences.github_token",
        "settings.preferences.github_token_hint",
        "settings.preferences.github_token_label",
        "settings.preferences.github_token_placeholder",
        "settings.preferences.github_token_configured",
        "settings.preferences.github_token_none",
        "settings.preferences.github_token_clear",
        "settings.preferences.github_token_not_saved",
    }
    en_data = json.loads((locales_dir / "en.json").read_text(encoding="utf-8"))
    for lang in expected_langs:
        data = json.loads((locales_dir / f"{lang}.json").read_text(encoding="utf-8"))
        assert set(data.keys()) == set(en_data.keys()), f"locale {lang} key mismatch with en.json"
        for key in expected_keys:
            assert isinstance(data[key], str) and data[key].strip(), f"{lang}:{key} empty"
