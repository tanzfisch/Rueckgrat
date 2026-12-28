"""the detection boxes in the live view: the hub asks the camera relay node for what the detection found
last on each camera and gives it to the apps by camera id, the faces with their names"""
import pytest

from app.utils.db import ChatDB
from app.utils.camera_broker import CameraBroker
from app.utils.image_store import ImageStore
from test_cameras import FakeResponse


@pytest.fixture
def db(tmp_path):
    db = ChatDB(str(tmp_path / "chat.db"))
    db.create_user("ann", "x")
    return db


class Node:
    def __init__(self, answer=None, status=200):
        self.answer, self.status, self.asked = answer, status, []

    def available(self, name):
        return True

    def cameras(self, method, route, timeout=30, **kwargs):
        self.asked.append(route)
        if self.answer is None:
            return None
        return FakeResponse(self.status, self.answer)


def broker_with(db, tmp_path, node):
    return CameraBroker(db, node, ImageStore(db, node, str(tmp_path / "images")))


def add_camera(db, host):
    return db.save_cameras(db.get_user_id("ann"), [{"uid": f"host:{host}", "host": host, "found_by": ["port_probe"]}])[0]


def test_live_detections_come_by_camera_id_without_the_faces_embeddings(db, tmp_path):
    door = add_camera(db, "10.0.0.5")
    yard = add_camera(db, "10.0.0.6")
    node = Node({"cameras": {f"cam{door}": {"boxes": [
        {"kind": "person", "label": "person", "box": [0.1, 0.1, 0.4, 0.9], "score": 0.9},
        {"kind": "face", "label": "face", "box": [0.2, 0.1, 0.3, 0.3], "score": 0.8, "embedding": [0.0] * 128}]},
        f"cam{yard}": {"boxes": []}, "cam999": {"boxes": [{"kind": "person", "box": [0, 0, 1, 1]}]}}, "detection": True})
    found = broker_with(db, tmp_path, node).live_detections()
    assert node.asked == ["/cameras/detections"]
    assert set(found["cameras"]) == {str(door), str(yard)} and found["detection"]
    boxes = found["cameras"][str(door)]
    assert [b["kind"] for b in boxes] == ["person", "face"]
    assert all("embedding" not in b for b in boxes) and boxes[1]["label"] == "face"
    assert found["cameras"][str(yard)] == []


def test_a_disabled_camera_shows_no_live_boxes(db, tmp_path):
    door = add_camera(db, "10.0.0.5")
    assert db.update_camera(door, enabled=False)
    node = Node({"cameras": {f"cam{door}": {"boxes": [{"kind": "person", "box": [0, 0, 1, 1]}]}}})
    assert broker_with(db, tmp_path, node).live_detections()["cameras"] == {}


def test_no_camera_relay_or_an_error_gives_no_live_boxes(db, tmp_path):
    assert broker_with(db, tmp_path, Node(None)).live_detections() == {"cameras": {}, "detection": False}
    assert broker_with(db, tmp_path, Node({}, 503)).live_detections() == {"cameras": {}, "detection": False}
