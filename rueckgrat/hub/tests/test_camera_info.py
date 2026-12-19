"""what a camera tells about itself, kept by the hub for its settings: read from the camera relay node when the streams
are resolved, kept in cameras.info, and in the camera the apps get"""
import json

import pytest

from app.utils.db import ChatDB
from app.utils.camera_broker import CameraBroker
from test_cameras import FOUND, LOGIN, FakeInfrastructure, FakeResponse

INFO = {"vendor": "ACME", "model": "C1", "firmware": "1.2", "serial": "S1", "mac": "aa:bb:cc:dd:ee:ff",
        "capabilities": ["Media", "PTZ"], "sources": [{"width": 2560, "height": 1440, "fps": 25}],
        "streams": [{"kind": "main", "codec": "H264", "width": 2560, "height": 1440}]}


class InfoNode(FakeInfrastructure):
    """the camera relay node, whose /cameras/resolve also answers the camera's info (None: a node from before)"""

    def __init__(self, info=INFO):
        super().__init__()
        self.info = info

    def cameras(self, method, route, timeout=30, **kwargs):
        response = super().cameras(method, route, timeout, **kwargs)
        if route == "/cameras/resolve" and response is not None and self.info is not None:
            response._body = {**response._body, "info": self.info}
        return response


@pytest.fixture
def db(tmp_path):
    db = ChatDB(str(tmp_path / "chat.db"))
    db.create_user("ann", "x")
    return db


def test_info_is_kept_and_listed_without_the_login(db):
    camera_id = db.save_cameras(db.get_user_id("ann"), FOUND[:1])[0]
    assert db.get_camera(camera_id)["info"] == {}
    assert db.set_camera_info(camera_id, INFO)
    assert db.get_camera(camera_id)["info"] == INFO and db.get_cameras()[0]["info"] == INFO
    assert not db.set_camera_info(999, INFO)
    db.update_camera(camera_id, username=LOGIN[0], password=LOGIN[1])
    assert LOGIN[1] not in json.dumps(db.get_cameras())


def test_a_db_from_before_gets_the_info_column(db, tmp_path):
    camera_id = db.save_cameras(db.get_user_id("ann"), FOUND[:1])[0]
    path = str(tmp_path / "chat.db")
    with db.get_connection() as conn:
        conn.execute("ALTER TABLE cameras DROP COLUMN info")
        conn.commit()
    again = ChatDB(path)
    assert again.get_camera(camera_id)["info"] == {}
    assert again.set_camera_info(camera_id, INFO) and again.get_camera(camera_id)["info"] == INFO


def test_resolving_the_streams_reads_the_info_with_the_login(db):
    node = InfoNode()
    broker = CameraBroker(db, node)
    door = next(c for c in broker.scan(db.get_user_id("ann")) if c["host"] == "10.0.0.5")
    node.calls.clear()
    camera = broker.update(door["id"], username=LOGIN[0], password=LOGIN[1])
    assert camera["info"] == INFO
    asked = [call for call in node.calls if call[1] == "/cameras/resolve"]
    assert asked and asked[-1][2]["username"] == LOGIN[0]
    assert broker.resolve(door["id"])["info"] == INFO


def test_a_node_from_before_or_a_camera_that_tells_nothing_keeps_what_was_read(db):
    node = InfoNode()
    broker = CameraBroker(db, node)
    yard = next(c for c in broker.scan(db.get_user_id("ann")) if c["host"] == "10.0.0.6")
    assert yard["info"] == INFO
    for node.info in ({}, None):
        assert broker.resolve(yard["id"])["info"] == INFO


def test_cameras_added_before_get_their_info_read_once(db):
    node = InfoNode()
    broker = CameraBroker(db, node)
    yard = next(c for c in broker.scan(db.get_user_id("ann")) if c["host"] == "10.0.0.6")
    db.set_camera_info(yard["id"], {})
    node.info = {}
    broker._read_missing_info()
    assert db.get_camera(yard["id"])["info"] == {}
    node.info = INFO
    broker._read_missing_info()                                 # tried once while the hub runs
    assert db.get_camera(yard["id"])["info"] == {}
    broker._info_checked.clear()
    broker._read_missing_info()
    assert db.get_camera(yard["id"])["info"] == INFO
