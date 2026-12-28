"""the surveillance app checks the hub's certificate and its version with the same shared startup checks as the chat
(HubStartupChecks): the certificate at the start, the health (version, update) right away and then every few seconds,
and when the network settings switch to another hub. no window, the hub is a stand-in"""
import asyncio
import inspect
from types import SimpleNamespace

import pytest

import app.main as surveillance
from app.main import SurveillanceApp
from rueckgrat_client.utils.hub import Hub
from rueckgrat_client.utils.hub_startup_checks import HubStartupChecks


class FakePage:
    def __init__(self):
        self.controls, self.title, self.padding, self.tasks = [], "", 0, []

    def run_task(self, handler, *args):
        self.tasks.append((handler, args))

    def update(self):
        pass


def record(app, calls):
    async def check_trust():
        calls.append("trust")

    async def check_health():
        calls.append("health")

    async def heartbeat(trust=True):
        calls.append(("heartbeat", trust))

    app._checks = SimpleNamespace(check_trust=check_trust, check_health=check_health, heartbeat=heartbeat,
                                  hub_changed=lambda: calls.append("hub changed"))


def test_the_surveillance_app_builds_the_shared_checks():
    app = SurveillanceApp(FakePage(), SimpleNamespace(has_config=lambda: True))
    assert isinstance(app._checks, HubStartupChecks)
    assert app._page.tasks[0][0] == app._start
    assert not hasattr(SurveillanceApp, "_trusted")     # no certificate dialogs of its own any more


def test_the_start_checks_the_certificate_first_and_the_health_right_away(monkeypatch):
    calls, sleeps = [], []
    app = SurveillanceApp(FakePage(), SimpleNamespace(has_config=lambda: True))
    record(app, calls)
    monkeypatch.setattr(Hub, "has_stored_session", classmethod(lambda cls: False))
    monkeypatch.setattr(Hub, "refresh_token", "")
    monkeypatch.setattr(surveillance, "LoginView", lambda login, message="": "login")

    async def sleep(seconds):
        sleeps.append(seconds)
        calls.append("sleep")
        if len(sleeps) >= 2:
            raise asyncio.CancelledError
    monkeypatch.setattr(surveillance.asyncio, "sleep", sleep)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(app._start())
    assert calls == ["trust", "health", "sleep", ("heartbeat", True), "sleep"]
    assert sleeps == [HubStartupChecks.HEARTBEAT_SECONDS] * 2


def test_the_hub_switch_checks_the_new_hubs_certificate_and_health(monkeypatch):
    calls = []
    app = SurveillanceApp(FakePage(), SimpleNamespace(has_config=lambda: True))
    record(app, calls)
    monkeypatch.setattr(surveillance, "LoginView", lambda login, message="": "login")
    asyncio.run(app._hub_switched())
    assert calls == ["hub changed", "trust", "health"]


def test_back_from_the_settings_asks_a_forgotten_certificate_again(monkeypatch):
    calls = []
    app = SurveillanceApp(FakePage(), SimpleNamespace(has_config=lambda: True))
    record(app, calls)
    monkeypatch.setattr(Hub, "hub_trust", classmethod(lambda cls: SimpleNamespace(pending=lambda: True)))
    monkeypatch.setattr(Hub, "access_token", "")
    monkeypatch.setattr(Hub, "has_stored_session", classmethod(lambda cls: False))
    monkeypatch.setattr(surveillance, "LoginView", lambda login, message="": "login")
    asyncio.run(app._close_settings())
    assert calls == ["trust"]
