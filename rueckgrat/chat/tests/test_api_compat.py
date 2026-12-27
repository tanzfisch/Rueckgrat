"""the chat checks it fits the hub (API_VERSION / API_MIN, the release in /health): Hub.compatibility from a /health
answer, what is blocked, the one-time dialogs of the shared HubStartupChecks (chat and surveillance) and the release parsing. no window, no real hub"""
import asyncio
from types import SimpleNamespace

import pytest
import requests

import app.main as chat_main
from rueckgrat_client.ui.message_box import MessageBox
from rueckgrat_client.utils.hub_startup_checks import HubStartupChecks
from rueckgrat_client.common import API_MIN, API_VERSION, Utils
from app.utils import Hub


class Answer:
    status_code = 200

    def __init__(self, data: dict):
        self._data = data

    def json(self) -> dict:
        return self._data


@pytest.fixture
def hub(monkeypatch):
    """Hub whose /health answers what the test sets in answer (None: not reachable), its class state restored after"""
    for name, value in {"url": "https://hub.example", "server_cert": "", "_api": None, "_hub_version": "", "_last_health": None,
                        "capabilities": None, "expected": None, "refresh_token": "", "config": SimpleNamespace(refresh_token="")}.items():
        monkeypatch.setattr(Hub, name, value, raising=False)
    answer = {"data": {"status": "ok"}}

    def get(url, **kwargs):
        if answer["data"] is None:
            raise requests.ConnectionError("offline")
        return Answer(answer["data"])
    monkeypatch.setattr(requests, "get", get)
    return answer


def heartbeat(hub, **data) -> str:
    hub["data"] = {"status": "ok", **data}
    Hub.check_health()
    return Hub.compatibility()


def test_the_same_api_is_compatible_and_the_release_is_kept(hub):
    assert Hub.compatibility() == Hub.UNKNOWN
    assert heartbeat(hub, api=API_VERSION, version="1.2.3") == Hub.COMPATIBLE
    assert (Hub.hub_api(), Hub.hub_version(), Hub.is_blocked()) == (API_VERSION, "1.2.3", False)


def test_a_missing_api_only_warns(hub):
    assert heartbeat(hub) == Hub.LEGACY
    assert (Hub.hub_api(), Hub.hub_version(), Hub.is_blocked()) == (0, "", False)


def test_an_api_outside_the_range_is_blocked(hub, monkeypatch):
    monkeypatch.setattr("rueckgrat_client.utils.hub.API_MIN", 2)
    monkeypatch.setattr("rueckgrat_client.utils.hub.API_VERSION", 3)
    assert heartbeat(hub, api=1) == Hub.TOO_OLD and Hub.is_blocked()
    assert heartbeat(hub, api=2) == Hub.COMPATIBLE and not Hub.is_blocked()
    assert heartbeat(hub, api=3) == Hub.COMPATIBLE
    assert heartbeat(hub, api=4) == Hub.TOO_NEW and Hub.is_blocked()
    assert heartbeat(hub, api="three") == Hub.LEGACY      # not a number counts as none


def test_an_unreachable_hub_keeps_what_it_said_last(hub):
    heartbeat(hub, api=API_VERSION + 1, version="9.9.9")
    hub["data"] = None
    assert Hub.check_health() is False
    assert Hub.compatibility() == Hub.TOO_NEW and Hub.hub_version() == "9.9.9"


def test_a_blocked_hub_gets_no_login_and_no_websocket(hub):
    heartbeat(hub, api=API_VERSION + 1)
    assert "do not fit together" in Hub.login_user("someone", "secret")      # refused before anything is sent
    started = []
    Hub.websocket_client = SimpleNamespace(start=lambda token: started.append(token))
    asyncio.run(Hub._start_websocket("token"))
    Hub.refresh_token = "stored"
    assert asyncio.run(Hub.refresh_session()) is None and Hub.refresh_token == "stored"      # the session waits
    assert started == []


class FakePage:
    def __init__(self):
        self.shown = []
        self.tasks = []

    def show_dialog(self, control):
        self.shown.append(control)

    def run_task(self, handler, *args):
        self.tasks.append((handler, args))


@pytest.fixture
def chat(hub, monkeypatch):
    """what the compatibility check needs: a page and the told state, the dialog and the closing recorded"""
    app = SimpleNamespace(page=FakePage(), errors=[], closed=[], _update=SimpleNamespace(check="check"))
    app.checks = HubStartupChecks(app.page, app._update, lambda: "0.39.0")
    monkeypatch.setattr(MessageBox, "error", classmethod(lambda cls, page, message, title="": app.errors.append((title, message))))

    async def close_connection():
        app.closed.append(True)
    monkeypatch.setattr(Hub, "close_connection", close_connection)
    
    def check(**data):
        heartbeat(hub, **data)
        asyncio.run(app.checks._check_compatibility())
    app.check = check
    return app


def test_a_hub_without_api_gets_a_hint_once(chat):
    chat.check()
    chat.check()
    assert len(chat.page.shown) == 1 and not chat.errors and not chat.closed


def test_a_compatible_hub_gets_no_message(chat):
    chat.check(api=API_VERSION, version="0.39.0")
    assert not chat.page.shown and not chat.errors


def test_a_hub_too_new_gets_one_error_with_both_releases_and_the_connection_closes(chat):
    chat.check(api=API_VERSION + 1, version="0.40.0")
    chat.check(api=API_VERSION + 1, version="0.40.0")
    assert chat.closed == [True] and len(chat.errors) == 1
    assert chat.page.tasks == [("check", (True,))]      # #285 a look for the hub's release build right away
    title, message = chat.errors[0]
    assert title == "Incompatible hub"
    for text in (f"API {API_VERSION + 1}", "release 0.40.0", f"{API_MIN} to {API_VERSION}", "release 0.39.0", "Update the chat"):
        assert text in message


def test_a_hub_too_old_is_told_to_update_the_hub(chat, monkeypatch):
    monkeypatch.setattr("rueckgrat_client.utils.hub.API_MIN", 2)
    chat.check(api=1, version="0.38.0")
    assert "Update the hub" in chat.errors[0][1] and "release 0.38.0" in chat.errors[0][1]


def test_a_new_hub_is_told_again_and_a_fitting_hub_reconnects(chat, monkeypatch):
    chat.check(api=API_VERSION + 1)
    chat.checks.hub_changed()                       # the hub switch
    chat.check(api=API_VERSION + 1)
    assert len(chat.errors) == 2
    refreshed = []

    async def refresh_session():
        refreshed.append(True)
    monkeypatch.setattr(Hub, "refresh_session", refresh_session)
    monkeypatch.setattr(Hub, "has_stored_session", classmethod(lambda cls: True))
    chat.check(api=API_VERSION, version="0.39.0")
    assert refreshed == [True]


def test_the_release_is_the_first_heading_of_the_first_changelog(tmp_path):
    (tmp_path / "hub").mkdir()
    (tmp_path / "chat").mkdir()
    (tmp_path / "chat" / "changelog.md").write_text("Changelog\n=========\n\n0.39.0\n------\n\n- 0.1.2 is not a heading\n\n0.38.0\n------\n")
    assert Utils.release_version(tmp_path / "hub", None, tmp_path / "chat") == "0.39.0"
    assert Utils.release_version(tmp_path / "hub") == "unknown"
    assert Utils.release_version() == "unknown"


def test_the_changelog_of_this_checkout_has_a_release():
    from pathlib import Path
    assert Utils.release_version(Path(__file__).resolve().parents[3]) != "unknown"
