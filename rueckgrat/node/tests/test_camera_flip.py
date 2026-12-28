"""a camera mounted upside down (flip_upside_down): the camera turns its picture by 180 degrees itself, with its own
rotation setting. a Reolink through its HTTP API (GetIsp / SetIsp "rotation", mocked), other cameras through ONVIF
(video source configuration Rotate, mocked), and the node's POST /cameras/flip. the node turns no picture in software
any more: no PictureTurn, the live stream, stills and detection frames are not rotated"""
import importlib.util
import inspect
import xml.etree.ElementTree as ET

from fastapi.testclient import TestClient

import app.main as node_main
from app.common.camera.camera_credentials import CameraCredentials
from app.common.camera.camera_flips import CameraFlips
from app.common.camera.onvif_camera_flip import OnvifCameraFlip
from app.common.camera.onvif_client import OnvifClient
from app.common.camera.reolink_camera import ReolinkCamera
from app.common.camera.reolink_camera_flip import ReolinkCameraFlip
from app.utils import camera_relay, camera_watch, detection_settings, masked_live_stream
from app.utils.camera_relay import CameraRelay
from app.utils.ignore_zones import IgnoreZones
from app.utils.masked_live_stream import MaskedLiveStream

CAMERA = {"uid": "c1", "host": "192.168.2.170", "name": "Barn", "vendor": "Reolink", "model": "P437",
          "onvif_url": "http://192.168.2.170:8000/onvif/device_service"}


# ---------------------------------------------------------------- no software flip
def test_the_node_turns_no_picture_in_software_any_more():
    assert importlib.util.find_spec("app.utils.picture_turn") is None
    for module in (camera_relay, camera_watch, detection_settings, masked_live_stream):
        source = inspect.getsource(module)
        assert "PictureTurn" not in source and "picture_turn" not in source, module.__name__
        assert "PictureTurn" not in source and "hflip" not in source, module.__name__
    assert not hasattr(DetectionSettings := detection_settings.DetectionSettings, "flip_upside_down")
    zones = IgnoreZones([])
    command = MaskedLiveStream("rtsp://x", zones).command()
    assert "hflip" not in command[command.index("-vf") + 1] and "vflip" not in command[command.index("-vf") + 1]


# ---------------------------------------------------------------- Reolink
class FakeReolink:
    """a Reolink camera's /cgi-bin/api.cgi with ISP settings"""

    def __init__(self, rotation=0, has_rotation=True, ignore_set=False):
        self.requests = []
        self.isp = {"channel": 0, "bright": 128, "contrast": 130, "dayNight": "Auto", "mirroring": 0}
        if has_rotation:
            self.isp["rotation"] = rotation
        self.ignore_set = ignore_set

    def __call__(self, base, query, body):
        self.requests.append((base, query, body))
        cmd = body[0]["cmd"]
        if cmd == "Login":
            return [{"cmd": "Login", "code": 0, "value": {"Token": {"leaseTime": 3600, "name": "tok123"}}}]
        if cmd == "GetIsp":
            return [{"cmd": "GetIsp", "code": 0, "value": {"Isp": dict(self.isp)}}]
        if cmd == "SetIsp":
            if not self.ignore_set:
                self.isp = dict(body[0]["param"]["Isp"])
            return [{"cmd": "SetIsp", "code": 0, "value": {"rspCode": 200}}]
        return [{"cmd": cmd, "code": 0, "value": {"rspCode": 200}}]

    def sent(self):
        return [(b[0]["cmd"], b[0].get("action"), b[0].get("param")) for _, _, b in self.requests]


def reolink(monkeypatch, api):
    monkeypatch.setattr(ReolinkCamera, "_post", lambda self, base, query, body: api(base, query, body))
    monkeypatch.setattr(OnvifClient, "network_protocols", lambda self: {"https": (True, 443)})
    client = OnvifClient(CAMERA["onvif_url"], CameraCredentials("admin", "secret"))
    return ReolinkCameraFlip(CAMERA, client)


def test_reolink_reads_its_rotation(monkeypatch):
    api = FakeReolink(rotation=1)
    assert reolink(monkeypatch, api).get() is True
    assert ("GetIsp", 1, {"channel": 0}) in api.sent()
    assert [c for c, _, _ in api.sent()] == ["Login", "GetIsp", "Logout"]
    assert all(base == "https://192.168.2.170:443" for base, _, _ in api.requests)


def test_reolink_sets_its_rotation_and_keeps_the_other_isp_settings(monkeypatch):
    api = FakeReolink(rotation=0)
    control = reolink(monkeypatch, api)
    assert control.set(True) is True
    sets = [p for c, a, p in api.sent() if c == "SetIsp"]
    assert len(sets) == 1
    assert sets[0]["Isp"] == {"channel": 0, "bright": 128, "contrast": 130, "dayNight": "Auto", "mirroring": 0,
                             "rotation": 1}
    assert [c for c, _, _ in api.sent()] == ["Login", "GetIsp", "SetIsp", "GetIsp", "Logout"]
    assert control.set(False) is False
    assert api.isp["rotation"] == 0
    before = len(api.requests)
    assert control.set(False) is False                  # already so: nothing written
    assert "SetIsp" not in [c for c, _, _ in api.sent()[before:]]


def test_reolink_without_a_rotation_setting_or_that_ignores_it_is_not_supported(monkeypatch):
    control = reolink(monkeypatch, FakeReolink(has_rotation=False))
    assert control.get() is None and "no rotation setting" in control.detail()
    control = reolink(monkeypatch, FakeReolink(rotation=0, ignore_set=True))
    assert control.set(True) is False                   # still not turned: the node reports it as not supported


