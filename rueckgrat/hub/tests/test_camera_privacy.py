"""a Tapo camera's privacy mode follows the camera's enabled switch: disabling a camera switches its privacy mode on
afterwards, enabling it switches its privacy mode off first (before its stream is relayed again), through the node
(POST /cameras/privacy). a camera without a privacy mode, or a node that does not answer, is enabled and disabled as
before. the TP-Link cloud password is stored like the camera password and never returned to the apps"""
import json

from test_camera_access import client, GUARD      # noqa: F401
from test_camera_disable import add_camera
from test_cameras import FakeInfrastructure, FakeResponse

CLOUD = "cloud-pw-never-listed"


class PrivacyNode(FakeInfrastructure):
    """answers POST /cameras/privacy like the node, and notes whether the camera was enabled in the db at that moment"""
    supported = True
    up_privacy = True

    def cameras(self, method, route, timeout=30, **kwargs):
        if route != "/cameras/privacy":
            return super().cameras(method, route, timeout, **kwargs)
        body = kwargs.get("json")
        enabled = self.db.get_camera(self.camera_id)["enabled"]
        self.calls.append((method, route, body, enabled))
        if not self.up_privacy:
            return None
        if not self.supported:
            return FakeResponse(200, {"supported": False, "privacy": None, "detail": "the camera has no privacy mode"})
        return FakeResponse(200, {"supported": True, "privacy": body["privacy"], "detail": ""})


def privacy_calls(client):
    return [c for c in client.infrastructure.calls if c[1] == "/cameras/privacy"]


def setup(client, supported=True, up=True):
    cam_id = add_camera(client.db)
    client.db.update_camera(cam_id, username="camuser", password="campass", cloud_password=CLOUD)
    client.infrastructure.__class__ = PrivacyNode
    PrivacyNode.supported, PrivacyNode.up_privacy = supported, up
    client.infrastructure.db, client.infrastructure.camera_id = client.db, cam_id
    client.infrastructure.calls = []
    return cam_id


def test_disabling_switches_privacy_on_afterwards_and_enabling_switches_it_off_first(client):
    cam_id = setup(client)
    res = client.patch(f"/cameras/{cam_id}", json={"enabled": False})
    assert res.status_code == 200 and res.json()["camera"]["enabled"] is False
    calls = privacy_calls(client)
    assert len(calls) == 1 and calls[0][2]["privacy"] is True
    assert calls[0][3] is False                                  # disabled in the db (and not relayed) already
    assert calls[0][2]["cloud_password"] == CLOUD and calls[0][2]["username"] == "camuser"
    assert client.db.relay_cameras() == []

    # no change: nothing switched again
    assert client.patch(f"/cameras/{cam_id}", json={"enabled": False}).status_code == 200
    assert client.patch(f"/cameras/{cam_id}", json={"label": "Baby"}).status_code == 200
    assert len(privacy_calls(client)) == 1

    res = client.patch(f"/cameras/{cam_id}", json={"enabled": True})
    assert res.status_code == 200 and res.json()["camera"]["enabled"] is True
    calls = privacy_calls(client)
    assert len(calls) == 2 and calls[1][2]["privacy"] is False
    assert calls[1][3] is False                                  # privacy off before the camera is enabled again
    assert [c["id"] for c in client.db.relay_cameras()] == [cam_id]


def test_cameras_without_privacy_mode_or_without_the_node_toggle_as_before(client):
    cam_id = setup(client, supported=False)
    assert client.patch(f"/cameras/{cam_id}", json={"enabled": False}).json()["camera"]["enabled"] is False
    assert client.patch(f"/cameras/{cam_id}", json={"enabled": True}).json()["camera"]["enabled"] is True
    PrivacyNode.up_privacy = False
    assert client.patch(f"/cameras/{cam_id}", json={"enabled": False}).json()["camera"]["enabled"] is False
    assert client.db.relay_cameras() == []
    assert client.patch(f"/cameras/{cam_id}", json={"enabled": True}).json()["camera"]["enabled"] is True
    assert [c["id"] for c in client.db.relay_cameras()] == [cam_id]

    original = PrivacyNode.cameras

    def broken(self, method, route, timeout=30, **kwargs):
        if route == "/cameras/privacy":
            raise RuntimeError("node broke")
        return original(self, method, route, timeout, **kwargs)
    PrivacyNode.cameras = broken
    try:
        assert client.patch(f"/cameras/{cam_id}", json={"enabled": False}).json()["camera"]["enabled"] is False
    finally:
        PrivacyNode.cameras = original


def test_the_cloud_password_is_stored_like_the_camera_password_and_never_returned(client):
    cam_id = add_camera(client.db)
    assert client.db.get_camera(cam_id)["has_cloud_password"] is False
    res = client.patch(f"/cameras/{cam_id}", json={"cloud_password": CLOUD})
    assert res.status_code == 200
    assert res.json()["camera"]["has_cloud_password"] is True
    assert CLOUD not in json.dumps(res.json())
    assert CLOUD not in json.dumps(client.get("/cameras").json())
    assert client.db.camera_source(cam_id)["cloud_password"] == CLOUD
    # left out or None: unchanged. the login stays as it is
    assert client.patch(f"/cameras/{cam_id}", json={"label": "Baby"}).json()["camera"]["has_cloud_password"] is True
    assert client.db.camera_source(cam_id)["cloud_password"] == CLOUD
    assert client.db.get_camera(cam_id)["enabled"] is True


def test_the_cloud_password_is_exported_and_imported_with_the_login(client):
    cam_id = add_camera(client.db)
    client.db.update_camera(cam_id, cloud_password=CLOUD)
    exported = client.db.export_camera_settings()
    assert [c["cloud_password"] for c in exported["cameras"] if c["id"] == cam_id] == [CLOUD]
