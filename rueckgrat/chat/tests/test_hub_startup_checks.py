"""the chat and the surveillance app check the hub's certificate and its version with the same shared startup checks
(HubStartupChecks): at the start, right away on the first heartbeat and then every few seconds, and when the network
settings switch to another hub. no window, the hub is a stand-in"""
import asyncio
import inspect
from types import SimpleNamespace

import pytest

import app.main as chat_main
from rueckgrat_client.utils.hub import Hub
from rueckgrat_client.utils.hub_startup_checks import HubStartupChecks
from rueckgrat_client.utils.hub_trust import HubTrust


class FakePage:
    def __init__(self):
        self.tasks = []

    def run_task(self, handler, *args):
        self.tasks.append((handler, args))


class Calls(list):
    def checks(self, app):
        """records what the app asks of its shared checks, in order"""
        async def check_trust():
            self.append("trust")

        async def check_health():
            self.append("health")

        async def heartbeat(trust=True):
            self.append(("heartbeat", trust))

        app._checks = SimpleNamespace(check_trust=check_trust, check_health=check_health, heartbeat=heartbeat,
                                      hub_changed=lambda: self.append("hub changed"))
        return app


def chat_app():
    app = chat_main.App.__new__(chat_main.App)
    app.page = FakePage()
    app._current_name = "login"
    app.navigate = lambda name, **kwargs: None
    return app


def stop_after(monkeypatch, sleeps, count):
    async def sleep(seconds):
        sleeps.append(seconds)
        if len(sleeps) >= count:
            raise asyncio.CancelledError
    monkeypatch.setattr(chat_main.asyncio, "sleep", sleep)


def test_the_chat_start_checks_the_certificate_then_the_health_right_away_and_every_few_seconds(monkeypatch):
    calls, sleeps = Calls(), []
    app = calls.checks(chat_app())

    async def restore():
        calls.append("session")
    app._restore_session = restore
    monkeypatch.setattr(Hub, "has_stored_session", classmethod(lambda cls: False))
    monkeypatch.setattr(Hub, "refresh_token", "")
    stop_after(monkeypatch, sleeps, 2)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(app._start(True))
    assert calls == ["trust", "health", ("heartbeat", True)]
    assert sleeps == [HubStartupChecks.HEARTBEAT_SECONDS] * 2


def test_the_chat_hub_switch_checks_the_new_hubs_certificate_and_health(monkeypatch):
    calls = Calls()
    app = calls.checks(chat_app())
    asyncio.run(app._hub_switched())
    assert calls == ["hub changed", "trust", "health"]


def test_both_apps_build_the_shared_checks():
    source = inspect.getsource(chat_main.App.__init__)
    assert "HubStartupChecks(" in source
    assert not hasattr(chat_main.App, "_check_trust") and not hasattr(chat_main.App, "_check_compatibility")


def test_the_heartbeat_checks_a_pending_certificate_before_the_health(monkeypatch):
    order = []
    monkeypatch.setattr(Hub, "check_trust", classmethod(lambda cls: order.append("trust") or HubTrust.PINNED))
    monkeypatch.setattr(Hub, "hub_trust", classmethod(lambda cls: SimpleNamespace(pending=lambda: True)))
    monkeypatch.setattr(Hub, "check_health", classmethod(lambda cls: order.append("health")))
    monkeypatch.setattr(Hub, "compatibility", classmethod(lambda cls: Hub.UNKNOWN))

    async def update(urgent=False):
        pass
    checks = HubStartupChecks(FakePage(), SimpleNamespace(check=update), lambda: "0.0.0")
    asyncio.run(checks.heartbeat())
    assert order == ["trust", "health"]
