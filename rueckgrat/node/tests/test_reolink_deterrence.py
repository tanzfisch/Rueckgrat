"""#310 camera spotlight and siren: the vendor class per camera, and Reolink through its official HTTP API (mocked)"""
import json
import xml.etree.ElementTree as ET

from app.common.camera import reolink_camera_deterrence
from app.common.camera.camera_deterrences import CameraDeterrences
from app.common.camera.camera_credentials import CameraCredentials
from app.common.camera.onvif_camera_deterrence import OnvifCameraDeterrence
from app.common.camera.onvif_client import OnvifClient
from app.common.camera.reolink_camera_deterrence import ReolinkCameraDeterrence


class FakeApi:
    """a Reolink camera's /cgi-bin/api.cgi: records the requests, answers Login with a token"""

    def __init__(self, fail_first_with_login_required=False):
        self.requests = []
        self.fail_first = fail_first_with_login_required

    def __call__(self, base, query, body):
        self.requests.append((base, query, body))
        cmd = body[0]["cmd"]
        if cmd == "Login":
            return [{"cmd": "Login", "code": 0, "value": {"Token": {"leaseTime": 3600, "name": "tok123"}}}]
        if self.fail_first:
            self.fail_first = False
            return [{"cmd": cmd, "code": 1, "error": {"rspCode": -6, "detail": "please login first"}}]
        return [{"cmd": cmd, "code": 0, "value": {"rspCode": 200}}]


def reolink(monkeypatch, protocols, api):
    monkeypatch.setattr(ReolinkCameraDeterrence, "_post", lambda self, base, query, body: api(base, query, body))
    monkeypatch.setattr(OnvifClient, "network_protocols", lambda self: protocols)
    client = OnvifClient("http://192.168.2.170:8000/onvif/device_service", CameraCredentials("admin", "secret"))
    return ReolinkCameraDeterrence({"host": "192.168.2.170", "model": "P437"}, client)


def commands(api):
    return [(q, b[0].get("param")) for _, q, b in api.requests]


def test_reolink_uses_https_on_the_port_the_camera_reports_and_logs_in_for_a_token(monkeypatch):
    api = FakeApi()
    control = reolink(monkeypatch, {"http": (False, 80), "https": (True, 8443)}, api)
    assert control.set(True, True, True) == (True, True, ["reolink spotlight on", "reolink siren on"])
    assert all(base == "https://192.168.2.170:8443" for base, _, _ in api.requests)
    sent = commands(api)
    assert sent[0][0] == "cmd=Login" and sent[0][1]["User"]["Version"] == "0"
    assert ("cmd=SetWhiteLed&token=tok123", {"WhiteLed": {"channel": 0, "state": 1}}) in sent
    siren = [p for q, p in sent if q == "cmd=AudioAlarmPlay&token=tok123"][0]
    assert siren["alarm_mode"] == "times" and siren["times"] > 0
    assert sent[-1][0] == "cmd=Logout&token=tok123"
    assert not any("secret" in q for q, _ in sent)          # the password is only in the Login body


def test_reolink_switches_spotlight_and_siren_off(monkeypatch):
    api = FakeApi()
    control = reolink(monkeypatch, {"http": (True, 8080), "https": (False, 443)}, api)
    spot_ok, siren_ok, _ = control.set(True, True, False)
    assert spot_ok and siren_ok
    assert all(base == "http://192.168.2.170:8080" for base, _, _ in api.requests)
    sent = commands(api)
    assert ("cmd=SetWhiteLed&token=tok123", {"WhiteLed": {"channel": 0, "state": 0}}) in sent
    assert ("cmd=AudioAlarmPlay&token=tok123", {"alarm_mode": "manul", "manual_switch": 0, "channel": 0}) in sent


def test_reolink_says_when_http_and_https_are_disabled(monkeypatch):
    api = FakeApi()
    control = reolink(monkeypatch, {"http": (False, 80), "https": (False, 443), "rtsp": (True, 554)}, api)
    spot_ok, siren_ok, details = control.set(True, True, True)
    assert not spot_ok and not siren_ok and api.requests == []
    assert "HTTP and HTTPS ports are disabled" in details[0]


def test_reolink_logs_in_again_when_the_token_is_not_accepted(monkeypatch):
    api = FakeApi(fail_first_with_login_required=True)
    control = reolink(monkeypatch, {"https": (True, 443)}, api)
    assert control.set(True, False, True)[0] is True
    assert [b[0]["cmd"] for _, _, b in api.requests] == ["Login", "SetWhiteLed", "Login", "SetWhiteLed", "Logout"]


def test_vendor_classes_are_picked_by_the_camera_or_its_onvif_maker(monkeypatch):
    client = OnvifClient("http://192.168.2.170:8000/onvif/device_service", CameraCredentials("admin", "secret"))
    monkeypatch.setattr(OnvifClient, "device_information", lambda self: {"vendor": "REOLINK", "model": "P437"})
    assert isinstance(CameraDeterrences.for_camera({"model": "P437"}, client), ReolinkCameraDeterrence)
    assert isinstance(CameraDeterrences.for_camera({"model": "ReolinkVideoDoorbellPoE"}, client), ReolinkCameraDeterrence)
    monkeypatch.setattr(OnvifClient, "device_information", lambda self: {"vendor": "TP-LINK", "model": "C100"})
    assert isinstance(CameraDeterrences.for_camera({"model": "C100"}, client), OnvifCameraDeterrence)


def test_trigger_deterrence_uses_the_vendor_class(monkeypatch):
    api = FakeApi()
    monkeypatch.setattr(ReolinkCameraDeterrence, "_post", lambda self, base, query, body: api(base, query, body))
    monkeypatch.setattr(OnvifClient, "network_protocols", lambda self: {"https": (True, 443)})
    monkeypatch.setattr(OnvifClient, "device_information", lambda self: {"vendor": "REOLINK"})
    monkeypatch.setattr(OnvifClient, "_call", lambda self, url, body, secure=True: None)
    client = OnvifClient("http://192.168.2.114:8000/onvif/device_service", CameraCredentials("admin", "secret"))
    res = client.trigger_deterrence(spotlight=True, siren=False, active=True, camera={"host": "192.168.2.114"})
    assert res["supported"] is True and res["spotlight"] is True
    assert json.dumps(api.requests).count("SetWhiteLed") >= 1
