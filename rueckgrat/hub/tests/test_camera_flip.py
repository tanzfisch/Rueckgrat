"""a camera mounted upside down: the setting flip_upside_down (off by default) is kept in the db as true or false, and
the settings export and import carry it. changing it makes the camera turn its picture by 180 degrees itself: the hub
asks the camera relay node (POST /cameras/flip) with the camera's ONVIF url and login, keeps what the camera reports,
and refuses (409, nothing saved) if the camera cannot or did not. GET /cameras/{id}/flip reads it from the camera"""
import pytest

import test_camera_access as access     # the route fixture and its users
from test_camera_access import client, make_db, hub, GUARD      # noqa: F401
from test_camera_face_groups import broker      # noqa: F401
from app.utils.camera_broker import CameraBroker
from test_cameras import FOUND, LOGIN, FakeInfrastructure, FakeResponse, db, uid  # noqa: F401


def camera_id(client) -> int:
    client.user["name"] = GUARD
    return client.scan().json()["cameras"][0]["id"]


class FlipNode(FakeInfrastructure):
    """answers POST /cameras/flip like the node"""
    supported = True
    flipped = False
    takes = True

    def cameras(self, method, route, timeout=30, **kwargs):
        if route != "/cameras/flip":
            return super().cameras(method, route, timeout, **kwargs)
        self.calls.append((method, route, kwargs.get("json")))
        if not self.up:
            return None
        body = kwargs["json"]
        if self.supported and body.get("flipped") is not None and self.takes:
            self.flipped = body["flipped"]
        if not self.supported:
            return FakeResponse(200, {"supported": False, "flipped": None, "detail": "onvif: the camera has no rotation setting"})
        return FakeResponse(200, {"supported": True, "flipped": self.flipped, "detail": ""})


def cameras(db):
    ids = db.save_cameras(uid(db, "ann"), FOUND)
    db.update_camera(ids[0], username=LOGIN[0], password=LOGIN[1])
    return ids      # [with ONVIF, without ONVIF]


def use_flip_node(client):
    client.infrastructure.__class__ = FlipNode
    FlipNode.supported, FlipNode.flipped, FlipNode.takes, FlipNode.up = True, False, True, True


def test_the_flip_is_off_by_default_and_kept_as_true_or_false(broker):
    assert broker.db.get_camera(broker.cam)["settings"]["flip_upside_down"] is False
    camera = broker.update_settings(broker.cam, flip_upside_down=True)
    assert camera["settings"]["flip_upside_down"] is True
    camera = broker.update_settings(broker.cam, log_mode="text")          # another setting leaves it
    assert camera["settings"]["flip_upside_down"] is True
    assert broker.update_settings(broker.cam, flip_upside_down=False)["settings"]["flip_upside_down"] is False


def test_the_node_is_not_told_a_flip_to_do_in_software(broker):
    broker.db.set_camera_streams(broker.cam, [{"kind": "main", "url": "rtsp://a/1"}], "ok")
    broker.update_settings(broker.cam, flip_upside_down=True)
    assert "flip_upside_down" not in CameraBroker.detection(broker.db.relay_cameras()[0]["settings"])


def test_the_broker_asks_the_node_with_the_onvif_url_and_login_and_keeps_the_answer(db):
    node = FlipNode()
    FlipNode.supported, FlipNode.flipped, FlipNode.takes, FlipNode.up = True, False, True, True
    broker = CameraBroker(db, node)
    door, yard = cameras(db)
    assert broker.flip(door) == {"supported": True, "flipped": False, "detail": ""}
    assert broker.flip(door, True)["flipped"] is True
    sent = node.calls[-1][2]
    assert sent["camera"]["onvif_url"] == FOUND[0]["onvif_url"] and (sent["username"], sent["password"]) == LOGIN
    assert sent["flipped"] is True
    assert db.get_camera(door)["settings"]["flip_upside_down"] is True
    assert broker.flip(yard) == {"supported": False, "flipped": None, "detail": "the camera has no ONVIF"}
    assert broker.flip(999) is None
    node.up = False
    assert broker.flip(door) is None


def test_the_settings_route_turns_the_camera_and_refuses_what_is_no_true_or_false(client):
    camera = camera_id(client)
    use_flip_node(client)
    try:
        done = client.patch(f"/cameras/{camera}/settings", json={"flip_upside_down": True})
        assert done.status_code == 200 and done.json()["camera"]["settings"]["flip_upside_down"] is True
        assert [c[2]["flipped"] for c in client.infrastructure.calls if c[1] == "/cameras/flip"] == [True]
        assert client.patch(f"/cameras/{camera}/settings", json={"flip_upside_down": "maybe"}).status_code == 422
        assert client.get("/cameras").json()["cameras"][0]["settings"]["flip_upside_down"] is True
        assert client.patch(f"/cameras/{camera}/settings", json={"flip_upside_down": False}).json()["camera"]["settings"]["flip_upside_down"] is False
    finally:
        client.infrastructure.__class__ = FakeInfrastructure


def test_a_camera_that_cannot_flip_or_does_not_answer_is_refused_and_nothing_is_saved(client):
    camera = camera_id(client)
    use_flip_node(client)
    try:
        FlipNode.supported = False
        refused = client.patch(f"/cameras/{camera}/settings", json={"flip_upside_down": True, "log_mode": "text"})
        assert refused.status_code == 409 and "no rotation setting" in refused.json()["detail"]
        settings = client.get("/cameras").json()["cameras"][0]["settings"]
        assert settings["flip_upside_down"] is False and settings["log_mode"] != "text"
        FlipNode.supported = True
        client.infrastructure.up = False
        assert client.patch(f"/cameras/{camera}/settings", json={"flip_upside_down": True}).status_code == 404
        assert client.get("/cameras").json()["cameras"][0]["settings"]["flip_upside_down"] is False
    finally:
        client.infrastructure.__class__ = FakeInfrastructure


def test_reading_the_flip_shows_what_the_camera_has(client):
    camera = camera_id(client)
    use_flip_node(client)
    try:
        FlipNode.flipped = True             # turned in the camera's own app
        assert client.get(f"/cameras/{camera}/flip").json() == {"supported": True, "flipped": True, "detail": ""}
        assert client.get("/cameras").json()["cameras"][0]["settings"]["flip_upside_down"] is True
        assert client.get("/cameras/999/flip").status_code == 404
    finally:
        client.infrastructure.__class__ = FakeInfrastructure


def test_the_export_and_import_carry_the_flip(broker):
    broker.update_settings(broker.cam, flip_upside_down=True)
    exported = broker.db.export_camera_settings()
    assert [c["settings"]["flip_upside_down"] for c in exported["cameras"]] == [True]
    broker.update_settings(broker.cam, flip_upside_down=False)
    broker.db.import_camera_settings(broker.guard, exported)
    assert broker.db.get_camera(broker.cam)["settings"]["flip_upside_down"] is True
