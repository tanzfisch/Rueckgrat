"""Camera enabled/disabled setting, relay filtering, and camera_disabled / camera_enabled events."""
import time

from app.utils.db import ChatDB
from test_camera_access import client, GUARD      # noqa: F401


def add_camera(db: ChatDB, uid: str = "cam-1", host: str = "192.168.1.10", name: str = "Front") -> int:
    user_id = db.get_user_id(GUARD)
    ids = db.save_cameras(user_id, [{"uid": uid, "host": host, "name": name, "vendor": "", "model": "",
                                     "onvif_url": "http://192.168.1.10/onvif", "rtsp_port": 554, "found_by": ["onvif"]}])
    cam_id = ids[0]
    db.set_camera_streams(cam_id, [{"kind": "main", "url": "rtsp://192.168.1.10/main", "codec": "h264", "width": 1920, "height": 1080},
                                   {"kind": "sub", "url": "rtsp://192.168.1.10/sub", "codec": "h264", "width": 640, "height": 360}], "ok")
    return cam_id


def test_additive_migration_adds_enabled_column_default_true(tmp_path):
    db = ChatDB(str(tmp_path / "cam.db"))
    with db.get_connection() as conn:
        conn.execute("ALTER TABLE cameras DROP COLUMN enabled")
        conn.commit()
    db2 = ChatDB(db.db_path)
    with db2.get_connection() as conn:
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(cameras)")}
        assert "enabled" in cols
    user_id = db2.create_user("tester", "pw")
    cam_id = db2.save_cameras(user_id, [{"uid": "u1", "host": "10.0.0.1", "name": "Porch", "vendor": "", "model": "",
                                         "onvif_url": "", "rtsp_port": 554, "found_by": ["onvif"]}])[0]
    assert db2.get_camera(cam_id)["enabled"] is True


def test_disable_and_enable_camera_logs_events_and_controls_relay(client, monkeypatch):
    cam_id = add_camera(client.db)
    syncs = []
    monkeypatch.setattr(client.broker, "sync", lambda: (syncs.append(len(client.db.relay_cameras())), True)[1])

    # Initially enabled and in relay_cameras
    assert client.db.get_camera(cam_id)["enabled"] is True
    assert [c["id"] for c in client.db.relay_cameras()] == [cam_id]

    # Open a feed_interrupted event to verify disabling closes it
    now = time.time()
    user_id = client.db.get_user_id(GUARD)
    client.db.save_camera_event(cam_id, user_id, {"uid": "feed-open", "kind": "feed_interrupted",
                                                  "started_at": now - 60, "ended_at": None},
                                "", "feed interrupted", "", [])
    assert len(client.db.open_feed_events()) == 1

    # Disable camera
    res = client.patch(f"/cameras/{cam_id}", json={"enabled": False})
    assert res.status_code == 200
    assert res.json()["camera"]["enabled"] is False
    assert client.db.relay_cameras() == []
    assert syncs == [0]
    assert client.db.open_feed_events() == []

    # Open camera_disabled event logged
    events = client.get("/cameras/events", params={"since": now - 10, "until": time.time() + 10, "camera_id": cam_id}).json()["events"]
    disabled_events = [e for e in events if e["kind"] == "camera_disabled"]
    assert len(disabled_events) == 1
    assert disabled_events[0]["ended_at"] is None
    assert disabled_events[0]["message"] == "camera disabled"

    # Disabled camera refuses stream, snapshot, talk, zoom, and late node events
    assert client.broker.stream(cam_id, "sub") is None
    assert client.broker.snapshot(cam_id) is None
    assert client.broker.start_talk(cam_id) is None
    assert client.broker.zoom(cam_id) is None
    assert client.broker._store_event({"uid": "late-1", "camera": f"cam{cam_id}", "kind": "motion",
                                       "started_at": time.time(), "ended_at": time.time()}) is False

    # No-op toggle (already disabled) emits no duplicate event
    res_noop = client.patch(f"/cameras/{cam_id}", json={"enabled": False})
    assert res_noop.status_code == 200
    events_after_noop = client.get("/cameras/events", params={"since": now - 10, "until": time.time() + 10, "camera_id": cam_id}).json()["events"]
    assert len([e for e in events_after_noop if e["kind"] == "camera_disabled"]) == 1

    # Re-enable camera
    res_on = client.patch(f"/cameras/{cam_id}", json={"enabled": True})
    assert res_on.status_code == 200
    assert res_on.json()["camera"]["enabled"] is True
    assert [c["id"] for c in client.db.relay_cameras()] == [cam_id]
    assert syncs == [0, 1]

    events_after_on = client.get("/cameras/events", params={"since": now - 10, "until": time.time() + 10, "camera_id": cam_id}).json()["events"]
    disabled_events = [e for e in events_after_on if e["kind"] == "camera_disabled"]
    enabled_events = [e for e in events_after_on if e["kind"] == "camera_enabled"]
    assert len(disabled_events) == 1 and disabled_events[0]["ended_at"] is not None
    assert len(enabled_events) == 1
    assert enabled_events[0]["started_at"] == enabled_events[0]["ended_at"]
    assert enabled_events[0]["message"] == "camera enabled"

    # No-op toggle (already enabled) emits no duplicate event
    assert client.patch(f"/cameras/{cam_id}", json={"enabled": True}).status_code == 200
    events_final = client.get("/cameras/events", params={"since": now - 10, "until": time.time() + 10, "camera_id": cam_id}).json()["events"]
    assert len([e for e in events_final if e["kind"] == "camera_enabled"]) == 1


def test_range_query_returns_earlier_ongoing_camera_disabled_event(client):
    cam_id = add_camera(client.db)
    user_id = client.db.get_user_id(GUARD)
    t_disabled = 1_700_000_000.0
    client.db.save_camera_event(cam_id, user_id, {"uid": "dis-old", "kind": "camera_disabled",
                                                  "started_at": t_disabled, "ended_at": None},
                                "", "camera disabled", "", [])

    # Window 3 days later still includes the ongoing camera_disabled event
    later_since = t_disabled + 3 * 86400
    later_until = later_since + 3600
    res = client.get("/cameras/events", params={"since": later_since, "until": later_until, "camera_id": cam_id})
    assert res.status_code == 200
    kinds = [e["kind"] for e in res.json()["events"]]
    assert kinds == ["camera_disabled"]

    # Window BEFORE the camera was disabled does NOT include it
    before_res = client.get("/cameras/events", params={"since": t_disabled - 7200, "until": t_disabled - 3600, "camera_id": cam_id})
    assert before_res.status_code == 200
    assert before_res.json()["events"] == []


def test_camera_disable_kinds_registered_in_categories(client):
    res = client.get("/cameras/categories")
    assert res.status_code == 200
    kinds = res.json()["kinds"]
    assert kinds["camera_disabled"] == "not_important"
    assert kinds["camera_enabled"] == "not_important"
