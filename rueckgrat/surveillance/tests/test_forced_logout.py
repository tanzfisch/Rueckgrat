"""the hub logs a user out when their access changes: their access token is refused (401) and their refresh token is gone.
the surveillance app finds out within a minute: a 401 empties the access token, the refresh loop then asks for a new
session, is refused and shows the login"""
import asyncio
from types import SimpleNamespace

import pytest

from rueckgrat_client.utils.hub import Hub
import app.main as surveillance
from app.main import SurveillanceApp


def test_a_401_empties_the_access_token(monkeypatch):
    monkeypatch.setattr(Hub, "access_token", "old")
    monkeypatch.setattr(Hub, "url", "https://hub", raising=False)
    monkeypatch.setattr(Hub, "server_cert", "")
    answer = SimpleNamespace(status_code=401, reason="Unauthorized")
    assert Hub._json(lambda *args, **kwargs: answer, "/cameras") is None
    assert Hub.access_token == ""
    monkeypatch.setattr(Hub, "access_token", "kept")
    assert Hub._json(lambda *args, **kwargs: SimpleNamespace(status_code=403, reason="Forbidden"), "/cameras") is None
    assert Hub.access_token == "kept"      # only a refused token


def test_the_refresh_loop_does_not_wait_for_the_token_to_age_once_the_hub_refused_it(monkeypatch):
    shown, refreshes, sleeps = [], [], []

    async def refresh_session(cls):
        refreshes.append(1)
        return False                       # the hub dropped the user's refresh token

    async def sleep(seconds):
        sleeps.append(seconds)
        if len(sleeps) > 1:
            raise asyncio.CancelledError

    monkeypatch.setattr(Hub, "refresh_token", "r")
    monkeypatch.setattr(Hub, "access_token", "")
    monkeypatch.setattr(Hub, "token_time", 1e12)      # a fresh token by the clock
    monkeypatch.setattr(Hub, "refresh_session", classmethod(refresh_session))
    monkeypatch.setattr(surveillance, "LoginView", lambda login, message="": ("login", message))
    monkeypatch.setattr(surveillance.asyncio, "sleep", sleep)
    async def no_update():
        pass

    async def heartbeat(trust=True):
        pass
    app = SimpleNamespace(_show=shown.append, _login=None, _checks=SimpleNamespace(check_health=no_update, heartbeat=heartbeat))
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(SurveillanceApp._refresh_loop(app))
    assert refreshes == [1] and shown == [("login", "")]

