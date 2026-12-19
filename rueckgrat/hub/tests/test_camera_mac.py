"""a camera that got another address: the hub's db keeps its MAC (added to older dbs), finds it again by uid, else by
mac, and moves it there with its ONVIF url and stream urls; the CameraBroker scans again on its own when a camera is
unreachable, at most once in RECHECK_SECONDS (a fake node)"""
import sqlite3

import app.utils.camera_broker as camera_broker
from app.utils.camera_broker import CameraBroker
from app.utils.db import ChatDB
from test_cameras import FOUND, LOGIN, FakeInfrastructure, FakeResponse, db, uid  # noqa: F401

TAPO = {**FOUND[1], "mac": "a8:29:48:b4:e3:9c"}          # uid host:10.0.0.6, no ONVIF id
REOLINK = {**FOUND[0], "mac": "ec:71:db:df:50:e7"}       # uid urn:uuid:door


def columns(db):
    with sqlite3.connect(db.db_path) as conn:
        return {row[1] for row in conn.execute("PRAGMA table_info(cameras)")}


def mac_of(db, camera_id):
    with sqlite3.connect(db.db_path) as conn:
        return conn.execute("SELECT mac FROM cameras WHERE id = ?", (camera_id,)).fetchone()[0]


def streams_of(db, camera_id):
    with sqlite3.connect(db.db_path) as conn:
        return {kind: url for kind, url in conn.execute("SELECT kind, url FROM camera_streams WHERE camera_id = ?", (camera_id,))}


def test_an_older_db_gets_the_mac_column(db, tmp_path):
    assert "mac" in columns(db)
    with db.get_connection() as conn:      # a db from before the mac column
        conn.execute("ALTER TABLE cameras DROP COLUMN mac")
        conn.commit()
    assert "mac" not in columns(db)
    again = ChatDB(db.db_path)
    assert "mac" in columns(again)


def test_a_camera_without_an_onvif_id_is_found_again_by_its_mac_and_keeps_everything(db):
    ann = uid(db, "ann")
    camera_id = db.save_cameras(ann, [TAPO])[0]
    db.update_camera(camera_id, label="Garden", username=LOGIN[0], password=LOGIN[1])
    db.update_camera_settings(camera_id, ignore_zones=[{"x": 0.1}])
    db.set_camera_streams(camera_id, [{"kind": "main", "url": "rtsp://10.0.0.6:554/stream1"},
                                      {"kind": "snapshot", "url": "http://10.0.0.6:2020/snap?a=1"}], "ok")
    assert mac_of(db, camera_id) == TAPO["mac"]

    moved = {**TAPO, "uid": "host:10.0.0.42", "host": "10.0.0.42"}
    assert db.save_cameras(ann, [moved]) == [camera_id]
    cameras = db.get_cameras()
    assert len(cameras) == 1
    camera = cameras[0]
    assert camera["id"] == camera_id and camera["host"] == "10.0.0.42" and camera["label"] == "Garden" and camera["has_login"]
    assert camera["settings"]["ignore_zones"] == [{"x": 0.1}]
    source = db.camera_source(camera_id)
    assert source["camera"]["uid"] == "host:10.0.0.42" and source["password"] == LOGIN[1]
    assert streams_of(db, camera_id) == {"main": "rtsp://10.0.0.42:554/stream1", "snapshot": "http://10.0.0.42:2020/snap?a=1"}


def test_the_uid_comes_first_and_a_moved_onvif_camera_gets_its_onvif_url_moved(db):
    ann = uid(db, "ann")
    camera_id = db.save_cameras(ann, [REOLINK])[0]
    db.set_camera_streams(camera_id, [{"kind": "main", "url": "rtsp://10.0.0.5:554/Preview_01_main"}], "ok")
    moved = {**REOLINK, "host": "10.0.0.77", "onvif_url": "", "mac": ""}    # found by its uid, without a mac this time
    assert db.save_cameras(ann, [moved]) == [camera_id]
    assert db.get_camera(camera_id)["host"] == "10.0.0.77"
    assert db.camera_source(camera_id)["camera"]["onvif_url"] == "http://10.0.0.77/onvif/device_service"
    assert streams_of(db, camera_id) == {"main": "rtsp://10.0.0.77:554/Preview_01_main"}
    assert mac_of(db, camera_id) == REOLINK["mac"]       # an empty mac does not wipe it


