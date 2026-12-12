"""#273 the cameras in the hub's db and the CameraBroker with a fake camera relay node"""
import json

import pytest

from app.utils.db import ChatDB
from app.utils.camera_broker import CameraBroker

LOGIN = ("viewer", "pw-never-listed")


@pytest.fixture
def db(tmp_path):
    db = ChatDB(str(tmp_path / "chat.db"))
    db.create_user("ann", "x")
    db.create_user("bob", "x")
    return db


def uid(db, name):
    return db.get_user_id(name)


FOUND = [
    {"uid": "urn:uuid:door", "host": "10.0.0.5", "name": "Door", "vendor": "ACME", "model": "C1",
     "onvif_url": "http://10.0.0.5/onvif/device_service", "rtsp_port": 0, "found_by": ["onvif", "port_probe"]},
    {"uid": "host:10.0.0.6", "host": "10.0.0.6", "name": "", "vendor": "", "model": "", "onvif_url": "", "rtsp_port": 554,
     "found_by": ["port_probe"]},
]


def test_save_cameras_inserts_then_updates_and_keeps_label_and_login(db):
    ann = uid(db, "ann")
    first = db.save_cameras(ann, FOUND)
    assert len(first) == 2
    assert db.update_camera(first[0], label="Front door", username=LOGIN[0], password=LOGIN[1])
    # the second scan: the address based camera now tells its ONVIF id, the first one moved to another address
    again = db.save_cameras(ann, [{**FOUND[0], "host": "10.0.0.15", "name": ""},
                                  {**FOUND[1], "uid": "urn:uuid:yard", "onvif_url": "http://10.0.0.6/onvif/device_service"}])
    assert again == first
    cameras = {c["id"]: c for c in db.get_cameras()}
    assert cameras[first[0]]["name"] == "Front door" and cameras[first[0]]["host"] == "10.0.0.15" and cameras[first[0]]["has_login"]
    assert db.camera_source(first[1])["camera"]["uid"] == "urn:uuid:yard"
    assert db.camera_source(first[0])["camera"]["name"] == "Door"     # an empty name found later does not wipe it


def test_listings_never_hold_the_login(db):
    ann = uid(db, "ann")
    camera_id = db.save_cameras(ann, FOUND[:1])[0]
    db.update_camera(camera_id, username=LOGIN[0], password=LOGIN[1])
    db.set_camera_streams(camera_id, [{"kind": "main", "url": "rtsp://10.0.0.5/main", "codec": "H264", "width": 1920, "height": 1080}], "ok")
    listed = json.dumps([db.get_cameras(), db.get_camera(camera_id)])
    assert LOGIN[0] not in listed and LOGIN[1] not in listed and "rtsp://" not in listed
    assert db.get_camera(camera_id)["streams"] == [{"kind": "main", "codec": "H264", "width": 1920, "height": 1080}]
    assert db.camera_source(camera_id)["password"] == LOGIN[1]


def test_cameras_are_shared_and_a_rescan_by_another_user_adds_none(db):
    ann, bob = uid(db, "ann"), uid(db, "bob")
    camera_id = db.save_cameras(ann, FOUND[:1])[0]
    assert db.get_camera(camera_id)["host"] == "10.0.0.5" and db.camera_source(camera_id)["camera"]["uid"] == "urn:uuid:door"
    assert db.update_camera(camera_id, label="Front door") and db.get_camera(camera_id)["name"] == "Front door"
    # bob scans the same camera (same uid, then the same address under an address based uid): the same row, label kept
    assert db.save_cameras(bob, FOUND[:1]) == [camera_id]
    assert db.save_cameras(bob, [{**FOUND[0], "uid": "host:10.0.0.5"}]) == [camera_id]
    both = db.save_cameras(bob, FOUND)
    assert both[0] == camera_id and len(db.get_cameras()) == 2 and db.get_cameras()[0]["name"] == "Front door"
    assert db.camera_user(camera_id) == ann and db.camera_user(both[1]) == bob      # who found it first
    assert not db.update_camera(999, label="x") and not db.delete_camera(999) and db.get_camera(999) is None
    assert db.delete_camera(camera_id) and [c["host"] for c in db.get_cameras()] == ["10.0.0.6"]


