"""#273 the surveillance app lets only users with surveillance_allowed in: at the login, with a stored session and when the
session is refreshed. small tests of the app's flow: no window, the hub is a stand-in"""
import asyncio
from types import SimpleNamespace

import pytest

from rueckgrat_client.utils.hub import Hub
import app.main as surveillance
from app.main import SurveillanceApp, NO_ACCESS


class FakePage:
    def __init__(self):
        self.controls, self.title, self.padding, self.tasks = [], "", 0, []

    def run_task(self, handler, *args):
        self.tasks.append((handler, args))

    def update(self):
        pass


class Shown:
    """what the app shows: the cameras or the login (with the message it starts with)"""

    def __init__(self, message=""):
        self.message = message


class Cameras(Shown):
    def __init__(self, logout=None, on_settings=None):     # #286 the settings button
        super().__init__()


class Login(Shown):
    def __init__(self, login, message=""):
        super().__init__(message)


@pytest.fixture
def hub(monkeypatch):
    """a hub that knows one user with surveillance_allowed and one without, and what the app asked of it"""
    state = SimpleNamespace(logouts=0, allowed=False, refresh=True, stored=True)
    monkeypatch.setattr(surveillance, "CamerasPage", Cameras)
    monkeypatch.setattr(surveillance, "LoginView", Login)
    monkeypatch.setattr(Hub, "surveillance_allowed", False)
    monkeypatch.setattr(Hub, "refresh_token", "")
    monkeypatch.setattr(Hub, "token_time", 0.0)

    def login_user(cls, name, password):
        if password != "pw":
            return "wrong name or password"
        cls.surveillance_allowed = state.allowed
        return None

    async def logout(cls):
        state.logouts += 1
        cls.surveillance_allowed = False

    async def refresh_session(cls):
        if state.refresh:
            cls.surveillance_allowed = state.allowed
        return state.refresh

    monkeypatch.setattr(Hub, "login_user", classmethod(login_user))
    monkeypatch.setattr(Hub, "logout", classmethod(logout))
    monkeypatch.setattr(Hub, "refresh_session", classmethod(refresh_session))
    monkeypatch.setattr(Hub, "has_stored_session", classmethod(lambda cls: state.stored))
    return state


@pytest.fixture
def app(monkeypatch):
    app = SurveillanceApp(FakePage(), SimpleNamespace(has_config=lambda: True))

    async def trusted():
        pass

    async def no_loop():
        pass
    monkeypatch.setattr(app._checks, "check_trust", trusted)
    monkeypatch.setattr(app, "_refresh_loop", no_loop)
    monkeypatch.setattr(app, "_refresh_loop", no_loop)     # #285 no heartbeat to a hub
    return app


def shown(app):
    return app._page.controls[0]


def test_a_login_without_surveillance_access_is_refused_and_logged_out(hub, app):
    hub.allowed = False
    assert asyncio.run(app._login("ann", "pw")) == NO_ACCESS and hub.logouts == 1
    assert app._page.controls == []                                  # the login stays, the cameras were never shown


def test_a_login_with_surveillance_access_shows_the_cameras(hub, app):
    hub.allowed = True
    assert asyncio.run(app._login("ann", "pw")) is None and hub.logouts == 0
    assert isinstance(shown(app), Cameras)


def test_a_wrong_password_is_the_hubs_message_and_no_logout(hub, app):
    assert asyncio.run(app._login("ann", "bad")) == "wrong name or password" and hub.logouts == 0


def test_a_stored_session_without_surveillance_access_ends_at_the_login_with_the_reason(hub, app):
    hub.allowed = False
    asyncio.run(app._start())
    assert hub.logouts == 1 and isinstance(shown(app), Login) and shown(app).message == NO_ACCESS


def test_a_stored_session_with_surveillance_access_shows_the_cameras(hub, app):
    hub.allowed = True
    asyncio.run(app._start())
    assert hub.logouts == 0 and isinstance(shown(app), Cameras)


def test_no_session_or_a_refused_one_shows_the_login_and_an_unreachable_hub_the_cameras_page(hub, app):
    hub.stored = False
    asyncio.run(app._start())
    assert isinstance(shown(app), Login) and shown(app).message == "" and hub.logouts == 0
    hub.stored, hub.refresh = True, False
    asyncio.run(app._start())
    assert isinstance(shown(app), Login) and shown(app).message == ""
    hub.refresh = None                  # the hub did not answer: nothing is known about the user, not logged out for it
    asyncio.run(app._start())
    assert isinstance(shown(app), Cameras) and hub.logouts == 0


def test_the_access_taken_away_while_the_app_runs_is_noticed_at_the_next_refresh(hub, app, monkeypatch):
    hub.allowed = False
    monkeypatch.setattr(Hub, "refresh_token", "r")
    monkeypatch.setattr(Hub, "token_time", 0.0)
    sleeps = []

    async def sleep(seconds):
        sleeps.append(seconds)
        if len(sleeps) > 1:
            raise asyncio.CancelledError

    monkeypatch.setattr(surveillance.asyncio, "sleep", sleep)

    async def no_health(trust=True):
        pass
    monkeypatch.setattr(app._checks, "check_health", no_health)     # no heartbeat to a hub
    monkeypatch.setattr(app._checks, "heartbeat", no_health)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(SurveillanceApp._refresh_loop(app))        # the real one: the fixture made it a no-op
    assert hub.logouts == 1 and isinstance(shown(app), Login) and shown(app).message == NO_ACCESS


def test_the_login_view_starts_with_the_message_it_is_given():
    from app.ui.login_view import LoginView
    assert LoginView(None, NO_ACCESS)._error.value == NO_ACCESS and LoginView(None, NO_ACCESS)._error.visible
    assert not LoginView(None)._error.visible


def test_enter_in_name_or_password_logs_in(monkeypatch):
    from app.ui.login_view import LoginView
    from rueckgrat_client.common import Debounce
    calls = []

    async def login(name, password):
        calls.append((name, password))
        return None

    monkeypatch.setattr(Debounce, "COOLDOWN", 0)            # #282 the two enters here come faster than a person types
    view = LoginView(login)
    monkeypatch.setattr(view, "update", lambda: None)       # not on a page
    assert isinstance(view._name.on_submit, Debounce) and view._password.on_submit is view._name.on_submit
    view._name.value = " user1 "
    asyncio.run(view._name.on_submit(None))                 # a user without a password: Enter in Name
    view._password.value = "secret"
    asyncio.run(view._password.on_submit(None))
    assert calls == [("user1", ""), ("user1", "secret")]
