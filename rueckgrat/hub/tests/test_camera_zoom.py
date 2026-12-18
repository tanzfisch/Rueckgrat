"""#309 the optical zoom: the CameraBroker asks the camera relay node with the camera's ONVIF url and login (a fake node),
and the hub's zoom routes and who may use them (TestClient, no lifespan)"""
import pytest

import test_camera_access as access     # the route fixture and its users
from app.utils.camera_broker import CameraBroker
from test_cameras import FOUND, LOGIN, FakeInfrastructure, FakeResponse, db, uid  # noqa: F401

client = access.client


class ZoomNode(FakeInfrastructure):
    """answers POST /cameras/zoom like the node"""
    supported = True
    position = 0.3

    def cameras(self, method, route, timeout=30, **kwargs):
        if route != "/cameras/zoom":
            return super().cameras(method, route, timeout, **kwargs)
        self.calls.append((method, route, kwargs.get("json")))
        if not self.up:
            return None
        body = kwargs["json"]
        if self.supported:
            if body.get("position") is not None:
                self.position = body["position"]
            elif body.get("direction"):
                self.position = round(self.position + (0.1 if body["direction"] == "in" else -0.1), 3)
        return FakeResponse(200, {"supported": self.supported, "position": self.position if self.supported else None})


def cameras(db):
    ids = db.save_cameras(uid(db, "ann"), FOUND)
    db.update_camera(ids[0], username=LOGIN[0], password=LOGIN[1])
    return ids      # [with ONVIF, without ONVIF]


def test_the_broker_asks_the_node_with_the_onvif_url_and_login(db):
    node = ZoomNode()
    broker = CameraBroker(db, node)
    door, yard = cameras(db)
    assert broker.zoom(door) == {"supported": True, "position": 0.3}
    assert broker.zoom(door, "in") == {"supported": True, "position": 0.4}
    assert broker.zoom(door, position=0.8) == {"supported": True, "position": 0.8}
    sent = node.calls[-1][2]
    assert sent["camera"]["onvif_url"] == FOUND[0]["onvif_url"] and (sent["username"], sent["password"]) == LOGIN
    assert sent["position"] == 0.8 and sent["direction"] == ""
    assert broker.zoom(yard) == {"supported": False, "position": None}      # no ONVIF: the node is not asked
    assert broker.zoom(999) is None


def test_a_camera_without_zoom_or_without_relay(db):
    node = ZoomNode()
    broker = CameraBroker(db, node)
    door, _ = cameras(db)
    node.supported = False
    assert broker.zoom(door) == {"supported": False, "position": None}
    node.up = False
    assert broker.zoom(door) is None


def test_the_zoom_routes(client):
    guard = client.db.get_user_id(access.GUARD)
    door = client.db.save_cameras(guard, FOUND[:1])[0]
    client.infrastructure.__class__ = ZoomNode
    ZoomNode.supported, ZoomNode.position = True, 0.3
    try:
        assert client.get(f"/cameras/{door}/zoom").json() == {"supported": True, "position": 0.3}
        assert client.post(f"/cameras/{door}/zoom", json={"direction": "in"}).json() == {"supported": True, "position": 0.4}
        assert client.post(f"/cameras/{door}/zoom", json={"position": 0.7}).json()["position"] == 0.7
        assert client.post(f"/cameras/{door}/zoom", json={}).status_code == 400
        assert client.post(f"/cameras/{door}/zoom", json={"direction": "left"}).status_code == 422
        assert client.post(f"/cameras/{door}/zoom", json={"position": 1.5}).status_code == 422
        assert client.get("/cameras/999/zoom").status_code == 404
    finally:
        client.infrastructure.__class__ = FakeInfrastructure


def test_the_zoom_routes_need_cameras_or_surveillance(client):
    door = client.db.save_cameras(client.db.get_user_id(access.GUARD), FOUND[:1])[0]
    calls = [lambda: client.get(f"/cameras/{door}/zoom"), lambda: client.post(f"/cameras/{door}/zoom", json={"direction": "out"})]
    assert access.statuses(client, access.NOBODY, calls) == [403, 403]
    client.infrastructure.__class__ = ZoomNode
    try:
        assert access.statuses(client, access.WATCHER, calls) == [200, 200]
        assert access.statuses(client, access.GUARD, calls) == [200, 200]
    finally:
        client.infrastructure.__class__ = FakeInfrastructure


def test_the_slider_positions_go_to_the_node_and_the_position_comes_back(client):
    """#309 the zoom slider sends the position it was released at (0.0 wide to 1.0 tele), the ends too"""
    door = client.db.save_cameras(client.db.get_user_id(access.GUARD), FOUND[:1])[0]
    client.infrastructure.__class__ = ZoomNode
    ZoomNode.supported, ZoomNode.position = True, 0.3
    try:
        for position in (1.0, 0.45, 0.0):
            assert client.post(f"/cameras/{door}/zoom", json={"position": position}).json() == {"supported": True, "position": position}
            assert client.get(f"/cameras/{door}/zoom").json() == {"supported": True, "position": position}
        sent = [c[2] for c in client.infrastructure.calls if c[1] == "/cameras/zoom" and c[2].get("position") is not None]
        assert [b["position"] for b in sent] == [1.0, 0.45, 0.0] and all(b["direction"] == "" for b in sent)
        assert client.post(f"/cameras/{door}/zoom", json={"position": -0.1}).status_code == 422
    finally:
        client.infrastructure.__class__ = FakeInfrastructure
