"""#310 camera spotlight/floodlight and siren deterrence via OnvifClient and CameraRelay"""
import xml.etree.ElementTree as ET

from app.common.camera.onvif_client import OnvifClient
from app.common.camera.camera_credentials import CameraCredentials
from app.utils.camera_relay import CameraRelay


def test_onvif_relay_deterrence_triggers_spotlight_and_siren(monkeypatch):
    calls = []

    def fake_call(self, url, body, secure=True):
        calls.append(body)
        if "GetRelayOutputs" in body:
            return ET.fromstring(
                '<r><RelayOutputs token="relay_spot"/><RelayOutputs token="relay_siren"/></r>'
            )
        if "SetRelayOutputState" in body:
            return ET.fromstring("<r><SetRelayOutputStateResponse/></r>")
        return None

    monkeypatch.setattr(OnvifClient, "_call", fake_call)
    client = OnvifClient("http://192.168.1.50/onvif/device_service", CameraCredentials("admin", "secret"))
    res = client.trigger_deterrence(spotlight=True, siren=True, active=True)
    assert res["supported"] is True and res["spotlight"] is True and res["siren"] is True
    assert any("relay_spot" in c and "active" in c for c in calls)
    assert any("relay_siren" in c and "active" in c for c in calls)


def test_onvif_deterrence_graceful_when_unsupported(monkeypatch):
    monkeypatch.setattr(OnvifClient, "_call", lambda self, url, body, secure=True: None)
    client = OnvifClient("http://192.168.1.50/onvif/device_service", CameraCredentials("admin", "secret"))
    res = client.trigger_deterrence(spotlight=True, siren=True, active=True)
    assert res["supported"] is False and res["spotlight"] is False and res["siren"] is False


def test_camera_relay_deterrence_returns_none_without_onvif():
    relay = CameraRelay()
    assert relay.deterrence({"uid": "c1", "name": "Porch", "host": "192.168.1.10"}) is None