def test_relay_cameras_has_every_users_streams_with_logins(db):
    ann, bob = uid(db, "ann"), uid(db, "bob")
    a = db.save_cameras(ann, FOUND[:1])[0]
    b = db.save_cameras(bob, FOUND[1:])[0]
    db.update_camera(a, username=LOGIN[0], password=LOGIN[1])
    db.set_camera_streams(a, [{"kind": "main", "url": "rtsp://a/1"}, {"kind": "sub", "url": "rtsp://a/2"}], "ok")
    db.set_camera_streams(b, [{"kind": "main", "url": "rtsp://b/1"}], "ok")
    relay = {c["id"]: c for c in db.relay_cameras()}
    settings = relay[a].pop("settings")
    assert relay[a] == {"id": a, "username": LOGIN[0], "password": LOGIN[1], "streams": {"main": "rtsp://a/1", "sub": "rtsp://a/2"},
                        "feed": {"enabled": True, "black_threshold": 8}}
    assert settings["log_mode"] == "images" and settings["ignore_zones"] == []      # #273 for the node's detection
    assert relay[b]["streams"] == {"main": "rtsp://b/1"} and relay[b]["username"] == ""


class FakeResponse:
    def __init__(self, status, body=None, content=b""):
        self.status_code, self._body, self.content, self.closed = status, body or {}, content, False

    def json(self):
        return self._body

    def iter_content(self, size):
        yield self.content

    def close(self):
        self.closed = True


class FakeInfrastructure:
    """the camera relay node: answers like node/app/main.py's /cameras routes"""

    def __init__(self):
        self.calls, self.relayed, self.up = [], {}, True
        self.speakers, self.talked = True, {}     # the cameras take audio (an RTSP backchannel), the audio per talk

    def available(self, name):
        return self.up

    def cameras(self, method, route, timeout=30, **kwargs):
        self.calls.append((method, route, kwargs.get("json")))
        if not self.up:
            return None
        if route == "/cameras/scan":
            return FakeResponse(200, {"cameras": FOUND})
        if route == "/cameras/resolve":
            source = kwargs["json"]
            if source["camera"]["onvif_url"] and source["username"] != LOGIN[0]:
                return FakeResponse(200, {"streams": []})
            return FakeResponse(200, {"streams": [{"kind": "main", "url": f"rtsp://{source['camera']['host']}/main"},
                                                  {"kind": "sub", "url": f"rtsp://{source['camera']['host']}/sub"}]})
        if route == "/cameras/streams":
            self.relayed = {c["name"]: c for c in kwargs["json"]["cameras"]}
            return FakeResponse(200)
        name, _, rest = route[len("/cameras/"):].partition("/")
        if name == "talk":          # the talk's audio, one streamed upload
            self.talked[rest] = b"".join(kwargs["data"])
            return FakeResponse(200)
        if name not in self.relayed:
            return FakeResponse(404)
        if rest == "talk":
            return FakeResponse(200, {"token": f"token-{name}"}) if self.speakers else FakeResponse(409)
        return FakeResponse(200, content=b"jpeg" if rest == "snapshot" else b"mp4")


def test_scan_resolves_what_it_can_and_relays_it(db):
    ann = uid(db, "ann")
    infrastructure = FakeInfrastructure()
    broker = CameraBroker(db, infrastructure)
    cameras = {c["host"]: c for c in broker.scan(ann)}
    assert cameras["10.0.0.5"]["status"] == "needs login" and cameras["10.0.0.5"]["streams"] == []
    assert cameras["10.0.0.6"]["status"] == "ok" and [s["kind"] for s in cameras["10.0.0.6"]["streams"]] == ["main", "sub"]
    assert set(infrastructure.relayed) == {broker.stream_name(cameras["10.0.0.6"]["id"])}


