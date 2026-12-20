"""#265 websearch location in chat: Hub API methods, AndroidLocation service, and LocationPreference UI"""
import asyncio
import types

import flet as ft
import pytest

from app.ui.settings_page import LocationPreference
from app.utils import android_location as android_location_mod
from app.utils.android_location import AndroidLocation
from rueckgrat_client.utils.hub import Hub


class _FakeResponse:
    def __init__(self, status_code: int, payload: dict):
        self.status_code = status_code
        self._payload = payload
        self.reason = "OK" if status_code == 200 else "ERR"

    def json(self):
        return self._payload


def test_hub_location_endpoints(monkeypatch):
    Hub.url = "https://hub.example"
    Hub.access_token = "tok"
    Hub.server_cert = True
    calls = []

    def fake_get(url, **kwargs):
        calls.append(("GET", url, kwargs.get("json")))
        return _FakeResponse(200, {"location": "Auckland, NZ", "source": "setting", "device_location": "Palmerston North, NZ"})

    def fake_put(url, **kwargs):
        calls.append(("PUT", url, kwargs.get("json")))
        if url.endswith("/device_location"):
            return _FakeResponse(200, {"status": "ok", "location": "Palmerston North, NZ"})
        return _FakeResponse(200, {"status": "ok", "location": "Wellington, NZ", "source": "setting"})

    def fake_delete(url, **kwargs):
        calls.append(("DELETE", url, kwargs.get("json")))
        return _FakeResponse(200, {"status": "ok"})

    monkeypatch.setattr("rueckgrat_client.utils.hub.requests.get", fake_get)
    monkeypatch.setattr("rueckgrat_client.utils.hub.requests.put", fake_put)
    monkeypatch.setattr("rueckgrat_client.utils.hub.requests.delete", fake_delete)

    assert Hub.get_location() == {
        "location": "Auckland, NZ",
        "source": "setting",
        "device_location": "Palmerston North, NZ",
    }
    assert Hub.set_location("Wellington, NZ") is None
    assert calls[-1] == ("PUT", "https://hub.example/users/me/location", {"location": "Wellington, NZ"})

    assert Hub.set_location(None) is None
    assert calls[-1] == ("DELETE", "https://hub.example/users/me/location", None)

    assert Hub.set_device_location(-40.35, 175.61) == ("Palmerston North, NZ", None)
    assert calls[-1] == ("PUT", "https://hub.example/users/me/device_location", {"latitude": -40.35, "longitude": 175.61})

    assert Hub.clear_device_location() is None
    assert calls[-1] == ("DELETE", "https://hub.example/users/me/device_location", None)


class _FakePermission:
    DENIED = "denied"
    DENIED_FOREVER = "deniedForever"
    WHILE_IN_USE = "whileInUse"
    ALWAYS = "always"


class _FakeAccuracy:
    LOW = "low"


class _FakeFG:
    GeolocatorPermissionStatus = _FakePermission
    GeolocatorPositionAccuracy = _FakeAccuracy

    class GeolocatorConfiguration:
        def __init__(self, accuracy=None):
            self.accuracy = accuracy

    def __init__(self, service):
        self._service = service

    def Geolocator(self):
        return self._service


class _FakeGeoService:
    def __init__(self, enabled=True, status="whileInUse", requested_status="whileInUse", last_known=None, current=None):
        self.enabled = enabled
        self.status = status
        self.requested_status = requested_status
        self.last_known = last_known
        self.current = current
        self.request_calls = 0
        self.current_calls = 0

    async def is_location_service_enabled(self):
        return self.enabled

    async def get_permission_status(self):
        return self.status

    async def request_permission(self):
        self.request_calls += 1
        self.status = self.requested_status
        return self.status

    async def get_last_known_position(self):
        return self.last_known

    async def get_current_position(self, configuration=None):
        self.current_calls += 1
        return self.current


class _FakePage:
    def __init__(self, platform):
        self.platform = platform
        self.services = []

    def update(self):
        pass

    def run_task(self, fn, *args):
        pass


def test_android_location_desktop_unavailable(monkeypatch):
    monkeypatch.setattr(Hub, "register_session_change", lambda cb: None)
    AndroidLocation.attach(_FakePage(ft.PagePlatform.LINUX))
    assert not AndroidLocation.is_available()
    loc, err = asyncio.run(AndroidLocation.refresh())
    assert loc == "" and err is not None


