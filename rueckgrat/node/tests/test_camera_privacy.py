"""a Tapo camera's privacy mode follows the camera's enabled switch: TapoCameraPrivacy switches it through Tapo's local
API (pytapo, mocked), with admin and the stored TP-Link cloud password first, else the camera account. other cameras
(a Reolink) have no privacy mode. the node's POST /cameras/privacy"""
import sys
import types

import pytest
from fastapi.testclient import TestClient

import app.main as node_main
from app.common.camera.camera_privacies import CameraPrivacies
from app.common.camera.tapo_camera_privacy import TapoCameraPrivacy
from app.utils.camera_relay import CameraRelay

TAPO = {"uid": "t1", "host": "192.168.2.180", "name": "Baby", "vendor": "TP-Link", "model": "C100",
        "onvif_url": "http://192.168.2.180:2020/onvif/device_service"}
REOLINK = {"uid": "c1", "host": "192.168.2.170", "name": "Barn", "vendor": "Reolink", "model": "P437",
           "onvif_url": "http://192.168.2.170:8000/onvif/device_service"}


class FakeTapo:
    """pytapo's Tapo: a privacy mode, and logins that work"""
    instances = []
    accepted = None         # None: every login works, else the set of (user, password) that work
    ignore_set = False

    def __init__(self, host, user, password, cloudPassword=""):
        self.host, self.user, self.password, self.cloud_password = host, user, password, cloudPassword
        self.calls = []
        FakeTapo.instances.append(self)
        if FakeTapo.accepted is not None and (user, password) not in FakeTapo.accepted:
            raise Exception("Invalid authentication data")
        self.state = FakeTapo.state

    def getPrivacyMode(self):
        self.calls.append("get")
        return {".name": "lens_mask_info", "enabled": "on" if self.state else "off"}

    def setPrivacyMode(self, enabled):
        self.calls.append(("set", enabled))
        if not FakeTapo.ignore_set:
            FakeTapo.state = bool(enabled)
            self.state = bool(enabled)
        return {"error_code": 0}


@pytest.fixture
def pytapo(monkeypatch):
    FakeTapo.instances, FakeTapo.accepted, FakeTapo.ignore_set, FakeTapo.state = [], None, False, False
    module = types.ModuleType("pytapo")
    module.Tapo = FakeTapo
    monkeypatch.setitem(sys.modules, "pytapo", module)
    return FakeTapo


def logins():
    return [(t.user, t.password, t.cloud_password) for t in FakeTapo.instances]


# ---------------------------------------------------------------- matching
def test_tapo_cameras_are_recognised():
    assert TapoCameraPrivacy.matches(TAPO, {})
    assert TapoCameraPrivacy.matches({"name": "Baby", "model": "C100"}, {})
    assert TapoCameraPrivacy.matches({"name": "Baby"}, {"vendor": "TP-LINK", "model": "C210"})
    assert TapoCameraPrivacy.matches({"vendor": "Tapo"}, {})
    assert not TapoCameraPrivacy.matches(REOLINK, {})
    assert not TapoCameraPrivacy.matches({"name": "Front door", "model": "P437"}, {"vendor": "REOLINK"})


def test_the_vendor_class_is_picked_or_none(pytapo, monkeypatch):
    from app.common.camera.onvif_client import OnvifClient
    assert isinstance(CameraPrivacies.for_camera(TAPO, None), TapoCameraPrivacy)
    assert CameraPrivacies.for_camera(REOLINK, None) is None
    monkeypatch.setattr(OnvifClient, "device_information", lambda self: {"vendor": "TP-LINK", "model": "C100"})
    client = OnvifClient(TAPO["onvif_url"])
    assert isinstance(CameraPrivacies.for_camera({"host": "192.168.2.180"}, client), TapoCameraPrivacy)
    monkeypatch.setattr(OnvifClient, "device_information", lambda self: {"vendor": "REOLINK"})
    assert CameraPrivacies.for_camera({"host": "192.168.2.170"}, client) is None