def test_a_login_resolves_and_relays_with_it(db):
    ann = uid(db, "ann")
    infrastructure = FakeInfrastructure()
    broker = CameraBroker(db, infrastructure)
    door = next(c for c in broker.scan(ann) if c["host"] == "10.0.0.5")
    camera = broker.update(door["id"], username=LOGIN[0], password=LOGIN[1])
    assert camera["status"] == "ok" and camera["has_login"] and LOGIN[1] not in json.dumps(camera)
    relayed = infrastructure.relayed[broker.stream_name(door["id"])]
    assert (relayed["username"], relayed["password"]) == LOGIN and relayed["streams"]["main"] == "rtsp://10.0.0.5/main"
    assert broker.update(999, label="x") is None and broker.update(door["id"], label="x")["name"] == "x"


def test_stream_syncs_once_when_the_node_forgot_and_checks_the_camera(db):
    ann = uid(db, "ann")
    infrastructure = FakeInfrastructure()
    broker = CameraBroker(db, infrastructure)
    yard = next(c for c in broker.scan(ann) if c["host"] == "10.0.0.6")
    infrastructure.relayed = {}      # the node restarted
    response = broker.stream(yard["id"], "sub")
    assert response is not None and response.content == b"mp4"
    assert broker.stream(yard["id"], "snapshot") is None and broker.stream(999, "sub") is None
    assert broker.snapshot(yard["id"]) == b"jpeg"
    assert broker.delete(yard["id"]) and broker.stream_name(yard["id"]) not in infrastructure.relayed


def test_without_relay_node(db):
    infrastructure = FakeInfrastructure()
    infrastructure.up = False
    broker = CameraBroker(db, infrastructure)
    assert not broker.available() and broker.scan(uid(db, "ann")) is None and not broker.sync()


def test_a_sub_stream_the_relay_cannot_put_into_mp4_plays_the_main_stream(db):
    """a Tapo C100 stores its MJPEG profile as sub: asking for sub gets the main stream instead of a 404"""
    ann = uid(db, "ann")
    camera = db.save_cameras(ann, FOUND[:1])[0]
    db.set_camera_streams(camera, [{"kind": "main", "url": "rtsp://a/stream1", "codec": "H264"},
                                   {"kind": "sub", "url": "rtsp://a/stream8", "codec": "JPEG"}], "ok")
    infrastructure = FakeInfrastructure()
    broker = CameraBroker(db, infrastructure)
    broker.sync()
    infrastructure.calls.clear()
    assert broker.stream(camera, "sub") is not None
    assert [route for _, route, _ in infrastructure.calls] == [f"/cameras/cam{camera}/main.mp4"]
    infrastructure.calls.clear()
    assert broker.stream(camera, "main") is not None
    assert [route for _, route, _ in infrastructure.calls] == [f"/cameras/cam{camera}/main.mp4"]



def test_talk_starts_at_the_node_and_streams_the_audio(db):
    ann = uid(db, "ann")
    infrastructure = FakeInfrastructure()
    broker = CameraBroker(db, infrastructure)
    yard = next(c for c in broker.scan(ann) if c["host"] == "10.0.0.6")
    infrastructure.relayed = {}      # the node restarted: synced once more
    token = broker.start_talk(yard["id"])
    assert token == f"token-cam{yard['id']}"
    assert broker.talk(token, iter([b"ab", b"cd"])) and infrastructure.talked[token] == b"abcd"
    assert broker.start_talk(999) is None        # no such camera, the node is not asked
    assert [route for _, route, _ in infrastructure.calls].count(f"/cameras/cam{yard['id']}/talk") == 2


def test_talk_to_a_camera_without_speaker_or_relay(db):
    ann = uid(db, "ann")
    infrastructure = FakeInfrastructure()
    broker = CameraBroker(db, infrastructure)
    yard = next(c for c in broker.scan(ann) if c["host"] == "10.0.0.6")
    infrastructure.speakers = False
    assert broker.start_talk(yard["id"]) is None
    infrastructure.up = False
    assert broker.start_talk(yard["id"]) is None and not broker.talk("t", iter([b"x"]))