def test_another_camera_at_the_old_address_is_not_taken_for_the_moved_one(db):
    ann = uid(db, "ann")
    camera_id = db.save_cameras(ann, [TAPO])[0]
    other = {**TAPO, "uid": "urn:uuid:other", "mac": "00:11:22:33:44:55"}
    ids = db.save_cameras(ann, [other])
    assert ids != [camera_id] and len(db.get_cameras()) == 2


def test_the_automatic_recheck_adds_no_new_cameras(db):
    assert db.save_cameras(0, [TAPO, REOLINK], add_new=False) == [] and db.get_cameras() == []


class MovingNode(FakeInfrastructure):
    """the node finds the cameras where they are now"""
    found = []
    snapshot_ok = True

    def cameras(self, method, route, timeout=30, **kwargs):
        if route == "/cameras/scan":
            self.calls.append((method, route, kwargs.get("json")))
            return FakeResponse(200, {"cameras": self.found})
        name, _, rest = route[len("/cameras/"):].partition("/")
        if rest == "snapshot" and not self.snapshot_ok and name in self.relayed:
            self.calls.append((method, route, None))
            return FakeResponse(404)
        return super().cameras(method, route, timeout, **kwargs)

    def scans(self):
        return sum(1 for c in self.calls if c[1] == "/cameras/scan")


def setup(db):
    ann = uid(db, "ann")
    node = MovingNode()
    node.found = [TAPO]
    broker = CameraBroker(db, node)
    camera_id = broker.scan(ann)[0]["id"]
    db.update_camera(camera_id, username=LOGIN[0], password=LOGIN[1])
    return broker, node, camera_id


def test_the_recheck_moves_a_camera_found_at_a_new_address_and_relays_it_there(db):
    broker, node, camera_id = setup(db)
    db.set_camera_streams(camera_id, [{"kind": "main", "url": "rtsp://10.0.0.6/stream1"}], "ok")
    node.found = [{**TAPO, "uid": "host:10.0.0.42", "host": "10.0.0.42"}, REOLINK]     # REOLINK is new: not added
    assert broker.recheck() == [camera_id]
    assert [c["host"] for c in db.get_cameras()] == ["10.0.0.42"]
    assert node.relayed[f"cam{camera_id}"]["streams"] == {"main": "rtsp://10.0.0.42/stream1"}


def test_the_recheck_respects_its_cooldown(db, monkeypatch):
    broker, node, camera_id = setup(db)
    now = [1000.0]
    monkeypatch.setattr(camera_broker.time, "monotonic", lambda: now[0])
    before = node.scans()
    broker.recheck()
    broker.recheck()
    broker.recheck_later()
    assert node.scans() == before + 1
    now[0] += camera_broker.RECHECK_SECONDS + 1
    broker.recheck()
    assert node.scans() == before + 2


def test_a_failed_snapshot_starts_a_recheck(db, monkeypatch):
    broker, node, camera_id = setup(db)
    started = []
    monkeypatch.setattr(broker, "recheck_later", lambda: started.append(True))
    assert broker.snapshot(camera_id) == b"jpeg" and not started
    node.snapshot_ok = False
    assert broker.snapshot(camera_id) is None and started


def test_an_interrupted_feed_starts_a_recheck(db, monkeypatch):
    broker, node, camera_id = setup(db)
    started = []
    monkeypatch.setattr(broker, "recheck_later", lambda: started.append(True))
    assert broker._store_event({"camera": f"cam{camera_id}", "uid": "e1", "kind": "feed_interrupted", "started_at": 1.0,
                                "ended_at": None}) is not None
    assert started