# ---------------------------------------------------------------- switching
def test_the_cloud_password_logs_in_as_admin_first(pytapo):
    control = TapoCameraPrivacy(TAPO, None, "camuser", "campass", "cloudpass")
    assert control.set_privacy_mode(True) is True
    assert logins() == [("admin", "cloudpass", "cloudpass")]
    assert FakeTapo.instances[0].host == "192.168.2.180"
    assert FakeTapo.instances[0].calls == ["get", ("set", True), "get"]


def test_the_camera_account_is_tried_when_the_cloud_password_is_refused_or_missing(pytapo):
    FakeTapo.accepted = {("camuser", "campass")}
    control = TapoCameraPrivacy(TAPO, None, "camuser", "campass", "cloudpass")
    assert control.set_privacy_mode(True) is True
    assert logins() == [("admin", "cloudpass", "cloudpass"), ("camuser", "campass", "cloudpass")]
    FakeTapo.instances = []
    FakeTapo.accepted = None
    control = TapoCameraPrivacy(TAPO, None, "camuser", "campass")
    assert control.set_privacy_mode(False) is False
    assert logins() == [("camuser", "campass", "")]


def test_reading_and_setting_the_privacy_mode(pytapo):
    FakeTapo.state = True
    control = TapoCameraPrivacy(TAPO, None, "camuser", "campass")
    assert control.get_privacy_mode() is True
    assert control.set_privacy_mode(True) is True
    assert ("set", True) not in FakeTapo.instances[-1].calls        # already on: nothing written
    assert control.set_privacy_mode(False) is False


def test_a_refused_login_or_an_ignored_change_is_not_supported(pytapo):
    FakeTapo.accepted = set()
    control = TapoCameraPrivacy(TAPO, None, "camuser", "campass")
    assert control.set_privacy_mode(True) is None and "refused the login" in control.detail()
    FakeTapo.accepted = None
    FakeTapo.ignore_set = True
    control = TapoCameraPrivacy(TAPO, None, "camuser", "campass")
    assert control.set_privacy_mode(True) is None and "did not take" in control.detail()


def test_without_pytapo_it_is_not_supported(monkeypatch):
    monkeypatch.setitem(sys.modules, "pytapo", None)
    control = TapoCameraPrivacy(TAPO, None, "camuser", "campass")
    assert control.set_privacy_mode(True) is None and "pytapo is not installed" in control.detail()


def test_failures_never_raise_or_tell_the_password(pytapo, caplog, monkeypatch):
    def broken(*args, **kwargs):
        raise RuntimeError("secret-cloud-password")
    monkeypatch.setattr(FakeTapo, "getPrivacyMode", broken)
    control = TapoCameraPrivacy(TAPO, None, "camuser", "campass", "secret-cloud-password")
    assert control.get_privacy_mode() is None
    assert "secret-cloud-password" not in control.detail()
    assert "secret-cloud-password" not in caplog.text


# ---------------------------------------------------------------- the node's endpoint
def test_the_node_privacy_route(pytapo, monkeypatch):
    monkeypatch.setattr(node_main, "_cameras", lambda: CameraRelay.__new__(CameraRelay))
    client = TestClient(node_main.app)
    body = {"camera": TAPO, "username": "camuser", "password": "campass", "cloud_password": "cloudpass"}
    assert client.post("/cameras/privacy", json=body).json() == {"supported": True, "privacy": False, "detail": ""}
    assert client.post("/cameras/privacy", json={**body, "privacy": True}).json()["privacy"] is True
    assert logins()[0] == ("admin", "cloudpass", "cloudpass")
    other = client.post("/cameras/privacy", json={"camera": REOLINK, "username": "admin", "password": "x",
                                                  "privacy": True}).json()
    assert other == {"supported": False, "privacy": None, "detail": "the camera has no privacy mode"}