def test_reolink_says_when_http_and_https_are_disabled(monkeypatch):
    api = FakeReolink()
    monkeypatch.setattr(ReolinkCamera, "_post", lambda self, base, query, body: api(base, query, body))
    monkeypatch.setattr(OnvifClient, "network_protocols", lambda self: {"http": (False, 80), "https": (False, 443)})
    control = ReolinkCameraFlip(CAMERA, OnvifClient(CAMERA["onvif_url"], CameraCredentials("admin", "secret")))
    assert control.set(True) is None and api.requests == []
    assert "HTTP and HTTPS ports are disabled" in control.detail()


# ---------------------------------------------------------------- ONVIF
MEDIA = "http://www.onvif.org/ver10/media/wsdl"
SCHEMA = "http://www.onvif.org/ver10/schema"


class FakeOnvif:
    """an ONVIF camera's video source configuration"""

    def __init__(self, mode="OFF", rotate=True):
        self.mode, self.rotate = mode, rotate
        self.calls = []

    def __call__(self, url, body, secure=True):
        self.calls.append(body)
        if "GetCapabilities" in body:
            return ET.fromstring(f'<r xmlns:tt="{SCHEMA}"><tt:Media><tt:XAddr>http://cam/onvif/media</tt:XAddr></tt:Media></r>')
        if "GetVideoSourceConfigurations" in body:
            rotate = (f'<tt:Extension><tt:Rotate><tt:Mode>{self.mode}</tt:Mode><tt:Degree>180</tt:Degree></tt:Rotate>'
                      f'</tt:Extension>') if self.rotate else ""
            return ET.fromstring(
                f'<r xmlns:trt="{MEDIA}" xmlns:tt="{SCHEMA}"><trt:Configurations token="vsc0">'
                f'<tt:Name>vs</tt:Name><tt:UseCount>2</tt:UseCount><tt:SourceToken>vs0</tt:SourceToken>'
                f'<tt:Bounds x="0" y="0" width="1920" height="1080"/>{rotate}</trt:Configurations></r>')
        if "SetVideoSourceConfiguration" in body:
            root = ET.fromstring(f'<e xmlns:trt="{MEDIA}" xmlns:tt="{SCHEMA}">{body}</e>')   # the prefixes of the SOAP envelope
            modes = [e.text for e in root.iter() if e.tag.rsplit("}", 1)[-1] == "Mode"]
            self.mode = modes[0]
            self.set_body = body
            return ET.fromstring("<r/>")
        return None


def onvif(monkeypatch, fake):
    monkeypatch.setattr(OnvifClient, "_call", lambda self, url, body, secure=True: fake(url, body, secure))
    return OnvifClient("http://cam/onvif/device_service", CameraCredentials("admin", "secret"))


def test_onvif_reads_and_sets_the_video_source_rotation(monkeypatch):
    fake = FakeOnvif(mode="OFF")
    client = onvif(monkeypatch, fake)
    control = OnvifCameraFlip(client)
    assert control.get() is False
    assert control.set(True) is True and fake.mode == "ON"
    assert 'token="vsc0"' in fake.set_body and "ForcePersistence" in fake.set_body
    assert "Bounds" in fake.set_body and ">vs0<" in fake.set_body            # the rest of the configuration stays
    assert control.set(False) is False and fake.mode == "OFF"


def test_onvif_without_a_rotation_is_not_supported(monkeypatch):
    control = OnvifCameraFlip(onvif(monkeypatch, FakeOnvif(rotate=False)))
    assert control.get() is None and "no rotation setting" in control.detail()
    assert control.set(True) is None


def test_the_vendor_class_is_picked_like_for_deterrence(monkeypatch):
    client = OnvifClient(CAMERA["onvif_url"], CameraCredentials("admin", "secret"))
    assert isinstance(CameraFlips.for_camera(CAMERA, client), ReolinkCameraFlip)
    monkeypatch.setattr(OnvifClient, "device_information", lambda self: {"vendor": "REOLINK"})
    assert isinstance(CameraFlips.for_camera({"model": "P437"}, client), ReolinkCameraFlip)
    monkeypatch.setattr(OnvifClient, "device_information", lambda self: {"vendor": "TP-LINK"})
    assert isinstance(CameraFlips.for_camera({"model": "C100"}, client), OnvifCameraFlip)


# ---------------------------------------------------------------- the node's endpoint
def test_the_node_flip_route(monkeypatch):
    api = FakeReolink(rotation=0)
    monkeypatch.setattr(ReolinkCamera, "_post", lambda self, base, query, body: api(base, query, body))
    monkeypatch.setattr(OnvifClient, "network_protocols", lambda self: {"https": (True, 443)})
    monkeypatch.setattr(node_main, "_cameras", lambda: CameraRelay.__new__(CameraRelay))
    client = TestClient(node_main.app)
    body = {"camera": CAMERA, "username": "admin", "password": "secret"}
    assert client.post("/cameras/flip", json=body).json() == {"supported": True, "flipped": False, "detail": ""}
    assert client.post("/cameras/flip", json={**body, "flipped": True}).json()["flipped"] is True
    no_onvif = client.post("/cameras/flip", json={"camera": {"host": "1.2.3.4"}}).json()
    assert no_onvif["supported"] is False and no_onvif["flipped"] is None


def test_the_relay_has_no_flip_without_onvif():
    assert CameraRelay.__new__(CameraRelay).flip({"host": "1.2.3.4"}) is None