def test_android_location_fetches_and_throttles(monkeypatch):
    monkeypatch.setattr(Hub, "register_session_change", lambda cb: None)
    pos_last = types.SimpleNamespace(latitude=-40.35, longitude=175.61)
    pos_curr = types.SimpleNamespace(latitude=-36.85, longitude=174.76)
    service = _FakeGeoService(status=_FakePermission.DENIED, requested_status=_FakePermission.WHILE_IN_USE,
                              last_known=pos_last, current=pos_curr)
    monkeypatch.setattr(android_location_mod, "fg", _FakeFG(service))

    sent = []
    def fake_set_device_location(lat, lon):
        sent.append((lat, lon))
        return ("Palmerston North, New Zealand", None)
    monkeypatch.setattr(Hub, "set_device_location", fake_set_device_location)

    AndroidLocation.attach(_FakePage(ft.PagePlatform.ANDROID))
    assert AndroidLocation.is_available()

    # asks permission once, uses last known position, sends to hub
    loc, err = asyncio.run(AndroidLocation.refresh(ask_permission=True, force=False))
    assert (loc, err) == ("Palmerston North, New Zealand", None)
    assert service.request_calls == 1
    assert sent == [(-40.35, 175.61)]

    # throttled on immediate non-forced repeat
    loc2, err2 = asyncio.run(AndroidLocation.refresh(ask_permission=False, force=False))
    assert (loc2, err2) == ("", None)
    assert len(sent) == 1

    # force=True reads fresh current position
    loc3, err3 = asyncio.run(AndroidLocation.refresh(ask_permission=True, force=True))
    assert (loc3, err3) == ("Palmerston North, New Zealand", None)
    assert service.current_calls == 1
    assert sent[-1] == (-36.85, 174.76)


def test_android_location_handles_disabled_and_denied(monkeypatch):
    monkeypatch.setattr(Hub, "register_session_change", lambda cb: None)
    service = _FakeGeoService(enabled=False)
    monkeypatch.setattr(android_location_mod, "fg", _FakeFG(service))
    AndroidLocation.attach(_FakePage(ft.PagePlatform.ANDROID))

    loc, err = asyncio.run(AndroidLocation.refresh(ask_permission=True, force=True))
    assert loc == "" and "turned off" in err

    service.enabled = True
    service.status = _FakePermission.DENIED
    service.requested_status = _FakePermission.DENIED
    loc, err = asyncio.run(AndroidLocation.refresh(ask_permission=True, force=True))
    assert loc == "" and "permission" in err.lower()


def test_location_preference_ui(monkeypatch):
    state = {"location": "Palmerston North, New Zealand", "source": "device", "device_location": "Palmerston North, New Zealand"}
    shown = []

    monkeypatch.setattr(Hub, "get_location", lambda: dict(state))
    def fake_set_location(val):
        if val:
            state["location"] = val
            state["source"] = "setting"
        else:
            state["location"] = state["device_location"]
            state["source"] = "device" if state["device_location"] else ""
        return None
    monkeypatch.setattr(Hub, "set_location", fake_set_location)
    monkeypatch.setattr("app.ui.settings_page.MessageBox.show", lambda page, text, title="": shown.append((title, text)))
    monkeypatch.setattr(AndroidLocation, "is_available", lambda: False)

    pref = LocationPreference()
    assert "Using phone location: Palmerston North, New Zealand" in pref._status.value
    assert not any(isinstance(c, ft.Button) and c.content == "use phone location" for c in pref.controls)

    # no per-section save button: saved via the Preferences page's single Save button
    assert not any(isinstance(c, ft.Button) and c.content == "save location" for c in pref.controls)

    # save manual override
    pref._location_edit.value = "Auckland, New Zealand"
    assert pref.has_unsaved_changes() is True
    assert pref.save() is True
    assert pref.has_unsaved_changes() is False
    assert "Manual location: Auckland, New Zealand (phone: Palmerston North, New Zealand)" == pref._status.value

    # clear manual override -> marks dirty, saved with Save -> falls back to phone location
    pref.on_click_clear()
    assert pref.has_unsaved_changes() is True
    assert pref.save() is True
    assert pref.has_unsaved_changes() is False
    assert "Using phone location: Palmerston North, New Zealand" == pref._status.value

    # on Android, the phone location button is present
    monkeypatch.setattr(AndroidLocation, "is_available", lambda: True)
    pref_android = LocationPreference()
    button_labels = [getattr(c, "content", None) or getattr(c, "text", None) for c in pref_android.controls if isinstance(c, ft.Button)]
    assert "use phone location" in button_labels
